"""InfluxDB 2 writing of own calculated and forecast values (stage IW): line protocol, prefix rule, hourly gate, status,
and (stage Q) the change filter.

Pure Python (no Home Assistant, no HTTP): the HA layer (``ha/influx_write.py``) sends the body built here with one
``POST /api/v2/write`` and nothing else. The integration only ever writes measurements whose name starts with the
configured prefix (``TimeSeriesConnection.measurement_prefix``, default ``hydroponics_``); it never deletes, drops or
changes data of others. Everything written is labelled by the tag ``kind``: ``calculated`` (a model output from measured
and forecast inputs) or ``forecast``. Unknown values are skipped, never written as 0.

The demo world never writes (owner decision 2026-11-03); the guards sit in the HA layer, the writer and the scheduler hook.

**Only changes (stage Q, owner decision 2026-11-05: "we write only on changes and only real data").** The scheduler still computes
the values once per clock hour, but a point is sent only when its value differs from the last value written for the same series.
A series is the measurement, the tags and the timestamp (``series_key``); a point stamped at the hour it was computed
(``WritePoint.stamped_now``, the self-sufficiency forecast) gets a new timestamp every hour, so its series leaves the timestamp out
and it is compared with the last value written at any hour. The fingerprint of a value is a hash of its field text (``fingerprint``).
Nothing changed = no request at all (outcome ``unchanged``). The map of the last written fingerprints (``Written``) holds hashes
only (never a value, a name, the url or the token); the HA layer keeps it in a small store so a restart does not write everything
again, and drops entries older than ``FINGERPRINT_KEEP`` (developer default).
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from .climate_check import ClimateContext, GreenhouseThermal, Inside, inside_day
from .climate_model import COLD
from .errors import DomainError
from .interfaces import SeriesPoint
from .status import Result
from .texts import note

#: Default of ``TimeSeriesConnection.measurement_prefix``: every measurement written starts with it.
DEFAULT_MEASUREMENT_PREFIX = "hydroponics_"
#: Value of the tag ``source`` on every point.
SOURCE_TAG = "hydroponics_manager"
#: Developer default: the scheduler writes at most once per clock hour (also the backoff after an error: the next hour).
WRITE_INTERVAL = timedelta(hours=1)
#: Developer default: forecast days of the climate numbers written (today and the following days).
CLIMATE_DAYS = 3
#: Developer default (stage Q): a remembered fingerprint whose point time (or last write, for a point stamped at its hour) is
#: older than this is dropped; the forecast days roll on, so old keys are never compared again. An unchanged value stamped at its
#: hour is written again once after this time.
FINGERPRINT_KEEP = timedelta(days=35)

#: Labels of the tag ``kind``.
KIND_CALCULATED = "calculated"
KIND_FORECAST = "forecast"
#: Stage C2: a recommendation of the integration (season mode, tank change), written only when it changes.
KIND_RECOMMENDATION = "recommendation"

#: Measurement name parts (after the prefix); the complete set the integration writes.
CLIMATE_SUFFIX = "climate_forecast"
YIELD_SUFFIX = "collector_yield_forecast"
SUFFICIENCY_SUFFIX = "self_sufficiency_forecast"
#: Stage C2: the recommendations next to the forecasts.
SEASON_SUFFIX = "season_recommendation"
TANK_CHANGE_SUFFIX = "tank_change_advice"
#: Stage C2: values a module hands to ``Interfaces.time_series_sink`` (``BufferedSink``): the module names the part after the prefix.
MEASUREMENT_SUFFIXES = (CLIMATE_SUFFIX, YIELD_SUFFIX, SUFFICIENCY_SUFFIX, SEASON_SUFFIX, TANK_CHANGE_SUFFIX)

#: Reasons of a failed write (machine readable; the panel translates them).
REASON_UNREACHABLE = "unreachable"
REASON_UNAUTHORIZED = "unauthorized"
REASON_BUCKET = "bucket_not_found"
REASON_ORG = "org_not_found"
REASON_REJECTED = "rejected"
REASON_FAILED = "write_failed"

_HTTP_UNAUTHORIZED = 401
_HTTP_FORBIDDEN = 403
_HTTP_NOT_FOUND = 404
_HTTP_BAD = (400, 413, 422)


class InfluxWriteError(Exception):
    """A write did not succeed. ``reason`` is a short machine-readable key; ``detail`` never contains the token."""

    def __init__(self, reason: str, detail: str = "") -> None:
        """Create the error."""
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}" if detail else reason)


def write_reason(status: int, body: str) -> str:
    """The reason key for an HTTP error answer of ``/api/v2/write``."""
    if status in (_HTTP_UNAUTHORIZED, _HTTP_FORBIDDEN):
        return REASON_UNAUTHORIZED
    lowered = body.lower()
    if status == _HTTP_NOT_FOUND and "bucket" in lowered:
        return REASON_BUCKET
    if status == _HTTP_NOT_FOUND and "organization" in lowered:
        return REASON_ORG
    if status in _HTTP_BAD:
        return REASON_REJECTED
    return REASON_FAILED


# ---- line protocol ----------------------------------------------------------------------------------------------------------


type FieldValue = float | int | bool | str


@dataclass(frozen=True, slots=True)
class WritePoint:
    """One point: measurement, tags, fields and an explicit time (UTC seconds on the wire)."""

    measurement: str
    tags: Mapping[str, str]
    fields: Mapping[str, FieldValue | None]
    time: datetime
    #: Stage Q: the point is stamped at the hour it was computed, so its series for the change filter leaves the time out.
    stamped_now: bool = False


def check_measurement(measurement: str, prefix: str = DEFAULT_MEASUREMENT_PREFIX) -> None:
    """Refuse a measurement that does not start with the prefix (or has nothing after it), and an empty prefix."""
    if not prefix:
        raise DomainError("influx_prefix_empty")
    if not measurement.startswith(prefix) or len(measurement) == len(prefix):
        raise DomainError("influx_measurement_prefix", measurement=measurement, prefix=prefix)


def _escape(text: str, specials: str) -> str:
    """Backslash-escape the special characters. InfluxDB does not unescape a doubled backslash in names and tags, so a
    backslash stays as it is, except at the end (it would escape the separator that follows), where it is dropped."""
    out = text.rstrip("\\")
    for char in specials:
        out = out.replace(char, "\\" + char)
    return out.replace("\n", " ").replace("\r", " ")


def escape_measurement(text: str) -> str:
    """Line-protocol escaping of a measurement name: comma and space."""
    return _escape(text, ", ")


def escape_key(text: str) -> str:
    """Line-protocol escaping of a tag key, tag value or field key: comma, equals sign and space."""
    return _escape(text, ",= ")


def escape_string_field(text: str) -> str:
    """A string field value: backslash and double quote escaped, in double quotes."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ") + '"'


def _field_text(value: FieldValue | None) -> str | None:
    """The field value as line protocol, or None when it is unknown (None, NaN, infinite)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return f"{value}i"
    if isinstance(value, float):
        return repr(value) if math.isfinite(value) else None
    return escape_string_field(str(value))


def _parts(point: WritePoint, prefix: str) -> tuple[str, str, int] | None:
    """``(head, field body, unix seconds)`` of a point, or None when no field is known. The prefix rule is checked first."""
    check_measurement(point.measurement, prefix)
    if point.time.tzinfo is None:
        msg = "a point needs a time zone"
        raise ValueError(msg)
    fields = [(k, t) for k, v in sorted(point.fields.items()) if k and (t := _field_text(v)) is not None]
    if not fields:
        return None
    tags = [(k, v) for k, v in sorted(point.tags.items()) if k and v != ""]
    head = escape_measurement(point.measurement) + "".join(f",{escape_key(k)}={escape_key(v)}" for k, v in tags)
    body = ",".join(f"{escape_key(k)}={t}" for k, t in fields)
    return head, body, int(point.time.timestamp())


def line_of(point: WritePoint, prefix: str = DEFAULT_MEASUREMENT_PREFIX) -> str | None:
    """The line of a point, or None when no field is known (nothing to write). The prefix rule is checked first."""
    parts = _parts(point, prefix)
    if parts is None:
        return None
    head, body, seconds = parts
    return f"{head} {body} {seconds}"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def series_key(point: WritePoint, prefix: str = DEFAULT_MEASUREMENT_PREFIX) -> str | None:
    """Stage Q: the series of a point for the change filter (a hash of measurement, tags and timestamp; without the timestamp
    for a point stamped at its hour); None when no field is known."""
    parts = _parts(point, prefix)
    if parts is None:
        return None
    head, _, seconds = parts
    return _digest(head if point.stamped_now else f"{head} {seconds}")


def fingerprint(point: WritePoint, prefix: str = DEFAULT_MEASUREMENT_PREFIX) -> str | None:
    """Stage Q: a hash of the value (the field text); None when no field is known."""
    parts = _parts(point, prefix)
    return None if parts is None else _digest(parts[1])


#: Stage Q: series key -> (fingerprint of the last written value, unix seconds of its point time or of its write).
type Written = dict[str, tuple[str, int]]


def changed_points(
    points: Iterable[WritePoint], written: Mapping[str, tuple[str, int]], prefix: str = DEFAULT_MEASUREMENT_PREFIX
) -> list[WritePoint]:
    """The points whose value differs from the last value written for their series (a new series counts as changed); points
    without a known field are left out. Two points of one call with the same series: the last one counts."""
    latest: dict[str, WritePoint] = {}
    for point in points:
        key = series_key(point, prefix)
        if key is not None:
            latest[key] = point
    out: list[WritePoint] = []
    for key, point in latest.items():
        seen = written.get(key)
        if seen is None or seen[0] != fingerprint(point, prefix):
            out.append(point)
    return out


def remember(written: Written, points: Iterable[WritePoint], now: datetime, prefix: str = DEFAULT_MEASUREMENT_PREFIX) -> None:
    """Store the fingerprints of points that were written, then drop the entries older than ``FINGERPRINT_KEEP``."""
    for point in points:
        key, value = series_key(point, prefix), fingerprint(point, prefix)
        if key is None or value is None:
            continue
        written[key] = (value, int((now if point.stamped_now else point.time).timestamp()))
    limit = int((now - FINGERPRINT_KEEP).timestamp())
    for key in [k for k, (_, seconds) in written.items() if seconds < limit]:
        del written[key]


def written_from(data: object) -> Written:
    """The map of a stored document (``{"written": {key: [fingerprint, seconds]}}``); anything unreadable is left out."""
    rows = data.get("written") if isinstance(data, dict) else None
    out: Written = {}
    for key, row in rows.items() if isinstance(rows, dict) else ():
        pair = isinstance(row, list | tuple) and len(row) == 2  # noqa: PLR2004
        if isinstance(key, str) and pair and isinstance(row[0], str) and isinstance(row[1], int) and not isinstance(row[1], bool):
            out[key] = (row[0], row[1])
    return out


def written_document(written: Written) -> dict[str, object]:
    """The stored form of the map (hashes and times only)."""
    return {"written": {key: [value, seconds] for key, (value, seconds) in sorted(written.items())}}


def to_lines(points: Iterable[WritePoint], prefix: str = DEFAULT_MEASUREMENT_PREFIX) -> str:
    """The request body (precision seconds): one line per point with a known field, newline separated."""
    lines = [line for point in points if (line := line_of(point, prefix)) is not None]
    return "\n".join(lines)


# ---- what is written -------------------------------------------------------------------------------------------------------


def entry_tag(entry_id: str) -> str:
    """The value of the tag ``entry_id``: a hash of the config entry id (never a name, a coordinate or the plain id)."""
    return hashlib.sha256(entry_id.encode("utf-8")).hexdigest()[:16]


def _tags(entry_id: str, kind: str, **more: str) -> dict[str, str]:
    return {"entry_id": entry_tag(entry_id), "source": SOURCE_TAG, "kind": kind, **more}


def _local_midnight_utc(day: date, zone: tzinfo) -> datetime:
    return datetime.combine(day, time(), tzinfo=zone).astimezone(UTC)


@dataclass(frozen=True, slots=True)
class ClimateRow:
    """The model's inside temperatures of one forecast day for one end of the heat-loss range."""

    day: date
    bound: str  # "pessimistic" (high H) or "optimistic" (low H)
    inside: Inside


def climate_rows(
    context: ClimateContext, thermal: GreenhouseThermal, today: date, vent_c: float | None, days: int = CLIMATE_DAYS
) -> list[ClimateRow]:
    """Inside minimum, mean and maximum of the next forecast days, unheated, cold scenario, both ends of H.

    Only forecast days count (never the climatology); a day or end that cannot be computed is left out.
    """
    forecast = context.inputs.forecast
    if forecast is None or thermal.field:
        return []
    wanted = [d for d in forecast.dates if d >= today and forecast.day(d) is not None][:days]
    rows: list[ClimateRow] = []
    for day in wanted:
        for bound, h in (("pessimistic", thermal.h_high), ("optimistic", thermal.h_low)):
            if h is None:
                continue
            inside = inside_day(context, thermal, day, COLD, h, vent_c)
            if inside is not None and inside.source == "forecast":
                rows.append(ClimateRow(day, bound, inside))
    return rows


def climate_points(entry_id: str, rows: Iterable[ClimateRow], zone: tzinfo, prefix: str = DEFAULT_MEASUREMENT_PREFIX) -> list[WritePoint]:
    """One point per day and end of H, stamped at the local midnight of the forecast day."""
    return [
        WritePoint(
            prefix + CLIMATE_SUFFIX,
            _tags(entry_id, KIND_CALCULATED, bound=row.bound),
            {"inside_min_c": row.inside.minimum, "inside_mean_c": row.inside.mean, "inside_max_c": row.inside.maximum},
            _local_midnight_utc(row.day, zone),
        )
        for row in rows
    ]


def yield_point(
    entry_id: str, heat_entry_id: str, start: datetime, kwh: float | None, prefix: str = DEFAULT_MEASUREMENT_PREFIX
) -> WritePoint | None:
    """The expected collector yield of a day (kWh), stamped at the day's start; ``None`` when it is not known."""
    if kwh is None or not math.isfinite(kwh):
        return None
    return WritePoint(
        prefix + YIELD_SUFFIX,
        _tags(entry_id, KIND_FORECAST, heat_system=entry_tag(heat_entry_id)),
        {"energy_kwh": float(kwh)},
        start,
    )


def sufficiency_point(
    entry_id: str, year: int, percent: float | None, surplus_percent: float | None, now: datetime,
    prefix: str = DEFAULT_MEASUREMENT_PREFIX,
) -> WritePoint | None:
    """The forecast self-sufficiency of a year, stamped at the hour it was computed; ``None`` when nothing is known."""
    if percent is None and surplus_percent is None:
        return None
    return WritePoint(
        prefix + SUFFICIENCY_SUFFIX,
        _tags(entry_id, KIND_FORECAST, year=str(year)),
        {"covered_percent": percent, "surplus_percent": surplus_percent},
        hour_start(now),
        stamped_now=True,
    )


def season_point(
    entry_id: str, recommended_mode_id: str | None, current_mode_id: str | None, change_recommended: bool | None,
    pending_mode_id: str | None, now: datetime, prefix: str = DEFAULT_MEASUREMENT_PREFIX,
) -> WritePoint | None:
    """Stage C2: the season mode recommendation of a greenhouse, stamped at the hour it was computed (so the change filter writes it
    only when it changes). The modes are named by their record ids (never their names); ``None`` when nothing is known."""
    if recommended_mode_id is None and change_recommended is None:
        return None
    return WritePoint(
        prefix + SEASON_SUFFIX,
        _tags(entry_id, KIND_RECOMMENDATION),
        {
            "recommended_mode_id": recommended_mode_id, "current_mode_id": current_mode_id,
            "change_recommended": change_recommended, "pending_mode_id": pending_mode_id,
        },
        hour_start(now),
        stamped_now=True,
    )


def tank_change_point(
    entry_id: str, circuit_id: str, advice: str | None, change_recommended: bool | None, trigger: str | None, due_date: date | None,
    now: datetime, prefix: str = DEFAULT_MEASUREMENT_PREFIX,
) -> WritePoint | None:
    """Stage C2: the tank change advice of one circuit (tag ``circuit`` = a hash of its id), stamped at the hour it was computed.

    The fields do not drift from hour to hour (the advice, the trigger and the due date, never the days left), so the change filter
    writes the point only when the advice changes. ``None`` when nothing is known."""
    if advice is None and change_recommended is None:
        return None
    return WritePoint(
        prefix + TANK_CHANGE_SUFFIX,
        _tags(entry_id, KIND_RECOMMENDATION, circuit=entry_tag(circuit_id)),
        {
            "advice": advice, "change_recommended": change_recommended, "trigger": trigger,
            "due_date": due_date.isoformat() if due_date is not None else None,
        },
        hour_start(now),
        stamped_now=True,
    )


def heat_systems_of(entry_id: str, greenhouse_entries: Iterable[str], links: Mapping[str, Iterable[str]]) -> tuple[list[str], list[str]]:
    """Stage C2: the heat systems whose yield is written under the greenhouse entry ``entry_id``, and the ones written under none.

    ``links`` maps a heat-system entry id to the greenhouse entry ids its heat consumers target. With one greenhouse entry every heat
    system is written under it (as before). With several, a heat system goes under the greenhouses its consumers target; one linked
    to none is written under no greenhouse (it would be counted twice otherwise) and is returned as unscoped.
    """
    greenhouses = set(greenhouse_entries)
    if len(greenhouses) <= 1:
        return sorted(links), []
    mine = sorted(heat for heat, targets in links.items() if entry_id in set(targets))
    unscoped = sorted(heat for heat, targets in links.items() if not greenhouses & set(targets))
    return mine, unscoped


# ---- the sink of the modules (stage C2) ------------------------------------------------------------------------------------


class BufferedSink:
    """``Interfaces.time_series_sink`` of a greenhouse entry: a module's own values queued for the next hourly write.

    ``write`` is synchronous (modules run in executor threads); it checks the prefix rule, turns each ``SeriesPoint`` into a point
    with the field ``value`` and the tags of the entry (``kind`` = calculated) and queues it; nothing is sent here. The HA writer
    drains the queue in its hourly step and sends it through the same change filter as the fixed set. ``blocked`` refuses a write
    (the demo world, the simulation mode, the switch off): then nothing is queued and the result is unknown, never an invented
    success. ``limit`` caps the queue (developer default); points beyond it are refused.
    """

    def __init__(
        self, entry_id: str, prefix: str = DEFAULT_MEASUREMENT_PREFIX, blocked: Callable[[], str | None] | None = None,
        limit: int = 1000,
    ) -> None:
        """Create the empty queue of ``entry_id``."""
        self.entry_id = entry_id
        self.prefix = prefix
        self._blocked = blocked
        self._limit = limit
        self._queue: list[WritePoint] = []

    def write(self, measurement: str, points: tuple[SeriesPoint, ...]) -> Result[int]:
        """Queue the points (prefix rule first); the number queued, or unknown with the reason when blocked or full."""
        check_measurement(measurement, self.prefix)
        reason = self._blocked() if self._blocked is not None else None
        if reason:
            return Result.unknown(note("misc.influx_sink_blocked", reason=reason))
        if len(self._queue) + len(points) > self._limit:
            return Result.unknown(note("misc.influx_sink_full", limit=self._limit))
        for point in points:
            self._queue.append(WritePoint(measurement, _tags(self.entry_id, KIND_CALCULATED), {"value": float(point.value)}, point.time))
        return Result.valid(len(points))

    def pending(self) -> int:
        """The number of queued points."""
        return len(self._queue)

    def drain(self) -> list[WritePoint]:
        """Take every queued point out of the queue."""
        out, self._queue = self._queue, []
        return out


# ---- gate, status and the write itself -------------------------------------------------------------------------------------


def hour_start(when: datetime) -> datetime:
    """The start of the clock hour (UTC) of ``when``."""
    return when.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


@dataclass(slots=True)
class WriteStatus:
    """What the writer did: the data of the service ``influx_write_status`` (never the url, the token or a body)."""

    last_attempt: datetime | None = None
    last_write: datetime | None = None
    writes: int = 0  # successful requests
    points: int = 0  # lines written in total
    failures: int = 0
    last_points: int = 0
    last_error: str | None = None
    #: Set after HTTP 401/403 (or a refusal of the reader): nothing more is sent until the options are saved again.
    refused: bool = False
    last_skipped: str | None = None
    attempts: int = 0
    measurements: set[str] = field(default_factory=set)
    #: Stage Q: attempts where nothing had changed (no request), and the points left out because their value was unchanged.
    unchanged: int = 0
    last_unchanged_points: int = 0

    def due(self, now: datetime) -> bool:
        """True when no attempt was made in this clock hour (a failed attempt counts: the backoff is the next hour)."""
        return self.last_attempt is None or hour_start(now) > hour_start(self.last_attempt)

    def next_not_before(self) -> datetime | None:
        """The start of the next hour after the last attempt (``None``: no attempt yet)."""
        return None if self.last_attempt is None else hour_start(self.last_attempt) + WRITE_INTERVAL


type Poster = Callable[[str], Awaitable[None]]


async def write_points(
    poster: Poster,
    points: Iterable[WritePoint],
    status: WriteStatus,
    now: datetime,
    prefix: str = DEFAULT_MEASUREMENT_PREFIX,
    written: Written | None = None,
) -> str:
    """Send the points in ONE request; returns ``written``, ``nothing`` (no known value), ``unchanged`` (stage Q: every known
    value equals the last one written, no request), ``refused`` or ``failed``.

    With ``written`` (stage Q) only the points whose value changed are sent, and after a successful request their fingerprints
    are remembered in it (a failed request remembers nothing, so the next hour tries them again). No retry: a failure is stored
    in the status and the next attempt is the next clock hour. A point against the prefix rule raises ``DomainError`` before
    anything is sent. ``poster`` raises ``InfluxWriteError`` for any failure.
    """
    status.last_attempt = now
    status.attempts += 1
    points = list(points)
    body = to_lines(points, prefix)  # the prefix rule is checked here, before any request
    if not body:
        status.last_points = 0
        status.last_unchanged_points = 0
        status.last_skipped = "nothing_known"
        return "nothing"
    if written is not None:
        known = body.count("\n") + 1
        points = changed_points(points, written, prefix)
        status.last_unchanged_points = known - len(points)
        body = to_lines(points, prefix)
        if not body:
            status.last_points = 0
            status.unchanged += 1
            status.last_skipped = "unchanged"
            return "unchanged"
    count = body.count("\n") + 1 if body else 0
    status.last_points = count
    status.last_skipped = None
    try:
        await poster(body)
    except InfluxWriteError as error:
        status.failures += 1
        status.last_error = error.reason
        if error.reason == REASON_UNAUTHORIZED:
            status.refused = True
        return "refused" if status.refused else "failed"
    status.last_error = None
    status.last_write = now
    status.writes += 1
    status.points += count
    status.measurements.update(p.measurement for p in points if line_of(p, prefix) is not None)
    if written is not None:
        remember(written, points, now, prefix)
    return "written"

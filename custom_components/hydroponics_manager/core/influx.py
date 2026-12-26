"""InfluxDB 2 as a read-only history source (stage W3-E): Flux queries, CSV parsing, rate limit and cache.

Pure Python (no Home Assistant, no HTTP): the HA layer (``ha/influx.py``) sends the queries built here and hands the
response text back. The data layout is the one Home Assistant's ``influxdb`` integration writes by default: measurement
= unit of measurement (for example ``°C``, ``%``, ``L``), tag ``entity_id`` = the object id (the entity id without its
domain), field ``value``, sometimes a tag ``domain``. Nothing is written here (own, opt-in writing: ``core/influx_write.py``).
"""

from __future__ import annotations

import csv
import io
import math
import re
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .errors import UnitError
from .interfaces import SeriesPoint
from .status import Result
from .units import convert
from .texts import note

#: Developer default: at most this many queries per minute go to InfluxDB per greenhouse entry; more fall back.
RATE_LIMIT_PER_MINUTE = 30
#: Developer default: a query answer is reused for this many seconds (same entity, window and aggregation).
CACHE_TTL_S = 60.0
#: Developer default: cached answers kept at most.
CACHE_SIZE = 128
#: Developer default: the value in force at the start of a window is looked for this far back.
CARRY_IN_LOOKBACK = timedelta(days=30)
#: Developer default: which entities exist in InfluxDB is checked again after this many seconds.
EXISTENCE_TTL_S = 3600.0
#: Developer default: one HTTP request to InfluxDB may take this many seconds.
REQUEST_TIMEOUT_S = 10.0
#: Developer default: after InfluxDB was not reachable (or timed out) it is not asked for this many seconds.
DOWN_PAUSE_S = 60.0

#: Earliest time of the coverage query ("all of the bucket").
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_FRACTION = re.compile(r"\.(\d+)")


class InfluxQueryError(Exception):
    """InfluxDB answered with an error table or an unreadable body. ``reason`` is a short machine-readable key."""

    def __init__(self, reason: str, detail: str = "") -> None:
        """Create the error; ``detail`` is the server's message (never contains the token)."""
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}" if detail else reason)


# ---- Flux ----------------------------------------------------------------------------------------------------------------


def flux_string(text: str) -> str:
    """A Flux string literal: backslash, double quote and the interpolation start ``${`` escaped."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("${", "\\${")
    return f'"{escaped}"'


def flux_time(when: datetime) -> str:
    """A Flux time literal (RFC 3339, UTC, microseconds)."""
    if when.tzinfo is None:
        msg = "a Flux time needs a time zone"
        raise ValueError(msg)
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def flux_duration(every: timedelta) -> str:
    """A Flux duration literal in whole seconds (``3600s``)."""
    seconds = int(every.total_seconds())
    if seconds <= 0:
        msg = "an aggregation window must be at least one second"
        raise ValueError(msg)
    return f"{seconds}s"


def split_entity_id(entity_id: str) -> tuple[str, str]:
    """``sensor.x`` -> ``("sensor", "x")``: Home Assistant's influxdb integration tags the object id."""
    domain, _, object_id = entity_id.partition(".")
    if not object_id:
        return "", entity_id
    return domain, object_id


def _entity_filter(entity_id: str) -> str:
    domain, object_id = split_entity_id(entity_id)
    parts = [f"r.entity_id == {flux_string(object_id)}"]
    if domain:  # the domain tag is optional in the influxdb integration's configuration
        parts.append(f"(not exists r.domain or r.domain == {flux_string(domain)})")
    return " and ".join(parts)


def flux_series(
    bucket: str,
    entity_id: str,
    start: datetime,
    end: datetime,
    every: timedelta | None = None,
    lookback: timedelta = CARRY_IN_LOOKBACK,
) -> str:
    """Flux for the values of one entity in ``[start, end)``.

    Raw (``every`` None): two results, ``series`` (the window) and ``carry`` (the last value before ``start`` within
    ``lookback``, like the recorder's start state). Aggregated: one result ``series`` with server-side means per
    ``every`` window, stamped at the window start, empty windows left out.
    """
    source = f"from(bucket: {flux_string(bucket)})"
    match = f'|> filter(fn: (r) => r._field == "value" and {_entity_filter(entity_id)})'
    keep = '|> keep(columns: ["_time", "_value", "_measurement"])'
    window = f"|> range(start: {flux_time(start)}, stop: {flux_time(end)})"
    if every is not None:
        return (
            f"{source}\n  {window}\n  {match}\n"
            f'  |> aggregateWindow(every: {flux_duration(every)}, fn: mean, createEmpty: false, timeSrc: "_start")\n'
            f'  {keep}\n  |> yield(name: "series")'
        )
    before = f"|> range(start: {flux_time(start - lookback)}, stop: {flux_time(start)})"
    return (
        f'{source}\n  {window}\n  {match}\n  {keep}\n  |> yield(name: "series")\n'
        f'{source}\n  {before}\n  {match}\n  |> last()\n  {keep}\n  |> yield(name: "carry")'
    )


def flux_coverage(bucket: str, entity_ids: Iterable[str]) -> str:
    """Flux for the first and the last value of each entity over the whole bucket (results ``first`` and ``last``)."""
    ids = sorted(set(entity_ids))
    if not ids:
        msg = "no entity to look for"
        raise ValueError(msg)
    match = " or ".join(f"({_entity_filter(e)})" for e in ids)
    keep = '|> keep(columns: ["_time", "_measurement", "entity_id", "domain"])'
    base = (
        f"from(bucket: {flux_string(bucket)})\n  |> range(start: {flux_time(_EPOCH)})\n"
        f'  |> filter(fn: (r) => r._field == "value" and ({match}))'
    )
    return f'{base}\n  |> first()\n  {keep}\n  |> yield(name: "first")\n{base}\n  |> last()\n  {keep}\n  |> yield(name: "last")'


def flux_probe(bucket: str) -> str:
    """A tiny query for the connection test: reads at most one row of the last minute of ``bucket``."""
    return f"from(bucket: {flux_string(bucket)})\n  |> range(start: -1m)\n  |> limit(n: 1)"


# ---- CSV -----------------------------------------------------------------------------------------------------------------


def parse_csv(text: str) -> list[dict[str, str]]:
    """Rows of an InfluxDB CSV answer (annotated or not, one or several tables) as dicts by column name.

    Annotation rows (``#datatype``, ``#group``, ``#default``) are skipped; ``#default`` values fill empty cells. A blank
    line ends a table, the next row is its header. An error table (columns ``error``, ``reference``) raises
    ``InfluxQueryError("query_failed")``.
    """
    rows: list[dict[str, str]] = []
    header: list[str] | None = None
    defaults: list[str] = []
    for row in csv.reader(io.StringIO(text)):
        if not row or all(cell == "" for cell in row):
            header, defaults = None, []
            continue
        if row[0].startswith("#"):
            if row[0] == "#default":
                defaults = row
            header = None  # annotations come before a new header
            continue
        if header is None:
            header = row
            continue
        record = {
            name: (cell if cell != "" or i >= len(defaults) else defaults[i])
            for i, (name, cell) in enumerate(zip(header, row, strict=False))
            if name
        }
        if "error" in record and "_value" not in header:
            raise InfluxQueryError("query_failed", record.get("error", ""))
        rows.append(record)
    return rows


def parse_time(text: str) -> datetime:
    """An RFC 3339 time of InfluxDB (up to nine fractional digits, ``Z``) as an aware datetime."""
    value = text.strip().replace("Z", "+00:00")
    value = _FRACTION.sub(lambda m: "." + m.group(1)[:6].ljust(6, "0"), value, count=1)
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


@dataclass(frozen=True, slots=True)
class Coverage:
    """First and last value time of one entity in the bucket and the measurements (units) it was written under."""

    first: datetime
    last: datetime
    measurements: tuple[str, ...]


def coverage_from_rows(rows: list[dict[str, str]], entity_ids: Iterable[str]) -> dict[str, Coverage]:
    """``{entity id: Coverage}`` from the rows of ``flux_coverage``; entities without a row are absent."""
    by_object: dict[tuple[str, str], str] = {}
    for entity_id in entity_ids:
        domain, object_id = split_entity_id(entity_id)
        by_object[(domain, object_id)] = entity_id
    firsts: dict[str, datetime] = {}
    lasts: dict[str, datetime] = {}
    units: dict[str, set[str]] = {}
    for row in rows:
        object_id = row.get("entity_id", "")
        domain = row.get("domain", "")
        if domain:
            entity = by_object.get((domain, object_id))
        else:  # no domain tag: the first assigned entity with that object id
            entity = next((e for (_d, o), e in sorted(by_object.items()) if o == object_id), None)
        if entity is None or not row.get("_time"):
            continue
        when = parse_time(row["_time"])
        units.setdefault(entity, set()).add(row.get("_measurement", ""))
        if row.get("result") == "last":
            lasts[entity] = max(when, lasts.get(entity, when))
        else:
            firsts[entity] = min(when, firsts.get(entity, when))
    return {
        e: Coverage(firsts.get(e, lasts.get(e)), lasts.get(e, firsts.get(e)), tuple(sorted(u for u in units[e] if u)))  # type: ignore[arg-type]
        for e in units
        if e in firsts or e in lasts
    }


def points_from_rows(
    rows: list[dict[str, str]], start: datetime, end: datetime, assignment_unit: str | None, dimension: str
) -> Result[tuple[SeriesPoint, ...]]:
    """Series points in internal units from the rows of ``flux_series``, sorted by time.

    Each row's measurement is its unit (the influxdb integration's layout); a measurement equal to the assignment's unit
    uses ``assignment_unit`` (it may name an EC ppm scale). A measurement that is no unit of ``dimension`` makes the
    result unknown (the caller falls back). The carry-in value keeps ``start`` as its time, like the recorder source.
    """
    points: list[SeriesPoint] = []
    carry: tuple[datetime, float] | None = None
    skipped = 0
    for row in rows:
        try:
            when = parse_time(row["_time"])
            raw = float(row["_value"])
        except (KeyError, ValueError):
            skipped += 1
            continue
        measurement = row.get("_measurement", "")
        unit = assignment_unit if assignment_unit is not None and measurement in (assignment_unit, _plain_unit(assignment_unit)) else measurement
        try:
            # stage W3-D: a heating state is written by the influxdb integration as 1/0 under the entity id (no unit)
            value = (1.0 if raw > 0 else 0.0) if dimension == "binary" else convert(raw, unit, dimension)
        except UnitError:
            return Result.unknown(note(
                "misc.influxdb_measurement_no_unit",
                measurement=measurement,
                dimension=dimension,
            ))
        if not math.isfinite(value):
            skipped += 1
            continue
        if when < start:  # the carry result, or a cached window that began earlier
            if carry is None or when > carry[0]:
                carry = (when, value)
            continue
        if when < end:
            points.append(SeriesPoint(when, value))
    points.sort(key=lambda p: p.time)
    if carry is not None and not (points and points[0].time == start):
        points.insert(0, SeriesPoint(start, carry[1]))
    if skipped:
        return Result.estimated(tuple(points), [note("misc.non_numeric_rows_from_influxdb", skipped=skipped)])
    return Result.valid(tuple(points))


def _plain_unit(unit: str) -> str:
    """``ppm500`` -> ``ppm`` (the measurement name of an EC sensor in ppm)."""
    return "ppm" if unit.startswith("ppm") else unit


# ---- rate limit and cache ------------------------------------------------------------------------------------------------


class RateLimiter:
    """At most ``per_minute`` admissions in any 60 s (sliding window). ``clock`` returns seconds (monotonic)."""

    def __init__(self, per_minute: int, clock: Callable[[], float]) -> None:
        """Create the limiter."""
        self.per_minute = per_minute
        self._clock = clock
        self._times: deque[float] = deque()

    def admit(self) -> bool:
        """True and counted if one more query is allowed now."""
        now = self._clock()
        while self._times and now - self._times[0] >= 60.0:  # noqa: PLR2004
            self._times.popleft()
        if len(self._times) >= self.per_minute:
            return False
        self._times.append(now)
        return True


class TtlCache[K, V]:
    """A small cache whose entries expire after ``ttl_s`` seconds; the oldest entry leaves when it is full."""

    def __init__(self, ttl_s: float, size: int, clock: Callable[[], float]) -> None:
        """Create the cache."""
        self.ttl_s = ttl_s
        self.size = size
        self._clock = clock
        self._items: OrderedDict[K, tuple[float, V]] = OrderedDict()

    def get(self, key: K) -> V | None:
        """The cached value, or None when absent or expired."""
        item = self._items.get(key)
        if item is None:
            return None
        if self._clock() - item[0] >= self.ttl_s:
            del self._items[key]
            return None
        return item[1]

    def put(self, key: K, value: V) -> None:
        """Store ``value``."""
        self._items[key] = (self._clock(), value)
        self._items.move_to_end(key)
        while len(self._items) > self.size:
            self._items.popitem(last=False)

    def clear(self) -> None:
        """Forget everything."""
        self._items.clear()


def cache_key(entity_id: str, start: datetime, end: datetime, every: timedelta | None) -> tuple:
    """Key of a series query: times rounded down to the minute, so repeated calls within a minute share the answer."""

    def minute(when: datetime) -> datetime:
        return when.astimezone(UTC).replace(second=0, microsecond=0)

    return (entity_id, minute(start), minute(end), None if every is None else int(every.total_seconds()))

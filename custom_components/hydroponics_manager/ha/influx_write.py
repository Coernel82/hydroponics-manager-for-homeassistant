"""InfluxDB 2 writing of own calculated and forecast values (stage IW): opt-in, own measurements only, computed once per
clock hour and (stage Q, owner decision 2026-11-05) sent only where a value changed.

Write only: the one request this module can send is ``POST /api/v2/write`` (a test asserts that no other path appears in this
file). It never deletes, drops or queries. The connection (url, token, organization, bucket, SSL setting) and the refusal
latch are those of the history reader (``ha/influx.py``); the token is sent in the ``Authorization`` header and never logged,
put into a status or an error text. The switch (option ``influxdb_write``) is OFF by default; while it is off nothing is
collected and nothing is sent. The demo world never writes: the entry is skipped while any demo is on, and the writer itself
refuses inside a demo service call.

Stage Q: the hourly step keeps computing, but only the points whose value differs from the last value written for the same series
are sent (``core/influx_write.changed_points``); nothing changed = no request (outcome ``unchanged``). The fingerprints of the last
written values (hashes and times only, never a value, the url or the token) are kept in a small store of the entry
(``written_store_key``), so a restart does not write everything again; the store is removed with the entry.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import (
    CONF_ENTRY_TYPE,
    DOMAIN,
    ENTRY_TYPE_GREENHOUSE,
    ENTRY_TYPE_HEAT_SYSTEM,
    LOGGER,
    STORE_KEY_ENTRY_PREFIX,
    module_enabled,
    simulation_mode_on,
)
from ..core.climate_check import settings_of
from ..core.influx import REQUEST_TIMEOUT_S
from ..core.model.circuit import Circuit
from ..core.model.heat import HeatConsumer
from ..core.influx_write import (
    DEFAULT_MEASUREMENT_PREFIX,
    REASON_UNREACHABLE,
    BufferedSink,
    InfluxWriteError,
    WritePoint,
    WriteStatus,
    Written,
    climate_points,
    climate_rows,
    heat_systems_of,
    season_point,
    sufficiency_point,
    tank_change_point,
    write_points,
    write_reason,
    written_document,
    written_from,
    yield_point,
)
from .climate import async_climate_inputs, context_for
from .data import HydroponicsConfigEntry
from .influx import InfluxHistory, InfluxSettings, client_session
from .world import WORLD, active_worlds

#: The only path this module sends to. Nothing else of the InfluxDB API is used for writing.
WRITE_PATH = "/api/v2/write"
_HTTP_OK = 200
_HTTP_NO_CONTENT = 204
#: Stage Q: version of the small store of the last written fingerprints.
WRITTEN_STORE_VERSION = 1


def written_store_key(entry_id: str) -> str:
    """The store key of the last written fingerprints of an entry (next to the entry's own store)."""
    return f"{STORE_KEY_ENTRY_PREFIX}{entry_id}.influx_written"


def create_written_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """The store that keeps the fingerprints of the values last written to InfluxDB (stage Q)."""
    return Store(hass, WRITTEN_STORE_VERSION, written_store_key(entry_id))


async def _post_write(session: aiohttp.ClientSession, settings: InfluxSettings, body: str) -> None:
    """POST one line-protocol body (precision seconds); ``InfluxWriteError`` unless InfluxDB answers 204."""
    try:
        async with session.post(
            f"{settings.url}{WRITE_PATH}",
            params={"org": settings.org, "bucket": settings.bucket, "precision": "s"},
            data=body.encode("utf-8"),
            headers={"Authorization": f"Token {settings.token}", "Content-Type": "text/plain; charset=utf-8"},
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S),
        ) as response:
            if response.status in (_HTTP_OK, _HTTP_NO_CONTENT):
                return
            text = await response.text()
            raise InfluxWriteError(write_reason(response.status, text), f"HTTP {response.status}")
    except (aiohttp.ClientError, TimeoutError) as error:
        raise InfluxWriteError(REASON_UNREACHABLE, type(error).__name__) from error


def demo_active(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> bool:
    """True while the entry is a demo entry or any demo world is on (the demo never writes)."""
    data = entry.runtime_data
    return bool(data.is_demo or data.demo is not None or WORLD.get() is not None or active_worlds(hass))


def _inside_demo_call() -> bool:
    return WORLD.get() is not None


class InfluxWriter:
    """The writer of one greenhouse entry: shares the reader's connection, keeps the status, sends one request per attempt."""

    def __init__(
        self,
        hass: HomeAssistant,
        history: InfluxHistory,
        *,
        enabled: bool = False,
        prefix: str = DEFAULT_MEASUREMENT_PREFIX,
        blocked: Callable[[], bool] = _inside_demo_call,
        store: Store[dict[str, Any]] | None = None,
        entry_id: str = "",
        simulation: Callable[[], bool] = lambda: False,
    ) -> None:
        """Create the writer (no request is made here). ``enabled`` is the opt-in switch of the options (default off);
        ``store`` keeps the fingerprints of the last written values across restarts (stage Q; ``None`` = in memory only).
        Stage C2: ``sink`` is the entry's ``Interfaces.time_series_sink`` (``core/influx_write.BufferedSink``), drained by the
        hourly step; ``simulation`` tells whether the simulation mode of the entry is on (then nothing is queued or sent)."""
        self._hass = hass
        self.history = history
        self.enabled = enabled
        self.prefix = prefix
        self.status = WriteStatus()
        self._blocked = blocked
        self.busy = False
        self.written: Written = {}
        self._store = store
        self._loaded = store is None
        self._simulation = simulation
        self.sink = BufferedSink(entry_id, prefix, blocked=self._sink_blocked)
        #: Stage C2: heat systems written under no greenhouse in the last collection (several greenhouses, none linked).
        self.unscoped_heat_systems = 0

    def _sink_blocked(self) -> str | None:
        """Why the sink queues nothing now (``None`` = it queues)."""
        if self._blocked():
            return "demo world"
        if not self.enabled:
            return "the InfluxDB write switch is off"
        if self._simulation():
            return "the simulation mode is on"
        if self.refused:
            return "InfluxDB refused the token"
        return None

    async def _async_load_written(self) -> None:
        """Read the stored fingerprints once (an unreadable store starts empty: everything is written once again)."""
        if self._loaded or self._store is None:
            return
        self._loaded = True
        try:
            self.written = written_from(await self._store.async_load())
        except Exception:  # noqa: BLE001 - a broken file only costs one full write
            LOGGER.debug("InfluxDB writer: the stored fingerprints could not be read; all values are written once", exc_info=True)
            self.written = {}

    @property
    def refused(self) -> bool:
        """True after HTTP 401/403 of a write or of the reader: nothing is sent until the options are saved again."""
        return self.status.refused or self.history.refused

    def ready(self, now: datetime) -> bool:
        """True when a write may be attempted now: switched on, not refused, not in a demo, no attempt this clock hour."""
        return self.enabled and not self.refused and not self._blocked() and self.status.due(now)

    async def _post(self, body: str) -> None:
        await _post_write(client_session(self._hass, self.history.settings.verify_ssl), self.history.settings, body)

    async def async_write(self, points: list[WritePoint], now: datetime) -> str:
        """Write the changed points in one request. ``disabled``, ``demo``, ``refused``, ``not_due``, ``nothing`` and
        ``unchanged`` mean no request was made."""
        if not self.enabled:
            return "disabled"
        if self._blocked():
            self.status.last_skipped = "demo"
            return "demo"
        if self.refused:
            return "refused"
        if not self.status.due(now):
            return "not_due"
        await self._async_load_written()
        outcome = await write_points(self._post, points, self.status, now, self.prefix, self.written)
        if outcome == "written" and self._store is not None:
            await self._store.async_save(written_document(self.written))
        if outcome == "refused":
            LOGGER.warning("InfluxDB refused the token for writing (HTTP 401/403); nothing is written until the options are saved again")
        elif outcome == "failed":
            LOGGER.warning("Writing to InfluxDB failed (%s); the next attempt is in the next clock hour", self.status.last_error)
        return outcome


# ---- what is collected -----------------------------------------------------------------------------------------------------


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any]) -> dict[str, Any] | None:
    """One read-only integration service; ``None`` when it refuses or fails (the value is then unknown)."""
    try:
        response = await hass.services.async_call(DOMAIN, service, data, blocking=True, return_response=True)
    except Exception as error:  # noqa: BLE001 - a refusing module or a missing input must not stop the other values
        LOGGER.debug("InfluxDB writer: %s gave no value (%s)", service, type(error).__name__)
        return None
    return response if isinstance(response, dict) else None


async def _collect_climate(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime, zone: Any, prefix: str) -> list[WritePoint]:
    """Expected inside temperatures of the next forecast days (the climate model; no network fetch of its own)."""
    settings, origins, _record = settings_of(hass.data[DOMAIN].repository)
    inputs = await async_climate_inputs(hass, settings, dict(origins), allow_fetch=False)
    context = context_for(hass, inputs, hass.config_entries.async_entries(DOMAIN))
    thermal = context.thermals.get(entry.entry_id)
    if thermal is None:
        return []
    today = now.astimezone(zone).date()
    rows = await hass.async_add_executor_job(climate_rows, context, thermal, today, settings.vent_default_c)
    return climate_points(entry.entry_id, rows, zone, prefix)


def _heat_links(hass: HomeAssistant) -> tuple[dict[str, Any], dict[str, list[str]], list[str]]:
    """The loaded real heat-system entries, the greenhouse entry ids their heat consumers target, and the loaded real greenhouses."""
    heats: dict[str, Any] = {}
    links: dict[str, list[str]] = {}
    greenhouses: list[str] = []
    for item in hass.config_entries.async_entries(DOMAIN):
        if item.state is not ConfigEntryState.LOADED or getattr(item.runtime_data, "is_demo", False):
            continue
        kind = item.data.get(CONF_ENTRY_TYPE)
        if kind == ENTRY_TYPE_GREENHOUSE:
            greenhouses.append(item.entry_id)
        elif kind == ENTRY_TYPE_HEAT_SYSTEM:
            heats[item.entry_id] = item
            repo = item.runtime_data.repository
            links[item.entry_id] = [c.target_id for c in repo.list(HeatConsumer) if isinstance(c, HeatConsumer) and not c.archived and c.target_id]
    return heats, links, greenhouses


async def _collect_yield(hass: HomeAssistant, entry: HydroponicsConfigEntry, prefix: str, unscoped: list[str] | None = None) -> list[WritePoint]:
    """The expected collector yield of today per heat system of this greenhouse (service ``collector_yield``).

    Stage C2: with several greenhouses a heat system is written under the greenhouses its heat consumers target
    (``core/influx_write.heat_systems_of``); one linked to none is written under none and named in ``unscoped``."""
    heats, links, greenhouses = _heat_links(hass)
    mine, none = heat_systems_of(entry.entry_id, greenhouses, links)
    if unscoped is not None:
        unscoped.extend(none)
    points: list[WritePoint] = []
    for heat_id in mine:
        heat = heats[heat_id]
        if not module_enabled(heat.options, "L"):
            continue
        response = await _call(hass, "collector_yield", {"entry_id": heat.entry_id, "days": 1})
        if not response or response.get("total_kwh") is None:
            continue
        try:
            start = datetime.fromisoformat(response["period"]["start"])
        except (KeyError, TypeError, ValueError):
            continue
        point = yield_point(entry.entry_id, heat.entry_id, start, response["total_kwh"], prefix)
        if point is not None:
            points.append(point)
    return points


async def _collect_sufficiency(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime, zone: Any, prefix: str) -> list[WritePoint]:
    """The forecast self-sufficiency of this year (service ``forecast_self_sufficiency``); unknown is skipped."""
    year = now.astimezone(zone).year
    response = await _call(hass, "forecast_self_sufficiency", {"entry_id": entry.entry_id, "year": year})
    value = response.get("value") if response else None
    if not response or response.get("status") == "unknown" or not isinstance(value, dict):
        return []
    point = sufficiency_point(entry.entry_id, year, value.get("percent"), value.get("surplus_percent"), now, prefix)
    return [point] if point is not None else []


async def _collect_season(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime, prefix: str) -> list[WritePoint]:
    """Stage C2: the season mode recommendation (service ``recommend_season_mode``; module C); unknown is skipped."""
    response = await _call(hass, "recommend_season_mode", {"entry_id": entry.entry_id})
    value = response.get("value") if response else None
    if not response or response.get("status") == "unknown" or not isinstance(value, dict):
        return []
    point = season_point(
        entry.entry_id, value.get("season_mode_id") or None, value.get("current_mode_id"), value.get("changed"),
        value.get("pending_mode_id"), now, prefix,
    )  # fmt: skip
    return [point] if point is not None else []


async def _collect_tank_change(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime, zone: Any, prefix: str) -> list[WritePoint]:
    """Stage C2: the tank change advice of every active circuit (service ``advise_tank_change``; module D); unknown is skipped. The
    due date is the local day the interval is reached (stable from hour to hour, unlike the days left)."""
    points: list[WritePoint] = []
    circuits = [c for c in entry.runtime_data.repository.list(Circuit) if isinstance(c, Circuit) and not c.archived]
    for circuit in circuits:
        response = await _call(hass, "advise_tank_change", {"entry_id": entry.entry_id, "circuit": circuit.id})
        value = response.get("value") if response else None
        if not response or response.get("status") == "unknown" or not isinstance(value, dict):
            continue
        remaining = value.get("days_remaining")
        due = (now + timedelta(days=float(remaining))).astimezone(zone).date() if isinstance(remaining, int | float) else None
        point = tank_change_point(
            entry.entry_id, circuit.id, value.get("advice"), value.get("change_recommended"), value.get("trigger"), due, now, prefix
        )
        if point is not None:
            points.append(point)
    return points


async def async_collect(
    hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime, prefix: str = DEFAULT_MEASUREMENT_PREFIX,
    unscoped: list[str] | None = None,
) -> list[WritePoint]:
    """The fixed set of points: climate numbers, collector yield, self-sufficiency and (stage C2) the season and tank change
    recommendations. A part that fails or is unknown is left out."""
    from .services.common import _site  # noqa: PLC0415 - the services package imports this layer's neighbours

    zone = (await _site(hass, entry))[3]
    points: list[WritePoint] = []
    for part in (
        lambda: _collect_climate(hass, entry, now, zone, prefix),
        lambda: _collect_yield(hass, entry, prefix, unscoped),
        lambda: _collect_sufficiency(hass, entry, now, zone, prefix),
        lambda: _collect_season(hass, entry, now, prefix),
        lambda: _collect_tank_change(hass, entry, now, zone, prefix),
    ):
        try:
            points.extend(await part())
        except Exception:  # noqa: BLE001 - one failed part must not stop the others
            LOGGER.debug("InfluxDB writer: a part of the values could not be computed", exc_info=True)
    return points


async def async_write_influx(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime | None = None) -> str:
    """One scheduler step of a greenhouse entry: compute the fixed set at most once per clock hour, only when switched on, and
    send the values that changed (stage Q).

    Returns ``disabled`` (switch off or no InfluxDB: nothing was computed or sent), ``demo``, ``refused``, ``not_due``,
    ``busy``, ``nothing`` (no value known), ``unchanged`` (every value as last written: no request), ``written`` or ``failed``.
    """
    now = now or dt_util.utcnow()
    data = entry.runtime_data
    writer: InfluxWriter | None = getattr(data, "influx_writer", None)
    if data.entry_type != ENTRY_TYPE_GREENHOUSE or writer is None or not writer.enabled:
        return "disabled"
    if demo_active(hass, entry):
        writer.status.last_skipped = "demo"
        writer.sink.drain()  # never kept for a later hour
        return "demo"
    if simulation_mode_on(entry.options):  # stage C2: nothing leaves the integration in simulation mode
        writer.status.last_skipped = "simulation"
        writer.sink.drain()
        return "simulation"
    if writer.refused:
        return "refused"
    if not writer.ready(now):
        return "not_due"
    if writer.busy:
        return "busy"
    writer.busy = True
    try:
        unscoped: list[str] = []
        points = await async_collect(hass, entry, now, writer.prefix, unscoped)
        writer.unscoped_heat_systems = len(unscoped)
        points.extend(writer.sink.drain())  # stage C2: the values the modules handed to Interfaces.time_series_sink
        return await writer.async_write(points, now)
    finally:
        writer.busy = False

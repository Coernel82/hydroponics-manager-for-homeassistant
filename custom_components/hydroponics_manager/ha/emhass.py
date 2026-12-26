"""EMHASS (stage E1), Home Assistant side: the load each light zone offers, the plan read back for the light control.

The integration never calls EMHASS and never changes its configuration (owner decision 2026-11-05). Here:

- ``EmhassOffers`` computes, every ``OFFER_REFRESH_MINUTES`` (developer default), the load of every light zone that has an EMHASS
  setting (``core/modules/e_lighting.emhass_load``: the DLI fill hours of the day minus the lamp hours already run, the lit window,
  the nominal power) and keeps it in ``EntryData.emhass_offers``; the load sensors (``ha/sensor.py``) publish it. Real data only:
  a demo world gets no controller and no sensor.
- ``follow_plans`` reads, for the light control, the assigned EMHASS plan sensor (and the optional status sensor) of every zone
  whose follow mode is on, as plain snapshots, and asks ``core/emhass.follow_plan`` whether the plan can be followed now.
- Stage E2: the electric heaters of the greenhouse (``core/emhass_heater.heater_sources``) with an EMHASS setting
  (``Greenhouse.emhass_heaters``): their thermal parameters (``async_heater_thermals``; the night-cooling calibration is cached for
  ``CALIBRATION_REFRESH``) are computed with the offers and kept in ``EntryData.emhass_heaters`` for the heater sensors; the band
  (``heater_band``), the start temperature and the plan (``heater_follow``) are read for the heater control.

Read only: nothing here switches anything (the executor ``ha/light_control.py`` stays the only module that does).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from ..const import CONF_ENTRY_TYPE, DOMAIN, ENTRY_TYPE_HEAT_SYSTEM, LOGGER, module_enabled
from ..core.emhass import OFFER_MAX_AGE, OFFER_REFRESH_MINUTES, EntitySnapshot, ZoneLoad, follow_plan
from ..core.emhass_heater import (
    CALIBRATION_DAYS,
    CALIBRATION_REFRESH,
    HORIZON_HOURS,
    Band,
    HeaterSource,
    HeaterThermal,
    cooling_constant,
    crop_limits,
    greenhouse_plantings,
    heater_sources,
    heating_rate,
    hourly_values,
    outdoor_forecast,
    set_temperature,
    temperature_band,
)
from ..core.interfaces import Interfaces
from ..core.light_control import FollowPlan
from ..core.model.circuit import MeasuredQuantity, SensorAssignment
from ..core.model.greenhouse import EmhassHeater, Greenhouse, HeatingZone
from ..core.model.planting import Planting
from ..core.model.lighting import AssignmentKind, GrowLight, LightZone
from ..core.modules import ALL_MODULES, ModuleContext
from ..core.open_meteo import OpenMeteoHourly, OpenMeteoIrradiance
from ..core.repository import Repository
from ..core.sensors import find_assignment
from ..core.status import Result
from ..core.texts import Note, note
from ..core.units import UnitError, convert
from .climate import home_site
from .data import HydroponicsConfigEntry
from .timeseries import HistorySource

__all__ = [
    "EmhassOffers",
    "async_heater_thermals",
    "async_offers",
    "emhass_heaters",
    "greenhouse_of",
    "heat_repositories",
    "heater_assignment",
    "heater_band",
    "heater_entity_id",
    "heater_follow",
    "heater_start_temperature",
    "heater_unique_id",
    "async_setup_emhass",
    "emhass_zones",
    "follow_plans",
    "load_entity_id",
    "load_unique_id",
    "signal_emhass_updated",
    "zone_assignment",
    "zone_lights",
]

_SIGNAL = f"{DOMAIN}_emhass_updated_{{}}"


def signal_emhass_updated(entry_id: str) -> str:
    """The dispatcher signal sent when the offers of an entry were computed again."""
    return _SIGNAL.format(entry_id)


def load_unique_id(entry_id: str, zone_id: str) -> str:
    """The unique id of the load sensor of a light zone (module E, ``ha/entities.entity_module``)."""
    return f"{entry_id}_emhass_load_{zone_id}"


def load_entity_id(hass: HomeAssistant, entry_id: str, zone_id: str) -> str | None:
    """The entity id of the load sensor of a zone, ``None`` while it is not registered (not created yet, module E off) or the
    registry cannot be read (a read-only answer must never fail on it)."""
    try:
        return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, load_unique_id(entry_id, zone_id))
    except Exception:  # noqa: BLE001 - only a display value
        return None


def emhass_zones(repo: Repository) -> list[LightZone]:
    """The active light zones that have an EMHASS setting."""
    return [z for z in repo.list(LightZone) if isinstance(z, LightZone) and not z.archived and z.emhass is not None]


def zone_lights(repo: Repository, zone: LightZone) -> list[GrowLight]:
    """The active grow lights of a zone (its member list or their own assignment), as module E reads them."""
    return [
        g for g in repo.list(GrowLight)
        if isinstance(g, GrowLight) and not g.archived and (g.id in zone.grow_light_ids or (g.assignment_kind is AssignmentKind.LIGHT_ZONE and g.assignment_id == zone.id))
    ]  # fmt: skip


def zone_assignment(repo: Repository, zone_id: str, quantity: MeasuredQuantity) -> SensorAssignment | None:
    """The active assignment of ``quantity`` with exactly this light zone as its scope. Never the greenhouse-wide one: two zones
    must never share a plan."""
    return next(
        (
            a for a in repo.list(SensorAssignment)
            if isinstance(a, SensorAssignment) and a.quantity is quantity and a.scope_kind == "light_zone" and a.scope_id == zone_id
        ),
        None,
    )  # fmt: skip


def _snapshot(hass: HomeAssistant, entity_id: str) -> EntitySnapshot:
    state = hass.states.get(entity_id)
    if state is None:
        return EntitySnapshot(entity_id, None)
    return EntitySnapshot(entity_id, state.state, dict(state.attributes), state.last_updated)


def follow_plans(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime) -> dict[str, FollowPlan]:
    """Zone id -> what its EMHASS plan says now, for every zone whose follow mode is on (read only).

    The plan is followed only while the integration's own offer for the zone is known and at most ``OFFER_MAX_AGE`` old (a zone
    whose hours are not known must not be switched by a plan made from no offer).
    """
    data = entry.runtime_data
    repo = data.repository
    offers: dict[str, ZoneLoad] = data.emhass_offers or {}
    found: dict[str, FollowPlan] = {}
    for zone in emhass_zones(repo):
        if zone.emhass is None or not zone.emhass.follow:
            continue
        plan = zone_assignment(repo, zone.id, MeasuredQuantity.EMHASS_PLAN)
        status = zone_assignment(repo, zone.id, MeasuredQuantity.EMHASS_STATUS)
        offer = offers.get(zone.id)
        known = offer is not None and offer.usable and now - offer.computed_at <= OFFER_MAX_AGE
        found[zone.id] = follow_plan(
            now, _snapshot(hass, plan.entity_id) if plan else None, _snapshot(hass, status.entity_id) if status else None,
            offer_known=known,
        )  # fmt: skip
    return found


async def _async_irradiance(hass: HomeAssistant, entry: HydroponicsConfigEntry, start: datetime, end: datetime) -> Any:
    """Hourly global irradiance (horizontal) from Open-Meteo for ``[start, end)`` (cached by the prefetch), else ``None``."""
    from .services.common import _fetcher, _prefetch_json, _site  # noqa: PLC0415 - the services package imports this module

    latitude, longitude, _elevation, _zone = await _site(hass, entry)
    url = OpenMeteoIrradiance.build_url(latitude, longitude, 0.0, 180.0, start, end)
    forecast = OpenMeteoIrradiance(_fetcher(await _prefetch_json(hass, url))).forecast(latitude, longitude, 0.0, 180.0, start, end)
    return forecast.value


async def async_offers(
    hass: HomeAssistant, entry: HydroponicsConfigEntry, zone_ids: Iterable[str], now: datetime, global_repository: Any = None
) -> dict[str, Result[ZoneLoad]]:
    """The load of each zone now (``LightingModule.emhass_load``), read with the history of the zone lamps' entities.

    The lamp entities are read as on/off states (transient assignments, never stored); the daylight of the DLI fill comes from the
    zone's sensors and the Open-Meteo irradiance of yesterday, today and tomorrow. Read only.
    """
    data = entry.runtime_data
    repo = data.repository
    ids = list(dict.fromkeys(zone_ids))
    lamps = {g.entity_id for z in repo.list(LightZone) if isinstance(z, LightZone) and z.id in ids for g in zone_lights(repo, z) if g.entity_id}
    assignments = [a for a in repo.list(SensorAssignment) if isinstance(a, SensorAssignment)]
    assignments += [
        SensorAssignment(name=f"lamp {entity_id}", quantity=MeasuredQuantity.HEATING_STATE, entity_id=entity_id, input_unit="state")
        for entity_id in sorted(lamps)
    ]  # stage E1: the lamps' on/off history, read as 1/0 like a heating state
    source = HistorySource(hass, assignments, getattr(data, "influx", None))
    tz = dt_util.get_default_time_zone()
    local = now.astimezone(tz)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        irradiance = await _async_irradiance(hass, entry, midnight - timedelta(days=1), midnight + timedelta(days=2))
    except Exception:  # noqa: BLE001 - without a forecast the DLI fill says what is missing
        LOGGER.debug("No irradiance forecast for the EMHASS offers of %s", entry.title, exc_info=True)
        irradiance = None
    module = ALL_MODULES["E"](
        ModuleContext(
            repository=repo, interfaces=Interfaces(time_series_source=source),
            global_repository=global_repository or hass.data[DOMAIN].repository, site=home_site(hass), timezone=tz,
        )
    )  # fmt: skip

    def run() -> dict[str, Result[ZoneLoad]]:
        return {zone_id: module.emhass_load(zone_id, now, irradiance=irradiance, tz=tz) for zone_id in ids}  # type: ignore[attr-defined]

    if source.available:
        return await source.async_run(run)
    return await hass.async_add_executor_job(run)


class EmhassOffers:
    """Computes the offers of the light zones with an EMHASS setting of one greenhouse entry and tells the load sensors."""

    def __init__(self, hass: HomeAssistant, entry: HydroponicsConfigEntry) -> None:
        """Keep Home Assistant and the entry; nothing runs until ``start``."""
        self._hass = hass
        self._entry = entry
        self.last_run: datetime | None = None
        self.last_error: str | None = None
        self.last_heater_error: str | None = None

    @callback
    def start(self) -> None:
        """Arm the periodic computation (cancelled on unload) and compute once now."""
        entry = self._entry
        entry.async_on_unload(
            async_track_time_interval(
                self._hass, self._on_tick, timedelta(minutes=OFFER_REFRESH_MINUTES),
                name=f"{DOMAIN} emhass offers {entry.entry_id}", cancel_on_shutdown=True,
            )
        )  # fmt: skip
        self.request_refresh()

    @callback
    def request_refresh(self) -> None:
        """Compute again soon (after a setting changed)."""
        self._entry.async_create_background_task(self._hass, self.refresh(), f"{DOMAIN} emhass offers {self._entry.entry_id}")

    async def _on_tick(self, _now: datetime) -> None:
        await self.refresh()

    async def refresh(self) -> None:
        """Compute the offers (and, stage E2, the heaters' thermal loads) and send the signal; never raises (the old offers age out
        after ``OFFER_MAX_AGE``)."""
        data = self._entry.runtime_data
        await self._refresh_heaters()
        zones = emhass_zones(data.repository)
        if not zones or not module_enabled(self._entry.options, "E"):
            data.emhass_offers = {}
            async_dispatcher_send(self._hass, signal_emhass_updated(self._entry.entry_id))
            return
        now = dt_util.now()
        try:
            results = await async_offers(self._hass, self._entry, [z.id for z in zones], now)
        except Exception as err:  # noqa: BLE001 - a failed computation must never break Home Assistant
            if self.last_error != str(err):
                LOGGER.exception("The EMHASS offers of %s could not be computed", self._entry.title)
            self.last_error = str(err)
            return
        self.last_error = None
        self.last_run = now
        data.emhass_offers = {zone_id: result.value for zone_id, result in results.items() if result.value is not None}
        async_dispatcher_send(self._hass, signal_emhass_updated(self._entry.entry_id))

    async def _refresh_heaters(self) -> None:
        """Stage E2: the thermal loads of the heaters with an EMHASS setting (module L); never raises."""
        data = self._entry.runtime_data
        if not emhass_heaters(self._entry) or not module_enabled(self._entry.options, "L"):
            data.emhass_heaters = {}
            return
        try:
            data.emhass_heaters = await async_heater_thermals(self._hass, self._entry, dt_util.now())
        except Exception as err:  # noqa: BLE001 - a failed computation must never break Home Assistant
            if self.last_heater_error != str(err):
                LOGGER.exception("The EMHASS heater parameters of %s could not be computed", self._entry.title)
            self.last_heater_error = str(err)
            return
        self.last_heater_error = None


@callback
def async_setup_emhass(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> None:
    """Create the offer computation of a greenhouse entry (never for the demo world)."""
    data = entry.runtime_data
    if data.is_demo:
        return
    controller = EmhassOffers(hass, entry)
    data.emhass = controller
    controller.start()


# ---- stage E2: the electric heaters --------------------------------------------------------------------------------------------


def heater_unique_id(entry_id: str, key: str) -> str:
    """The unique id of the heater sensor of a heat source (module L, ``ha/entities.entity_module``)."""
    return f"{entry_id}_emhass_heater_{key}"


def heater_entity_id(hass: HomeAssistant, entry_id: str, key: str) -> str | None:
    """The entity id of the heater sensor, ``None`` while it is not registered (or the registry cannot be read)."""
    try:
        return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, heater_unique_id(entry_id, key))
    except Exception:  # noqa: BLE001 - only a display value
        return None


def greenhouse_of(entry: HydroponicsConfigEntry) -> Greenhouse | None:
    """The greenhouse record of a greenhouse entry (``None`` for another entry)."""
    data = entry.runtime_data
    return next((g for g in data.repository.list(Greenhouse) if isinstance(g, Greenhouse) and g.id == data.greenhouse_id), None)


def emhass_heaters(entry: HydroponicsConfigEntry) -> dict[str, EmhassHeater]:
    """Heat source key -> its EMHASS setting (``Greenhouse.emhass_heaters``)."""
    greenhouse = greenhouse_of(entry)
    return dict(greenhouse.emhass_heaters or {}) if greenhouse is not None else {}


def heat_repositories(hass: HomeAssistant, entries: Iterable[Any] | None = None) -> list[tuple[str, Repository]]:
    """``(entry id, repository)`` of every loaded heat-system entry among ``entries`` (default: the real entries)."""
    found = []
    for item in entries if entries is not None else hass.config_entries.async_entries(DOMAIN):
        if item.state is ConfigEntryState.LOADED and item.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_HEAT_SYSTEM:
            found.append((item.entry_id, item.runtime_data.repository))
    return found


def heater_assignment(repo: Repository, key: str, quantity: MeasuredQuantity) -> SensorAssignment | None:
    """The active assignment of ``quantity`` with exactly this heater as its scope (never a greenhouse-wide one)."""
    return next(
        (
            a for a in repo.list(SensorAssignment)
            if isinstance(a, SensorAssignment) and a.quantity is quantity and a.scope_kind == "heater" and a.scope_id == key
        ),
        None,
    )  # fmt: skip


def heater_start_temperature(hass: HomeAssistant, repo: Repository, key: str) -> tuple[float | None, str | None, str | None, list[Note]]:
    """The start temperature now (degC), its entity, its origin (``heater`` or ``greenhouse_air``) and notes.

    The heater's own sensor (quantity ``heater_temperature``, scope ``heater``) first; without one the greenhouse-wide air
    temperature (said in a note, never silently). Read from the current state only.
    """
    notes: list[Note] = []
    assignment, origin = heater_assignment(repo, key, MeasuredQuantity.HEATER_TEMPERATURE), "heater"
    if assignment is None:
        assignment, origin = find_assignment(repo, MeasuredQuantity.AIR_TEMPERATURE), "greenhouse_air"
        if assignment is None:
            return None, None, None, [note("emhass.heater_start_unknown")]
        notes.append(note("emhass.heater_start_greenhouse_air", entity=assignment.entity_id))
    state = hass.states.get(assignment.entity_id)
    if state is None or state.state in ("unavailable", "unknown"):
        notes.append(note("emhass.heater_start_entity_unavailable", entity=assignment.entity_id, state=state.state if state else "-"))
        return None, assignment.entity_id, origin, notes
    try:
        value = convert(float(state.state), assignment.input_unit, "temperature")
    except (TypeError, ValueError, UnitError):
        notes.append(note("emhass.heater_start_entity_unavailable", entity=assignment.entity_id, state=state.state))
        return None, assignment.entity_id, origin, notes
    return value, assignment.entity_id, origin, notes


def heater_band(entry: HydroponicsConfigEntry, glob: Repository, heat: list[tuple[str, Repository]], now: datetime) -> Band:
    """The band of the heaters of a greenhouse now: the set temperature in force, the frost limit and the maximum of the crops
    standing in it (``core/emhass_heater.temperature_band``). The same for every heater of the greenhouse."""
    repo = entry.runtime_data.repository
    greenhouse = greenhouse_of(entry)
    plantings = greenhouse_plantings(repo, glob, now)
    varieties = {p.id: p.variety for p in repo.list(Planting) if isinstance(p, Planting)}
    frost, maximum, notes = crop_limits(glob, plantings, varieties)
    zones = [z for z in repo.list(HeatingZone) if isinstance(z, HeatingZone)]
    setting = set_temperature(entry.entry_id, greenhouse, [r for _, r in heat], zones)
    band = temperature_band(setting, frost, maximum, no_crop=not plantings)
    return dataclasses.replace(band, notes=(*band.notes, *notes)) if notes else band


async def _async_calibration(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime) -> tuple[Any, list[Any]]:
    """The cached night-cooling calibration of the greenhouse (computed again after ``CALIBRATION_REFRESH``)."""
    from .services.envelope import async_night_calibration  # noqa: PLC0415 - the services package imports this module

    data = entry.runtime_data
    cached = data.emhass_calibration
    if cached is not None and now - cached[0] < CALIBRATION_REFRESH:
        return cached[1], cached[2]
    greenhouse = greenhouse_of(entry)
    capacity = greenhouse.effective_heat_capacity_wh_per_k if greenhouse is not None else None
    result, notes, _source = await async_night_calibration(hass, entry, CALIBRATION_DAYS, capacity)
    if not data.is_demo:
        data.emhass_calibration = (now, result, notes)  # the demo world is built fresh and never caches
    return result, notes


async def _async_outdoor(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime) -> tuple[Any, list[Any]]:
    """The hourly Open-Meteo forecast block of the greenhouse site (cached by the prefetch), else ``None`` with the causes."""
    from .services.common import _fetcher, _prefetch_json, _site  # noqa: PLC0415 - the services package imports this module

    latitude, longitude, _elevation, _zone = await _site(hass, entry)
    url = OpenMeteoHourly.forecast_url(latitude, longitude, now.astimezone(dt_util.UTC).date(), 3)
    result = OpenMeteoHourly(_fetcher(await _prefetch_json(hass, url))).get(url)
    return result.value, list(result.causes)


async def async_heater_thermals(
    hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime, *, keys: Iterable[str] | None = None,
    global_repository: Any = None, entries: Iterable[Any] | None = None,
) -> dict[str, HeaterThermal]:
    """The thermal load of every heater with an EMHASS setting (or of ``keys``) of a greenhouse entry now. Read only.

    ``global_repository`` and ``entries`` are the world of a service call (default: the real data).
    """
    from .services.common import _envelope_of  # noqa: PLC0415 - the services package imports this module

    data = entry.runtime_data
    repo = data.repository
    glob = global_repository or hass.data[DOMAIN].repository
    heat = heat_repositories(hass, entries)
    greenhouse = greenhouse_of(entry)
    sources, source_notes = heater_sources(entry.entry_id, greenhouse, heat)
    by_key: dict[str, HeaterSource] = {h.key: h for h in sources}
    wanted = [k for k in (list(keys) if keys is not None else list(emhass_heaters(entry))) if k in by_key]
    if not wanted:
        return {}
    tz = dt_util.get_default_time_zone()
    band = heater_band(entry, glob, heat, now)
    calibration, calibration_notes = await _async_calibration(hass, entry, now)
    envelope = _envelope_of(hass, entry)[0].value
    h_used = envelope.h_used if envelope is not None else None
    h_value = (h_used.high if h_used.high is not None else h_used.low) if h_used is not None else None
    h_origin = None
    if h_value is not None and envelope is not None:
        h_origin = "envelope_upper" if envelope.h_used_origin == "envelope" else envelope.h_used_origin
    capacity = greenhouse.effective_heat_capacity_wh_per_k if greenhouse is not None else None
    fit_missing = calibration is not None and (calibration.value is None or calibration.value.fit is None)
    causes = list(calibration.causes) if fit_missing else ([] if calibration is not None else calibration_notes)
    cooling = cooling_constant(calibration.value if calibration is not None else None, causes, h_value, h_origin, capacity)
    try:
        block, outdoor_causes = await _async_outdoor(hass, entry, now)
    except Exception as err:  # noqa: BLE001 - without a forecast the attribute stays empty and says why
        LOGGER.debug("No outdoor forecast for the EMHASS heaters of %s", entry.title, exc_info=True)
        block, outdoor_causes = None, [note("misc.open_meteo_request_failed", name=type(err).__name__)]
    outdoor = tuple(outdoor_forecast(block, now, tz, HORIZON_HOURS))
    found: dict[str, HeaterThermal] = {}
    for key in wanted:
        source = by_key[key]
        start, entity, origin, notes = heater_start_temperature(hass, repo, key)
        extra = [*source_notes, *notes, note("emhass.heater_cooling_rule"), note("emhass.heater_thermal_inertia_left_out")]
        if not outdoor:
            extra.append(note("emhass.heater_forecast_unknown", causes=outdoor_causes or ["-"]))
        extra.append(note("emhass.heater_energy_meter", entity=source.meter_entity_id) if source.meter_entity_id else note("emhass.heater_energy_unknown"))
        complete = band.minimum is not None and band.maximum is not None
        found[key] = HeaterThermal(
            key=key, name=source.name, computed_at=now, source=source, heating_rate=heating_rate(source.power_w, capacity),
            cooling_constant=cooling, start_temperature=round(start, 2) if start is not None else None, start_entity_id=entity,
            start_origin=origin, band=band,
            min_temperatures=tuple(hourly_values(now, tz, band.minimum)) if complete else (),
            max_temperatures=tuple(hourly_values(now, tz, band.maximum)) if complete else (),
            outdoor_temperatures=outdoor, notes=tuple(extra),
        )  # fmt: skip
    return found


def heater_follow(hass: HomeAssistant, entry: HydroponicsConfigEntry, key: str, now: datetime) -> FollowPlan | None:
    """What the EMHASS plan of a heater says now, ``None`` while its follow mode is off (read only).

    The plan is followed only while the integration's own thermal load of the heater is known, usable and at most
    ``OFFER_MAX_AGE`` old (a plan made from no parameters must not switch the heater).
    """
    setting = emhass_heaters(entry).get(key)
    if setting is None or not setting.follow:
        return None
    repo = entry.runtime_data.repository
    plan = heater_assignment(repo, key, MeasuredQuantity.EMHASS_PLAN)
    if plan is None:
        return FollowPlan(False, note("emhass.heater_plan_not_assigned"))
    status = heater_assignment(repo, key, MeasuredQuantity.EMHASS_STATUS)
    found = follow_plan(now, _snapshot(hass, plan.entity_id), _snapshot(hass, status.entity_id) if status else None)
    thermal = (entry.runtime_data.emhass_heaters or {}).get(key)
    known = thermal is not None and thermal.usable and now - thermal.computed_at <= OFFER_MAX_AGE
    if found.fresh and not known:
        return FollowPlan(False, note("emhass.heater_params_unknown"))
    return found

"""Climate check of the planting assistant (stages W3-F2, W3-F3): a crop's outlook, the settings, cold nights for plantings.

Thin wrappers around ``core/climate_check.py``; the outside data come from ``ha/climate.py`` (hourly forecast and the
stored hourly archive climatology of the Home Assistant location). Global (the household): a call without ``entry_id``
checks the first greenhouse entry; in the demo world the demo's greenhouse (its outside data are the real site's). The
hourly simulation runs in an executor thread.
"""

import dataclasses
from datetime import datetime, timedelta
from typing import Any

import probatio as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import CONF_ENTRY_TYPE, ENTRY_TYPE_GREENHOUSE
from ...core.climate_check import (
    FLOAT_SETTINGS,
    SETTING_LIMITS,
    GreenhouseThermal,
    StartWindow,
    check_window,
    crop_needs,
    planting_risks,
    settings_of,
    verdict,
)
from ...core.crop_values import effective_crop
from ...core.errors import NotFound
from ...core.model.assistant import ClimateCheckSettings
from ...core.model.crops import Crop
from ...core.model.planting import Planting, PlantingEventKind
from ...core.open_meteo import ATTRIBUTION
from ...core.planting_plan import derive_planned_dates, first_start
from ...core.serde import to_dict
from ..climate import archive_meta, async_climate_inputs, stored_archive
from .common import (
    _NAME,
    _season_mode_name,
    ATTR_CLEAR,
    ATTR_CROP,
    ATTR_ENTRY_ID,
    ATTR_PLANTING_ID,
    ATTR_START,
    ATTR_START_EVENT,
    ATTR_VARIETY,
    _crop_names,
    _entries,
    _global,
    _resolve,
    _resolve_variety,
    _service_error,
    _settings_rows,
    _site,
    async_climate_context,
    climate_meta,
)
from ...core.texts import note

ATTR_REFRESH = "refresh"

CLIMATE_CHECK_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CROP): _NAME,
        vol.Optional(ATTR_VARIETY): _NAME,
        # the start in the slot (local day); omitted: today
        vol.Optional(ATTR_START): cv.date,
        vol.Optional(ATTR_START_EVENT, default=PlantingEventKind.TRANSPLANTING.value): vol.In(
            [PlantingEventKind.TRANSPLANTING.value, PlantingEventKind.SOWING.value]
        ),
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        # a planting of the entry: its crop, variety, planned start and first harvest are checked
        vol.Optional(ATTR_PLANTING_ID): cv.string,
        # stage W3-F3: check under open-air conditions (inside = outside, no envelope, no heating) for comparison
        vol.Optional("field", default=False): cv.boolean,
    }
)


def _setting(name: str) -> Any:
    low, high = SETTING_LIMITS[name]
    kind = float if name in FLOAT_SETTINGS else int
    return vol.All(vol.Coerce(kind), vol.Range(min=kind(low), max=kind(high)))


SET_CLIMATE_SETTINGS_SCHEMA = vol.Schema(
    {
        **{vol.Optional(name): _setting(name) for name in SETTING_LIMITS},
        # names whose own value is removed (the developer default applies again); "all" removes every own value
        vol.Optional(ATTR_CLEAR, default=list): [vol.In([*SETTING_LIMITS, "all"])],
        # fetch the archive again now (one request), also when it is not due
        vol.Optional(ATTR_REFRESH, default=False): cv.boolean,
    }
)

CLIMATE_RISKS_SCHEMA = vol.Schema({vol.Optional(ATTR_ENTRY_ID): cv.string})

_MODEL_NOTES = (
    note("climate.inside_temperature_hourly_one_node"),
    note("climate.solar_gain_g_x_plane"),
    note("climate.outdoor_temperature_sensor_s_history"),
)


def model_assumptions(thermal: GreenhouseThermal | None, settings: Any) -> list[str]:
    """What the hourly model of this greenhouse assumes: C, the faces without g and the approximated g values."""
    if thermal is None:
        return []
    if thermal.field:
        return [note("climate.open_air_conditions")]
    out = []
    capacity = thermal.capacity
    if capacity is None or capacity.value is None:
        out.append(note("climate.heat_capacity_unknown"))
    elif capacity.origin == "own":
        out.append(note("climate.heat_capacity_own", value=capacity.value))
    else:
        out.append(note("climate.heat_capacity_estimate", value=capacity.value))
        out.extend(capacity.assumptions)
    approx = [f.key for f in thermal.faces if f.g_origin == "light_approximation"]
    if approx:
        out.append(note("climate.g_approximated_by_light_transmission", faces=", ".join(approx)))
    _faces, unknown = thermal.solar()
    if unknown:
        out.append(note("climate.faces_without_g", faces=", ".join(unknown)))
    out.append(note("climate.albedo_ventilation_default", albedo=settings.albedo, vent_default_c=settings.vent_default_c))
    return out


def _greenhouse_entry_id(hass: HomeAssistant, given: str | None) -> str | None:
    greenhouses = [e for e in _entries(hass) if e.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_GREENHOUSE]
    if given:
        if not any(e.entry_id == given for e in greenhouses):
            raise _service_error("entry_not_found", target=given)
        return given
    return greenhouses[0].entry_id if greenhouses else None


def _entry_repo(hass: HomeAssistant, entry_id: str | None) -> Any:
    found = next((e for e in _entries(hass) if e.entry_id == entry_id), None)
    return found.runtime_data.repository if found is not None else None


async def _async_climate_check(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:  # noqa: C901
    """The climate outlook of a crop (or a planting) in a greenhouse: per day of its window the outside minimum and
    the inside values per gate with their status, the earliest start without and with the heating, the reason, the
    heating power needed, slow growth, and the basis (sources, settings, archive). Read-only."""
    glob = _global(hass).repository
    entry_id = _greenhouse_entry_id(hass, call.data.get(ATTR_ENTRY_ID))
    zone = (await _site(hass, None))[3]
    today = dt_util.now().astimezone(zone).date()
    planting: Planting | None = None
    if ATTR_PLANTING_ID in call.data:
        repo = _entry_repo(hass, entry_id)
        try:
            found = repo.get(Planting, call.data[ATTR_PLANTING_ID]) if repo is not None else None
        except NotFound:
            found = None
        if not isinstance(found, Planting):
            raise NotFound("not_found", kind="Planting", id=call.data[ATTR_PLANTING_ID])
        planting = found
        crop = glob.get(Crop, planting.crop_id)
        variety = planting.variety
    elif ATTR_CROP in call.data:
        crop = _resolve(glob, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
        chosen = _resolve_variety(hass, crop, call.data.get(ATTR_VARIETY))
        variety = chosen.id if chosen is not None else None
    else:
        raise _service_error("climate_crop_or_planting")
    event = PlantingEventKind(call.data[ATTR_START_EVENT])
    if planting is not None:
        repo = _entry_repo(hass, entry_id)
        started = first_start(repo, planting.id) or planting.planned_transplanting or planting.planned_sowing
        start_day = started.astimezone(zone).date() if started is not None else today
        harvest = planting.planned_first_harvest
        days = round((harvest - started).total_seconds() / 86400) if harvest is not None and started is not None else None
        event = planting.start_event or event
    else:
        start_day = call.data.get(ATTR_START) or today
        reference = datetime.combine(start_day, datetime.min.time(), tzinfo=zone)
        dates, _ = derive_planned_dates(effective_crop(glob, crop, variety), reference, event)  # type: ignore[arg-type]
        days = round((dates.first_harvest - reference).total_seconds() / 86400) if dates.first_harvest else None
    context = await async_climate_context(hass)
    needs = crop_needs(glob, crop, variety)  # type: ignore[arg-type]
    window = StartWindow(start_day, days, event is PlantingEventKind.SOWING)
    thermal = GreenhouseThermal.field_conditions() if call.data["field"] else context.thermal(entry_id)

    def run() -> tuple[Any, Any]:
        found = verdict(needs, window, context, entry_id, start_day + timedelta(days=365), thermal)
        check = check_window(needs, window, context, thermal) if thermal is not None else None
        return found, check

    found, check = await hass.async_add_executor_job(run)
    forecast = context.inputs.forecast
    outlook = []
    for day in forecast.dates if forecast is not None else []:  # type: ignore[union-attr]
        hours = forecast.day(day)  # type: ignore[union-attr]
        if hours is not None:
            outlook.append({"day": day.isoformat(), "min": round(hours.min_temp, 1), "mean": round(hours.mean_temp, 1)})
    assumptions = [*_MODEL_NOTES, *model_assumptions(thermal, context.inputs.settings), *needs.basis]
    if days is None:
        assumptions.append(note("climate.first_harvest_unknown_frost_checked"))
    if needs.vent_c is None:
        assumptions.append(note(
            "climate.ventilation_from_degc_developer_default",
            vent_default_c=context.inputs.settings.vent_default_c,
        ))
    if thermal is not None and thermal.heating.state == "set" and thermal.heating.cap_c is not None:
        assumptions.append(note("climate.heating_holds_at_most_set", cap_c=thermal.heating.cap_c))
        if thermal.heating.cap_origin == "season_mode":  # stage Q: the value comes from the active season mode
            assumptions.append(note("climate.heating_set_from_season_mode", cap_c=thermal.heating.cap_c, mode=_season_mode_name(hass, thermal.heating.cap_mode_id)))
    if thermal is not None and thermal.heating.excluded:  # stage AV: said, never silent
        assumptions.extend(thermal.heating.excluded)
        if thermal.heating.state == "unavailable":
            assumptions.append(note("availability.climate_as_if_absent"))
    status = "unknown" if found.status == "unknown" else "estimated"
    return {
        "status": status,
        "value": {
            "crop_id": crop.id, "variety_id": variety, "planting_id": planting.id if planting else None, "entry_id": entry_id,
            "start": start_day.isoformat(), "start_event": event.value, "days_to_first_harvest": days,
            "field": call.data["field"],
            "verdict": to_dict(found), "needs": {**to_dict(needs), "unchecked": list(needs.unchecked(window.sown_in_slot))},
            "window": to_dict(check.days) if check is not None else [], "needed_power_w": found.needed_power_w,
            "outlook": outlook,
            "greenhouse": to_dict(thermal) if thermal is not None else None,
        },
        "assumptions": assumptions,
        "causes": list(found.causes),
        "climate": climate_meta(hass, context),
        "attribution": ATTRIBUTION,
    }  # fmt: skip


async def _async_set_climate_settings(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set or clear the household's own values of the climate check (the developer defaults apply where none is set);
    ``refresh`` fetches the archive again now (one request)."""
    global_data = _global(hass)
    glob = global_data.repository
    _settings, _origins, record = settings_of(glob)
    given = {name: call.data[name] for name in SETTING_LIMITS if name in call.data}
    clear = set(call.data[ATTR_CLEAR])
    if "all" in clear:
        clear = set(SETTING_LIMITS)
    if clear & set(given):
        raise _service_error("value_set_and_cleared", field=", ".join(sorted(clear & set(given))))
    if given or clear:
        values = record.overrides() if record is not None else {}
        values.update(given)
        for name in clear:
            values.pop(name, None)
        if record is None:
            glob.add(ClimateCheckSettings(name="Climate check", **values))
        else:
            fields: dict[str, Any] = dict.fromkeys(SETTING_LIMITS)
            fields.update(values)
            glob.update(dataclasses.replace(record, **fields))
        global_data.async_schedule_save()
    settings, origins, _record = settings_of(glob)
    inputs = await async_climate_inputs(hass, settings, origins, force=call.data[ATTR_REFRESH], allow_fetch=call.data[ATTR_REFRESH])
    return {
        "settings": _settings_rows(settings, origins),
        "archive": stored_archive(hass) or archive_meta(None),
        "causes": list(inputs.causes),
        "attribution": ATTRIBUTION,
    }


async def _async_climate_risks(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Cold nights of the forecast for the active plantings: per planting the first day whose pessimistic inside value
    falls below its need (frost for tender crops, the young-plant night minimum while young, the growth minimum:
    "growth stops"). Read-only."""
    glob = _global(hass).repository
    zone = (await _site(hass, None))[3]
    today = dt_util.now().astimezone(zone).date()
    context = await async_climate_context(hass)
    wanted = call.data.get(ATTR_ENTRY_ID)
    rows: list[dict[str, Any]] = []
    for entry in _entries(hass):
        if entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_GREENHOUSE or (wanted and entry.entry_id != wanted):
            continue
        if entry.state is not ConfigEntryState.LOADED:
            continue
        repo = getattr(getattr(entry, "runtime_data", None), "repository", None)
        if repo is None:
            continue
        risks = await hass.async_add_executor_job(planting_risks, glob, repo, context, context.thermal(entry.entry_id), today, zone)
        for risk in risks:
            try:
                name = repo.get(Planting, risk.planting_id).name
            except NotFound:
                name = None
            rows.append({"entry_id": entry.entry_id, "planting_name": name, **to_dict(risk)})
    known = context.inputs.forecast is not None
    return {
        "status": "estimated" if known else "unknown",
        "value": rows,
        "assumptions": [*_MODEL_NOTES, note("climate.only_forecast_days_checked")],
        "causes": [] if known else [note("climate.no_forecast"), *context.inputs.causes],
        "climate": climate_meta(hass, context),
        "attribution": ATTRIBUTION,
    }

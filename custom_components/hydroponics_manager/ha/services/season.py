"""Season and climate: modes and rules, the recommendation, planting windows and checklists (module C)."""

import dataclasses
from datetime import datetime, timedelta
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE, module_enabled
from datetime import time as dt_time

from ...core.approval import climate_coverage
from ...core.climate_check import ClimateWindows, climate_windows, crop_needs
from ...core.crop_values import effective_crop
from ...core.errors import DomainError
from ...core.model.crops import Crop
from ...core.planting_plan import derive_planned_dates
from ...core.model.planting import PlantingEventKind
from ...core.modules.c_season_climate import compare_air_temperature
from ...core.units import UnitError, convert
from ...core.model.greenhouse import (
    Greenhouse,
    SeasonChecklistRound,
    SeasonCondition,
    SeasonMode,
    SeasonOverride,
    SeasonRules,
)
from ...core.model.circuit import MeasuredQuantity
from ...core.model.lighting import LightZone
from ...core.modules import ALL_MODULES
from ...core.modules.c_season_climate import checklist_keys, last_mode_change, open_checklist_round
from ...core.open_meteo import ATTRIBUTION, OpenMeteoIrradiance, OpenMeteoTemperature
from ...core.season_defaults import SIGNALS as SEASON_SIGNALS
from ...core.season_rules import effective_rules
from ...core.season_overrides import heating_setpoint, photoperiod
from ...core.season_switch import switch_season_mode
from ...core.texts import note
from ..data import HydroponicsConfigEntry
from .common import (
    _FLOAT,
    _NAME,
    _NO_RECORDER,
    ATTR_CROP,
    ATTR_DAYS,
    ATTR_DIRECTION,
    ATTR_DONE,
    ATTR_ENABLED,
    ATTR_AIR_TEMPERATURE_MAX,
    ATTR_AIR_TEMPERATURE_MIN,
    ATTR_CLEAR,
    ATTR_ENTRY_ID,
    ATTR_FROM_PRESET,
    ATTR_ITEM,
    ATTR_LIGHT_HOURS_TARGET,
    ATTR_NAME,
    ATTR_SEASON_MODE,
    ATTR_SEASON_RULES,
    ATTR_SETPOINT_SOURCE,
    ATTR_VENTILATION_NOTE,
    _assignment_of,
    _check_name_free,
    async_climate_context,
    _commit,
    _crop_names,
    _fetcher,
    _get_active,
    _get_entry,
    _global,
    _greenhouse_id,
    _iso,
    _module_response,
    _prefetch_json,
    _recorder_module,
    _resolve,
    _result_response,
    _service_error,
    _site,
)

LIST_SEASON_RULES_SCHEMA = vol.Schema({})

_SEASON_CONDITION = vol.Schema(
    {
        vol.Required("signal"): vol.In(SEASON_SIGNALS),
        vol.Required("aggregate"): vol.In(["min", "max", "mean", "days_matching"]),
        vol.Required("window_days"): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
        vol.Required("comparator"): vol.In(["<", "<=", ">", ">="]),
        vol.Required("threshold"): _FLOAT,
        vol.Optional("min_days"): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
    }
)
SET_SEASON_RULES_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_SEASON_MODE): _NAME,
        # Omitted or empty: the stored overrides are removed and the developer defaults apply again.
        vol.Optional(ATTR_SEASON_RULES, default=dict): {
            vol.Optional("enter_conditions"): [_SEASON_CONDITION],
            vol.Optional("exit_conditions"): [_SEASON_CONDITION],
            vol.Optional("enter_combine"): vol.In(["any", "all"]),
            vol.Optional("exit_combine"): vol.In(["any", "all"]),
            vol.Optional("enter_from_mode_ids"): [cv.string],
            vol.Optional("priority"): vol.Coerce(int),
            vol.Optional("min_dwell_days"): vol.All(_FLOAT, vol.Range(min=0, max=365)),
            vol.Optional("fallback"): cv.boolean,
            vol.Optional("required_margin_k"): vol.All(_FLOAT, vol.Range(min=-20, max=40)),
        },
    }
)

RECOMMEND_SEASON_MODE_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_DAYS, default=7): vol.All(vol.Coerce(int), vol.Range(min=1, max=16))}
)

#: The setpoints of a season mode (stage PR): information and comparison values, never actuated. The bounds are plausibility
#: limits of the input, not targets. All optional; nothing is shipped without a source.
_SETPOINT_FIELDS = {
    vol.Optional(ATTR_AIR_TEMPERATURE_MIN): vol.All(_FLOAT, vol.Range(min=-50, max=60)),
    vol.Optional(ATTR_AIR_TEMPERATURE_MAX): vol.All(_FLOAT, vol.Range(min=-50, max=60)),
    vol.Optional(ATTR_LIGHT_HOURS_TARGET): vol.All(_FLOAT, vol.Range(min=0, max=24)),
    vol.Optional(ATTR_VENTILATION_NOTE): vol.All(cv.string, vol.Length(max=500)),
    vol.Optional(ATTR_SETPOINT_SOURCE): vol.All(cv.string, vol.Length(max=300)),
}
_SETPOINT_NAMES = (ATTR_AIR_TEMPERATURE_MIN, ATTR_AIR_TEMPERATURE_MAX, ATTR_LIGHT_HOURS_TARGET, ATTR_VENTILATION_NOTE, ATTR_SETPOINT_SOURCE)
CREATE_SEASON_MODE_SCHEMA = vol.Schema({vol.Required(ATTR_NAME): _NAME, vol.Optional(ATTR_FROM_PRESET): _NAME, **_SETPOINT_FIELDS})
SET_SEASON_MODE_SETPOINTS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_SEASON_MODE): _NAME,
        **_SETPOINT_FIELDS,
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In(list(_SETPOINT_NAMES))]),
    }
)
SEASON_SETPOINTS_STATUS_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})

PLANTING_WINDOWS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CROP): _NAME,
    }
)

SEASON_CHECKLIST_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_DIRECTION): vol.In(["in", "out"]),
    }
)

SET_SEASON_MODE_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_SEASON_MODE): _NAME})
SET_SEASON_AUTO_SWITCH_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_ENABLED): cv.boolean})
#: Stage Q: the two values a season mode may override per greenhouse (owner decision 2026-11-05, question 7).
_OVERRIDE_NAMES = ("heating_set_temperature_c", "photoperiod_h")
SET_SEASON_OVERRIDE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_SEASON_MODE): _NAME,
        vol.Optional("heating_set_temperature_c"): vol.All(_FLOAT, vol.Range(min=-50, max=60)),
        vol.Optional("photoperiod_h"): vol.All(_FLOAT, vol.Range(min=0, max=24)),
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In(list(_OVERRIDE_NAMES))]),
    }
)
_DIRECTION = vol.In(["in", "out"])
SET_CHECKLIST_ITEM_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_DIRECTION): _DIRECTION,
        vol.Required(ATTR_ITEM): _NAME,
        vol.Optional(ATTR_DONE, default=True): cv.boolean,
    }
)
RESET_SEASON_CHECKLIST_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_DIRECTION): _DIRECTION})


#: Developer default (stage W3-E): InfluxDB averages the outdoor temperature per hour for the season check's daily means.
OUTDOOR_MEAN_WINDOW = timedelta(hours=1)


async def async_season_result(
    hass: HomeAssistant, entry: HydroponicsConfigEntry, days: int, sources: list | None = None
) -> tuple[Any, list[str]] | None:
    """Season recommendation of a greenhouse entry and the assumptions of its forecast; ``None`` without recorder.

    Outdoor minimum and daylight forecast come from Open-Meteo (cached), sensor history from the recorder. The time of
    the last manual switch to the active mode is passed in, so the minimum dwell is enforced once it is known.
    ``sources`` (stage W3-E) receives the history source. InfluxDB delivers the outdoor temperature as hourly means
    (server-side aggregation; developer default), the recorder its raw values.
    """
    built = _recorder_module(hass, entry, "C")
    if built is None:
        return None
    module, source = built
    if hasattr(source, "aggregate"):
        source.aggregate[MeasuredQuantity.OUTDOOR_TEMPERATURE] = OUTDOOR_MEAN_WINDOW
    if sources is not None:
        sources.append(source)
    now = dt_util.utcnow()
    latitude, longitude, _elevation, zone = await _site(hass, entry)
    url = OpenMeteoTemperature.build_url(latitude, longitude, now.astimezone(zone).date(), days)
    forecast = OpenMeteoTemperature(_fetcher(await _prefetch_json(hass, url))).daily_minimum(
        latitude, longitude, now.astimezone(zone).date(), days
    )
    # Light conditions: the daylight DLI of the coming days is estimated from the irradiance forecast (or a PAR sensor) for the
    # first light zone that has a DLI target. The lamp capacity is not known to the software: that part stays undecided.
    zones = [z for z in entry.runtime_data.repository.list(LightZone) if isinstance(z, LightZone) and z.dli_target_mol_m2_d is not None]
    light: dict[str, Any] = {}
    e_module = ALL_MODULES["E"](module.context) if zones else None
    if zones and e_module is not None:
        first_day = now.astimezone(zone).date()
        start = datetime(first_day.year, first_day.month, first_day.day, tzinfo=zone)
        end = start + timedelta(days=days)
        url_ir = OpenMeteoIrradiance.build_url(latitude, longitude, 0.0, 180.0, start, end)
        points = OpenMeteoIrradiance(_fetcher(await _prefetch_json(hass, url_ir))).forecast(latitude, longitude, 0.0, 180.0, start, end).value or ()

        def estimate() -> list[tuple[Any, float]]:
            out = []
            for offset in range(days):
                day = first_day + timedelta(days=offset)
                todays = tuple(pt for pt in points if (pt.time - timedelta(seconds=1)).astimezone(zone).date() == day)
                dli = e_module.daylight_dli(zones[0].id, day, irradiance=todays, tz=zone) if todays else None
                if dli is not None and dli.value is not None and dli.value.dli_mol_m2_d is not None:
                    out.append((day, dli.value.dli_mol_m2_d))
            return out

        light = {"daylight_dli": await source.async_run(estimate), "dli_target": zones[0].dli_target_mol_m2_d}
    repo = entry.runtime_data.repository
    try:
        changed_at = last_mode_change(repo, repo.get(Greenhouse, _greenhouse_id(entry)))  # type: ignore[arg-type]
    except DomainError:
        changed_at = None  # no greenhouse record: the module says so
    result = await source.async_run(
        # local time: "today" and the daily means of the core are local days, like the forecast days above
        lambda: module.recommend_season_mode(
            _greenhouse_id(entry), now.astimezone(zone), forecast_min_temperature=forecast.value, mode_changed_at=changed_at,
            **light,
        )
    )
    return result, list(forecast.assumptions)


async def _async_recommend_season_mode(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    sources: list = []
    out = await async_season_result(hass, entry, call.data[ATTR_DAYS], sources)
    if out is None:
        return _NO_RECORDER
    result, notes = out
    response = _result_response(result, sources[0] if sources else None)
    response["assumptions"] = [*response["assumptions"], *notes]
    response["attribution"] = ATTRIBUTION
    return response


def _condition_row(cond: SeasonCondition) -> dict[str, Any]:
    return {
        "signal": cond.signal,
        "aggregate": cond.aggregate,
        "window_days": cond.window_days,
        "comparator": cond.comparator,
        "threshold": cond.threshold,
        "min_days": cond.min_days,
    }


async def _async_list_season_rules(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The season modes with their effective rules (stored overrides merged over the developer defaults). Read-only."""
    repo = _global(hass).repository
    modes = sorted((m for m in repo.list(SeasonMode) if isinstance(m, SeasonMode) and not m.archived), key=lambda m: m.name.casefold())
    rows = []
    for mode in modes:
        rules = effective_rules(mode)
        rows.append(
            {
                "id": mode.id,
                "name": mode.name,
                "user_override": mode.rules is not None,
                "priority": rules.priority,
                "fallback": rules.fallback,
                "enter_combine": rules.enter_combine,
                "exit_combine": rules.exit_combine,
                "enter_provenance": rules.enter_provenance,
                "exit_provenance": rules.exit_provenance,
                "enter_from_mode_ids": list(rules.enter_from_mode_ids),
                "min_dwell_days": rules.min_dwell_days,
                "dwell_provenance": rules.dwell_provenance,
                "required_margin_k": rules.required_margin_k,
                "margin_provenance": rules.margin_provenance,
                "enter_conditions": [_condition_row(c) for c in rules.enter_conditions],
                "exit_conditions": [_condition_row(c) for c in rules.exit_conditions],
                **_mode_setpoint_row(mode),
            }
        )
    # Stage A1: the setpoints of a season mode are climate values: no approval kind exists for them, so they are a proposal.
    return {"signals": list(SEASON_SIGNALS), "modes": rows, "control_approval": climate_coverage().as_dict()}


async def _async_set_season_rules(hass: HomeAssistant, call: ServiceCall) -> None:
    global_data = _global(hass)
    mode = _resolve(global_data.repository, SeasonMode, call.data[ATTR_SEASON_MODE], id_prefixes=("preset:",))
    given = call.data[ATTR_SEASON_RULES]
    rules: SeasonRules | None = None
    if given:
        rules = SeasonRules(
            enter_conditions=tuple(SeasonCondition(**c) for c in given.get("enter_conditions", ())),
            exit_conditions=tuple(SeasonCondition(**c) for c in given.get("exit_conditions", ())),
            enter_combine=given.get("enter_combine"),
            exit_combine=given.get("exit_combine"),
            enter_from_mode_ids=tuple(given.get("enter_from_mode_ids", ())),
            priority=given.get("priority"),
            min_dwell_days=given.get("min_dwell_days"),
            fallback=given.get("fallback"),
            required_margin_k=given.get("required_margin_k"),
        )
    global_data.repository.update(dataclasses.replace(mode, rules=rules))
    global_data.async_schedule_save()


async def _async_climate_windows(hass: HomeAssistant, entry: HydroponicsConfigEntry, crop: Crop) -> ClimateWindows:
    """The climate check of a crop over the next twelve month starts in the greenhouse of ``entry`` (stage PR).

    The same inputs as ``climate_check``: the outside data of the household location (cached, no extra request per call),
    the crop's temperature needs and the greenhouse model; the hourly simulation runs in an executor thread.
    """
    glob = _global(hass).repository
    zone = (await _site(hass, entry))[3]
    today = dt_util.now().astimezone(zone).date()
    reference = datetime.combine(today, dt_time.min, tzinfo=zone)
    dates, _ = derive_planned_dates(effective_crop(glob, crop, None), reference, PlantingEventKind.TRANSPLANTING)
    days = round((dates.first_harvest - reference).total_seconds() / 86400) if dates.first_harvest else None
    # stage C1: the planned end of the harvest (first harvest + harvest duration, or the total growth time) for the season end
    to_end = round((dates.end - reference).total_seconds() / 86400) if dates.end else None
    context = await async_climate_context(hass)
    needs = crop_needs(glob, crop, None)
    return await hass.async_add_executor_job(
        lambda: climate_windows(crop.id, needs, context, entry.entry_id, today, days, thermal=context.thermal(entry.entry_id), days_to_end=to_end)
    )


async def _async_planting_windows(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Planting window per month: the entered months, with the climate check as a second source (stage PR)."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    crop = _resolve(_global(hass).repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    climate = await _async_climate_windows(hass, entry, crop)
    response = _module_response(hass, entry, "C", "planting_windows", crop.id, _greenhouse_id(entry), climate)
    response["climate"] = {
        "status": climate.status, "earliest": _iso(climate.earliest), "earliest_heated": _iso(climate.earliest_heated),
        "reason": climate.reason, "reference": climate.reference,
        "months": [{"month": m.month, "start": m.start.isoformat(), "status": m.status} for m in climate.months],
    }
    return response


def _setpoint_changes(data: dict[str, Any]) -> dict[str, Any]:
    """The season mode fields given in a call (``None`` / empty text is stored as given)."""
    return {name: data[name] for name in _SETPOINT_NAMES if name in data}


async def _async_create_season_mode(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Create a season mode of your own, optionally starting from a mode or preset (its criteria, rules and setpoints).

    The setpoints are information and comparison values only: nothing is actuated and nothing is controlled. All are optional
    and stay empty (not set) when not given; the shipped presets carry none.
    """
    global_data = _global(hass)
    repo = global_data.repository
    _check_name_free(repo, SeasonMode, call.data[ATTR_NAME])
    base = _resolve(repo, SeasonMode, call.data[ATTR_FROM_PRESET], id_prefixes=("preset:",)) if ATTR_FROM_PRESET in call.data else None
    fields: dict[str, Any] = {}
    if base is not None:
        fields = {
            "criteria": base.criteria, "setpoints": dict(base.setpoints), "rules": base.rules,
            "air_temperature_min": base.air_temperature_min, "air_temperature_max": base.air_temperature_max,
            "light_hours_target": base.light_hours_target, "ventilation_note": base.ventilation_note,
            "setpoint_source": base.setpoint_source,
        }
    fields.update(_setpoint_changes(call.data))
    mode = SeasonMode(name=call.data[ATTR_NAME].strip(), custom=True, from_preset=base.id if base is not None else None, **fields)
    mode.validate()
    repo.add(mode)
    global_data.async_schedule_save()
    return {"season_mode_id": mode.id, "from_preset": mode.from_preset}


async def _async_set_season_mode_setpoints(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set or clear the setpoints of a season mode (a preset or your own): minimum / maximum air temperature, light hours
    target, ventilation note and where the values come from. Information and comparison only; nothing is controlled."""
    global_data = _global(hass)
    mode = _resolve(global_data.repository, SeasonMode, call.data[ATTR_SEASON_MODE], id_prefixes=("preset:",))
    given = _setpoint_changes(call.data)
    cleared = list(dict.fromkeys(call.data[ATTR_CLEAR]))
    if not given and not cleared:
        raise _service_error("season_setpoints_missing", mode=mode.name)
    if both := sorted(set(given) & set(cleared)):
        raise _service_error("value_set_and_cleared", field=both[0])
    changes = {**given, **{name: ("" if name in (ATTR_VENTILATION_NOTE, ATTR_SETPOINT_SOURCE) else None) for name in cleared}}
    updated = dataclasses.replace(mode, **changes)
    updated.validate()
    global_data.repository.update(updated)
    global_data.async_schedule_save()
    return {"season_mode_id": mode.id, "set": sorted(given), "cleared": cleared}


def _mode_setpoint_row(mode: SeasonMode) -> dict[str, Any]:
    return {
        "air_temperature_min": mode.air_temperature_min, "air_temperature_max": mode.air_temperature_max,
        "light_hours_target": mode.light_hours_target, "ventilation_note": mode.ventilation_note,
        "setpoint_source": mode.setpoint_source, "custom": mode.custom, "from_preset": mode.from_preset,
    }


async def _async_season_setpoints_status(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The setpoints of the active season mode and the measured air temperature against them: ok, below, above or unknown.

    Read-only information: the air temperature is read from the assigned air temperature sensor; nothing is controlled.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    mode = None
    if greenhouse.season_mode_id:
        try:
            found = _global(hass).repository.get(SeasonMode, greenhouse.season_mode_id)
        except DomainError:
            found = None  # the active mode no longer exists: no setpoints, unknown
        mode = found if isinstance(found, SeasonMode) and not found.archived else None
    sensor = _assignment_of(data.repository, MeasuredQuantity.AIR_TEMPERATURE)
    measured = None
    if sensor is not None:
        state = hass.states.get(sensor.entity_id)
        try:
            measured = convert(float(state.state), sensor.input_unit, "temperature") if state is not None else None
        except (ValueError, UnitError):
            measured = None  # unavailable, unknown or a unit that cannot be converted: not measured
    comparison = compare_air_temperature(mode, measured)
    heating, light = heating_setpoint(greenhouse), photoperiod(greenhouse)
    return {
        "season_mode_id": mode.id if mode else None, "season_mode_name": mode.name if mode else None,
        "setpoints": _mode_setpoint_row(mode) if mode else None,
        # stage Q: the overrides of this greenhouse per mode, and those in force now (the active mode's)
        "overrides": _override_rows(greenhouse),
        "active_override": {
            "heating_set_temperature_c": heating.value if heating else None, "photoperiod_h": light.value if light else None,
        },
        "sensor_entity_id": sensor.entity_id if sensor else None,
        "comparison": {
            "status": comparison.status, "measured": comparison.measured, "minimum": comparison.minimum,
            "maximum": comparison.maximum, "causes": list(comparison.causes),
        },
        "note": note("season.setpoints_information_only"),
    }


def _override_rows(greenhouse: Greenhouse) -> dict[str, dict[str, float | None]]:
    """Stage Q: the stored overrides of the greenhouse per season mode id (modes without an override are left out)."""
    return {
        mode_id: {"heating_set_temperature_c": o.heating_set_temperature_c, "photoperiod_h": o.photoperiod_h}
        for mode_id, o in sorted((greenhouse.season_overrides or {}).items())
        if o.heating_set_temperature_c is not None or o.photoperiod_h is not None
    }


async def _async_set_season_override(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set or clear what a season mode overrides in this greenhouse while it is active (stage Q, owner decision 2026-11-05):
    the heating set temperature and the photoperiod (hours of light per day). Not set = no override: the heating zone's target
    temperature and the light zone's dark phase apply. Nothing is switched by this call."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    mode = _resolve(_global(hass).repository, SeasonMode, call.data[ATTR_SEASON_MODE], id_prefixes=("preset:",))
    given = {name: call.data[name] for name in _OVERRIDE_NAMES if name in call.data}
    cleared = list(dict.fromkeys(call.data[ATTR_CLEAR]))
    if not given and not cleared:
        raise _service_error("season_setpoints_missing", mode=mode.name)
    if both := sorted(set(given) & set(cleared)):
        raise _service_error("value_set_and_cleared", field=both[0])
    overrides = dict(greenhouse.season_overrides or {})
    current = overrides.get(mode.id) or SeasonOverride()
    updated = dataclasses.replace(current, **given, **dict.fromkeys(cleared))
    if updated.heating_set_temperature_c is None and updated.photoperiod_h is None:
        overrides.pop(mode.id, None)
    else:
        overrides[mode.id] = updated
    changed = dataclasses.replace(greenhouse, season_overrides=overrides)
    changed.validate()
    data.repository.update(changed)
    _commit(hass, entry)
    return {
        "season_mode_id": mode.id, "set": sorted(given), "cleared": cleared, "overrides": _override_rows(changed),
        "active": greenhouse.season_mode_id == mode.id,
    }  # fmt: skip


async def _async_season_checklist(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    return _module_response(hass, entry, "C", "season_checklist", _greenhouse_id(entry), call.data[ATTR_DIRECTION])


async def _async_set_season_mode(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Switch the active season mode of a greenhouse by hand; the switch is kept as history (``SeasonModeChange``).

    Only the mode is set: its setpoints are not applied and nothing is switched. Setting the active mode again changes
    nothing. The time of the switch makes the minimum dwell of the season recommendation work. A switch begins new
    winter-in/winter-out checklist rounds (developer decision 31): the open rounds are archived, never deleted.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    mode = _resolve(_global(hass).repository, SeasonMode, call.data[ATTR_SEASON_MODE], id_prefixes=("preset:",))
    switched = switch_season_mode(data.repository, greenhouse.id, mode.id, dt_util.utcnow())
    if switched is None:
        return {
            "season_mode_id": mode.id, "previous_mode_id": mode.id, "changed": False,
            "changed_at": _iso(last_mode_change(data.repository, greenhouse)), "archived_rounds": [],
        }  # fmt: skip
    _commit(hass, entry)
    return {
        "season_mode_id": mode.id, "previous_mode_id": greenhouse.season_mode_id, "changed": True,
        "changed_at": _iso(switched.change.at), "archived_rounds": list(switched.archived_rounds),
    }  # fmt: skip


async def _async_set_season_auto_switch(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Let the recommendation switch the season mode by itself after the minimum dwell (developer decision 31).

    Off by default. While on, the scheduler of the automatic reminders reads the season recommendation (once a day,
    developer default) also when automatic delivery is off, and sets the recommended mode once the minimum dwell of the
    active mode is known to have passed; only the mode is set, nothing is switched on a device.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    enabled = call.data[ATTR_ENABLED]
    if greenhouse.season_auto_switch != enabled:
        data.repository.update(dataclasses.replace(greenhouse, season_auto_switch=enabled))
        _commit(hass, entry)
    return {"season_auto_switch": enabled, "module_c_enabled": module_enabled(entry.options, "C")}


async def _async_set_checklist_item(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Tick (or untick) one item of the open winter-in or winter-out checklist round; the first tick opens a round."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse_id = _greenhouse_id(entry)
    direction, item, done = call.data[ATTR_DIRECTION], call.data[ATTR_ITEM], call.data[ATTR_DONE]
    if item not in (checklist_keys(direction) or ()):
        raise _service_error("checklist_item_unknown", item=item, direction=direction)
    now = dt_util.utcnow()
    current = open_checklist_round(data.repository, greenhouse_id, direction)
    if current is None:
        if not done:
            return {"round_id": None, "item": item, "done": False}
        current = data.repository.add(SeasonChecklistRound(greenhouse_id=greenhouse_id, direction=direction, started_at=now))  # type: ignore[assignment]
    ticks = dict(current.done)  # type: ignore[union-attr]
    if done:
        ticks.setdefault(item, now)
    else:
        ticks.pop(item, None)
    data.repository.update(dataclasses.replace(current, done=ticks))  # type: ignore[type-var]
    _commit(hass, entry)
    return {"round_id": current.id, "item": item, "done": done}  # type: ignore[union-attr]


async def _async_reset_season_checklist(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Start the checklist of a direction afresh: the open round is archived (kept as history), never deleted."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    current = open_checklist_round(data.repository, _greenhouse_id(entry), call.data[ATTR_DIRECTION])
    if current is None:
        return {"archived_round_id": None}
    data.repository.update(dataclasses.replace(current, archived=True))
    _commit(hass, entry)
    return {"archived_round_id": current.id}

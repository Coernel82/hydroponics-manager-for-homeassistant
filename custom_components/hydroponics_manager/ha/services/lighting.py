"""Lighting: light zones, grow lights, schedules, light plan, slot PPFD, zone conflicts, daylight DLI (module E)."""

import dataclasses
from datetime import datetime, timedelta
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE
from ...core.model.container import Slot, SlotSide, Spot
from ...core.model.greenhouse import Greenhouse
from ...core.light_control import MIN_SWITCH_INTERVAL, RECONCILE_MINUTES, approval_blocks, environment_blocks, parameter_rows
from ...core.model.crops import ApprovalTargetKind, ControlApproval
from ...core.model.lighting import (
    AssignmentKind,
    ControlPlan,
    ControlTargetKind,
    DimmingKind,
    DimmingProfile,
    DimPoint,
    GrowLight,
    GrowLightType,
    LightSwitchEvent,
    LightZone,
    PlanKind,
    SpectrumPreset,
    SpectrumShares,
)
from ...core.model.reminder import Reminder, TriggerKind
from ...core.modules import ALL_MODULES
from ...core.open_meteo import ATTRIBUTION, OpenMeteoIrradiance
from ...core.operating_hours import reset as reset_hours
from ...core.serde import to_dict
from ...core.texts import Note
from ..light_control import evaluate, is_demo_world, release_is_on
from ..data import HydroponicsConfigEntry
from .common import (
    _DATETIME,
    _FLOAT,
    _NAME,
    _NO_RECORDER,
    _POSITIVE,
    ATTR_BEAM_ANGLE,
    ATTR_CLEAR,
    ATTR_DARK_PHASE_HOURS,
    ATTR_DAY,
    ATTR_DIM_ENTITY,
    ATTR_DIM_POINTS,
    ATTR_DIMMING,
    ATTR_DIM_PERCENT,
    ATTR_DIMMABLE,
    ATTR_DLI_TARGET,
    ATTR_EFFICIENCY,
    ATTR_ENTITY,
    ATTR_ENTRY_ID,
    ATTR_GROW_LIGHT,
    ATTR_GROW_LIGHT_TYPE,
    ATTR_HEADING_DEG,
    ATTR_LINK,
    ATTR_MANUFACTURER,
    ATTR_MODEL,
    ATTR_PPFD_OFF,
    ATTR_PPFD_ON,
    ATTR_RAMP_MINUTES,
    ATTR_SENSOR_ENTITY,
    ATTR_SOURCE_TEXT,
    ATTR_TIME_OFF,
    ATTR_TIME_ON,
    ATTR_WINDOW_MINUTES,
    ATTR_LEVEL,
    ATTR_COLOUR,
    ATTR_LIGHT_ZONE,
    ATTR_MIN_DIM_PERCENT,
    ATTR_MOUNT_HEIGHT,
    ATTR_NAME,
    ATTR_POWER_W,
    ATTR_PPF,
    ATTR_SIDE,
    ATTR_SLOT_ID,
    ATTR_SLOT_INDEX,
    ATTR_SPECTRUM_PRESET,
    ATTR_SPECTRUM_SHARES,
    ATTR_SPOT,
    ATTR_STANDBY_W,
    ATTR_START,
    ATTR_TILT,
    ATTR_WINDOWS,
    ATTR_X,
    ATTR_Y,
    ATTR_ZONE,
    _check_name_free,
    _commit,
    _fetcher,
    _get_active,
    _get_entry,
    _global,
    _grow_light_fields,
    _iso,
    _module_context,
    _module_response,
    _parse_window,
    _prefetch_json,
    _recorder_module,
    _resolve,
    _resolve_slot,
    _result_response,
    _service_error,
    _site,
)

DAYLIGHT_DLI_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_ZONE): _NAME, vol.Optional(ATTR_DAY): cv.date})

PLAN_DLI_FILL_SCHEMA = DAYLIGHT_DLI_SCHEMA

ASSIGN_GROW_LIGHT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_GROW_LIGHT): _NAME,
        vol.Exclusive(ATTR_SPOT, "target"): cv.string,
        vol.Exclusive(ATTR_LIGHT_ZONE, "target"): cv.string,
    }
)

ZONE_CONFLICTS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_ZONE): _NAME,
    }
)

LIGHT_PLAN_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_GROW_LIGHT): _NAME,
        vol.Optional(ATTR_START): _DATETIME,
    }
)

SET_LIGHT_SCHEDULE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_ZONE): _NAME,
        vol.Optional(ATTR_GROW_LIGHT): _NAME,
        vol.Required(ATTR_WINDOWS): vol.All(cv.ensure_list, [cv.string], vol.Length(min=1)),
        vol.Optional(ATTR_DIM_PERCENT): vol.All(_FLOAT, vol.Range(min=0, max=100)),
        # Developer decision 7: a stored dimming level can be removed again (omitted, it stays as it is).
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In([ATTR_DIM_PERCENT])]),
    }
)

SLOT_PPFD_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_GROW_LIGHT): _NAME,
        vol.Optional(ATTR_SLOT_ID): cv.string,
        vol.Optional(ATTR_SPOT): cv.string,
        vol.Optional(ATTR_LEVEL, default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_SLOT_INDEX, default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_SIDE): vol.In([item.value for item in SlotSide]),
    }
)

#: Display colour of a light zone in the floor plan: ``#rrggbb`` (the model checks it).
_COLOUR = vol.All(cv.string, vol.Length(max=16))

#: Stage A1: the dimming profile of a light zone (sunrise and sunset ramp, or custom points), carried out by the light executor.
#: Ramp minutes above 0; a point is a level 0-100 % at a minute after the start of the on-period (the model checks the order).
_DIMMING_FIELDS = {
    vol.Optional(ATTR_DIMMING): vol.In([kind.value for kind in DimmingKind]),
    vol.Optional(ATTR_RAMP_MINUTES): vol.All(_FLOAT, vol.Range(min=0, min_included=False, max=1440)),
    vol.Optional(ATTR_DIM_POINTS): vol.All(
        cv.ensure_list,
        [vol.Schema({
            vol.Required("minute"): vol.All(vol.Coerce(int), vol.Range(min=0, max=1440)),
            vol.Required("level"): vol.All(_FLOAT, vol.Range(min=0, max=100)),
        })],
        vol.Length(min=1, max=100),
    ),
}  # fmt: skip

CREATE_LIGHT_ZONE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_NAME): _NAME,
        vol.Optional(ATTR_DARK_PHASE_HOURS): vol.All(_FLOAT, vol.Range(min=0, max=24)),
        vol.Optional(ATTR_DLI_TARGET): _POSITIVE,
        vol.Optional(ATTR_COLOUR): _COLOUR,
        **_DIMMING_FIELDS,
    }
)

_ZONE_FIELDS = {ATTR_DARK_PHASE_HOURS: "dark_phase_hours", ATTR_DLI_TARGET: "dli_target_mol_m2_d", ATTR_COLOUR: "colour"}
#: ``clear`` of ``update_light_zone``: the plain fields and the whole dimming profile.
_ZONE_CLEARABLE = [*_ZONE_FIELDS, "dimming_profile"]

#: Change the fields of an existing light zone (stage P4R); omitted values stay, ``clear`` resets them to "not set".
UPDATE_LIGHT_ZONE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_LIGHT_ZONE): _NAME,
        vol.Optional(ATTR_DARK_PHASE_HOURS): vol.All(_FLOAT, vol.Range(min=0, max=24)),
        vol.Optional(ATTR_DLI_TARGET): _POSITIVE,
        vol.Optional(ATTR_COLOUR): _COLOUR,
        **_DIMMING_FIELDS,
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In(_ZONE_CLEARABLE)]),
    }
)


def _dimming_profile(data: Any, current: DimmingProfile | None) -> tuple[bool, DimmingProfile | None]:
    """The dimming profile a service call asks for, merged over ``current``: ``(given, profile)`` (stage A1).

    Omitted parts keep their stored value; the kind ``none`` removes the profile (as ``clear: [dimming_profile]``). Without a
    stored profile and without a kind, ramp minutes mean a sunrise simulation and points a custom profile. The model checks the
    result (``DimmingProfile.validate``: ramp above 0, points ascending by minute, levels 0-100).
    """
    keys = (ATTR_DIMMING, ATTR_RAMP_MINUTES, ATTR_DIM_POINTS)
    if not any(key in data for key in keys):
        return False, current
    if data.get(ATTR_DIMMING) == DimmingKind.NONE.value:
        if ATTR_RAMP_MINUTES in data or ATTR_DIM_POINTS in data:
            raise _service_error("dimming_none_with_values")
        return True, None
    base = current or DimmingProfile()
    if ATTR_DIMMING in data:
        kind = DimmingKind(data[ATTR_DIMMING])
    elif current is not None and current.kind is not DimmingKind.NONE:
        kind = current.kind
    else:
        kind = DimmingKind.CUSTOM if ATTR_DIM_POINTS in data else DimmingKind.SUNRISE_SIMULATION
    points = (
        tuple(DimPoint(minute=p["minute"], level_percent=p["level"]) for p in data[ATTR_DIM_POINTS])
        if ATTR_DIM_POINTS in data else base.points
    )  # fmt: skip
    ramp = data[ATTR_RAMP_MINUTES] if ATTR_RAMP_MINUTES in data else base.ramp_minutes
    return True, DimmingProfile(kind=kind, ramp_minutes=ramp, points=points)

_SHARE = vol.All(_FLOAT, vol.Range(min=0, max=1))
#: Spectrum shares as fractions 0..1 of the photon flux (the model checks that they add up to at most 1).
_SPECTRUM_SHARES = vol.All(
    vol.Schema({vol.Optional(colour): _SHARE for colour in ("blue", "green", "red", "far_red")}), vol.Length(min=1)
)
#: Properties of a grow light that both ``create_grow_light`` and ``update_grow_light`` take (service field -> validator).
_LIGHT_PROPERTIES = {
    vol.Optional(ATTR_DIMMABLE): cv.boolean,
    vol.Optional(ATTR_DIM_ENTITY): cv.entity_id,
    vol.Optional(ATTR_MIN_DIM_PERCENT): vol.All(_FLOAT, vol.Range(min=0, max=100)),
    vol.Optional(ATTR_PPF): _POSITIVE,
    vol.Optional(ATTR_EFFICIENCY): _POSITIVE,
    vol.Optional(ATTR_BEAM_ANGLE): vol.All(_FLOAT, vol.Range(min=0, max=180)),
    vol.Optional(ATTR_X): _FLOAT,
    vol.Optional(ATTR_Y): _FLOAT,
    vol.Optional(ATTR_MOUNT_HEIGHT): _FLOAT,
    vol.Optional(ATTR_HEADING_DEG): vol.All(_FLOAT, vol.Range(min=0, max=360)),
    vol.Optional(ATTR_TILT): _FLOAT,
    vol.Optional(ATTR_SPECTRUM_PRESET): vol.In([p.value for p in SpectrumPreset]),
    vol.Optional(ATTR_SPECTRUM_SHARES): _SPECTRUM_SHARES,
    vol.Optional(ATTR_STANDBY_W): vol.All(_FLOAT, vol.Range(min=0)),
    vol.Optional(ATTR_GROW_LIGHT_TYPE): _NAME,  # stage LR: id or name of a grow light type
}
#: Service field -> model field of a grow light.
_LIGHT_FIELDS = {
    ATTR_ENTITY: "entity_id", ATTR_POWER_W: "power_w", ATTR_DIMMABLE: "dimmable", ATTR_DIM_ENTITY: "dim_entity_id",
    ATTR_MIN_DIM_PERCENT: "min_dim_percent", ATTR_PPF: "ppf_umol_s", ATTR_EFFICIENCY: "efficiency_umol_j",
    ATTR_BEAM_ANGLE: "beam_angle_deg", ATTR_X: "x_m", ATTR_Y: "y_m", ATTR_MOUNT_HEIGHT: "mount_height_m",
    ATTR_HEADING_DEG: "heading_deg", ATTR_TILT: "tilt_deg", ATTR_SPECTRUM_PRESET: "spectrum_preset",
    ATTR_SPECTRUM_SHARES: "spectrum_shares", ATTR_STANDBY_W: "standby_w", ATTR_GROW_LIGHT_TYPE: "grow_light_type_id",
}  # fmt: skip
#: Fields ``update_grow_light`` can reset to "not set" (``clear``); entity and power are required, dimmable is yes/no.
_LIGHT_CLEARABLE = tuple(key for key in _LIGHT_FIELDS if key not in (ATTR_ENTITY, ATTR_POWER_W, ATTR_DIMMABLE))

CREATE_GROW_LIGHT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_NAME): _NAME,
        vol.Required(ATTR_ENTITY): cv.entity_id,
        vol.Required(ATTR_POWER_W): _POSITIVE,
        vol.Exclusive(ATTR_LIGHT_ZONE, "target"): _NAME,
        vol.Exclusive(ATTR_SPOT, "target"): _NAME,
        **_LIGHT_PROPERTIES,
    }
)

#: Change the properties of an existing grow light (developer decision 7). Its place is changed by
#: ``assign_grow_light``, its name by ``rename_record``.
UPDATE_GROW_LIGHT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_GROW_LIGHT): _NAME,
        vol.Optional(ATTR_ENTITY): cv.entity_id,
        vol.Optional(ATTR_POWER_W): _POSITIVE,
        **_LIGHT_PROPERTIES,
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In(_LIGHT_CLEARABLE)]),
    }
)


def _light_value(key: str, value: Any, hass: HomeAssistant | None = None) -> Any:
    """A service value as the model stores it (enums and the spectrum shares as their types, a type as its id)."""
    if key == ATTR_GROW_LIGHT_TYPE and hass is not None:
        return _grow_light_type(hass, value).id
    if key == ATTR_SPECTRUM_PRESET:
        return SpectrumPreset(value)
    if key == ATTR_SPECTRUM_SHARES:
        return SpectrumShares(**value)
    return value


async def _daylight_inputs(hass: HomeAssistant, entry: HydroponicsConfigEntry, day: Any) -> tuple[dict[str, Any], Any]:
    """Prefetched hourly global irradiance (horizontal plane) of the local day, plus the site time zone."""
    latitude, longitude, _elevation, zone = await _site(hass, entry)
    start = datetime(day.year, day.month, day.day, tzinfo=zone)
    end = start + timedelta(days=1)
    url = OpenMeteoIrradiance.build_url(latitude, longitude, 0.0, 180.0, start, end)
    forecast = OpenMeteoIrradiance(_fetcher(await _prefetch_json(hass, url))).forecast(latitude, longitude, 0.0, 180.0, start, end)
    return {"irradiance": forecast.value} if forecast.value is not None else {}, zone


async def _async_daylight_dli(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    built = _recorder_module(hass, entry, "E")
    if built is None:
        return _NO_RECORDER
    module, source = built
    zone_record = _resolve(entry.runtime_data.repository, LightZone, call.data[ATTR_ZONE])
    day = call.data.get(ATTR_DAY) or dt_util.now().date()
    inputs, tz = await _daylight_inputs(hass, entry, day)
    result = await source.async_run(lambda: module.daylight_dli(zone_record.id, day, until=dt_util.utcnow(), tz=tz, **inputs))
    response = _result_response(result, source)
    response["attribution"] = ATTRIBUTION
    return response


async def _async_plan_dli_fill(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    built = _recorder_module(hass, entry, "E")
    if built is None:
        return _NO_RECORDER
    module, source = built
    zone_record = _resolve(entry.runtime_data.repository, LightZone, call.data[ATTR_ZONE])
    day = call.data.get(ATTR_DAY) or dt_util.now().date()
    inputs, tz = await _daylight_inputs(hass, entry, day)
    now = dt_util.utcnow()
    result = await source.async_run(lambda: module.plan_dli_fill(zone_record.id, day, now=now, tz=tz, **inputs))
    response = _result_response(result, source)
    response["attribution"] = ATTRIBUTION
    # Stage A1: the DLI target is a proposal unless approvals of the zone cover every crop and phase standing in it.
    response["control_approval"] = ALL_MODULES["E"](_module_context(hass, entry)).zone_coverage(zone_record.id, now).as_dict()
    return response


async def _async_assign_grow_light(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    repo = data.repository
    light = _resolve(repo, GrowLight, call.data[ATTR_GROW_LIGHT])
    spot = _resolve(repo, Spot, call.data[ATTR_SPOT]) if call.data.get(ATTR_SPOT) else None
    zone = _resolve(repo, LightZone, call.data[ATTR_LIGHT_ZONE]) if call.data.get(ATTR_LIGHT_ZONE) else None
    for old in repo.list(LightZone):  # a light belongs to one place only
        if isinstance(old, LightZone) and light.id in old.grow_light_ids and old is not zone:
            repo.update(dataclasses.replace(old, grow_light_ids=tuple(i for i in old.grow_light_ids if i != light.id)))
    if spot is not None:
        light = dataclasses.replace(light, assignment_kind=AssignmentKind.SPOT, assignment_id=spot.id)
    elif zone is not None:
        light = dataclasses.replace(light, assignment_kind=AssignmentKind.LIGHT_ZONE, assignment_id=zone.id)
        if light.id not in zone.grow_light_ids:
            repo.update(dataclasses.replace(zone, grow_light_ids=(*zone.grow_light_ids, light.id)))
    else:
        greenhouse = _get_active(repo, Greenhouse, data.greenhouse_id or "")
        light = dataclasses.replace(light, assignment_kind=AssignmentKind.GREENHOUSE, assignment_id=greenhouse.id)
    repo.update(light)
    _commit(hass, entry)
    return {"grow_light_id": light.id, "assignment_kind": light.assignment_kind.value, "assignment_id": light.assignment_id}


async def _async_zone_conflicts(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    zone = _resolve(entry.runtime_data.repository, LightZone, call.data[ATTR_ZONE])
    return _module_response(hass, entry, "E", "check_zone_conflicts", zone.id)


async def _async_slot_ppfd(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    light = _resolve(repo, GrowLight, call.data[ATTR_GROW_LIGHT])
    slot = _resolve_slot(repo, call.data)
    return _module_response(hass, entry, "E", "estimate_slot_ppfd", light.id, slot.id)


async def _async_light_plan(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    light = _resolve(entry.runtime_data.repository, GrowLight, call.data[ATTR_GROW_LIGHT])
    when = call.data.get(ATTR_START)
    when = dt_util.as_local(when) if when else dt_util.now()
    response = _module_response(hass, entry, "E", "evaluate_plan", light.id, when)
    # Stage A1: the plan of a light in a zone is a proposal unless approvals of the zone cover its crops and phases (a light in
    # no zone has no approval kind at all).
    repo = entry.runtime_data.repository
    zone = next(
        (z for z in repo.list(LightZone) if isinstance(z, LightZone) and (light.id in z.grow_light_ids or (
            light.assignment_kind is AssignmentKind.LIGHT_ZONE and light.assignment_id == z.id))),
        None,
    )  # fmt: skip
    module = ALL_MODULES["E"](_module_context(hass, entry))
    response["control_approval"] = module.zone_coverage(zone.id if zone else None, dt_util.as_utc(when)).as_dict()
    return response


async def _async_set_light_schedule(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Store the daily windows of a zone or of a light outside every zone (replacing an existing schedule).

    The dimming level stays as stored when it is not given; ``clear: [dim_percent]`` removes it (developer decision 7).
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    if (ATTR_ZONE in call.data) == (ATTR_GROW_LIGHT in call.data):
        raise _service_error("light_target_one")
    clear = set(call.data[ATTR_CLEAR])
    if ATTR_DIM_PERCENT in clear and ATTR_DIM_PERCENT in call.data:
        raise _service_error("light_value_set_and_cleared", field=ATTR_DIM_PERCENT)
    windows = tuple(_parse_window(text) for text in call.data[ATTR_WINDOWS])
    setpoints = {"dim_percent": call.data[ATTR_DIM_PERCENT]} if ATTR_DIM_PERCENT in call.data else {}
    zone: LightZone | None = None
    if ATTR_ZONE in call.data:
        zone = _resolve(repo, LightZone, call.data[ATTR_ZONE])
        target_kind, target_id, target_name = ControlTargetKind.LIGHT_ZONE, zone.id, zone.name
    else:
        light = _resolve(repo, GrowLight, call.data[ATTR_GROW_LIGHT])
        if any(light.id in z.grow_light_ids for z in repo.list(LightZone) if not z.archived):  # type: ignore[attr-defined]
            raise _service_error("light_in_zone")
        target_kind, target_id, target_name = ControlTargetKind.GROW_LIGHT, light.id, light.name
    plan = next(
        (
            p
            for p in repo.list(ControlPlan)
            if not p.archived and p.target_kind is target_kind and p.target_id == target_id  # type: ignore[attr-defined]
        ),
        None,
    )
    if plan is None:
        plan = ControlPlan(
            name=f"{target_name} schedule", target_kind=target_kind, target_id=target_id,
            kind=PlanKind.SCHEDULE, time_windows=windows, setpoints=setpoints,
        )
        repo.add(plan)
    else:
        merged = {**plan.setpoints, **setpoints}  # type: ignore[attr-defined]  # keep dim_percent if not given
        for key in clear:
            merged.pop(key, None)
        plan = dataclasses.replace(plan, kind=PlanKind.SCHEDULE, time_windows=windows, setpoints=merged)
        repo.update(plan)
    if zone is not None:
        repo.update(dataclasses.replace(zone, control_plan_id=plan.id))
    _commit(hass, entry)
    return {"control_plan_id": plan.id, "dim_percent": plan.setpoints.get("dim_percent")}  # type: ignore[attr-defined]


async def _async_create_light_zone(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    _check_name_free(data.repository, LightZone, call.data[ATTR_NAME])  # unique per kind and entry (decision 22)
    zone = LightZone(
        name=call.data[ATTR_NAME],
        greenhouse_id=greenhouse.id,
        dark_phase_hours=call.data.get(ATTR_DARK_PHASE_HOURS),
        dli_target_mol_m2_d=call.data.get(ATTR_DLI_TARGET),
        colour=_zone_colour(call.data.get(ATTR_COLOUR)),
        dimming_profile=_dimming_profile(call.data, None)[1],  # stage A1
    )
    data.repository.add(zone)  # validates the whole zone (the colour, the dimming profile)
    _commit(hass, entry)
    return {"light_zone_id": zone.id, "dimming_profile": to_dict(zone.dimming_profile) if zone.dimming_profile else None}


def _zone_colour(value: str | None) -> str | None:
    """A colour as stored: lower case ``#rrggbb`` (the model refuses anything else)."""
    return value.strip().lower() if value else None


async def _async_update_light_zone(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Change dark phase, DLI target, display colour (stage P4R) or dimming profile (stage A1) of a light zone; archived zones
    are refused."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    zone = _resolve(repo, LightZone, call.data[ATTR_LIGHT_ZONE])  # an archived zone is refused here
    clear = list(dict.fromkeys(call.data[ATTR_CLEAR]))
    both = sorted(key for key in clear if key in call.data)
    dimming_keys = sorted(key for key in (ATTR_DIMMING, ATTR_RAMP_MINUTES, ATTR_DIM_POINTS) if key in call.data)
    if "dimming_profile" in clear and dimming_keys:
        both.extend(dimming_keys)
    if both:
        raise _service_error("value_set_and_cleared", field=", ".join(both))
    changes: dict[str, Any] = {
        field: (_zone_colour(call.data[key]) if key == ATTR_COLOUR else call.data[key])
        for key, field in _ZONE_FIELDS.items()
        if key in call.data
    }
    changes.update({_ZONE_FIELDS.get(key, key): None for key in clear})
    given, profile = _dimming_profile(call.data, zone.dimming_profile)
    if given:
        changes["dimming_profile"] = profile
    if not changes:
        raise _service_error("light_zone_update_empty", zone=zone.name)
    updated = dataclasses.replace(zone, **changes)
    repo.update(updated)  # validates the whole zone before anything is stored
    _commit(hass, entry)
    return {
        "light_zone_id": updated.id, "dark_phase_hours": updated.dark_phase_hours,
        "dli_target_mol_m2_d": updated.dli_target_mol_m2_d, "colour": updated.colour,
        "dimming_profile": to_dict(updated.dimming_profile) if updated.dimming_profile else None,
    }  # fmt: skip


async def _async_create_grow_light(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Add a grow light. Only the values given are stored; a dim entity and a minimum dim level need ``dimmable``."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    _check_name_free(data.repository, GrowLight, call.data[ATTR_NAME])  # unique per kind and entry (decision 22)
    zone = _resolve(data.repository, LightZone, call.data[ATTR_LIGHT_ZONE]) if call.data.get(ATTR_LIGHT_ZONE) else None
    spot = _resolve(data.repository, Spot, call.data[ATTR_SPOT]) if call.data.get(ATTR_SPOT) else None
    properties = {_LIGHT_FIELDS[key]: _light_value(key, value, hass) for key, value in call.data.items() if key in _LIGHT_FIELDS}
    light = GrowLight(
        name=call.data[ATTR_NAME],
        assignment_kind=AssignmentKind.LIGHT_ZONE if zone else AssignmentKind.SPOT if spot else AssignmentKind.GREENHOUSE,
        assignment_id=zone.id if zone else spot.id if spot else greenhouse.id,
        **properties,
    )
    data.repository.add(light)  # validates first: nothing is stored on a refusal
    if zone:
        data.repository.update(dataclasses.replace(zone, grow_light_ids=(*zone.grow_light_ids, light.id)))
    _commit(hass, entry)
    return {"grow_light_id": light.id}


async def _async_update_grow_light(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Change the properties of an existing grow light (developer decision 7); omitted values stay as they are.

    ``clear`` resets optional values to "not set". The result is checked as a whole: a dim entity or a minimum dim level
    on a light that is not dimmable is refused (switching dimming off means clearing both in the same call).
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    light = _resolve(repo, GrowLight, call.data[ATTR_GROW_LIGHT])
    clear = list(dict.fromkeys(call.data[ATTR_CLEAR]))
    both = sorted(key for key in clear if key in call.data)
    if both:
        raise _service_error("light_value_set_and_cleared", field=", ".join(both))
    changes = {_LIGHT_FIELDS[key]: _light_value(key, value, hass) for key, value in call.data.items() if key in _LIGHT_FIELDS}
    changes.update({_LIGHT_FIELDS[key]: None for key in clear})
    if not changes:
        raise _service_error("grow_light_update_empty")
    updated = dataclasses.replace(light, **changes)
    repo.update(updated)  # validates the whole light before anything is stored
    _commit(hass, entry)
    return {"grow_light_id": updated.id, **_grow_light_fields(updated)}


# ---- stage LR: lighting remainders ------------------------------------------------------------------------------------

#: PPFD of a slot as the sum of all lamps: one slot (id, or spot with level and index), all slots of a spot, or all slots.
SLOT_PPFD_TOTAL_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_SLOT_ID): cv.string,
        vol.Optional(ATTR_SPOT): cv.string,
        vol.Optional(ATTR_LEVEL): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_SLOT_INDEX): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_SIDE): vol.In([item.value for item in SlotSide]),
    }
)

LAMP_ENERGY_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_DAY): cv.date})

#: Calibrate a lamp against a PAR sensor at a slot: two readings (lamp on, lamp off), or the history of an assigned PAR sensor
#: at two times. ``clear`` removes the calibration again (alone). Developer default: a history reading is the mean of 10 minutes.
CALIBRATE_GROW_LIGHT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_GROW_LIGHT): _NAME,
        vol.Optional(ATTR_SLOT_ID): cv.string,
        vol.Optional(ATTR_SPOT): cv.string,
        vol.Optional(ATTR_LEVEL, default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_SLOT_INDEX, default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_SIDE): vol.In([item.value for item in SlotSide]),
        vol.Optional(ATTR_PPFD_ON): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Optional(ATTR_PPFD_OFF): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Optional(ATTR_SENSOR_ENTITY): cv.entity_id,
        vol.Optional(ATTR_TIME_ON): _DATETIME,
        vol.Optional(ATTR_TIME_OFF): _DATETIME,
        vol.Optional(ATTR_WINDOW_MINUTES, default=10.0): vol.All(_FLOAT, vol.Range(min=1, max=240)),
        vol.Optional(ATTR_CLEAR, default=False): cv.boolean,
    }
)

RESET_OPERATING_HOURS_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_GROW_LIGHT): _NAME})

_LINK = vol.All(cv.string, vol.Length(max=500))
#: A grow light type (global, like a container type). Every value is optional and stays "not set" when omitted: no numbers
#: are invented, the values come from the datasheet that ``source`` and ``link`` name.
CREATE_GROW_LIGHT_TYPE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_NAME): _NAME,
        vol.Optional(ATTR_MANUFACTURER): cv.string,
        vol.Optional(ATTR_MODEL): cv.string,
        vol.Optional(ATTR_POWER_W): _POSITIVE,
        vol.Optional(ATTR_PPF): _POSITIVE,
        vol.Optional(ATTR_EFFICIENCY): _POSITIVE,
        vol.Optional(ATTR_BEAM_ANGLE): vol.All(_FLOAT, vol.Range(min=0, max=180)),
        vol.Optional(ATTR_SPECTRUM_PRESET): vol.In([p.value for p in SpectrumPreset]),
        vol.Optional(ATTR_SPECTRUM_SHARES): _SPECTRUM_SHARES,
        vol.Optional(ATTR_SOURCE_TEXT): cv.string,
        vol.Optional(ATTR_LINK): _LINK,
    }
)


def _grow_light_type(hass: HomeAssistant, reference: str) -> GrowLightType:
    """The grow light type a service names (id, ``preset:`` id or name); unknown or archived is refused."""
    return _resolve(_global(hass).repository, GrowLightType, reference, id_prefixes=("preset:",))


def _slot_row(repo: Any, slot: Slot) -> dict[str, Any]:
    spot = next((s for s in repo.list(Spot) if s.id == slot.spot_id), None)
    return {
        "slot_id": slot.id, "spot_id": slot.spot_id, "spot": spot.name if spot is not None else "",
        "level": slot.level, "index": slot.index, "side": slot.side.value if slot.side is not None else None,
    }


async def _async_slot_ppfd_total(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """PPFD at slots as the sum over all grow lights, with the contribution (or the causes) of every lamp. Read-only."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    data = call.data
    if data.get(ATTR_SLOT_ID):
        slots = [_get_active(repo, Slot, data[ATTR_SLOT_ID])]
    elif data.get(ATTR_SPOT) and (ATTR_LEVEL in data or ATTR_SLOT_INDEX in data):
        slots = [_resolve_slot(repo, {**data, ATTR_LEVEL: data.get(ATTR_LEVEL, 0), ATTR_SLOT_INDEX: data.get(ATTR_SLOT_INDEX, 0)})]
    elif data.get(ATTR_SPOT):
        spot = _resolve(repo, Spot, data[ATTR_SPOT])
        slots = [s for s in repo.list(Slot) if isinstance(s, Slot) and s.spot_id == spot.id]
    else:
        slots = [s for s in repo.list(Slot) if isinstance(s, Slot)]
    module = ALL_MODULES["E"](_module_context(hass, entry))
    rows = []
    for slot in sorted(slots, key=lambda s: (s.spot_id, s.level, s.index)):
        result = module.slot_ppfd_total(slot.id)
        rows.append(
            {
                **_slot_row(repo, slot), "status": result.status.value, "value": to_dict(result.value),
                "assumptions": list(result.assumptions), "causes": list(result.causes),
            }
        )
    return {"slots": rows}


async def _async_lamp_energy(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Planned energy of the lights per day and for a month (default: this month): on-hours x power + off-hours x standby.

    Stage C1: each day of the month counts its own lamp time, shortened by the season photoperiod in force that day; the days
    are those of Home Assistant's time zone (the clock of the light plan) and today tells the past from the future.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    now = dt_util.now()
    return _module_response(hass, entry, "E", "lamp_energy", call.data.get(ATTR_DAY) or now.date(), dt_util.get_default_time_zone(), now)


async def _async_calibrate_grow_light(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Store a calibration factor on a lamp from two PAR readings (or the sensor history), or remove it (``clear``)."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    data = call.data
    light = _resolve(repo, GrowLight, data[ATTR_GROW_LIGHT])
    if data[ATTR_CLEAR]:
        given = (ATTR_SLOT_ID, ATTR_SPOT, ATTR_PPFD_ON, ATTR_PPFD_OFF, ATTR_SENSOR_ENTITY, ATTR_TIME_ON, ATTR_TIME_OFF)
        if any(key in data for key in given):
            raise _service_error("calibration_clear_alone")
        repo.update(dataclasses.replace(light, calibration=None))
        _commit(hass, entry)
        return {"grow_light_id": light.id, "stored": False, "cleared": True}
    slot = _resolve_slot(repo, data)
    now = dt_util.utcnow()
    if ATTR_PPFD_ON in data or ATTR_PPFD_OFF in data:
        module = ALL_MODULES["E"](_module_context(hass, entry))
        result = module.calibrate_lamp(
            light.id, slot.id, now, ppfd_on=data.get(ATTR_PPFD_ON), ppfd_off=data.get(ATTR_PPFD_OFF),
            sensor_entity_id=data.get(ATTR_SENSOR_ENTITY),
        )
        response = _result_response(result)
    else:
        built = _recorder_module(hass, entry, "E")
        if built is None:
            return _NO_RECORDER
        module, source = built
        result = await source.async_run(
            lambda: module.calibrate_lamp(
                light.id, slot.id, now, sensor_entity_id=data.get(ATTR_SENSOR_ENTITY), time_on=data.get(ATTR_TIME_ON),
                time_off=data.get(ATTR_TIME_OFF), window_minutes=data[ATTR_WINDOW_MINUTES],
            )
        )
        response = _result_response(result, source)
    stored = result.value is not None
    if stored:
        repo.update(dataclasses.replace(light, calibration=result.value))
        _commit(hass, entry)
    response.update({"grow_light_id": light.id, "stored": stored, "cleared": False})
    return response


async def _async_reset_operating_hours(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set the operating hours of a lamp back to 0 (the lamp was replaced); counting starts again now.

    Operating-hours reminders of the lamp start from 0 again. The state of the light entity is only read.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    light = _resolve(repo, GrowLight, call.data[ATTR_GROW_LIGHT])
    state = hass.states.get(light.entity_id)
    is_on = None if state is None or state.state in ("unavailable", "unknown") else state.state == "on"
    updated = reset_hours(light, dt_util.utcnow(), is_on=is_on)
    repo.update(updated)
    for reminder in repo.list(Reminder):
        if isinstance(reminder, Reminder) and reminder.trigger.kind is TriggerKind.OPERATING_HOURS and reminder.subject_id == light.id:
            repo.update(dataclasses.replace(reminder, hours_at_done=0.0))
    _commit(hass, entry)
    return {
        "grow_light_id": light.id, "operating_hours": updated.operating_hours,
        "operating_hours_since": _iso(updated.operating_hours_since),
    }


async def _async_create_grow_light_type(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Create a grow light type (global). Only the values given are stored; the rest stays "not set"."""
    global_data = _global(hass)
    data = call.data
    _check_name_free(global_data.repository, GrowLightType, data[ATTR_NAME])
    fields = {
        "manufacturer": data.get(ATTR_MANUFACTURER, ""), "model": data.get(ATTR_MODEL, ""), "power_w": data.get(ATTR_POWER_W),
        "ppf_umol_s": data.get(ATTR_PPF), "efficiency_umol_j": data.get(ATTR_EFFICIENCY),
        "beam_angle_deg": data.get(ATTR_BEAM_ANGLE),
        "spectrum_preset": _light_value(ATTR_SPECTRUM_PRESET, data[ATTR_SPECTRUM_PRESET]) if ATTR_SPECTRUM_PRESET in data else None,
        "spectrum_shares": _light_value(ATTR_SPECTRUM_SHARES, data[ATTR_SPECTRUM_SHARES]) if ATTR_SPECTRUM_SHARES in data else None,
        "source": data.get(ATTR_SOURCE_TEXT), "link": data.get(ATTR_LINK),
    }
    light_type = GrowLightType(name=data[ATTR_NAME], **fields)
    global_data.repository.add(light_type)  # validates first (positive values, link)
    global_data.async_schedule_save()
    return {"grow_light_type_id": light_type.id}


# ---- stage LC: the light control (read only) --------------------------------------------------------------------------------

LIGHT_CONTROL_STATUS_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional("log_limit", default=100): vol.All(vol.Coerce(int), vol.Range(min=1, max=1000))}
)


def _event_row(event: LightSwitchEvent, names: dict[str, str]) -> dict[str, Any]:
    params: dict[str, Any] = dict(event.params)
    if "dim" in params:
        try:
            params["dim"] = float(params["dim"])
        except ValueError:
            pass
    return {
        "id": event.id, "at": _iso(event.at), "grow_light_id": event.grow_light_id, "grow_light": names.get(event.grow_light_id, ""),
        "entity_id": event.entity_id, "from_state": event.from_state, "to_state": event.to_state,
        "brightness_pct": event.brightness_pct, "trigger": event.trigger, "outcome": event.outcome, "error": event.error,
        "reason": Note(event.reason_key, params) if event.reason_key else "",
    }  # fmt: skip


async def _async_light_control_status(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """What the light control would do now and what it did: release, approvals per zone, decisions per light, the log.

    Read only: it decides with the same rules as the executor but sends nothing and calls no service. In the demo world every
    light is blocked ("the demo world never switches anything").
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    now = dt_util.now()
    env, decisions = evaluate(hass, entry, now, global_repository=_global(hass).repository)
    approvals = [a for a in repo.list(ControlApproval, include_archived=True) if isinstance(a, ControlApproval)]
    zones = []
    for zone in repo.list(LightZone):
        if not isinstance(zone, LightZone):
            continue
        mine = [a for a in approvals if a.target_kind is ApprovalTargetKind.LIGHT_ZONE and a.target_id == zone.id]
        granted = next((a for a in mine if a.is_granted), None)
        pending = next((a for a in mine if not a.revoked and not a.archived and a.approved_at is None), None)
        state = "granted" if granted else "requested" if pending else "none"
        shown = granted or pending
        # Stage LC2: a granted approval allows switching only when it covers every planting of the zone in its current phase.
        coverage = approval_blocks(zone.id, env.zone_plantings.get(zone.id, ()), env.approvals)
        zones.append({
            "id": zone.id, "name": zone.name, "approval": state, "approval_id": shown.id if shown else None,
            "crop_id": shown.crop_id if shown else None, "approved_at": _iso(shown.approved_at) if shown else None,
            "covers": not coverage, "coverage_blocks": [n for _code, n in coverage],
            "plantings": [{"planting_id": p.planting_id, "crop_id": p.crop_id, "phase_id": p.phase_id} for p in env.zone_plantings.get(zone.id, ())],
        })  # fmt: skip
    names = {g.id: g.name for g in repo.list(GrowLight, include_archived=True)}
    log = [e for e in repo.list(LightSwitchEvent, include_archived=True) if isinstance(e, LightSwitchEvent)]
    log.sort(key=lambda e: e.at.isoformat() if e.at else "")
    log.reverse()  # newest first; lines with equal times keep the newest-appended first
    rows = [_event_row(e, names) for e in log[: call.data["log_limit"]]]
    controller = entry.runtime_data.light_control
    blocks = environment_blocks(env)
    lights = [
        {
            "id": d.light_id, "name": d.name, "entity_id": d.entity_id, "light_zone_id": d.zone_id,
            "desired_on": d.desired_on, "desired_dim_percent": d.desired_dim_percent, "current_on": d.current_on,
            "current_dim_percent": d.current_dim_percent, "in_sync": d.in_sync, "would_switch": bool(d.actions),
            "blocked": bool(d.block_codes), "block_codes": list(d.block_codes), "blocks": list(d.blocks),
            "deferred_until": _iso(d.deferred_until), "next_change": _iso(d.next_change), "status": d.status or "",
            "ramp": d.ramp or "",
            "emhass": d.emhass or "",  # stage E1: the EMHASS plan is followed, or why the stored schedule applies
            "last_action": next((r for r in rows if r["grow_light_id"] == d.light_id), None),
        }
        for d in decisions
    ]  # fmt: skip
    return {
        "release_on": release_is_on(entry), "demo_world": is_demo_world(entry), "checked_at": _iso(now),
        "last_run": _iso(controller.last_run) if controller is not None else None,
        "environment_blocks": [n for _code, n in blocks], "acting_possible": not blocks,
        "parameters": parameter_rows(), "min_switch_interval_min": MIN_SWITCH_INTERVAL.total_seconds() / 60,
        "reconcile_minutes": RECONCILE_MINUTES, "zones": zones, "lights": lights, "log": rows,
        "last_action": rows[0] if rows else None,
    }  # fmt: skip

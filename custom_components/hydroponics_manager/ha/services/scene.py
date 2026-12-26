"""Isometric greenhouse view (stage W3-A): the scene, the sky (sun, sun path, sky phase, moon, weather) and the options.

Read services return plain data for the renderer of the panel (stage W3-B) and later the dashboard cards. The site is
the greenhouse's own or the Home Assistant location, read at call time and never returned, stored or logged. The current
sun position prefers Home Assistant's ``sun.sun`` (azimuth, elevation) and says which source it used; the sun path, a
given time and the moon always use the core calculation. Not tied to a module switch (developer decision 109): module A
is always on, and the sky is drawing only.
"""

import dataclasses
import math
from datetime import datetime
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE
from ...core.astronomy import moon_state
from ...core.demo import demo_air_temperature
from ...core.errors import NotFound, UnitError
from ...core.model.circuit import MeasuredQuantity
from ...core.units import convert
from ...core.model.greenhouse import Greenhouse
from ...core.modules.e_lighting import LightingModule
from ...core.model.scene import CHOICE_OPTIONS, DISPLAY_OPTIONS, SceneSettings
from ...core.scene import build_scene, display_options, scene_settings
from ...core.serde import to_dict
from ...core.sky import finite_number, moon_path, sky_phase, sun_path, weather_category
from ...core.stars import catalogue_info, star_positions
from ...core.sun import NoaaSunPosition
from ..data import HydroponicsConfigEntry
from .common import (
    _DATETIME,
    ATTR_AT,
    ATTR_CLEAR,
    ATTR_ENTRY_ID,
    ATTR_WEATHER_ENTITY,
    _commit,
    _get_active,
    _get_entry,
    _iso,
    _assignment_of,
    _module_context,
    _result_response,
    _service_error,
    _site,
    _view_entry,
)
from ...core.texts import note

#: Home Assistant's built-in sun entity (the ``sun`` integration); read only, never required.
SUN_ENTITY = "sun.sun"
_UNAVAILABLE = ("unavailable", "unknown")

GREENHOUSE_SCENE_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_AT): _DATETIME})

SKY_STATE_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_AT): _DATETIME})

STAR_POSITIONS_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_AT): _DATETIME})

SCENE_OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        **{vol.Optional(key): cv.boolean for key in DISPLAY_OPTIONS},
        **{vol.Optional(key): vol.In(values) for key, values in CHOICE_OPTIONS.items()},
        vol.Optional(ATTR_WEATHER_ENTITY): cv.entity_domain("weather"),
        # back to the default (an option) or no weather entity any more
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In([*DISPLAY_OPTIONS, *CHOICE_OPTIONS, ATTR_WEATHER_ENTITY])]),
    }
)


def _options_response(settings: SceneSettings | None) -> dict[str, Any]:
    return {
        "options": display_options(settings),
        "weather_entity_id": settings.weather_entity_id if settings is not None else None,
    }


async def _async_greenhouse_scene(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Everything the isometric view draws, in greenhouse coordinates (m), with the slot states at ``at`` (default now)."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    now = call.data.get(ATTR_AT) or dt_util.utcnow()
    context = _module_context(hass, entry)
    result = build_scene(context, data.greenhouse_id or "", entry.entry_id, now)
    response = _result_response(result)
    if data.is_demo and isinstance(response["value"], dict):
        _simulate_demo_lamps(context, response["value"], dt_util.as_local(now))
    air = _air_temperature(hass, entry, call.data.get(ATTR_AT) is None, dt_util.as_local(now))
    if isinstance(response["value"], dict):
        response["value"]["air_temperature"] = air  # inside the value: that is what the view is given
    return {**response, **_options_response(scene_settings(_view_entry(hass, entry).runtime_data.repository))}


def _air_temperature(hass: HomeAssistant, entry: HydroponicsConfigEntry, for_now: bool, local_now: datetime) -> dict[str, Any]:  # noqa: FBT001
    """The greenhouse air temperature (degC) for the view's corner label: the assigned sensor now, the demo's made-up curve in
    the demo, else unknown (``value`` ``None``) with the reason. Never invented for a real greenhouse."""
    data = entry.runtime_data
    row: dict[str, Any] = {"value": None, "entity_id": None, "source": "none", "reason": None}
    if data.is_demo:
        return {**row, "value": demo_air_temperature(local_now.hour + local_now.minute / 60.0), "source": "demo"}
    if not for_now:
        return {**row, "reason": "only_current"}
    sensor = _assignment_of(data.repository, MeasuredQuantity.AIR_TEMPERATURE)
    if sensor is None:
        return {**row, "reason": "not_assigned"}
    row = {**row, "entity_id": sensor.entity_id, "source": "sensor"}
    state = hass.states.get(sensor.entity_id)
    if state is None or state.state in _UNAVAILABLE:
        return {**row, "reason": "entity_unavailable"}
    try:
        value = convert(float(state.state), sensor.input_unit, "temperature")
    except (ValueError, UnitError):
        return {**row, "reason": "not_a_number"}
    return {**row, "value": value} if math.isfinite(value) else {**row, "reason": "not_a_number"}


def _simulate_demo_lamps(context: Any, scene: dict[str, Any], local_now: datetime) -> None:
    """The demo's lamps do not exist in Home Assistant (owner 2026-11-04: simulate them): each lamp of a light zone gets a
    ``simulated_state`` from the zone's schedule, on at full brightness inside a window and off outside; a lamp without a
    usable zone schedule gets none and stays unknown. Stage C1: the schedule of today as the light plan reads it, shortened
    by the season photoperiod in force (``LightingModule.zone_lit_day``)."""
    lighting = LightingModule(context)
    minute = local_now.hour * 60 + local_now.minute
    days: dict[str, list[bool] | None] = {}
    for light in scene.get("lights") or []:
        zone_id = light.get("light_zone_id") or ""
        if zone_id not in days:
            days[zone_id] = lighting.zone_lit_day(zone_id, local_now)[0] if zone_id else None
        lit = days[zone_id]
        if lit is not None:
            light["simulated_state"] = {"state": "on", "attributes": {"brightness": 255}} if lit[minute] else {"state": "off", "attributes": {}}


def _sun_entity(hass: HomeAssistant) -> tuple[float, float] | None:
    """Azimuth and elevation of ``sun.sun`` when it reports both as numbers, else ``None``."""
    state = hass.states.get(SUN_ENTITY)
    if state is None or state.state in _UNAVAILABLE:
        return None
    azimuth, elevation = finite_number(state.attributes.get("azimuth")), finite_number(state.attributes.get("elevation"))
    if azimuth is None or elevation is None:
        return None
    return azimuth, elevation


def _weather(hass: HomeAssistant, settings: SceneSettings | None, for_now: bool) -> dict[str, Any]:  # noqa: FBT001
    """The assigned weather entity mapped to the view's categories; ``unknown`` with the reason when there is none."""
    entity_id = settings.weather_entity_id if settings is not None else None
    row: dict[str, Any] = {
        "entity_id": entity_id, "available": False, "condition": None, "category": "unknown", "cloud_coverage": None,
        "wind_speed": None, "wind_speed_unit": None, "wind_bearing": None, "temperature": None,
        "reason": None,
    }  # fmt: skip
    if entity_id is None:
        return {**row, "reason": "not_assigned"}
    if not for_now:
        return {**row, "reason": "only_current"}  # a weather entity says nothing about another time
    state = hass.states.get(entity_id)
    if state is None:
        return {**row, "reason": "entity_not_found"}
    if state.state in _UNAVAILABLE:
        return {**row, "reason": "entity_unavailable"}
    attributes = state.attributes
    unit = attributes.get("wind_speed_unit")
    try:  # the outdoor temperature of the entity, in degC (a weather entity reports its own unit, usually degC)
        outdoor = convert(float(attributes.get("temperature")), attributes.get("temperature_unit") or "°C", "temperature")  # type: ignore[arg-type]
    except (TypeError, ValueError, UnitError):
        outdoor = None
    row["temperature"] = outdoor if outdoor is not None and math.isfinite(outdoor) else None
    return {
        **row, "available": True, "condition": state.state, "category": weather_category(state.state),
        "cloud_coverage": finite_number(attributes.get("cloud_coverage")), "wind_speed": finite_number(attributes.get("wind_speed")),
        "wind_speed_unit": unit if isinstance(unit, str) else None, "wind_bearing": finite_number(attributes.get("wind_bearing")),
    }  # fmt: skip


def _location_source(entry: HydroponicsConfigEntry) -> str:
    data = entry.runtime_data
    try:
        greenhouse = data.repository.get(Greenhouse, data.greenhouse_id or "")
    except NotFound:
        return "home_assistant"
    own = greenhouse.latitude is not None and greenhouse.longitude is not None  # type: ignore[attr-defined]
    return "greenhouse" if own else "home_assistant"


async def _async_sky_state(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Sun now (``sun.sun`` preferred, else calculated), today's sun path, sky phase, moon and weather. Read-only."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    given: datetime | None = call.data.get(ATTR_AT)
    when = given or dt_util.utcnow()
    latitude, longitude, elevation_m, zone = await _site(hass, entry)
    source = NoaaSunPosition()
    calculated = source.position(when, latitude, longitude, elevation_m)
    live = _sun_entity(hass) if given is None else None
    if live is not None:
        sun = {
            "status": "valid", "azimuth": live[0], "elevation": live[1], "source": SUN_ENTITY,
            "assumptions": [note("scene.position_home_assistant_sun_integration_reports")],
        }  # fmt: skip
    else:
        value = calculated.value
        sun = {
            "status": calculated.status.value, "azimuth": value.azimuth if value else None,
            "elevation": value.elevation if value else None, "source": "calculated", "assumptions": list(calculated.assumptions),
        }  # fmt: skip
    sun["above_horizon"] = sun["elevation"] > 0 if sun["elevation"] is not None else None
    sky = to_dict(sky_phase(sun["elevation"])) if sun["elevation"] is not None else None
    day = when.astimezone(zone).date()
    path = sun_path(source, day, latitude, longitude, elevation_m, zone)
    moon = moon_state(when, latitude, longitude)
    moon_track = moon_path(when, latitude, longitude)
    moon_row = {**_result_response(moon)}
    if moon.value is not None:
        moon_row["value"]["above_horizon"] = moon.value.elevation > 0
    settings = scene_settings(_view_entry(hass, entry).runtime_data.repository)
    return {
        "at": _iso(when), "location_source": _location_source(entry), "sun": sun, "sky": sky,
        "sun_path": _result_response(path), "moon": moon_row, "moon_path": _result_response(moon_track), "weather": _weather(hass, settings, given is None),
        **_options_response(settings),
    }  # fmt: skip


async def _async_star_positions(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The bright stars above the horizon of the greenhouse site at ``at`` (default now), calculated; read-only (stage 3D).

    A separate service, not part of ``sky_state``, which the dashboard cards poll. The site is read at call time and never
    returned, stored or logged; azimuth is the compass bearing like the sun's (0 = north, clockwise).
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    when = call.data.get(ATTR_AT) or dt_util.utcnow()
    latitude, longitude, _elevation_m, _zone = await _site(hass, entry)
    await hass.async_add_executor_job(catalogue_info)  # reads the data file once, outside the event loop
    info = catalogue_info()
    return {
        "at": _iso(when), "location_source": _location_source(entry), "stars": _result_response(star_positions(when, latitude, longitude)),
        "catalogue": {"name": info["catalogue"], **{key: info[key] for key in ("source_url", "licence", "licence_url", "accessed")}},
    }  # fmt: skip


async def _async_scene_options(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Read the view's display options and weather entity; with values, set them (``clear``: back to default / none).

    They belong to the real entry also while the demo is on (``_view_entry``, owner decision 2026-11-04)."""
    entry = _view_entry(hass, _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE))
    data = entry.runtime_data
    repo = data.repository
    clear = list(dict.fromkeys(call.data[ATTR_CLEAR]))
    both = sorted(key for key in clear if key in call.data)
    if both:
        raise _service_error("value_set_and_cleared", field=", ".join(both))
    given = {key: call.data[key] for key in (*DISPLAY_OPTIONS, *CHOICE_OPTIONS) if key in call.data}
    settings = scene_settings(repo)
    if not given and not clear and ATTR_WEATHER_ENTITY not in call.data:
        return {**_options_response(settings), "changed": False}
    greenhouse = _get_active(repo, Greenhouse, data.greenhouse_id or "")
    current = settings or SceneSettings(greenhouse_id=greenhouse.id)
    options = {key: value for key, value in current.options.items() if key not in clear}
    options.update(given)
    weather = None if ATTR_WEATHER_ENTITY in clear else call.data.get(ATTR_WEATHER_ENTITY, current.weather_entity_id)
    updated = dataclasses.replace(current, options=options, weather_entity_id=weather)
    updated.validate()
    if settings is None:
        repo.add(updated)
    else:
        repo.update(updated)
    _commit(hass, entry)
    return {**_options_response(updated), "changed": True}

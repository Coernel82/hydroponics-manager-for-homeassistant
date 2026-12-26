"""Greenhouse envelope (stage W3-D): surfaces and materials, floor build-up, infiltration, H = H_T + H_V, calibration.

``greenhouse_envelope`` reads the table and the totals; ``set_greenhouse_envelope`` sets materials per surface, the
infiltration class and the user's own values; ``set_floor_build_up`` sets the floor layers (or the owner's build-up from
a planning script, only when the user asks for it); ``envelope_calibration`` fits the night cooling (read only);
``set_heating_power`` (stage W3-F3) sets the greenhouse's own heating power with its origin, used by the climate check
when no heat system zone states a power. The envelope read and the writes are not tied to a module switch (module A
data); the calibration belongs to module L.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE
from ...core.envelope import (
    heat_capacity_estimate,
    infiltration_rows,
    solar_face_rows,
    material_rows,
    floor_preset_build_up,
    face_extents,
    floor_result,
    surface_geometry,
)
from ...core.envelope_calibration import CALIBRATION_DEFAULTS, calibrate
from ...core.envelope_catalogue import (
    AIR_HEAT_CAPACITY,
    GROUND_CONDUCTIVITY_UNKNOWN_SOIL,
    INFILTRATION_CLASSES,
    MATERIALS,
    FLOOR_PRESET_ALIASES,
    FLOOR_PRESETS,
    R_SE,
    R_SI_DOWN,
    WIND_COEFFICIENT,
)
from ...core.model.circuit import MeasuredQuantity, SensorAssignment
from ...core.model.greenhouse import FaceGlazing, FloorBuildUp, FloorLayer, GlazedArea, Greenhouse
from ...core.serde import to_dict
from ...core.sun import NoaaSunPosition
from ..data import HydroponicsConfigEntry
from ..timeseries import HistorySource
from .common import (
    _FLOAT,
    ATTR_CLEAR,
    ATTR_ENTRY_ID,
    _assignment_of,
    _commit,
    _envelope_of,
    _get_active,
    _get_entry,
    _result_response,
    _service_error,
    _site,
)
from ...core.texts import note

ATTR_SURFACES = "surfaces"
ATTR_SURFACE = "surface"
ATTR_MATERIAL = "material"
ATTR_U_VALUE = "u_value"
ATTR_LIGHT = "light_transmission"
SURFACE_GROUPS = ("all", "walls", "roof")
SETTING_FIELDS = (
    "infiltration_class", "infiltration_n0", "infiltration_wind_coefficient", "effective_heat_capacity_wh_per_k",
    "heat_loss_coefficient_w_per_k",
)  # fmt: skip
_GREENHOUSE_FIELD = {"heat_loss_coefficient_w_per_k": "heat_loss_coefficient"}
FLOOR_FIELDS = ("heated_layer_index", "wall_thickness_m", "ground_conductivity", "slab_area_m2", "slab_perimeter_m")
_POSITIVE = vol.All(_FLOAT, vol.Range(min=0, min_included=False))
_NON_NEGATIVE = vol.All(_FLOAT, vol.Range(min=0))
#: Developer default: rounding slack (m) when a glazed rectangle ends exactly at the edge of its face.
_FACE_TOLERANCE = 1e-6

ATTR_GLAZED_AREAS = "glazed_areas"
_GLAZED_AREA = vol.Schema(
    {
        vol.Required("x"): _NON_NEGATIVE,
        vol.Required("y"): _NON_NEGATIVE,
        vol.Required("width"): _POSITIVE,
        vol.Required("height"): _POSITIVE,
    }
)

_SURFACE_ITEM = vol.Schema(
    {
        vol.Required(ATTR_SURFACE): cv.string,
        vol.Optional(ATTR_MATERIAL): vol.In(list(MATERIALS)),
        vol.Optional(ATTR_U_VALUE): _POSITIVE,
        vol.Optional(ATTR_LIGHT): vol.All(_FLOAT, vol.Range(min=0, max=1)),
        # stage P4R: the glazed rectangles inside the face (replaces the list; ``clear`` them to draw the whole face glazed)
        vol.Optional(ATTR_GLAZED_AREAS): vol.All(cv.ensure_list, [_GLAZED_AREA]),
        vol.Optional(ATTR_CLEAR, default=list): vol.All(
            cv.ensure_list, [vol.In([ATTR_MATERIAL, ATTR_U_VALUE, ATTR_LIGHT, ATTR_GLAZED_AREAS])]
        ),
    }
)
_LAYER_ITEM = vol.Schema(
    {
        vol.Required("name"): cv.string,
        vol.Required("thickness_mm"): _POSITIVE,
        vol.Optional("conductivity"): _POSITIVE,
        vol.Optional("r_value"): _NON_NEGATIVE,
    }
)

GREENHOUSE_ENVELOPE_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional("wind_speed_m_s"): _NON_NEGATIVE}
)
SET_GREENHOUSE_ENVELOPE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_SURFACES): vol.All(cv.ensure_list, [_SURFACE_ITEM]),
        vol.Optional("infiltration_class"): vol.In(list(INFILTRATION_CLASSES)),
        vol.Optional("infiltration_n0"): _NON_NEGATIVE,
        vol.Optional("infiltration_wind_coefficient"): _NON_NEGATIVE,
        vol.Optional("effective_heat_capacity_wh_per_k"): _POSITIVE,
        vol.Optional("heat_loss_coefficient_w_per_k"): _POSITIVE,
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In(SETTING_FIELDS)]),
    }
)
SET_FLOOR_BUILD_UP_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional("preset"): vol.In([*FLOOR_PRESETS, *FLOOR_PRESET_ALIASES]),
        vol.Optional("layers"): vol.All(cv.ensure_list, [_LAYER_ITEM]),
        vol.Optional("heated_layer_index"): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional("wall_thickness_m"): _POSITIVE,
        vol.Optional("ground_conductivity"): _POSITIVE,
        vol.Optional("slab_area_m2"): _POSITIVE,
        vol.Optional("slab_perimeter_m"): _POSITIVE,
        vol.Optional("remove", default=False): cv.boolean,
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In(FLOOR_FIELDS)]),
    }
)
SET_HEATING_POWER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional("power_w"): vol.All(_FLOAT, vol.Range(min=0, min_included=False, max=1_000_000)),
        # where the number comes from (data sheet, planning file); kept with the power
        vol.Optional("note"): vol.All(cv.string, vol.Length(max=500)),
        vol.Optional(ATTR_CLEAR, default=False): cv.boolean,
    }
)
ENVELOPE_CALIBRATION_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional("days", default=30): vol.All(vol.Coerce(int), vol.Range(min=3, max=120)),
        vol.Optional("include_unknown_heating", default=False): cv.boolean,
        vol.Optional("heat_capacity_wh_per_k"): _POSITIVE,
    }
)


# -- helpers -------------------------------------------------------------------------------------------------------


def _sensors(repo: Any) -> dict[str, str | None]:
    return {
        key: (a.entity_id if (a := _assignment_of(repo, q)) is not None else None)
        for key, q in (
            ("inside", MeasuredQuantity.AIR_TEMPERATURE), ("outside", MeasuredQuantity.OUTDOOR_TEMPERATURE),
            ("wind", MeasuredQuantity.WIND_SPEED), ("heating", MeasuredQuantity.HEATING_STATE),
        )
    }  # fmt: skip


def _constant(c: Any) -> dict[str, Any]:
    return {"value": c.value, "unit": c.unit, "source": c.source, "evidence": c.evidence, "note": c.note}


def _envelope_response(hass: HomeAssistant, entry: HydroponicsConfigEntry, wind_given: float | None = None) -> dict[str, Any]:
    result, wind, greenhouse = _envelope_of(hass, entry, wind_given)
    return {
        **_result_response(result),
        "wind": wind,
        "settings": {
            "infiltration_class": greenhouse.infiltration_class, "infiltration_n0": greenhouse.infiltration_n0,
            "infiltration_wind_coefficient": greenhouse.infiltration_wind_coefficient,
            "effective_heat_capacity_wh_per_k": greenhouse.effective_heat_capacity_wh_per_k,
            "heat_loss_coefficient_w_per_k": greenhouse.heat_loss_coefficient,
            "heating_power_w": greenhouse.heating_power_w, "heating_power_note": greenhouse.heating_power_note,
            # stage AV: the availability switch of the heating power (set_heat_source_available, kind greenhouse_heating)
            "heating_available": greenhouse.heating_available, "heating_available_note": greenhouse.heating_available_note,
            "heating_available_changed_at": greenhouse.heating_available_changed_at.isoformat() if greenhouse.heating_available_changed_at else None,
        },
        # stage W3-F3: what the hourly climate model uses of the envelope
        "heat_capacity": to_dict(heat_capacity_estimate(greenhouse)),
        "solar_faces": to_dict(solar_face_rows(greenhouse)),
        "floor_layers": to_dict(greenhouse.floor.layers) if greenhouse.floor is not None else [],
        "sensors": _sensors(entry.runtime_data.repository),
        "materials": material_rows(),
        "infiltration_classes": infiltration_rows(),
        "constants": {
            c.key: _constant(c) for c in (AIR_HEAT_CAPACITY, R_SI_DOWN, R_SE, GROUND_CONDUCTIVITY_UNKNOWN_SOIL, WIND_COEFFICIENT)
        },
        "floor_presets": {
            key: {
                "source": plan["source"], "layer_count": len(plan["layers"]),  # type: ignore[arg-type]
                "u_whole": floor_result(greenhouse, floor_preset_build_up(key)).u_whole,
            }
            for key, plan in FLOOR_PRESETS.items()
        },
    }


# -- services ------------------------------------------------------------------------------------------------------


async def _async_greenhouse_envelope(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Surfaces with material, light transmission, U and U*A, the floor, infiltration and H (ranges). Read-only."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    return _envelope_response(hass, entry, call.data.get("wind_speed_m_s"))


def _surface_keys(greenhouse: Greenhouse, name: str) -> list[str]:
    geometry, _ = surface_geometry(greenhouse)
    keys = [s.key for s in geometry]
    if name == "all":
        return keys
    if name in ("walls", "roof"):
        return [k for k in keys if k.startswith("wall_" if name == "walls" else "roof_")]
    if name not in keys:
        raise _service_error("surface_unknown", surface=name, known=", ".join(keys) or "-")
    return [name]


def _glazed_areas(greenhouse: Greenhouse, face: str, rows: list[dict[str, float]]) -> tuple[GlazedArea, ...]:
    """The rectangles as the model's ``GlazedArea``, each inside its face (width along the plan edge, height up the face)."""
    extent = face_extents(greenhouse).get(face)
    if extent is None:
        raise _service_error("glazed_area_face_unknown", face=face)
    areas = tuple(GlazedArea(x=r["x"], y=r["y"], width=r["width"], height=r["height"]) for r in rows)
    for area in areas:
        if area.x + area.width > extent[0] + _FACE_TOLERANCE or area.y + area.height > extent[1] + _FACE_TOLERANCE:
            raise _service_error("glazed_area_outside_face", face=face, width=round(extent[0], 3), height=round(extent[1], 3))
    return areas


async def _async_set_greenhouse_envelope(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set materials or own values per surface (or ``all``/``walls``/``roof``) and the envelope settings."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    clear = set(call.data[ATTR_CLEAR])
    for key in SETTING_FIELDS:
        if key in clear and key in call.data:
            raise _service_error("value_set_and_cleared", field=key)
    glazing = dict(greenhouse.glazing)
    for item in call.data.get(ATTR_SURFACES, []):
        item_clear = set(item[ATTR_CLEAR])
        for key in (ATTR_MATERIAL, ATTR_U_VALUE, ATTR_LIGHT, ATTR_GLAZED_AREAS):
            if key in item_clear and key in item:
                raise _service_error("value_set_and_cleared", field=key)
        for key in _surface_keys(greenhouse, item[ATTR_SURFACE]):
            face = glazing.get(key) or FaceGlazing()
            changes = {k: item[k] for k in (ATTR_MATERIAL, ATTR_U_VALUE, ATTR_LIGHT) if k in item}
            changes.update(dict.fromkeys(item_clear & {ATTR_MATERIAL, ATTR_U_VALUE, ATTR_LIGHT}))
            if ATTR_GLAZED_AREAS in item:
                changes["glazed_areas"] = _glazed_areas(greenhouse, key, item[ATTR_GLAZED_AREAS])
            elif ATTR_GLAZED_AREAS in item_clear:
                changes["glazed_areas"] = ()
            glazing[key] = dataclasses.replace(face, **changes)
    changes: dict[str, Any] = {"glazing": glazing}
    for key in SETTING_FIELDS:
        field = _GREENHOUSE_FIELD.get(key, key)
        if key in clear:
            changes[field] = None
        elif key in call.data:
            changes[field] = call.data[key]
    changed = dataclasses.replace(greenhouse, **changes)
    changed.validate()
    data.repository.update(changed)
    _commit(hass, entry)
    return _envelope_response(hass, entry)


async def _async_set_floor_build_up(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set the floor layers (bottom first) and the slab values, the owner's build-up (``preset: very_well_insulated``), or remove it."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    clear = set(call.data[ATTR_CLEAR])
    if "preset" in call.data and "layers" in call.data:
        raise _service_error("floor_preset_and_layers")
    for key in FLOOR_FIELDS:
        if key in clear and key in call.data:
            raise _service_error("value_set_and_cleared", field=key)
    if call.data["remove"]:
        floor = None
    else:
        if "preset" in call.data:
            floor = floor_preset_build_up(call.data["preset"])
        elif "layers" in call.data:
            layers = tuple(
                FloorLayer(name=l["name"], thickness_mm=l["thickness_mm"], conductivity=l.get("conductivity"), r_value=l.get("r_value"), origin="user")
                for l in call.data["layers"]  # noqa: E741
            )
            base = greenhouse.floor or FloorBuildUp()
            floor = dataclasses.replace(base, layers=layers, origin="user", heated_layer_index=None)
        elif greenhouse.floor is not None:
            floor = greenhouse.floor
        else:
            raise _service_error("floor_not_set")
        floor = dataclasses.replace(
            floor, **{k: call.data[k] for k in FLOOR_FIELDS if k in call.data}, **dict.fromkeys(clear)
        )
    changed = dataclasses.replace(greenhouse, floor=floor)
    changed.validate()
    data.repository.update(changed)
    _commit(hass, entry)
    return _envelope_response(hass, entry)


async def _async_set_heating_power(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set (``power_w`` with an optional ``note`` on its origin) or remove (``clear``) the greenhouse's own heating
    power; the climate check uses it when no heat system zone states a power."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    if call.data[ATTR_CLEAR] and ("power_w" in call.data or "note" in call.data):
        raise _service_error("value_set_and_cleared", field="power_w")
    if call.data[ATTR_CLEAR]:
        changed = dataclasses.replace(greenhouse, heating_power_w=None, heating_power_note=None)
    elif "power_w" in call.data:
        changed = dataclasses.replace(greenhouse, heating_power_w=call.data["power_w"], heating_power_note=call.data.get("note") or None)
    elif "note" in call.data and greenhouse.heating_power_w is not None:
        changed = dataclasses.replace(greenhouse, heating_power_note=call.data["note"] or None)
    else:
        raise _service_error("heating_power_missing")
    changed.validate()
    data.repository.update(changed)
    _commit(hass, entry)
    return _envelope_response(hass, entry)


async def async_night_calibration(
    hass: HomeAssistant, entry: HydroponicsConfigEntry, days: int, capacity: float | None, include_unknown_heating: bool = False
) -> tuple[Any, list[Any], Any]:
    """The night-cooling fit of the last ``days`` days from the history (InfluxDB first, recorder fallback). Read only.

    Returns the ``Result`` of ``core/envelope_calibration.calibrate`` (``None`` when there is no history to fit), the notes on what is
    missing and the history source used (``None`` when no source could be used). Shared by the service ``envelope_calibration`` and
    the cooling constant of the EMHASS heaters (stage E2).
    """
    repo = entry.runtime_data.repository
    sensors = _sensors(repo)
    missing = [k for k in ("inside", "outside") if sensors[k] is None]
    if missing:
        return None, [note("envelope.no_inside_temperature_sensor_assigned" if k == "inside" else "envelope.no_outside_temperature_sensor_assigned") for k in missing], None
    envelope, _, _greenhouse = _envelope_of(hass, entry)
    every = timedelta(minutes=CALIBRATION_DEFAULTS["step_minutes"])
    assignments = [a for a in repo.list(SensorAssignment) if isinstance(a, SensorAssignment)]
    source = HistorySource(
        hass, assignments, getattr(entry.runtime_data, "influx", None),
        aggregate={q: every for q in (MeasuredQuantity.AIR_TEMPERATURE, MeasuredQuantity.OUTDOOR_TEMPERATURE, MeasuredQuantity.WIND_SPEED)},
    )  # fmt: skip
    if not source.available:
        return None, [note("misc.recorder_not_loaded")], None
    latitude, longitude, elevation, zone = await _site(hass, entry)
    end = dt_util.utcnow().replace(second=0, microsecond=0)
    start = end - timedelta(days=days)
    sun = NoaaSunPosition()
    dark_below = CALIBRATION_DEFAULTS["dark_below_deg"]
    value = envelope.value

    def run() -> Any:
        series = {}
        notes = []
        for key, entity in sensors.items():
            if entity is None:
                continue
            result = source.read(entity, start, end)
            series[key] = result.value
            if result.value is None:
                notes.extend(result.causes)

        def is_dark(moment: Any) -> bool:
            pos = sun.position(moment, latitude, longitude, elevation)
            return pos.value is not None and pos.value.elevation < dark_below

        if series.get("inside") is None or series.get("outside") is None:
            return None, notes
        return calibrate(
            series["inside"], series["outside"], start, end, is_dark=is_dark, zone=zone, wind=series.get("wind"),
            heating=series.get("heating") if sensors["heating"] else None,
            h_t=value.h_t if value is not None else None, volume_m3=value.volume_m3 if value is not None else None,
            heat_capacity_wh_per_k=capacity, include_unknown_heating=include_unknown_heating,
        ), notes  # fmt: skip

    result, notes = await source.async_run(run)
    return result, list(notes), source


async def _async_envelope_calibration(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Night-cooling fit from the history (InfluxDB first, recorder fallback). Read-only; see core/envelope_calibration."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    sensors = _sensors(repo)
    _envelope, _, greenhouse = _envelope_of(hass, entry)
    capacity = call.data.get("heat_capacity_wh_per_k", greenhouse.effective_heat_capacity_wh_per_k)
    base = {
        "sensors": sensors, "days": call.data["days"], "defaults": dict(CALIBRATION_DEFAULTS),
        "include_unknown_heating": call.data["include_unknown_heating"],
    }  # fmt: skip
    result, notes, source = await async_night_calibration(hass, entry, call.data["days"], capacity, call.data["include_unknown_heating"])
    if source is None:
        return {"status": "unknown", "value": None, "assumptions": [], "causes": notes, "history_source": "none", "history_sources": {}, **base}
    if result is None:
        response = {"status": "unknown", "value": None, "assumptions": [], "causes": notes or [note("envelope.no_history_temperature_sensors")]}
        return {**source.apply(response), **base}
    return {**_result_response(result, source), **base}

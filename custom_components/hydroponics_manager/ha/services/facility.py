"""Greenhouse facility: container types, spots and slots, site, heights and floor plan, demo data, inventory."""

import dataclasses
from collections.abc import Callable
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE, module_enabled, simulation_mode_on
from ...core.compass import heading_of_bearing
from ...core.errors import Archived, DomainError, ValidationFailed
from ...core.model.circuit import (
    Circuit,
    CircuitEvent,
    Fertilizer,
    MeasuredQuantity,
    PumpValve,
    Recipe,
    SensorAssignment,
    Tank,
)
from ...core.model.common import BodyShape, CountDirection, Layout, OrientationModel
from ...core.model.container import ContainerType, Slot, Spot
from ...core.model.crops import Crop, GrowingSystem
from ...core.model.greenhouse import Greenhouse
from ...core.model.household import Demand, Household, SupplyTarget
from ...core.model.lighting import AssignmentKind, ControlPlan, ControlTargetKind, GrowLight, GrowLightType, LightZone, PlanKind
from ...core.model.planting import Occupancy, Planting, PlantingEvent, PlantingStatus, YieldEstimate
from ...core.model.reminder import Reminder
from ...core.modules import ALL_MODULES
from ...core.modules.c_season_climate import active_mode_change, last_mode_change
from ...core.planting_plan import awaiting_confirmation, cancel_refused, effective_status, first_start, start_kind
from ...core.repository import Repository
from ...core.serde import to_dict
from ...core.slotgen import generate_slots, refresh_slots
from ..devices import async_ensure_spot_device, async_rename_spot_device
from ..world import DemoWorld, async_build_world, async_store_demo_mode
from .common import (
    _FLOAT,
    _NAME,
    ATTR_BODY_DIAMETER,
    ATTR_BODY_HEIGHT,
    ATTR_BODY_LENGTH,
    ATTR_BODY_SHAPE,
    ATTR_BODY_WIDTH,
    ATTR_CIRCUIT,
    ATTR_CLEAR,
    ATTR_COMPASS_ANGLE,
    ATTR_COMPASS_DIRECTION,
    ATTR_CONTAINER_TYPE,
    ATTR_COUNT_DIRECTION,
    ATTR_DEPTH,
    ATTR_EAVE_HEIGHT,
    ATTR_ELEVATION,
    ATTR_ENABLED,
    ATTR_ENTRY_ID,
    ATTR_GROWING_SYSTEM,
    ATTR_HEADING,
    ATTR_HEATED,
    ATTR_LATITUDE,
    ATTR_LAYOUT,
    ATTR_LIGHT_ZONE,
    ATTR_LONGITUDE,
    ATTR_NAME,
    ATTR_ORIENTATION_MODEL,
    ATTR_PRESET,
    ATTR_RESET,
    ATTR_RIDGE_HEIGHT,
    ATTR_SPOT,
    ATTR_TIMEZONE,
    ATTR_WIDTH,
    ATTR_X,
    ATTR_Y,
    ATTR_Z,
    _async_time_zone,
    _check_name_free,
    _commit,
    _get_active,
    _get_entry,
    _global,
    _grow_light_fields,
    _iso,
    _module_context,
    _planned_row,
    _resolve,
    _resolve_container_type,
    _service_error,
    _window_text,
)

#: Geometry fields of a container type: attribute name -> value validator (all optional).
_COUNT = vol.All(vol.Coerce(int), vol.Range(min=1))
_LENGTH = vol.All(_FLOAT, vol.Range(min=0))
_GEOMETRY_FIELDS: dict[str, Callable[[Any], Any]] = {
    "rows": _COUNT,
    "columns": _COUNT,
    "row_spacing": _LENGTH,
    "column_spacing": _LENGTH,
    "levels": _COUNT,
    "slots_per_level": _COUNT,
    "level_spacing": _LENGTH,
    "ring_radius": _LENGTH,
    "level_offset": _FLOAT,
    "sides": _COUNT,
    "first_slot_height": _LENGTH,
}

#: Body of a container type (stage W3-A; module K and the isometric view use it): service field -> model field.
#: Cylinder: diameter and height; box: length along the spot heading, width across it and height. All in m, above 0.
_BODY_FIELDS: dict[str, str] = {
    ATTR_BODY_DIAMETER: "body_diameter",
    ATTR_BODY_LENGTH: "body_length",
    ATTR_BODY_WIDTH: "body_width",
    ATTR_BODY_HEIGHT: "body_height",
}
_BODY_SIZE = vol.All(_FLOAT, vol.Range(min=0, min_included=False, max=50))
_BODY_SCHEMA_FIELDS: dict[Any, Any] = {
    vol.Optional(ATTR_BODY_SHAPE): vol.In([item.value for item in BodyShape]),
    **{vol.Optional(key): _BODY_SIZE for key in _BODY_FIELDS},
}


def _body_changes(data: Any) -> dict[str, Any]:
    """The body fields of a call as model fields (shape as its type)."""
    changes: dict[str, Any] = {_BODY_FIELDS[key]: data[key] for key in _BODY_FIELDS if key in data}
    if ATTR_BODY_SHAPE in data:
        changes["body_shape"] = BodyShape(data[ATTR_BODY_SHAPE])
    return changes


def _body_row(container: ContainerType) -> dict[str, Any]:
    """The body of a container type under its service field names (``None`` = not set)."""
    return {
        ATTR_BODY_SHAPE: container.body_shape.value, ATTR_BODY_DIAMETER: container.body_diameter,
        ATTR_BODY_LENGTH: container.body_length, ATTR_BODY_WIDTH: container.body_width, ATTR_BODY_HEIGHT: container.body_height,
    }  # fmt: skip

_COMPASS_BEARING = vol.All(_FLOAT, vol.Range(min=0, max=360))

CREATE_SPOT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_NAME): _NAME,
        vol.Required(ATTR_CONTAINER_TYPE): _NAME,
        vol.Optional(ATTR_X, default=0.0): _FLOAT,
        vol.Optional(ATTR_Y, default=0.0): _FLOAT,
        vol.Optional(ATTR_Z, default=0.0): _FLOAT,
        # the heading as a plan angle, or as a compass bearing (stage P4R); without either the heading is 0
        vol.Exclusive(ATTR_HEADING, "direction"): _FLOAT,
        vol.Exclusive(ATTR_COMPASS_DIRECTION, "direction"): _COMPASS_BEARING,
    }
)

#: Move, rename or re-head an existing spot (stage P4R); omitted values stay.
UPDATE_SPOT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_SPOT): _NAME,
        vol.Optional(ATTR_NAME): _NAME,
        vol.Optional(ATTR_X): _FLOAT,
        vol.Optional(ATTR_Y): _FLOAT,
        vol.Optional(ATTR_Z): _FLOAT,
        vol.Exclusive(ATTR_HEADING, "direction"): _FLOAT,
        vol.Exclusive(ATTR_COMPASS_DIRECTION, "direction"): _COMPASS_BEARING,
    }
)

CREATE_CONTAINER_TYPE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_NAME): _NAME,
        # A shipped template (key ``tower`` or id ``preset:tower``) to complete once in place (developer decision 12):
        # the template keeps its id and gets the name and geometry of the call; its layout cannot change.
        vol.Optional(ATTR_PRESET): _NAME,
        vol.Required(ATTR_LAYOUT): vol.In([item.value for item in Layout]),
        # Omitted: ``none`` and ``clockwise`` for a new type; a completed template keeps its own (stage D1: a default here
        # would silently turn the radial tower template into one without orientation).
        vol.Optional(ATTR_ORIENTATION_MODEL): vol.In([item.value for item in OrientationModel]),
        vol.Optional(ATTR_COUNT_DIRECTION): vol.In([item.value for item in CountDirection]),
        **{vol.Optional(key): validator for key, validator in _GEOMETRY_FIELDS.items()},
        # The growing system in the vocabulary of the registry (stage W2-B): only a type that states it is used by the
        # planting assistant (developer decision 97). Omitted: not stated; a completed template keeps its own.
        vol.Optional(ATTR_GROWING_SYSTEM): vol.In([item.value for item in GrowingSystem]),
        # The body for the shading model and the isometric view (stage W3-A); omitted: not set (a template keeps its own).
        **_BODY_SCHEMA_FIELDS,
    }
)

#: Set or clear the body of a container type (stage W3-A): given values are set, the fields in ``clear`` are unset.
SET_CONTAINER_BODY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONTAINER_TYPE): _NAME,
        **_BODY_SCHEMA_FIELDS,
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In(list(_BODY_FIELDS))]),
    }
)

#: Set or clear the growing system of a container type (stage W2-B): exactly one of ``growing_system`` and ``clear``.
SET_CONTAINER_GROWING_SYSTEM_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONTAINER_TYPE): _NAME,
        vol.Optional(ATTR_GROWING_SYSTEM): vol.In([item.value for item in GrowingSystem]),
        vol.Optional(ATTR_CLEAR, default=False): cv.boolean,
    }
)

LIST_SLOTS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_SPOT): cv.string,
    }
)

LIST_INVENTORY_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})

SET_GREENHOUSE_LOCATION_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_LATITUDE): vol.All(_FLOAT, vol.Range(min=-90, max=90)),
        vol.Optional(ATTR_LONGITUDE): vol.All(_FLOAT, vol.Range(min=-180, max=180)),
        vol.Optional(ATTR_ELEVATION): vol.All(_FLOAT, vol.Range(min=-500, max=9000)),
        vol.Optional(ATTR_TIMEZONE): cv.string,
        vol.Optional(ATTR_RESET, default=False): cv.boolean,
    }
)

SET_DEMO_MODE_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_ENABLED): cv.boolean}
)

#: Developer decision 34: a heated greenhouse is not limited by the harvest months of protected cultivation.
SET_GREENHOUSE_HEATED_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_HEATED): cv.boolean})

SET_GREENHOUSE_HEIGHTS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_EAVE_HEIGHT): vol.All(_FLOAT, vol.Range(min=0.0, min_included=False, max=50)),
        vol.Optional(ATTR_RIDGE_HEIGHT): vol.All(_FLOAT, vol.Range(min=0.0, min_included=False, max=50)),
        # stage W3-A: unset a height again (the view shows it as unknown, module K and the growth check say so)
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In([ATTR_EAVE_HEIGHT, ATTR_RIDGE_HEIGHT])]),
    }
)

ASSIGN_SPOT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_SPOT): _NAME,
        vol.Optional(ATTR_LIGHT_ZONE): _NAME,
        vol.Optional(ATTR_CIRCUIT): _NAME,
    }
)

SET_GREENHOUSE_GEOMETRY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        # Same limits as the config flow form.
        vol.Optional(ATTR_COMPASS_ANGLE): vol.All(_FLOAT, vol.Range(min=0, max=360)),
        vol.Optional(ATTR_WIDTH): vol.All(_FLOAT, vol.Range(min=0.1, max=1000)),
        vol.Optional(ATTR_DEPTH): vol.All(_FLOAT, vol.Range(min=0.1, max=1000)),
    }
)


async def _async_create_spot(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    _check_name_free(data.repository, Spot, call.data[ATTR_NAME])  # names are unique per kind and entry (decision 22)
    container = _resolve_container_type(_global(hass).repository, call.data[ATTR_CONTAINER_TYPE])
    spot = Spot(
        name=call.data[ATTR_NAME],
        container_type_id=container.id,
        greenhouse_id=greenhouse.id,
        x=call.data[ATTR_X],
        y=call.data[ATTR_Y],
        z=call.data[ATTR_Z],
        heading=_heading_of(call.data, greenhouse, 0.0),
    )
    # Generate first: a spot whose container cannot produce slots must not be stored (spots are archived, never deleted).
    try:
        slots = generate_slots(container, spot, greenhouse.compass_angle)
    except ValidationFailed as err:
        if container.id.startswith("preset:"):  # a shipped template keeps its counts unset until a source exists
            raise _service_error("preset_incomplete", preset=container.name) from err
        raise
    data.repository.add(spot)
    for slot in slots:
        data.repository.add(slot)
    async_ensure_spot_device(hass, entry, spot)
    _commit(hass, entry)
    return {"spot_id": spot.id, "slot_count": len(slots)}


def _heading_of(data: Any, greenhouse: Greenhouse, default: float) -> float:
    """The plan heading of a call: ``heading`` as given, or the heading that points to ``compass_direction`` (a compass
    bearing) in this greenhouse, else ``default``."""
    if ATTR_COMPASS_DIRECTION in data:
        return heading_of_bearing(greenhouse.compass_angle, data[ATTR_COMPASS_DIRECTION])
    return data.get(ATTR_HEADING, default)


async def _async_update_spot(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Change name, position, base height or heading of a spot (stage P4R); archived spots are refused.

    Validated like ``create_spot`` (unique name, the container type must still produce slots). The slots follow the new
    position and heading and keep their ids, so plantings stay where they are.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    repo = data.repository
    greenhouse = _get_active(repo, Greenhouse, data.greenhouse_id or "")
    spot = _resolve(repo, Spot, call.data[ATTR_SPOT])  # an archived spot is refused here
    changes: dict[str, Any] = {key: call.data[key] for key in (ATTR_X, ATTR_Y, ATTR_Z) if key in call.data}
    if ATTR_HEADING in call.data or ATTR_COMPASS_DIRECTION in call.data:
        changes["heading"] = _heading_of(call.data, greenhouse, spot.heading)
    moved = {key: value for key, value in changes.items() if getattr(spot, key) != value}
    renamed = ATTR_NAME in call.data and call.data[ATTR_NAME] != spot.name
    if renamed:
        _check_name_free(repo, Spot, call.data[ATTR_NAME], spot.id)
        changes["name"] = call.data[ATTR_NAME]
    if not changes:
        raise _service_error("spot_update_empty", spot=spot.name)
    updated = dataclasses.replace(spot, **changes)
    refreshed: list[Slot] = []
    if moved:  # generate first: nothing is stored when the container type cannot produce slots
        container = _global(hass).repository.get(ContainerType, spot.container_type_id)
        own = [s for s in repo.list(Slot) if isinstance(s, Slot) and s.spot_id == spot.id]
        refreshed = refresh_slots(container, updated, greenhouse.compass_angle, own)  # type: ignore[arg-type]
    repo.update(updated)
    for slot in refreshed:
        repo.update(slot)
    if renamed:
        async_rename_spot_device(hass, entry, updated)
    _commit(hass, entry)
    return {
        "spot_id": updated.id, "name": updated.name, "x": updated.x, "y": updated.y, "z": updated.z,
        "heading": updated.heading, "slots_updated": len(refreshed),
    }  # fmt: skip


def _slots_possible(container: ContainerType) -> bool:
    try:
        return bool(generate_slots(container, Spot(), 0.0))
    except DomainError:  # e.g. a shipped template without counts
        return False


async def _async_create_container_type(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Create an own container type, or complete a shipped template once in place (``preset``, developer decision 12).

    A template is completed only while it cannot produce slots yet (the shipped templates have no counts until a
    source exists); it keeps its id, so spots refer to it as before, and its layout stays. The completed template is
    stored as the user's record and wins over the shipped one from then on.
    """
    global_data = _global(hass)
    repo = global_data.repository
    fields = {key: call.data[key] for key in _GEOMETRY_FIELDS if key in call.data}
    fields.update(_body_changes(call.data))
    if ATTR_PRESET in call.data:
        reference = call.data[ATTR_PRESET]
        preset_id = reference if reference.startswith("preset:") else f"preset:{reference}"
        try:
            preset = repo.get(ContainerType, preset_id)
        except DomainError:
            raise _service_error("preset_unknown", preset=reference) from None
        if preset.archived:
            raise Archived("archived", kind="ContainerType", id=preset.id)
        if _slots_possible(preset):  # type: ignore[arg-type]
            raise _service_error("preset_complete", preset=preset.name)
        if call.data[ATTR_LAYOUT] != preset.layout.value:  # type: ignore[attr-defined]
            raise _service_error("preset_layout_mismatch", preset=preset.name, layout=preset.layout.value)  # type: ignore[attr-defined]
        if ATTR_GROWING_SYSTEM in call.data:
            fields["growing_system"] = GrowingSystem(call.data[ATTR_GROWING_SYSTEM])
        container = dataclasses.replace(
            preset,  # type: ignore[arg-type]
            name=call.data[ATTR_NAME],
            orientation_model=OrientationModel(call.data.get(ATTR_ORIENTATION_MODEL, preset.orientation_model.value)),  # type: ignore[attr-defined]
            count_direction=CountDirection(call.data.get(ATTR_COUNT_DIRECTION, preset.count_direction.value)),  # type: ignore[attr-defined]
            **fields,
        )
        container.validate()
        generate_slots(container, Spot(), 0.0)  # completing means spots can be made: raises the reason (counts missing)
        repo.update(container)
        global_data.async_schedule_save()
        return {"container_type_id": container.id, "completed_preset": True}
    container = ContainerType(
        name=call.data[ATTR_NAME],
        layout=Layout(call.data[ATTR_LAYOUT]),
        orientation_model=OrientationModel(call.data.get(ATTR_ORIENTATION_MODEL, OrientationModel.NONE.value)),
        count_direction=CountDirection(call.data.get(ATTR_COUNT_DIRECTION, CountDirection.CLOCKWISE.value)),
        growing_system=GrowingSystem(call.data[ATTR_GROWING_SYSTEM]) if ATTR_GROWING_SYSTEM in call.data else None,
        **fields,
    )
    repo.add(container)
    global_data.async_schedule_save()
    return {"container_type_id": container.id}


async def _async_set_container_growing_system(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set (or clear) the growing system of a container type, so the planting assistant can use its spots.

    Every active type can be changed, a shipped template too (stored as the user's record from then on). Spots and
    slots stay as they are; only plans proposed afterwards see the change.
    """
    global_data = _global(hass)
    container = _resolve_container_type(global_data.repository, call.data[ATTR_CONTAINER_TYPE])
    given = call.data.get(ATTR_GROWING_SYSTEM)
    if (given is None) == (not call.data[ATTR_CLEAR]):  # neither or both
        raise _service_error("container_system_required", container=container.name)
    updated = dataclasses.replace(container, growing_system=GrowingSystem(given) if given is not None else None)
    global_data.repository.update(updated)
    global_data.async_schedule_save()
    return {
        "container_type_id": updated.id,
        "growing_system": updated.growing_system.value if updated.growing_system is not None else None,
    }


async def _async_set_container_body(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set or clear the body (shape and size) of a container type (stage W3-A).

    Every active type can be changed, a completed shipped template too (stored as the user's record from then on, like
    its growing system). Spots and slots stay as they are: the body is used by the shading of module K and drawn by the isometric
    view; a size that is not set is shown as unknown there, never guessed.
    """
    global_data = _global(hass)
    container = _resolve_container_type(global_data.repository, call.data[ATTR_CONTAINER_TYPE])
    clear = list(dict.fromkeys(call.data[ATTR_CLEAR]))
    both = sorted(key for key in clear if key in call.data)
    if both:
        raise _service_error("value_set_and_cleared", field=", ".join(both))
    changes = _body_changes(call.data)
    changes.update({_BODY_FIELDS[key]: None for key in clear})
    if not changes:
        raise _service_error("container_body_update_empty", container=container.name)
    # The sizes are checked by the schema (above 0); the repository validates the whole type, so a shipped template
    # without counts (not completed yet) is refused with the reason, like its growing system.
    if "body_shape" in changes:  # a shape the user states is no developer default any more (stage P4R)
        changes["body_shape_origin"] = None
    updated = dataclasses.replace(container, **changes)
    global_data.repository.update(updated)
    global_data.async_schedule_save()
    return {"container_type_id": updated.id, "body": _body_row(updated)}


async def _async_list_slots(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    slots = [slot for slot in repo.list(Slot) if isinstance(slot, Slot)]
    if spot_reference := call.data.get(ATTR_SPOT):
        spot = _resolve(repo, Spot, spot_reference)
        slots = [slot for slot in slots if slot.spot_id == spot.id]
    occupied = {o.slot_id: o.planting_id for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.end is None}
    return {"slots": [{**to_dict(slot), "planting_id": occupied.get(slot.id)} for slot in slots]}


async def _async_set_greenhouse_location(hass: HomeAssistant, call: ServiceCall) -> None:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    if call.data[ATTR_RESET]:  # back to the Home Assistant location
        changed = dataclasses.replace(greenhouse, latitude=None, longitude=None, elevation_m=None, timezone=None)
    else:
        zone = call.data.get(ATTR_TIMEZONE)
        if zone and await _async_time_zone(zone) is None:
            raise ValidationFailed("timezone_unknown", value=zone)
        changed = dataclasses.replace(
            greenhouse,
            latitude=call.data.get(ATTR_LATITUDE, greenhouse.latitude),
            longitude=call.data.get(ATTR_LONGITUDE, greenhouse.longitude),
            elevation_m=call.data.get(ATTR_ELEVATION, greenhouse.elevation_m),
            timezone=zone or greenhouse.timezone,
        )
    if (changed.latitude is None) != (changed.longitude is None):
        raise ValidationFailed("location_needs_both")
    changed.validate()
    data.repository.update(changed)
    _commit(hass, entry)


def _container_row(container: ContainerType, shipped: dict[str, Any] | None = None) -> dict[str, Any]:
    """A container type for the pick list: ``slots_possible`` says whether a spot of this type can be created.

    ``customized``: a shipped template the user completed (developer decision 12); it carries the user's name from
    then on. ``shipped`` is the snapshot of the unchanged shipped templates (``GlobalData.builtin_snapshot``).
    """
    slots_possible = _slots_possible(container)
    preset = container.id.startswith("preset:")
    return {
        "id": container.id, "name": container.name, "layout": container.layout.value,
        "orientation_model": container.orientation_model.value, "preset": preset,
        "customized": preset and shipped is not None and shipped.get(container.id) != to_dict(container),
        "slots_possible": slots_possible,
        # stage W2-B: what the planting assistant matches against the registry; None = not stated (not planned)
        "growing_system": container.growing_system.value if container.growing_system is not None else None,
        # stage W3-A: the body for the isometric view and the shading (None = not set)
        "body": _body_row(container),
        # stage P4R: "developer_default" while the shape is a shipped template's labelled default (sizes stay None)
        "body_shape_origin": container.body_shape_origin,
    }  # fmt: skip


#: Developer default (display only, not a plant or device fact): how many of the latest circuit events
#: ``list_inventory`` returns; all events stay stored and count.
_INVENTORY_EVENTS = 30


async def _async_list_inventory(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """What the greenhouse holds, for the pick lists and forms of the panel (archived records are left out). Read-only."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    repo = data.repository
    glob = _global(hass).repository
    shipped_types = _global(hass).builtin_snapshot.get("ContainerType", {})
    slots = [s for s in repo.list(Slot) if isinstance(s, Slot)]
    # Planned and active plantings (a planned one counts as started only once its start is confirmed, see
    # core/planting_plan.py).
    plantings = {
        p.id: p
        for p in repo.list(Planting)
        if isinstance(p, Planting) and p.status in (PlantingStatus.ACTIVE, PlantingStatus.PLANNED)
    }
    now = dt_util.utcnow()
    lighting = ALL_MODULES["E"](_module_context(hass, entry))  # stage A1: approval coverage of the light zones
    zone_of_light: dict[str, str] = {}
    for zone in repo.list(LightZone):
        if isinstance(zone, LightZone):
            zone_of_light.update(dict.fromkeys(zone.grow_light_ids, zone.id))
    for light in repo.list(GrowLight):
        if isinstance(light, GrowLight) and light.assignment_kind is AssignmentKind.LIGHT_ZONE and light.assignment_id:
            zone_of_light.setdefault(light.id, light.assignment_id)
    zone_coverage = {z.id: lighting.zone_coverage(z.id, now).as_dict() for z in repo.list(LightZone)}
    no_zone_coverage = lighting.zone_coverage(None, now).as_dict()
    events: dict[str, list[PlantingEvent]] = {}
    for event in repo.list(PlantingEvent):
        if isinstance(event, PlantingEvent) and event.planting_id in plantings:
            events.setdefault(event.planting_id, []).append(event)
    estimates = {
        e.planting_id: e.estimated_total_yield_kg for e in repo.list(YieldEstimate) if isinstance(e, YieldEstimate)
    }
    occupancies = [o for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.planting_id in plantings]
    occupied = {o.slot_id: o.planting_id for o in occupancies if o.contains(now)}
    open_occupancy = {o.planting_id: o for o in occupancies if o.end is None}
    crops = {c.id: c.name for c in glob.list(Crop) if isinstance(c, Crop)}
    spot_names = {s.id: s.name for s in repo.list(Spot) if isinstance(s, Spot)}
    circuit_ids = {c.id for c in repo.list(Circuit)}

    def named(cls: type, source: Repository, **fields: Callable[[Any], Any]) -> list[dict[str, Any]]:
        rows = (
            {"id": r.id, "name": r.name, **{key: get(r) for key, get in fields.items()}} for r in source.list(cls)
        )
        return sorted(rows, key=lambda r: r["name"].casefold())

    def planting_row(p: Planting) -> dict[str, Any]:
        current = open_occupancy.get(p.id)
        planned = current is not None and current.start is not None and current.start > now
        return {
            "id": p.id, "crop_id": p.crop_id, "crop": crops.get(p.crop_id, p.name), "variety": p.variety,
            "slot_id": next((sid for sid, pid in occupied.items() if pid == p.id), None),
            "start": _iso(current.start) if current is not None else None,
            "planned": planned, "planned_slot_id": current.slot_id if planned and current is not None else None,
            "status": effective_status(p, first_start(repo, p.id), now).value, "start_event": start_kind(p),
            # Owner decision 2026-10-26: a planned planting whose start has passed waits for the user's confirmation.
            "awaiting_confirmation": awaiting_confirmation(p, first_start(repo, p.id), now),
            # Developer decision 13: whether cancelling is still possible (no harvest, no event besides the start).
            "can_cancel": not cancel_refused(repo, p),
            "plant_count": p.plant_count, **_planned_row(p),
            "events": [
                {"kind": e.kind.value, "time": _iso(e.time), "origin": e.origin.value, "note": e.note}
                for e in sorted(events.get(p.id, []), key=lambda e: (e.time is None, e.time or now))
            ],
            "yield_estimate_kg": estimates.get(p.id),
        }  # fmt: skip

    # Stored light schedules (set_light_schedule replaces the windows and keeps dim_percent), so the panel can show them.
    schedules = [p for p in repo.list(ControlPlan) if isinstance(p, ControlPlan) and p.kind is PlanKind.SCHEDULE]

    def schedule(kind: ControlTargetKind, target_id: str) -> dict[str, Any] | None:
        plan = next((p for p in schedules if p.target_kind is kind and p.target_id == target_id), None)
        if plan is None:
            return None
        return {
            "windows": [_window_text(w) for w in plan.time_windows],
            "dim_percent": plan.setpoints.get("dim_percent"),
        }

    greenhouse = repo.get(Greenhouse, data.greenhouse_id or "")
    switch = active_mode_change(repo, greenhouse)
    plan = greenhouse.floor_plan
    households = [h for h in glob.list(Household) if isinstance(h, Household)]
    return {
        # stage W3-C2: the stock of the demo world while the demo is on (the panel says so and offers its heat system)
        "demo": _demo_response(data.demo if data.is_demo else None, False),  # noqa: FBT003
        "greenhouse": {
            "id": greenhouse.id, "name": greenhouse.name, "compass_angle": greenhouse.compass_angle,
            "floor_plan": [list(point) for point in plan],
            "width": (max(p[0] for p in plan) - min(p[0] for p in plan)) if plan else None,
            "depth": (max(p[1] for p in plan) - min(p[1] for p in plan)) if plan else None,
            "latitude": greenhouse.latitude, "longitude": greenhouse.longitude, "elevation_m": greenhouse.elevation_m,
            "timezone": greenhouse.timezone, "eave_height_m": greenhouse.eave_height, "ridge_height_m": greenhouse.ridge_height,
            "season_mode_id": greenhouse.season_mode_id, "season_mode_changed_at": _iso(last_mode_change(repo, greenhouse)),
            "season_mode_changed_automatically": bool(switch and switch.automatic),
            "season_auto_switch": greenhouse.season_auto_switch, "heated": greenhouse.heated,
        },  # fmt: skip
        "modules": {code: module_enabled(entry.options, code) for code in sorted(ALL_MODULES)},
        # stage C2: the simulation mode of the greenhouse (nothing leaves the integration); the panel shows a banner
        "simulation_mode": simulation_mode_on(entry.options),
        "container_types": sorted(
            (_container_row(c, shipped_types) for c in glob.list(ContainerType) if isinstance(c, ContainerType)),
            key=lambda r: (not r["slots_possible"], r["name"].casefold()),
        ),
        # Grow light types for the pick lists and the type form (stage LR); an unset value stays None.
        "grow_light_types": [
            {
                "id": t.id, "name": t.name, "manufacturer": t.manufacturer, "model": t.model, "power_w": t.power_w,
                "ppf_umol_s": t.ppf_umol_s, "efficiency_umol_j": t.efficiency_umol_j, "beam_angle_deg": t.beam_angle_deg,
                "source": t.source, "link": t.link, "preset": t.id.startswith("preset:"),
                "archived": t.archived,  # stage A1: an archived type stays listed so lights that use it still name it
            }  # fmt: skip
            for t in sorted(
                (t for t in glob.list(GrowLightType, include_archived=True) if isinstance(t, GrowLightType)), key=lambda t: t.name.casefold()
            )
        ],
        "spots": [
            {
                "id": spot.id,
                "name": spot.name,
                "levels": sorted({s.level for s in slots if s.spot_id == spot.id}),
                "indexes": sorted({s.index for s in slots if s.spot_id == spot.id}),
                "sides": sorted({s.side.value for s in slots if s.spot_id == spot.id and s.side is not None}),
                "container_type_id": spot.container_type_id,
                "x": spot.x, "y": spot.y, "z": spot.z, "heading": spot.heading,
                "circuit_id": spot.circuit_id, "light_zone_id": spot.light_zone_id,
            }  # fmt: skip
            for spot in sorted((s for s in repo.list(Spot) if isinstance(s, Spot)), key=lambda s: s.name.casefold())
        ],
        "slots": [
            {
                "id": s.id,
                "spot_id": s.spot_id,
                "spot": spot_names.get(s.spot_id, ""),
                "level": s.level,
                "index": s.index,
                "side": s.side.value if s.side is not None else None,
                "azimuth": s.azimuth,  # stage P4R: compass direction of the slot (None = not applicable)
                "planting_id": occupied.get(s.id),
            }
            for s in sorted(slots, key=lambda s: (spot_names.get(s.spot_id, ""), s.level, s.index))
        ],
        "plantings": [planting_row(p) for p in plantings.values()],
        "circuits": named(
            Circuit, repo, volume_l=lambda c: c.volume_l, level_source_entity=lambda c: c.level_source_entity,
            dosing_pump_ids=lambda c: list(c.dosing_pump_ids),
            maintenance_lock_entity_id=lambda c: c.maintenance_lock_entity_id,
            maintenance_lock_auto_off_min=lambda c: c.maintenance_lock_auto_off_min,
            tank_change_interval_days=lambda c: c.tank_change_interval_days, tank_change_topup_ratio=lambda c: c.tank_change_topup_ratio,
        ),  # fmt: skip
        "tanks": named(
            Tank, repo, circuit_id=lambda t: t.circuit_id, volume_l=lambda t: t.volume_l,
            level_source_entity=lambda t: t.level_source_entity,
        ),  # fmt: skip
        # pH and EC probes (sensor assignments) with their calibration, for the calibration form.
        "probes": [
            {
                "id": a.id, "quantity": a.quantity.value, "entity_id": a.entity_id, "scope_kind": a.scope_kind,
                "scope_id": a.scope_id, "calibrated_at": _iso(a.calibrated_at),
                "calibration_interval_days": a.calibration_interval_days,
            }  # fmt: skip
            for a in repo.list(SensorAssignment)
            if isinstance(a, SensorAssignment) and a.quantity in (MeasuredQuantity.PH, MeasuredQuantity.EC)
        ],
        # The latest recorded circuit events (newest first), so they can be checked and archived when entered by mistake.
        "circuit_events": [
            {
                "id": e.id, "circuit_id": e.circuit_id, "kind": e.kind.value, "time": _iso(e.time), "water_l": e.water_l,
                "fertilizer_ml": dict(e.fertilizer_ml), "values_after": dict(e.values_after), "note": e.note,
                "source": e.source.value,
            }  # fmt: skip
            for e in sorted(
                (e for e in repo.list(CircuitEvent) if isinstance(e, CircuitEvent) and e.time is not None),
                key=lambda e: e.time, reverse=True,  # type: ignore[arg-type,return-value]
            )[:_INVENTORY_EVENTS]
        ],
        "valves": named(
            PumpValve, repo, kind=lambda v: v.kind.value, circuit_id=lambda v: v.circuit_id, entity_id=lambda v: v.entity_id,
            spot_ids=lambda v: list(v.spot_ids), heat_consumer_id=lambda v: v.heat_consumer_id,
        ),  # fmt: skip
        "light_zones": named(
            LightZone, repo, dark_phase_hours=lambda z: z.dark_phase_hours, dli_target_mol_m2_d=lambda z: z.dli_target_mol_m2_d,
            grow_light_ids=lambda z: list(z.grow_light_ids), control_plan_id=lambda z: z.control_plan_id, colour=lambda z: z.colour,
            schedule=lambda z: schedule(ControlTargetKind.LIGHT_ZONE, z.id),
            dimming_profile=lambda z: to_dict(z.dimming_profile) if z.dimming_profile is not None else None,  # stage A1
            # Stage A1: DLI target, dark phase and schedule are a proposal unless approvals cover every crop and phase in the zone.
            control_approval=lambda z: zone_coverage[z.id],
        ),  # fmt: skip
        # Every property of a light (stage D3, developer decision 7): the edit form of the panel is filled from it.
        "grow_lights": [
            {
                "id": g.id, "name": g.name, **_grow_light_fields(g), "schedule": schedule(ControlTargetKind.GROW_LIGHT, g.id),
                # stage A1: the schedule of a light follows its zone's approvals; a light in no zone has no approval kind
                "control_approval": zone_coverage.get(zone_of_light.get(g.id, ""), no_zone_coverage),
            }  # fmt: skip
            for g in sorted((g for g in repo.list(GrowLight) if isinstance(g, GrowLight)), key=lambda g: g.name.casefold())
        ],
        "fertilizers": named(
            Fertilizer, glob, stock_ml=lambda f: f.stock_ml, concentration=lambda f: f.concentration,
            stock_set_at=lambda f: _iso(f.stock_set_at), reorder_threshold_ml=lambda f: f.reorder_threshold_ml,
            composition=lambda f: dict(f.composition), composition_basis=lambda f: f.composition_basis,  # stage NR
        ),  # fmt: skip
        "recipes": [
            row
            for row in named(
                Recipe, glob, circuit_id=lambda r: r.circuit_id, phase=lambda r: r.phase_id,
                items=lambda r: [{"fertilizer_id": i.fertilizer_id, "ml_per_l": i.ml_per_l} for i in r.items],
            )  # fmt: skip
            if row["circuit_id"] in circuit_ids  # recipes are global; only those of the circuits of this greenhouse
        ],
        "reminders": named(
            Reminder, repo, trigger_kind=lambda r: r.trigger.kind.value, interval_days=lambda r: r.trigger.interval_days,
            crop_id=lambda r: r.trigger.crop_id, phase=lambda r: r.trigger.phase_id, care_rule=lambda r: r.trigger.care_rule,
            next_due=lambda r: _iso(r.next_due), last_done=lambda r: _iso(r.last_done), enabled=lambda r: r.enabled,
            notify_target=lambda r: r.notify_target, todo_entity_id=lambda r: r.todo_entity_id,
            hours_threshold=lambda r: r.trigger.hours_threshold, subject_id=lambda r: r.subject_id,
            hours_at_done=lambda r: r.hours_at_done,
            # stage PR: the escalation steps in days (the stored unit is hours)
            escalation=lambda r: [{"after_days": s.after_days, "notify_target": s.recipient} for s in r.escalation],
        ),  # fmt: skip
        "household": {"id": households[0].id, "person_count": households[0].person_count} if households else None,
        "demands": named(
            Demand, glob, crop_id=lambda d: d.crop_id, category=lambda d: d.category,
            amount_per_person_per_week=lambda d: d.amount_per_person_per_week, unit=lambda d: d.unit.value if d.unit else None,
            months=lambda d: list(d.months), origin=lambda d: d.origin.value if d.origin else None,
            purpose=lambda d: d.purpose.value,  # stage PR
        ),  # fmt: skip
        "supply_targets": named(
            SupplyTarget, glob, crop_id=lambda t: t.crop_id, category=lambda t: t.category,
            amount_per_week=lambda t: t.amount_per_week, unit=lambda t: t.unit.value if t.unit else None,
            surplus_tolerance=lambda t: t.surplus_tolerance,
            months=lambda t: list(t.months),
        ),  # fmt: skip
    }


def _demo_response(world: DemoWorld | None, created: bool) -> dict[str, Any]:  # noqa: FBT001
    """The demo state: on or off, the size of the demo world, when it was built and its heat system."""
    return {
        "active": world is not None, "exists": world is not None, "created": created,
        "record_count": world.record_count() if world is not None else 0,
        "built_at": _iso(world.built_at) if world is not None else None,
        "heat_entry_id": world.heat.entry_id if world is not None else None,
        "heat_name": world.heat.title if world is not None else None,
    }  # fmt: skip


async def _async_set_demo_mode(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Switch the demo of the greenhouse on or off, or report its state (no ``enabled``). Runs in the real world.

    Stage W3-C2 (owner decision 2026-11-03): the demo is a separate, complete data world (``core/demo.py``,
    ``ha/world.py``). On builds it fresh (also when it is on already: the demo starts over), off drops it; the real data
    is neither read nor changed by either, and keeps running (scheduler, reminders, entities) while the demo is shown.
    The state is kept in the entry data, so the demo is built again after a restart.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    enabled = call.data.get(ATTR_ENABLED)
    if enabled is None:
        return _demo_response(data.demo, False)  # noqa: FBT003
    data.demo = await async_build_world(hass, entry, _global(hass).builtin_snapshot, fetch=True) if enabled else None
    async_store_demo_mode(hass, entry, enabled)
    return _demo_response(data.demo, bool(enabled))


async def _async_set_greenhouse_heated(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Mark the greenhouse as heated or not (developer decision 34).

    A heated greenhouse is not limited by the harvest months of protected cultivation: every month can be chosen for a
    demand (the panel says why) and every month counts as a planting month for the rotation proposals.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    data.repository.update(dataclasses.replace(greenhouse, heated=call.data[ATTR_HEATED]))
    _commit(hass, entry)
    return {"heated": call.data[ATTR_HEATED]}


async def _async_set_greenhouse_heights(hass: HomeAssistant, call: ServiceCall) -> None:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    clear = list(dict.fromkeys(call.data[ATTR_CLEAR]))
    both = sorted(key for key in clear if key in call.data)
    if both:
        raise _service_error("value_set_and_cleared", field=", ".join(both))
    changed = dataclasses.replace(
        greenhouse,
        eave_height=None if ATTR_EAVE_HEIGHT in clear else call.data.get(ATTR_EAVE_HEIGHT, greenhouse.eave_height),
        ridge_height=None if ATTR_RIDGE_HEIGHT in clear else call.data.get(ATTR_RIDGE_HEIGHT, greenhouse.ridge_height),
    )
    changed.validate()
    data.repository.update(changed)
    _commit(hass, entry)


async def _async_assign_spot(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    spot = _resolve(repo, Spot, call.data[ATTR_SPOT])
    # Resolve both references before anything changes (the stored record must not change on a failed call).
    zone_id = _resolve(repo, LightZone, call.data[ATTR_LIGHT_ZONE]).id if call.data.get(ATTR_LIGHT_ZONE) else spot.light_zone_id
    circuit_id = _resolve(repo, Circuit, call.data[ATTR_CIRCUIT]).id if call.data.get(ATTR_CIRCUIT) else spot.circuit_id
    spot = dataclasses.replace(spot, light_zone_id=zone_id, circuit_id=circuit_id)
    repo.update(spot)
    _commit(hass, entry)
    return {"spot_id": spot.id, "light_zone_id": spot.light_zone_id, "circuit_id": spot.circuit_id}


async def _async_set_greenhouse_geometry(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Correct the compass angle and the rectangular floor plan given at setup; the slots follow, keeping their ids.

    A value that is not given stays. The cached slot positions and azimuths of every spot are recomputed (occupancies
    keep pointing at the same slots); a spot whose container type cannot produce slots any more keeps its old values.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    repo = data.repository
    greenhouse = _get_active(repo, Greenhouse, data.greenhouse_id or "")
    plan = greenhouse.floor_plan
    xs, ys = [p[0] for p in plan], [p[1] for p in plan]
    width = call.data.get(ATTR_WIDTH, (max(xs) - min(xs)) if plan else None)
    depth = call.data.get(ATTR_DEPTH, (max(ys) - min(ys)) if plan else None)
    if ATTR_WIDTH in call.data or ATTR_DEPTH in call.data:
        if width is None or depth is None:  # no plan stored yet: both sides are needed for the rectangle
            raise _service_error("floor_plan_needs_both")
        plan = ((0.0, 0.0), (width, 0.0), (width, depth), (0.0, depth))
    angle = call.data.get(ATTR_COMPASS_ANGLE, greenhouse.compass_angle) % 360.0
    changed = dataclasses.replace(greenhouse, compass_angle=angle, floor_plan=plan)
    changed.validate()
    slots = [s for s in repo.list(Slot) if isinstance(s, Slot)]
    refreshed: list[Slot] = []
    kept: list[str] = []
    glob = _global(hass).repository
    for spot in (s for s in repo.list(Spot) if isinstance(s, Spot)):
        own = [s for s in slots if s.spot_id == spot.id]
        try:
            container = glob.get(ContainerType, spot.container_type_id)
            refreshed += refresh_slots(container, spot, angle, own)  # type: ignore[arg-type]
        except DomainError:
            kept.append(spot.id)
    repo.update(changed)
    for slot in refreshed:
        repo.update(slot)
    _commit(hass, entry)
    return {
        "compass_angle": angle, "floor_plan": [list(p) for p in plan], "slots_updated": len(refreshed),
        "spots_not_updated": kept,
    }  # fmt: skip

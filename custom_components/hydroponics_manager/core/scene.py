"""The scene of the isometric greenhouse view (stage W3-A): everything the renderer draws, in greenhouse coordinates.

Pure Python, no Home Assistant. Frame (spec "Koordinaten und Ausrichtung", ``core/slotgen.py``): metres, x/y in the
floor plan, z up; a heading is clockwise from the x-axis with the plan direction ``(cos h, -sin h)``;
``Greenhouse.compass_angle`` is the compass direction of the x-axis, so north lies at the heading ``-compass_angle``,
plan direction ``(cos c, sin c)``.

Nothing is invented: a value that is not stored is ``None`` and named in ``missing`` (item, id, field, reason). The
slot states reuse what the rest of the integration decides:

* ``planted`` / ``awaiting_confirmation``: an occupancy holds the slot now (``Occupancy.contains``); a planned planting
  whose start has passed waits for the user's confirmation (``core.planting_plan.awaiting_confirmation``).
* ``blocked``: module B ``growth_blocked_slots`` (an empty slot kept free because a planting of its column grows into it).
* ``booked``: free now, with a later planned planting in it, or a booking of the active plan of the planting assistant
  that waits for its slot (``SlotBooking.planting_id`` ``None``, ``core.assistant.store``).
* ``free``: none of these. Every slot also names its next booking (if any), whatever its state.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from .assistant.store import active_plan
from .errors import DomainError
from .model.circuit import Circuit
from .model.common import BodyShape
from .model.container import ContainerType, Slot, Spot
from .model.crops import Crop, CropVariety
from .model.greenhouse import GlazedArea, Greenhouse
from .model.lighting import AssignmentKind, GrowLight, LightZone
from .model.planting import Harvest, Occupancy, Planting, PlantingEvent, PlantingEventKind, PlantingStatus
from .model.reminder import Reminder
from .model.scene import CHOICE_OPTIONS, DEFAULT_PROJECTION, DISPLAY_OPTIONS, SceneSettings
from .modules import ALL_MODULES, ModuleContext
from .planting_plan import awaiting_confirmation, first_start
from .repository import Repository
from .envelope import surface_geometry, surface_transmissions
from .envelope_catalogue import MATERIALS
from .roof import GABLE_ASSUMPTION, gable_roof
from .serde import to_dict
from .status import Result
from .texts import note

__all__ = [
    "DEFAULT_OPTIONS_SOURCE",
    "Scene",
    "SceneTask",
    "build_scene",
    "display_options",
    "scene_settings",
]

#: Developer default (owner wish 2026-11-02): every element is drawn, the weather only once a weather entity is assigned.
DEFAULT_OPTIONS_SOURCE = "developer default (owner wish 2026-11-02): all elements on, weather on once a weather entity is assigned"


def scene_settings(repo: Repository) -> SceneSettings | None:
    """The settings record of the view in this entry, if one was stored."""
    return next((s for s in repo.list(SceneSettings) if isinstance(s, SceneSettings)), None)


def display_options(settings: SceneSettings | None) -> dict[str, dict[str, Any]]:
    """Every option with its effective value and where it comes from (``user`` or ``default``).

    The on/off switches come first; ``projection`` (stage W3-D2, owner decision 2026-11-03: perspective) is a choice."""
    stored = settings.options if settings is not None else {}
    weather_assigned = settings is not None and settings.weather_entity_id is not None
    result: dict[str, dict[str, Any]] = {}
    for key in DISPLAY_OPTIONS:
        if key in stored:
            result[key] = {"value": stored[key], "origin": "user"}
        else:
            result[key] = {"value": weather_assigned if key == "weather" else True, "origin": "default"}
    for key in CHOICE_OPTIONS:
        if key in stored:
            result[key] = {"value": stored[key], "origin": "user"}
        else:
            result[key] = {"value": DEFAULT_PROJECTION, "origin": "default"}
    return result


@dataclass(frozen=True, slots=True)
class MissingValue:
    """A value the view needs but nobody stored: drawn as a labelled 'unknown' placeholder."""

    item: str  # greenhouse, container_type, slot, roof
    id: str
    field: str
    reason: str  # not_set, not_rectangular, not_found


@dataclass(frozen=True, slots=True)
class SceneBody:
    """Body of a container type (as module K uses it): cylinder = diameter and height, box = length along the heading,
    width across it and height. Values ``None`` = not set."""

    shape: str
    diameter_m: float | None
    length_m: float | None
    width_m: float | None
    height_m: float | None
    complete: bool


@dataclass(frozen=True, slots=True)
class SceneContainerType:
    id: str
    name: str
    layout: str
    orientation_model: str
    body: SceneBody


@dataclass(frozen=True, slots=True)
class SceneTask:
    """A task that is due now (``due <= at``), shown as a pin on a slot, a spot or the house.

    ``kind`` is the task kind of module J (``reminder``, ``planned_sowing``, ``planned_transplanting``, ``confirm_start``,
    ``first_harvest``) or ``plan_booking`` (a booking of the assistant's plan whose start has come)."""

    id: str
    kind: str
    due: datetime
    reminder_id: str | None = None
    planting_id: str | None = None
    name: str | None = None


@dataclass(frozen=True, slots=True)
class SceneSpot:
    id: str
    name: str
    x: float
    y: float
    z: float
    heading: float
    container_type_id: str
    circuit_id: str | None
    light_zone_id: str | None
    demo: bool
    slot_ids: tuple[str, ...]
    tasks: tuple[SceneTask, ...] = ()


@dataclass(frozen=True, slots=True)
class ScenePlanting:
    id: str
    crop_id: str
    crop: str | None
    variety_id: str | None
    variety: str | None
    status: str
    start: datetime | None
    awaiting_confirmation: bool
    demo: bool
    #: The planned first harvest (the same date module J's ``first_harvest`` task uses); ``None`` when not planned.
    planned_first_harvest: datetime | None = None
    #: A harvest of this planting is recorded at or before the scene's time (a recorded harvest without a time counts too).
    harvested: bool = False


@dataclass(frozen=True, slots=True)
class SceneBooking:
    """The next planting the slot is booked for: a planned planting (``planting``) or a booking of the assistant's plan
    that waits for the slot (``pending``, no planting yet)."""

    start: datetime | None
    pending: bool
    planting: ScenePlanting | None
    crop_id: str | None
    crop: str | None
    variety_id: str | None
    variety: str | None
    plan_id: str | None


@dataclass(frozen=True, slots=True)
class SceneSlot:
    id: str
    spot_id: str
    level: int
    index: int
    side: str | None
    x: float | None
    y: float | None
    z: float | None
    azimuth: float | None
    state: str  # free, planted, awaiting_confirmation, booked, blocked
    planting: ScenePlanting | None
    blocked_by: str | None  # planting id that grows into this slot
    booking: SceneBooking | None
    #: Phase of the current planting: its last ``phase_change`` event up to ``at``; ``None`` without one.
    phase_id: str | None = None
    tasks: tuple[SceneTask, ...] = ()


@dataclass(frozen=True, slots=True)
class SceneLight:
    id: str
    name: str
    entity_id: str
    dimmable: bool
    dim_entity_id: str | None
    spectrum_preset: str | None
    spectrum_shares: dict[str, Any] | None
    assignment_kind: str
    assignment_id: str
    light_zone_id: str | None
    covers: str  # spots or greenhouse
    spot_ids: tuple[str, ...]
    x: float | None
    y: float | None
    mount_height_m: float | None


@dataclass(frozen=True, slots=True)
class SceneLightZone:
    id: str
    name: str
    light_ids: tuple[str, ...]
    spot_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SceneCircuit:
    id: str
    name: str
    spot_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SceneRoof:
    """The roof the integration assumes (``core.roof``): a gable with its ridge along ``ridge_axis``."""

    shape: str  # gable
    ridge_axis: str  # x or y
    assumed: bool


@dataclass(frozen=True, slots=True)
class SceneSurface:
    """A wall or roof face with its covering (stage W3-D): ``kind`` glass / twin_wall / film / solid /
    twin_wall_unknown, or ``None`` when no material is set; the renderer tints the face by it."""

    key: str
    surface: str  # wall | roof
    edge: int
    material: str | None
    kind: str | None
    light_transmission: float | None
    #: Stage P4R: glazed rectangles inside the face (face frame of ``GlazedArea``); empty = not set, the whole face is glazed.
    glazed_areas: tuple[GlazedArea, ...] = ()


@dataclass(frozen=True, slots=True)
class SceneGreenhouse:
    id: str
    name: str
    floor_plan: tuple[tuple[float, float], ...]
    width_m: float | None
    depth_m: float | None
    eave_height_m: float | None
    ridge_height_m: float | None
    roof: SceneRoof | None
    compass_angle: float | None
    #: Heading (clockwise from the x-axis) and plan unit vector of north; ``None`` when the compass angle is unknown.
    north_heading: float | None
    north_vector: tuple[float, float] | None
    surfaces: tuple[SceneSurface, ...] = ()


@dataclass(frozen=True, slots=True)
class Scene:
    at: datetime
    greenhouse: SceneGreenhouse
    container_types: tuple[SceneContainerType, ...]
    spots: tuple[SceneSpot, ...]
    slots: tuple[SceneSlot, ...]
    light_zones: tuple[SceneLightZone, ...]
    lights: tuple[SceneLight, ...]
    circuits: tuple[SceneCircuit, ...]
    missing: tuple[MissingValue, ...] = field(default_factory=tuple)
    #: Tasks due now that belong to the house as a whole (no subject, or a subject without a place in the view).
    tasks: tuple[SceneTask, ...] = ()


def _container_type(context: ModuleContext, type_id: str) -> ContainerType | None:
    """The container type of a spot: the global catalogue first (own types and templates), then the entry."""
    for repo in (context.global_repository, context.repository):
        if repo is None:
            continue
        try:
            found = repo.get(ContainerType, type_id)
        except DomainError:
            continue
        return found if isinstance(found, ContainerType) else None
    return None


def _body(ctype: ContainerType) -> tuple[SceneBody, list[str]]:
    """The body and the names of its missing fields (the fields module K needs for this shape)."""
    if ctype.body_shape is BodyShape.CYLINDER:
        needed = (("body_diameter_m", ctype.body_diameter), ("body_height_m", ctype.body_height))
    else:
        needed = (("body_length_m", ctype.body_length), ("body_width_m", ctype.body_width), ("body_height_m", ctype.body_height))
    missing = [name for name, value in needed if value is None]
    body = SceneBody(
        shape=ctype.body_shape.value, diameter_m=ctype.body_diameter, length_m=ctype.body_length, width_m=ctype.body_width,
        height_m=ctype.body_height, complete=not missing,
    )  # fmt: skip
    return body, missing


def _greenhouse(greenhouse: Greenhouse, missing: list[MissingValue], assumptions: list[str]) -> SceneGreenhouse:
    plan = greenhouse.floor_plan
    xs, ys = [p[0] for p in plan], [p[1] for p in plan]
    if len(plan) < 3:  # noqa: PLR2004
        missing.append(MissingValue("greenhouse", greenhouse.id, "floor_plan", "not_set"))
    for name, value in (("eave_height_m", greenhouse.eave_height), ("ridge_height_m", greenhouse.ridge_height)):
        if value is None:
            missing.append(MissingValue("greenhouse", greenhouse.id, name, "not_set"))
    gable = gable_roof(greenhouse)
    roof = None
    if gable is None and len(plan) >= 3:  # noqa: PLR2004
        missing.append(MissingValue("roof", greenhouse.id, "ridge_axis", "not_rectangular"))
    elif gable is not None and greenhouse.eave_height is not None and greenhouse.ridge_height is not None:
        roof = SceneRoof(shape="gable", ridge_axis=gable.ridge_axis, assumed=True)
        assumptions.append(GABLE_ASSUMPTION)
    angle = greenhouse.compass_angle
    known = angle is not None and math.isfinite(angle)
    if not known:
        missing.append(MissingValue("greenhouse", greenhouse.id, "compass_angle", "not_set"))
    rad = math.radians(angle) if known else 0.0
    return SceneGreenhouse(
        id=greenhouse.id, name=greenhouse.name, floor_plan=tuple((float(x), float(y)) for x, y in plan),
        width_m=(max(xs) - min(xs)) if plan else None, depth_m=(max(ys) - min(ys)) if plan else None,
        eave_height_m=greenhouse.eave_height, ridge_height_m=greenhouse.ridge_height, roof=roof,
        compass_angle=angle if known else None, north_heading=(-angle) % 360.0 if known else None,
        north_vector=(math.cos(rad), math.sin(rad)) if known else None, surfaces=_surfaces(greenhouse),
    )  # fmt: skip


def _surfaces(greenhouse: Greenhouse) -> tuple[SceneSurface, ...]:
    """The walls and roof faces with their material (stage W3-D, keys of developer decision 2)."""
    geometry, _ = surface_geometry(greenhouse)
    taus = surface_transmissions(greenhouse)
    rows = []
    for s in geometry:
        glazing = greenhouse.glazing.get(s.key)
        material = MATERIALS.get(glazing.material or "") if glazing is not None else None
        rows.append(SceneSurface(s.key, s.kind, s.edge, material.key if material else None, material.kind if material else None, taus.get(s.key), glazing.glazed_areas if glazing is not None else ()))
    return tuple(rows)


def _current_phases(repo: Repository, planting_ids: set[str], now: datetime) -> dict[str, str]:
    """Current phase per planting: ``phase_id`` of its last ``phase_change`` event with ``time <= now`` (as module F)."""
    last: dict[str, PlantingEvent] = {}
    for e in repo.list(PlantingEvent):
        if (
            isinstance(e, PlantingEvent) and e.planting_id in planting_ids and e.kind is PlantingEventKind.PHASE_CHANGE
            and e.time is not None and e.time <= now and e.phase_id
            and (e.planting_id not in last or e.time > last[e.planting_id].time)  # type: ignore[operator]
        ):  # fmt: skip
            last[e.planting_id] = e
    return {planting_id: e.phase_id for planting_id, e in last.items() if e.phase_id}


def _scene_tasks(  # noqa: C901, PLR0913
    context: ModuleContext, greenhouse_id: str, now: datetime, spots: list[Spot], slots: list[Slot],
    lights: list[SceneLight], pending: dict[str, SceneBooking], assumptions: list[str],
) -> tuple[dict[str, list[SceneTask]], dict[str, list[SceneTask]], list[SceneTask]]:
    """The tasks due now, placed on slots, spots and the house: (by slot id, by spot id, house level)."""
    repo = context.repository
    assert repo is not None  # noqa: S101
    by_slot: dict[str, list[SceneTask]] = {}
    by_spot: dict[str, list[SceneTask]] = {}
    house: list[SceneTask] = []
    result = ALL_MODULES["J"](context).upcoming_tasks(greenhouse_id, limit=10_000, now=now)  # type: ignore[attr-defined]
    if result.value is None:
        assumptions.extend(result.assumptions)
        assumptions.append(note("scene.tasks_could_not_listed"))
    spot_ids = {s.id for s in spots}
    slot_ids = {s.id for s in slots}
    occupancies = [o for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.slot_id in slot_ids]

    def planting_slots(planting_id: str) -> list[str]:
        """Slots of this greenhouse the planting holds at ``now``, else its earliest occupancy slot there."""
        own = [o for o in occupancies if o.planting_id == planting_id]
        held = [o.slot_id for o in own if o.contains(now)]
        if held or not own:
            return held
        return [min(own, key=lambda o: (o.start is None, o.start or now)).slot_id]

    reminders = {r.id: r for r in repo.list(Reminder) if isinstance(r, Reminder)}
    known_plantings = {p.id for p in repo.list(Planting) if isinstance(p, Planting)}
    other_spots = {s.id for s in repo.list(Spot) if isinstance(s, Spot) and s.greenhouse_id != greenhouse_id}
    other_circuits = {s.circuit_id for s in repo.list(Spot) if isinstance(s, Spot) and s.greenhouse_id != greenhouse_id and s.circuit_id}
    light_spots = {g.id: g.spot_ids for g in lights}

    def place(task: SceneTask, subject: str | None) -> None:
        """Put the task where its subject is; a subject elsewhere drops it, no or an unknown subject keeps it in the house."""
        if subject is None:
            house.append(task)
        elif subject in spot_ids:
            by_spot.setdefault(subject, []).append(task)
        elif subject in light_spots:
            for spot_id in light_spots[subject]:
                by_spot.setdefault(spot_id, []).append(task)
        elif any(s.circuit_id == subject for s in spots):
            for spot in spots:
                if spot.circuit_id == subject:
                    by_spot.setdefault(spot.id, []).append(task)
        elif subject in known_plantings:
            for slot_id in planting_slots(subject):
                by_slot.setdefault(slot_id, []).append(task)
        elif subject not in other_spots and subject not in other_circuits:
            house.append(task)

    for item in result.value or ():
        if item.due > now:
            continue
        if item.title_key == "reminder":
            reminder = reminders.get(item.subject_id or "")
            if reminder is None:
                continue
            place(SceneTask(item.task_id, item.title_key, item.due, reminder_id=reminder.id, name=reminder.name or None), reminder.subject_id)
        else:
            for slot_id in planting_slots(item.subject_id or ""):
                by_slot.setdefault(slot_id, []).append(SceneTask(item.task_id, item.title_key, item.due, planting_id=item.subject_id))
    for slot_id, booking in pending.items():
        if booking.start is not None and booking.start <= now:
            by_slot.setdefault(slot_id, []).append(SceneTask(f"plan_booking:{slot_id}", "plan_booking", booking.start))
    return by_slot, by_spot, house


def build_scene(context: ModuleContext, greenhouse_id: str, entry_id: str, now: datetime) -> Result[Scene]:  # noqa: C901, PLR0912, PLR0915
    """Assemble the scene of one greenhouse entry at ``now`` (aware). Read-only.

    ``entry_id`` finds the bookings of the assistant's plan that belong to this entry. Valid when nothing is missing
    and nothing assumed, else estimated (the missing values are ``None`` and listed, the assumptions named).
    """
    repo, glob = context.repository, context.global_repository
    if repo is None or glob is None:
        return Result.unknown(note("planning.no_greenhouse_data"))
    if now.tzinfo is None:
        return Result.unknown(note("shading.time_must_time_zone_aware"))
    try:
        greenhouse = repo.get(Greenhouse, greenhouse_id)
    except DomainError:
        return Result.unknown(note("facility.greenhouse_not_found", greenhouse_id=greenhouse_id))
    missing: list[MissingValue] = []
    assumptions: list[str] = []
    scene_greenhouse = _greenhouse(greenhouse, missing, assumptions)  # type: ignore[arg-type]

    spots = sorted(
        (s for s in repo.list(Spot) if isinstance(s, Spot) and s.greenhouse_id == greenhouse_id), key=lambda s: s.name.casefold()
    )
    spot_ids = {s.id for s in spots}
    slots = [s for s in repo.list(Slot) if isinstance(s, Slot) and s.spot_id in spot_ids]

    container_types: dict[str, SceneContainerType] = {}
    for spot in spots:
        if spot.container_type_id in container_types:
            continue
        ctype = _container_type(context, spot.container_type_id)
        if ctype is None:
            missing.append(MissingValue("container_type", spot.container_type_id, "container_type", "not_found"))
            continue
        body, absent = _body(ctype)
        missing.extend(MissingValue("container_type", ctype.id, name, "not_set") for name in absent)
        container_types[ctype.id] = SceneContainerType(
            id=ctype.id, name=ctype.name, layout=ctype.layout.value, orientation_model=ctype.orientation_model.value, body=body
        )

    crops = {c.id: c.name for c in glob.list(Crop, include_archived=True) if isinstance(c, Crop)}
    varieties = {v.id: v.name for v in glob.list(CropVariety, include_archived=True) if isinstance(v, CropVariety)}
    plantings = {
        p.id: p for p in repo.list(Planting)
        if isinstance(p, Planting) and p.status in (PlantingStatus.ACTIVE, PlantingStatus.PLANNED)
    }  # fmt: skip

    harvested = {
        h.planting_id for h in repo.list(Harvest) if isinstance(h, Harvest) and (h.time is None or h.time <= now)
    }  # fmt: skip

    def planting_row(planting: Planting) -> ScenePlanting:
        start = first_start(repo, planting.id)
        return ScenePlanting(
            id=planting.id, crop_id=planting.crop_id, crop=crops.get(planting.crop_id, planting.name or None),
            variety_id=planting.variety, variety=varieties.get(planting.variety) if planting.variety else None,
            status=planting.status.value, start=start, awaiting_confirmation=awaiting_confirmation(planting, start, now),
            demo=planting.demo, planned_first_harvest=planting.planned_first_harvest, harvested=planting.id in harvested,
        )  # fmt: skip

    occupancies = [o for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.planting_id in plantings]
    current = {o.slot_id: plantings[o.planting_id] for o in occupancies if o.contains(now)}
    phases = _current_phases(repo, {p.id for p in current.values()}, now)
    later: dict[str, tuple[datetime, Planting]] = {}
    for occ in occupancies:
        if occ.start is not None and occ.start > now and (occ.slot_id not in later or occ.start < later[occ.slot_id][0]):
            later[occ.slot_id] = (occ.start, plantings[occ.planting_id])

    pending: dict[str, SceneBooking] = {}
    plan = active_plan(glob)
    slot_ids = {s.id for s in slots}
    if plan is not None:
        for item in plan.items:
            for planned in item.sets:
                for booking in planned.bookings:
                    if booking.entry_id != entry_id or booking.planting_id is not None or booking.slot_id not in slot_ids:
                        continue
                    known = pending.get(booking.slot_id)
                    if known is not None and known.start is not None and planned.start is not None and known.start <= planned.start:
                        continue
                    pending[booking.slot_id] = SceneBooking(
                        start=planned.start, pending=True, planting=None, crop_id=item.crop_id, crop=crops.get(item.crop_id),
                        variety_id=item.variety_id, variety=varieties.get(item.variety_id) if item.variety_id else None,
                        plan_id=plan.id,
                    )  # fmt: skip

    blocked_result = ALL_MODULES["B"](context).growth_blocked_slots(now)  # type: ignore[attr-defined]
    blocked = {b.slot_id: b.planting_id for b in blocked_result.value or ()}
    assumptions.extend(blocked_result.assumptions)
    if blocked_result.value is None:
        assumptions.append(note("scene.growth_space_could_not_checked"))

    def next_booking(slot_id: str) -> SceneBooking | None:
        options: list[SceneBooking] = []
        if slot_id in later:
            start, planting = later[slot_id]
            options.append(SceneBooking(
                start=start, pending=False, planting=planting_row(planting), crop_id=planting.crop_id,
                crop=crops.get(planting.crop_id, planting.name or None), variety_id=planting.variety,
                variety=varieties.get(planting.variety) if planting.variety else None, plan_id=None,
            ))  # fmt: skip
        if slot_id in pending:
            options.append(pending[slot_id])
        return min(options, key=lambda b: (b.start is None, b.start or now), default=None)

    scene_slots: list[SceneSlot] = []
    for slot in sorted(slots, key=lambda s: (s.spot_id, s.level, s.index, s.side.value if s.side else "")):
        booking = next_booking(slot.id)
        held = current.get(slot.id)
        planting = planting_row(held) if held is not None else None
        if planting is not None:
            state = "awaiting_confirmation" if planting.awaiting_confirmation else "planted"
        elif slot.id in blocked:
            state = "blocked"
        elif booking is not None:
            state = "booked"
        else:
            state = "free"
        for name, value in (("x", slot.x), ("y", slot.y), ("z", slot.z)):
            if value is None:
                missing.append(MissingValue("slot", slot.id, name, "not_set"))
        scene_slots.append(SceneSlot(
            id=slot.id, spot_id=slot.spot_id, level=slot.level, index=slot.index, side=slot.side.value if slot.side else None,
            x=slot.x, y=slot.y, z=slot.z, azimuth=slot.azimuth, state=state, planting=planting,
            blocked_by=blocked.get(slot.id) if planting is None else None, booking=booking,
            phase_id=phases.get(held.id) if held is not None else None,
        ))  # fmt: skip

    scene_spots = tuple(
        SceneSpot(
            id=s.id, name=s.name, x=s.x, y=s.y, z=s.z, heading=s.heading, container_type_id=s.container_type_id,
            circuit_id=s.circuit_id, light_zone_id=s.light_zone_id, demo=s.demo,
            slot_ids=tuple(x.id for x in scene_slots if x.spot_id == s.id),
        )  # fmt: skip
        for s in spots
    )

    zones = sorted((z for z in repo.list(LightZone) if isinstance(z, LightZone)), key=lambda z: z.name.casefold())
    lights = sorted((g for g in repo.list(GrowLight) if isinstance(g, GrowLight)), key=lambda g: g.name.casefold())
    zone_of: dict[str, str] = {}
    for zone in zones:
        for light_id in zone.grow_light_ids:
            zone_of.setdefault(light_id, zone.id)
    for light in lights:
        if light.assignment_kind is AssignmentKind.LIGHT_ZONE:
            zone_of.setdefault(light.id, light.assignment_id)
    zone_spots = {z.id: tuple(s.id for s in spots if s.light_zone_id == z.id) for z in zones}
    scene_zones = tuple(
        SceneLightZone(
            id=z.id, name=z.name, light_ids=tuple(g.id for g in lights if zone_of.get(g.id) == z.id),
            spot_ids=zone_spots[z.id],
        )
        for z in zones
    )
    scene_lights: list[SceneLight] = []
    for light in lights:
        zone_id = zone_of.get(light.id)
        if zone_id is not None:
            covers, covered = "spots", zone_spots.get(zone_id, ())
        elif light.assignment_kind is AssignmentKind.SPOT:
            covers, covered = "spots", tuple(s.id for s in spots if s.id == light.assignment_id)
        else:  # assigned to the greenhouse: it lights the whole house
            covers, covered = "greenhouse", tuple(s.id for s in spots)
        scene_lights.append(SceneLight(
            id=light.id, name=light.name, entity_id=light.entity_id, dimmable=light.dimmable, dim_entity_id=light.dim_entity_id,
            spectrum_preset=light.spectrum_preset.value if light.spectrum_preset is not None else None,
            spectrum_shares=to_dict(light.spectrum_shares) if light.spectrum_shares is not None else None,
            assignment_kind=light.assignment_kind.value, assignment_id=light.assignment_id, light_zone_id=zone_id,
            covers=covers, spot_ids=covered, x=light.x_m, y=light.y_m, mount_height_m=light.mount_height_m,
        ))  # fmt: skip

    circuits = sorted((c for c in repo.list(Circuit) if isinstance(c, Circuit)), key=lambda c: c.name.casefold())
    scene_circuits = tuple(
        SceneCircuit(id=c.id, name=c.name, spot_ids=tuple(s.id for s in spots if s.circuit_id == c.id)) for c in circuits
    )

    by_slot, by_spot, house_tasks = _scene_tasks(context, greenhouse_id, now, spots, slots, scene_lights, pending, assumptions)

    def ordered(tasks: list[SceneTask] | None) -> tuple[SceneTask, ...]:
        return tuple(sorted(dict.fromkeys(tasks or ()), key=lambda t: (t.due, t.id)))

    scene_slots = [replace(x, tasks=ordered(by_slot.get(x.id))) for x in scene_slots]
    scene_spots = tuple(replace(x, tasks=ordered(by_spot.get(x.id))) for x in scene_spots)
    for value in missing:
        if value.item == "container_type" and value.reason == "not_set":
            assumptions.append(note(
                "scene.container_type_not_set_body",
                value_id=value.id,
                field=value.field,
            ))
    scene = Scene(
        at=now, greenhouse=scene_greenhouse, container_types=tuple(container_types.values()), spots=scene_spots,
        slots=tuple(scene_slots), light_zones=scene_zones, lights=tuple(scene_lights), circuits=scene_circuits,
        missing=tuple(missing), tasks=ordered(house_tasks),
    )  # fmt: skip
    if missing:
        assumptions.append(note("scene.values_that_not_set_none"))
    return Result.estimated(scene, list(dict.fromkeys(assumptions))) if assumptions else Result.valid(scene)

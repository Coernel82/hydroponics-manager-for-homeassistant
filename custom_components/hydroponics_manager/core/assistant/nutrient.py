"""Nutrient solution advice of the planting assistant (pure, stage W2-D, developer decision 107).

Per circuit (the tank the slots of the plan are fed from): the pH and EC range every crop on it needs, from the registry
with its sources and evidence (the same selection as the tank check of module B, ``registry_ranges``), the combined range
(the intersection: one solution has to suit every crop that stands in it at the same time), crops whose ranges do not
overlap (then separate circuits are recommended, naming the crops), the user's own recipes of that circuit (those whose
targets lie outside the combined range marked as not fitting, those without targets as not checkable), and the tank
change interval (own setting or the labelled developer default of module D).

Nothing is invented: a crop without a registry range for a quantity is named (it does not narrow the combined range,
which then says so); a recipe or fertilizer is only suggested where the user's data hold one (the registry has no
fertilizer values); without one the recipe stays unknown. Nothing is stored: the advice is derived from the bookings of
a proposal or of the accepted plan each time it is read.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime

from ..crop_values import SourceRef, source_ref
from ..errors import DomainError
from ..model.assistant import AssistantPlan
from ..model.circuit import Circuit, CircuitEvent, CircuitEventKind, Fertilizer, Recipe
from ..model.container import Slot, Spot
from ..model.crops import CropVariety, Quantity, RegistryValue, Source, SourceValue
from ..model.planting import Occupancy, Planting, PlantingStatus
from ..modules.b_planting_planning import registry_ranges
from ..modules.d_nutrient_tank import TANK_CHANGE_INTERVAL_DEFAULT_DAYS
from ..nutrient_recipes import PHASE_STAGE
from ..repository import Repository

__all__ = [
    "CircuitNutrient",
    "CombinedRange",
    "CropNutrient",
    "Member",
    "NutrientRange",
    "RecipeAdvice",
    "circuit_nutrients",
    "group_key",
    "plan_members",
]

_QUANTITIES = (Quantity.PH, Quantity.EC)
#: Combined range states: every crop has a range and they overlap / some crops have none (the range of the others) /
#: no crop has one / crops at the same time do not overlap (separate circuits) / crops that do not overlap stand in the
#: circuit at different times only (the solution is changed between them).
OK, PARTIAL, UNKNOWN, NO_OVERLAP, SEQUENTIAL = "ok", "partial", "unknown", "no_overlap", "no_overlap_sequential"


@dataclass(frozen=True, slots=True)
class NutrientRange:
    """A registry range of one crop for pH or EC (``phase`` ``None`` = for all phases) with its sources."""

    quantity: str
    minimum: float
    maximum: float
    unit: str
    phase: str | None
    registry_value_ids: tuple[str, ...]
    scope: tuple[str, ...]
    sources: tuple[SourceRef, ...]


@dataclass(frozen=True, slots=True)
class CropNutrient:
    """One crop (and variety) on a circuit: its ranges, what is unknown, and when it stands there.

    ``existing`` = a planting the household has already (not part of the plan); ``unpicked`` = quantities without a
    registry range for which source values exist (the library shows them; the maintainer has not chosen one yet).
    """

    crop_id: str
    variety_id: str | None
    existing: bool
    start: datetime | None
    end: datetime | None
    ranges: tuple[NutrientRange, ...]
    phases: tuple[NutrientRange, ...]
    unknown: tuple[str, ...]
    unpicked: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CombinedRange:
    """The range one solution has to keep for every crop of a circuit (intersection of their ranges).

    ``conflicts`` are crop pairs ``(a, b)`` whose ranges do not overlap; ``status`` see the module constants.
    """

    quantity: str
    minimum: float | None
    maximum: float | None
    unit: str
    status: str
    crops_known: tuple[str, ...]
    crops_unknown: tuple[str, ...]
    conflicts: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class RecipeAdvice:
    """An own recipe of the circuit; ``fits`` = its targets lie inside the combined range (``None`` = not checkable)."""

    recipe_id: str
    name: str
    crop_id: str | None
    phase_id: str | None
    target_ph: float | None
    target_ec_ms_cm: float | None
    fits: bool | None
    items: tuple[tuple[str, str, float | None], ...]  # (fertilizer id, its name, ml per litre)


@dataclass(frozen=True, slots=True)
class CircuitNutrient:
    """Nutrient advice of one circuit (``circuit_id`` ``None``: spots without a circuit, or, with ``entry_id`` ``None``
    too, crops of the plan that have no slot yet).

    ``sets`` are the plan's sets on it as ``<wish id>/<set index>``; ``first_start`` the earliest planned start of
    them. ``unknowns``: ``no_circuit``, ``not_booked``, ``recipe_unknown``, ``ph_unknown``, ``ec_unknown``.
    """

    entry_id: str | None
    circuit_id: str | None
    circuit_name: str
    sets: tuple[str, ...]
    crops: tuple[CropNutrient, ...]
    ph: CombinedRange
    ec: CombinedRange
    recipes: tuple[RecipeAdvice, ...]
    fertilizers: tuple[str, ...]  # names of the user's fertilizers, listed when the circuit has no usable recipe
    first_start: datetime | None
    tank_change_interval_days: float | None
    tank_change_origin: str | None  # "user setting" or "developer default"
    last_tank_change: datetime | None
    running: bool  # the circuit already feeds plantings or has a recorded tank change: check, not prepare
    unknowns: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Member:
    """One booking (or one unbooked set) of the plan: where, which crop, when."""

    entry_id: str | None
    slot_id: str | None
    crop_id: str
    variety_id: str | None
    start: datetime | None
    end: datetime | None
    set_ref: str  # ``<wish id>/<set index>``


def _get(repo: Repository, cls: type, record_id: str | None) -> object | None:
    if not record_id:
        return None
    try:
        found = repo.get(cls, record_id)
    except DomainError:
        return None
    return None if getattr(found, "archived", False) else found


def group_key(entries: Mapping[str, Repository], entry_id: str | None, slot_id: str | None) -> tuple[str | None, str | None]:
    """(entry id, circuit id) of a booking: the circuit of the slot's spot (``None`` without one)."""
    if entry_id is None or slot_id is None or entry_id not in entries:
        return entry_id if entry_id in entries else None, None
    repo = entries[entry_id]
    slot = _get(repo, Slot, slot_id)
    spot = _get(repo, Spot, slot.spot_id) if isinstance(slot, Slot) else None  # type: ignore[union-attr]
    circuit = getattr(spot, "circuit_id", None) if isinstance(spot, Spot) else None
    return entry_id, circuit if circuit and isinstance(_get(repo, Circuit, circuit), Circuit) else None


def plan_members(plan: AssistantPlan) -> list[Member]:
    """The members of an accepted plan: one per booking, one per set without a booking."""
    out: list[Member] = []
    for item in plan.items:
        for planned in item.sets:
            ref = f"{item.wish_id}/{planned.index}"
            if not planned.bookings:
                out.append(Member(None, None, item.crop_id, item.variety_id, planned.start, planned.end, ref))
            for booking in planned.bookings:
                out.append(Member(booking.entry_id, booking.slot_id, item.crop_id, item.variety_id, planned.start, planned.end, ref))
    return out


def _range_row(glob: Repository, quantity: Quantity, data: tuple, phase: str | None) -> NutrientRange:
    low, high, pool, scope = data
    refs: list[SourceRef] = []
    for value in pool:
        for sv_id in value.source_value_ids:
            sv = _get(glob, SourceValue, sv_id)
            if isinstance(sv, SourceValue):
                source = _get(glob, Source, sv.source_id)
                refs.append(source_ref(sv, source if isinstance(source, Source) else None))
    units = {v.unit for v in pool if v.unit}
    return NutrientRange(
        quantity.value, low, high, units.pop() if len(units) == 1 else "", phase, tuple(v.id for v in pool), tuple(scope),
        tuple(refs),
    )  # fmt: skip


def _crop_ranges(glob: Repository, crop_id: str, variety_id: str | None) -> tuple[tuple[NutrientRange, ...], tuple[NutrientRange, ...], tuple[str, ...], tuple[str, ...]]:
    """All-phase ranges, phase ranges (where the registry has phase values), unknown and unpicked quantities."""
    variety = _get(glob, CropVariety, variety_id)
    kind = variety.flowering_type if isinstance(variety, CropVariety) else None
    found = registry_ranges(glob, crop_id, variety_id, None, kind)
    ranges = tuple(_range_row(glob, q, found[q], None) for q in _QUANTITIES if q in found)
    phase_keys = sorted({
        v.phase_id.rsplit("#", 1)[-1] for v in glob.list(RegistryValue)
        if isinstance(v, RegistryValue) and v.crop_id == crop_id and v.phase_id and v.quantity in _QUANTITIES
        and (v.variety_id is None or v.variety_id == variety_id)
    })  # fmt: skip
    # Stage B2: the phase keys that map to a growth stage with its own pH/EC value (from the registry or its source values)
    first_key: dict[str, str] = {}
    for key, stage in PHASE_STAGE.items():  # one phase key per stage: propagation, vegetative, flowering
        first_key.setdefault(stage, key)
    stage_keys = list(first_key.values())
    phases: list[NutrientRange] = []
    for key in [*phase_keys, *(k for k in stage_keys if k not in phase_keys)]:
        for quantity, data in registry_ranges(glob, crop_id, variety_id, key, kind).items():
            if f"phase {key}" in data[3] or any(s.startswith("stage ") for s in data[3]):
                phases.append(_range_row(glob, quantity, data, key))
    unknown = tuple(q.value for q in _QUANTITIES if q not in found)
    unpicked = tuple(
        q for q in unknown
        if any(isinstance(s, SourceValue) and s.crop_id == crop_id and s.quantity.value == q for s in glob.list(SourceValue))
    )  # fmt: skip
    return ranges, tuple(phases), unknown, unpicked


def _overlap(a: CropNutrient, b: CropNutrient) -> bool:
    """Whether two crops stand in the circuit at the same time (an unknown start or end counts as open)."""
    if a.start is not None and b.end is not None and b.end <= a.start:
        return False
    return not (b.start is not None and a.end is not None and a.end <= b.start)


def _combine(quantity: Quantity, crops: list[CropNutrient]) -> CombinedRange:
    rows = [(c, next((r for r in c.ranges if r.quantity == quantity.value), None)) for c in crops]
    known = [(c, r) for c, r in rows if r is not None]
    unknown = tuple(dict.fromkeys(c.crop_id for c, r in rows if r is None))
    unit = next((r.unit for _, r in known if r.unit), "")
    if not known:
        return CombinedRange(quantity.value, None, None, unit, UNKNOWN, (), unknown, ())
    conflicts: list[tuple[str, str]] = []
    at_same_time = False
    for i, (a, ra) in enumerate(known):
        for b, rb in known[i + 1:]:
            if ra.maximum < rb.minimum or rb.maximum < ra.minimum:
                pair = (a.crop_id, b.crop_id)
                if pair not in conflicts and a.crop_id != b.crop_id:
                    conflicts.append(pair)
                at_same_time = at_same_time or _overlap(a, b)
    names = tuple(dict.fromkeys(c.crop_id for c, _ in known))
    if conflicts:
        return CombinedRange(quantity.value, None, None, unit, NO_OVERLAP if at_same_time else SEQUENTIAL, names, unknown, tuple(conflicts))
    low = max(r.minimum for _, r in known)
    high = min(r.maximum for _, r in known)
    return CombinedRange(quantity.value, low, high, unit, PARTIAL if unknown else OK, names, unknown, ())


def _fits(value: float | None, combined: CombinedRange) -> bool | None:
    if value is None or combined.minimum is None or combined.maximum is None:
        return None
    return combined.minimum <= value <= combined.maximum


def _recipes(glob: Repository, circuit_id: str | None, crop_ids: set[str], ph: CombinedRange, ec: CombinedRange) -> tuple[RecipeAdvice, ...]:
    if circuit_id is None:
        return ()
    out: list[RecipeAdvice] = []
    for recipe in glob.list(Recipe):
        if not isinstance(recipe, Recipe) or recipe.circuit_id != circuit_id or (recipe.crop_id and recipe.crop_id not in crop_ids):
            continue
        checks = [_fits(recipe.target_ph, ph), _fits(recipe.target_ec_ms_cm, ec)]
        fits = False if False in checks else (True if any(c is True for c in checks) else None)
        items = []
        for line in recipe.items:
            fertilizer = _get(glob, Fertilizer, line.fertilizer_id)
            items.append((line.fertilizer_id, getattr(fertilizer, "name", "") or line.fertilizer_id, line.ml_per_l))
        out.append(RecipeAdvice(recipe.id, recipe.name, recipe.crop_id, recipe.phase_id, recipe.target_ph, recipe.target_ec_ms_cm, fits, tuple(items)))
    out.sort(key=lambda r: ({True: 0, None: 1, False: 2}[r.fits], r.crop_id is None, r.name.casefold(), r.recipe_id))
    return tuple(out)


def _existing(
    repo: Repository, circuit_id: str, exclude: set[str], start: datetime, end: datetime
) -> list[tuple[Planting, datetime | None, datetime | None]]:
    """Plantings of the household (not of the plan) whose slot is on the circuit and that stand there within the window."""
    spots = {s.id for s in repo.list(Spot) if isinstance(s, Spot) and s.circuit_id == circuit_id}
    slots = {s.id for s in repo.list(Slot) if isinstance(s, Slot) and s.spot_id in spots}
    plantings = {
        p.id: p for p in repo.list(Planting)
        if isinstance(p, Planting) and p.id not in exclude and p.status in (PlantingStatus.PLANNED, PlantingStatus.ACTIVE)
    }  # fmt: skip
    out = []
    for occ in repo.list(Occupancy):
        if not isinstance(occ, Occupancy) or occ.slot_id not in slots or occ.planting_id not in plantings:
            continue
        planting = plantings[occ.planting_id]
        occ_end = occ.end or planting.planned_end
        if (occ_end is not None and occ_end <= start) or (occ.start is not None and occ.start >= end):
            continue
        out.append((planting, occ.start, occ_end))
    return out


def circuit_nutrients(
    glob: Repository,
    entries: Mapping[str, Repository],
    members: Iterable[Member],
    now: datetime,
    window_end: datetime,
    exclude_plantings: Iterable[str] = (),
) -> tuple[CircuitNutrient, ...]:
    """The nutrient advice per circuit of the members (see the module docstring); circuits in entry order, then name.

    ``entries`` are the real (loaded) greenhouse entries; existing plantings on a circuit that stand there between
    ``now`` and ``window_end`` count too (``exclude_plantings``: the plan's own). Pure, stores nothing.
    """
    groups: dict[tuple[str | None, str | None], list[Member]] = {}
    for member in members:
        groups.setdefault(group_key(entries, member.entry_id, member.slot_id), []).append(member)
    excluded = set(exclude_plantings)
    cache: dict[tuple[str, str | None], tuple] = {}
    order = {eid: i for i, eid in enumerate(entries)}
    out: list[CircuitNutrient] = []
    for (entry_id, circuit_id), rows in groups.items():
        repo = entries.get(entry_id) if entry_id is not None else None
        circuit = _get(repo, Circuit, circuit_id) if repo is not None else None
        # per crop (and variety, plan or existing): earliest start, latest end, whether one stay is open-ended
        crops: dict[tuple[str, str | None, bool], list] = {}

        def stay(key: tuple[str, str | None, bool], start: datetime | None, end: datetime | None) -> None:
            span = crops.setdefault(key, [None, None, False])
            span[0] = start if span[0] is None or (start is not None and start < span[0]) else span[0]
            span[1] = end if end is not None and (span[1] is None or end > span[1]) else span[1]
            span[2] = span[2] or end is None

        for m in rows:
            stay((m.crop_id, m.variety_id, False), m.start, m.end)
        running = False
        if isinstance(circuit, Circuit) and repo is not None:
            for planting, start, end in _existing(repo, circuit.id, excluded, now, window_end):
                stay((planting.crop_id, planting.variety, True), start, end)
                running = running or (planting.status is PlantingStatus.ACTIVE)
        rows_out: list[CropNutrient] = []
        for (crop_id, variety_id, existing), (start, end, open_end) in crops.items():
            key = (crop_id, variety_id)
            if key not in cache:
                cache[key] = _crop_ranges(glob, crop_id, variety_id)
            ranges, phases, unknown, unpicked = cache[key]
            rows_out.append(CropNutrient(crop_id, variety_id, existing, start, None if open_end else end, ranges, phases, unknown, unpicked))
        ph = _combine(Quantity.PH, rows_out)
        ec = _combine(Quantity.EC, rows_out)
        unknowns: list[str] = []
        if entry_id is None:
            unknowns.append("not_booked")
        elif circuit is None:
            unknowns.append("no_circuit")
        unknowns.extend(f"{c.quantity}_unknown" for c in (ph, ec) if c.status == UNKNOWN)
        recipes = _recipes(glob, circuit_id, {c.crop_id for c in rows_out}, ph, ec) if circuit is not None else ()
        fertilizers: tuple[str, ...] = ()
        if circuit is not None and all(r.fits is False for r in recipes):  # none, or none that keeps the range
            unknowns.append("recipe_unknown")
            fertilizers = tuple(sorted({f.name or f.id for f in glob.list(Fertilizer) if isinstance(f, Fertilizer)}, key=str.casefold))
        interval = origin = last = None
        if isinstance(circuit, Circuit) and repo is not None:
            interval, origin = (circuit.tank_change_interval_days, "user setting") if circuit.tank_change_interval_days is not None else (
                TANK_CHANGE_INTERVAL_DEFAULT_DAYS, "developer default"
            )
            changes = [
                e.time for e in repo.list(CircuitEvent)
                if isinstance(e, CircuitEvent) and e.circuit_id == circuit.id and e.kind is CircuitEventKind.TANK_CHANGE
                and e.time is not None and e.time <= now
            ]  # fmt: skip
            last = max(changes, default=None)
            running = running or last is not None
        starts = [m.start for m in rows if m.start is not None]
        out.append(CircuitNutrient(
            entry_id, circuit_id, circuit.name if isinstance(circuit, Circuit) else "",
            tuple(dict.fromkeys(m.set_ref for m in rows)), tuple(rows_out), ph, ec, recipes, fertilizers,
            min(starts, default=None), interval, origin, last, running, tuple(unknowns),
        ))  # fmt: skip
    out.sort(key=lambda c: (c.entry_id is None, order.get(c.entry_id or "", 0), c.circuit_id is None, c.circuit_name.casefold(), c.circuit_id or ""))
    return tuple(out)

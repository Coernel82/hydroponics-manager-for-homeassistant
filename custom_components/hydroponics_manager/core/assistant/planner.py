"""The planner of the planting assistant (pure): from the active wishes to a proposed plan (developer decisions 92-103).

Per wish: the growing system, the variety and the propagation (``choose.py``), the sets (one or more sowings or
plantings, succession where one set does not cover the wished months), the plant count of each set from the demand and
the yield, the slots of the user's containers of that system, the shortfall ("4 more buckets"), and the coverage of the
demand per month (existing plantings plus the plan, with the forecast model of module B).

How it reuses the rest of the core:

- Demand: the ``Demand`` records of the crop (a wish stores its quantity there); persons per day and the months of a
  demand follow module I (``EvaluationYieldModule._persons``/``_applies``).
- Dates: ``planting_plan.derive_planned_dates`` (own value first, else the registry, for the chosen variety).
- Slots: module B ``check_planting`` on scratch copies of the greenhouse entries, in which the plan's own bookings are
  stored as planned plantings as they are made; so overlaps, growth space and the pH/EC tank check also see the
  plan itself. Open occupancies of plantings with a planned end are closed at that end in the copy only (a slot that
  frees up by plan can be booked; the booking then waits until the user ends that planting: ``pending``).
- Supply: module B's forecast items (expected yield per plant x plants, spread evenly over the harvest duration from
  the planned first harvest), before and after the plan.

Nothing is invented: a value the registry and the user do not give stays unknown and is named as a reason code in
``ItemProposal.unknowns``; developer defaults are labelled. Nothing is stored here (``store.accept_plan`` does that).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from functools import lru_cache

from ..climate_check import OK, ClimateContext, ClimateVerdict, StartWindow, crop_needs, verdict
from ..crop_conditions import plants_per_m2
from ..crop_values import EffectiveCrop, crop_category, effective_crop
from ..errors import DomainError
from ..interfaces import Interfaces
from ..model.assistant import AssistantWish
from ..model.container import ContainerType, Slot, Spot
from ..model.crops import Crop, CropVariety, DemandUnit, PropagationMethod, RegistryValue
from ..model.household import Demand, Household
from ..model.planting import Occupancy, Planting, PlantingEventKind, PlantingStatus
from ..modules.b_planting_planning import PlantingPlanningModule
from ..modules.base import ModuleContext
from ..modules.i_evaluation_yield import EvaluationYieldModule
from ..nutrient_circuit import compromise_with_new
from ..nutrient_compromise import STATUS_NOT_TOLERATED, STATUS_STRONG, STATUS_UNKNOWN, intolerance_notes, ph_note, settings_of
from ..planting_plan import derive_planned_dates, propagation_days
from ..presets.loader import load_presets
from ..registry.versions import newest_version
from ..repository import Repository
from ..serde import to_dict
from ..status import Result
from .choose import (
    Choice,
    VarietyChoice,
    choose_propagation,
    choose_system,
    choose_variety,
    container_slot_count,
    container_system,
    is_perennial,
    plants_per_slot,
    pollination_of,
    support_of,
)
from .defaults import DEVELOPER_DEFAULT, OWN_STOCK_METHODS, PLAN_HORIZON_DAYS
from .nutrient import CircuitNutrient, Member, circuit_nutrients
from .wishes import active_wishes
from ..texts import note

__all__ = [
    "BookingProposal",
    "ItemProposal",
    "MonthCoverage",
    "PlanProposal",
    "SetProposal",
    "Shortfall",
    "add_years",
    "greenhouse_entries",
    "local_midnight",
    "proposal_fingerprint",
    "propose_plan",
    "scratch_copies",
]

_BOUGHT = (PropagationMethod.FRIGO_PLANT.value, PropagationMethod.YOUNG_PLANT.value)
_HARD_CONFLICTS = ("growth_space_", "growth_reaches_light", "growth_above_ridge", "growth_above_roof", "occupancy_overlap", "temperature_impossible:")
_EPS = 1e-9
_ID = re.compile(r"(?<![0-9a-f])[0-9a-f]{16}(?![0-9a-f])")  # a record id (``ids.new_id``, also after a prefix)
_MAX_SETS = 400  # a guard against a loop that cannot advance, never reached by a plan of one year


@dataclass(frozen=True, slots=True)
class BookingProposal:
    """One slot for a set: ``pending`` = the slot is still held by a planting that ends by plan before the set starts."""

    entry_id: str
    slot_id: str
    plant_count: int | None
    pending: bool = False
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SetProposal:
    """One set: when it is sown or planted (``start`` in the slot, ``sow`` outside before it), its first harvest and end,
    its plants and the slots booked for it (``slots_needed`` ``None`` = unknown)."""

    index: int
    start: datetime
    start_event: str
    sow: datetime | None
    first_harvest: datetime | None
    end: datetime | None
    plant_count: int | None
    slots_needed: int | None
    bookings: tuple[BookingProposal, ...]
    #: Stage W3-F2: the climate status of this set's start (``core/climate_check``) and, when the climate check moved
    #: the start later, the start it had before.
    climate_status: str | None = None
    moved_from: datetime | None = None


@dataclass(frozen=True, slots=True)
class Shortfall:
    """What is missing for a growing system: slots, and containers where one container's slot count is known."""

    system: str
    slots_missing: int
    containers_missing: int | None
    slots_per_container: int | None


@dataclass(frozen=True, slots=True)
class MonthCoverage:
    """Demand of one month against the expected harvest of the existing plantings and of the plan (kg).

    ``plan_kg`` ``None`` = the plan's yield is unknown; ``covered`` = (existing + plan) / demand, capped at 1.
    """

    year: int
    month: int
    demand_kg: float
    existing_kg: float
    plan_kg: float | None
    covered: float | None


@dataclass(frozen=True, slots=True)
class ItemProposal:
    """The plan for one wish."""

    wish_id: str
    crop_id: str
    variety: VarietyChoice
    system: Choice
    propagation: Choice
    start_event: str
    plants_per_slot: Choice
    yield_per_plant: float | None
    harvest_duration_days: float | None
    succession_interval_days: float | None
    perennial: bool
    productive_years: float | None
    support: tuple[str, ...]  # source ids of the support statements that hold (empty = none stated)
    pollination: tuple[str, ...]
    sets: tuple[SetProposal, ...]
    shortfall: Shortfall | None
    coverage: tuple[MonthCoverage, ...]
    unknowns: tuple[str, ...]
    assumptions: tuple[str, ...]
    #: Stage W3-F2: the climate verdict of the first set's start (as wished, before a move): ``None`` without a set.
    climate: ClimateVerdict | None = None


@dataclass(frozen=True, slots=True)
class PlanProposal:
    """A proposed plan: per wish an item, the shortfalls per growing system and hints across items."""

    start: date
    horizon_end: date
    items: tuple[ItemProposal, ...]
    shortfalls: tuple[Shortfall, ...]
    hints: tuple[str, ...]
    registry_version: str | None
    #: Stage W2-D: the nutrient solution per circuit of the booked slots (``nutrient.circuit_nutrients``), derived.
    nutrients: tuple[CircuitNutrient, ...] = ()


def proposal_fingerprint(proposal: PlanProposal) -> str:
    """A short, stable digest of a proposal (every choice, set, booking, shortfall, coverage and hint, the start day).

    The panel sends the fingerprint of the proposal the user saw when accepting; a proposal computed again at that time
    with another fingerprint (the data, the day or the registry changed meanwhile) is not accepted unseen. Record ids
    inside warnings and hints are left out: they can name the plan's own trial plantings, which get new ids each time.
    """
    data = to_dict(proposal)
    for item in data["items"]:
        for planned in item["sets"]:
            for booking in planned["bookings"]:
                booking["warnings"] = [_ID.sub("*", w) for w in booking["warnings"]]
    data["hints"] = [_ID.sub("*", h) for h in data["hints"]]
    for item in data["items"]:  # the heating power needed follows the forecast; the dates it gates are kept
        if item.get("climate"):
            item["climate"].pop("needed_power_w", None)
            item["climate"].pop("growth_slow_days", None)
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def local_midnight(day: date, zone: tzinfo) -> datetime:
    """The start of a local day as an aware datetime."""
    return datetime.combine(day, time(), tzinfo=zone)


def add_years(moment: datetime, years: float) -> datetime:
    """``moment`` plus whole calendar years (29 February becomes 28 February), else 365.25 days per year."""
    if float(years).is_integer():
        target = moment.year + int(years)
        try:
            return moment.replace(year=target)
        except ValueError:
            return moment.replace(year=target, day=28)
    return moment + timedelta(days=365.25 * years)


def greenhouse_entries(entries: Mapping[str, Repository]) -> dict[str, Repository]:
    """The entries that hold a greenhouse (heat-system entries have no slots), in the given order."""
    from ..model.greenhouse import Greenhouse  # noqa: PLC0415  (kept local: only this helper needs it)

    return {eid: repo for eid, repo in entries.items() if any(isinstance(g, Greenhouse) for g in repo.list(Greenhouse))}


def scratch_copies(entries: Mapping[str, Repository]) -> dict[str, Repository]:
    """Independent copies of the entries in which a plan can be tried. An open occupancy whose planting has a planned
    end is closed at that end in the copy (it frees up by plan); the real data are not touched."""
    copies: dict[str, Repository] = {}
    for eid, repo in entries.items():
        copy = Repository.from_document(repo.to_document(), repo.kinds)
        plantings = {p.id: p for p in copy.list(Planting) if isinstance(p, Planting)}
        for occ in copy.list(Occupancy):
            planting = plantings.get(occ.planting_id)  # type: ignore[attr-defined]
            if occ.end is None and planting is not None and planting.planned_end is not None and occ.start is not None:  # type: ignore[attr-defined]
                if planting.planned_end > occ.start:  # type: ignore[attr-defined]
                    copy.update(dataclasses.replace(occ, end=planting.planned_end))
        copies[eid] = copy
    return copies


@lru_cache(maxsize=1)
def _shipped_containers() -> dict[str, ContainerType]:
    return {c.id: c for c in load_presets()["container_types"]}


def _module(scratch: Mapping[str, Repository], eid: str | None, glob: Repository) -> PlantingPlanningModule:
    repo = scratch[eid] if eid is not None else None
    return PlantingPlanningModule(
        ModuleContext(repository=repo, interfaces=Interfaces(), global_repository=glob, household_repositories=tuple(scratch.values()))
    )


def _supply(scratch: Mapping[str, Repository], glob: Repository, zone: tzinfo) -> tuple[dict[tuple[str, date], float], list[str]]:
    """Expected harvest per (crop, local day) of the planned and active plantings of the household (module B model)."""
    if not scratch:
        return {}, []
    first = next(iter(scratch))
    module = _module(scratch, first, glob)
    items, notes = module._forecast_items(scratch[first], glob, zone)  # noqa: SLF001  (the same model as the forecast)
    supply: dict[tuple[str, date], float] = {}
    for crop_id, day, kg in items:
        supply[(crop_id, day)] = supply.get((crop_id, day), 0.0) + kg
    return supply, notes


def _demand_by_day(
    glob: Repository, household: Household, crop: Crop, effective: EffectiveCrop, days: list[date]
) -> tuple[dict[date, float] | None, list[str]]:
    """Household demand of the crop per day (kg) from its crop demands (module I's rules); ``None`` with the reason."""
    notes: list[str] = []
    demand: dict[date, float] = {}
    for record in glob.list(Demand):
        if not isinstance(record, Demand) or record.crop_id != crop.id or record.category:
            continue
        if record.amount_per_person_per_week is None or record.unit is None:
            notes.append(note("assistant.demand_has_no_amount_or", value=record.name or record.id))
            continue
        factor = 1.0
        if record.unit is DemandUnit.PIECE:
            if effective.crop.piece_weight is None:
                notes.append(note(
                    "assistant.demand_pieces_without_piece_weight",
                    value=record.name or record.id,
                ))
                continue
            factor = effective.crop.piece_weight
            notes.extend(effective.assumptions("piece_weight"))
        for day in days:
            if not EvaluationYieldModule._applies(record, day):  # noqa: SLF001
                continue
            persons = EvaluationYieldModule._persons(household, day)  # noqa: SLF001
            if persons is None:
                return None, [note("assistant.number_persons_household_unknown")]
            demand[day] = demand.get(day, 0.0) + persons / 7 * record.amount_per_person_per_week * factor
    group = crop_category(crop)
    if group and any(isinstance(d, Demand) and d.category == group for d in glob.list(Demand)):
        notes.append(note("assistant.demand_crop_group_exists_as", group=group))
    return demand, notes


def _registry_version(glob: Repository) -> str | None:
    """The newest registry release among the registry values (``offline-5`` after ``offline-4``); ``None`` without one."""
    versions = {v.registry_version for v in glob.list(RegistryValue) if isinstance(v, RegistryValue) and v.registry_version}
    return newest_version(versions)


@dataclass(slots=True)
class _Context:
    """What every item needs (built once per proposal)."""

    glob: Repository
    entries: dict[str, Repository]
    scratch: dict[str, Repository]
    zone: tzinfo
    today: date
    days: list[date]
    household: Household
    supply: dict[tuple[str, date], float]
    shipped: dict[str, ContainerType]
    #: Stage W3-F2: outside temperatures and the greenhouses' heat data (``None``: not given, the check is unknown).
    climate: ClimateContext | None = None
    #: Slots this proposal has booked already, as (entry id, slot id): an accepted booking holds its slot with an open
    #: occupancy until the user ends that planting, so a later set booked into the same slot waits (``pending``).
    booked: set[tuple[str, str]] = dataclasses.field(default_factory=set)


def _system_slots(ctx: _Context, system: str) -> list[tuple[int, str, Spot, Slot]]:
    """The active slots of the household's containers of a system: (entry order, entry id, spot, slot), sorted."""
    types = {c.id: c for c in ctx.glob.list(ContainerType) if isinstance(c, ContainerType)}
    found: list[tuple[int, str, Spot, Slot]] = []
    for order, (eid, repo) in enumerate(ctx.scratch.items()):
        spots = {
            s.id: s for s in repo.list(Spot)
            if isinstance(s, Spot) and s.container_type_id in types
            and (container_system(types[s.container_type_id], ctx.shipped) or "") == system
        }  # fmt: skip
        found.extend((order, eid, spots[s.spot_id], s) for s in repo.list(Slot) if isinstance(s, Slot) and s.spot_id in spots)
    found.sort(key=lambda r: (r[0], r[2].name.casefold(), r[2].id, r[3].level, r[3].index, str(r[3].side or "")))
    return found


def _really_held(ctx: _Context, eid: str, slot_id: str, start: datetime) -> bool:
    """True when the real data hold the slot with an open occupancy from before ``start`` (it ends only by plan)."""
    return any(
        isinstance(o, Occupancy) and o.slot_id == slot_id and o.end is None and o.start is not None and o.start <= start
        for o in ctx.entries[eid].list(Occupancy)
    )


def _book(
    ctx: _Context,
    crop: Crop,
    variety_id: str | None,
    system: str,
    start: datetime,
    end: datetime | None,
    counts: list[int],
    dates: dict[str, datetime | None],
    start_event: PlantingEventKind,
    used_spots: set[str],
) -> tuple[list[BookingProposal], list[str]]:
    """Book up to ``len(counts)`` slots of the system for a set and store them as planned plantings in the copies."""
    rows: list[tuple[tuple, str, Slot, Spot, list[str]]] = []
    strong = settings_of(ctx.glob)[0]
    household = tuple(ctx.scratch.values())
    fits: dict[tuple[str, str], tuple] = {}

    def compromise_of(eid: str, spot: Spot) -> tuple:
        """Stage NC: (before, after) compromise of the spot's circuit with this crop added; ``(None, None)`` without a circuit."""
        if not spot.circuit_id:
            return None, None
        if (eid, spot.circuit_id) not in fits:
            fits[eid, spot.circuit_id] = compromise_with_new(
                ctx.scratch[eid], ctx.glob, household, spot.circuit_id, start, end, crop.id, variety_id, strong
            )
        return fits[eid, spot.circuit_id]

    for order, eid, spot, slot in _system_slots(ctx, system):
        check = _module(ctx.scratch, eid, ctx.glob).check_planting(crop.id, slot.id, start, None, variety_id)
        if check.value is None:
            continue
        warnings = list(check.value.warnings)
        if any(w.startswith(_HARD_CONFLICTS) for w in warnings):
            continue
        tank = any(w.startswith("tank_conflict:") for w in warnings)
        after = compromise_of(eid, spot)[1]
        # stage NC: among otherwise equal spots the circuit where the crop gives the smallest compromise deviation comes first
        # (stage Q: percent and pH compared as a share of their strong limits)
        deviation = round(after.severity, 3) if after is not None and after.status != STATUS_UNKNOWN else 0.0
        intolerable = after is not None and after.status == STATUS_NOT_TOLERATED  # worse than any strong compromise
        key = (tank, intolerable, deviation, spot.id not in used_spots, order, spot.name.casefold(), spot.id, slot.level, slot.index, str(slot.side or ""))
        rows.append((key, eid, slot, spot, [w for w in warnings if w.startswith(("tank_conflict:", "growth_height_unknown", "dark_phase_conflict:"))]))
    rows.sort(key=lambda r: r[0])
    bookings: list[BookingProposal] = []
    notes: list[str] = []
    for (key, eid, slot, spot, warnings), count in zip(rows, counts, strict=False):
        pending = _really_held(ctx, eid, slot.id, start) or (eid, slot.id) in ctx.booked
        ctx.booked.add((eid, slot.id))
        planting = Planting(
            name=crop.name, crop_id=crop.id, variety=variety_id, plant_count=count, status=PlantingStatus.PLANNED,
            start_event=start_event, **dates,
        )  # fmt: skip
        ctx.scratch[eid].add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=start, end=end))
        ctx.scratch[eid].add(planting)
        used_spots.add(spot.id)
        bookings.append(BookingProposal(eid, slot.id, count, pending, tuple(warnings)))
        if key[0]:
            notes.append(note("assistant.tank_conflict_on_circuit_slot", slot_id=slot.id))
    if rows and bookings:
        first = next(r for r in rows if r[2].id == bookings[0].slot_id)
        after = compromise_of(first[1], first[3])[1]
        circuit = first[3].circuit_id or ""
        if after is not None and after.status != STATUS_UNKNOWN:
            notes.append(note("nutrient_compromise.planned_status", crop_id=crop.id, circuit=circuit, status=after.status, percent=after.worst_percent))
            notes.extend(ph_note(after))
            notes.extend(intolerance_notes(after.intolerances, circuit))  # the plant probably does not tolerate it: a warning, never a block
            if after.status in (STATUS_STRONG, STATUS_NOT_TOLERATED):  # no circuit fits without a strong compromise: warn, never block
                notes.append(note("nutrient_compromise.too_few_tanks_for_crops", crop_id=crop.id, circuit=circuit, percent=after.worst_percent))
    return bookings, notes


def _spread(total: float, first: date, duration: float | None) -> list[tuple[date, float]]:
    """Module B's spread: the yield evenly over the harvest duration from the first harvest (one day without one)."""
    span = max(1, round(duration or 1))
    return [(first + timedelta(days=i), total / span) for i in range(span)]


def _plan_item(ctx: _Context, wish: AssistantWish) -> tuple[ItemProposal | None, list[str]]:  # noqa: C901, PLR0912, PLR0915
    """The proposal for one wish (``None`` with the reason when its crop is gone)."""
    glob = ctx.glob
    try:
        crop = glob.get(Crop, wish.crop_id)
    except DomainError:
        return None, [note("assistant.wish_crop_not_found", wish_id=wish.id, crop_id=wish.crop_id)]
    if crop.archived or not isinstance(crop, Crop):
        return None, [note("assistant.wish_crop_archived", wish_id=wish.id, crop_id=wish.crop_id)]
    unknowns: list[str] = []
    notes: list[str] = []
    system = choose_system(crop, wish.growing_system)
    if system.value is None:
        unknowns.append("growing_system_unknown")
    variety_choice = choose_variety(glob, crop, system.value, wish.variety_id)  # type: ignore[arg-type]
    variety: CropVariety | None = None
    if variety_choice.variety_id is not None:
        try:
            found = glob.get(CropVariety, variety_choice.variety_id)
            variety = found if isinstance(found, CropVariety) else None
        except DomainError:
            variety = None
    if variety is None:
        unknowns.append("variety_unknown")
    effective = effective_crop(glob, crop, variety)
    plant = effective.crop
    propagation = choose_propagation(crop, variety, wish.propagation)
    method = propagation.value
    sow_days = 0.0
    if method in _BOUGHT or (method is not None and PropagationMethod(method) in OWN_STOCK_METHODS):  # type: ignore[arg-type]
        start_event = PlantingEventKind.TRANSPLANTING
    else:
        if method is None:
            unknowns.append(propagation.reasons[0] if propagation.reasons else "propagation_unknown")
            notes.append(note("assistant.propagation_not_named_by_registry"))
        prop = propagation_days(plant)
        if prop is not None:
            start_event, sow_days = PlantingEventKind.TRANSPLANTING, prop
            notes.extend(effective.assumptions("phases"))
            notes.append(note("assistant.sown_outside_plan_s_slots"))
        else:
            start_event = PlantingEventKind.SOWING
            unknowns.append("transplant_date_unknown")
            notes.append(note("assistant.propagation_duration_unknown_slot_booked"))
    reference = local_midnight(ctx.today, ctx.zone)
    probe, probe_notes = derive_planned_dates(effective, reference, start_event)
    # whole days from the start to the first harvest (a range midpoint can be half a day), like ``plan_backwards``
    offset = timedelta(days=round((probe.first_harvest - reference).total_seconds() / 86400)) if probe.first_harvest else None
    if offset is None:
        unknowns.append("first_harvest_unknown")
    else:
        notes.append(note("assistant.days_from_start_first_harvest"))
    notes.extend(n for n in probe_notes if "registry" in n or "missing" in n)
    perennial = is_perennial(crop, variety)
    years = plant.productive_years if perennial else None
    if perennial and years is not None:
        notes.extend(effective.assumptions("productive_years"))
    per_plant = plant.expected_yield_per_plant
    duration = plant.harvest_duration_days
    succession = plant.succession_interval_days
    notes.extend(effective.assumptions("expected_yield_per_plant", "harvest_duration_days", "succession_interval_days"))
    if per_plant is None and wish.plant_count is None:
        unknowns.append("yield_unknown")
    if duration is None and succession is None:
        unknowns.append("harvest_duration_unknown")
    pps = plants_per_slot(glob, crop, variety, system.value, wish.plants_per_slot)  # type: ignore[arg-type]
    if pps.value is None and system.value is not None:
        unknowns.append(pps.reasons[0] if pps.reasons else "plants_per_slot_unknown")
    elif pps.origin == DEVELOPER_DEFAULT:
        notes.append(note("assistant.plants_per_slot_slot_developer", pps=pps.value, system=system.value))
    for density in plants_per_m2(glob, crop.id, variety.id if variety is not None else None):  # stage NR: information only
        if density.minimum is None or density.maximum is None or density.minimum == density.maximum:
            notes.append(note("conditions.plants_per_m2_info_single", value=density.minimum if density.minimum is not None else density.maximum, method=density.method or "-"))
        else:
            notes.append(note("conditions.plants_per_m2_info", minimum=density.minimum, maximum=density.maximum, method=density.method or "-"))
    demand, demand_notes = _demand_by_day(glob, ctx.household, crop, effective, ctx.days)
    notes.extend(demand_notes)
    if demand is None:
        return None, [note("assistant.wish_notes", wish_id=wish.id, causes=demand_notes)]
    desired = [d for d in ctx.days if demand.get(d, 0.0) > _EPS]
    if not desired:
        unknowns.append("no_demand_in_horizon")
    supply = {d: ctx.supply.get((crop.id, d), 0.0) for d in ctx.days}
    earliest_start = local_midnight(ctx.today, ctx.zone) + timedelta(days=sow_days)
    cover = succession if succession is not None else duration  # days one set stands for
    known_count = per_plant is not None or wish.plant_count is not None
    scheduled: set[date] = set()
    sets: list[SetProposal] = []
    used_spots: set[str] = set()
    missing_peak = 0
    cursor = (earliest_start + offset).date() if offset is not None else earliest_start.date()
    needs = crop_needs(glob, crop, variety)
    climate_days = offset.days if offset is not None else None
    climate_entry = _climate_entry(ctx, system.value)
    verdicts: list[ClimateVerdict] = []  # every start tried
    kept: list[ClimateVerdict] = []  # the starts of the sets kept
    if desired and offset is not None and desired[0] < cursor:
        unknowns.append(f"too_late:{desired[0].isoformat()}")
    for _ in range(_MAX_SETS):
        open_days = [
            d for d in desired
            if d >= cursor and d not in scheduled and (not known_count or wish.plant_count is not None or supply[d] + _EPS < demand[d])
        ]  # fmt: skip
        if not open_days:
            break
        first_day = open_days[0]
        if offset is not None:
            start = local_midnight(first_day, ctx.zone) - offset
        else:  # first harvest unknown: in place at the start of the first wished day still open
            start = max(local_midnight(first_day, ctx.zone), earliest_start)
        # Stage W3-F2: the greenhouse must keep the crop's temperatures from the start in the slot; else the start
        # moves to the earliest day from which it does (sowing outside the slots moves with it)
        gate = verdict(
            needs, StartWindow(start.astimezone(ctx.zone).date(), climate_days, start_event is PlantingEventKind.SOWING),
            ctx.climate, climate_entry, ctx.days[-1],
        )  # fmt: skip
        verdicts.append(gate)
        if gate.heating_excluded and gate.status != OK:  # stage AV: a heating marked as not available was left out
            notes.extend(gate.heating_excluded)
        moved_from = None
        if gate.shift:
            moved_from = start
            start = local_midnight(gate.earliest, ctx.zone)  # type: ignore[arg-type]
            first_day = (start + offset).date() if offset is not None else gate.earliest  # type: ignore[assignment]
            notes.append(
                note(
                    "assistant.climate_start_moves_from",
                    isoformat=moved_from.date().isoformat(),
                    isoformat2=start.date().isoformat(),
                    reason=gate.reason,
                )
            )
        window_end = first_day + timedelta(days=round(cover)) if cover is not None else None
        window = [d for d in desired if d >= first_day and (window_end is None or d < window_end)]
        count: int | None = wish.plant_count
        if count is None and per_plant is not None and per_plant > 0 and cover is not None:
            if duration is not None:  # spread over the harvest duration: the peak daily shortfall decides
                need = max((demand[d] - supply[d] for d in window), default=0.0)
                count = math.ceil(need * cover / per_plant - _EPS) if need > _EPS else 0
            else:  # one harvest per set: the shortfall of the interval decides
                need = sum(max(0.0, demand[d] - supply[d]) for d in window)
                count = math.ceil(need / per_plant - _EPS) if need > _EPS else 0
        dates, _ = derive_planned_dates(effective, start, start_event)
        end = add_years(start, years) if perennial and years is not None else (None if perennial else dates.end)
        fields = dates.as_fields()
        fields["planned_end"] = end
        if count == 0:
            scheduled.update(window)
            cursor = window_end or cursor
            if window_end is None:
                break
            continue
        per_slot = max(1, math.floor(pps.value)) if isinstance(pps.value, int | float) else None  # type: ignore[arg-type]
        needed = math.ceil(count / per_slot) if count is not None and per_slot is not None else None
        bookings: list[BookingProposal] = []
        if needed is not None and system.value is not None:
            counts = [min(per_slot, count - i * per_slot) for i in range(needed)]  # type: ignore[operator]
            bookings, book_notes = _book(
                ctx, crop, variety.id if variety else None, system.value, start, end, counts, fields, start_event, used_spots  # type: ignore[arg-type]
            )
            notes.extend(book_notes)
            missing_peak = max(missing_peak, needed - len(bookings))
        sow = start - timedelta(days=sow_days) if sow_days else None
        sets.append(SetProposal(
            len(sets), start, start_event.value, sow, dates.first_harvest, end, count, needed, tuple(bookings),
            gate.status, moved_from,
        ))  # fmt: skip
        kept.append(gate)
        if count is not None and per_plant is not None and dates.first_harvest is not None:
            for day, kg in _spread(count * per_plant, dates.first_harvest.astimezone(ctx.zone).date(), duration):
                if day in supply:
                    supply[day] += kg
        if not known_count or wish.plant_count is not None or per_plant is None:
            scheduled.update(window)
        if cover is None or offset is None:
            if len(desired) > len(window) and cover is None:
                notes.append(note("assistant.one_set_only_without_harvest"))
            break
        cursor = first_day + timedelta(days=cover)
    if len(sets) > 1:
        notes.append(note(
            "assistant.succession_sets_interval" if succession is not None else "assistant.succession_sets_duration",
            count=len(sets), days=cover,
        ))
    shortfall = _shortfall(ctx, system.value, missing_peak) if missing_peak > 0 else None  # type: ignore[arg-type]
    support = support_of(crop, variety)
    item = ItemProposal(
        wish_id=wish.id, crop_id=crop.id, variety=variety_choice, system=system, propagation=propagation,
        start_event=start_event.value, plants_per_slot=pps, yield_per_plant=per_plant, harvest_duration_days=duration,
        succession_interval_days=succession, perennial=perennial, productive_years=years,
        support=tuple(dict.fromkeys(t.source_id or "" for t in support)), pollination=pollination_of(crop, variety),
        sets=tuple(sets), shortfall=shortfall, coverage=(), unknowns=tuple(dict.fromkeys(unknowns)),
        assumptions=tuple(dict.fromkeys(notes)), climate=_item_climate(kept, verdicts),
    )  # fmt: skip
    return item, []


def _item_climate(kept: list[ClimateVerdict], tried: list[ClimateVerdict]) -> ClimateVerdict | None:
    """The verdict of the first set kept; without a set the first start that the climate moved (past the wished
    months: said so), else ``None`` (nothing to plant)."""
    if kept:
        return kept[0]
    return next((v for v in tried if v.shift), None)


def _climate_entry(ctx: _Context, system: str | None) -> str | None:
    """The greenhouse entry whose climate gates the starts: the one of the first slot of the system, else the first."""
    if system is not None:
        found = _system_slots(ctx, system)
        if found:
            return found[0][1]
    return next(iter(ctx.scratch), None)


def _shortfall(ctx: _Context, system: str, missing: int) -> Shortfall:
    """Missing slots of a system and, where all containers of that system have the same known slot count, containers."""
    types = [
        c for c in ctx.glob.list(ContainerType)
        if isinstance(c, ContainerType) and (container_system(c, ctx.shipped) or "") == system
    ]  # fmt: skip
    counts = {n for n in (container_slot_count(c) for c in types) if n is not None}
    per = counts.pop() if len(counts) == 1 else None
    return Shortfall(system, missing, math.ceil(missing / per) if per else None, per)


def _coverage(ctx: _Context, item: ItemProposal, before: dict[tuple[str, date], float], after: dict[tuple[str, date], float]) -> tuple[MonthCoverage, ...]:
    """Demand, existing and planned harvest per month of the horizon in which the crop has a demand."""
    glob = ctx.glob
    crop = glob.get(Crop, item.crop_id)
    variety = None
    if item.variety.variety_id:
        try:
            variety = glob.get(CropVariety, item.variety.variety_id)
        except DomainError:
            variety = None
    demand, _ = _demand_by_day(glob, ctx.household, crop, effective_crop(glob, crop, variety), ctx.days)  # type: ignore[arg-type]
    # the plan's harvest is known when every set has a plant count, the yield is known and the slots could be counted
    plan_known = item.yield_per_plant is not None and all(
        s.plant_count is not None and (s.plant_count == 0 or s.slots_needed is not None) for s in item.sets
    )
    months: dict[tuple[int, int], list[float]] = {}
    for day in ctx.days:
        need = (demand or {}).get(day, 0.0)
        old = before.get((item.crop_id, day), 0.0)
        new = after.get((item.crop_id, day), 0.0) - old
        row = months.setdefault((day.year, day.month), [0.0, 0.0, 0.0])
        row[0] += need
        row[1] += old
        row[2] += new
    rows = []
    for (year, month), (need, old, new) in sorted(months.items()):
        if need <= _EPS:
            continue
        plan = new if plan_known else None
        covered = min(1.0, (old + new) / need) if plan_known else (1.0 if old >= need else None)
        rows.append(MonthCoverage(year, month, need, old, plan, covered))
    return tuple(rows)


def propose_plan(  # noqa: PLR0913
    glob: Repository,
    entries: Mapping[str, Repository],
    now: datetime,
    tz: tzinfo | None = None,
    missing: tuple[str, ...] = (),
    climate: ClimateContext | None = None,
) -> Result[PlanProposal]:
    """Propose a plan for the active wishes of the household (see the module docstring). Stores nothing.

    ``entries`` are the loaded entries of the household by entry id (heat-system entries are ignored); ``missing``
    names entries that are not loaded (said in the assumptions). ``tz`` is the local zone of the site (UTC without it).
    ``climate`` (stage W3-F2): outside temperatures and heat data; without it every climate verdict is unknown.
    Unknown without a wish, without exactly one household or without its number of persons; otherwise estimated, with
    the unknowns of each item named in ``ItemProposal.unknowns``.
    """
    if now.tzinfo is None:
        return Result.unknown(note("assistant.now_must_timezone_aware"))
    wishes = active_wishes(glob)
    if not wishes:
        return Result.unknown(note("assistant.no_wish_assistant_plans_wishes"))
    households = [h for h in glob.list(Household) if isinstance(h, Household)]
    if len(households) != 1:
        return Result.unknown(note("assistant.there_must_exactly_one_household"))
    household = households[0]
    if household.effective_persons() is None:
        return Result.unknown(note("assistant.number_persons_household_unknown"))
    zone = tz or UTC
    today = now.astimezone(zone).date()
    days = [today + timedelta(days=i) for i in range(PLAN_HORIZON_DAYS)]
    real = greenhouse_entries(entries)
    scratch = scratch_copies(real)
    before, supply_notes = _supply(scratch, glob, zone)
    ctx = _Context(glob, real, scratch, zone, today, days, household, before, _shipped_containers(), climate)
    items: list[ItemProposal] = []
    notes: list[str] = [
        note(
            "assistant.plan_covers_days_from_each",
            plan_horizon_days=PLAN_HORIZON_DAYS,
            isoformat=today.isoformat(),
            developer_default=DEVELOPER_DEFAULT,
        ),
        note("assistant.light_dli_not_checked_by"),
        note("assistant.raising_space_sowings_outside_slots"),
        note("assistant.climate_check_inside_steady_state"),
        *supply_notes,
    ]
    if not real:
        notes.append(note("assistant.no_greenhouse_entry_loaded_no"))
    if missing:
        notes.append(note("assistant.entries_not_loaded_not_counted", names=", ".join(missing)))
    for wish in wishes:
        item, problems = _plan_item(ctx, wish)
        notes.extend(problems)
        if item is not None:
            items.append(item)
    if not items:
        return Result.unknown(*notes[-3:])
    after, _ = _supply(scratch, glob, zone)
    items = [dataclasses.replace(i, coverage=_coverage(ctx, i, before, after)) for i in items]
    by_system: dict[str, int] = {}
    for item in items:
        if item.shortfall is not None:
            by_system[item.shortfall.system] = by_system.get(item.shortfall.system, 0) + item.shortfall.slots_missing
    shortfalls = tuple(_shortfall(ctx, system, slots) for system, slots in sorted(by_system.items()))
    members = [
        Member(b.entry_id, b.slot_id, i.crop_id, i.variety.variety_id, s.start, s.end, f"{i.wish_id}/{s.index}")
        for i in items for s in i.sets for b in (s.bookings or (BookingProposal(None, None, None),))  # type: ignore[arg-type]
    ]  # fmt: skip
    nutrients = circuit_nutrients(glob, real, members, now, local_midnight(days[-1] + timedelta(days=1), zone))
    notes.append(note("assistant.nutrient_solution_registry_ph_ec"))
    return Result.estimated(
        PlanProposal(today, days[-1], tuple(items), shortfalls, _hints(items), _registry_version(glob), nutrients),
        list(dict.fromkeys(notes)),
    )


def _hints(items: list[ItemProposal]) -> tuple[str, ...]:
    """Hints across items: pollination needs that exclude each other, tank conflicts of bookings."""
    hints: list[str] = []
    avoid = [i.crop_id for i in items if "avoid" in i.pollination]
    insects = [i.crop_id for i in items if "insects" in i.pollination]
    hints.extend(f"pollination_conflict:{a}:{b}" for a in avoid for b in insects if a != b)
    for item in items:
        for planned in item.sets:
            for booking in planned.bookings:
                hints.extend(f"{w}" for w in booking.warnings if w.startswith(("tank_conflict:", "dark_phase_conflict:")))
    return tuple(dict.fromkeys(hints))


"""Steps of an accepted plan (pure): derived on every read from the plan, its plantings, the crop data and the
confirmations; confirming a step, also back-dated (developer decision 100).

Kinds per set: ``buy`` (plants or seed, due by the day they are needed), ``sow`` (outside the slots before planting
out, or in the slot as the start), ``plant`` (the start in the slot with a bought or raised plant), ``support`` (a
trellis where the sources state one), ``care`` (one per care rule of the crop that holds for the variety; recurring at
its interval: own, sourced, else the labelled developer default of ``core/care_defaults.py``; a rule without an
interval is a one-off task whose text says when), ``harvest`` (the care rule ``harvest`` recurring from the first
harvest, else one harvest) and ``renew`` (a perennial at the end of its productive years). Per circuit of the plan's
slots (stage W2-D, developer decision 107): ``nutrient`` (prepare the nutrient solution, or check it when the circuit
already runs), due at the first start on that circuit and done with that start; its key is the one of the earliest set
on the circuit (``<wish id>/<set>/nutrient/<circuit id>``, ``.../nutrient/none-<entry id>`` for spots without a
circuit). The tank change interval is stated in the advice; the tank change reminder of module D delivers it.

The start step is the planting's start: confirming it confirms the start of every planting of the set
(``planting_plan.confirm_start``, back-dated; the later planned dates move with it, so the following steps move too).
Other steps are confirmed by an ``AssistantStepDone``; a recurring step is then due again one interval after it was
done. A date the data do not give stays ``None`` and is named.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo

from ..care_defaults import care_interval
from ..climate_check import OK, ClimateContext, ClimateVerdict, StartWindow, crop_needs, verdict
from ..crop_values import care_intervals
from ..errors import DomainError, NotFound, ValidationFailed
from ..model.assistant import AssistantPlan, AssistantStepDone, PlanItem, PlanSet
from ..model.crops import CareRule, Crop, CropVariety, PropagationMethod
from ..model.planting import Occupancy, Planting, PlantingStatus
from ..planting_plan import confirm_start, first_start
from ..repository import Repository
from ..status import Result
from .defaults import OWN_STOCK_METHODS
from .nutrient import CircuitNutrient, circuit_nutrients, plan_members
from .store import book_pending
from ..texts import note

__all__ = [
    "STEP_CANCELLED",
    "STEP_DONE",
    "STEP_DUE",
    "STEP_FINISHED",
    "STEP_OPEN",
    "STEP_WAITING",
    "PlanStep",
    "StepConfirmation",
    "confirm_step",
    "plan_nutrients",
    "plan_steps",
]

STEP_DONE = "done"  # confirmed (a one-off step, or a start that is confirmed)
STEP_DUE = "due"  # the date has come
STEP_OPEN = "open"  # the date lies ahead, or the step has no date
STEP_WAITING = "waiting"  # the slot is still held by a planting that has not ended
STEP_FINISHED = "finished"  # a recurring step after the end of its set
STEP_CANCELLED = "cancelled"  # the plantings of the set were cancelled

_BOUGHT = (PropagationMethod.FRIGO_PLANT, PropagationMethod.YOUNG_PLANT)


@dataclass(frozen=True, slots=True)
class PlanStep:
    """One step of a plan. ``key`` is stable (``<wish id>/<set>/<kind>[/<rule>]``); ``due`` ``None`` = date unknown."""

    key: str
    kind: str
    wish_id: str
    crop_id: str
    set_index: int
    due: date | None
    status: str
    done_at: datetime | None = None
    rule: str | None = None
    text: str = ""
    interval_days: float | None = None
    interval_origin: str | None = None
    planting_ids: tuple[str, ...] = ()
    detail: str = ""  # what to buy (propagation method), the start kind of a start step, prepare/check (nutrient)
    notes: tuple[str, ...] = ()
    entry_id: str | None = None  # a nutrient step: the greenhouse entry of its circuit
    circuit_id: str | None = None  # a nutrient step: its circuit (``None``: spots without a circuit)
    #: Stage W3-F2, a start step not yet done: the climate verdict of its planned date when it is not ok (a warning;
    #: the accepted plan's dates never move by themselves). ``None``: ok, or not checked (no climate data given).
    climate: ClimateVerdict | None = None


@dataclass(frozen=True, slots=True)
class StepConfirmation:
    """A confirmed step: when it was done and, for a start step, the plantings started."""

    step_key: str
    done_at: datetime
    planting_ids: tuple[str, ...] = ()


def _rules_for(crop: Crop, variety: CropVariety | None) -> tuple[list[CareRule], list[str]]:
    """The care rules that hold for the variety (a rule limited to growth forms only for those; unknown form: kept with
    a note). An own rule with the key of a registry rule replaces it (as in module F)."""
    by_key: dict[str, CareRule] = {}
    notes: list[str] = []
    form = variety.growth_form if variety is not None else None
    for rule in crop.care_rules:
        if rule.growth_forms:
            if form is None:
                notes.append(note(
                    "assistant.care_rule_holds_only_varieties",
                    key=rule.key,
                    forms=', '.join((str(f) for f in rule.growth_forms)),
                ))  # fmt: skip
            elif form not in rule.growth_forms:
                continue
        if rule.key in by_key and rule.source_id and not by_key[rule.key].source_id:
            continue  # the own rule stays
        by_key[rule.key] = rule
    return list(by_key.values()), notes


def _local(moment: datetime | None, zone: tzinfo) -> date | None:
    return moment.astimezone(zone).date() if moment is not None else None


def _status(due: date | None, today: date) -> str:
    return STEP_DUE if due is not None and due <= today else STEP_OPEN


def _set_steps(  # noqa: C901, PLR0912, PLR0913, PLR0915
    glob: Repository,
    entries: Mapping[str, Repository],
    plan: AssistantPlan,
    item: PlanItem,
    planned: PlanSet,
    done: dict[str, list[datetime]],
    today: date,
    zone: tzinfo,
    climate: ClimateContext | None = None,
) -> list[PlanStep]:
    crop = glob.get(Crop, item.crop_id)
    variety = None
    if item.variety_id:
        try:
            variety = glob.get(CropVariety, item.variety_id)
        except DomainError:
            variety = None
    prefix = f"{item.wish_id}/{planned.index}"
    plantings: list[Planting] = []
    notes: list[str] = []
    held = False
    for booking in planned.bookings:
        repo = entries.get(booking.entry_id)
        if repo is None:
            notes.append(note("assistant.entry_not_loaded", entry_id=booking.entry_id))
            continue
        if booking.planting_id is None:
            held = held or any(
                isinstance(o, Occupancy) and o.slot_id == booking.slot_id and o.end is None for o in repo.list(Occupancy)
            )
            continue
        try:
            found = repo.get(Planting, booking.planting_id)
        except NotFound:
            continue
        if isinstance(found, Planting):
            plantings.append(found)
    live = [p for p in plantings if p.status is not PlantingStatus.CANCELLED]
    if plantings and not live and not any(b.planting_id is None for b in planned.bookings):
        cancelled = PlanStep(f"{prefix}/start", "plant", item.wish_id, crop.id, planned.index, None, STEP_CANCELLED)
        return [cancelled]
    first = live[0] if live else None
    started = [p for p in live if p.status in (PlantingStatus.ACTIVE, PlantingStatus.ENDED)]
    actual_start = None
    if first is not None and started:
        repo = next(entries[b.entry_id] for b in planned.bookings if b.planting_id == first.id)
        actual_start = first_start(repo, first.id)
    start = actual_start or planned.start
    first_harvest = first.planned_first_harvest if first is not None else planned.first_harvest
    end = first.planned_end if first is not None else planned.end
    method = item.propagation
    steps: list[PlanStep] = []

    start_done = bool(live) and len(started) == len(live) and not any(b.planting_id is None for b in planned.bookings)

    def one_off(kind: str, key: str, due: date | None, *, implied: bool = False, **extra) -> PlanStep:
        """A one-off step; ``implied``: done with the confirmed start (what had to happen before it)."""
        marks = done.get(key, [])
        if marks or (implied and start_done):
            return PlanStep(key, kind, item.wish_id, crop.id, planned.index, due, STEP_DONE, max(marks) if marks else actual_start, **extra)
        return PlanStep(key, kind, item.wish_id, crop.id, planned.index, due, _status(due, today), **extra)

    if method is None or method not in OWN_STOCK_METHODS:
        what = method.value if method in _BOUGHT else PropagationMethod.SEED.value  # type: ignore[union-attr]
        needed = planned.sow if planned.sow is not None else planned.start
        extra_notes = () if method is not None else (note("assistant.registry_names_no_propagation_sowing_assumed"),)
        steps.append(one_off("buy", f"{prefix}/buy", _local(needed, zone), implied=True, detail=what, notes=extra_notes))
    if planned.sow is not None:
        steps.append(one_off("sow", f"{prefix}/sow", _local(planned.sow, zone), implied=True, detail="raising"))
    start_kind = "plant" if planned.start_event == "transplanting" else "sow"
    ids = tuple(p.id for p in live)
    if start_done:
        steps.append(PlanStep(
            f"{prefix}/start", start_kind, item.wish_id, crop.id, planned.index, _local(planned.start, zone), STEP_DONE,
            actual_start, planting_ids=ids, detail=planned.start_event or "", notes=tuple(notes),
        ))  # fmt: skip
    else:
        status = STEP_WAITING if held else _status(_local(planned.start, zone), today)
        if not planned.bookings:
            notes.append(note("assistant.no_slot_booked_this_set"))
        warning = None
        if climate is not None and planned.start is not None:
            warning = _climate_warning(glob, crop, variety, planned, start, first_harvest, climate, zone)  # type: ignore[arg-type]
        steps.append(PlanStep(
            f"{prefix}/start", start_kind, item.wish_id, crop.id, planned.index, _local(planned.start, zone), status,
            planting_ids=ids, detail=planned.start_event or "", notes=tuple(notes), climate=warning,
        ))  # fmt: skip
    if item.support:
        steps.append(one_off("support", f"{prefix}/support", _local(planned.start, zone)))
    # Care starts with the plants in their slot: planted out, or (sown in the slot) once they are planted out by plan;
    # a seedling sown in the slot without a planting-out date has no known start of care (named, never guessed).
    care_start = start
    if planned.start_event == "sowing":
        care_start = first.planned_transplanting if first is not None else None
    rules, rule_notes = _rules_for(crop, variety)  # type: ignore[arg-type]
    sourced = care_intervals(glob, crop, variety)  # type: ignore[arg-type]
    has_harvest = False
    for rule in rules:
        kind = "harvest" if rule.key == "harvest" else "care"
        has_harvest = has_harvest or kind == "harvest"
        registry = sourced.get(rule.key)
        interval, origin = care_interval(crop.id, rule, registry.value if registry is not None else None)
        key = f"{prefix}/{kind}/{rule.key}" if kind == "care" else f"{prefix}/harvest"
        reference = first_harvest if kind == "harvest" else care_start
        step_notes = tuple(n for n in rule_notes if n.startswith(f"care rule {rule.key} "))
        if interval is None:
            steps.append(one_off(kind, key, None, rule=rule.key, text=rule.text, interval_origin=origin, notes=step_notes))
            continue
        marks = done.get(key, [])
        if marks:
            due_at: datetime | None = max(marks) + timedelta(days=interval)
        elif reference is None:
            due_at = None
        else:
            due_at = reference if kind == "harvest" else reference + timedelta(days=interval)
        due = _local(due_at, zone)
        if due_at is None:
            step_notes = (*step_notes, note("assistant.first_harvest_unknown") if kind == "harvest" else (
                note("assistant.care_starts_when_established_no_date")
            ))
        status = STEP_FINISHED if due_at is not None and end is not None and due_at > end else _status(due, today)
        steps.append(PlanStep(
            key, kind, item.wish_id, crop.id, planned.index, due, status, max(marks) if marks else None, rule.key, rule.text,
            interval, origin, ids, notes=step_notes,
        ))  # fmt: skip
    if not has_harvest:
        due = _local(first_harvest, zone)
        steps.append(one_off("harvest", f"{prefix}/harvest", due, notes=() if due else (note("assistant.first_harvest_unknown"),)))
    if item.perennial and end is not None:
        steps.append(one_off("renew", f"{prefix}/renew", _local(end, zone), detail=method.value if method else ""))
    return steps


def _climate_warning(  # noqa: PLR0913
    glob: Repository,
    crop: Crop,
    variety: CropVariety | None,
    planned: PlanSet,
    start: datetime,
    first_harvest: datetime | None,
    climate: ClimateContext,
    zone: tzinfo,
) -> ClimateVerdict | None:
    """The climate verdict of a planned start that is not ok (``None`` when it is ok)."""
    day = start.astimezone(zone).date()
    days = round((first_harvest - start).total_seconds() / 86400) if first_harvest is not None else None
    entry = next((b.entry_id for b in planned.bookings), None)
    window = StartWindow(day, days, planned.start_event == "sowing")
    found = verdict(crop_needs(glob, crop, variety), window, climate, entry, day + timedelta(days=365))
    return None if found.status == OK else found


def _nutrients(
    glob: Repository, entries: Mapping[str, Repository], plan: AssistantPlan, now: datetime, zone: tzinfo
) -> tuple[CircuitNutrient, ...]:
    """The nutrient advice of the plan's circuits, with the existing plantings that stand there in the next 365 days."""
    own = {b.planting_id for i in plan.items for s in i.sets for b in s.bookings if b.planting_id}
    return circuit_nutrients(glob, entries, plan_members(plan), now, now + timedelta(days=365), own)


def plan_nutrients(
    glob: Repository, entries: Mapping[str, Repository], plan_id: str, now: datetime, tz: tzinfo | None = None
) -> Result[tuple[CircuitNutrient, ...]]:
    """The nutrient solution per circuit of an accepted plan (derived, see ``nutrient.py``)."""
    try:
        plan = glob.get(AssistantPlan, plan_id)
    except NotFound:
        return Result.unknown(note("assistant.plan_not_found", plan_id=plan_id))
    if not isinstance(plan, AssistantPlan):
        return Result.unknown(note("assistant.plan_not_found", plan_id=plan_id))
    return Result.estimated(
        _nutrients(glob, entries, plan, now, tz or UTC),
        [
            note("assistant.ph_ec_ranges_from_registry"),
            note("assistant.recipe_suggested_only_from_own"),
        ],
    )


def _nutrient_steps(
    plan: AssistantPlan,
    nutrients: tuple[CircuitNutrient, ...],
    steps: list[PlanStep],
    done: dict[str, list[datetime]],
    today: date,
) -> list[PlanStep]:
    """One step per circuit with booked slots: prepare (or check) the solution by the first start on that circuit.

    Done when confirmed, or with the first confirmed start on the circuit (what had to happen before it, like buying);
    waiting while every start there waits for its slot; cancelled with them.
    """
    order = {f"{i.wish_id}/{s.index}": (s.start or datetime.max.replace(tzinfo=UTC), i.wish_id, s.index) for i in plan.items for s in i.sets}
    starts = {s.key.rsplit("/", 1)[0]: s for s in steps if s.key.endswith("/start")}
    crops = {i.wish_id: i.crop_id for i in plan.items}
    out: list[PlanStep] = []
    for advice in nutrients:
        if advice.entry_id is None or not advice.sets:
            continue
        refs = sorted(advice.sets, key=lambda r: order.get(r, (datetime.max.replace(tzinfo=UTC), r, 0)))
        first = refs[0]
        wish_id, index = first.rsplit("/", 1)
        key = f"{first}/nutrient/{advice.circuit_id or 'none-' + advice.entry_id}"
        own = [starts[r] for r in refs if r in starts and starts[r].status != STEP_CANCELLED]
        detail = "check" if advice.running else "prepare"
        notes = (note("assistant.step_no_circuit"),) if advice.circuit_id is None else ()
        base = {"rule": None, "detail": detail, "notes": notes, "entry_id": advice.entry_id, "circuit_id": advice.circuit_id}
        dated = [s.due for s in own if s.due is not None]
        due = min(dated, default=None)
        started = [s for s in own if s.status == STEP_DONE]
        marks = done.get(key, [])
        if not own:
            status, at = STEP_CANCELLED, None
        elif marks or started:
            status = STEP_DONE
            at = max(marks) if marks else min((s.done_at for s in started if s.done_at is not None), default=None)
        elif all(s.status == STEP_WAITING for s in own):
            status, at = STEP_WAITING, None
        else:  # due by the first start that does not wait for its slot
            due = min((s.due for s in own if s.status != STEP_WAITING and s.due is not None), default=due)
            status, at = _status(due, today), None
        out.append(PlanStep(key, "nutrient", wish_id, crops.get(wish_id, ""), int(index), due, status, at, **base))
    return out


def plan_steps(  # noqa: PLR0913
    glob: Repository,
    entries: Mapping[str, Repository],
    plan_id: str,
    now: datetime,
    tz: tzinfo | None = None,
    climate: ClimateContext | None = None,
) -> Result[tuple[PlanStep, ...]]:
    """All steps of a plan, ordered by date (steps without a date last). Estimated (the dates follow crop data).

    ``climate`` (stage W3-F2): with it, a start step that is not done carries the climate verdict of its planned date
    when that is not ok (a warning; the dates never move by themselves). Without it nothing is checked.
    """
    try:
        plan = glob.get(AssistantPlan, plan_id)
    except NotFound:
        return Result.unknown(note("assistant.plan_not_found", plan_id=plan_id))
    if not isinstance(plan, AssistantPlan):
        return Result.unknown(note("assistant.plan_not_found", plan_id=plan_id))
    zone = tz or UTC
    today = now.astimezone(zone).date()
    done: dict[str, list[datetime]] = {}
    for record in glob.list(AssistantStepDone):
        if isinstance(record, AssistantStepDone) and record.plan_id == plan.id and record.done_at is not None:
            done.setdefault(record.step_key, []).append(record.done_at)
    steps: list[PlanStep] = []
    for item in plan.items:
        for planned in item.sets:
            steps.extend(_set_steps(glob, entries, plan, item, planned, done, today, zone, climate))
    steps.extend(_nutrient_steps(plan, _nutrients(glob, entries, plan, now, zone), steps, done, today))
    steps.sort(key=lambda s: (s.due is None, s.due or date.max, s.kind != "nutrient", s.key))
    return Result.estimated(
        tuple(steps),
        [
            note("assistant.dates_follow_planned_dates_plantings"),
            note("assistant.care_intervals_own_else_sourced"),
        ],
    )


def confirm_step(  # noqa: PLR0913
    glob: Repository,
    entries: Mapping[str, Repository],
    plan_id: str,
    step_key: str,
    now: datetime,
    at: datetime | None = None,
    tz: tzinfo | None = None,
) -> StepConfirmation:
    """Confirm a step as done, also back-dated (``at``, never in the future).

    A start step confirms the start of every planting of its set (``confirm_start``; ``at`` defaults to the planned
    start); a pending booking is created first when its slot is free (else ``assistant_slot_not_free``). Any other step
    is recorded as done at ``at`` (default: its date if it has come, else now). A one-off step that is done is refused
    (``assistant_step_done``), as are the steps of a cancelled set (``assistant_step_cancelled``). Runs on copies
    first, so a refusal changes nothing.
    """
    found = plan_steps(glob, entries, plan_id, now, tz)
    if found.value is None:
        raise NotFound("not_found", kind="AssistantPlan", id=plan_id)
    step = next((s for s in found.value if s.key == step_key), None)
    if step is None:
        raise NotFound("not_found", kind="PlanStep", id=step_key)
    if step.status == STEP_CANCELLED:
        raise ValidationFailed("assistant_step_cancelled", step=step_key)
    if at is not None and at > now:
        raise ValidationFailed("event_in_future", time=at.isoformat())
    if step.key.endswith("/start"):
        if step.status == STEP_DONE:
            raise ValidationFailed("assistant_step_done", step=step_key)
        book_pending(glob, entries, plan_id, (step.wish_id, step.set_index))
        plan = glob.get(AssistantPlan, plan_id)
        planned = next(s for i in plan.items if i.wish_id == step.wish_id for s in i.sets if s.index == step.set_index)  # type: ignore[attr-defined]
        if not planned.bookings or any(b.planting_id is None for b in planned.bookings):
            raise ValidationFailed("assistant_slot_not_free", step=step_key)
        targets = [
            (b.entry_id, b.planting_id) for b in planned.bookings
            if b.entry_id in entries and b.planting_id is not None
            and entries[b.entry_id].get(Planting, b.planting_id).status is PlantingStatus.PLANNED  # type: ignore[attr-defined]
        ]  # fmt: skip
        trial = {eid: Repository.from_document(entries[eid].to_document(), entries[eid].kinds) for eid in {e for e, _ in targets}}
        for eid, pid in targets:
            confirm_start(trial[eid], pid, now, at)
        starts = [confirm_start(entries[eid], pid, now, at).start for eid, pid in targets]
        return StepConfirmation(step.key, min(starts, default=at or now), tuple(pid for _, pid in targets))
    if step.status == STEP_DONE and step.interval_days is None:
        raise ValidationFailed("assistant_step_done", step=step_key)
    zone = tz or UTC
    if at is None:
        at = now
        if step.due is not None and step.due <= now.astimezone(zone).date():
            at = datetime.combine(step.due, datetime.min.time(), tzinfo=zone)
    glob.add(AssistantStepDone(name=step.key, plan_id=plan_id, step_key=step.key, done_at=at, recorded_at=now))
    return StepConfirmation(step.key, at)

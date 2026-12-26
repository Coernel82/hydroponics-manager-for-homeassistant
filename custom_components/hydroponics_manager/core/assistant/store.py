"""Accepting, archiving and completing a plan of the planting assistant (pure; writes to the given repositories).

``accept_plan`` stores the proposal as an ``AssistantPlan`` (global) and creates a *planned* planting per booked slot
with the rules of the service ``plant`` (planned dates from the crop and variety values, an open occupancy from the
start). Nothing starts by itself: when its start has passed a planting waits for confirmation (owner decision of
2026-10-26, stage D1), which the plan's start step does with back-dating (``steps.confirm_step``). A booking whose slot
is still held by a planting that ends by plan stays ``pending`` and is created by ``book_pending`` once the slot is free.
Each function first runs on copies, so a refusal (an overlap that appeared since the proposal) changes nothing.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from datetime import datetime

from ..crop_values import effective_crop
from ..errors import DomainError, NotFound, ValidationFailed
from ..model.assistant import AssistantPlan, PlanItem, PlanSet, SlotBooking
from ..model.crops import Crop, CropVariety, GrowingSystem, PropagationMethod
from ..model.planting import Occupancy, Planting, PlantingEvent, PlantingEventKind, PlantingStatus, YieldEstimate
from ..planting_plan import derive_planned_dates
from ..repository import Repository
from .planner import PlanProposal

__all__ = ["accept_plan", "active_plan", "archive_plan", "book_pending", "create_planned_planting"]


def active_plan(glob: Repository) -> AssistantPlan | None:
    """The active (accepted, not archived) plan of the household, if any."""
    return next((p for p in glob.list(AssistantPlan) if isinstance(p, AssistantPlan)), None)


def _copies(entries: Mapping[str, Repository]) -> dict[str, Repository]:
    return {eid: Repository.from_document(repo.to_document(), repo.kinds) for eid, repo in entries.items()}


def create_planned_planting(  # noqa: PLR0913
    repo: Repository,
    glob: Repository,
    crop_id: str,
    variety_id: str | None,
    slot_id: str,
    start: datetime,
    start_event: PlantingEventKind,
    plant_count: int | None,
    planned_end: datetime | None,
) -> Planting:
    """A planned planting in ``slot_id`` from ``start`` (like the service ``plant`` with a future start): planned dates
    from the crop and variety values, ``planned_end`` as the plan says (a perennial stays for its productive years, or
    open), an open occupancy from ``start``. Raises ``OccupancyOverlap`` when the slot is taken."""
    crop = glob.get(Crop, crop_id)
    variety = glob.get(CropVariety, variety_id) if variety_id else None
    dates, _ = derive_planned_dates(effective_crop(glob, crop, variety), start, start_event)  # type: ignore[arg-type]
    fields = dates.as_fields()
    fields["planned_end"] = planned_end
    planting = Planting(
        name=crop.name, crop_id=crop.id, variety=variety_id, plant_count=plant_count, status=PlantingStatus.PLANNED,
        start_event=start_event, **fields,
    )  # fmt: skip
    planting.validate()
    repo.add_occupancy(Occupancy(slot_id=slot_id, planting_id=planting.id, start=start))
    repo.add(planting)
    return planting


def _create_all(glob: Repository, entries: Mapping[str, Repository], proposal: PlanProposal) -> list[PlanItem]:
    items: list[PlanItem] = []
    for item in proposal.items:
        sets: list[PlanSet] = []
        for planned in item.sets:
            bookings: list[SlotBooking] = []
            for booking in planned.bookings:
                planting_id = None
                if not booking.pending:
                    repo = entries.get(booking.entry_id)
                    if repo is None:
                        raise ValidationFailed("assistant_entry_not_loaded", entry=booking.entry_id)
                    planting_id = create_planned_planting(
                        repo, glob, item.crop_id, item.variety.variety_id, booking.slot_id, planned.start,
                        PlantingEventKind(planned.start_event), booking.plant_count, planned.end,
                    ).id  # fmt: skip
                bookings.append(SlotBooking(entry_id=booking.entry_id, slot_id=booking.slot_id, plant_count=booking.plant_count, planting_id=planting_id))
            sets.append(
                PlanSet(
                    index=planned.index, start=planned.start, start_event=planned.start_event, sow=planned.sow,
                    first_harvest=planned.first_harvest, end=planned.end, plant_count=planned.plant_count, bookings=tuple(bookings),
                )  # fmt: skip
            )
        pps = item.plants_per_slot.value
        items.append(
            PlanItem(
                wish_id=item.wish_id, crop_id=item.crop_id, variety_id=item.variety.variety_id,
                growing_system=GrowingSystem(item.system.value) if item.system.value else None,
                propagation=PropagationMethod(item.propagation.value) if item.propagation.value else None,
                plants_per_slot=float(pps) if isinstance(pps, int | float) else None, perennial=item.perennial,
                support=bool(item.support), sets=tuple(sets),
            )  # fmt: skip
        )
    return items


def accept_plan(glob: Repository, entries: Mapping[str, Repository], proposal: PlanProposal, now: datetime) -> AssistantPlan:
    """Store the proposal as the household's plan and create its planned plantings (see the module docstring).

    Refused while another plan is active (``assistant_plan_active``: archive it first, which cancels its plantings that
    have not started). An entry of a booking that is not loaded is refused (``assistant_entry_not_loaded``); an overlap that
    appeared since the proposal raises ``OccupancyOverlap``. Nothing is changed on a refusal.
    """
    current = active_plan(glob)
    if current is not None:
        raise ValidationFailed("assistant_plan_active", plan=current.name or current.id)
    _create_all(glob, _copies(entries), proposal)  # trial run: raises before anything real changes
    items = _create_all(glob, entries, proposal)
    plan = AssistantPlan(
        name=f"Plan {proposal.start.isoformat()}", accepted_at=now, start=proposal.start,
        registry_version=proposal.registry_version, items=tuple(items),
    )  # fmt: skip
    glob.add(plan)
    return plan


def _cancel(repo: Repository, planting: Planting) -> None:
    """Cancel a planting that has not started (like the service ``cancel_planting``): archived with its occupancies,
    events and estimates, status cancelled; nothing is deleted."""
    for record in (*repo.list(Occupancy), *repo.list(PlantingEvent), *repo.list(YieldEstimate)):
        if getattr(record, "planting_id", None) == planting.id:
            repo.update(dataclasses.replace(record, archived=True))
    repo.update(dataclasses.replace(planting, status=PlantingStatus.CANCELLED, archived=True))


def archive_plan(glob: Repository, entries: Mapping[str, Repository], plan_id: str) -> list[str]:
    """Archive a plan (never deleted) and cancel its plantings that still wait for their start (status planned).

    Plantings whose start was confirmed stay: they are real now. Returns the ids of the cancelled plantings; plantings
    in entries that are not loaded are left as they are (the caller names them).
    """
    plan = glob.get(AssistantPlan, plan_id)
    cancelled: list[str] = []
    for item in plan.items:  # type: ignore[attr-defined]
        for planned in item.sets:
            for booking in planned.bookings:
                repo = entries.get(booking.entry_id)
                if repo is None or booking.planting_id is None:
                    continue
                try:
                    planting = repo.get(Planting, booking.planting_id)
                except NotFound:
                    continue
                if isinstance(planting, Planting) and not planting.archived and planting.status is PlantingStatus.PLANNED:
                    _cancel(repo, planting)
                    cancelled.append(planting.id)
    glob.archive(AssistantPlan, plan_id)
    return cancelled


def _slot_free_from(repo: Repository, slot_id: str) -> datetime | None | bool:
    """When a slot is free from: ``False`` while an open occupancy holds it, else the end of its last occupancy
    (``None`` = never booked)."""
    ends: list[datetime] = []
    for occ in repo.list(Occupancy):
        if not isinstance(occ, Occupancy) or occ.slot_id != slot_id:
            continue
        if occ.end is None:
            return False
        ends.append(occ.end)
    return max(ends, default=None)


def book_pending(
    glob: Repository, entries: Mapping[str, Repository], plan_id: str, only_set: tuple[str, int] | None = None
) -> list[str]:
    """Create the plantings of pending bookings whose slot is free now (its earlier planting has ended).

    The planting starts at the planned start of its set, or when the slot became free if that is later (the planned
    dates follow from that start; a perennial's planned end moves with it). ``only_set`` = (wish id, set index) limits
    it to one set. Returns the new planting ids; a slot still held stays pending.
    """
    plan = glob.get(AssistantPlan, plan_id)
    if not isinstance(plan, AssistantPlan) or plan.archived:
        raise NotFound("not_found", kind="AssistantPlan", id=plan_id)
    created: list[str] = []
    items: list[PlanItem] = []
    for item in plan.items:
        sets: list[PlanSet] = []
        for planned in item.sets:
            if only_set is not None and (item.wish_id, planned.index) != only_set:
                sets.append(planned)
                continue
            bookings: list[SlotBooking] = []
            for booking in planned.bookings:
                repo = entries.get(booking.entry_id)
                free = _slot_free_from(repo, booking.slot_id) if repo is not None and booking.planting_id is None else False
                if free is False or planned.start is None or planned.start_event is None:
                    bookings.append(booking)
                    continue
                start = max(planned.start, free) if isinstance(free, datetime) else planned.start
                end = planned.end + (start - planned.start) if planned.end is not None else None
                try:
                    planting = create_planned_planting(
                        repo, glob, item.crop_id, item.variety_id, booking.slot_id, start,  # type: ignore[arg-type]
                        PlantingEventKind(planned.start_event), booking.plant_count, end,
                    )  # fmt: skip
                except DomainError:
                    bookings.append(booking)
                    continue
                created.append(planting.id)
                bookings.append(dataclasses.replace(booking, planting_id=planting.id))
            sets.append(dataclasses.replace(planned, bookings=tuple(bookings)))
        items.append(dataclasses.replace(item, sets=tuple(sets)))
    if created:
        glob.update(dataclasses.replace(plan, items=tuple(items)))
    return created

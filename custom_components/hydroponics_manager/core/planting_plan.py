"""Planting lifecycle (pure, no Home Assistant): planned dates from crop data, confirmation of the start, cancelling.

- **Planned dates** come from the effective crop values of the planting's crop and variety (own value first, else the
  registry; ``core/crop_values.py``). What the start means is stated by the planting (``Planting.start_event``):

  - ``SOWING`` (sown in the slot): planned sowing = start; planned transplanting = start + the propagation phases;
    first harvest = start + days from sowing to harvest begin (``harvest_begin_day``, else ``first_harvest_day``, else
    propagation + transplant-to-harvest); end = start + ``total_growth_days``, else first harvest + harvest duration.
  - Direct sowing (``SOWING`` with ``Planting.direct_sowing``): like a sowing, but sown in the final slot, so no
    transplanting is planned (developer decision 16).
  - ``TRANSPLANTING`` (a young plant is planted out): planned transplanting = start; no planned sowing (it happened
    elsewhere and is not a task of this slot); first harvest = start + the transplant-to-harvest phase, else start +
    (harvest begin - propagation); end = start + (total growth - propagation), else first harvest + harvest duration.

  A date whose input is missing stays ``None`` (unknown); nothing is guessed.
- **Confirmation of the start (owner decision 2026-10-26):** a planting with a start in the future is stored as
  ``PLANNED``. When its start has passed it is *waiting for confirmation* (``awaiting_confirmation``); nothing flips it
  automatically. ``confirm_start`` records the start the user confirms, also back-dated: the actual start event at that
  time, the first occupancy from that time, status ``ACTIVE``. Example: planned for 1 May, confirmed on 5 May with the
  default date -> started on 1 May.
- **Migration** (``revert_auto_started``): version 0.1.34 flipped such plantings itself and wrote the start event with
  the note ``AUTO_START_NOTE``. A planting whose only actual event is that automatic start (no harvest) goes back to
  waiting for confirmation; the automatic event is archived, never deleted.
- **Actual events** are written only for times that have passed (``time <= now``); a future time is a plan and lives in
  the ``planned_*`` fields of the planting.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import datetime, timedelta

from .crop_values import EffectiveCrop
from .errors import DomainError, ValidationFailed
from .model.common import EventOrigin
from .model.crops import Crop, RegistryValue, TimeReference
from .model.planting import Harvest, Occupancy, Planting, PlantingEvent, PlantingEventKind, PlantingStatus, YieldEstimate
from .repository import Repository
from .texts import note

__all__ = [
    "AUTO_START_NOTE",
    "DIRECT_SOWING",
    "PLANNED_FIELDS",
    "START_EVENTS",
    "START_KINDS",
    "Confirmation",
    "PlannedDates",
    "awaiting_confirmation",
    "cancel_refused",
    "confirm_start",
    "derive_planned_dates",
    "effective_status",
    "estimate_total_yield",
    "first_start",
    "has_actual_event",
    "parse_start_kind",
    "propagation_days",
    "revert_auto_started",
    "start_kind",
    "start_step",
    "to_harvest_days",
    "yield_registry_version",
]

#: What the start of a planting in its first slot can be (as an event).
START_EVENTS = (PlantingEventKind.SOWING, PlantingEventKind.TRANSPLANTING)
#: The start kind of direct sowing (service input and display): a sowing in the final slot, stored as ``SOWING`` with
#: ``Planting.direct_sowing`` (no new enum value, so older versions still read the data).
DIRECT_SOWING = "direct_sowing"
#: Start kinds a service accepts, in display order.
START_KINDS = (PlantingEventKind.SOWING.value, DIRECT_SOWING, PlantingEventKind.TRANSPLANTING.value)
#: Planned date fields of a planting, in lifecycle order.
PLANNED_FIELDS = ("planned_sowing", "planned_transplanting", "planned_first_harvest", "planned_end")
#: Note of an actual start event that version 0.1.34 wrote itself when the planned start was reached (not entered by
#: the user). Kept so that ``revert_auto_started`` recognises those events.
AUTO_START_NOTE = "recorded when the planned start was reached"


def start_kind(planting: Planting) -> str | None:
    """The start kind of a planting for display and service answers: ``sowing``, ``direct_sowing``, ``transplanting``."""
    if planting.start_event is None:
        return None
    if planting.start_event is PlantingEventKind.SOWING and planting.direct_sowing:
        return DIRECT_SOWING
    return planting.start_event.value


def parse_start_kind(value: str | None) -> tuple[PlantingEventKind | None, bool]:
    """Service input -> (start event, direct sowing)."""
    if value is None:
        return None, False
    if value == DIRECT_SOWING:
        return PlantingEventKind.SOWING, True
    return PlantingEventKind(value), False


def start_step(planting: Planting) -> str | None:
    """The planned-date field of the start itself (``planned_sowing`` or ``planned_transplanting``); ``None`` if unknown."""
    if planting.start_event is PlantingEventKind.SOWING:
        return "planned_sowing"
    if planting.start_event is PlantingEventKind.TRANSPLANTING:
        return "planned_transplanting"
    return None


@dataclass(frozen=True, slots=True)
class PlannedDates:
    """Planned dates of a planting; ``None`` = unknown or not applicable."""

    sowing: datetime | None = None
    transplanting: datetime | None = None
    first_harvest: datetime | None = None
    end: datetime | None = None

    def as_fields(self) -> dict[str, datetime | None]:
        """The dates keyed by the planting field names (``planned_sowing`` ...)."""
        return dict(zip(PLANNED_FIELDS, (self.sowing, self.transplanting, self.first_harvest, self.end), strict=True))


def propagation_days(crop: Crop) -> float | None:
    """Days from sowing to transplanting: the leading phases before the first phase counted from transplanting.

    ``None`` when the crop has no phase counted from transplanting (the end of propagation is not defined) or a leading
    phase has no duration.

    Stage PR: the user's own propagation duration (``Crop.user_propagation_days``) wins; it counts from sowing, so a
    duration counted from germination gives ``None`` (the days between sowing and germination are not known).
    """
    if crop.user_propagation_days is not None:
        return float(crop.user_propagation_days) if crop.user_propagation_reference in (None, TimeReference.SOWING) else None
    boundary = next((i for i, p in enumerate(crop.phases) if p.time_reference is TimeReference.TRANSPLANTING), None)
    if boundary is None or boundary == 0:
        return None
    durations = [p.duration_days for p in crop.phases[:boundary]]
    if any(d is None for d in durations):
        return None
    return float(sum(durations))  # type: ignore[arg-type]


def to_harvest_days(crop: Crop) -> float | None:
    """Days from transplanting to the first harvest: only the registry phase "Growing to first harvest" states this.

    Own phases counted from transplanting do not say that they end at the first harvest, so they are not used.
    """
    phase = next((p for p in crop.phases if p.id.endswith("#to_harvest") and p.time_reference is TimeReference.TRANSPLANTING), None)
    return phase.duration_days if phase is not None else None


def _days(start: datetime, days: float) -> datetime:
    return start + timedelta(days=days)


def derive_planned_dates(
    effective: EffectiveCrop, start: datetime, start_event: PlantingEventKind | None, *, direct_sowing: bool = False
) -> tuple[PlannedDates, list[str]]:
    """Planned dates of a planting that starts at ``start`` as ``start_event`` (see the module docstring).

    Returns the dates and the assumptions (with the registry origin of every crop value used). Without a start event
    nothing is derived. ``direct_sowing`` (with a sowing): no transplanting is planned.
    """
    crop = effective.crop
    if start_event not in START_EVENTS:
        return PlannedDates(), ["the start of the planting is not stated as sowing or transplanting: no dates derived"]
    notes: list[str] = []
    used: list[str] = []
    prop = propagation_days(crop)
    to_harvest = to_harvest_days(crop)
    if prop is not None or to_harvest is not None:
        used.append("phases")
    begin = crop.harvest_begin_day if crop.harvest_begin_day is not None else crop.first_harvest_day
    sowing = transplanting = first = end = None
    if start_event is PlantingEventKind.SOWING:
        sowing = start
        if direct_sowing:
            notes.append(note("misc.direct_sowing_final_slot_no"))
        elif prop is not None:
            transplanting = _days(start, prop)
            notes.append(note("misc.planned_transplanting_sowing_propagation"))
        if begin is not None:
            first = _days(start, begin)
            used.append("harvest_begin_day")
            notes.append(note("misc.planned_first_harvest_sowing_days"))
        elif prop is not None and to_harvest is not None:
            first = _days(start, prop + to_harvest)
            notes.append(note("misc.planned_first_harvest_sowing_propagation"))
        if crop.total_growth_days is not None:
            end = _days(start, crop.total_growth_days)
            used.append("total_growth_days")
            notes.append(note("misc.planned_end_sowing_total_growth"))
    else:
        transplanting = start
        if to_harvest is not None:
            first = _days(start, to_harvest)
            notes.append(note("misc.planned_first_harvest_transplanting_tran"))
        elif begin is not None and prop is not None and begin > prop:
            first = _days(start, begin - prop)
            used.append("harvest_begin_day")
            notes.append(note("misc.planned_first_harvest_transplanting_days"))
        if crop.total_growth_days is not None and prop is not None and crop.total_growth_days > prop:
            end = _days(start, crop.total_growth_days - prop)
            used.append("total_growth_days")
            notes.append(note("misc.planned_end_transplanting_total_growth"))
    if end is None and first is not None and crop.harvest_duration_days is not None:
        end = _days(first, crop.harvest_duration_days)
        used.append("harvest_duration_days")
        notes.append(note("misc.planned_end_planned_first_harvest"))
    missing = [
        name
        for name, value in (("first harvest", first), ("end", end))
        if value is None
    ]
    if missing:
        notes.append(note("misc.crop_data_missing_planned_left", missing=' and '.join(missing)))
    if effective.variety_id is None:
        notes.append(note("misc.no_variety_given_crop_values"))
    return PlannedDates(sowing, transplanting, first, end), [*notes, *effective.assumptions(*dict.fromkeys(used))]


def estimate_total_yield(effective: EffectiveCrop, planting: Planting) -> tuple[float | None, list[str]]:
    """Estimated total yield of a planting in kg: expected yield per plant of the crop times the plant count.

    ``None`` with the reason when the crop has no expected yield or the planting no plant count (never 1 by default).
    """
    per_plant = effective.crop.expected_yield_per_plant
    if per_plant is None:
        return None, [note("planning.crop_has_no_expected_yield_per_plant", crop_id=effective.crop.id)]
    if not planting.plant_count:
        return None, [note("planning.yield_planting_has_no_plant_count", planting_id=planting.id)]
    return per_plant * planting.plant_count, [
        note("planning.estimate_expected_yield_times_plant_count"),
        *effective.assumptions("expected_yield_per_plant"),
    ]


def yield_registry_version(glob: Repository, effective: EffectiveCrop) -> str | None:
    """Registry version of the expected yield when it came from the registry; ``None`` for an own value."""
    origins = effective.from_registry("expected_yield_per_plant")
    for value_id in origins[0].registry_value_ids if origins else ():
        try:
            value = glob.get(RegistryValue, value_id)
        except DomainError:
            continue
        if isinstance(value, RegistryValue) and value.registry_version:
            return value.registry_version
    return None


def first_start(repo: Repository, planting_id: str) -> datetime | None:
    """Start of the first (not archived) occupancy of a planting; ``None`` without one."""
    starts = [
        o.start
        for o in repo.list(Occupancy)
        if isinstance(o, Occupancy) and o.planting_id == planting_id and o.start is not None
    ]
    return min(starts, default=None)


def effective_status(planting: Planting, start: datetime | None, now: datetime) -> PlantingStatus:  # noqa: ARG001
    """The status at ``now``: the stored one. A planned planting stays planned until its start is confirmed.

    ``start`` and ``now`` are kept in the signature for the callers; whether a planned planting waits for its
    confirmation says ``awaiting_confirmation``.
    """
    return planting.status


def awaiting_confirmation(planting: Planting, start: datetime | None, now: datetime) -> bool:
    """True for a planned planting whose (first) start has passed: it waits for the user to confirm the start."""
    return planting.status is PlantingStatus.PLANNED and not planting.archived and start is not None and start <= now


def has_actual_event(repo: Repository, planting_id: str, kind: PlantingEventKind, time: datetime) -> bool:
    """True if an actual event of ``kind`` at ``time`` is stored for the planting."""
    return any(
        isinstance(e, PlantingEvent) and e.planting_id == planting_id and e.kind is kind
        and e.origin is EventOrigin.ACTUAL and e.time == time
        for e in repo.list(PlantingEvent)
    )  # fmt: skip


@dataclass(frozen=True, slots=True)
class Confirmation:
    """A confirmed start: when it happened, how far the planned dates after it moved (days) and which moved."""

    planting_id: str
    start: datetime
    shift_days: float
    shifted: tuple[str, ...]


def confirm_start(
    repo: Repository,
    planting_id: str,
    now: datetime,
    at: datetime | None = None,
    start_event: PlantingEventKind | None = None,
    *,
    direct_sowing: bool | None = None,
) -> Confirmation:
    """Confirm the start of a planned planting, also back-dated (owner decision 2026-10-26).

    ``at`` is when the start happened; by default the planned start (the start of the first occupancy). It must not lie
    in the future. The first occupancy then starts at ``at`` (the slot is booked from the real start; an earlier start
    is checked for overlaps), the actual start event is written at ``at`` and the planting becomes ``ACTIVE``. The planned
    dates after the planned start move by the same difference (the plan follows the real start); the planned date of
    the start step itself stays as it was planned. A planting of an older version without a stated start needs
    ``start_event``. Raises ``ValidationFailed`` with a translation key; nothing changes then.
    """
    planting = repo.get(Planting, planting_id)
    if not isinstance(planting, Planting) or planting.archived or planting.status is not PlantingStatus.PLANNED:
        raise ValidationFailed("planting_not_planned", planting=planting.name or planting.id)
    occupancies = sorted(
        (o for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.planting_id == planting.id and o.start is not None),
        key=lambda o: o.start,  # type: ignore[arg-type,return-value]
    )
    if not occupancies:
        raise ValidationFailed("no_open_occupancy", planting_id=planting.id)
    first = occupancies[0]
    planned_start: datetime = first.start  # type: ignore[assignment]
    when = at or planned_start
    if when > now:
        raise ValidationFailed("event_in_future", time=when.isoformat())
    kind = planting.start_event or start_event
    if kind not in START_EVENTS:
        raise ValidationFailed("start_event_required", planting=planting.name or planting.id)
    direct = planting.direct_sowing if direct_sowing is None else direct_sowing
    if when != planned_start:
        # A start at or after the end of a closed first stay is refused by the validation of the occupancy; an earlier
        # start that meets the previous planting of the slot raises OccupancyOverlap. Nothing is stored before both pass.
        repo.update(dataclasses.replace(first, start=when))
    shift = when - planned_start
    step = start_step(dataclasses.replace(planting, start_event=kind))
    changes: dict[str, object] = {"status": PlantingStatus.ACTIVE, "start_event": kind, "direct_sowing": bool(direct and kind is PlantingEventKind.SOWING)}
    shifted: list[str] = []
    if shift:
        for name in PLANNED_FIELDS:
            value = getattr(planting, name)
            if name != step and value is not None and value > planned_start:
                changes[name] = value + shift
                shifted.append(name)
    repo.update(dataclasses.replace(planting, **changes))
    if not has_actual_event(repo, planting.id, kind, when):  # type: ignore[arg-type]
        repo.add(PlantingEvent(planting_id=planting.id, kind=kind, time=when, origin=EventOrigin.ACTUAL))  # type: ignore[arg-type]
    return Confirmation(planting.id, when, shift.total_seconds() / 86400, tuple(shifted))


def revert_auto_started(repo: Repository) -> list[str]:
    """Migration of stage D1: plantings that 0.1.34 flipped to active by itself wait for confirmation again.

    A planting qualifies when it is active and its only actual event is the start event with the note
    ``AUTO_START_NOTE`` and it has no harvest and no yield estimate: the user did nothing that shows the start. It goes back
    to ``PLANNED`` (so it waits for confirmation) and the automatic event is archived (never deleted). Anything else (a
    phase change, a move, a harvest) shows that the planting started: it stays as it is. Idempotent; returns the ids.
    """
    events: dict[str, list[PlantingEvent]] = {}
    for event in repo.list(PlantingEvent):
        if isinstance(event, PlantingEvent) and event.origin is EventOrigin.ACTUAL:
            events.setdefault(event.planting_id, []).append(event)
    used = {h.planting_id for h in repo.list(Harvest) if isinstance(h, Harvest)}
    used |= {e.planting_id for e in repo.list(YieldEstimate) if isinstance(e, YieldEstimate)}
    reverted: list[str] = []
    for planting in repo.list(Planting):
        if not isinstance(planting, Planting) or planting.status is not PlantingStatus.ACTIVE or planting.id in used:
            continue
        own = events.get(planting.id, [])
        if len(own) != 1 or own[0].note != AUTO_START_NOTE:
            continue
        repo.update(dataclasses.replace(own[0], archived=True))
        repo.update(dataclasses.replace(planting, status=PlantingStatus.PLANNED))
        reverted.append(planting.id)
    return reverted


def cancel_refused(repo: Repository, planting: Planting) -> bool:
    """True when a planting cannot be cancelled (developer decision 13).

    A planting can be cancelled, also after its start, as long as it has no harvest and no actual event besides its
    start event (a phase change, a move or an end show that it was grown); an ended or cancelled planting cannot.
    """
    if planting.status in (PlantingStatus.ENDED, PlantingStatus.CANCELLED) or planting.archived:
        return True
    if any(isinstance(h, Harvest) and h.planting_id == planting.id for h in repo.list(Harvest)):
        return True
    actual = [
        e for e in repo.list(PlantingEvent)
        if isinstance(e, PlantingEvent) and e.planting_id == planting.id and e.origin is EventOrigin.ACTUAL
    ]  # fmt: skip
    starts = [e for e in actual if planting.start_event is not None and e.kind is planting.start_event]
    return len(actual) > 1 or (len(actual) == 1 and not starts)

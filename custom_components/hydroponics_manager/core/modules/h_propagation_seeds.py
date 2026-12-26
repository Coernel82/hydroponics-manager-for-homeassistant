"""Module H "Anzucht und Saatgut" (propagation and seed stock), spec section 5 H.

Stage: V2. Core filled (session 9), read-only: ``plan_propagation`` (propagation phases of a planting from the crop's
phases), ``advise_seed_lot`` (age since purchase or last germination test against a threshold the caller supplies) and
``remaining_seed`` (seed count minus the plants of matching plantings). Propagation is a planting in a propagation
spot, not an own object. Nothing is written.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from ..crop_values import effective_crop
from ..errors import DomainError
from ..model.common import EventOrigin
from ..model.crops import Crop, PhaseArrangement, PhaseKind, TimeReference
from ..model.planting import (
    Planting,
    PlantingEvent,
    PlantingEventKind,
    PlantingStatus,
    SeedLot,
    SeedQuantityUnit,
)
from ..status import Result
from .base import FunctionModule, ModuleInfo, Stage
from ..texts import note

_DAYS_PER_YEAR = 365.25


@dataclass(frozen=True, slots=True)
class PropagationSchedule:
    """Phases of a propagation planting with their durations."""

    planting_id: str
    phase_ids: tuple[str, ...]
    phase_days: tuple[float, ...]
    ready_at: datetime


@dataclass(frozen=True, slots=True)
class SeedAdvice:
    """Advice for a seed lot (e.g. germination test for old seed)."""

    seed_lot_id: str
    #: True/False against the supplied threshold; None = no threshold was supplied, so not judged.
    germination_test_advised: bool | None
    age_years: float


class PropagationSeedsModule(FunctionModule):
    """Propagation phases and seed stock, computed from stored data."""

    info = ModuleInfo(
        code="H",
        key="propagation_seeds",
        stage=Stage.V2,
        operations=("plan_propagation", "advise_seed_lot", "remaining_seed"),
    )

    def _get[T](self, cls: type[T], record_id: str, *, global_store: bool = False) -> T | None:
        repo = self.context.global_repository if global_store else self.context.repository
        if repo is None:
            return None
        try:
            record = repo.get(cls, record_id)  # type: ignore[arg-type]
        except DomainError:
            return None
        return None if record.archived else record  # type: ignore[return-value]

    def _germination_time(self, planting: Planting) -> tuple[datetime | None, bool]:
        """Time of the germination event (actual preferred over planned, latest first) and whether it is planned."""
        repo = self.context.repository
        events = [
            e
            for e in (repo.list(PlantingEvent) if repo is not None else [])
            if isinstance(e, PlantingEvent)
            and e.planting_id == planting.id
            and e.kind is PlantingEventKind.GERMINATION
            and e.time is not None
        ]
        for origin in (EventOrigin.ACTUAL, EventOrigin.PLANNED):
            matching = [e.time for e in events if e.origin is origin]
            if matching:
                return max(matching), origin is EventOrigin.PLANNED  # type: ignore[type-var]
        return None, False

    def plan_propagation(self, planting_id: str, start: datetime) -> Result[PropagationSchedule]:
        """Propagation phases of a planting with the duration per phase and the date it is ready to transplant.

        ``start`` is the sowing time. Propagation phases are the leading single, sequential phases of the crop up to
        the first phase counted from transplanting. A phase begins when the previous one ends, but not before its
        reference event (sowing, or the germination event of the planting); it ends after its duration. The ready
        date is the end of the last propagation phase. A crop without a phase counted from transplanting does not
        say where propagation ends, an open duration or a missing germination event leaves the date unknown.
        """
        if start.tzinfo is None:
            return Result.unknown(note("planning.start_must_timezone_aware"))
        planting = self._get(Planting, planting_id)
        if planting is None:
            return Result.unknown(note("reminders.planting_not_found", planting_id=planting_id))
        crop = self._get(Crop, planting.crop_id, global_store=True)
        if crop is None or self.context.global_repository is None:
            return Result.unknown(note("assistant.crop_not_found", crop_id=planting.crop_id))
        effective = effective_crop(self.context.global_repository, crop)  # own phases, else registry durations
        phases = effective.crop.phases
        boundary = next((i for i, p in enumerate(phases) if p.time_reference is TimeReference.TRANSPLANTING), None)
        if boundary is None:
            return Result.unknown(
                note("planning.crop_has_no_phase_counted", crop_id=planting.crop_id)
            )
        assumptions = [
            note("planning.propagation_phases_leading_phases_crop"),
            note("planning.phase_begins_when_previous_one"),
            note("planning.not_checked_that_planting_stands"),
            *effective.assumptions("phases"),
        ]
        cursor = start
        ids: list[str] = []
        days: list[float] = []
        for phase in phases[:boundary]:
            if phase.kind is not PhaseKind.SINGLE or phase.arrangement is not PhaseArrangement.SEQUENTIAL:
                assumptions.append(note(
                    "planning.phase_recurring_or_parallel_left",
                    phase_id=phase.id,
                ))
                continue
            if phase.duration_days is None:
                return Result.unknown(note(
                    "planning.propagation_phase_has_open_duration",
                    phase_id=phase.id,
                ))
            if phase.time_reference is TimeReference.GERMINATION:
                germination, planned = self._germination_time(planting)
                if germination is None:
                    return Result.unknown(
                        note("planning.phase_counts_from_germination_but", phase_id=phase.id)
                    )
                if planned:
                    assumptions.append(note("planning.germination_time_planned_one"))
                cursor = max(cursor, germination)
            cursor += timedelta(days=phase.duration_days)
            ids.append(phase.id)
            days.append(phase.duration_days)
        if not ids:
            return Result.unknown(note(
                "planning.crop_has_no_propagation_phase",
                crop_id=planting.crop_id,
            ))
        return Result.estimated(PropagationSchedule(planting.id, tuple(ids), tuple(days), cursor), assumptions)

    def advise_seed_lot(
        self, seed_lot_id: str, now: datetime, old_after_years: float | None = None
    ) -> Result[SeedAdvice]:
        """Age of a seed lot and whether a germination test is advised.

        The age counts from the purchase date. No threshold for "old" exists in the model or the registry, so a
        test is only judged when the caller supplies ``old_after_years``; then it is advised when that many years
        have passed since the later of purchase and the last germination test. Without a threshold the advice is
        ``None`` (not judged), never a guessed value.
        """
        lot = self._get(SeedLot, seed_lot_id, global_store=True)
        if lot is None:
            return Result.unknown(note("planning.seed_lot_not_found", seed_lot_id=seed_lot_id))
        purchased: date | None = lot.purchased_on  # type: ignore[attr-defined]
        if purchased is None:
            return Result.unknown(note("planning.seed_lot_has_no_purchase", seed_lot_id=seed_lot_id))
        if old_after_years is not None and old_after_years <= 0:
            return Result.unknown(note("planning.old_after_years_must_positive"))
        today = now.date()
        if purchased > today:
            return Result.contradictory(note(
                "planning.purchase_date_seed_lot_lies",
                purchased=purchased,
                seed_lot_id=seed_lot_id,
            ))
        age_years = (today - purchased).days / _DAYS_PER_YEAR
        if old_after_years is None:
            return Result.estimated(
                SeedAdvice(lot.id, None, age_years),  # type: ignore[attr-defined]
                [note("planning.no_age_threshold_old_seed")],
            )
        tested: date | None = lot.germination_test_on  # type: ignore[attr-defined]
        reference = max(purchased, tested) if tested is not None and tested <= today else purchased
        since_years = (today - reference).days / _DAYS_PER_YEAR
        return Result.estimated(
            SeedAdvice(lot.id, since_years >= old_after_years, age_years),  # type: ignore[attr-defined]
            [
                note("planning.threshold_old_seed_was_supplied"),
                note("planning.time_counts_from_later_purchase"),
            ],
        )

    def remaining_seed(self, seed_lot_id: str) -> Result[float]:
        """Seeds left in a lot: its quantity minus the plants of the plantings sown from it.

        No record links a planting to a seed lot, so a planting is attributed by crop and variety. Only lots counted
        in seeds work (a weight does not say how many seeds are gone). The result is unknown when another lot of the
        same crop and variety exists (the plantings cannot be split) or a matching planting has no plant count.
        One seed per plant is assumed. Plantings of this entry with an actual sowing event on or after the purchase
        date count; planned and cancelled ones do not. A lot used beyond its quantity is contradictory.
        """
        lot = self._get(SeedLot, seed_lot_id, global_store=True)
        if lot is None:
            return Result.unknown(note("planning.seed_lot_not_found", seed_lot_id=seed_lot_id))
        quantity: float | None = lot.quantity  # type: ignore[attr-defined]
        if quantity is None or lot.quantity_unit is None:  # type: ignore[attr-defined]
            return Result.unknown(note("planning.seed_lot_has_no_quantity", seed_lot_id=seed_lot_id))
        if lot.quantity_unit is not SeedQuantityUnit.SEEDS:  # type: ignore[attr-defined]
            return Result.unknown(note(
                "planning.seed_lot_counted_not_seeds",
                seed_lot_id=seed_lot_id,
                quantity_unit=lot.quantity_unit,
            ))  # type: ignore[attr-defined]
        glob, repo = self.context.global_repository, self.context.repository
        crop_id, variety = lot.crop_id, lot.variety  # type: ignore[attr-defined]
        others = [
            other.id
            for other in (glob.list(SeedLot) if glob is not None else [])
            if isinstance(other, SeedLot)
            and other.id != lot.id  # type: ignore[attr-defined]
            and other.crop_id == crop_id
            and other.variety == variety
        ]
        if others:
            return Result.unknown(
                note("planning.other_seed_lots_same_crop", others=', '.join(others))
            )
        events = [e for e in (repo.list(PlantingEvent) if repo is not None else []) if isinstance(e, PlantingEvent)]
        purchased: date | None = lot.purchased_on  # type: ignore[attr-defined]
        used = 0
        for planting in repo.list(Planting) if repo is not None else []:
            if not isinstance(planting, Planting):
                continue
            if planting.crop_id != crop_id or planting.variety != variety or planting.status is PlantingStatus.CANCELLED:
                continue
            sowings = [
                e.time
                for e in events
                if e.planting_id == planting.id
                and e.kind is PlantingEventKind.SOWING
                and e.origin is EventOrigin.ACTUAL
                and e.time is not None
            ]
            if not sowings:
                continue
            if purchased is not None and min(sowings).date() < purchased:  # type: ignore[type-var]
                continue
            if planting.plant_count is None:
                return Result.unknown(note(
                    "planning.planting_this_crop_variety_has",
                    planting_id=planting.id,
                ))
            used += planting.plant_count
        remaining = quantity - used
        if remaining < 0:
            return Result.contradictory(
                note(
                    "planning.plants_sown_exceed_quantity_seed",
                    used=used,
                    seed_lot_id=seed_lot_id,
                    quantity=quantity,
                )
            )
        return Result.estimated(
            float(remaining),
            [
                note("planning.plantings_attributed_lot_by_crop"),
                note("planning.one_seed_assumed_per_plant"),
                note("planning.only_plantings_this_entry_with"),
            ],
        )

    def probe(self) -> dict[str, Result]:
        """Call every operation with minimal neutral input."""
        when = datetime(2026, 1, 1, tzinfo=UTC)
        return {
            "plan_propagation": self.plan_propagation("probe", when),
            "advise_seed_lot": self.advise_seed_lot("probe", when),
            "remaining_seed": self.remaining_seed("probe"),
        }

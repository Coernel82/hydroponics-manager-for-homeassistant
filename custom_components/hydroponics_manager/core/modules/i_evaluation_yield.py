"""Module I "Auswertung und Ertrag" (spec section 5, I). Stage: V2.

Partly filled (session 9), read-only: ``yield_comparison`` and ``ripening_correction`` work on recorded harvests and
actual sowing events. ``self_sufficiency_actual`` compares recorded harvests with the stored household demand. ``cost_per_kg`` (stage FIN)
divides the year's costs of the greenhouse (``core/finance.py``) by the harvested kg; it never invents costs.
Estimated yields (``YieldEstimate``) are never counted as actuals (spec "Modellregeln").
Stage D1: the household is shared, so the harvests of all greenhouses of the household count against its demand
(developer decision 20); the category of a demand is a crop group (decision 6); a harvest counted in pieces is converted
with the piece weight of the planting's variety where the registry has one (decision 36).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo

from ..crop_values import EffectiveCrop, crop_category, effective_crop, effective_crops, effective_lookup
from ..errors import DomainError
from ..model.common import EventOrigin
from ..model.crops import Crop, DemandUnit
from ..model.household import Demand, Household
from ..model.planting import Harvest, Planting, PlantingEvent, PlantingEventKind, PlantingStatus, YieldEstimate
from ..repository import Repository
from ..status import Result
from .base import FunctionModule, ModuleContext, ModuleInfo, Stage
from ..texts import note


def household_repositories(context: ModuleContext) -> list[Repository]:
    """The greenhouse entries of the household: the entry of the context first, then the others (decision 20)."""
    repos = [context.repository] if context.repository is not None else []
    return [*repos, *(r for r in context.household_repositories if r is not context.repository)]


def household_notes(context: ModuleContext) -> list[str]:
    """Assumptions that say which greenhouses a household-wide result counts (unknown entries are named)."""
    count = len(household_repositories(context))
    notes = [
        note("planning.household_demand_compared_greenhouses_many", count=count)
        if count > 1
        else note("planning.household_demand_compared_greenhouses_one")
    ]
    if context.household_missing:
        notes.append(note("planning.greenhouses_not_loaded_not_counted", names=", ".join(context.household_missing)))
    return notes


@dataclass(frozen=True, slots=True)
class YieldComparison:
    """Actual versus expected yield per crop and variety (kg per plant)."""

    crop_id: str
    variety_id: str | None
    actual_kg_per_plant: float
    expected_kg_per_plant: float
    plant_count: int = 0
    planting_count: int = 0


@dataclass(frozen=True, slots=True)
class RipeningCorrection:
    """Correction of the ripening time derived from target versus actual ripening time."""

    crop_id: str
    variety_id: str | None
    correction_days: float
    sample_count: int


@dataclass(frozen=True, slots=True)
class CostPerKg:
    """Cost per kg harvest of a year, split by cost type (euro per kg; stage FIN). ``None`` = that part is unknown.

    ``crop_id`` is ``"all"``: the costs are kept for the whole greenhouse, not per crop. ``heat_per_kg`` is the electricity of
    the energy meters assigned in the greenhouse (pumps, heating mat) and is part of ``electricity_per_kg``; the heaters of a
    heat-system entry are not counted (``None``).
    """

    crop_id: str
    year: int
    total_per_kg: float | None
    electricity_per_kg: float | None
    heat_per_kg: float | None
    fertilizer_per_kg: float | None
    seed_per_kg: float | None
    water_per_kg: float | None = None
    other_per_kg: float | None = None
    depreciation_per_kg: float | None = None
    harvested_kg: float = 0.0


@dataclass(frozen=True, slots=True)
class SelfSufficiencyActual:
    """Actual self-sufficiency from measured harvests only; surplus kept separate."""

    year: int
    month: int | None
    category: str | None
    covered_fraction: float
    surplus_kg: float
    demand_kg: float = 0.0
    harvested_kg: float = 0.0


@dataclass(frozen=True, slots=True)
class BalanceRow:
    """Demand and harvest of one demand target (a crop or a category) in one month; covered part, surplus and gap."""

    target_kind: str  # "crop" or "category"
    target_id: str  # crop id or category name
    month: int
    demand_kg: float
    harvested_kg: float
    covered_kg: float
    surplus_kg: float
    gap_kg: float

    @classmethod
    def of(cls, target_kind: str, target_id: str, month: int, demand_kg: float, harvested_kg: float) -> BalanceRow:
        """Build a row; covered = the smaller of harvest and demand, surplus and gap are what is above / below."""
        return cls(
            target_kind, target_id, month, demand_kg, harvested_kg,
            min(harvested_kg, demand_kg), max(0.0, harvested_kg - demand_kg), max(0.0, demand_kg - harvested_kg),
        )  # fmt: skip


@dataclass(frozen=True, slots=True)
class BalanceTotal:
    """Sum of balance rows for one key (a target, a category or a month); ``percent`` None without demand."""

    key: str
    demand_kg: float
    harvested_kg: float
    covered_kg: float
    surplus_kg: float
    gap_kg: float
    percent: float | None


@dataclass(frozen=True, slots=True)
class EstimateRow:
    """A yield estimate shown beside the actual values (never counted): planting, crop, month of its first harvest."""

    planting_id: str
    crop_id: str
    month: int
    estimated_kg: float


@dataclass(frozen=True, slots=True)
class SupplyBreakdown:
    """Self-sufficiency of a year per demand target and month, summed per target, per category and per month.

    ``basis`` is ``actual`` (recorded harvests) or ``forecast`` (expected yields). Category totals group crop targets by
    the category of the crop (empty = no category) together with the category targets. ``estimates`` lists yield
    estimates of the year separately (actual basis only); they are never part of the rows.
    """

    year: int
    basis: str
    rows: tuple[BalanceRow, ...]
    by_target: tuple[BalanceTotal, ...]
    by_category: tuple[BalanceTotal, ...]
    by_month: tuple[BalanceTotal, ...]
    estimates: tuple[EstimateRow, ...] = ()


def _total(key: str, rows: list[BalanceRow]) -> BalanceTotal:
    demand = sum(r.demand_kg for r in rows)
    covered = sum(r.covered_kg for r in rows)
    return BalanceTotal(
        key, demand, sum(r.harvested_kg for r in rows), covered, sum(r.surplus_kg for r in rows), sum(r.gap_kg for r in rows),
        covered / demand * 100 if demand > 0 else None,
    )  # fmt: skip


class EvaluationYieldModule(FunctionModule):
    """Yield and ripening evaluation from recorded data; cost per kg from the finance (stage FIN)."""

    info = ModuleInfo(
        code="I",
        key="evaluation_yield",
        stage=Stage.V2,
        operations=("yield_comparison", "ripening_correction", "cost_per_kg", "self_sufficiency_actual"),
    )

    def _crop(self, crop_id: str, variety_id: str | None = None) -> EffectiveCrop | None:
        """The crop (and variety) with unset values filled from the registry (``core/crop_values.py``), or None."""
        glob = self.context.global_repository
        if glob is None:
            return None
        try:
            crop = glob.get(Crop, crop_id)
        except DomainError:
            return None
        return None if crop.archived else effective_crop(glob, crop, variety_id)  # type: ignore[arg-type]

    def _crops(self) -> dict[str, EffectiveCrop]:
        glob = self.context.global_repository
        return effective_crops(glob) if glob is not None else {}

    def _plantings(self, crop_id: str, variety_id: str | None) -> list[Planting]:
        """Plantings of the crop (and variety, if given); cancelled ones never count."""
        repo = self.context.repository
        if repo is None:
            return []
        return [
            p
            for p in repo.list(Planting)
            if isinstance(p, Planting)
            and not p.archived
            and p.crop_id == crop_id
            and p.status is not PlantingStatus.CANCELLED
            and (variety_id is None or p.variety == variety_id)
        ]

    def yield_comparison(
        self, crop_id: str, variety_id: str | None, year: int, tz: tzinfo | None = None
    ) -> Result[YieldComparison]:
        """Compare recorded harvests of a calendar year with the expected yield per plant of the crop.

        Counted are the harvests with a time in ``year`` of the plantings of the crop (and the variety, if given;
        ``None`` = all varieties). The actual yield per plant is the sum of the weights divided by the plant count of
        the plantings those harvests belong to. A harvest recorded by count only is converted with the piece weight
        of the crop (an estimate, named in the assumptions); one with neither weight nor usable piece weight, and a
        planting without a plant count, is left out and named. The expected yield per plant comes from the crop; if
        it is missing, or no harvest can be counted, the result is unknown. Yield estimates are not used.
        Plants of a planting that is harvested in several years are counted in each of these years. The year of a
        harvest is the local one in ``tz`` (the Home Assistant layer passes the site zone; UTC without it). With a variety
        its registry values (piece weight, expected yield) replace those of the crop where the registry has them.
        """
        effective = self._crop(crop_id, variety_id)
        repo = self.context.repository
        if effective is None or repo is None:
            return Result.unknown(note("planning.crop_or_repository_not_available", crop_id=crop_id))
        crop = effective.crop
        expected = crop.expected_yield_per_plant
        if expected is None:
            return Result.unknown(note("planning.crop_has_no_expected_yield", crop_id=crop_id))
        plantings = {p.id: p for p in self._plantings(crop_id, variety_id)}
        assumptions: list[str] = effective.assumptions("expected_yield_per_plant")
        weight: dict[str, float] = {}
        converted = False
        for h in repo.list(Harvest):
            if not isinstance(h, Harvest) or h.archived or h.planting_id not in plantings:
                continue
            if h.time is None or h.time.astimezone(tz or UTC).year != year:
                continue
            if h.weight_kg is not None:
                weight[h.planting_id] = weight.get(h.planting_id, 0.0) + h.weight_kg
            elif h.piece_count is not None and crop.piece_weight is not None:
                weight[h.planting_id] = weight.get(h.planting_id, 0.0) + h.piece_count * crop.piece_weight
                converted = True
            else:
                assumptions.append(
                    note("planning.harvest_planting_has_no_weight", planting_id=h.planting_id)
                )
        if converted:
            assumptions.append(note("planning.harvests_recorded_by_count_were"))
            assumptions.extend(effective.assumptions("piece_weight"))
        plants = 0
        used = 0
        total = 0.0
        for planting_id, kg in weight.items():
            count = plantings[planting_id].plant_count
            if count is None or count <= 0:
                assumptions.append(note(
                    "planning.planting_has_no_plant_count",
                    planting_id=planting_id,
                ))
                continue
            plants += count
            used += 1
            total += kg
        if not plants:
            return Result.unknown(note(
                "planning.no_harvest_crop_can_counted",
                crop_id=crop_id,
                year=year,
            ))
        value = YieldComparison(crop_id, variety_id, total / plants, expected, plants, used)
        if assumptions:
            return Result.estimated(value, assumptions)
        return Result.valid(value)

    def ripening_correction(self, crop_id: str, variety_id: str | None) -> Result[RipeningCorrection]:
        """Mean deviation of the actual time from sowing to first harvest against the crop's target (days).

        Counted are plantings of the crop (and variety, if given) with an ACTUAL sowing event and at least one
        harvest; the actual time is first harvest minus the earliest actual sowing. The target is the crop's
        ``first_harvest_day`` (days from sowing), else its ``harvest_begin_day`` (own or from the registry, named in
        the assumptions); without both the result is unknown. Positive means later than
        planned: add the correction to future ripening forecasts. No minimum sample size is applied, so the sample
        count is part of the value and the result is always estimated.
        """
        effective = self._crop(crop_id)
        repo = self.context.repository
        if effective is None or repo is None:
            return Result.unknown(note("planning.crop_or_repository_not_available", crop_id=crop_id))
        crop = effective.crop
        target = crop.first_harvest_day if crop.first_harvest_day is not None else crop.harvest_begin_day
        if target is None:
            return Result.unknown(note("planning.crop_has_no_target_time", crop_id=crop_id))
        target_notes = effective.assumptions("harvest_begin_day") if crop.first_harvest_day is None else []
        plantings = {p.id for p in self._plantings(crop_id, variety_id)}
        sowing: dict[str, datetime] = {}
        for e in repo.list(PlantingEvent):
            if (
                isinstance(e, PlantingEvent)
                and e.planting_id in plantings
                and e.kind is PlantingEventKind.SOWING
                and e.origin is EventOrigin.ACTUAL
                and e.time is not None
            ):
                sowing[e.planting_id] = min(e.time, sowing.get(e.planting_id, e.time))
        first_harvest: dict[str, datetime] = {}
        for h in repo.list(Harvest):
            if isinstance(h, Harvest) and not h.archived and h.planting_id in sowing and h.time is not None:
                first_harvest[h.planting_id] = min(h.time, first_harvest.get(h.planting_id, h.time))
        deviations = [
            (first_harvest[pid] - sowing[pid]).total_seconds() / 86400 - target
            for pid in first_harvest
            if first_harvest[pid] >= sowing[pid]
        ]
        if not deviations:
            return Result.unknown(note("planning.no_planting_crop_has_actual", crop_id=crop_id))
        return Result.estimated(
            RipeningCorrection(crop_id, variety_id, sum(deviations) / len(deviations), len(deviations)),
            [
                note("planning.time_first_harvest_counts_from"),
                note("planning.no_minimum_sample_size_applied"),
                *target_notes,
            ],
        )

    def cost_per_kg(
        self, crop_id: str, year: int, tz: tzinfo | None = None, now: datetime | None = None
    ) -> Result[CostPerKg]:
        """Cost per harvested kg of a local calendar year of this greenhouse (stage FIN, ``core/finance.py``).

        Costs: the running expenses entered, water (recorded water x water price), electricity (lamp schedules and energy
        meters x the price history through the time-series interface) and the depreciation of the investments; divided by
        the harvested kg (weighed, counted pieces through the piece weight). The costs are not split by crop: ``crop_id``
        ``"all"`` (or empty) asks for all crops, any other crop gives unknown. A part that is unknown makes the total unknown.
        """
        if self.context.repository is None:
            return Result.unknown(note("planning.no_repository"))
        if crop_id not in ("", "all"):
            return Result.unknown(note("finance.cost_not_per_crop", crop_id=crop_id))
        from ..finance import finance_overview  # noqa: PLC0415 - the finance reads modules B, E and I

        moment = now or datetime.now(UTC)
        overview = finance_overview(self.context, year, None, tz or UTC, moment)
        result = overview.sections["cost_per_kg"]
        v = result.value
        if v is None:
            return Result(None, result.status, result.assumptions, result.causes)
        value = CostPerKg(
            "all", year, v.total_per_kg, v.electricity_per_kg, None, v.fertilizer_per_kg, v.seed_per_kg, v.water_per_kg,
            v.other_per_kg, v.depreciation_per_kg, v.harvest_kg,
        )  # fmt: skip
        return Result(value, result.status, result.assumptions, result.causes)

    @staticmethod
    def _window(year: int, month: int | None) -> tuple[date, date] | None:
        """First and last day (inclusive) of the month or the year; ``None`` for an invalid month."""
        if month is None:
            return date(year, 1, 1), date(year, 12, 31)
        if not 1 <= month <= 12:  # noqa: PLR2004
            return None
        end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)  # noqa: PLR2004
        return date(year, month, 1), end - timedelta(days=1)

    @staticmethod
    def _applies(demand: Demand, day: date) -> bool:
        """True if the demand is valid on ``day`` (period and months; neither given = always)."""
        if demand.period_start is not None and day < demand.period_start:
            return False
        if demand.period_end is not None and day > demand.period_end:
            return False
        return not demand.months or day.month in demand.months

    @staticmethod
    def _persons(household: Household, day: date) -> float | None:
        """Persons on ``day``: a household period with a person count wins, else the effective persons."""
        for period in household.periods:
            if period.person_count is not None and period.start is not None and period.end is not None:
                if period.start <= day <= period.end:
                    return period.person_count
        return household.effective_persons()

    def self_sufficiency_actual(
        self, year: int, month: int | None, category: str | None, tz: tzinfo | None = None
    ) -> Result[SelfSufficiencyActual]:
        """Actual self-sufficiency of a year or month from RECORDED harvests against the stored household demand.

        Demand is the sum over the days of the window of persons / 7 times the amount per person and week of every
        demand record that applies on that day (period or months; neither = always). ``category`` limits the
        evaluation to demand records of that category and demand records of crops of that category; ``None`` takes all.
        A crop demand and a category demand that cover the same crop make the result unknown (they would be counted
        twice). Per demand the harvests of its crop (or category) in the window are compared: the covered part is the
        smaller of harvest and demand, the surplus is what exceeds the demand; both are summed. Harvests are weights,
        or counted pieces times the piece weight of the crop (estimated). Yield estimates are not counted. Harvests of
        crops without any demand record are left out; demands without amount or unit, and piece demands of a category,
        are left out and named. Without household, persons, an applicable demand or a counted amount the result is
        unknown. Harvest time counts, not consumption: stored or preserved produce is not modelled. The day of a harvest
        is the local one in ``tz`` (the Home Assistant layer passes the site zone; UTC without it).
        """
        if self.context.repository is None:
            return Result.unknown(note("planning.no_repository"))
        items, assumptions = self.actual_items(tz)
        return self.balance(year, month, category, items, assumptions)

    def actual_items(self, tz: tzinfo | None = None) -> tuple[list[tuple[str, date, float]], list[str]]:
        """Recorded harvests as items ``(crop id, local day, kg)`` and the assumptions (see ``self_sufficiency_actual``).

        The harvests of all greenhouses of the household count (developer decision 20). A harvest counted in pieces is
        converted with the piece weight of the planting's variety where the registry has one, else of the crop.
        """
        if self.context.repository is None:
            return [], []
        glob = self.context.global_repository
        lookup = effective_lookup(glob) if glob is not None else (lambda _c, _v=None: None)
        assumptions: list[str] = []
        items: list[tuple[str, date, float]] = []
        for repo in household_repositories(self.context):
            plantings = {p.id: p for p in repo.list(Planting) if isinstance(p, Planting) and p.status is not PlantingStatus.CANCELLED}
            for h in repo.list(Harvest):
                if not isinstance(h, Harvest) or h.time is None:
                    continue
                planting = plantings.get(h.planting_id)
                effective = lookup(planting.crop_id, planting.variety) if planting is not None else None
                if effective is None:
                    continue
                crop = effective.crop
                day = h.time.astimezone(tz or UTC).date()
                if h.weight_kg is not None:
                    items.append((crop.id, day, h.weight_kg))
                elif h.piece_count is not None and crop.piece_weight is not None:
                    items.append((crop.id, day, h.piece_count * crop.piece_weight))
                    assumptions.append(note("planning.harvests_recorded_by_count_were_2"))
                    assumptions.extend(effective.assumptions("piece_weight"))
                else:
                    assumptions.append(note(
                        "planning.harvest_planting_has_no_weight",
                        planting_id=h.planting_id,
                    ))
        assumptions.append(note("planning.harvests_count_when_they_recorded"))
        assumptions.extend(household_notes(self.context))
        return items, list(dict.fromkeys(assumptions))

    def estimate_rows(self, year: int, tz: tzinfo | None = None) -> tuple[EstimateRow, ...]:
        """Yield estimates of plantings whose first harvest without an amount lies in ``year`` (shown, never counted).

        All greenhouses of the household count, like the harvests.
        """
        if self.context.repository is None:
            return ()
        rows = []
        for repo in household_repositories(self.context):
            plantings = {p.id: p for p in repo.list(Planting) if isinstance(p, Planting) and p.status is not PlantingStatus.CANCELLED}
            first: dict[str, datetime] = {}
            for h in repo.list(Harvest):
                if isinstance(h, Harvest) and h.time is not None and h.weight_kg is None and h.piece_count is None:
                    first[h.planting_id] = min(h.time, first.get(h.planting_id, h.time))
            for e in repo.list(YieldEstimate):
                if not isinstance(e, YieldEstimate) or e.estimated_total_yield_kg is None or e.planting_id not in plantings:
                    continue
                when = first.get(e.planting_id)
                if when is None or when.astimezone(tz or UTC).year != year:
                    continue
                planting = plantings[e.planting_id]
                rows.append(EstimateRow(planting.id, planting.crop_id, when.astimezone(tz or UTC).month, e.estimated_total_yield_kg))
        return tuple(sorted(rows, key=lambda r: (r.month, r.crop_id, r.planting_id)))

    def breakdown(
        self, year: int, harvests: list[tuple[str, date, float]], assumptions: list[str], basis: str
    ) -> Result[SupplyBreakdown]:
        """Rows per demand target and month of ``year`` with the totals per target, category and month.

        Same rules as ``balance`` (month by month, a surplus never covers another month, months without demand are left
        out); a month that cannot be computed makes the whole result unknown.
        """
        rows: list[BalanceRow] = []
        notes = list(assumptions)
        for m in range(1, 13):
            part = self._month_rows(year, m, None, harvests, assumptions)
            if part.value is None:
                return part  # type: ignore[return-value]
            rows.extend(r for r in part.value if r.demand_kg > 0 or r.harvested_kg > 0)
            notes.extend(part.assumptions)
        if not rows or sum(r.demand_kg for r in rows) <= 0:
            return Result.unknown(note("planning.demand_this_year_zero_so"))
        glob = self.context.global_repository
        crops = {crop_id: e.crop for crop_id, e in effective_crops(glob).items()} if glob is not None else {}

        def group(key_of: Callable[[BalanceRow], str]) -> tuple[BalanceTotal, ...]:
            keyed: dict[str, list[BalanceRow]] = {}
            for row in rows:
                keyed.setdefault(key_of(row), []).append(row)
            return tuple(_total(key, items) for key, items in sorted(keyed.items()))

        def category_of(row: BalanceRow) -> str:
            if row.target_kind == "category":
                return row.target_id
            crop = crops.get(row.target_id)
            return crop_category(crop) if crop is not None else ""

        value = SupplyBreakdown(
            year, basis, tuple(rows),
            group(lambda r: f"{r.target_kind}:{r.target_id}"), group(category_of), group(lambda r: f"{r.month:02d}"),
        )  # fmt: skip
        notes.append(note("planning.year_evaluated_month_by_month"))
        notes.append(note("planning.category_totals_group_crop_demands"))
        return Result.estimated(value, list(dict.fromkeys(notes)))

    def balance(
        self,
        year: int,
        month: int | None,
        category: str | None,
        harvests: list[tuple[str, date, float]],
        assumptions: list[str],
    ) -> Result[SelfSufficiencyActual]:
        """Compare harvest items ``(crop id, day, kg)`` with the stored household demand of a year or month.

        Shared by the actual self-sufficiency (recorded harvests) and the forecast of module B (expected yields); the
        caller says in ``assumptions`` what the items are. A year is evaluated month by month and the months are
        summed: a surplus of one month never covers the shortfall of another, because harvests count when they are
        recorded and nothing is stored. Months without any demand are skipped; a month that cannot be computed makes
        the whole result unknown. A window without any demand is unknown.
        """
        months = [month] if month is not None else list(range(1, 13))
        covered = surplus = demand = harvested = 0.0
        notes: list[str] = list(assumptions)
        for m in months:
            part = self._balance_one(year, m, category, harvests, assumptions)
            if part.value is None:
                return part
            notes.extend(part.assumptions)
            covered += part.value.covered_fraction * part.value.demand_kg
            surplus += part.value.surplus_kg
            demand += part.value.demand_kg
            harvested += part.value.harvested_kg
        if demand <= 0:
            return Result.unknown(note("planning.demand_this_window_zero_so"))
        if month is None:
            notes.append(note("planning.year_evaluated_month_by_month"))
        value = SelfSufficiencyActual(year, month, category, covered / demand, surplus, demand, harvested)
        return Result.estimated(value, list(dict.fromkeys(notes)))

    def _balance_one(
        self,
        year: int,
        month: int | None,
        category: str | None,
        harvests: list[tuple[str, date, float]],
        assumptions: list[str],
    ) -> Result[SelfSufficiencyActual]:
        """Compare harvest items ``(crop id, day, kg)`` with the stored household demand of a year or month.

        Shared by the actual self-sufficiency (recorded harvests) and the forecast of module B (expected yields); the
        caller says in ``assumptions`` what the items are. The rules of ``self_sufficiency_actual`` apply.
        """
        part = self._month_rows(year, month, category, harvests, assumptions)
        if part.value is None:
            return part  # type: ignore[return-value]
        rows = part.value
        demand_total = sum(r.demand_kg for r in rows)
        covered = sum(r.covered_kg for r in rows)
        fraction = covered / demand_total if demand_total > 0 else 0.0
        value = SelfSufficiencyActual(
            year, month, category, fraction, sum(r.surplus_kg for r in rows), demand_total, sum(r.harvested_kg for r in rows)
        )
        return Result.estimated(value, part.assumptions)

    def _month_rows(
        self,
        year: int,
        month: int | None,
        category: str | None,
        harvests: list[tuple[str, date, float]],
        assumptions: list[str],
    ) -> Result[tuple[BalanceRow, ...]]:
        """One row per demand target (crop or category) for the window: its demand and the harvest of its crops.

        The month of a row is ``month`` (0 for a whole-year window). Rules as in ``self_sufficiency_actual``.
        """
        glob = self.context.global_repository
        window = self._window(year, month)
        if glob is None or window is None:
            return Result.unknown(note("planning.no_repository_or_month_invalid"))
        households = [h for h in glob.list(Household) if isinstance(h, Household)]
        if len(households) != 1:
            return Result.unknown(note("assistant.there_must_exactly_one_household"))
        household = households[0]
        effective = effective_crops(glob)
        crops = {crop_id: e.crop for crop_id, e in effective.items()}
        assumptions = [
            *assumptions,
            note("planning.demand_household_periods_follows_their"),
        ]
        demands: list[Demand] = []
        for d in glob.list(Demand):
            if not isinstance(d, Demand):
                continue
            demand_category = d.category if d.category else (crop_category(crops[d.crop_id]) if d.crop_id in crops else None)
            if category is not None and demand_category != category:
                continue
            if d.amount_per_person_per_week is None or d.unit is None:
                assumptions.append(note("assistant.demand_has_no_amount_or", value=d.name or d.id))
                continue
            if d.unit is DemandUnit.PIECE and (d.crop_id is None or crops.get(d.crop_id) is None or crops[d.crop_id].piece_weight is None):
                assumptions.append(note(
                    "planning.demand_pieces_without_crop_piece",
                    value=d.name or d.id,
                ))
                continue
            demands.append(d)
        category_demands = {d.category for d in demands if d.category}
        for d in demands:
            if d.crop_id and d.crop_id in crops and crop_category(crops[d.crop_id]) in category_demands:
                return Result.unknown(note("planning.crop_covered_by_crop_demand", crop_id=d.crop_id))
        if not demands:
            return Result.unknown(note("planning.no_usable_demand_record"))

        days = [window[0] + timedelta(days=i) for i in range((window[1] - window[0]).days + 1)]
        # Several records for one target (a crop, or a category) add up their demand; the harvest of the target is
        # compared once against that sum, so no kilogram is counted twice.
        target_demand: dict[tuple[str, str], float] = {}
        for d in demands:
            per_week = 0.0
            for day in days:
                if not self._applies(d, day):
                    continue
                persons = self._persons(household, day)
                if persons is None:
                    return Result.unknown(note("assistant.number_persons_household_unknown"))
                per_week += persons / 7 * d.amount_per_person_per_week  # type: ignore[operator]
            if d.unit is DemandUnit.PIECE:
                per_week *= crops[d.crop_id].piece_weight  # type: ignore[index, operator]
                assumptions.extend(effective[d.crop_id].assumptions("piece_weight"))  # type: ignore[index]
            key = ("crop", d.crop_id) if d.crop_id else ("category", d.category or "")
            target_demand[key] = target_demand.get(key, 0.0) + per_week
        rows: list[BalanceRow] = []
        for (kind, target), demand_kg in target_demand.items():
            harvested = 0.0
            for crop_id, day, kg in harvests:
                crop = crops.get(crop_id)
                if crop is None or not window[0] <= day <= window[1]:
                    continue
                if (kind == "crop" and target != crop.id) or (kind == "category" and target != crop_category(crop)):
                    continue
                harvested += kg
            rows.append(BalanceRow.of(kind, target, month or 0, demand_kg, harvested))
        return Result.estimated(tuple(rows), list(dict.fromkeys(assumptions)))

    def probe(self) -> dict[str, Result]:
        """Call every operation with minimal neutral input."""
        return {
            "yield_comparison": self.yield_comparison("probe", None, 2026),
            "ripening_correction": self.ripening_correction("probe", None),
            "cost_per_kg": self.cost_per_kg("probe", 2026),
            "self_sufficiency_actual": self.self_sufficiency_actual(2026, None, None),
        }

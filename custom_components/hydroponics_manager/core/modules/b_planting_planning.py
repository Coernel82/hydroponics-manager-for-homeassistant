"""Module B "Bepflanzung und Planung" (planting and planning), spec section 5 B, lines 492-507.

Stage: V1. Partly filled (session 3), read-only: ``check_planting`` (occupancy overlap), ``year_calendar``
(derived from the stored occupancies) and ``plan_backwards`` (registry crop data) work on stored data.
``forecast_self_sufficiency`` (session 9) compares expected yields of planned and active plantings with the household
demand through module I; ``oversupply_warnings`` compares them with the supply targets.
Crop values the user has not set come from the registry (``core/crop_values.py``) for the forecast, the oversupply check
and the backward planning, named in the assumptions; a planting of a variety is valued with the values of its variety
(developer decision 36). Stage P2: ``supply_breakdown`` (per target, category and month),
``supply_gaps`` (undersupply with sowing proposals from ``plan_backwards``), ``rotation_proposals`` (crops for slots that
become free) and the new planting itself in the oversupply check, with proposals (fewer plants, staggered sowing). The growth-space checks (``check_planting``, ``growth_preview``)
use only the stored crop values: a registry growth duration would end a planned stay that the planting itself keeps
open, which is less conservative.
Stage D1: the household is shared, so the forecast, the supply targets, the breakdown, the gaps and the rotation count
the plantings of all greenhouses of the household (``ModuleContext.household_repositories``, developer decision 20);
a category of a demand or target is a crop group (decision 6); the tank check uses phase- and method-specific registry
ranges where the registry has them (decision 3); the rotation also proposes crops whose planting month fits (decision 19).
Missing input gives status ``unknown``; nothing is invented and nothing is controlled.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo

from ..crop_values import EffectiveCrop, crop_category, effective_crop, effective_crops, effective_lookup
from ..errors import DomainError
from ..model.common import EventOrigin
from ..model.container import Slot, Spot
from ..model.crops import Crop, CropVariety, DemandUnit, LightClass, Quantity, RegistryValue
from ..growth import HeightSegment, apply_variety, height_segments, reached_interval, segment_slices
from ..model.greenhouse import Greenhouse, SeasonMode
from ..light_control import longest_dark_minutes, zone_lit_minutes
from ..model.lighting import AssignmentKind, ControlPlan, GrowLight, LightZone
from ..model.household import Demand, DemandPurpose, Household, SupplyTarget
from ..model.planting import Occupancy, Planting, PlantingEvent, PlantingEventKind, PlantingStatus, YieldEstimate
from ..nutrient_circuit import compromise_with_new
from ..nutrient_compromise import STATUS_NOT_TOLERATED, STATUS_STRONG, intolerance_notes, ph_note
from ..planting_plan import derive_planned_dates, estimate_total_yield, propagation_days, to_harvest_days
from ..repository import Repository
from ..roof import GABLE_ASSUMPTION, roof_height_at
from ..status import Result, combine
from ..temperature_compromise import (
    STATUS_IMPOSSIBLE,
    STATUS_STRONG as TEMPERATURE_STRONG,
    TemperatureReport,
    greenhouse_report,
    temperature_with_new,
)
from .base import FunctionModule, ModuleInfo, Stage
from .i_evaluation_yield import EvaluationYieldModule, SupplyBreakdown, household_notes
from ..texts import note

#: Developer default (behaviour, not a plant fact): how many days ahead the rotation looks for slots that become free.
ROTATION_HORIZON_DAYS = 30
#: Developer default: at most this many crops of the household demand are proposed per free slot.
ROTATION_MAX_CANDIDATES = 5
#: Developer default: at most this many further crops (planting month fits, not in the demand) are proposed per slot.
ROTATION_MAX_OTHER = 3
#: Developer default (behaviour): at most this many other crops with unmet demand are proposed on an oversupply (stage PR).
OTHER_CROP_MAX = 3
#: Rank of the light classes (stage PR): a crop that needs more light than the planned crop does not fit the slot it was planned for.
_LIGHT_RANK = {LightClass.LOW: 0, LightClass.MEDIUM: 1, LightClass.HIGH: 2}
#: Growing method of this installation in the vocabulary of the registry (``RegistryValue.growing_method``): registry
#: ranges stated for hydroponics are preferred over those of other methods (developer decision 3).
HYDROPONIC_METHOD = "hydroponic"
#: Developer default: a strong compromise that already stood on the circuit counts as made worse by a new planting only when its
#: worst deviation grows by more than this many percentage points (stage NC).
_COMPROMISE_WORSE_TOLERANCE_PERCENT = 0.05
#: Developer default (stage Q): the same for the pH deviation, in pH units.
_COMPROMISE_WORSE_TOLERANCE_PH = 0.005


def registry_ranges(
    glob: Repository,
    crop_id: str,
    variety_id: str | None = None,
    phase: str | None = None,
    flowering_type: object | None = None,
) -> dict[Quantity, tuple[float, float, list[RegistryValue], list[str]]]:
    """Registry pH and EC range of a crop (developer decision 3): per quantity (low, high, the values used, the scope).

    The values of the variety if the registry has any (else the crop-wide ones, without those limited to other
    flowering types); among them the values of the phase ``phase`` (a phase key) if there are any, else those for all
    phases (else the values of every phase: the range of the crop); among those the values stated for hydroponics if
    there are any, else all growing methods. The range is the envelope over what is left (smallest minimum, largest
    maximum); a quantity without any registry range is missing, never filled in. ``scope`` names a specific choice
    (``variety <id>``, ``phase <key>``, ``hydroponics``); ``flowering_type`` is the one of the variety. Shared by the tank check of module B and the nutrient advice of
    the planting assistant, so both use the same values.

    Stage B2: without a registry value of the phase, a phase that maps to a growth stage (``core/stage_values.stage_of_phase``)
    uses the value of that stage where the sources give one (``stage_specific``: a registry value of the stage, else the span of
    the checked source values tagged with it; scope ``stage <stage>``); else the crop-wide range holds and the scope says so
    (``crop-wide, no own value for stage <stage>``).
    """
    from ..stage_values import stage_of_phase, stage_specific  # noqa: PLC0415  (lazy: stage_values reads this function back)

    stage = stage_of_phase(phase)
    kind = flowering_type
    values = [
        v
        for v in glob.list(RegistryValue)
        if isinstance(v, RegistryValue) and not v.archived and v.crop_id == crop_id
        and v.quantity in (Quantity.PH, Quantity.EC) and (v.minimum is not None or v.maximum is not None)
    ]  # fmt: skip
    found: dict[Quantity, tuple[float, float, list[RegistryValue], list[str]]] = {}
    for quantity in (Quantity.PH, Quantity.EC):
        pool = [v for v in values if v.quantity is quantity]
        own = [v for v in pool if variety_id and v.variety_id == variety_id]
        pool = own or [v for v in pool if v.variety_id is None and (not v.flowering_types or kind in v.flowering_types)]
        in_phase = [v for v in pool if phase and v.phase_id and (v.phase_id == phase or v.phase_id.rsplit("#", 1)[-1] == phase)]
        of_stage = stage_specific(glob, crop_id, quantity, stage, variety_id) if stage and not in_phase else None
        if of_stage is not None:
            pool = [of_stage.as_registry_value(crop_id)]  # a built value is transient: never stored, never an approval target
        else:
            pool = in_phase or [v for v in pool if v.phase_id is None] or pool
        hydro = [v for v in pool if v.growing_method.strip().casefold() == HYDROPONIC_METHOD]
        pool = hydro or pool
        if not pool:
            continue
        lows = [v.minimum if v.minimum is not None else v.maximum for v in pool]
        highs = [v.maximum if v.maximum is not None else v.minimum for v in pool]
        scope = [f"variety {variety_id}"] if own and of_stage is None else []
        scope += [f"phase {phase}"] if in_phase else []
        scope += [f"stage {stage}"] if of_stage is not None else []
        scope += [f"crop-wide, no own value for stage {stage}"] if stage and not in_phase and of_stage is None else []
        scope += ["hydroponics"] if hydro else []
        found[quantity] = (min(lows), max(highs), pool, scope)  # type: ignore[type-var]
    return found
#: Groups of rotation candidates, in proposal order (developer decision 19).
CANDIDATE_DEMAND = "demand"  # a crop of the household demand
CANDIDATE_GROWN_BEFORE = "grown_before"  # no demand at all: a crop grown in the household's greenhouses before
CANDIDATE_PLANTING_MONTH = "planting_month"  # another crop whose planting month fits the free date


_GABLE_ASSUMPTION = GABLE_ASSUMPTION


def _in_stay(segment: HeightSegment, age_days: float, planned_days: float | None) -> bool:
    """True if the segment (plant age in days) overlaps a stay from plant age ``age_days`` to ``planned_days`` (None = open)."""
    return (planned_days is None or segment.from_day < planned_days) and (segment.to_day is None or segment.to_day > age_days)


def _days_to_harvest(crop: Crop) -> float | None:
    """Days from sowing to the first harvest: harvest begin, else the first-harvest mark, else propagation + growing."""
    if crop.harvest_begin_day is not None:
        return crop.harvest_begin_day
    if crop.first_harvest_day is not None:
        return crop.first_harvest_day
    prop, grow = propagation_days(crop), to_harvest_days(crop)
    return prop + grow if prop is not None and grow is not None else None


def _planting_window(crop: Crop, local: datetime, heated: bool) -> tuple[bool | None, str | None]:  # noqa: FBT001
    """Whether ``local`` (the free date, local time) lies in the planting window of a crop, and on which basis.

    The crop's own planting months decide; without them a heated greenhouse fits every month; else, with harvest
    months and days to harvest, a sowing at ``local`` fits when its first harvest falls in a harvest month. ``None``
    when nothing is known (never read as "fits").
    """
    if crop.seasonal.suitable_months:
        return local.month in crop.seasonal.suitable_months, "planting_months"
    if heated:
        return True, "heated"
    days = _days_to_harvest(crop)
    if crop.seasonal.harvest_months and days is not None:
        return (local + timedelta(days=days)).month in crop.seasonal.harvest_months, "harvest_months"
    return None, None


@dataclass(frozen=True, slots=True)
class PlantingCheck:
    """Outcome of validating a new planting (occupancy overlap, circuit pH/EC fit, oversupply)."""

    planting_allowed: bool
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TemperatureOverview:
    """Stage TC: the temperature report of each greenhouse."""

    greenhouses: tuple[TemperatureReport, ...]


@dataclass(frozen=True, slots=True)
class CalendarEntry:
    """One entry of the yearly calendar: what stands where, when it frees up or ripens."""

    slot_id: str
    planting_id: str
    occupied_from: date
    free_from: date | None
    ripe_from: date | None
    free_from_planned: bool = False  # True: ``free_from`` is the planned end of the planting, not a recorded end


@dataclass(frozen=True, slots=True)
class SelfSufficiency:
    """Forecast self-sufficiency in percent; surplus is reported separately, never counted."""

    percent: float
    surplus_percent: float


@dataclass(frozen=True, slots=True)
class OtherCrop:
    """Another crop with unmet demand, proposed on an oversupply (stage PR).

    ``gap_kg`` is the uncovered demand of the crop over the year (forecast). ``fits_size`` and ``fits_light`` are ``None``
    where the data to judge them are missing (never read as "fits"): size needs the growth heights of the crop and the
    slot, light the light classes of both the candidate and the crop that was planned.
    """

    crop_id: str
    crop_name: str
    gap_kg: float
    fits_size: bool | None = None
    fits_light: bool | None = None
    light_class: str | None = None


@dataclass(frozen=True, slots=True)
class OversupplyWarning:
    """A supply target whose expected harvest exceeds the target amount plus its tolerance (and the wanted surplus)."""

    target_id: str
    target_name: str
    expected_kg: float
    limit_kg: float
    wanted_kg: float = 0.0  # surplus the household wants (preserving, sharing demand), already allowed for
    alternatives: tuple[OtherCrop, ...] = ()


@dataclass(frozen=True, slots=True)
class _TargetCheck:
    """One checked supply target: expected harvest against its limit, and its weekly limit against the peak week."""

    target_id: str
    target_name: str
    expected_kg: float
    limit_kg: float
    exceeded: bool
    weekly_limit_kg: float
    peak_week_kg: float
    counts: Callable[[str, date], bool]  # whether a harvest item (crop id, day) belongs to the target and its window
    wanted_kg: float = 0.0  # wanted surplus (demand with another purpose than fresh use) allowed above the limit

    @property
    def labelled(self) -> bool:
        """True when the expected harvest is above the limit but within the wanted surplus: labelled, not warned."""
        return self.wanted_kg > 0 and self.expected_kg > self.limit_kg and not self.exceeded


@dataclass(frozen=True, slots=True)
class RotationCandidate:
    """A crop proposed for a slot that becomes free, with what was checked (``None`` = not known).

    ``group`` says why the crop is proposed: ``demand`` (household demand), ``grown_before`` (no demand: grown before)
    or ``planting_month`` (another crop whose planting month fits). ``window_basis`` says how the planting window was
    judged: ``planting_months`` (the crop's own planting months), ``harvest_months`` (derived: sown at the free date,
    the first harvest falls in a harvest month), ``heated`` (heated greenhouse: every month) or ``None`` (unknown).
    """

    crop_id: str
    growth_ok: bool | None  # growth space of the column at the free date (``None`` = not checked: no height)
    in_planting_window: bool | None  # month of the free date in the planting months of the crop (C)
    tank_fit: bool | None  # registry pH/EC ranges overlap with the other plantings of the circuit
    gap_kg: float | None  # forecast supply gap of the crop from the free month to the end of the year
    notes: tuple[str, ...] = ()
    group: str = CANDIDATE_DEMAND
    window_basis: str | None = None


@dataclass(frozen=True, slots=True)
class RotationSlot:
    """A slot that becomes free (``planned`` = from a planned end, not a recorded one) and its candidates, best first."""

    slot_id: str
    free_from: date
    planned: bool
    planting_id: str | None
    candidates: tuple[RotationCandidate, ...]


@dataclass(frozen=True, slots=True)
class SowingProposal:
    """A proposed sowing for a supply gap: sow so the first harvest falls at the gap month (``past`` = too late)."""

    crop_id: str
    month: int
    gap_kg: float
    sow_date: date | None
    past: bool
    note: str = ""


@dataclass(frozen=True, slots=True)
class SupplyGap:
    """Uncovered demand of one target (crop or category) in one month of the forecast, with a sowing proposal."""

    target_kind: str
    target_id: str
    month: int
    demand_kg: float
    expected_kg: float
    gap_kg: float
    proposal: SowingProposal | None


@dataclass(frozen=True, slots=True)
class BlockedSlot:
    """An empty slot that stays free because a planting of its column grows into it."""

    slot_id: str
    planting_id: str
    planting_slot_id: str


@dataclass(frozen=True, slots=True)
class PreviewRow:
    """One height segment of a growth preview: the plant age span, the signed height and the room left."""

    phase: str
    from_day: float
    to_day: float | None
    height_m: float | None
    low_z: float | None
    high_z: float | None
    light_headroom_m: float | None
    roof_headroom_m: float | None


@dataclass(frozen=True, slots=True)
class GrowthPreview:
    """Heights a crop reaches in a slot, phase by phase, with the conflicts and notes of the planting check."""

    rows: tuple[PreviewRow, ...]
    conflicts: tuple[str, ...]
    notes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ColumnLevel:
    """One level of a column: occupied (planting, height, reached heights) or free (maybe blocked by a growing plant)."""

    slot_id: str
    level: int
    z: float | None
    planting_id: str | None
    height_m: float | None
    low_z: float | None
    high_z: float | None
    blocked_by: str | None = None


@dataclass(frozen=True, slots=True)
class ColumnReport:
    """A column (index and side) of a spot: occupied levels and free levels, lowest level first."""

    index: int
    side: str | None
    occupied: tuple[ColumnLevel, ...]
    free: tuple[ColumnLevel, ...]


@dataclass(frozen=True, slots=True)
class SowingPlan:
    """Backward planning result: sowing and transplanting dates for a desired harvest week."""

    sow_date: date
    transplant_date: date | None


class PlantingPlanningModule(FunctionModule):
    """Module B: planting checks, yearly calendar and backward planning on stored data."""

    info = ModuleInfo(
        code="B",
        key="planting_planning",
        stage=Stage.V1,
        operations=(
            "check_planting", "year_calendar", "forecast_self_sufficiency", "plan_backwards", "supply_breakdown",
            "supply_gaps", "rotation_proposals", "temperature_compromise",
        ),  # fmt: skip
    )

    def _find[T](self, cls: type[T], record_id: str, *, global_store: bool = False) -> T | None:
        repo = self.context.global_repository if global_store else self.context.repository
        if repo is None:
            return None
        try:
            record = repo.get(cls, record_id)  # type: ignore[arg-type]
        except DomainError:
            return None
        return None if record.archived else record  # type: ignore[return-value]

    def _growth_crop(self, crop_id: str, variety_id: str | None) -> Crop | None:
        """The crop with the growth values of the variety, or the plain crop without a (known) variety."""
        crop = self._find(Crop, crop_id, global_store=True)
        if crop is None or not variety_id:
            return crop
        return apply_variety(crop, self._find(CropVariety, variety_id, global_store=True))

    def _household(self) -> list[Repository]:
        """The greenhouse entries of the household: this one first, then the others (developer decision 20)."""
        repos = [self.context.repository] if self.context.repository is not None else []
        return [*repos, *(r for r in self.context.household_repositories if r is not self.context.repository)]

    def _phase_at(self, planting_id: str, when: datetime) -> str | None:
        """Key of the phase a planting is in at ``when``: its last recorded phase change up to then; ``None`` = unknown."""
        changes = [
            e
            for repo in self._household()
            for e in repo.list(PlantingEvent)
            if isinstance(e, PlantingEvent) and e.planting_id == planting_id and e.kind is PlantingEventKind.PHASE_CHANGE
            and e.origin is EventOrigin.ACTUAL and e.time is not None and e.time <= when and e.phase_id
        ]  # fmt: skip
        return max(changes, key=lambda e: e.time).phase_id if changes else None  # type: ignore[arg-type,return-value]

    def _first_phase(self, crop_id: str, variety_id: str | None) -> str | None:
        """Key of the first phase of a new planting (the variety's own phases replace those of the crop); ``None``."""
        glob = self.context.global_repository
        variety = self._find(CropVariety, variety_id, global_store=True) if variety_id else None
        if variety is not None and variety.phases:
            return variety.phases[0].key or None
        crop = self._find(Crop, crop_id, global_store=True)
        if crop is None or glob is None:
            return None
        phases = effective_crop(glob, crop, variety_id).crop.phases
        return phases[0].key or None if phases else None

    def check_planting(
        self,
        crop_id: str,
        slot_id: str,
        start: datetime,
        ignore_planting_id: str | None = None,
        variety_id: str | None = None,
        age_start: datetime | None = None,
        plant_count: int | None = None,
        start_event: PlantingEventKind | None = None,
    ) -> Result[PlantingCheck]:
        """Check a planned planting against the stored occupancies of the slot.

        With ``plant_count`` and ``start_event`` the new planting itself is part of the oversupply check (its expected
        yield from the planned first harvest on); an exceeded target then also gets proposals: fewer plants
        (``oversupply_fewer_plants:<target>:<plants>``) and staggered sowing (``oversupply_stagger:<target>:<batches>:
        <days>``, batches one harvest duration apart). Without them the note ``oversupply_new_planting_not_counted``
        says that the new planting is left out.

        The planned interval is ``[start, age start + total_growth_days)``; without a growth duration it is
        open-ended (conservative). ``ignore_planting_id`` leaves one planting out of the overlap and growth-space
        check (used when that planting is moved); ``variety_id`` applies the growth values of a variety. ``age_start``
        is where the plant age counts from; by default the start of the first occupancy of the planting that is moved
        (``ignore_planting_id``), so an older plant is checked with the height it has then, else ``start``. The tank conflict check (pH/EC of one circuit) and the oversupply
        warning are not available yet and are reported as such, never as "no conflict".
        """
        crop = self._find(Crop, crop_id, global_store=True)
        slot = self._find(Slot, slot_id)
        if crop is None:
            return Result.unknown(note("assistant.crop_not_found", crop_id=crop_id))
        if slot is None:
            return Result.unknown(note("planning.slot_not_found", slot_id=slot_id))
        if start.tzinfo is None:
            return Result.unknown(note("planning.start_must_timezone_aware"))
        if age_start is not None and age_start.tzinfo is None:
            return Result.unknown(note("planning.age_start_must_timezone_aware"))
        crop = self._growth_crop(crop_id, variety_id) or crop
        if age_start is None and ignore_planting_id is not None:  # a moved plant keeps its age
            starts = [
                o.start
                for o in self.context.repository.list(Occupancy)  # type: ignore[union-attr]
                if isinstance(o, Occupancy) and o.planting_id == ignore_planting_id and o.start is not None
            ]
            age_start = min(starts, default=None)
        own_age_start = min(age_start, start) if age_start is not None else start
        end = None
        if crop.total_growth_days is not None and own_age_start + timedelta(days=crop.total_growth_days) > start:
            end = own_age_start + timedelta(days=crop.total_growth_days)
            assumption = note("planning.planned_end_start_total_growth")
            if own_age_start < start:
                assumption = note("planning.planned_end_first_planting_moved")
        elif crop.total_growth_days is not None:
            assumption = note("planning.plant_already_older_than_growth")
        else:
            assumption = note("planning.crop_has_no_growth_duration_2")
        planned = Occupancy(slot_id=slot_id, planting_id="planned", start=start, end=end)
        # Planting stores an open-ended occupancy (the end is set when the planting ends), so a later booking of the
        # slot is an overlap as well, even when it starts after the planned end.
        stored = Occupancy(slot_id=slot_id, planting_id="planned", start=start)
        overlaps = [
            f"occupancy_overlap:{other.planting_id}"
            for other in self.context.repository.list(Occupancy)  # type: ignore[union-attr]
            if isinstance(other, Occupancy) and other.slot_id == slot_id and stored.overlaps(other)
            and other.planting_id != ignore_planting_id
        ]  # fmt: skip
        growth, growth_notes = self._growth_conflicts(crop, slot, planned, ignore_planting_id, own_age_start)
        assumptions = [assumption]
        if "growth_roof_gable_assumed" in growth_notes:
            assumptions.append(_GABLE_ASSUMPTION)
        # The phase of the planting at the start: a moved planting is in its recorded phase, a new one in its first phase.
        phase = self._phase_at(ignore_planting_id, start) if ignore_planting_id else self._first_phase(crop_id, variety_id)
        tank, tank_assumptions = self._tank_notes(crop_id, slot, planned, ignore_planting_id, variety_id, phase)
        compromise, compromise_assumptions = self._compromise_notes(crop_id, slot, planned, ignore_planting_id, variety_id, phase)
        temperature, temperature_assumptions, temperature_blocked = self._temperature_notes(
            crop_id, slot, planned, ignore_planting_id, variety_id
        )
        dark, dark_assumptions = self._dark_phase_notes(crop_id, slot, variety_id, start)
        def fits_size(candidate: Crop) -> bool | None:
            """Whether another crop fits the vertical growth space of this slot (``None`` = heights not known)."""
            stored = self._growth_crop(candidate.id, None)
            if stored is None:
                return None
            conflicts, checked = self._growth_conflicts(stored, slot, planned, ignore_planting_id, own_age_start)
            if "growth_space_not_checked" in checked or "growth_height_unknown" in checked:
                return None
            return not conflicts

        supply, supply_assumptions = self._oversupply_notes(
            start.year, crop_id, None if ignore_planting_id else start, plant_count, start_event, variety_id, fits_size,
        )
        assumptions.extend((*tank_assumptions, *compromise_assumptions, *temperature_assumptions, *dark_assumptions, *supply_assumptions))
        warnings = (*overlaps, *growth, *growth_notes, *tank, *compromise, *temperature, *dark, *supply)
        return Result.estimated(PlantingCheck(not overlaps and not growth and not temperature_blocked, warnings), assumptions)

    def _ranges(
        self, crop_id: str, variety_id: str | None = None, phase: str | None = None, notes: list[str] | None = None
    ) -> dict[Quantity, tuple[float, float]]:
        """Registry range per quantity (pH, EC) of a crop: the envelope over the most specific registry values with a range.

        Developer decision 3: per quantity the values of the planting's variety are used if the registry has any (else
        the crop-wide ones, without those limited to other flowering types); among them the values of the phase
        ``phase`` (a phase key) if there are any, else those for all phases (else the values of every phase: the range
        of the crop); among those the values stated for hydroponics if there are any, else all growing methods. The
        range is the envelope over what is left (smallest minimum, largest maximum); a quantity without any registry
        range is missing from the result, never filled in. A specific choice is named in ``notes``.
        """
        glob = self.context.global_repository
        found: dict[Quantity, tuple[float, float]] = {}
        if glob is None:
            return found
        variety = self._find(CropVariety, variety_id, global_store=True) if variety_id else None
        kind = variety.flowering_type if variety is not None else None
        for quantity, (low, high, _pool, scope) in registry_ranges(glob, crop_id, variety_id, phase, kind).items():
            found[quantity] = (low, high)
            if notes is not None and scope:
                notes.append(note(
                    "planning.crop_registry_range",
                    crop_id=crop_id,
                    quantity=quantity,
                    scope=', '.join(scope),
                ))
        return found

    def _dark_phase_notes(
        self, crop_id: str, slot: Slot, variety_id: str | None, start: datetime | None = None
    ) -> tuple[list[str], list[str]]:
        """Dark phase of the crop against the light plan of the light zone of the slot (stage LC).

        ``dark_phase_conflict:<zone id>`` when the daily windows of the zone leave a shorter uninterrupted darkness than the
        crop's ``dark_phase_hours`` (register or own value of the crop or its variety), ``dark_phase_ok`` when they leave enough.
        Where a side is missing (no light zone, no crop value, no usable schedule) the result is ``dark_phase_not_checked``,
        never "no conflict". A warning only: it blocks nothing.

        Stage C1: with the planned ``start`` the lamp time of that day is read as the light plan switches it, shortened by the
        season photoperiod in force then (``LightingModule.zone_lit_day``; the mode of the day from the recorded switches, a
        later day assumes the current mode); the shortening is named. Lamp time only, as before (daylight is not darkness, but
        the check stays the reading of the zone's schedule).
        """
        repo = self.context.repository
        glob = self.context.global_repository
        spot = self._find(Spot, slot.spot_id)
        zone = self._find(LightZone, spot.light_zone_id) if spot is not None and spot.light_zone_id else None
        if zone is None:
            return ["dark_phase_not_checked"], [note("planning.dark_phase_no_light_zone")]
        crop = self._find(Crop, crop_id, global_store=True)
        need = effective_crop(glob, crop, variety_id).crop.dark_phase_hours if crop is not None and glob is not None else None
        if need is None:
            return ["dark_phase_not_checked"], [note("planning.dark_phase_no_crop_value")]
        season_notes: list[str] = []
        if start is not None:
            from .e_lighting import LightingModule  # noqa: PLC0415 - lazy, like the other cross-module reads

            lit, season, _notes = LightingModule(self.context).zone_lit_day(zone.id, start)
            if lit is not None and season is not None:
                day = start.astimezone(self.context.timezone).date() if self.context.timezone is not None else start.date()
                mode = self._find(SeasonMode, season.mode_id, global_store=True)
                season_notes.append(note(
                    "planning.dark_phase_season_day", zone=zone.id, day=day.isoformat(), photoperiod=season.value,
                    mode=mode.name if mode is not None else season.mode_id,
                ))  # fmt: skip
        else:
            lit = zone_lit_minutes((p for p in repo.list(ControlPlan) if isinstance(p, ControlPlan)), zone) if repo is not None else None  # type: ignore[union-attr]
        if lit is None:
            return ["dark_phase_not_checked"], [note("planning.dark_phase_no_schedule", zone=zone.id)]
        have = longest_dark_minutes(lit) / 60
        if have + 1e-9 < need:
            return [f"dark_phase_conflict:{zone.id}"], [note("planning.dark_phase_plan_leaves", zone=zone.id, have=have, need=need), *season_notes]
        return ["dark_phase_ok"], [note("planning.dark_phase_plan_enough", zone=zone.id, have=have, need=need), *season_notes]

    def _compromise_notes(
        self,
        crop_id: str,
        slot: Slot,
        planned: Occupancy,
        ignore_planting_id: str | None,
        variety_id: str | None,
        phase: str | None,
    ) -> tuple[list[str], list[str]]:
        """Nutrient compromise of the circuit of the slot with the new crop added (stage NC).

        ``tank_compromise_strong:<circuit id>:<worst deviation in percent>`` when the compromise of the crops standing on the
        circuit during the stay (recipes of the registry, pH and EC ranges) becomes a strong one by this planting, or was strong
        and gets worse. Nothing is reported when the compromise stays ok or moderate, or cannot be computed (no circuit, no
        recipe). A warning only: it blocks nothing (one circuit carries one solution; too few circuits is the cause).
        """
        repo, glob = self.context.repository, self.context.global_repository
        spot = self._find(Spot, slot.spot_id)
        if repo is None or glob is None or spot is None or not spot.circuit_id:
            return [], []
        household = (repo, *(r for r in self.context.household_repositories if r is not repo))
        before, after = compromise_with_new(
            repo, glob, household, spot.circuit_id, planned.start, planned.end, crop_id, variety_id, None,
            (ignore_planting_id,) if ignore_planting_id else (), phase,
        )  # fmt: skip
        if after is None:
            return [], []
        warnings: list[str] = []
        assumptions: list[object] = []
        known = {(i.crop_id, i.element) for i in (before.intolerances if before is not None else ())}
        fresh = [i for i in after.intolerances if (i.crop_id, i.element) not in known]
        if fresh:  # the plant (this one or one that stands there) probably does not tolerate the solution: a warning, never a block
            # the last part is the deviation in percent, for pH in pH units (stage Q; the panel reads the unit from the element)
            warnings.extend(
                f"tank_not_tolerated:{spot.circuit_id}:{i.crop_id}:{i.element}:{i.ph if i.ph is not None else i.percent:.{2 if i.ph is not None else 1}f}"
                for i in fresh
            )  # fmt: skip
            assumptions.extend(intolerance_notes(fresh, spot.circuit_id))
        if after.status in (STATUS_STRONG, STATUS_NOT_TOLERATED) and not (
            before is not None and before.status in (STATUS_STRONG, STATUS_NOT_TOLERATED)
            and after.worst_percent <= before.worst_percent + _COMPROMISE_WORSE_TOLERANCE_PERCENT
            and after.worst_ph <= before.worst_ph + _COMPROMISE_WORSE_TOLERANCE_PH
        ):
            label = "-" if before is None else before.status
            # stage Q: a third part ``ph<units>`` carries the pH deviation where there is one (pH is not in the percent)
            ph_part = f":ph{after.worst_ph:.2f}" if after.worst_ph > 0 else ""
            warnings.append(f"tank_compromise_strong:{spot.circuit_id}:{after.worst_percent:.1f}{ph_part}")
            assumptions.append(
                note("nutrient_compromise.would_turn_strong", crop_id=crop_id, circuit=spot.circuit_id, percent=after.worst_percent, before=label)
            )
            assumptions.extend(ph_note(after))
        return warnings, assumptions

    def _temperature_notes(
        self,
        crop_id: str,
        slot: Slot,
        planned: Occupancy,
        ignore_planting_id: str | None,
        variety_id: str | None,
    ) -> tuple[list[str], list[str], bool]:
        """Temperature conflict and compromise of the greenhouse air with the new crop added (stage TC).

        ``temperature_impossible:<lower crop>:<upper crop>:<lower>:<upper>`` when the sourced limits of the crops that stand in the
        greenhouse during the stay contradict each other (the highest growth minimum is above the lowest heat limit) and this
        planting causes it: it is the one hard result (third value ``True``, the planting is not allowed). A conflict the
        greenhouse already had, or one a moved planting is already part of, is not caused by this planting and is not refused.
        ``temperature_compromise_strong:<worst K>`` warns when the compromise becomes strong by this planting (or worse).
        ``temperature_conflict_not_checked:<crops>`` names crops without a growth minimum or heat limit: the check of that side
        is incomplete, never "no conflict". Nothing is written to a heating zone.
        """
        repo, glob = self.context.repository, self.context.global_repository
        spot = self._find(Spot, slot.spot_id)
        if repo is None or glob is None or spot is None:
            return [], [], False
        exclude_before: tuple[str, ...] = ()
        if ignore_planting_id:
            spots = {s.id: s for s in repo.list(Spot) if isinstance(s, Spot)}  # type: ignore[union-attr]
            slot_spot = {s.id: s.spot_id for s in repo.list(Slot) if isinstance(s, Slot)}  # type: ignore[union-attr]
            stands_here = any(
                isinstance(o, Occupancy) and not o.archived and o.planting_id == ignore_planting_id
                and spots.get(slot_spot.get(o.slot_id, "")) is not None
                and spots[slot_spot[o.slot_id]].greenhouse_id == spot.greenhouse_id
                for o in repo.list(Occupancy)  # type: ignore[union-attr]
            )
            exclude_before = () if stands_here else (ignore_planting_id,)
        before, after = temperature_with_new(
            repo, glob, spot.greenhouse_id, planned.start, planned.end, crop_id, variety_id,
            exclude_after=(ignore_planting_id,) if ignore_planting_id else (), exclude_before=exclude_before,
        )  # fmt: skip
        if after is None:
            return [], [], False
        warnings: list[str] = []
        assumptions: list[object] = list(after.notes)
        if after.status == STATUS_IMPOSSIBLE:
            if before is not None and before.status == STATUS_IMPOSSIBLE:
                return warnings, assumptions, False  # impossible without this planting too: named, not refused
            warnings.append(f"temperature_impossible:{after.lower_crop}:{after.upper_crop}:{after.lower:g}:{after.upper:g}")
            assumptions.append(note(
                "temperature_compromise.would_be_impossible", crop_id=crop_id, lower_crop=after.lower_crop, lower=after.lower,
                upper_crop=after.upper_crop, upper=after.upper,
            ))  # fmt: skip
            return warnings, assumptions, True
        if after.status == TEMPERATURE_STRONG and not (
            before is not None and before.status == TEMPERATURE_STRONG and after.worst_kelvin <= before.worst_kelvin + 0.05
        ):
            warnings.append(f"temperature_compromise_strong:{after.worst_kelvin:.1f}")
            assumptions.append(note(
                "temperature_compromise.would_turn_strong", crop_id=crop_id, kelvin=after.worst_kelvin,
                before="-" if before is None else before.status,
            ))  # fmt: skip
        unchecked = tuple(dict.fromkeys((*after.lower_unknown, *after.upper_unknown)))
        if unchecked:
            warnings.append("temperature_conflict_not_checked:" + ",".join(unchecked))
        return warnings, assumptions, False

    def _tank_notes(
        self,
        crop_id: str,
        slot: Slot,
        planned: Occupancy,
        ignore_planting_id: str | None,
        variety_id: str | None = None,
        phase: str | None = None,
    ) -> tuple[list[str], list[str]]:
        """Tank conflict of the circuit of the slot: ``tank_conflict:<planting id>:<ph|ec>`` per disjoint registry range.

        A conflict needs a registry range of the new crop and of the other planting for the same quantity, and the two
        ranges must not overlap. A missing range, circuit or spot gives ``tank_conflict_not_checked`` (never "no
        conflict"); a full comparison without conflict gives the note ``tank_ranges_overlap``. The result is a warning
        only: overlapping ranges are a pre-selection and prove nothing (spec principle 8). The ranges are the most
        specific ones of each planting (variety, phase at the start of the stay, hydroponics; see ``_ranges``).
        """
        repo = self.context.repository
        spot = self._find(Spot, slot.spot_id)
        assumptions = [note("planning.tank_conflict_compares_registry_ph")]
        own = self._ranges(crop_id, variety_id, phase, assumptions)
        if spot is None or not spot.circuit_id:
            return ["tank_conflict_not_checked"], [*assumptions, note("planning.spot_has_no_circuit")]
        if not own:
            return ["tank_conflict_not_checked"], [*assumptions, note("planning.crop_has_no_registry_ph_ec_range")]
        slots = {s.id: s for s in repo.list(Slot) if isinstance(s, Slot)}  # type: ignore[union-attr]
        plantings = {
            p.id: p
            for p in repo.list(Planting)  # type: ignore[union-attr]
            if isinstance(p, Planting) and p.status is not PlantingStatus.CANCELLED and p.id != ignore_planting_id
        }
        others: dict[str, Planting] = {}
        for occ in repo.list(Occupancy):  # type: ignore[union-attr]
            if not isinstance(occ, Occupancy) or occ.planting_id not in plantings or not planned.overlaps(occ):
                continue
            other_slot = slots.get(occ.slot_id)
            other_spot = self._find(Spot, other_slot.spot_id) if other_slot is not None else None
            if other_spot is not None and other_spot.circuit_id == spot.circuit_id:
                others[occ.planting_id] = plantings[occ.planting_id]
        conflicts: list[str] = []
        complete = True
        for pid in sorted(others):
            theirs = self._ranges(others[pid].crop_id, others[pid].variety, self._phase_at(pid, planned.start), assumptions)  # type: ignore[arg-type]
            for quantity in (Quantity.PH, Quantity.EC):
                if quantity not in own or quantity not in theirs:
                    complete = False
                    assumptions.append(note(
                        "planning.planting_no_registry_range_on",
                        pid=pid,
                        quantity=quantity,
                    ))
                elif own[quantity][1] < theirs[quantity][0] or theirs[quantity][1] < own[quantity][0]:
                    conflicts.append(f"tank_conflict:{pid}:{quantity}")
        if conflicts:
            return conflicts, assumptions
        if not others:
            return ["tank_circuit_has_no_other_planting"], assumptions
        return ["tank_ranges_overlap" if complete else "tank_conflict_not_checked"], assumptions

    def _spread(self, crop: Crop, first_harvest: datetime, total: float, tz: tzinfo | None) -> list[tuple[str, date, float]]:
        """Harvest items of one planting: ``total`` spread evenly over the harvest duration from the first harvest."""
        span = max(1, round(crop.harvest_duration_days or 1))
        start = first_harvest.astimezone(tz or UTC).date()
        return [(crop.id, start + timedelta(days=i), total / span) for i in range(span)]

    def _new_planting_items(
        self, effective: EffectiveCrop | None, start: datetime, plant_count: int | None, start_event: PlantingEventKind | None
    ) -> tuple[list[tuple[str, date, float]], list[str]]:
        """Expected harvest items of a planting that is not stored yet, or ``[]`` with the reason."""
        if effective is None or not plant_count or start_event is None:
            return [], [note("planning.new_planting_not_counted_not_given")]
        dates, _ = derive_planned_dates(effective, start, start_event)
        total, reasons = estimate_total_yield(effective, Planting(plant_count=plant_count))
        if dates.first_harvest is None or total is None:
            return [], [note("planning.new_planting_not_counted_reasons", reasons=reasons or [note("planning.no_planned_first_harvest_from_crop_data")])]
        return self._spread(effective.crop, dates.first_harvest, total, None), [
            note("planning.new_planting_counted_with_expected_yield"),
            *effective.assumptions("expected_yield_per_plant", "harvest_duration_days"),
        ]

    def _oversupply_notes(
        self,
        year: int,
        crop_id: str | None = None,
        start: datetime | None = None,
        plant_count: int | None = None,
        start_event: PlantingEventKind | None = None,
        variety_id: str | None = None,
        fits_size: Callable[[Crop], bool | None] | None = None,
    ) -> tuple[list[str], list[str]]:
        """Notes ``oversupply:<target id>`` for the supply targets exceeded in the year of the start, with proposals.

        Stage PR: an excess within the wanted surplus (demand for preserving or sharing) gives the label
        ``oversupply_wanted:<target id>`` instead of the warning; an exceeded target also names other crops with unmet
        demand that fit the slot (``oversupply_other_crop:<target id>:<crop id>``, see ``_other_crops``).

        The new planting is counted when its plant count, its start and the crop data allow it (see
        ``check_planting``); otherwise the note ``oversupply_new_planting_not_counted`` is added. Never blocks. Where
        no target can be checked the note stays ``oversupply_not_checked``. The targets are household-wide, so the
        plantings of all greenhouses of the household count (developer decision 20).
        """
        glob = self.context.global_repository
        found = self._find(Crop, crop_id, global_store=True) if crop_id else None
        effective = effective_crop(glob, found, variety_id) if found is not None and glob is not None else None
        new_items, new_notes = (
            self._new_planting_items(effective, start, plant_count, start_event) if start is not None else ([], [])
        )
        result = self._target_checks(year, None, new_items)
        if result.value is None:
            return ["oversupply_not_checked"], []
        notes = [f"oversupply:{c.target_id}" for c in result.value if c.exceeded]
        notes += [f"oversupply_wanted:{c.target_id}" for c in result.value if c.labelled]
        other_notes: list[str] = []
        if any(c.exceeded for c in result.value):
            targets = {t.id: t for t in (glob.list(SupplyTarget) if glob is not None else [])}
            skip = {targets[c.target_id].crop_id for c in result.value if c.exceeded and c.target_id in targets}
            skip.add(crop_id or "")
            others, other_notes = self._other_crops(
                year, {x for x in skip if x}, effective.crop if effective is not None else None, fits_size,
            )
            notes += [f"oversupply_other_crop:{c.target_id}:{o.crop_id}" for c in result.value if c.exceeded for o in others]
        wanted_notes = [n for n in result.assumptions if getattr(n, 'key', '').startswith('planning.') and 'wanted_surplus' in n.key]
        if not new_items:
            if start is not None:  # a planting that is moved is stored and counted already
                notes.append("oversupply_new_planting_not_counted")
            return notes, [
                note("planning.oversupply_compares_stored_plantings"), *new_notes, *other_notes, *wanted_notes,
                *household_notes(self.context),
            ]
        crop = effective.crop  # type: ignore[union-attr]
        for check in result.value:
            new_kg = sum(kg for c, d, kg in new_items if check.counts(c, d))
            if new_kg <= 0:
                continue
            if check.exceeded:
                room = check.limit_kg - (check.expected_kg - new_kg)
                fewer = max(0, math.floor(room / (new_kg / plant_count)))  # type: ignore[operator]
                if fewer < plant_count:  # type: ignore[operator]
                    notes.append(f"oversupply_fewer_plants:{check.target_id}:{fewer}")
            if (
                check.peak_week_kg > check.weekly_limit_kg > 0 and crop.harvest_duration_days
                and plant_count is not None and plant_count > 1
            ):  # fmt: skip
                batches = min(plant_count, math.ceil(check.peak_week_kg / check.weekly_limit_kg))
                if batches > 1:
                    notes.append(f"oversupply_stagger:{check.target_id}:{batches}:{round(crop.harvest_duration_days)}")
        return notes, [
            note("planning.oversupply_compares_stored_plantings_and_new"),
            note("planning.fewer_plants_largest_count"),
            note("planning.staggered_sowing_batches"),
            *new_notes,
            *other_notes,
            *wanted_notes,
            *household_notes(self.context),
        ]

    def free_slots(self, crop_id: str, start: datetime, variety_id: str | None = None) -> Result[tuple[str, ...]]:
        """List the slot ids of this greenhouse where ``check_planting`` allows the crop at ``start``.

        A slot is listed when it has no occupancy overlap and its column leaves the growth space free. Slots without a
        height ``z`` and crops without a growth height are listed too, because nothing can be checked there; the
        assumptions say so. The tank conflict and the oversupply check are not part of this list.
        """
        crop = self._find(Crop, crop_id, global_store=True)
        if crop is None:
            return Result.unknown(note("assistant.crop_not_found", crop_id=crop_id))
        slots = [s for s in self.context.repository.list(Slot) if isinstance(s, Slot) and not s.archived]  # type: ignore[union-attr]
        free: list[str] = []
        unchecked = False
        for slot in slots:
            check = self.check_planting(crop_id, slot.id, start, None, variety_id)
            if check.value is None:
                return Result.unknown(*check.causes)
            if check.value.planting_allowed:
                free.append(slot.id)
                unchecked = unchecked or any(w in ("growth_height_unknown", "growth_space_not_checked") for w in check.value.warnings)
        assumptions = [note("planning.tank_conflict_oversupply_not_checked")]
        if unchecked:
            assumptions.append(note("planning.listed_slots_without_height_or"))
        return Result.estimated(tuple(free), assumptions)

    def growth_blocked_slots(self, when: datetime) -> Result[tuple[BlockedSlot, ...]]:
        """List the empty slots that must stay free at ``when`` because a planting of the column grows into them.

        The height of a planting at ``when`` follows its phases (see ``core.growth``). Plantings whose height is unknown
        at ``when`` are named in the assumptions: their column may need more free levels (unknown is never read as no
        space needed).
        """
        repo = self.context.repository
        if repo is None:
            return Result.unknown(note("planning.no_greenhouse_data"))
        if when.tzinfo is None:
            return Result.unknown(note("planning.when_must_timezone_aware"))
        slots = {s.id: s for s in repo.list(Slot) if isinstance(s, Slot) and not s.archived}
        plantings = {p.id: p for p in repo.list(Planting) if isinstance(p, Planting) and p.status is not PlantingStatus.CANCELLED}
        occupancies = [o for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.planting_id in plantings]
        current = [o for o in occupancies if o.contains(when)]
        occupied = {o.slot_id for o in current}
        blocked: dict[tuple[str, str], BlockedSlot] = {}
        unknown: set[str] = set()
        for occ in current:
            slot = slots.get(occ.slot_id)
            crop = self._growth_crop(plantings[occ.planting_id].crop_id, plantings[occ.planting_id].variety)
            if slot is None or slot.z is None:
                continue
            height = None
            if crop is not None:
                height = self._height_at(crop, self._age_start(occ.planting_id, occupancies), when)
            if height is None:
                unknown.add(occ.planting_id)
                continue
            low, high = reached_interval(slot.z, height)
            for other in slots.values():
                if (
                    other.id != slot.id and other.id not in occupied and other.z is not None
                    and other.spot_id == slot.spot_id and other.index == slot.index and other.side == slot.side
                    and low <= other.z <= high
                ):  # fmt: skip
                    blocked[(other.id, occ.planting_id)] = BlockedSlot(other.id, occ.planting_id, slot.id)
        assumptions = [note("planning.growth_height_unknown_for_planting", planting_id=pid) for pid in sorted(unknown)]
        value = tuple(blocked[key] for key in sorted(blocked))
        return Result.estimated(value, assumptions) if assumptions else Result.valid(value)

    @staticmethod
    def _age_start(planting_id: str, occupancies: list[Occupancy]) -> datetime:
        """Start of the first occupancy of a planting: the plant age counts from there."""
        return min(o.start for o in occupancies if o.planting_id == planting_id and o.start is not None)

    @staticmethod
    def _height_at(crop: Crop, age_start: datetime, when: datetime) -> float | None:
        segments, _ = height_segments(crop)
        age = (when - age_start).total_seconds() / 86400
        return next((s.height_m for s in segments if s.from_day <= age and (s.to_day is None or age < s.to_day)), None)

    def _lamps_over(self, slot: Slot) -> list[GrowLight]:
        """Grow lights with a mount height above the slot that light its spot (assigned to the spot or its zone)."""
        repo = self.context.repository
        spot = self._find(Spot, slot.spot_id)
        zone_id = getattr(spot, "light_zone_id", None)
        zone_lights = {
            lid
            for z in repo.list(LightZone)  # type: ignore[union-attr]
            if isinstance(z, LightZone) and not z.archived and z.id == zone_id
            for lid in z.grow_light_ids
        }
        return [
            light
            for light in repo.list(GrowLight)  # type: ignore[union-attr]
            if isinstance(light, GrowLight) and not light.archived and light.mount_height_m is not None
            and slot.z is not None and light.mount_height_m > slot.z
            and (
                (light.assignment_kind is AssignmentKind.SPOT and light.assignment_id == slot.spot_id)
                or (zone_id is not None and (light.assignment_id == zone_id or light.id in zone_lights))
            )
        ]  # fmt: skip

    def _limit_checks(
        self, segments: tuple[HeightSegment, ...], slot: Slot, planned_days: float | None, age_days: float = 0.0
    ) -> tuple[list[str], list[str]]:
        """Conflicts and notes of the floor, the grow lights and the roof for the heights of the segments.

        Only segments of the stay count: they start before the planned end and end after the plant age ``age_days`` at
        the start of the stay (both in days of plant age). Roof limit: with a simple gable (see ``_roof_height``)
        the roof height at the slot position (``growth_above_roof``, note ``growth_roof_gable_assumed``); otherwise the
        ridge height (the roof is higher in the middle than at the eave, so the eave height only gives a note).
        """
        repo = self.context.repository
        conflicts: list[str] = []
        notes: list[str] = []
        used = [s for s in segments if s.height_m is not None and _in_stay(s, age_days, planned_days)]
        greenhouses = [g for g in repo.list(Greenhouse) if isinstance(g, Greenhouse) and not g.archived]  # type: ignore[union-attr]
        greenhouse = greenhouses[0] if len(greenhouses) == 1 else None
        lamps = self._lamps_over(slot)
        roof_here = self._roof_height(greenhouse, slot)
        grows_up = False
        for seg in used:
            low, high = reached_interval(slot.z, seg.height_m)  # type: ignore[arg-type]
            if low < 0:
                conflicts.append(f"growth_space_below_floor:{slot.id}")
            if seg.height_m > 0:  # type: ignore[operator]
                grows_up = True
                conflicts.extend(f"growth_reaches_light:{light.id}" for light in lamps if high > light.mount_height_m)  # type: ignore[operator]
                if roof_here is not None:
                    notes.append("growth_roof_gable_assumed")
                    if high > greenhouse.ridge_height:  # type: ignore[union-attr,operator]
                        conflicts.append("growth_above_ridge")
                    elif high > roof_here:
                        conflicts.append("growth_above_roof")
                elif greenhouse is not None and greenhouse.ridge_height is not None and high > greenhouse.ridge_height:
                    conflicts.append("growth_above_ridge")
                elif greenhouse is not None and greenhouse.eave_height is not None and high > greenhouse.eave_height:
                    notes.append("growth_above_eave")
        if grows_up and not lamps:
            notes.append("growth_light_limit_not_checked")
        if grows_up and (greenhouse is None or (greenhouse.ridge_height is None and greenhouse.eave_height is None)):
            notes.append("growth_roof_limit_not_checked")
        return conflicts, notes

    @staticmethod
    def _roof_height(greenhouse: Greenhouse | None, slot: Slot) -> float | None:
        """Roof height above the slot for a simple gable, else ``None`` (the caller keeps the ridge-only limit).

        The gable is the one of ``core.roof`` (shared with the scene of the isometric view since stage W3-A): an
        axis-aligned rectangular floor plan, the ridge along its longer side, the eaves at the long sides. Needs eave and
        ridge height, a rectangular floor plan and slot x/y inside it.
        """
        if greenhouse is None or slot.x is None or slot.y is None:
            return None
        return roof_height_at(greenhouse, slot.x, slot.y)

    def _growth_conflicts(
        self, crop: Crop, slot: Slot, planned: Occupancy, ignore_planting_id: str | None = None, age_start: datetime | None = None
    ) -> tuple[list[str], list[str]]:
        """Return ``(conflicts, notes)`` for the vertical growth space of a planting.

        The height of a plant follows its phases over time (``core.growth``). It occupies the heights from the slot height
        ``z`` to ``z + height`` (up for a positive height, down for a negative one). In the column of the slot (same
        spot, index and side) a slot whose height lies in that interval and is occupied at the same time is taken
        (``growth_space_taken:<slot id>``); the other way round a neighbour whose interval reaches this slot blocks it
        (``growth_space_of:<planting id>``). Limits: the floor (``growth_space_below_floor``), grow lights above the
        slot (``growth_reaches_light:<light id>``) and the ridge height (``growth_above_ridge``) are conflicts; the eave
        height only gives the note ``growth_above_eave``. Unknown heights give the notes ``growth_height_unknown`` and
        ``growth_height_unknown:<planting id>``; unknown is never read as no space needed. The plant age counts from
        ``age_start`` (default: the start of the stay), so a moved plant keeps its age.
        """
        repo = self.context.repository
        glob = self.context.global_repository
        if repo is None or glob is None or slot.z is None or planned.start is None:
            return [], ["growth_space_not_checked"]
        segments, _ = height_segments(crop)
        notes: list[str] = []
        age_start = age_start or planned.start
        age_days = (planned.start - age_start).total_seconds() / 86400  # plant age at the start of the stay
        planned_days = None if planned.end is None else (planned.end - age_start).total_seconds() / 86400
        if any(s.height_m is None for s in segments if _in_stay(s, age_days, planned_days)):
            notes.append("growth_height_unknown")
        conflicts, limit_notes = self._limit_checks(segments, slot, planned_days, age_days)
        notes.extend(limit_notes)
        column = {
            s.id: s
            for s in repo.list(Slot)
            if isinstance(s, Slot) and not s.archived and s.spot_id == slot.spot_id and s.index == slot.index
            and s.side == slot.side and s.id != slot.id and s.z is not None
        }  # fmt: skip
        plantings = {
            p.id: p
            for p in repo.list(Planting)
            if isinstance(p, Planting) and p.status is not PlantingStatus.CANCELLED and p.id != ignore_planting_id
        }
        occupancies = [o for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.planting_id in plantings]
        own = (segments, age_start, planned.end, planned.start)
        for occ in occupancies:
            other = column.get(occ.slot_id)
            if other is None or not planned.overlaps(occ) or occ.start is None:
                continue
            other_crop = self._growth_crop(plantings[occ.planting_id].crop_id, plantings[occ.planting_id].variety)
            other_segments = height_segments(other_crop)[0] if other_crop is not None else (HeightSegment(0.0, None, None),)
            age_start = self._age_start(occ.planting_id, occupancies)
            slices = segment_slices([own, (other_segments, age_start, occ.end, occ.start)], planned.start)
            for piece in slices:
                own_height, other_height = piece.heights
                if own_height is not None and reached_interval(slot.z, own_height)[0] <= other.z <= reached_interval(slot.z, own_height)[1]:
                    conflicts.append(f"growth_space_taken:{other.id}")
                if other_height is None:
                    notes.append(f"growth_height_unknown:{occ.planting_id}")
                elif reached_interval(other.z, other_height)[0] <= slot.z <= reached_interval(other.z, other_height)[1]:
                    conflicts.append(f"growth_space_of:{occ.planting_id}")
        return sorted(set(conflicts)), sorted(set(notes))

    def column_growth_report(self, spot_id: str, when: datetime) -> Result[tuple[ColumnReport, ...]]:
        """Report per column (index, side) of a spot the occupied levels with their heights and the free levels at ``when``.

        An occupied level lists its planting, the signed height at ``when`` and the heights it reaches (``low_z`` to
        ``high_z`` from the slot height). A free level names the planting that grows into it (``blocked_by``), else it
        is really free. Plantings with unknown height at ``when`` show ``None`` heights and are named in the
        assumptions: their column may need more free levels (unknown is never read as no space needed).
        """
        repo = self.context.repository
        if repo is None or self._find(Spot, spot_id) is None:
            return Result.unknown(note("planning.spot_not_found", spot_id=spot_id))
        if when.tzinfo is None:
            return Result.unknown(note("planning.when_must_timezone_aware"))
        slots = [s for s in repo.list(Slot) if isinstance(s, Slot) and not s.archived and s.spot_id == spot_id]
        plantings = {p.id: p for p in repo.list(Planting) if isinstance(p, Planting) and p.status is not PlantingStatus.CANCELLED}
        occupancies = [o for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.planting_id in plantings]
        current = {o.slot_id: o for o in occupancies if o.contains(when)}
        unknown: set[str] = set()
        entries: dict[str, ColumnLevel] = {}
        for slot in slots:
            occ = current.get(slot.id)
            if occ is None:
                continue
            crop = self._growth_crop(plantings[occ.planting_id].crop_id, plantings[occ.planting_id].variety)
            height = self._height_at(crop, self._age_start(occ.planting_id, occupancies), when) if crop is not None else None
            low = high = None
            if height is None:
                unknown.add(occ.planting_id)
            elif slot.z is not None:
                low, high = reached_interval(slot.z, height)
            entries[slot.id] = ColumnLevel(slot.id, slot.level, slot.z, occ.planting_id, height, low, high)
        columns: dict[tuple[int, str | None], list[Slot]] = {}
        for slot in slots:
            columns.setdefault((slot.index, slot.side.value if slot.side is not None else None), []).append(slot)
        report = []
        for (index, side), members in sorted(columns.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
            members.sort(key=lambda s: (s.level, s.id))
            occupied = tuple(entries[s.id] for s in members if s.id in entries)
            free = []
            for s in members:
                if s.id in entries:
                    continue
                blocker = next(
                    (e.planting_id for e in occupied if s.z is not None and e.low_z is not None and e.low_z <= s.z <= e.high_z),  # type: ignore[operator]
                    None,
                )
                free.append(ColumnLevel(s.id, s.level, s.z, None, None, None, None, blocker))
            report.append(ColumnReport(index, side, occupied, tuple(free)))
        assumptions = [note("planning.growth_height_unknown_for_planting", planting_id=pid) for pid in sorted(unknown)]
        if any(s.z is None for s in slots):
            assumptions.append(note("planning.slots_without_height_z_cannot"))
        value = tuple(report)
        return Result.estimated(value, assumptions) if assumptions else Result.valid(value)

    def growth_preview(
        self, crop_id: str, slot_id: str, start: datetime, variety_id: str | None = None
    ) -> Result[GrowthPreview]:
        """Show the heights a crop reaches in a slot phase by phase, with the room left to grow lights and roof.

        Each row is one height segment (a phase): plant age from/to, signed height, the heights ``low_z`` and ``high_z``
        the plant occupies from the slot height, and the headroom to the nearest grow light above and to the ridge
        (``None`` where a height, a lamp or the ridge is unknown). The conflicts and notes are those of
        ``check_planting``; the preview changes nothing.
        """
        crop = self._find(Crop, crop_id, global_store=True)
        slot = self._find(Slot, slot_id)
        if crop is None:
            return Result.unknown(note("assistant.crop_not_found", crop_id=crop_id))
        if slot is None:
            return Result.unknown(note("planning.slot_not_found", slot_id=slot_id))
        if start.tzinfo is None:
            return Result.unknown(note("planning.start_must_timezone_aware"))
        crop = self._growth_crop(crop_id, variety_id) or crop
        segments, assumptions = height_segments(crop)
        end = None if crop.total_growth_days is None else start + timedelta(days=crop.total_growth_days)
        planned = Occupancy(slot_id=slot_id, planting_id="planned", start=start, end=end)
        conflicts, notes = self._growth_conflicts(crop, slot, planned)
        lamps = self._lamps_over(slot)
        greenhouses = [g for g in self.context.repository.list(Greenhouse) if isinstance(g, Greenhouse) and not g.archived]  # type: ignore[union-attr]
        ridge = greenhouses[0].ridge_height if len(greenhouses) == 1 else None
        roof = self._roof_height(greenhouses[0] if len(greenhouses) == 1 else None, slot)
        if roof is not None:
            ridge = roof
            assumptions = [*assumptions, _GABLE_ASSUMPTION]
        rows = []
        for seg in segments:
            low = high = light_room = roof_room = None
            if seg.height_m is not None and slot.z is not None:
                low, high = reached_interval(slot.z, seg.height_m)
                if seg.height_m > 0:
                    light_room = min((light.mount_height_m - high for light in lamps), default=None)  # type: ignore[operator]
                    roof_room = None if ridge is None else ridge - high
            rows.append(PreviewRow(seg.phase_name, seg.from_day, seg.to_day, seg.height_m, low, high, light_room, roof_room))
        if slot.z is None:
            assumptions = [*assumptions, note("planning.slot_has_no_height_z")]
        if end is None:
            assumptions = [*assumptions, note("planning.crop_has_no_growth_duration")]
        return Result.estimated(GrowthPreview(tuple(rows), tuple(conflicts), tuple(notes)), assumptions or ["heights follow the crop data"])

    def year_calendar(self, greenhouse_id: str, year: int, tz: tzinfo | None = None) -> Result[tuple[CalendarEntry, ...]]:
        """List the occupancies of a greenhouse that touch ``year``: occupied from, free from, ripe from.

        ``ripe_from`` is only the planned first harvest of the planting; it stays ``None`` when none is set.
        Planned dates and actual events are not mixed: the occupancy intervals are the stored ones. ``tz`` is the local
        time zone of the site (the Home Assistant layer passes it): the year and the dates are local ones. Without it
        they are taken in UTC, the zone of the stored times.
        """
        repo = self.context.repository
        if repo is None or self._find(Greenhouse, greenhouse_id) is None:
            return Result.unknown(note("facility.greenhouse_not_found", greenhouse_id=greenhouse_id))
        spot_ids = {s.id for s in repo.list(Spot) if isinstance(s, Spot) and s.greenhouse_id == greenhouse_id}
        slot_ids = {s.id for s in repo.list(Slot) if isinstance(s, Slot) and s.spot_id in spot_ids}
        plantings = {p.id: p for p in repo.list(Planting) if isinstance(p, Planting)}
        zone = tz or UTC
        first = datetime(year, 1, 1, tzinfo=zone)
        last = datetime(year + 1, 1, 1, tzinfo=zone)
        entries = []
        for occ in repo.list(Occupancy):
            if not isinstance(occ, Occupancy) or occ.slot_id not in slot_ids or occ.start is None:
                continue
            planting = plantings.get(occ.planting_id)
            if planting is None or planting.status is PlantingStatus.CANCELLED:
                continue
            if occ.start >= last or (occ.end is not None and occ.end <= first):
                continue
            ripe = planting.planned_first_harvest
            free, planned = occ.end, False
            if free is None and planting.planned_end is not None and planting.planned_end > occ.start:
                free, planned = planting.planned_end, True  # the occupancy stays open; the plan says when it ends
            entries.append(
                CalendarEntry(
                    occ.slot_id,
                    occ.planting_id,
                    occ.start.astimezone(zone).date(),
                    free.astimezone(zone).date() if free is not None else None,
                    ripe.astimezone(zone).date() if ripe is not None else None,
                    planned,
                )
            )
        entries.sort(key=lambda e: (e.occupied_from, e.slot_id))
        if any(e.free_from_planned for e in entries):
            return Result.estimated(tuple(entries), [note("planning.free_from_planned_end_where")])
        return Result.valid(tuple(entries))

    def _forecast_items(
        self, repo: Repository | None, glob: Repository, tz: tzinfo | None = None
    ) -> tuple[list[tuple[str, date, float]], list[str]]:
        """Return the expected harvest items ``(crop id, day, kg)`` of planned and active plantings and the assumptions.

        Shared by the self-sufficiency forecast and the oversupply warnings. The plantings of all greenhouses of the
        household count (developer decision 20; ``repo`` is this greenhouse, the others come from the context), each
        valued with the values of its variety. The day is the local day in ``tz`` (UTC without it), like the days of
        the recorded harvests in module I.
        """
        lookup = effective_lookup(glob)
        assumptions = [
            note("planning.forecast_from_expected_yields_yield"),
            note("planning.yield_spread_evenly_over_harvest"),
            note("planning.weather_losses_real_harvest_course"),
        ]
        items: list[tuple[str, date, float]] = []
        repos = self._household() if repo is self.context.repository else [r for r in (repo,) if r is not None]
        for source in repos:
            estimates = {
                e.planting_id: e.estimated_total_yield_kg
                for e in source.list(YieldEstimate)
                if isinstance(e, YieldEstimate) and e.estimated_total_yield_kg is not None
            }
            for planting in source.list(Planting):
                if not isinstance(planting, Planting) or planting.status not in (PlantingStatus.PLANNED, PlantingStatus.ACTIVE):
                    continue
                effective = lookup(planting.crop_id, planting.variety)
                name = planting.id
                if effective is None or planting.planned_first_harvest is None:
                    assumptions.append(note("planning.planting_has_no_crop_or", name=name))
                    continue
                crop = effective.crop
                total = estimates.get(planting.id)
                if total is None and crop.expected_yield_per_plant is not None and planting.plant_count is not None:
                    total = crop.expected_yield_per_plant * planting.plant_count
                    assumptions.extend(effective.assumptions("expected_yield_per_plant"))
                if total is None:
                    assumptions.append(
                        note("planning.planting_has_neither_yield_estimate", name=name)
                    )
                    continue
                span = max(1, round(crop.harvest_duration_days or 1))
                assumptions.extend(effective.assumptions("harvest_duration_days"))
                start = planting.planned_first_harvest.astimezone(tz or UTC).date()
                items.extend((crop.id, start + timedelta(days=i), total / span) for i in range(span))
        assumptions.extend(household_notes(self.context))
        return items, list(dict.fromkeys(assumptions))

    def forecast_self_sufficiency(self, household_id: str, year: int, tz: tzinfo | None = None) -> Result[SelfSufficiency]:
        """Forecast the self-sufficiency of a year from the expected yields of planned and active plantings.

        The yield of a planting is its stored yield estimate, else the expected yield per plant of the crop times the
        plant count. It is spread evenly over the harvest duration of the crop (one day if it has none) starting at the
        planned first harvest. Plantings without a planned first harvest, without a yield, ended or cancelled ones are
        left out and named. The demand and the comparison are those of module I (surplus separate, never counted).
        Weather, losses and the real harvest course are not modelled. Unknown without the household, a demand or any
        counted planting. ``tz`` is the local time zone of the days (UTC without it).
        """
        repo, glob = self.context.repository, self.context.global_repository
        if repo is None or glob is None:
            return Result.unknown(note("planning.no_repository"))
        try:
            glob.get(Household, household_id)
        except DomainError:
            return Result.unknown(note("planning.household_not_found", household_id=household_id))
        items, assumptions = self._forecast_items(repo, glob, tz)
        if not items:
            missing = self.context.household_missing  # a greenhouse not loaded may hold the plantings: said, not hidden
            return Result.unknown(
                note("planning.no_planned_active_planting_usable_yield_missing", names=", ".join(missing))
                if missing
                else note("planning.no_planned_active_planting_usable_yield")
            )
        balance = EvaluationYieldModule(self.context).balance(year, None, None, items, assumptions)
        if balance.value is None:
            return combine(None, [balance])
        v = balance.value
        return Result.estimated(
            SelfSufficiency(v.covered_fraction * 100, v.surplus_kg / v.demand_kg * 100),
            balance.assumptions,
        )

    def oversupply_warnings(self, year: int, tz: tzinfo | None = None) -> Result[tuple[OversupplyWarning, ...]]:
        """Warn for supply targets whose expected harvest of a year exceeds the target amount plus its tolerance.

        See ``_target_checks`` for the rules. An excess within the wanted surplus (demand with the purpose preserving or
        sharing) is not a warning; it is labelled in the assumptions (stage PR). Each warning lists other crops with unmet
        demand (``alternatives``, without a slot: the fit is unknown). An empty result means that no checked target is
        exceeded.
        """
        checked = self._target_checks(year, tz)
        if checked.value is None:
            return combine(None, [checked])
        exceeded = [c for c in checked.value if c.exceeded]
        notes = list(checked.assumptions)
        others: list[OtherCrop] = []
        if exceeded:
            glob = self.context.global_repository
            targets = {t.id: t for t in glob.list(SupplyTarget)} if glob is not None else {}
            skip = {targets[c.target_id].crop_id for c in exceeded if c.target_id in targets and targets[c.target_id].crop_id}
            others, other_notes = self._other_crops(year, {x for x in skip if x}, tz=tz)
            notes.extend(other_notes)
        return Result.estimated(
            tuple(OversupplyWarning(c.target_id, c.target_name, c.expected_kg, c.limit_kg, c.wanted_kg, tuple(others)) for c in exceeded),
            list(dict.fromkeys(notes)),
        )

    def _wanted_surplus(
        self, glob: Repository, target: SupplyTarget, days: list[date], crops: dict[str, Crop]
    ) -> tuple[float, list[str]]:
        """Wanted surplus in kg of a supply target over its ``days`` (stage PR): demand for preserving or sharing.

        A demand with another purpose than fresh use is a surplus the household wants (preserve, give away): it is
        allowed above the limit of the target and labelled, not warned. It counts when it names the crop of the target,
        or the category of the target (its own category, or the category of its crop). The amount is persons / 7 per day
        times the amount per person and week of the demand on every day it applies; a demand in pieces needs the
        piece weight of its crop, and a demand without persons, amount or unit adds nothing (named). Unknown never
        counts as a wanted surplus.
        """
        wanted_demands = [
            d for d in glob.list(Demand)
            if isinstance(d, Demand) and not d.archived and d.purpose is not DemandPurpose.FRESH_USE
            and (
                (target.crop_id and d.crop_id == target.crop_id)
                or (
                    target.category and (
                        d.category == target.category
                        or (d.crop_id in crops and crop_category(crops[d.crop_id]) == target.category)
                    )
                )
            )
        ]  # fmt: skip
        if not wanted_demands:
            return 0.0, []
        households = [h for h in glob.list(Household) if isinstance(h, Household) and not h.archived]
        if not households:
            return 0.0, [note("planning.wanted_surplus_needs_household", name=target.name or target.id)]
        total, notes = 0.0, []
        for demand in wanted_demands:
            if demand.amount_per_person_per_week is None or demand.unit is None:
                notes.append(note("planning.wanted_surplus_without_amount", name=demand.name or demand.id))
                continue
            factor = 1.0
            if demand.unit is DemandUnit.PIECE:
                weight = crops[demand.crop_id].piece_weight if demand.crop_id in crops else None
                if weight is None:
                    notes.append(note("planning.wanted_surplus_pieces_without_weight", name=demand.name or demand.id))
                    continue
                factor = weight
            for day in days:
                if not EvaluationYieldModule._applies(demand, day):  # noqa: SLF001
                    continue
                persons = EvaluationYieldModule._persons(households[0], day)  # noqa: SLF001
                if persons is None:
                    notes.append(note("planning.wanted_surplus_without_persons", name=demand.name or demand.id))
                    break
                total += persons / 7 * demand.amount_per_person_per_week * factor
        if total > 0:
            notes.append(note("planning.wanted_surplus_counted", name=target.name or target.id, wanted_kg=round(total, 1)))
        return total, list(dict.fromkeys(notes))

    def _other_crops(
        self, year: int, exclude: set[str], planned: Crop | None = None, fits_size: Callable[[Crop], bool | None] | None = None,
        tz: tzinfo | None = None,
    ) -> tuple[list[OtherCrop], list[str]]:
        """Other crops with unmet demand that could replace an oversupplied one (stage PR), most uncovered demand first.

        Unmet demand is the crop rows of the forecast breakdown (``supply_breakdown``) whose harvest stays below the
        demand, summed over the year; crops in ``exclude`` (the oversupplied ones and the planned crop) are left out. With
        a slot (``fits_size``) a crop whose growth space is known to conflict is dropped, and a crop that needs more light
        than the planned crop (both light classes known) is dropped too; where the data are missing the crop stays in the
        list with the fit marked unknown. At most ``OTHER_CROP_MAX`` crops (developer default). A category demand names no
        crop and gives no proposal.
        """
        glob = self.context.global_repository
        if glob is None:
            return [], []
        breakdown = self.supply_breakdown(year, "forecast", tz)
        if breakdown.value is None:
            return [], [note("planning.other_crop_unmet_demand_unknown")]
        gaps: dict[str, float] = {}
        for row in breakdown.value.rows:
            if row.target_kind == "crop" and row.gap_kg > 0 and row.target_id not in exclude:
                gaps[row.target_id] = gaps.get(row.target_id, 0.0) + row.gap_kg
        effective = effective_crops(glob)
        found: list[OtherCrop] = []
        for crop_id, gap in sorted(gaps.items(), key=lambda item: (-item[1], item[0])):
            if crop_id not in effective:
                continue
            candidate = effective[crop_id].crop
            size = fits_size(candidate) if fits_size is not None else None
            if size is False:
                continue
            light: bool | None = None
            if planned is not None and planned.light_class is not None and candidate.light_class is not None:
                light = _LIGHT_RANK[candidate.light_class] <= _LIGHT_RANK[planned.light_class]
                if not light:
                    continue
            found.append(OtherCrop(
                crop_id, candidate.name, round(gap, 3), size, light,
                candidate.light_class.value if candidate.light_class is not None else None,
            ))
            if len(found) >= OTHER_CROP_MAX:
                break
        notes = [note("planning.other_crop_unmet_demand_year", year=year)]
        notes += [note("planning.other_crop_proposal", crop=c.crop_name, gap_kg=round(c.gap_kg, 1)) for c in found]
        if found and fits_size is not None:
            notes.append(note("planning.other_crop_fit_checked_where_known"))
        return found, notes

    def _target_checks(
        self, year: int, tz: tzinfo | None = None, extra: list[tuple[str, date, float]] | None = None
    ) -> Result[tuple[_TargetCheck, ...]]:
        """Warn for supply targets whose expected harvest of a year exceeds the target amount plus its tolerance.

        Only targets with an amount per week, a unit, a surplus tolerance and exactly one of crop and category are
        checked; the others are named in the assumptions (a target given as a self-sufficiency rate is not checked).
        The window of a target is the days of ``year`` inside its period and months (all year if neither is set); the
        limit is the amount per week times the weeks of the window times one plus the tolerance. The expected harvest is
        the one of ``forecast_self_sufficiency`` (planned and active plantings, spread evenly). A target in pieces needs
        the piece weight of its crop. Unknown without a checkable target or without a usable planting; an empty result
        means that no checked target is exceeded. Targets are household-wide, so the plantings of all greenhouses of the
        household are counted (developer decision 20); a category is a crop group (decision 6). ``tz`` is the local
        time zone of the days (UTC without it). ``extra`` are further expected harvest items (a planting not stored yet).
        """
        repo, glob = self.context.repository, self.context.global_repository
        if repo is None or glob is None:
            return Result.unknown(note("planning.no_repository"))
        effective = effective_crops(glob)
        crops = {crop_id: e.crop for crop_id, e in effective.items()}
        items, notes = self._forecast_items(repo, glob, tz)
        items = [*items, *(extra or [])]
        if not items:
            return Result.unknown(note("planning.no_planned_or_active_planting"))
        first = date(year, 1, 1)
        checks: list[_TargetCheck] = []
        for target in glob.list(SupplyTarget):
            if not isinstance(target, SupplyTarget) or target.archived:
                continue
            name = target.name or target.id
            if (
                target.amount_per_week is None
                or target.unit is None
                or target.surplus_tolerance is None
                or bool(target.crop_id) == bool(target.category)
            ):
                notes.append(note("planning.target_has_no_amount_per", name=name))
                continue
            factor = 1.0
            if target.unit is DemandUnit.PIECE:
                weight = crops[target.crop_id].piece_weight if target.crop_id in crops else None
                if weight is None:
                    notes.append(note("planning.target_pieces_without_crop_piece", name=name))
                    continue
                factor = weight
                notes.extend(effective[target.crop_id].assumptions("piece_weight"))  # type: ignore[index]
            days = [
                d
                for d in (first + timedelta(days=i) for i in range((date(year + 1, 1, 1) - first).days))
                if (target.period_start is None or d >= target.period_start)
                and (target.period_end is None or d <= target.period_end)
                and (not target.months or d.month in target.months)
            ]
            if not days:
                notes.append(note("planning.target_has_no_day_not", name=name, year=year))
                continue
            window = set(days)

            def counts(crop_id: str, day: date, target: SupplyTarget = target, window: set[date] = window) -> bool:
                return day in window and crop_id in crops and (
                    crop_id == target.crop_id if target.crop_id else crop_category(crops[crop_id]) == target.category
                )

            weekly: dict[date, float] = {}
            for crop_id, day, kg in items:
                if counts(crop_id, day):
                    monday = day - timedelta(days=day.weekday())
                    weekly[monday] = weekly.get(monday, 0.0) + kg
            expected = sum(weekly.values())
            limit = target.amount_per_week * factor * len(days) / 7 * (1 + target.surplus_tolerance)
            wanted, wanted_notes = self._wanted_surplus(glob, target, days, crops)
            notes.extend(wanted_notes)
            checks.append(
                _TargetCheck(
                    target.id, name, expected, limit, expected > limit + wanted,
                    target.amount_per_week * factor * (1 + target.surplus_tolerance), max(weekly.values(), default=0.0),
                    counts, wanted,
                )  # fmt: skip
            )
            if wanted > 0 and limit < expected <= limit + wanted:
                notes.append(note(
                    "planning.oversupply_wanted_surplus", name=name, expected_kg=round(expected, 1), limit_kg=round(limit, 1),
                    wanted_kg=round(wanted, 1),
                ))
        if not checks:
            return Result.unknown(note("planning.no_supply_target_can_be_checked", causes=notes[-3:]))
        return Result.estimated(tuple(checks), list(dict.fromkeys(notes)))

    def supply_breakdown(self, year: int, basis: str = "forecast", tz: tzinfo | None = None) -> Result[SupplyBreakdown]:
        """Self-sufficiency of a year per demand target and month, per target, per category and per month (module I).

        ``basis`` ``forecast`` uses the expected yields of the planned and active plantings (as
        ``forecast_self_sufficiency``); plantings without a usable expected yield are left out and named, so a gap may
        be overstated. ``actual`` uses the recorded harvests and lists the yield estimates separately (never counted).
        The demand is household-wide, so the plantings and harvests of all greenhouses of the household are counted.
        """
        repo, glob = self.context.repository, self.context.global_repository
        if repo is None or glob is None:
            return Result.unknown(note("planning.no_repository"))
        evaluation = EvaluationYieldModule(self.context)
        if basis == "actual":
            items, notes = evaluation.actual_items(tz)
        elif basis == "forecast":
            items, notes = self._forecast_items(repo, glob, tz)
            notes.append(note("planning.plantings_left_out_forecast_not"))
        else:
            return Result.unknown(note("planning.unknown_basis", basis=basis))
        result = evaluation.breakdown(year, items, notes, basis)
        if result.value is None or basis != "actual":
            return result
        return Result.estimated(
            dataclasses.replace(result.value, estimates=evaluation.estimate_rows(year, tz)),
            [*result.assumptions, note("planning.yield_estimates_listed_separately_never")],
        )

    def supply_gaps(self, year: int, today: date, tz: tzinfo | None = None) -> Result[tuple[SupplyGap, ...]]:
        """Months of ``year`` in which the forecast harvest of a demand target stays below its demand, with a proposal.

        The gap is demand minus expected harvest per target and month (``supply_breakdown`` with basis forecast). For a
        crop target the proposal is the sowing date from ``plan_backwards`` for a first harvest at the start of the gap
        month, marked ``past`` when that date lies before ``today``; a category target gets no proposal (the crop is
        not chosen here). An empty result means that the forecast covers every demand month.
        """
        breakdown = self.supply_breakdown(year, "forecast", tz)
        if breakdown.value is None:
            return combine(None, [breakdown])  # type: ignore[return-value]
        notes = list(breakdown.assumptions)
        gaps: list[SupplyGap] = []
        for row in breakdown.value.rows:
            if row.gap_kg <= 0:
                continue
            proposal = None
            if row.target_kind == "crop":
                plan = self.plan_backwards(row.target_id, date(year, row.month, 1))
                if plan.value is not None:
                    proposal = SowingProposal(row.target_id, row.month, row.gap_kg, plan.value.sow_date, plan.value.sow_date < today)
                    notes.extend(plan.assumptions)
                else:
                    proposal = SowingProposal(row.target_id, row.month, row.gap_kg, None, False, "; ".join(plan.causes))
            gaps.append(SupplyGap(row.target_kind, row.target_id, row.month, row.demand_kg, row.harvested_kg, row.gap_kg, proposal))
        notes.append(note("planning.proposed_sowing_aims_at_first"))
        return Result.estimated(tuple(gaps), list(dict.fromkeys(notes)))

    def rotation_proposals(
        self, greenhouse_id: str, now: datetime, tz: tzinfo | None = None, horizon_days: float = ROTATION_HORIZON_DAYS
    ) -> Result[tuple[RotationSlot, ...]]:
        """Crops for the slots of a greenhouse that become free, with what was checked for each crop.

        A slot becomes free when the occupancy of a planting ends within ``horizon_days`` from ``now`` (a recorded end,
        or the planned end of a planting that has not ended), or it was freed in the last ``horizon_days`` and nothing
        is booked there since. Candidates (developer decision 19), marked by ``group``: first the crops of the household
        demand (crops and the crops of demanded crop groups; without any demand, the crops grown in the household's
        greenhouses before), at most ``ROTATION_MAX_CANDIDATES``; then other crops whose planting month fits the free
        date, at most ``ROTATION_MAX_OTHER``. The planting window is the crop's own planting months; without them it is
        derived: sown at the free date, the first harvest (days to harvest of the crop) falls in one of its harvest
        months; in a heated greenhouse every month fits. Per candidate: growth space and occupancy at the free date (a
        blocked slot is never proposed), the planting window, the tank fit on the circuit (registry pH/EC ranges, a
        warning only) and the forecast supply gap of the crop from the free month to the end of that year (household
        wide). Order within a group (developer default): growth space, planting window, tank fit, larger gap, name.
        """
        repo, glob = self.context.repository, self.context.global_repository
        greenhouse = self._find(Greenhouse, greenhouse_id)
        if repo is None or glob is None or greenhouse is None:
            return Result.unknown(note("facility.greenhouse_not_found", greenhouse_id=greenhouse_id))
        if now.tzinfo is None:
            return Result.unknown(note("assistant.now_must_timezone_aware"))
        zone = tz or UTC
        horizon = timedelta(days=horizon_days)
        spot_ids = {s.id for s in repo.list(Spot) if isinstance(s, Spot) and s.greenhouse_id == greenhouse_id}
        slots = {s.id: s for s in repo.list(Slot) if isinstance(s, Slot) and s.spot_id in spot_ids}
        plantings = {p.id: p for p in repo.list(Planting) if isinstance(p, Planting) and p.status is not PlantingStatus.CANCELLED}
        occupancies = [o for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.planting_id in plantings and o.start is not None]
        freeing: dict[str, tuple[datetime, bool, str | None]] = {}
        for slot_id in slots:
            here = sorted((o for o in occupancies if o.slot_id == slot_id), key=lambda o: o.start)  # type: ignore[arg-type,return-value]
            if not here:
                continue
            last = here[-1]
            planting = plantings[last.planting_id]
            end, planned = last.end, False
            if end is None and planting.planned_end is not None and planting.planned_end > last.start:  # type: ignore[operator]
                end, planned = planting.planned_end, True
            if end is not None and now - horizon <= end <= now + horizon and last.start <= now + horizon:  # type: ignore[operator]
                freeing[slot_id] = (max(end, now), planned, last.planting_id)
        notes: list[str] = [
            note(
                "planning.slots_that_become_free_within",
                horizon_days=horizon_days,
                horizon_days2=horizon_days,
            ),
            note("planning.crops_household_demand_first_then"),
            note("planning.order_within_group_growth_space"),
            note(
                "planning.at_most_demanded_other_crops",
                rotation_max_candidates=ROTATION_MAX_CANDIDATES,
                rotation_max_other=ROTATION_MAX_OTHER,
            ),
        ]
        if greenhouse.heated:
            notes.append(note("planning.heated_greenhouse_every_month_counts"))
        effective = effective_crops(glob)
        demand_crops: list[str] = []
        for d in glob.list(Demand):
            if not isinstance(d, Demand):
                continue
            if d.crop_id:
                demand_crops.append(d.crop_id)
            elif d.category:
                demand_crops.extend(cid for cid, e in effective.items() if crop_category(e.crop) == d.category)
        candidates = [cid for cid in dict.fromkeys(demand_crops) if cid in effective]
        first_group = CANDIDATE_DEMAND
        if not candidates:
            grown = (
                p.crop_id for source in self._household() for p in source.list(Planting)
                if isinstance(p, Planting) and p.status is not PlantingStatus.CANCELLED
            )  # fmt: skip
            candidates = [cid for cid in dict.fromkeys(grown) if cid in effective]
            first_group = CANDIDATE_GROWN_BEFORE
            notes.append(note("planning.no_household_demand_crops_grown"))
        others = [cid for cid in effective if cid not in candidates]
        gap_years: dict[int, dict[str, dict[int, float]] | None] = {}

        def gaps_of(year: int) -> dict[str, dict[int, float]] | None:
            """Forecast gap kg per crop and month of ``year`` (category gaps go to the candidates of the category)."""
            if year not in gap_years:
                gaps = self.supply_gaps(year, now.astimezone(zone).date(), tz)
                if gaps.value is None:
                    notes.append(note("planning.supply_gaps_of_year_unknown", year=year, causes=gaps.causes))
                    gap_years[year] = None
                else:
                    by_crop: dict[str, dict[int, float]] = {}
                    for gap in gaps.value:
                        ids = [gap.target_id] if gap.target_kind == "crop" else [
                            c for c in candidates if crop_category(effective[c].crop) == gap.target_id
                        ]  # fmt: skip
                        for cid in ids:
                            by_crop.setdefault(cid, {})[gap.month] = by_crop.get(cid, {}).get(gap.month, 0.0) + gap.gap_kg
                    gap_years[year] = by_crop
            return gap_years[year]

        def candidate(crop_id: str, slot: Slot, free_at: datetime, ending: str | None, group: str) -> RotationCandidate | None:
            """The checks of one crop for a freed slot; ``None`` when the slot is not free for it (never proposed)."""
            crop = effective[crop_id].crop
            planned_occ = Occupancy(slot_id=slot.id, planting_id="planned", start=free_at)
            overlap = any(o.slot_id == slot.id and o.planting_id != ending and planned_occ.overlaps(o) for o in occupancies)
            found = self._find(Crop, crop_id, global_store=True)
            conflicts, growth_notes = self._growth_conflicts(found or crop, slot, planned_occ, ending)
            if overlap or conflicts:
                return None
            growth_ok = None if "growth_space_not_checked" in growth_notes or "growth_height_unknown" in growth_notes else True
            local = free_at.astimezone(zone)
            window, basis = _planting_window(crop, local, greenhouse.heated)
            tank, _ = self._tank_notes(crop_id, slot, planned_occ, ending, None, self._first_phase(crop_id, None))
            tank_fit: bool | None = None
            if any(t.startswith("tank_conflict:") for t in tank):
                tank_fit = False
            elif "tank_ranges_overlap" in tank or "tank_circuit_has_no_other_planting" in tank:
                tank_fit = True
            by_crop = gaps_of(local.year)
            gap = None if by_crop is None else sum(kg for m, kg in by_crop.get(crop_id, {}).items() if m >= local.month)
            return RotationCandidate(
                crop_id, growth_ok, window, tank_fit, gap, tuple(sorted(set(growth_notes) | set(tank))), group, basis
            )

        rank = {True: 0, None: 1, False: 2}

        def order(row: RotationCandidate) -> tuple:
            return (rank[row.growth_ok], rank[row.in_planting_window], rank[row.tank_fit], -(row.gap_kg or 0.0),
                    effective[row.crop_id].crop.name.casefold())  # fmt: skip

        result: list[RotationSlot] = []
        derived = False
        for slot_id in sorted(freeing, key=lambda s: (freeing[s][0], s)):
            free_at, planned, ending = freeing[slot_id]
            slot = slots[slot_id]
            first = [r for r in (candidate(c, slot, free_at, ending, first_group) for c in candidates) if r is not None]
            local = free_at.astimezone(zone)
            fitting = [c for c in others if _planting_window(effective[c].crop, local, greenhouse.heated)[0] is True]
            more = [r for r in (candidate(c, slot, free_at, ending, CANDIDATE_PLANTING_MONTH) for c in fitting) if r is not None]
            derived = derived or any(r.window_basis == "harvest_months" for r in (*first, *more))
            rows = sorted(first, key=order)[:ROTATION_MAX_CANDIDATES] + sorted(more, key=order)[:ROTATION_MAX_OTHER]
            result.append(RotationSlot(slot_id, local.date(), planned, ending, tuple(rows)))
        if derived:
            notes.append(
                note("planning.planting_window_derived_where_crop")
            )
        if not candidates:
            notes.append(note("planning.no_demanded_crop_no_household"))
        return Result.estimated(tuple(result), list(dict.fromkeys(notes)))

    def plan_backwards(self, crop_id: str, harvest_week_start: date) -> Result[SowingPlan]:
        """Sowing date = harvest week start minus the crop's days from sowing to harvest begin.

        Uses ``harvest_begin_day``, else ``first_harvest_day`` (both days from sowing); an unset harvest begin is taken
        from the registry (named in the assumptions). Unknown if the crop has neither. The transplanting date stays
        ``None``: the crop model has no transplant mark yet.
        """
        found = self._find(Crop, crop_id, global_store=True)
        if found is None or self.context.global_repository is None:
            return Result.unknown(note("assistant.crop_not_found", crop_id=crop_id))
        effective = effective_crop(self.context.global_repository, found)
        crop = effective.crop
        days = crop.harvest_begin_day if crop.harvest_begin_day is not None else crop.first_harvest_day
        if days is None:
            return Result.unknown(note("planning.crop_has_no_days_from", crop_id=crop_id))
        sow = harvest_week_start - timedelta(days=round(days))
        notes = [note("planning.days_from_sowing_rounded_whole")]
        if found.harvest_begin_day is None and found.first_harvest_day is None:
            notes += effective.assumptions("harvest_begin_day")
        # Stage PR: the transplant date is the sowing date plus the days of the propagation phase: the user's own
        # propagation duration (provenance "user") or the registry phase; without either it stays unknown.
        propagation = propagation_days(crop)
        transplant = None
        if propagation is None:
            reference = found.user_propagation_reference
            notes.append(note("planning.transplant_unknown_from_germination") if found.user_propagation_days is not None and reference else
                         note("planning.transplant_unknown_no_propagation"))
        else:
            transplant = sow + timedelta(days=round(propagation))
            if found.user_propagation_days is not None:
                notes.append(note("planning.transplant_from_own_propagation", days=round(propagation)))
            else:
                notes.append(note("planning.transplant_from_registry_propagation", days=round(propagation)))
                notes += effective.assumptions("phases")
        return Result.estimated(SowingPlan(sow, transplant), notes)

    def temperature_compromise(self, at: datetime, until: datetime | None = None) -> Result[TemperatureOverview]:
        """Temperature conflict check and compromise temperature per greenhouse for the plantings standing there during
        ``[at, until)`` (``until`` ``None`` = to the open end; stage TC). The proposal is information only: nothing is set."""
        repo, glob = self.context.repository, self.context.global_repository
        if repo is None or glob is None:
            return Result.unknown(note("temperature_compromise.no_data"))
        if at.tzinfo is None:
            return Result.unknown(note("planning.start_must_timezone_aware"))
        ids = sorted({s.greenhouse_id for s in repo.list(Spot) if isinstance(s, Spot) and not s.archived})  # type: ignore[union-attr]
        reports = tuple(greenhouse_report(repo, glob, gid, at, until) for gid in ids)
        return Result.estimated(TemperatureOverview(reports), [note("temperature_compromise.rule", strong=reports[0].result.strong_kelvin)] if reports else [])

    def probe(self) -> dict[str, Result]:
        """Call every operation with neutral input."""
        return {
            "temperature_compromise": self.temperature_compromise(datetime(2026, 1, 1, tzinfo=UTC)),
            "check_planting": self.check_planting("probe", "probe", datetime(2026, 1, 1, tzinfo=UTC)),
            "year_calendar": self.year_calendar("probe", 2026),
            "forecast_self_sufficiency": self.forecast_self_sufficiency("probe", 2026),
            "plan_backwards": self.plan_backwards("probe", date(2026, 1, 5)),
            "supply_breakdown": self.supply_breakdown(2026),
            "supply_gaps": self.supply_gaps(2026, date(2026, 1, 1)),
            "rotation_proposals": self.rotation_proposals("probe", datetime(2026, 1, 1, tzinfo=UTC)),
        }

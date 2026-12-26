"""Module C "Saisonalität und Klima" (seasonality and climate), spec section 5 C, lines 509-517.

Stage: V1. Filled: ``planting_windows`` (registry months), ``season_checklist`` (fixed task list from the spec, ticks
from the open ``SeasonChecklistRound`` of the direction)
and ``recommend_season_mode`` (configurable enter/exit conditions with hysteresis and a minimum dwell, see
``core/season_rules.py`` and ``core/season_defaults.py``). The recommendation itself changes nothing; only the
optional automatic season switch of a greenhouse (developer decision 31, off by default, ``core/season_switch.py``)
sets the recommended mode after the minimum dwell. Nothing is controlled. Forecast and DLI inputs are passed in by the
caller; the outdoor temperature sensor is found through the generic sensor assignments.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from ..climate_check import BORDERLINE, OK, UNKNOWN, ClimateWindows
from ..errors import DomainError
from ..interfaces import SeriesPoint
from ..model.circuit import MeasuredQuantity
from ..model.crops import Crop
from ..model.greenhouse import Greenhouse, SeasonChecklistRound, SeasonCondition, SeasonMode, SeasonModeChange
from ..model.planting import Planting, PlantingStatus
from ..season_defaults import (
    DAYLIGHT_DLI,
    DEFAULT_REQUIRED_MARGIN_K,
    DEVELOPER_DEFAULT,
    DLI_GAP,
    DLI_UNFILLED,
    FORECAST_MARGIN,
    FORECAST_MIN,
    OUTDOOR_MEAN,
    PLANNED_CROPS,
    REQUIRED_MIN,
)
from ..season_rules import ConditionEvaluation, SignalData, decide, effective_rules
from ..sensors import find_assignment
from ..status import Result, ResultStatus
from .base import FunctionModule, ModuleInfo, Stage
from ..texts import note


@dataclass(frozen=True, slots=True)
class SeasonRecommendation:
    """Recommended season mode with the reasons (rules that fired), the evaluated conditions and open questions."""

    season_mode_id: str
    reasons: tuple[str, ...]
    season_mode_name: str = ""
    current_mode_id: str | None = None
    changed: bool = False  # the recommended mode differs from the active one
    pending_mode_id: str | None = None  # mode held back by the minimum dwell, if any
    evaluations: tuple[ConditionEvaluation, ...] = ()
    margin_k: float = DEFAULT_REQUIRED_MARGIN_K
    margin_provenance: str = DEVELOPER_DEFAULT


@dataclass(frozen=True, slots=True)
class PlantingWindow:
    """Planting window of a crop for one month.

    ``basis`` says where ``suitable`` comes from: ``planting_months`` (months the user entered or the registry gives) or
    ``climate`` (derived from the climate check, stage PR). ``climate_status`` is the climate check of a start in that month
    (``ok``, ``borderline``, ``too_cold`` or ``unknown``; ``None`` = no climate check available), ``reference`` points to the
    climate result (``climate_check:<crop id>``).
    """

    month: int
    suitable: bool
    basis: str = "planting_months"
    climate_status: str | None = None
    reference: str = ""


@dataclass(frozen=True, slots=True)
class SetpointComparison:
    """The measured air temperature against the minimum / maximum of a season mode (information only, stage PR).

    ``status`` is ``ok``, ``below``, ``above`` or ``unknown`` (no measurement or no temperature setpoint). Nothing is controlled.
    """

    status: str
    measured: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    causes: tuple[str, ...] = ()


def compare_air_temperature(mode: SeasonMode | None, measured: float | None) -> SetpointComparison:
    """Compare a measured air temperature with the setpoints of a season mode: ok, below, above or unknown.

    Unknown (with the causes) without a mode, without a measurement, or when the mode sets neither a minimum nor a maximum.
    A mode that sets only one end is compared with that end. Pure information: it changes nothing and controls nothing.
    """
    if mode is None:
        return SetpointComparison(UNKNOWN, measured, causes=(note("season.no_active_season_mode"),))
    lo, hi = mode.air_temperature_min, mode.air_temperature_max
    if lo is None and hi is None:
        return SetpointComparison(UNKNOWN, measured, causes=(note("season.mode_has_no_temperature_setpoint"),))
    if measured is None or not math.isfinite(measured):
        return SetpointComparison(UNKNOWN, None, lo, hi, causes=(note("season.no_air_temperature_measured"),))
    if lo is not None and measured < lo:
        return SetpointComparison("below", measured, lo, hi)
    if hi is not None and measured > hi:
        return SetpointComparison("above", measured, lo, hi)
    return SetpointComparison("ok", measured, lo, hi)


@dataclass(frozen=True, slots=True)
class ChecklistItem:
    """One item of a winter-in / winter-out checklist."""

    key: str
    done: bool
    done_at: datetime | None = None


_CHECKLISTS = {
    "in": ("empty_and_clean_tanks", "store_and_calibrate_probes", "test_run"),
    "out": ("empty_and_clean_tanks", "store_and_calibrate_probes", "test_run"),
}  # spec section C lists the three tasks once for winter-in and winter-out


def checklist_keys(direction: str) -> tuple[str, ...] | None:
    """Item keys of the winter-in (``in``) or winter-out (``out``) checklist; ``None`` for another direction."""
    return _CHECKLISTS.get(direction)


def open_checklist_round(repository: object, greenhouse_id: str, direction: str) -> SeasonChecklistRound | None:
    """The open (not archived) checklist round of a greenhouse and direction, the latest if there are several."""
    if repository is None:
        return None
    rounds = [
        r
        for r in repository.list(SeasonChecklistRound)  # type: ignore[attr-defined]
        if isinstance(r, SeasonChecklistRound) and r.greenhouse_id == greenhouse_id and r.direction == direction
    ]
    if not rounds:
        return None
    return max(rounds, key=lambda r: r.started_at or datetime.min.replace(tzinfo=UTC))


def active_mode_change(repository: object, greenhouse: Greenhouse) -> SeasonModeChange | None:
    """The switch that set the active season mode of ``greenhouse`` (the latest to it, by hand or automatic)."""
    if repository is None or greenhouse.season_mode_id is None:
        return None
    changes = [
        c
        for c in repository.list(SeasonModeChange)  # type: ignore[attr-defined]
        if isinstance(c, SeasonModeChange) and c.greenhouse_id == greenhouse.id and c.to_mode_id == greenhouse.season_mode_id
        and c.at is not None
    ]  # fmt: skip
    return max(changes, key=lambda c: c.at) if changes else None  # type: ignore[arg-type, return-value]


def last_mode_change(repository: object, greenhouse: Greenhouse) -> datetime | None:
    """When the active season mode of ``greenhouse`` was set (latest switch to it); ``None`` if not recorded."""
    change = active_mode_change(repository, greenhouse)
    return change.at if change is not None else None


def _forward(series: Sequence[tuple[date, float]] | None, today: date, window: int, name: str) -> SignalData:
    """Daily values of ``series`` for the days ``today .. today + window - 1`` (sorted); missing when none is given."""
    if series is None:
        return SignalData(missing=name)
    last = today + timedelta(days=window)
    days: Mapping[date, float] = {d: float(v) for d, v in series if today <= d < last and math.isfinite(v)}
    if not days:
        return SignalData(missing=f"{name} for the days from {today.isoformat()}")
    return SignalData(tuple(v for _, v in sorted(days.items())))


class SeasonClimateModule(FunctionModule):
    """Module C: planting windows and season checklists on stored data."""

    info = ModuleInfo(
        code="C",
        key="season_climate",
        stage=Stage.V1,
        operations=("recommend_season_mode", "planting_windows", "season_checklist"),
    )

    def recommend_season_mode(  # noqa: PLR0913
        self,
        greenhouse_id: str,
        when: datetime,
        *,
        forecast_min_temperature: Sequence[tuple[date, float]] | None = None,
        daylight_dli: Sequence[tuple[date, float]] | None = None,
        dli_target: float | None = None,
        lamp_dli_capacity: float | None = None,
        mode_changed_at: datetime | None = None,
    ) -> Result[SeasonRecommendation]:
        """Recommend the season mode; never applies it. Conditions come from ``SeasonMode.rules`` or the defaults.

        Inputs (all optional; a missing input leaves the conditions that need it undecided and names it):
        ``forecast_min_temperature`` daily outdoor minimum forecast ``(date, degC)``; ``daylight_dli`` forecast
        daylight DLI per day ``(date, mol/m2/d)``; ``dli_target`` the DLI the crops need (mol/m2/d);
        ``lamp_dli_capacity`` the DLI the lamps can add per day (0.0 when there are none); ``mode_changed_at`` when
        the active mode was set (the minimum dwell is only enforced when known). The outdoor temperature sensor is
        found through the generic sensor assignments (``OUTDOOR_TEMPERATURE``). Forecast windows start at the date
        of ``when``; sensor windows are the complete days before it.
        Unknown when no condition could be decided; otherwise estimated, with the undecided conditions named.
        """
        if when.tzinfo is None:
            return Result.unknown(note("season.when_must_timezone_aware"))
        greenhouse = self._find(Greenhouse, greenhouse_id)
        if greenhouse is None:
            return Result.unknown(note("facility.greenhouse_not_found", greenhouse_id=greenhouse_id))
        global_repo = self.context.global_repository  # season modes are cross-entry records
        if global_repo is None:
            return Result.unknown(note("season.season_modes_not_available_no"))
        modes = [m for m in global_repo.list(SeasonMode) if isinstance(m, SeasonMode) and not m.archived]
        if not modes:
            return Result.unknown(note("season.no_season_modes_defined"))
        rules = [effective_rules(m) for m in modes]
        current_id = greenhouse.season_mode_id
        current = next((r for r in rules if r.mode_id == current_id), None)
        if current is not None and current.required_margin_k is not None:
            margin_k, margin_prov = current.required_margin_k, current.margin_provenance
        else:
            margin_k, margin_prov = DEFAULT_REQUIRED_MARGIN_K, DEVELOPER_DEFAULT
        cache: dict[tuple[str, int], SignalData] = {}

        def provider(cond: SeasonCondition) -> SignalData:
            key = (cond.signal, cond.window_days)
            if key not in cache:
                cache[key] = self._signal(
                    cond,
                    greenhouse_id,
                    when,
                    margin_k,
                    forecast_min_temperature,
                    daylight_dli,
                    dli_target,
                    lamp_dli_capacity,
                )
            return cache[key]

        decision = decide(current_id, rules, provider)
        if decision.target_id is None:
            return Result.unknown(note("season.no_season_mode_can_recommended", causes=decision.assumptions))
        if not any(e.passed is not None for e in decision.evaluations):
            causes = decision.undecided or (note("season.no_conditions_defined"),)
            return Result.unknown(note("season.no_condition_could_decided", causes=causes))

        target_id = decision.target_id
        reasons = list(decision.reasons)
        assumptions = [
            note("season.recommendation_forecast_sensor_switch_on" if greenhouse.season_auto_switch else "season.recommendation_forecast_sensor_switch_off"),
            *decision.assumptions,
            *(note("season.undecided_treated_as_not_met", undecided=u) for u in decision.undecided),
        ]
        pending = None
        if target_id != current_id and current is not None:
            if mode_changed_at is None:
                assumptions.append(note("season.time_last_mode_change_unknown"))
            elif when - mode_changed_at < timedelta(days=current.min_dwell_days):
                pending = target_id
                reasons.append(
                    note(
                        "season.minimum_dwell_not_elapsed",
                        days=current.min_dwell_days, provenance=current.dwell_provenance, current_id=current_id, target_id=target_id,
                    )
                )
                target_id = current_id
        names = {r.mode_id: r.name for r in rules}
        recommendation = SeasonRecommendation(
            season_mode_id=target_id,  # type: ignore[arg-type]
            reasons=tuple(reasons),
            season_mode_name=names.get(target_id, ""),  # type: ignore[arg-type]
            current_mode_id=current_id,
            changed=target_id != current_id,
            pending_mode_id=pending,
            evaluations=decision.evaluations,
            margin_k=margin_k,
            margin_provenance=margin_prov,
        )
        return Result.estimated(recommendation, assumptions)

    def _signal(  # noqa: PLR0911, PLR0913
        self,
        cond: SeasonCondition,
        greenhouse_id: str,
        when: datetime,
        margin_k: float,
        forecast: Sequence[tuple[date, float]] | None,
        daylight: Sequence[tuple[date, float]] | None,
        dli_target: float | None,
        lamp_capacity: float | None,
    ) -> SignalData:
        """Daily values of one signal for the condition's window, or the name of the missing input."""
        signal, window, today = cond.signal, max(int(cond.window_days), 1), when.date()
        if signal == FORECAST_MIN:
            return _forward(forecast, today, window, "forecast_min_temperature")
        if signal == DAYLIGHT_DLI:
            return _forward(daylight, today, window, "daylight_dli")
        if signal in (DLI_GAP, DLI_UNFILLED):
            if dli_target is None:
                return SignalData(missing="dli_target")
            if signal == DLI_UNFILLED and lamp_capacity is None:
                return SignalData(missing="lamp_dli_capacity")
            base = _forward(daylight, today, window, "daylight_dli")
            if base.missing is not None:
                return base
            extra = lamp_capacity if signal == DLI_UNFILLED and lamp_capacity is not None else 0.0
            return SignalData(tuple(dli_target - v - extra for v in base.values))
        if signal == REQUIRED_MIN:
            return self._required_min(margin_k)
        if signal == FORECAST_MARGIN:
            required = self._required_min(margin_k)
            if required.missing is not None:
                return required
            base = _forward(forecast, today, window, "forecast_min_temperature")
            if base.missing is not None:
                return base
            return SignalData(tuple(v - required.values[0] for v in base.values), note=required.note)
        if signal == PLANNED_CROPS:
            plantings = self._active_plantings()
            if plantings is None:
                return SignalData(missing="plantings (no repository)")
            return SignalData((float(len(plantings)),), scalar=True)
        if signal == OUTDOOR_MEAN:
            return self._outdoor_mean(greenhouse_id, when, window)
        return SignalData(missing=f"unknown signal {signal!r}")

    def _active_plantings(self) -> list[Planting] | None:
        repo = self.context.repository
        if repo is None:
            return None
        return [
            p
            for p in repo.list(Planting)
            if isinstance(p, Planting) and not p.archived and p.status in (PlantingStatus.PLANNED, PlantingStatus.ACTIVE)
        ]

    def _required_min(self, margin_k: float) -> SignalData:
        """Highest ``air_temperature_min`` of the active and planned crops plus the margin (scalar)."""
        plantings = self._active_plantings()
        if plantings is None:
            return SignalData(missing="plantings (no repository)")
        minima: list[float] = []
        without = 0
        for crop_id in {p.crop_id for p in plantings}:
            crop = self._find(Crop, crop_id, global_store=True)
            value = crop.climate.air_temperature_min if crop is not None else None
            if value is None:
                without += 1
            else:
                minima.append(value)
        if not minima:
            return SignalData(missing="air_temperature_min of an active or planned crop")
        detail = note("season.crops_without_air_temperature_min", count=without) if without else ""
        return SignalData((max(minima) + margin_k,), scalar=True, note=detail)

    def _outdoor_mean(self, greenhouse_id: str, when: datetime, window: int) -> SignalData:
        """Daily means of the assigned outdoor temperature sensor over the ``window`` complete days before today."""
        repo = self.context.repository
        assignment = (
            find_assignment(repo, MeasuredQuantity.OUTDOOR_TEMPERATURE, "greenhouse", greenhouse_id) if repo else None
        )
        if assignment is None:
            return SignalData(missing="sensor assignment for outdoor_temperature")
        midnight = datetime.min.time()
        end = datetime.combine(when.date(), midnight, tzinfo=when.tzinfo)
        start = end - timedelta(days=window)
        series = self.context.interfaces.time_series_source.read(assignment.entity_id, start, end)
        if series.status not in (ResultStatus.VALID, ResultStatus.ESTIMATED):
            return SignalData(missing=f"outdoor temperature series ({'; '.join(series.causes) or series.status.value})")
        per_day: dict[date, list[float]] = defaultdict(list)
        point: SeriesPoint
        for point in series.value or ():
            if (
                not start <= point.time < end
                or not math.isfinite(point.value)
                or (assignment.valid_min is not None and point.value < assignment.valid_min)
                or (assignment.valid_max is not None and point.value > assignment.valid_max)
            ):
                continue
            per_day[point.time.astimezone(when.tzinfo).date()].append(point.value)
        means = tuple(sum(v) / len(v) for _, v in sorted(per_day.items()))
        if not means:
            return SignalData(missing=f"readings of {assignment.entity_id!r} in the last {window} days")
        return SignalData(
            means, min_values=math.ceil(window / 2), note=note("season.daily_means_are_plain_averages")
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

    def planting_windows(
        self, crop_id: str, greenhouse_id: str, climate: ClimateWindows | None = None
    ) -> Result[tuple[PlantingWindow, ...]]:
        """Planting window of a crop per month: the entered months, with the climate check as a second source (stage PR).

        ``climate`` is the climate check of the crop over the next twelve months (``core/climate_check.climate_windows``),
        passed in by the caller. A crop with planting months (``seasonal.suitable_months``) keeps them as the window; each
        month also carries the climate status of a start in it. A crop without planting months gets the window derived
        from the climate check: a month counts as suitable when the climate check of a start in it is ok or borderline
        (planting out without heating: the plant-out limits and the earliest unheated date of the verdict), unsuitable when
        it is too cold; a month the climate check does not decide stays out of the list (never read as suitable). Derived
        months say so (``basis`` ``climate``) and refer to the climate result. Unknown when neither source decides.
        """
        crop = self._find(Crop, crop_id, global_store=True)
        if crop is None:
            return Result.unknown(note("assistant.crop_not_found", crop_id=crop_id))
        if self._find(Greenhouse, greenhouse_id) is None:
            return Result.unknown(note("facility.greenhouse_not_found", greenhouse_id=greenhouse_id))
        status = {m.month: m.status for m in climate.months} if climate is not None else {}
        reference = climate.reference if climate is not None else ""
        months = set(crop.seasonal.suitable_months)
        if months:
            windows = tuple(
                PlantingWindow(m, m in months, "planting_months", status.get(m), reference if m in status else "") for m in range(1, 13)
            )
            notes = [note("season.suitable_months_crop_only_climate" if climate is None else "season.months_entered_climate_beside")]
            if climate is not None:
                notes.extend(climate.notes)  # stage C1: the end of the season
            return Result.estimated(windows, notes)
        if climate is None:
            return Result.unknown(note("season.crop_has_no_suitable_months", crop_id=crop_id))
        decided = [m for m in climate.months if m.status != UNKNOWN]
        if not decided:
            return Result.unknown(
                note("season.crop_has_no_suitable_months", crop_id=crop_id),
                note("season.climate_check_decides_no_month", crop_id=crop_id),
                *(c if hasattr(c, "key") else note("season.climate_check_cause", cause=str(c)) for c in climate.causes),
            )
        windows = tuple(
            PlantingWindow(m.month, m.status in (OK, BORDERLINE), "climate", m.status, climate.reference)
            for m in sorted(decided, key=lambda x: x.month)
        )
        notes = [
            note("season.window_derived_from_climate", crop_id=crop_id, reference=climate.reference),
            note("season.window_climate_month_start_checked"),
        ]
        if climate.earliest is not None:
            notes.append(note("season.window_earliest_unheated", date=climate.earliest.isoformat()))
        if climate.earliest_heated is not None:
            notes.append(note("season.window_earliest_heated", date=climate.earliest_heated.isoformat()))
        if any(m.status == BORDERLINE for m in decided):
            notes.append(note("season.window_borderline_months"))
        notes.extend(climate.notes)  # stage C1: the end of the season
        return Result.estimated(windows, notes)

    def season_checklist(self, greenhouse_id: str, direction: str) -> Result[tuple[ChecklistItem, ...]]:
        """Winter-in (``"in"``) or winter-out (``"out"``) checklist, items from the specification.

        An item is done when the open (not archived) checklist round of the greenhouse and direction has it ticked;
        without a round every item is open. A reset archives the round, so the list starts open again.
        """
        if self._find(Greenhouse, greenhouse_id) is None:
            return Result.unknown(note("facility.greenhouse_not_found", greenhouse_id=greenhouse_id))
        keys = checklist_keys(direction)
        if keys is None:
            return Result.unknown(note("season.direction_must_or_out", direction=direction))
        current = open_checklist_round(self.context.repository, greenhouse_id, direction)
        done = current.done if current is not None else {}
        return Result.valid(tuple(ChecklistItem(key, key in done, done.get(key)) for key in keys))

    def probe(self) -> dict[str, Result]:
        """Call every operation with neutral input."""
        return {
            "recommend_season_mode": self.recommend_season_mode("probe", datetime(2026, 1, 1, tzinfo=UTC)),
            "planting_windows": self.planting_windows("probe", "probe"),
            "season_checklist": self.season_checklist("probe", "in"),
        }

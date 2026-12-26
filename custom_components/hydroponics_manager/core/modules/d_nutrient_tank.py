"""Module D "Nährlösung, Tank und Material" (nutrient solution, tank, material), spec section 5 D, lines 519-527.

Stage: V1. Partly filled (session 5), read-only: ``fertilizer_stock`` (stock minus recorded dosing) and
``recipe_doses`` (recipe scaled to a volume) work on stored data. ``forecast_tank_empty`` (session 9) extrapolates the fill level of the level sensor over a window the caller
chooses. ``advise_tank_change`` counts days since the last tank change event against a configurable interval.
Stage P2: the circuit events are recorded by hand (``core/circuit_events.py``), and ``probe_calibration`` judges the age
of the last calibration of every pH/EC probe against its interval (developer default). Nothing is dosed or refilled.
Stage D2: a reorder threshold per fertilizer (own value, else a developer default share of the stock entered last) and a
restock from a given time (developer decision 32); the EC drift since the last tank change in the tank change advice,
display only (developer decision 18).
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from datetime import UTC, datetime, timedelta

from ..approval import Coverage, crop_coverage, granted_approvals, target_coverage
from ..crop_conditions import ConditionCheck, root_zone_check, vpd_check
from ..errors import DomainError
from ..fertilizer_fit import DoseFit, fit_dose
from ..model.circuit import Circuit, CircuitEvent, CircuitEventKind, Fertilizer, MeasuredQuantity, Recipe, SensorAssignment, Tank
from ..model.crops import ApprovalTargetKind, Crop
from ..nutrient_recipes import (
    CircuitCrop,
    CircuitProposal,
    CropProposal,
    CurrentRecipe,
    Deviation,
    RecipeEntry,
    choose_for_crop,
    circuit_crops,
    circuit_system,
    current_recipe,
    deviations,
    find_entry,
    crop_key,
    propose_for_circuit,
)
from ..nutrient_circuit import NutrientGrouping, nutrient_grouping, ph_ec_ranges, salt_tolerance_notes, tolerance_limits
from ..nutrient_compromise import intolerance_notes, ph_limits_of, settings_of, tolerance_of
from ..sensors import find_assignment
from ..status import Result, combine
from ..texts import Note, note
from ..vpd import vpd_kpa
from .base import FunctionModule, ModuleInfo, Stage

# Developer default, NOT a sourced value: a changeable proposal for the tank change interval. The user overrides it
# per circuit with ``Circuit.tank_change_interval_days``. Whenever it is used, the result says so in its assumptions.
TANK_CHANGE_INTERVAL_DEFAULT_DAYS = 21.0
# Developer default (behaviour, not a plant fact): advice turns from "ok" to "due" this many days before the interval ends.
TANK_CHANGE_DUE_WINDOW_DAYS = 3.0
# Developer default, NOT a sourced value: days after a calibration when a pH or EC probe should be calibrated again. The
# user overrides it per sensor with ``SensorAssignment.calibration_interval_days``; results name it when it is used.
# Support (stage Q, owner question 12; the owner's probe model is unknown, so the number stays a developer default):
# Milwaukee MW100 PRO pH manual ISTMW10011/20 (read): "It is suggested the meter be calibrated at least once a month, after a
# prolonged period of inactivity, and after electrode replacement."
# https://res.cloudinary.com/iwh/image/upload/q_auto,g_center/assets/1/26/Milwaukee_Instruments_MW100_Manual.pdf
# Milwaukee MW301/302/401/402 EC manual (search snippet, not read): "re-calibrated at least once a month, or whenever the probe or
# battery is changed." https://www.pacificsensortech.com.au/wp-content/uploads/2020/03/MW301_302_401_402-User-Manual.pdf
# Milwaukee pH55/pH56 pens ISTPH5611/20 (read): "frequent calibration ... is recommended" (qualitative, no number).
# https://www.pacificsensortech.com.au/wp-content/uploads/2020/03/pH56-Manual.pdf
# Events that call for a calibration earlier (named by Milwaukee): probe replaced, long inactivity, aggressive sample, odd reading.
CALIBRATION_INTERVAL_DEFAULT_DAYS = 30.0
# Developer default (stage NR): a sensor reading older than this many minutes is not used for the root zone and VPD checks.
CONDITION_READING_MAX_AGE_MINUTES = 120.0
# Developer default: a calibration turns from "ok" to "due" this many days before its interval ends.
CALIBRATION_DUE_WINDOW_DAYS = 3.0
# Developer default, NOT a sourced value (developer decision 32): without an own reorder threshold a fertilizer is to be
# reordered once its remaining stock is at or below this share of the stock the user entered last. The user overrides it
# per fertilizer with ``Fertilizer.reorder_threshold_ml``; results name it when it is used.
FERTILIZER_REORDER_DEFAULT_SHARE = 0.20
#: Quantities whose probes drift and need calibration.
CALIBRATED_QUANTITIES = (MeasuredQuantity.PH, MeasuredQuantity.EC)


@dataclass(frozen=True, slots=True)
class ProbeCalibration:
    """Calibration state of one pH or EC probe: ``ok``, ``due``, ``overdue`` or ``never`` (no calibration recorded)."""

    assignment_id: str
    quantity: str
    entity_id: str
    scope_kind: str | None
    scope_id: str | None
    calibrated_at: datetime | None
    age_days: float | None
    interval_days: float
    provenance: str  # "user setting" or "developer default"
    state: str


@dataclass(frozen=True, slots=True)
class TankForecast:
    """Days until the tank is empty, derived from consumption."""

    days_until_empty: float
    level_l: float = 0.0
    consumption_l_per_day: float = 0.0
    tank_id: str | None = None  # None = the implicit tank of a circuit without tank records
    tank_name: str = ""


@dataclass(frozen=True, slots=True)
class FertilizerStock:
    """Remaining fertilizer stock in ml and whether it is to be reordered (remaining at or below the threshold)."""

    fertilizer_id: str
    remaining_ml: float
    reorder_warning: bool | None  # True = remaining stock at or below the reorder threshold
    reorder_threshold_ml: float | None = None
    threshold_provenance: str = ""  # "user setting" or "developer default"
    stock_ml: float | None = None  # the stock the user entered last
    stock_set_at: datetime | None = None  # when it was entered; None = before the first recorded circuit event
    dosed_ml: float = 0.0  # dosed since the stock was entered (this entry's circuit events)


@dataclass(frozen=True, slots=True)
class EcDrift:
    """EC drift since the last tank change (display only, never a trigger: developer decision 18).

    ``ec_after_change`` is the EC recorded with the last tank change, ``ec_now`` the latest EC after it (from the EC
    sensor of the circuit or a later circuit event), ``drift_ms_cm`` = ``ec_now - ec_after_change`` (mS/cm).
    """

    ec_after_change: float
    ec_now: float
    ec_now_at: datetime
    source: str  # "sensor" or "event"
    drift_ms_cm: float


@dataclass(frozen=True, slots=True)
class TankChangeAdvice:
    """Tank change recommendation: days since the last change against an interval, optional top-up trigger."""

    change_recommended: bool
    reasons: tuple[str, ...]  # names of the rules that fired
    advice: str = "ok"  # "ok" | "due" | "overdue"
    days_since_change: float = 0.0
    days_remaining: float = 0.0  # negative once the interval is exceeded
    trigger: str | None = None  # first rule that fired: "interval_days" or "topup_ratio"; None = none fired
    rules: tuple[TankChangeRule, ...] = ()
    ec_drift: EcDrift | None = None  # display only; None = unknown (the reason is in the assumptions)


@dataclass(frozen=True, slots=True)
class TankChangeRule:
    """One evaluated rule: measured value, threshold, where the threshold comes from, whether it fired."""

    name: str
    value: float
    threshold: float
    provenance: str  # "user setting" or "developer default"
    fired: bool


@dataclass(frozen=True, slots=True)
class RecipeDose:
    """Fertilizer amount for one recipe item, scaled to a tank volume."""

    fertilizer_id: str
    ml: float


@dataclass(frozen=True, slots=True)
class CropRecipes:
    """The registry recipes of one crop in its phase on a circuit, with the choice and each recipe against the current one."""

    proposal: CropProposal
    #: Per recipe (group id): its elements against the circuit's current recipe (empty when that is unknown).
    against_current: tuple[tuple[str, tuple[Deviation, ...]], ...] = ()


@dataclass(frozen=True, slots=True)
class RecipeView:
    """The nutrient view of a circuit (or one crop): matching registry recipes next to the circuit's current recipe."""

    circuit_id: str | None
    system: str | None
    crops: tuple[CropRecipes, ...]
    current: CurrentRecipe | None
    current_causes: tuple[Note, ...]


@dataclass(frozen=True, slots=True)
class FertilizerDose:
    """The dose of the user's fertilizers for one registry recipe (a fit, nothing is dosed)."""

    circuit_id: str | None
    recipe: RecipeEntry
    fit: DoseFit


@dataclass(frozen=True, slots=True)
class CropConditions:
    """Root zone and VPD of one crop on a circuit against the current readings (``not_checked`` where data is missing)."""

    crop_id: str
    variety_id: str | None
    root_zone: ConditionCheck
    vpd: ConditionCheck


class NutrientTankModule(FunctionModule):
    """Module D: fertilizer stock, recipe doses, tank forecast, tank change advice and probe calibration state."""

    info = ModuleInfo(
        code="D",
        key="nutrient_tank",
        stage=Stage.V1,
        operations=(
            "forecast_tank_empty", "fertilizer_stock", "advise_tank_change", "recipe_doses", "probe_calibration",
            "nutrient_recipes", "propose_nutrient_recipe", "fertilizer_dose", "crop_conditions", "nutrient_grouping",
        ),
    )

    def tank_ids(self, circuit_id: str) -> list[str | None]:
        """Ids of the tanks of a circuit; ``[None]`` for the implicit tank of a circuit without tank records."""
        repo = self.context.repository
        if repo is None:
            return []
        tanks = sorted(t.id for t in repo.list(Tank) if isinstance(t, Tank) and not t.archived and t.circuit_id == circuit_id)
        return list(tanks) if tanks else [None]

    def level_drop(
        self, circuit_id: str, start: datetime, end: datetime, tank_id: str | None = None
    ) -> Result[tuple[float, float, datetime]]:
        """Litres the tank level fell between ``start`` and ``end`` (rising steps ignored), the last level read and the
        time of the first usable reading (the readings cover the window only from there on).

        Read from the level sensor assignment of the circuit (see ``forecast_tank_empty``); at least two usable
        readings and a fall are needed, otherwise unknown. Shared with module G (water uptake). A circuit with
        several tanks needs ``tank_id``; the tank of a circuit without tank records is the implicit one.
        """
        circuit = self._find(Circuit, circuit_id)
        repo = self.context.repository
        if circuit is None or repo is None:
            return Result.unknown(note("nutrient.circuit_not_found", circuit_id=circuit_id))
        ids = self.tank_ids(circuit_id)
        if tank_id is None and len(ids) > 1:
            return Result.unknown(note(
                "nutrient.circuit_has_tanks_name_one",
                circuit_id=circuit_id,
                count=len(ids),
            ))
        if tank_id is None:
            tank_id = ids[0]
        elif tank_id not in ids:
            return Result.unknown(note(
                "nutrient.tank_does_not_belong_circuit",
                tank_id=tank_id,
                circuit_id=circuit_id,
            ))
        if tank_id is None:
            entity = circuit.level_source_entity
        else:
            tank = self._find(Tank, tank_id)
            entity = tank.level_source_entity if tank is not None else None
        if not entity:
            return Result.unknown(note("nutrient.circuit_or_tank_has_no", circuit_id=circuit_id))
        assignment = next(
            (
                a
                for a in repo.list(SensorAssignment)
                if isinstance(a, SensorAssignment) and a.entity_id == entity and a.quantity is MeasuredQuantity.LEVEL
            ),
            None,
        )
        if assignment is None:
            return Result.unknown(note("nutrient.no_level_sensor_assignment", entity=entity))
        series = self.context.interfaces.time_series_source.read(entity, start, end)
        if series.value is None:
            return combine(None, [series])
        points = sorted(
            (
                p
                for p in series.value
                if p.time < end
                and math.isfinite(p.value)
                and (assignment.valid_min is None or p.value >= assignment.valid_min)
                and (assignment.valid_max is None or p.value <= assignment.valid_max)
            ),
            key=lambda p: p.time,
        )
        if len(points) < 2:  # noqa: PLR2004
            return Result.unknown(note("nutrient.fewer_than_two_usable_level"))
        fallen = sum(max(0.0, earlier.value - later.value) for earlier, later in zip(points, points[1:], strict=False))
        if fallen <= 0:
            return Result.unknown(note("nutrient.level_did_not_fall_window"))
        return Result.estimated(
            (fallen, points[-1].value, points[0].time),
            [
                note("nutrient.fall_sum_falling_level_steps"),
                note("nutrient.sensor_noise_counted_as_consumption"),
                *series.assumptions,
            ],
        )

    def forecast_tank_empty(
        self, circuit_id: str, when: datetime, window_days: float, tank_id: str | None = None
    ) -> Result[TankForecast]:
        """Forecast "tank empty in X days" from the level sensor of the circuit.

        The level is read from the sensor assignment (quantity level) whose entity is the circuit's
        ``level_source_entity``, in litres (other units are converted, a percent or length sensor is not supported and
        gives unknown). The consumption is the sum of all falling steps between consecutive readings in the window of
        ``window_days`` before ``when`` divided by the time the readings cover (from the first usable reading to
        ``when``, at most the window; a new sensor or purged history covers less); rising steps (refills) are ignored. The days left
        are the last level before ``when`` divided by that consumption, empty meaning a level of zero. Without two
        readings or without any fall in the window the result is unknown, never infinite. The window is chosen by
        the caller; no default exists. Sensor noise counts as consumption; readings outside the assignment's valid
        range are dropped.
        """
        if window_days <= 0:
            return Result.unknown(note("nutrient.window_must_longer_than_zero"))
        drop = self.level_drop(circuit_id, when - timedelta(days=window_days), when, tank_id)
        if drop.value is None:
            return combine(None, [drop])
        fallen, level, first = drop.value
        span_days = min(window_days, (when - first).total_seconds() / 86400)
        if span_days <= 0:
            return Result.unknown(note("nutrient.level_readings_cover_no_time"))
        per_day = fallen / span_days
        resolved = tank_id or (self.tank_ids(circuit_id) or [None])[0]
        tank = self._find(Tank, resolved) if resolved else None
        name = tank.name if tank is not None else ""
        covered = []
        if span_days < window_days * 0.99:  # noqa: PLR2004 - a first reading just after the window start is not news
            covered.append(note("nutrient.level_readings_cover_only_span", span_days=span_days, window_days=window_days))
        return Result.estimated(
            TankForecast(max(0.0, level) / per_day, level, per_day, resolved, name),
            [
                note("nutrient.consumption_sum_falling_level_steps", window_days=window_days),
                *covered,
                note("nutrient.sensor_noise_counted_as_consumption_2"),
                note("nutrient.tank_counts_as_empty_at"),
                note("nutrient.last_reading_before_now_taken"),
                *drop.assumptions,
            ],
        )

    def tank_forecasts(self, circuit_id: str, when: datetime, window_days: float) -> Result[tuple[TankForecast, ...]]:
        """Forecast every tank of a circuit separately (each has its own level and its own consumption).

        Tanks without a usable forecast are named in the assumptions; unknown if no tank has one. The tanks of a
        circuit carry the same nutrient solution; how they empty relative to each other is not modelled.
        """
        if self.context.repository is None or self._find(Circuit, circuit_id) is None:
            return Result.unknown(note("nutrient.circuit_not_found", circuit_id=circuit_id))
        forecasts: list[TankForecast] = []
        notes: list[str] = []
        for tank_id in self.tank_ids(circuit_id):
            part = self.forecast_tank_empty(circuit_id, when, window_days, tank_id)
            if part.value is None:
                notes.append(note(
                    "nutrient.tank_has_no_forecast",
                    value=tank_id or 'implicit',
                    causes=part.causes,
                ))
            else:
                forecasts.append(part.value)
                notes.extend(part.assumptions)
        if not forecasts:
            return Result.unknown(note("nutrient.no_tank_circuit_has_usable_forecast", causes=notes))
        return Result.estimated(tuple(forecasts), list(dict.fromkeys(notes)))

    def _find[T](self, cls: type[T], record_id: str, *, global_store: bool = False) -> T | None:
        repo = self.context.global_repository if global_store else self.context.repository
        if repo is None:
            return None
        try:
            record = repo.get(cls, record_id)  # type: ignore[arg-type]
        except DomainError:
            return None
        return None if record.archived else record  # type: ignore[return-value]

    def fertilizer_stock(self, fertilizer_id: str) -> Result[FertilizerStock]:
        """Fertilizer stock in ml: the entered ``stock_ml`` minus the amounts dosed since it was entered (this entry).

        The stock entered last counts from ``stock_set_at``: circuit events at or after it are subtracted. A stock
        without that time (entered when the fertilizer was created) is taken as the stock before the first recorded
        event, so every event is subtracted. Estimated, because events of other entries are not visible. The reorder
        warning is ``True`` when the remaining stock is at or below the reorder threshold: the fertilizer's own
        ``reorder_threshold_ml``, else ``FERTILIZER_REORDER_DEFAULT_SHARE`` of the entered stock (developer default,
        developer decision 32, named in the assumptions). Overbooked stock is contradictory.
        """
        fertilizer = self._find(Fertilizer, fertilizer_id, global_store=True)
        if fertilizer is None:
            return Result.unknown(note("nutrient.fertilizer_not_found", fertilizer_id=fertilizer_id))
        if fertilizer.stock_ml is None:
            return Result.unknown(note(
                "nutrient.fertilizer_has_no_stock_set",
                fertilizer_id=fertilizer_id,
            ))
        repo = self.context.repository
        events = [e for e in repo.list(CircuitEvent) if isinstance(e, CircuitEvent)] if repo is not None else []
        since = fertilizer.stock_set_at
        assumptions = [note("nutrient.only_circuit_events_this_entry")]
        if since is None:
            assumptions.insert(0, note("nutrient.stock_taken_as_amount_before_first_event"))
        else:
            undated = [e for e in events if e.time is None and fertilizer_id in e.fertilizer_ml]
            events = [e for e in events if e.time is not None and e.time >= since]
            assumptions.insert(0, note("nutrient.stock_entered_on_only_dosing_after", day=since.date().isoformat()))
            if undated:
                assumptions.append(note(
                    "nutrient.circuit_events_without_time_not",
                    count=len(undated),
                ))
        dosed = sum(e.fertilizer_ml.get(fertilizer_id, 0.0) for e in events)
        remaining = fertilizer.stock_ml - dosed
        if remaining < 0:
            return Result.contradictory(note(
                "nutrient.recorded_dosing_ml_exceeds_stock",
                dosed=dosed,
                stock_ml=fertilizer.stock_ml,
            ))
        if fertilizer.reorder_threshold_ml is not None:
            threshold, provenance = fertilizer.reorder_threshold_ml, "user setting"
        else:
            threshold, provenance = fertilizer.stock_ml * FERTILIZER_REORDER_DEFAULT_SHARE, "developer default"
            assumptions.append(
                note(
                    "nutrient.no_own_reorder_threshold_developer",
                    fertilizer_reorder_default_share=FERTILIZER_REORDER_DEFAULT_SHARE,
                    threshold=threshold,
                )
            )
        return Result.estimated(
            FertilizerStock(
                fertilizer_id, remaining, remaining <= threshold, threshold, provenance, fertilizer.stock_ml, since, dosed
            ),
            assumptions,
        )

    def last_tank_change(self, circuit_id: str, when: datetime) -> CircuitEvent | None:
        """The latest (not archived) ``TANK_CHANGE`` event of a circuit at or before ``when``; ``None`` without one."""
        repo = self.context.repository
        if repo is None:
            return None
        changes = [
            e
            for e in repo.list(CircuitEvent)
            if isinstance(e, CircuitEvent) and e.circuit_id == circuit_id and e.kind is CircuitEventKind.TANK_CHANGE
            and e.time is not None and e.time <= when
        ]  # fmt: skip
        return max(changes, key=lambda e: e.time) if changes else None  # type: ignore[arg-type, return-value]

    @staticmethod
    def _ec_drift(
        events: list[CircuitEvent], change: CircuitEvent, when: datetime, reading: tuple[datetime, float] | None
    ) -> tuple[EcDrift | None, list[str]]:
        """EC drift since ``change``: its recorded EC against the latest EC after it (display only, decision 18)."""
        key = MeasuredQuantity.EC.value
        start = change.values_after.get(key)
        if start is None:
            return None, [note("nutrient.ec_drift_unknown_no_ec_recorded")]
        candidates = [
            (e.time, e.values_after[key], "event")
            for e in events
            if e is not change and e.time is not None and e.time > change.time and key in e.values_after  # type: ignore[operator]
        ]
        if reading is not None and change.time < reading[0] <= when:  # type: ignore[operator]
            candidates.append((reading[0], reading[1], "sensor"))
        if not candidates:
            return None, [note("nutrient.ec_drift_unknown_no_ec_reading")]
        at, value, source = max(candidates, key=lambda c: c[0])  # type: ignore[arg-type, return-value]
        return EcDrift(start, value, at, source, value - start), [  # type: ignore[arg-type]
            note("nutrient.ec_drift_shown_only")
        ]

    def advise_tank_change(
        self, circuit_id: str, when: datetime, ec_reading: tuple[datetime, float] | None = None
    ) -> Result[TankChangeAdvice]:
        """Advise a tank change: days since the last change against an interval, optional top-up trigger.

        Deliberately simple. The last change is the latest ``TANK_CHANGE`` circuit event at or before ``when``;
        without one there is nothing to count from and the result is unknown. The interval is the circuit's
        ``tank_change_interval_days`` or, if unset, ``TANK_CHANGE_INTERVAL_DEFAULT_DAYS`` (named in the assumptions).
        Advice ``ok`` = more than ``TANK_CHANGE_DUE_WINDOW_DAYS`` left, ``due`` = the interval is reached within that
        window (or the top-up trigger fired), ``overdue`` = the interval is exceeded. The optional second trigger
        (``tank_change_topup_ratio``, off when unset) compares the litres of ``REFILL`` events since the last change
        with ratio times the tank volume. Nothing is dosed; no recipe or dosing logic lives here.

        ``ec_drift`` (display only, developer decision 18) compares the EC recorded with the last change with the latest
        EC after it: ``ec_reading`` (the caller's latest EC sensor reading of the circuit, ``(time, mS/cm)``) or a later
        circuit event with an EC, whichever is newer; unknown with the reason in the assumptions.
        """
        circuit = self._find(Circuit, circuit_id)
        repo = self.context.repository
        if circuit is None or repo is None:
            return Result.unknown(note("nutrient.circuit_not_found", circuit_id=circuit_id))
        events = [
            e
            for e in repo.list(CircuitEvent)
            if isinstance(e, CircuitEvent) and e.circuit_id == circuit_id and not e.archived and e.time is not None and e.time <= when
        ]
        changes = [e for e in events if e.kind is CircuitEventKind.TANK_CHANGE]
        if not changes:
            return Result.unknown(note("nutrient.circuit_has_no_recorded_tank", circuit_id=circuit_id))
        last = max(e.time for e in changes)  # type: ignore[type-var]
        days = (when - last).total_seconds() / 86400.0
        assumptions = [note("nutrient.last_recorded_tank_change_event")]
        rules: list[TankChangeRule] = []

        if circuit.tank_change_interval_days is not None:
            interval = circuit.tank_change_interval_days
            provenance = "user setting"
        else:
            interval = TANK_CHANGE_INTERVAL_DEFAULT_DAYS
            provenance = "developer default"
            assumptions.append(
                note("nutrient.no_interval_set_circuit_developer", interval=interval)
            )
        remaining = interval - days
        interval_state = "overdue" if remaining < 0 else "due" if remaining <= TANK_CHANGE_DUE_WINDOW_DAYS else "ok"
        rules.append(TankChangeRule("interval_days", days, interval, provenance, interval_state != "ok"))
        assumptions.append(
            note(
                "nutrient.due_means_days_or_fewer",
                tank_change_due_window_days=TANK_CHANGE_DUE_WINDOW_DAYS,
            )
        )

        states = [interval_state]
        if circuit.tank_change_topup_ratio is not None:
            if circuit.volume_l is None:
                return Result.unknown(note(
                    "nutrient.circuit_has_top_up_ratio",
                    circuit_id=circuit_id,
                ))
            refills = [e for e in events if e.kind is CircuitEventKind.REFILL and e.time > last]  # type: ignore[operator]
            if any(e.water_l is None for e in refills):
                assumptions.append(note("nutrient.refill_events_without_water_amount"))
            topped_up = sum(e.water_l or 0.0 for e in refills)
            ratio = topped_up / circuit.volume_l
            fired = ratio >= circuit.tank_change_topup_ratio
            rules.append(TankChangeRule("topup_ratio", ratio, circuit.tank_change_topup_ratio, "user setting", fired))
            if fired:
                states.append("due")
            assumptions.append(note("nutrient.top_up_volume_sum_refill"))

        advice = "overdue" if "overdue" in states else "due" if "due" in states else "ok"
        fired_names = tuple(r.name for r in rules if r.fired)
        change = [e for e in changes if e.time == last][-1]  # the latest recorded of the same time
        drift, drift_notes = self._ec_drift(events, change, when, ec_reading)
        return Result.estimated(
            TankChangeAdvice(
                change_recommended=advice != "ok",
                reasons=fired_names,
                advice=advice,
                days_since_change=days,
                days_remaining=remaining,
                trigger=fired_names[0] if fired_names else None,
                rules=tuple(rules),
                ec_drift=drift,
            ),
            [*assumptions, *drift_notes],
        )

    def probe_calibration(self, when: datetime) -> Result[tuple[ProbeCalibration, ...]]:
        """Calibration state of every pH and EC probe of this entry at ``when`` (probe drift warning).

        The age is the time since ``SensorAssignment.calibrated_at`` (set when a calibration is recorded). The interval
        is the sensor's ``calibration_interval_days`` or, if unset, ``CALIBRATION_INTERVAL_DEFAULT_DAYS`` (developer
        default, named in the assumptions). ``due`` = at most ``CALIBRATION_DUE_WINDOW_DAYS`` left, ``overdue`` = the
        interval is exceeded, ``never`` = no calibration recorded (the drift is unknown, never "ok"). Unknown without
        any pH or EC sensor.
        """
        repo = self.context.repository
        if repo is None:
            return Result.unknown(note("planning.no_repository"))
        if when.tzinfo is None:
            return Result.unknown(note("planning.when_must_timezone_aware"))
        probes = [
            a for a in repo.list(SensorAssignment) if isinstance(a, SensorAssignment) and a.quantity in CALIBRATED_QUANTITIES
        ]
        if not probes:
            return Result.unknown(note("nutrient.no_ph_or_ec_sensor"))
        rows: list[ProbeCalibration] = []
        defaulted = False
        for probe in sorted(probes, key=lambda a: (a.quantity.value, a.entity_id, a.id)):
            interval = probe.calibration_interval_days
            provenance = "user setting"
            if interval is None:
                interval, provenance, defaulted = CALIBRATION_INTERVAL_DEFAULT_DAYS, "developer default", True
            age = None if probe.calibrated_at is None else (when - probe.calibrated_at).total_seconds() / 86400
            if age is None:
                state = "never"
            elif age > interval:
                state = "overdue"
            elif interval - age <= CALIBRATION_DUE_WINDOW_DAYS:
                state = "due"
            else:
                state = "ok"
            rows.append(
                ProbeCalibration(
                    probe.id, probe.quantity.value, probe.entity_id, probe.scope_kind, probe.scope_id, probe.calibrated_at,
                    age, interval, provenance, state,
                )  # fmt: skip
            )
        assumptions = [
            note("nutrient.age_counts_from_last_recorded"),
            note(
                "nutrient.due_means_days_or_fewer",
                tank_change_due_window_days=CALIBRATION_DUE_WINDOW_DAYS,
            ),
        ]
        if defaulted:
            assumptions.append(
                note(
                    "nutrient.sensors_without_own_interval_use",
                    calibration_interval_default_days=CALIBRATION_INTERVAL_DEFAULT_DAYS,
                )
            )
        if any(r.state == "never" for r in rows):
            assumptions.append(note("nutrient.probe_without_recorded_calibration_has"))
        return Result.estimated(tuple(rows), assumptions)

    def recipe_doses(self, circuit_id: str, phase_key: str, liters: float) -> Result[tuple[RecipeDose, ...]]:
        """Fertilizer amounts (ml per litre times ``liters``) of the recipe for a phase of a circuit.

        Only recipes without a crop are considered, because the call names no crop. A recipe for exactly this
        phase wins over one for all phases; two equally specific recipes are ambiguous, hence unknown.
        Informational only, does not dose.
        """
        if self._find(Circuit, circuit_id) is None:
            return Result.unknown(note("nutrient.circuit_not_found", circuit_id=circuit_id))
        if liters <= 0:
            return Result.unknown(note("nutrient.liters_must_positive"))
        repo = self.context.global_repository
        recipes = [
            r  # type: ignore[misc]
            for r in (repo.list(Recipe) if repo is not None else [])
            if r.circuit_id == circuit_id and r.crop_id is None and r.phase_id in (phase_key, None)  # type: ignore[attr-defined]
        ]
        exact = [r for r in recipes if r.phase_id == phase_key]  # type: ignore[attr-defined]
        chosen = exact or recipes
        if not chosen:
            return Result.unknown(note(
                "nutrient.no_recipe_circuit_phase",
                circuit_id=circuit_id,
                phase_key=phase_key,
            ))
        if len(chosen) > 1:
            return Result.unknown(note(
                "nutrient.equally_specific_recipes_circuit_phase",
                count=len(chosen),
                circuit_id=circuit_id,
                phase_key=phase_key,
            ))
        recipe = chosen[0]
        if not recipe.items:  # type: ignore[attr-defined]
            return Result.unknown(note(
                "nutrient.recipe_has_no_fertilizer_lines",
                recipe_id=recipe.id,
            ))  # type: ignore[attr-defined]
        if any(item.ml_per_l is None for item in recipe.items):  # type: ignore[attr-defined]
            return Result.unknown(note(
                "nutrient.recipe_has_line_without_amount",
                recipe_id=recipe.id,
            ))  # type: ignore[attr-defined]
        doses = tuple(RecipeDose(item.fertilizer_id, item.ml_per_l * liters) for item in recipe.items)  # type: ignore[attr-defined]
        return Result.valid(doses)

    # ---- stage NR: nutrient recipes of the registry ----------------------------------------------------------------

    def _household(self) -> list:
        repos = [self.context.repository] if self.context.repository is not None else []
        return [*repos, *(r for r in self.context.household_repositories if r is not self.context.repository)]

    # ---- stage A1: approved or proposal ------------------------------------------------------------------------------

    def circuit_coverage(self, circuit_id: str | None, when: datetime) -> Coverage:
        """Whether granted approvals of the circuit cover a value of the whole circuit (its recipe, pH and EC) at ``when``.

        Every crop standing on the circuit now (``circuit_crops``: crop and the phase of its plantings) must be covered by an
        approval for its crop and phase or for the crop without a phase; with no crop on the circuit it stays a proposal
        (the rule of the light executor, ``core/approval.target_coverage``). Not an operation; read only.
        """
        repo, glob = self.context.repository, self.context.global_repository
        if repo is None or glob is None or not circuit_id:
            return target_coverage((), ApprovalTargetKind.CIRCUIT, None, ())
        crops = circuit_crops(repo, glob, self._household(), circuit_id, when)
        return target_coverage(granted_approvals(repo), ApprovalTargetKind.CIRCUIT, circuit_id, [(c.crop_id, c.phase_key) for c in crops])

    def crop_coverage(self, circuit_id: str | None, crop_id: str, phase_key: str | None) -> Coverage:
        """Whether a granted approval of the circuit covers the target values of one crop in one phase (stage A1)."""
        repo = self.context.repository
        approvals = granted_approvals(repo) if repo is not None else []
        return crop_coverage(approvals, ApprovalTargetKind.CIRCUIT, circuit_id, crop_id, phase_key)

    def _circuit_setup(self, circuit_id: str, when: datetime, system: str | None) -> tuple[list, str | None, list[Note]]:
        """The crops on the circuit now, the recipe system (given, or from the containers) and the notes about it."""
        repo, glob = self.context.repository, self.context.global_repository
        notes: list[Note] = []
        crops = circuit_crops(repo, glob, self._household(), circuit_id, when)  # type: ignore[arg-type]
        if system is None:
            system = circuit_system(repo, glob, circuit_id)  # type: ignore[arg-type]
            notes.append(
                note("nutrient_recipes.system_from_containers", system=system) if system else note("nutrient_recipes.system_unknown")
            )
        return crops, system, notes

    def nutrient_recipes(
        self, circuit_id: str | None, crop_id: str | None, when: datetime, stage: str | None = None, system: str | None = None
    ) -> Result[RecipeView]:
        """The registry recipes that match the crops of a circuit (or one crop), next to the circuit's current recipe.

        Per crop and phase: every recipe of the crop with its kind, stage, system, context, element targets (mg/L) and
        sources, the chosen one and the alternatives; recipes of the kinds microgreens, soil and contradictory are shown and
        never chosen. The circuit's current recipe is the stored recipe that applies to its crops and phases; its elements in
        mg/L are computed from the compositions the user stored for the fertilizers (unknown, with the cause, where one is
        missing) and every registry recipe is shown against it in percent of the target midpoint. Read-only.
        """
        glob, repo = self.context.global_repository, self.context.repository
        if glob is None or repo is None:
            return Result.unknown(note("planning.no_repository"))
        if circuit_id is None and crop_id is None:
            return Result.unknown(note("nutrient_recipes.need_circuit_or_crop"))
        notes: list[Note] = [note("nutrient_recipes.shown_not_proposed"), note("nutrient_recipes.range_midpoint")]
        proposals: list[CropProposal] = []
        current: CurrentRecipe | None = None
        current_causes: list[Note] = []
        if circuit_id is not None:
            if self._find(Circuit, circuit_id) is None:
                return Result.unknown(note("nutrient.circuit_not_found", circuit_id=circuit_id))
            crops, system, extra = self._circuit_setup(circuit_id, when, system)
            notes.extend(extra)
            if crop_id is not None:
                crops = [c for c in crops if c.crop_id == crop_id] or [CircuitCrop(crop_id, None, None, ())]
            for c in crops:
                proposals.append(
                    choose_for_crop(glob, c.crop_id, variety_id=c.variety_id, phase_key=c.phase_key, stage=stage, system=system)
                )
            if not proposals:
                return Result.unknown(note("nutrient_recipes.no_crops", circuit_id=circuit_id))
            current, current_causes = current_recipe(glob, circuit_id, [p.crop_id for p in proposals], [p.phase_key for p in proposals])
        else:
            if self._find(Crop, crop_id, global_store=True) is None:  # type: ignore[arg-type]
                return Result.unknown(note("nutrient_recipes.crop_not_found", crop_id=crop_id))
            proposals.append(choose_for_crop(glob, crop_id, stage=stage, system=system))  # type: ignore[arg-type]
        views: list[CropRecipes] = []
        for proposal in proposals:
            against: tuple[tuple[str, tuple[Deviation, ...]], ...] = ()
            if current is not None and current.elements:
                against = tuple((e.group_id, tuple(deviations(current.elements, e))) for e in proposal.entries)
            notes.extend(proposal.reasons)
            views.append(CropRecipes(proposal, against))
        if not any(v.proposal.entries for v in views):
            return Result.unknown(*(c for v in views for c in v.proposal.causes))
        notes.extend(c for v in views for c in v.proposal.causes)
        return Result.estimated(
            RecipeView(circuit_id, system, tuple(views), current, tuple(current_causes)), list(dict.fromkeys(notes))
        )

    def propose_nutrient_recipe(
        self, circuit_id: str, when: datetime, stage: str | None = None, system: str | None = None,
        strong_percent: float | None = None,
    ) -> Result[CircuitProposal]:
        """Propose a registry recipe for a circuit from its crops and their current phases (see ``core/nutrient_recipes``).

        One crop: its chosen recipe. Several crops with different recipes (stage NC): the compromise recipe (per element the
        value with the smallest largest relative deviation, pH and EC included where the crops have registry ranges), the
        deviation per crop and element, the worst deviation and the status ``ok`` / ``compromise`` / ``strong_compromise``
        (a warning, never a block); the old conservative pick of one crop's whole recipe stays in ``alternative_single_recipe``.
        Nothing is stored or dosed. Unknown without a crop on the circuit or a fitting recipe.
        """
        glob = self.context.global_repository
        if glob is None or self.context.repository is None:
            return Result.unknown(note("planning.no_repository"))
        if self._find(Circuit, circuit_id) is None:
            return Result.unknown(note("nutrient.circuit_not_found", circuit_id=circuit_id))
        crops, system, notes = self._circuit_setup(circuit_id, when, system)
        per_crop = [
            choose_for_crop(glob, c.crop_id, variety_id=c.variety_id, phase_key=c.phase_key, stage=stage, system=system)
            for c in crops
        ]
        limit = strong_percent if strong_percent is not None else settings_of(glob)[0]
        counts = {crop_key(p): len(c.planting_ids) or 1 for p, c in zip(per_crop, crops, strict=True)}
        proposal = propose_for_circuit(
            circuit_id, system, per_crop, lambda p: ph_ec_ranges(glob, p.crop_id, p.variety_id, p.phase_key), limit, counts,
            tolerance_of(glob)[0], lambda p: tolerance_limits(glob, p.crop_id, p.variety_id), ph_limits_of(glob),
        )
        if proposal.chosen is None:
            return Result.unknown(*proposal.causes, *proposal.reasons)
        extra = list(proposal.compromise.notes) if proposal.compromise is not None and proposal.conflict else []
        if proposal.compromise is not None:  # the plant probably does not tolerate it: a keyed warning, never a block
            circuit = self._find(Circuit, circuit_id)
            extra.extend(intolerance_notes(proposal.compromise.intolerances, (circuit.name if circuit else "") or circuit_id))
            extra.extend(salt_tolerance_notes(glob, proposal.compromise))  # FAO soil extract values as information next to the warning
        return Result.estimated(
            proposal,
            [
                *notes,
                *proposal.reasons,
                *extra,
                *(r for c in per_crop for r in c.reasons if r not in proposal.reasons),
                *proposal.causes,
                note("nutrient_recipes.range_midpoint"),
                note("nutrient_recipes.proposal_only_shown"),
            ],
        )

    def nutrient_grouping(
        self, when: datetime, tanks: int | None = None, crops: list[str] | None = None, strong_percent: float | None = None
    ) -> Result[NutrientGrouping]:
        """Group the crops onto the tanks (stage NC) and compare with the circuits as they are now.

        The number of tanks is the number of circuits of the entry (a circuit carries one solution) unless ``tanks`` is given for
        planning. The crops are those of the current plantings, the accepted assistant plan and the wishes unless ``crops``
        (crop ids) are named. Exact search up to 10 crop classes, greedy clustering above (the result says which). Read-only.
        """
        glob, repo = self.context.global_repository, self.context.repository
        if glob is None or repo is None:
            return Result.unknown(note("planning.no_repository"))
        if tanks is not None and tanks < 1:
            return Result.unknown(note("nutrient_compromise.no_tanks"))
        result = nutrient_grouping(repo, glob, self._household(), when, tanks, crops, strong_percent)  # type: ignore[arg-type]
        if not result.crops:
            return Result.unknown(note("nutrient_compromise.no_crops"))
        return Result.estimated(result, list(result.notes))

    def fertilizer_dose(
        self, circuit_id: str | None, recipe: str | None, when: datetime, stage: str | None = None, system: str | None = None
    ) -> Result[FertilizerDose]:
        """The dose per litre of the user's fertilizers that meets a registry recipe best (non-negative least squares).

        ``recipe`` is the group id of a registry recipe; omitted, the recipe proposed for the circuit is used. Fertilizers
        without a stored composition are named and left out; without any composition the result is unknown. Read-only.
        """
        glob = self.context.global_repository
        if glob is None:
            return Result.unknown(note("planning.no_repository"))
        entry: RecipeEntry | None
        if recipe and recipe.startswith("compromise:"):  # the compromise of a circuit (stage NC) is not a registry recipe: propose it again
            circuit_id, recipe = circuit_id or recipe.split(":", 1)[1], None
        if recipe:
            entry = find_entry(glob, recipe)
            if entry is None:
                return Result.unknown(note("nutrient_recipes.recipe_not_found", recipe=recipe))
        else:
            if circuit_id is None:
                return Result.unknown(note("nutrient_recipes.need_circuit_or_crop"))
            proposed = self.propose_nutrient_recipe(circuit_id, when, stage, system)
            if proposed.value is None or proposed.value.chosen is None:
                return combine(None, [proposed])
            entry = proposed.value.chosen
        fertilizers = [f for f in glob.list(Fertilizer) if isinstance(f, Fertilizer) and not f.archived]
        fit = fit_dose(entry, fertilizers)
        if fit.value is None:
            return combine(None, [fit])
        return Result.estimated(
            FertilizerDose(circuit_id, entry, fit.value), [*fit.assumptions, note("nutrient_recipes.proposal_only_shown")]
        )

    def _latest(self, assignment: SensorAssignment | None, when: datetime) -> float | None:
        """The newest usable reading of a sensor within ``CONDITION_READING_MAX_AGE_MINUTES``; ``None`` = none."""
        if assignment is None or not assignment.entity_id:
            return None
        window = timedelta(minutes=CONDITION_READING_MAX_AGE_MINUTES)
        series = self.context.interfaces.time_series_source.read(assignment.entity_id, when - window, when)
        if series.value is None:
            return None
        points = [
            p for p in series.value
            if when - window <= p.time <= when and math.isfinite(p.value)
            and (assignment.valid_min is None or p.value >= assignment.valid_min)
            and (assignment.valid_max is None or p.value <= assignment.valid_max)
        ]  # fmt: skip
        return max(points, key=lambda p: p.time).value if points else None

    def crop_conditions(self, circuit_id: str, when: datetime) -> Result[tuple[CropConditions, ...]]:
        """Root zone temperature and VPD of each crop on the circuit against the current readings (stage NR).

        The root zone check compares the solution temperature sensor of the circuit with the sourced root-zone range of
        the crop; the VPD check computes the air VPD from the greenhouse air temperature and humidity (no leaf offset) and
        compares it with the crop's VPD range. A check without an adopted range or without a current reading is
        ``not_checked`` with the reason; the registry holds no adopted range for either quantity yet.
        """
        glob, repo = self.context.global_repository, self.context.repository
        if glob is None or repo is None:
            return Result.unknown(note("planning.no_repository"))
        circuit = self._find(Circuit, circuit_id)
        if circuit is None:
            return Result.unknown(note("nutrient.circuit_not_found", circuit_id=circuit_id))
        crops = circuit_crops(repo, glob, self._household(), circuit_id, when)
        if not crops:
            return Result.unknown(note("nutrient_recipes.no_crops", circuit_id=circuit_id))
        solution = self._latest(find_assignment(repo, MeasuredQuantity.SOLUTION_TEMPERATURE, "circuit", circuit_id), when)
        air_t = self._latest(find_assignment(repo, MeasuredQuantity.AIR_TEMPERATURE, "greenhouse", circuit.greenhouse_id), when)
        humidity = self._latest(find_assignment(repo, MeasuredQuantity.AIR_HUMIDITY, "greenhouse", circuit.greenhouse_id), when)
        vpd = vpd_kpa(air_t, humidity) if air_t is not None and humidity is not None and 0.0 < humidity <= 100.0 else None  # noqa: PLR2004
        rows = tuple(
            CropConditions(
                c.crop_id, c.variety_id, root_zone_check(glob, c.crop_id, c.variety_id, solution), vpd_check(glob, c.crop_id, c.variety_id, vpd)
            )
            for c in crops
        )
        return Result.estimated(rows, [note("conditions.readings_max_age", minutes=CONDITION_READING_MAX_AGE_MINUTES)])

    def probe(self) -> dict[str, Result]:
        """Call every operation with neutral input."""
        return {
            "forecast_tank_empty": self.forecast_tank_empty("probe", datetime(2026, 1, 1, tzinfo=UTC), 1.0),
            "fertilizer_stock": self.fertilizer_stock("probe"),
            "advise_tank_change": self.advise_tank_change("probe", datetime(2026, 1, 1, tzinfo=UTC)),
            "recipe_doses": self.recipe_doses("probe", "probe", 1.0),
            "probe_calibration": self.probe_calibration(datetime(2026, 1, 1, tzinfo=UTC)),
            "nutrient_recipes": self.nutrient_recipes("probe", None, datetime(2026, 1, 1, tzinfo=UTC)),
            "propose_nutrient_recipe": self.propose_nutrient_recipe("probe", datetime(2026, 1, 1, tzinfo=UTC)),
            "fertilizer_dose": self.fertilizer_dose("probe", None, datetime(2026, 1, 1, tzinfo=UTC)),
            "crop_conditions": self.crop_conditions("probe", datetime(2026, 1, 1, tzinfo=UTC)),
            "nutrient_grouping": self.nutrient_grouping(datetime(2026, 1, 1, tzinfo=UTC)),
        }

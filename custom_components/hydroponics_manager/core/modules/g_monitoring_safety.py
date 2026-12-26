"""Module G "Ueberwachung und Betriebssicherheit" (spec section 6, G): watchdog, maintenance mode, vitals.

Stage: V1 (load shedding is later).
Partly filled (session 9): ``check_irrigation_flow`` works on a flow sensor read via the time series source;
``request_maintenance_lock`` / ``release_maintenance_lock`` switch one device lock entity per circuit through the
``LockSwitch`` interface. The lock itself lives on the device with its own auto-off (released even after an HA
restart); this module only requests it and never sets a lock the device is not declared to release.
``water_uptake`` (session 9) reports the litres the tank level fell in a window. ``disease_risk`` (session 10) evaluates
rule-of-thumb rules on air and solution sensors, see ``g_disease_risk.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import math
from datetime import UTC, datetime, timedelta

from ..errors import DomainError
from ..model.circuit import Circuit, MeasuredQuantity, PumpValve, SensorAssignment
from ..status import Result, ResultStatus, combine
from .base import FunctionModule, ModuleInfo, Stage
from .d_nutrient_tank import NutrientTankModule
from .g_disease_risk import DiseaseRisk, assess
from ..texts import note


@dataclass(frozen=True, slots=True)
class WatchdogFinding:
    """Result of one irrigation watchdog check."""

    circuit_id: str
    spot_id: str
    flow_ok: bool
    escalation_level: int


@dataclass(frozen=True, slots=True)
class MaintenanceLockRequest:
    """Request for a device-side lock of dosing and pump, with expiry."""

    circuit_id: str
    expires_at: datetime


class MonitoringSafetyModule(FunctionModule):
    """Irrigation watchdog, maintenance lock request, water uptake and disease risk."""

    info = ModuleInfo(
        code="G",
        key="monitoring_safety",
        stage=Stage.V1,
        operations=(
            "check_irrigation_flow",
            "request_maintenance_lock",
            "release_maintenance_lock",
            "water_uptake",
            "disease_risk",
        ),
    )

    #: Upper limit of consecutive missed cycles that are counted (a reading limit, not a threshold).
    max_cycles_counted = 6

    def _valve_for(self, circuit_id: str, spot_id: str) -> Result[PumpValve]:
        repo = self.context.repository
        if repo is None:
            return Result.unknown(note("planning.no_repository"))
        valves = [
            v
            for v in repo.list(PumpValve)
            if isinstance(v, PumpValve)
            and not v.archived
            and v.circuit_id == circuit_id
            and spot_id in v.spot_ids
            and v.flow_check is not None
        ]
        if not valves:
            return Result.unknown(note(
                "safety.no_valve_with_flow_check",
                spot_id=spot_id,
                circuit_id=circuit_id,
            ))
        if len(valves) > 1:
            return Result.unknown(note("safety.spot_has_more_than_one", spot_id=spot_id))
        return Result.valid(valves[0])

    def _peak_flow(
        self, entity_id: str, assignment: SensorAssignment, start: datetime, end: datetime
    ) -> tuple[Result[float], bool]:
        """Highest plausible flow reading (l/min) in ``[start, end)`` and whether the series has gaps.

        The source must include the value in force at ``start`` (carry-in), so a resting sensor still reads.
        Non-finite and implausible readings are ignored. A source result with assumptions (e.g. unavailable
        states skipped) counts as gapped.
        """
        series = self.context.interfaces.time_series_source.read(entity_id, start, end)
        if series.status not in (ResultStatus.VALID, ResultStatus.ESTIMATED):
            return combine(None, [series]), False
        values = [
            p.value
            for p in series.value or ()
            if p.time < end
            and math.isfinite(p.value)
            and (assignment.valid_min is None or p.value >= assignment.valid_min)
            and (assignment.valid_max is None or p.value <= assignment.valid_max)
        ]
        if not values:
            return Result.unknown(note(
                "safety.no_usable_flow_reading_from",
                entity_id=entity_id,
                start=start,
                end=end,
            )), False
        return Result.valid(max(values)), bool(series.assumptions)

    def check_irrigation_flow(self, circuit_id: str, spot_id: str, when: datetime) -> Result[WatchdogFinding]:
        """Check that water flowed during the last valve cycle(s) of a spot; the level counts missed cycles.

        The valve cycle has no phase anchor, so a window of one full cycle interval is read: a working valve opens
        at least once in it, and the highest plausible reading must reach the configured minimum flow. Windows
        before it are read while they also fail, so the escalation level is the number of consecutive failed
        cycles (at most ``max_cycles_counted``). Without a flow check, a flow sensor, a minimum flow or a cycle
        interval the result is unknown; no threshold is ever assumed. Nothing is switched.
        """
        valve = self._valve_for(circuit_id, spot_id)
        if valve.value is None:
            return combine(None, [valve])
        check, cycle = valve.value.flow_check, valve.value.valve_cycle
        if check is None or check.flow_sensor_assignment_id is None or check.min_flow_l_min is None:
            return Result.unknown(note("safety.valve_has_no_flow_sensor", value_id=valve.value.id))
        if cycle is None or cycle.interval_min is None or cycle.interval_min <= 0:
            return Result.unknown(note("safety.valve_has_no_valve_cycle", value_id=valve.value.id))
        repo = self.context.repository
        try:
            assignment = repo.get(SensorAssignment, check.flow_sensor_assignment_id)  # type: ignore[union-attr]
        except DomainError:
            return Result.unknown(note(
                "safety.flow_sensor_assignment_not_found",
                flow_sensor_assignment_id=check.flow_sensor_assignment_id,
            ))
        if assignment.archived or assignment.quantity is not MeasuredQuantity.FLOW:  # type: ignore[attr-defined]
            return Result.unknown(note(
                "safety.assignment_not_usable_flow_sensor",
                flow_sensor_assignment_id=check.flow_sensor_assignment_id,
            ))
        entity_id = assignment.entity_id  # type: ignore[attr-defined]
        interval = timedelta(minutes=cycle.interval_min)
        assumptions = [
            note("safety.valve_expected_run_cycle_continuously"),
            note("safety.cycle_has_no_start_anchor"),
            note("safety.missed_cycles_counted_over_at", max_cycles_counted=self.max_cycles_counted),
        ]
        missed = 0
        for k in range(self.max_cycles_counted):
            peak, gapped = self._peak_flow(entity_id, assignment, when - (k + 1) * interval, when - k * interval)  # type: ignore[arg-type]
            if peak.value is not None and peak.value < check.min_flow_l_min and gapped:
                peak = Result.unknown(note("safety.flow_sensor_was_unavailable_this"))
            if peak.value is None:
                if k == 0:
                    return combine(None, [peak])
                assumptions.append(note("safety.counting_stopped_at_cycle_without"))
                break
            if peak.value >= check.min_flow_l_min:
                break
            missed += 1
        return Result.estimated(WatchdogFinding(circuit_id, spot_id, missed == 0, missed), assumptions)

    def _lock_circuit(self, circuit_id: str) -> Result[Circuit]:
        repo = self.context.repository
        if repo is None:
            return Result.unknown(note("planning.no_repository"))
        try:
            circuit = repo.get(Circuit, circuit_id)
        except DomainError:
            return Result.unknown(note("nutrient.circuit_not_found", circuit_id=circuit_id))
        if circuit.archived:  # type: ignore[attr-defined]
            return Result.unknown(note("safety.circuit_archived", circuit_id=circuit_id))
        if not circuit.maintenance_lock_entity_id:  # type: ignore[attr-defined]
            return Result.unknown(note("safety.circuit_has_no_maintenance_lock", circuit_id=circuit_id))
        return Result.valid(circuit)  # type: ignore[arg-type]

    def request_maintenance_lock(
        self, circuit_id: str, expires_at: datetime, now: datetime
    ) -> Result[MaintenanceLockRequest]:
        """Request the device lock of a circuit until ``expires_at``; the device releases it by itself.

        The lock is one entity per circuit (``maintenance_lock_entity_id``). A lock is requested only if the circuit
        declares that the device releases it by itself (``maintenance_lock_auto_off_min``, configured on the device)
        and the requested time does not exceed that: a lock that nothing would release is never set, because it
        would stop the pumps for good. The release time is the device's, not this module's; the module cannot
        shorten or verify it, and it never keeps a lock itself (spec G, "Wartungsmodus").
        """
        circuit = self._lock_circuit(circuit_id)
        if circuit.value is None:
            return combine(None, [circuit])
        auto_off = circuit.value.maintenance_lock_auto_off_min
        if auto_off is None:
            return Result.unknown(note("safety.circuit_does_not_declare_that", circuit_id=circuit_id))
        minutes = (expires_at - now).total_seconds() / 60
        if minutes <= 0:
            return Result.unknown(note("safety.expiry_lies_past"))
        if minutes > auto_off:
            return Result.unknown(note(
                "safety.lock_may_last_at_most",
                auto_off=auto_off,
                minutes=minutes,
            ))
        sent = self.context.interfaces.lock_switch.set_lock(circuit.value.maintenance_lock_entity_id, True)  # type: ignore[arg-type]
        if sent.value is not True:
            return combine(None, [sent])
        return Result.estimated(
            MaintenanceLockRequest(circuit_id, expires_at),
            [
                note("safety.device_releases_lock_itself_after", auto_off=auto_off),
                note("safety.entity_assumed_block_dosing_pumping"),
            ],
        )

    def release_maintenance_lock(self, circuit_id: str) -> Result[bool]:
        """Release the device lock of a circuit early (end of the maintenance)."""
        circuit = self._lock_circuit(circuit_id)
        if circuit.value is None:
            return combine(None, [circuit])
        sent = self.context.interfaces.lock_switch.set_lock(circuit.value.maintenance_lock_entity_id, False)  # type: ignore[arg-type]
        return sent if sent.value is True else combine(None, [sent])

    def water_uptake(self, circuit_id: str, start: datetime, end: datetime) -> Result[float]:
        """Return the water the tank of a circuit lost between ``start`` and ``end``, in litres.

        Taken from the falling steps of the level sensor (module D, ``level_drop``); refills are ignored. It is the
        raw consumption: the adjustment for temperature and light (spec G, "Wasseraufnahme als Vitalzeichen") is not
        done, and evaporation, leaks and manual removal count as uptake. Unknown without a usable level sensor,
        at least two readings or a fall in the window.
        """
        if end <= start:
            return Result.unknown(note("nutrient.window_must_longer_than_zero"))
        tanks = NutrientTankModule(self.context)
        drops = [tanks.level_drop(circuit_id, start, end, tank_id) for tank_id in tanks.tank_ids(circuit_id)]
        if not drops or any(d.value is None for d in drops):
            return combine(None, drops) if drops else Result.unknown(note(
                "nutrient.circuit_not_found",
                circuit_id=circuit_id,
            ))
        first = max(d.value[2] for d in drops if d.value is not None)
        late = (
            [note("safety.level_readings_start_only_at", first=first.isoformat())]
            if first > start
            else []
        )
        return Result.estimated(
            sum(d.value[0] for d in drops if d.value is not None),
            [
                note("safety.raw_consumption_tank_not_adjusted"),
                note("safety.evaporation_leaks_manual_removal_count"),
                note("safety.with_several_tanks_falls_all"),
                *late,
                *dict.fromkeys(a for d in drops for a in d.assumptions),
            ],
        )

    def disease_risk(
        self, greenhouse_id: str, when: datetime, night_hours: Callable[[datetime], bool] | None = None
    ) -> Result[DiseaseRisk]:
        """Return the disease risk of a greenhouse from the last 24 h of generic sensors (rule of thumb).

        See ``g_disease_risk.assess``: air temperature, humidity and solution temperature are read through the
        time series source; thresholds are defaults (``core/disease_defaults.py``) overridable per greenhouse.
        Rules without data are listed as unknown; nothing is switched or notified. ``night_hours`` (see
        ``core/night.py``) lets night-flagged rules count only night; ``None`` counts all hours.
        """
        return assess(self.context, greenhouse_id, when, night_hours)

    def probe(self) -> dict[str, Result]:
        """Call every operation with minimal neutral input."""
        when = datetime(2026, 1, 1, tzinfo=UTC)
        return {
            "check_irrigation_flow": self.check_irrigation_flow("probe", "probe", when),
            "request_maintenance_lock": self.request_maintenance_lock("probe", when, when),
            "release_maintenance_lock": self.release_maintenance_lock("probe"),
            "water_uptake": self.water_uptake("probe", when, when),
            "disease_risk": self.disease_risk("probe", when),
        }

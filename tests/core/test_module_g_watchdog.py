"""Module G (monitoring): irrigation flow watchdog on a fake time series source."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces, SeriesPoint
from custom_components.hydroponics_manager.core.model.circuit import (
    FlowCheck,
    MeasuredQuantity,
    PumpKind,
    PumpValve,
    SensorAssignment,
    ValveCycle,
)
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, Repository
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
INTERVAL = timedelta(minutes=30)


class FakeSource:
    """Time series source returning the stored points that fall into the requested window."""

    def __init__(self, points=None, result=None):
        self.points = points or []
        self.result = result
        self.reads = []

    def read(self, entity_id, start, end):
        self.reads.append((entity_id, start, end))
        if self.result is not None:
            return self.result
        inside = [p for p in self.points if start <= p.time < end]
        before = [p for p in self.points if p.time < start]
        if before:  # carry-in: the value in force at the window start
            inside.insert(0, SeriesPoint(start, max(before, key=lambda p: p.time).value))
        return Result.valid(tuple(inside))


def _world(source, *, min_flow=1.0, interval=30.0, sensor=True, valid_max=None, quantity=MeasuredQuantity.FLOW):
    repo = Repository(ENTRY_KINDS)
    assignment = repo.add(SensorAssignment(name="flow", quantity=quantity, entity_id="sensor.flow", valid_max=valid_max))
    repo.add(
        PumpValve(
            name="valve",
            kind=PumpKind.VALVE,
            circuit_id="c1",
            entity_id="switch.valve",
            valve_cycle=ValveCycle(interval_min=interval, open_s=60),
            flow_check=FlowCheck(
                flow_sensor_assignment_id=assignment.id if sensor else None, min_flow_l_min=min_flow
            ),
            spot_ids=("s1",),
        )
    )
    interfaces = Interfaces(time_series_source=source)
    module = ALL_MODULES["G"](ModuleContext(repository=repo, interfaces=interfaces))
    return module, repo


def _flow(minutes_ago, value):
    return SeriesPoint(NOW - timedelta(minutes=minutes_ago), value)


def test_flow_in_the_last_cycle_is_ok():
    module, _ = _world(FakeSource([_flow(10, 2.5), _flow(8, 0.0)]))
    result = module.check_irrigation_flow("c1", "s1", NOW)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.flow_ok is True
    assert result.value.escalation_level == 0
    assert result.assumptions


def test_no_flow_counts_consecutive_missed_cycles():
    # flow only in the 4th cycle back (90..120 minutes ago): cycles 1..3 are missed
    module, _ = _world(FakeSource([_flow(100, 3.0), _flow(95, 0.0), _flow(5, 0.0), _flow(45, 0.2), _flow(75, 0.0)]))
    result = module.check_irrigation_flow("c1", "s1", NOW)
    assert result.value.flow_ok is False
    assert result.value.escalation_level == 3


def test_counting_is_limited():
    module, _ = _world(FakeSource([_flow(m, 0.0) for m in range(5, 400, 10)]))
    result = module.check_irrigation_flow("c1", "s1", NOW)
    assert result.value.escalation_level == module.max_cycles_counted


def test_flow_below_minimum_is_a_miss():
    module, _ = _world(FakeSource([_flow(10, 0.9)]), min_flow=1.0)
    assert module.check_irrigation_flow("c1", "s1", NOW).value.flow_ok is False


def test_implausible_readings_are_ignored():
    module, _ = _world(FakeSource([_flow(10, 999.0)]), valid_max=100.0)
    result = module.check_irrigation_flow("c1", "s1", NOW)
    assert result.status is ResultStatus.UNKNOWN  # no usable reading at all, not "no flow"


def test_no_readings_is_unknown_not_an_alarm():
    module, _ = _world(FakeSource([]))
    assert module.check_irrigation_flow("c1", "s1", NOW).status is ResultStatus.UNKNOWN


def test_dummy_source_gives_unknown():
    module, _ = _world(FakeSource(result=Result.not_implemented("time_series_source")))
    result = module.check_irrigation_flow("c1", "s1", NOW)
    assert result.status is ResultStatus.UNKNOWN
    assert any("not_implemented" in c for c in result.causes)


def test_counting_stops_at_a_cycle_without_data():
    # miss in the first window, no data in the second: level 1 and the stop is named
    module, _ = _world(FakeSource([_flow(5, 0.0)]))
    result = module.check_irrigation_flow("c1", "s1", NOW)
    assert result.value.escalation_level == 1
    assert any("stopped" in a for a in result.assumptions)


@pytest.mark.parametrize("kwargs", [{"sensor": False}, {"interval": 0}, {"quantity": MeasuredQuantity.PH}])
def test_incomplete_setup_is_unknown(kwargs):
    module, _ = _world(FakeSource([_flow(10, 5.0)]), **kwargs)
    assert module.check_irrigation_flow("c1", "s1", NOW).status is ResultStatus.UNKNOWN


def test_missing_min_flow_is_unknown_not_defaulted():
    module, _ = _world(FakeSource([_flow(10, 5.0)]), min_flow=None)
    assert module.check_irrigation_flow("c1", "s1", NOW).status is ResultStatus.UNKNOWN


def test_unknown_spot_and_circuit():
    module, _ = _world(FakeSource([_flow(10, 5.0)]))
    assert module.check_irrigation_flow("c1", "other", NOW).status is ResultStatus.UNKNOWN
    assert module.check_irrigation_flow("other", "s1", NOW).status is ResultStatus.UNKNOWN


def test_two_valves_for_one_spot_are_ambiguous():
    module, repo = _world(FakeSource([_flow(10, 5.0)]))
    first = next(v for v in repo.list(PumpValve))
    repo.add(PumpValve(name="v2", circuit_id="c1", entity_id="switch.v2", flow_check=first.flow_check, spot_ids=("s1",)))
    assert module.check_irrigation_flow("c1", "s1", NOW).status is ResultStatus.UNKNOWN


class FakeLock:
    def __init__(self, result=None):
        self.calls = []
        self.result = result

    def set_lock(self, entity_id, locked):
        self.calls.append((entity_id, locked))
        return self.result if self.result is not None else Result.valid(True)


def _lock_world(*, entity="switch.lock", auto_off=60.0, lock=None):
    from custom_components.hydroponics_manager.core.model.circuit import Circuit

    repo = Repository(ENTRY_KINDS)
    circuit = repo.add(Circuit(name="c", greenhouse_id="g", maintenance_lock_entity_id=entity, maintenance_lock_auto_off_min=auto_off))
    lock = lock or FakeLock()
    module = ALL_MODULES["G"](ModuleContext(repository=repo, interfaces=Interfaces(lock_switch=lock)))
    return module, circuit, lock


def test_lock_is_requested_within_the_device_auto_off():
    module, circuit, lock = _lock_world()
    result = module.request_maintenance_lock(circuit.id, NOW + timedelta(minutes=30), NOW)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.expires_at == NOW + timedelta(minutes=30)
    assert result.assumptions
    assert lock.calls == [("switch.lock", True)]


@pytest.mark.parametrize(
    "kwargs, minutes",
    [
        ({"auto_off": None}, 10),  # device not declared to release itself
        ({"entity": None}, 10),
        ({}, 61),  # longer than the device auto-off
        ({}, 0),
        ({}, -5),
    ],
)
def test_lock_is_refused_without_a_guaranteed_release(kwargs, minutes):
    module, circuit, lock = _lock_world(**kwargs)
    result = module.request_maintenance_lock(circuit.id, NOW + timedelta(minutes=minutes), NOW)
    assert result.status is ResultStatus.UNKNOWN
    assert lock.calls == []  # nothing was switched


def test_lock_unknown_circuit_and_dummy_switch():
    module, circuit, _ = _lock_world()
    assert module.request_maintenance_lock("nope", NOW + INTERVAL, NOW).status is ResultStatus.UNKNOWN
    dummy = FakeLock(Result.not_implemented("lock_switch"))
    module, circuit, _ = _lock_world(lock=dummy)
    result = module.request_maintenance_lock(circuit.id, NOW + timedelta(minutes=5), NOW)
    assert result.status is ResultStatus.UNKNOWN and result.value is None
    refused = FakeLock(Result.unknown("entity unavailable"))
    module, circuit, _ = _lock_world(lock=refused)
    assert module.request_maintenance_lock(circuit.id, NOW + timedelta(minutes=5), NOW).value is None


def test_release_switches_the_lock_off():
    module, circuit, lock = _lock_world()
    assert module.release_maintenance_lock(circuit.id).value is True
    assert lock.calls == [("switch.lock", False)]
    module, circuit, _ = _lock_world(entity=None)
    assert module.release_maintenance_lock(circuit.id).status is ResultStatus.UNKNOWN


def test_flow_units_convert_to_litres_per_minute():
    from custom_components.hydroponics_manager.core.units import convert

    assert convert(60.0, "l/h", "flow") == pytest.approx(1.0)
    assert convert(0.06, "m3/h", "flow") == pytest.approx(1.0)


def test_resting_sensor_counts_as_missed_cycles():
    # one reading of 0 long ago and no later change: every window carries it in
    module, _ = _world(FakeSource([_flow(500, 0.0)]))
    result = module.check_irrigation_flow("c1", "s1", NOW)
    assert result.value.escalation_level == module.max_cycles_counted


def test_non_finite_readings_are_ignored():
    module, _ = _world(FakeSource([_flow(10, float("nan")), _flow(9, 2.0)]))
    assert module.check_irrigation_flow("c1", "s1", NOW).value.flow_ok is True
    module, _ = _world(FakeSource([_flow(10, float("nan")), _flow(9, 0.0)]))
    assert module.check_irrigation_flow("c1", "s1", NOW).value.flow_ok is False


def test_gap_without_flow_is_unknown_not_a_miss():
    gapped = Result.estimated((SeriesPoint(NOW - timedelta(minutes=10), 0.0),), ["1 unavailable state skipped"])
    module, _ = _world(FakeSource(result=gapped))
    assert module.check_irrigation_flow("c1", "s1", NOW).status is ResultStatus.UNKNOWN


def test_point_on_the_boundary_belongs_to_the_newer_window():
    # flow exactly one interval ago opens the newest window [now-30, now); the older window does not see it
    module, _ = _world(FakeSource([_flow(30, 5.0), _flow(31, 0.0)]))
    older = module._peak_flow("sensor.flow", SensorAssignment(), NOW - 2 * INTERVAL, NOW - INTERVAL)[0]
    assert older.value == 0.0
    assert module.check_irrigation_flow("c1", "s1", NOW).value.flow_ok is True

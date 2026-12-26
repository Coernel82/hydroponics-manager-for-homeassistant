from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.simulation import (
    FakeSensor,
    SimulationClock,
    SimulationSession,
)
from custom_components.hydroponics_manager.core.status import ResultStatus

START = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def test_clock_requires_aware_start_and_positive_speed():
    with pytest.raises(ValueError, match="timezone-aware"):
        SimulationClock(datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="positive"):
        SimulationClock(START, speed=0)


def test_clock_is_deterministic_and_fast_forwards():
    clock = SimulationClock(START, speed=60)
    assert clock.now() == START
    assert clock.advance(timedelta(minutes=1)) == START + timedelta(hours=1)
    assert clock.now() == START + timedelta(hours=1)
    assert clock.start == START


def test_clock_cannot_go_backwards():
    with pytest.raises(ValueError, match="backwards"):
        SimulationClock(START).advance(timedelta(seconds=-1))


def test_constant_fake_sensor():
    result = FakeSensor("sensor.ph", "ph", 5.8).read(SimulationClock(START))
    assert result.status is ResultStatus.VALID
    assert result.value == 5.8


def test_generated_fake_sensor_follows_clock():
    sensor = FakeSensor("sensor.t", "temperature", lambda t: float(t.hour))
    clock = SimulationClock(START)
    assert sensor.read(clock).value == 12.0
    clock.advance(timedelta(hours=3))
    assert sensor.read(clock).value == 15.0


def test_session_reads_and_advances():
    session = SimulationSession(SimulationClock(START))
    session.add_sensor(FakeSensor("sensor.ec", "ec", 1.4))
    assert session.read("sensor.ec").value == 1.4
    assert session.advance(timedelta(hours=1)) == START + timedelta(hours=1)


def test_session_unknown_sensor_is_unknown():
    result = SimulationSession(SimulationClock(START)).read("sensor.missing")
    assert result.status is ResultStatus.UNKNOWN
    assert result.value is None


def test_stage_c2_a_session_without_a_world_runs_nothing_and_an_actuator_is_only_recorded():
    session = SimulationSession(SimulationClock(START))
    result = session.run_scenario("normal_week")
    assert result.status is ResultStatus.UNKNOWN and result.causes[0].key == "simulation.session_no_world"
    assert session.scenario_id is None
    recorded = session.simulate_actuator("switch.p", "on")
    assert recorded.value is True
    assert session.actuations == [{"time": START, "kind": "switch", "entity_id": "switch.p", "command": "on"}]

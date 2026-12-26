"""Generic sensor assignments: scope lookup and the new units."""

from custom_components.hydroponics_manager.core.model.circuit import MeasuredQuantity, SensorAssignment
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, Repository
from custom_components.hydroponics_manager.core.sensors import find_assignment
from custom_components.hydroponics_manager.core.units import convert


def test_scoped_sensor_wins_over_the_greenhouse_wide_one():
    repo = Repository(ENTRY_KINDS)
    wide = repo.add(SensorAssignment(quantity=MeasuredQuantity.AIR_TEMPERATURE, entity_id="sensor.a", input_unit="degC"))
    scoped = repo.add(SensorAssignment(quantity=MeasuredQuantity.AIR_TEMPERATURE, entity_id="sensor.b", input_unit="degC", scope_kind="circuit", scope_id="c1"))
    assert find_assignment(repo, MeasuredQuantity.AIR_TEMPERATURE, "circuit", "c1") is scoped
    assert find_assignment(repo, MeasuredQuantity.AIR_TEMPERATURE, "circuit", "other") is wide
    assert find_assignment(repo, MeasuredQuantity.AIR_HUMIDITY) is None  # nothing assigned: the caller reports unknown


def test_archived_assignment_is_ignored():
    repo = Repository(ENTRY_KINDS)
    old = repo.add(SensorAssignment(quantity=MeasuredQuantity.PAR, entity_id="sensor.p", input_unit="umol/m2/s"))
    old.archived = True
    assert find_assignment(repo, MeasuredQuantity.PAR) is None


def test_humidity_and_illuminance_units():
    assert convert(55.0, "%", "humidity") == 55.0
    assert convert(2.5, "klx", "illuminance") == 2500.0

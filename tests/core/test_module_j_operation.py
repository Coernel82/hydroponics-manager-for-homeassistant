"""Module J (operation planning): overview, simulation state and upcoming tasks on a real repository."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces, SeriesPoint
from custom_components.hydroponics_manager.core.model.circuit import (
    Circuit,
    FlowCheck,
    MeasuredQuantity,
    PumpKind,
    PumpValve,
    SensorAssignment,
    ValveCycle,
)
from custom_components.hydroponics_manager.core.model.common import EventOrigin, Layout, OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType, Spot
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.planting import (
    Harvest,
    Occupancy,
    Planting,
    PlantingEvent,
    PlantingEventKind,
    PlantingStatus,
)
from custom_components.hydroponics_manager.core.model.reminder import Reminder, ReminderTrigger, TriggerKind
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.simulation import SimulationClock, SimulationSession
from custom_components.hydroponics_manager.core.slotgen import generate_slots
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


def _days(n):
    return NOW + timedelta(days=n)


class FlowSource:
    """Constant flow source: ``flow`` for every window (carry-in semantics are not needed here)."""

    def __init__(self, flow):
        self.flow = flow

    def read(self, entity_id, start, end):
        return Result.valid((SeriesPoint(start, self.flow),))


def _build(source=None):
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    greenhouse = entry.add(Greenhouse(name="GH", compass_angle=180.0))
    bucket = glob.add(ContainerType(name="Bucket", layout=Layout.SINGLE, orientation_model=OrientationModel.NONE))
    circuit = entry.add(Circuit(name="C1", greenhouse_id=greenhouse.id))
    spot = entry.add(Spot(name="S1", container_type_id=bucket.id, greenhouse_id=greenhouse.id, circuit_id=circuit.id))
    slot = generate_slots(bucket, spot, greenhouse.compass_angle)[0]
    entry.add(slot)
    interfaces = Interfaces(time_series_source=source) if source is not None else Interfaces()
    module = ALL_MODULES["J"](ModuleContext(repository=entry, interfaces=interfaces, global_repository=glob))
    return module, entry, greenhouse, circuit, spot, slot


def _valve(entry, circuit, spot, min_flow=1.0):
    sensor = entry.add(SensorAssignment(name="flow", quantity=MeasuredQuantity.FLOW, entity_id="sensor.flow"))
    entry.add(
        PumpValve(
            name="valve",
            kind=PumpKind.VALVE,
            circuit_id=circuit.id,
            entity_id="switch.valve",
            valve_cycle=ValveCycle(interval_min=30.0, open_s=60),
            flow_check=FlowCheck(flow_sensor_assignment_id=sensor.id, min_flow_l_min=min_flow),
            spot_ids=(spot.id,),
        )
    )


def _plant(entry, slot, start, end, **kwargs):
    planting = entry.add(Planting(crop_id="x", **kwargs))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=start, end=end))
    return planting


def test_overview_counts_spots_and_occupied_slots():
    module, entry, greenhouse, _, _, slot = _build()
    _plant(entry, slot, _days(-5), None)
    result = module.overview(greenhouse.id, NOW)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.spot_count == 1
    assert result.value.occupied_slot_count == 1
    assert result.value.kept_free_slot_count == 0  # nothing grows into a neighbouring level here


def test_overview_occupancy_is_half_open_and_ignores_cancelled():
    module, entry, greenhouse, _, _, slot = _build()
    _plant(entry, slot, _days(-5), NOW)  # ended exactly now: [from, to)
    _plant(entry, slot, NOW, None, status=PlantingStatus.CANCELLED)
    assert module.overview(greenhouse.id, NOW).value.occupied_slot_count == 0  # the cancelled one starts now
    assert module.overview(greenhouse.id, NOW - timedelta(seconds=1)).value.occupied_slot_count == 1


def test_overview_self_sufficiency_is_the_actual_one_in_percent():
    from custom_components.hydroponics_manager.core.model.crops import Crop, DemandUnit
    from custom_components.hydroponics_manager.core.model.household import Demand, Household

    module, entry, greenhouse, _, _, slot = _build()
    glob = module.context.global_repository
    crop = glob.add(Crop(name="Basil", scientific_name="Ocimum basilicum"))
    glob.add(Household(person_count=1.0))
    glob.add(Demand(crop_id=crop.id, amount_per_person_per_week=1.0, unit=DemandUnit.KG, months=(6,)))
    planting = entry.add(Planting(crop_id=crop.id))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=_days(-5), end=None))
    entry.add(Harvest(planting_id=planting.id, time=NOW, weight_kg=30 / 7 / 2))
    result = module.overview(greenhouse.id, NOW)
    assert result.value.self_sufficiency == pytest.approx(50.0)
    assert result.value.surplus_warnings is None


def test_overview_surplus_warnings_come_from_the_supply_targets():
    from custom_components.hydroponics_manager.core.model.crops import Crop, DemandUnit
    from custom_components.hydroponics_manager.core.model.household import SupplyTarget

    module, entry, greenhouse, _, _, slot = _build()
    glob = module.context.global_repository
    crop = glob.add(Crop(name="Basil", scientific_name="Ocimum basilicum", expected_yield_per_plant=1.0))
    planting = entry.add(Planting(crop_id=crop.id, plant_count=100, planned_first_harvest=NOW))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=_days(-5), end=None))
    assert module.overview(greenhouse.id, NOW).value.surplus_warnings is None  # no target: unknown, not empty
    glob.add(SupplyTarget(name="Basil", crop_id=crop.id, amount_per_week=1.0, unit=DemandUnit.KG, surplus_tolerance=0.2))
    assert module.overview(greenhouse.id, NOW).value.surplus_warnings == ("oversupply:Basil",)


def test_overview_never_reports_unknown_parts_as_zero_or_empty():
    module, _, greenhouse, _, _, _ = _build()
    value = module.overview(greenhouse.id, NOW).value
    assert value.self_sufficiency is None
    assert value.surplus_warnings is None


def test_circuit_without_check_is_unknown_not_green():
    module, _, greenhouse, circuit, _, _ = _build()
    light = module.overview(greenhouse.id, NOW).value.circuits[0]
    assert (light.circuit_id, light.state) == (circuit.id, "unknown")


def test_circuit_light_ok_alarm_and_unknown():
    module, entry, greenhouse, circuit, spot, _ = _build(FlowSource(5.0))
    _valve(entry, circuit, spot)
    assert module.overview(greenhouse.id, NOW).value.circuits[0].state == "ok"

    module, entry, greenhouse, circuit, spot, _ = _build(FlowSource(0.0))
    _valve(entry, circuit, spot)
    light = module.overview(greenhouse.id, NOW).value.circuits[0]
    assert light.state == "alarm"
    assert light.escalation_level == ALL_MODULES["G"].max_cycles_counted

    module, entry, greenhouse, circuit, spot, _ = _build()  # dummy time series source: no data
    _valve(entry, circuit, spot)
    assert module.overview(greenhouse.id, NOW).value.circuits[0].state == "unknown"


def test_unknown_greenhouse():
    module, *_ = _build()
    assert module.overview("nope", NOW).status is ResultStatus.UNKNOWN
    assert module.upcoming_tasks("nope", 5).status is ResultStatus.UNKNOWN


def test_simulation_state():
    module, *_ = _build()
    off = module.simulation_state()
    assert off.status is ResultStatus.VALID
    assert off.value.active is False
    session = SimulationSession(SimulationClock(NOW))
    on = module.simulation_state(session)
    assert on.status is ResultStatus.VALID  # stage C2: the scenarios run, the state is no stub any more
    assert on.value.active is True and on.value.scenario_id is None
    session.scenario_id = "normal_week"
    assert module.simulation_state(session).value.scenario_id == "normal_week"


def _reminder(entry, name, **kwargs):
    return entry.add(Reminder(name=name, trigger=ReminderTrigger(kind=TriggerKind.INTERVAL, interval_days=7), **kwargs))


def test_upcoming_tasks_merge_sorted_and_limited():
    module, entry, greenhouse, _, _, slot = _build()
    _reminder(entry, "late", next_due=_days(3))
    overdue = _reminder(entry, "overdue", next_due=_days(-2))
    planting = _plant(entry, slot, _days(-1), None, planned_first_harvest=_days(1))
    result = module.upcoming_tasks(greenhouse.id, 10)
    assert [t.task_id for t in result.value][:2] == [f"reminder:{overdue.id}", f"first_harvest:{planting.id}"]
    assert [t.due for t in result.value] == sorted(t.due for t in result.value)
    assert len(module.upcoming_tasks(greenhouse.id, 2).value) == 2


def test_upcoming_tasks_skip_done_steps_and_unscheduled_reminders():
    module, entry, greenhouse, _, _, slot = _build()
    planting = _plant(entry, slot, _days(-9), None, planned_sowing=_days(-8), planned_transplanting=_days(-1))
    entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.SOWING, time=_days(-8), origin=EventOrigin.ACTUAL))
    _reminder(entry, "never done")  # no next_due, never done: no start point
    result = module.upcoming_tasks(greenhouse.id, 10)
    assert [t.title_key for t in result.value] == ["planned_transplanting"]
    assert any("no due time" in a for a in result.assumptions)


def test_harvested_planting_has_no_first_harvest_task():
    module, entry, greenhouse, _, _, slot = _build()
    planting = _plant(entry, slot, _days(-30), None, planned_first_harvest=_days(-1))
    assert len(module.upcoming_tasks(greenhouse.id, 5).value) == 1
    entry.add(Harvest(planting_id=planting.id, time=_days(-1), weight_kg=0.2))
    assert module.upcoming_tasks(greenhouse.id, 5).value == ()


def test_plantings_of_the_assistant_plan_give_no_task():
    """Developer decision 104: the plan's steps replace the planned steps of its plantings; archived plan -> listed again."""
    import dataclasses

    from custom_components.hydroponics_manager.core.model.assistant import AssistantPlan, PlanItem, PlanSet, SlotBooking

    module, entry, greenhouse, _, _, slot = _build()
    planting = _plant(entry, slot, _days(3), None, status=PlantingStatus.PLANNED, planned_transplanting=_days(3), planned_first_harvest=_days(40))
    assert {t.title_key for t in module.upcoming_tasks(greenhouse.id, 10, NOW).value} == {"planned_transplanting", "first_harvest"}
    glob = module.context.global_repository
    booking = SlotBooking(entry_id="E", slot_id=slot.id, plant_count=1, planting_id=planting.id)
    plan = glob.add(AssistantPlan(name="plan", items=(PlanItem(wish_id="w", crop_id="x", sets=(PlanSet(bookings=(booking,)),)),)))
    result = module.upcoming_tasks(greenhouse.id, 10, NOW)
    assert result.value == ()
    assert any("planting assistant" in a for a in result.assumptions)
    glob.update(dataclasses.replace(plan, archived=True))
    assert len(module.upcoming_tasks(greenhouse.id, 10, NOW).value) == 2


def test_empty_task_list_is_a_stated_estimate_not_a_claim():
    module, _, greenhouse, _, _, _ = _build()
    result = module.upcoming_tasks(greenhouse.id, 5)
    assert result.value == ()
    assert result.status is ResultStatus.ESTIMATED and result.assumptions


@pytest.mark.parametrize("limit", [0, -1])
def test_limit_must_be_positive(limit):
    module, _, greenhouse, *_ = _build()
    assert module.upcoming_tasks(greenhouse.id, limit).status is ResultStatus.UNKNOWN


def test_overview_takes_the_year_of_the_local_time():
    from datetime import timezone

    from custom_components.hydroponics_manager.core.model.crops import Crop, DemandUnit
    from custom_components.hydroponics_manager.core.model.household import Demand, Household

    module, entry, greenhouse, _, _, _ = _build()
    glob = module.context.global_repository
    crop = glob.add(Crop(name="Basil", scientific_name="Ocimum basilicum"))
    glob.add(Household(person_count=1.0))
    glob.add(Demand(crop_id=crop.id, amount_per_person_per_week=1.0, unit=DemandUnit.KG, months=(1,)))
    planting = entry.add(Planting(crop_id=crop.id))
    cet = timezone(timedelta(hours=1))
    entry.add(Harvest(planting_id=planting.id, time=datetime(2027, 1, 1, 0, 10, tzinfo=cet), weight_kg=31 / 7))
    local_new_year = datetime(2027, 1, 1, 0, 30, tzinfo=cet)  # still 2026 in UTC
    assert module.overview(greenhouse.id, local_new_year).value.self_sufficiency == pytest.approx(100.0)

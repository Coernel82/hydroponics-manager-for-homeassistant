"""Module D (nutrient tank): fertilizer stock and recipe doses on a real repository."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces, SeriesPoint
from custom_components.hydroponics_manager.core.model.circuit import (
    Circuit,
    CircuitEvent,
    CircuitEventKind,
    Fertilizer,
    MeasuredQuantity,
    Recipe,
    RecipeItem,
    SensorAssignment,
)
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import Result, ResultStatus


@pytest.fixture
def world():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    circuit = entry.add(Circuit(name="C1", volume_l=300.0))
    grow = glob.add(Fertilizer(name="Grow", stock_ml=1000.0))
    unset = glob.add(Fertilizer(name="Unset"))
    module = ALL_MODULES["D"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, glob, circuit, grow, unset


def _dose(entry, circuit, fertilizer, ml):
    entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.DOSING, fertilizer_ml={fertilizer.id: ml}))


def test_stock_is_debited_by_dosing_events(world):
    module, entry, _, circuit, grow, _ = world
    _dose(entry, circuit, grow, 150.0)
    _dose(entry, circuit, grow, 50.0)
    result = module.fertilizer_stock(grow.id)
    assert result.status is ResultStatus.ESTIMATED
    assert result.assumptions
    assert result.value.remaining_ml == 800.0
    # Stage D2 (developer decision 32): without an own threshold the developer default (20 % of the entered stock) judges
    # the stock, so the warning is a real yes/no now (before: None, "no threshold defined").
    assert result.value.reorder_warning is False
    assert result.value.reorder_threshold_ml == 200.0 and result.value.threshold_provenance == "developer default"
    assert any("developer default" in a for a in result.assumptions)


def test_stock_used_up_warns_and_overbooked_is_contradictory(world):
    module, entry, _, circuit, grow, _ = world
    _dose(entry, circuit, grow, 1000.0)
    assert module.fertilizer_stock(grow.id).value.reorder_warning is True
    _dose(entry, circuit, grow, 1.0)
    assert module.fertilizer_stock(grow.id).status is ResultStatus.CONTRADICTORY


def test_stock_unknown_input(world):
    module, *_, unset = world
    assert module.fertilizer_stock("nope").status is ResultStatus.UNKNOWN
    assert module.fertilizer_stock(unset.id).status is ResultStatus.UNKNOWN


def test_recipe_doses_scale_by_volume_and_prefer_exact_phase(world):
    module, _, glob, circuit, grow, _ = world
    glob.add(Recipe(circuit_id=circuit.id, items=(RecipeItem(fertilizer_id=grow.id, ml_per_l=1.0),)))
    glob.add(Recipe(circuit_id=circuit.id, phase_id="veg", items=(RecipeItem(fertilizer_id=grow.id, ml_per_l=2.0),)))
    assert module.recipe_doses(circuit.id, "veg", 10.0).value[0].ml == 20.0
    assert module.recipe_doses(circuit.id, "bloom", 10.0).value[0].ml == 10.0  # falls back to the general recipe


def test_recipe_doses_unknown_input(world):
    module, _, glob, circuit, grow, _ = world
    assert module.recipe_doses(circuit.id, "veg", 10.0).status is ResultStatus.UNKNOWN  # no recipe
    assert module.recipe_doses("nope", "veg", 10.0).status is ResultStatus.UNKNOWN
    assert module.recipe_doses(circuit.id, "veg", 0.0).status is ResultStatus.UNKNOWN
    glob.add(Recipe(circuit_id=circuit.id, items=(RecipeItem(fertilizer_id=grow.id),)))  # no amount
    assert module.recipe_doses(circuit.id, "veg", 10.0).status is ResultStatus.UNKNOWN
    glob.add(Recipe(circuit_id=circuit.id, items=(RecipeItem(fertilizer_id=grow.id, ml_per_l=1.0),)))  # now ambiguous
    assert module.recipe_doses(circuit.id, "veg", 10.0).status is ResultStatus.UNKNOWN


def _event(entry, circuit, kind, days_ago, water_l=None):
    entry.add(CircuitEvent(circuit_id=circuit.id, kind=kind, time=datetime(2026, 6, 10, 12, 0, tzinfo=UTC) - timedelta(days=days_ago), water_l=water_l))


def test_change_advice_unknown_without_change_event_or_circuit(world):
    module, entry, _, circuit, *_ = world
    when = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
    assert module.advise_tank_change("nope", when).status is ResultStatus.UNKNOWN
    _event(entry, circuit, CircuitEventKind.REFILL, 2, 10.0)  # a refill is no tank change
    result = module.advise_tank_change(circuit.id, when)
    assert result.status is ResultStatus.UNKNOWN
    assert "tank change" in result.causes[0]


def test_change_advice_default_interval_ok_due_overdue(world):
    module, entry, _, circuit, *_ = world
    when = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
    _event(entry, circuit, CircuitEventKind.TANK_CHANGE, 30)  # older change, superseded below
    change = _event(entry, circuit, CircuitEventKind.TANK_CHANGE, 10)
    ok = module.advise_tank_change(circuit.id, when).value
    assert (ok.advice, ok.change_recommended, ok.trigger) == ("ok", False, None)
    assert ok.days_since_change == pytest.approx(10.0)
    assert ok.days_remaining == pytest.approx(11.0)
    assert ok.rules[0].provenance == "developer default"
    assert ok.rules[0].threshold == 21.0
    assert any("developer default" in a for a in module.advise_tank_change(circuit.id, when).assumptions)
    assert module.advise_tank_change(circuit.id, when + timedelta(days=9)).value.advice == "due"  # 19 days, 2 left
    late = module.advise_tank_change(circuit.id, when + timedelta(days=14)).value  # 24 days
    assert (late.advice, late.trigger, late.change_recommended) == ("overdue", "interval_days", True)
    assert late.days_remaining == pytest.approx(-3.0)


def test_change_advice_uses_the_circuit_interval(world):
    module, entry, _, circuit, *_ = world
    circuit.tank_change_interval_days = 7.0
    _event(entry, circuit, CircuitEventKind.TANK_CHANGE, 10)
    result = module.advise_tank_change(circuit.id, datetime(2026, 6, 10, 12, 0, tzinfo=UTC))
    assert result.value.advice == "overdue"
    assert result.value.rules[0].provenance == "user setting"
    assert not any("developer default of" in a for a in result.assumptions)


def test_change_advice_topup_trigger(world):
    module, entry, _, circuit, *_ = world  # volume 300 l
    when = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
    circuit.tank_change_topup_ratio = 0.25
    _event(entry, circuit, CircuitEventKind.REFILL, 12, 200.0)  # before the change: not counted
    _event(entry, circuit, CircuitEventKind.TANK_CHANGE, 10)
    _event(entry, circuit, CircuitEventKind.REFILL, 5, 40.0)
    below = module.advise_tank_change(circuit.id, when).value
    assert below.advice == "ok"
    assert below.rules[1].value == pytest.approx(40.0 / 300.0)
    _event(entry, circuit, CircuitEventKind.REFILL, 1, 40.0)  # 80 l = 0.267 of 300 l
    fired = module.advise_tank_change(circuit.id, when).value
    assert (fired.advice, fired.trigger) == ("due", "topup_ratio")
    assert fired.reasons == ("topup_ratio",)


def test_change_advice_topup_without_volume_is_unknown(world):
    module, entry, _, circuit, *_ = world
    circuit.volume_l = None
    circuit.tank_change_topup_ratio = 0.25
    _event(entry, circuit, CircuitEventKind.TANK_CHANGE, 1)
    assert module.advise_tank_change(circuit.id, datetime(2026, 6, 10, 12, 0, tzinfo=UTC)).status is ResultStatus.UNKNOWN


def test_change_settings_must_be_positive():
    from custom_components.hydroponics_manager.core.errors import DomainError

    with pytest.raises(DomainError):
        Circuit(name="x", tank_change_interval_days=0.0).validate()
    with pytest.raises(DomainError):
        Circuit(name="x", tank_change_topup_ratio=-1.0).validate()


NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


class SeriesSource:
    def __init__(self, points):
        self.points = points

    def read(self, entity_id, start, end):
        return Result.valid(tuple(SeriesPoint(NOW - timedelta(days=d), v) for d, v in self.points))


def _tank(points, *, level_entity="sensor.level", assignment=True, **assign_kwargs):
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    circuit = entry.add(Circuit(name="C1", volume_l=300.0, level_source_entity=level_entity))
    if assignment:
        entry.add(SensorAssignment(name="level", quantity=MeasuredQuantity.LEVEL, entity_id="sensor.level", input_unit="l", **assign_kwargs))
    interfaces = Interfaces(time_series_source=SeriesSource(points))
    return ALL_MODULES["D"](ModuleContext(repository=entry, interfaces=interfaces, global_repository=glob)), circuit


def test_tank_forecast_extrapolates_the_falling_level():
    module, circuit = _tank([(2.0, 100.0), (1.0, 90.0), (0.5, 80.0)])  # 20 l fallen in a 2-day window
    result = module.forecast_tank_empty(circuit.id, NOW, 2.0)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.consumption_l_per_day == pytest.approx(10.0)
    assert result.value.level_l == 80.0
    assert result.value.days_until_empty == pytest.approx(8.0)
    assert result.assumptions


def test_tank_forecast_ignores_refills():
    module, circuit = _tank([(2.0, 100.0), (1.5, 90.0), (1.0, 200.0), (0.5, 190.0)])  # two falls of 10, one refill
    value = module.forecast_tank_empty(circuit.id, NOW, 2.0).value
    assert value.consumption_l_per_day == pytest.approx(10.0)
    assert value.days_until_empty == pytest.approx(19.0)


def test_tank_forecast_unknown_cases():
    module, circuit = _tank([(2.0, 100.0), (1.0, 100.0)])  # nothing fell
    assert module.forecast_tank_empty(circuit.id, NOW, 2.0).status is ResultStatus.UNKNOWN
    module, circuit = _tank([(1.0, 100.0)])  # one reading
    assert module.forecast_tank_empty(circuit.id, NOW, 2.0).status is ResultStatus.UNKNOWN
    module, circuit = _tank([(2.0, 100.0), (1.0, 90.0)])
    assert module.forecast_tank_empty(circuit.id, NOW, 0).status is ResultStatus.UNKNOWN  # no window
    assert module.forecast_tank_empty("nope", NOW, 2.0).status is ResultStatus.UNKNOWN
    module, circuit = _tank([(2.0, 100.0), (1.0, 90.0)], level_entity=None)
    assert module.forecast_tank_empty(circuit.id, NOW, 2.0).status is ResultStatus.UNKNOWN
    module, circuit = _tank([(2.0, 100.0), (1.0, 90.0)], assignment=False)
    assert module.forecast_tank_empty(circuit.id, NOW, 2.0).status is ResultStatus.UNKNOWN


def test_tank_forecast_drops_readings_outside_the_valid_range():
    module, circuit = _tank([(2.0, 100.0), (1.5, 0.0), (1.0, 90.0)], valid_min=1.0)  # the 0 is a sensor glitch
    assert module.forecast_tank_empty(circuit.id, NOW, 2.0).value.consumption_l_per_day == pytest.approx(5.0)


def test_water_uptake_of_module_g_is_the_level_drop_in_litres():
    module, circuit = _tank([(2.0, 100.0), (1.0, 90.0), (0.5, 80.0)])
    uptake = ALL_MODULES["G"](module.context).water_uptake(circuit.id, NOW - timedelta(days=2), NOW)
    assert uptake.status is ResultStatus.ESTIMATED
    assert uptake.value == pytest.approx(20.0)
    assert any("not adjusted" in a for a in uptake.assumptions)
    assert ALL_MODULES["G"](module.context).water_uptake(circuit.id, NOW, NOW).status is ResultStatus.UNKNOWN
    assert ALL_MODULES["G"](module.context).water_uptake("nope", NOW - timedelta(days=1), NOW).status is ResultStatus.UNKNOWN


class _PerEntitySource:
    def __init__(self, series):
        self.series = series

    def read(self, entity_id, start, end):
        return Result.valid(tuple(SeriesPoint(NOW - timedelta(days=d), v) for d, v in self.series[entity_id]))


def _two_tanks(second=((2.0, 50.0), (1.0, 40.0))):
    from custom_components.hydroponics_manager.core.model.circuit import Tank

    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    circuit = entry.add(Circuit(name="C1"))
    a = entry.add(Tank(name="A", circuit_id=circuit.id, volume_l=300.0, level_source_entity="sensor.a"))
    b = entry.add(Tank(name="B", circuit_id=circuit.id, volume_l=200.0, level_source_entity="sensor.b"))
    for entity in ("sensor.a", "sensor.b"):
        entry.add(SensorAssignment(name=entity, quantity=MeasuredQuantity.LEVEL, entity_id=entity, input_unit="l"))
    source = _PerEntitySource({"sensor.a": [(2.0, 100.0), (1.0, 90.0)], "sensor.b": list(second)})
    module = ALL_MODULES["D"](ModuleContext(repository=entry, interfaces=Interfaces(time_series_source=source), global_repository=glob))
    return module, circuit, a, b


def test_several_tanks_are_forecast_separately():
    module, circuit, a, b = _two_tanks()
    assert module.forecast_tank_empty(circuit.id, NOW, 2.0).status is ResultStatus.UNKNOWN  # which tank?
    only_a = module.forecast_tank_empty(circuit.id, NOW, 2.0, a.id).value
    assert (only_a.tank_id, only_a.level_l, only_a.consumption_l_per_day) == (a.id, 90.0, 5.0)
    result = module.tank_forecasts(circuit.id, NOW, 2.0)
    assert {f.tank_id: f.days_until_empty for f in result.value} == {a.id: pytest.approx(18.0), b.id: pytest.approx(8.0)}
    assert module.forecast_tank_empty(circuit.id, NOW, 2.0, "other").status is ResultStatus.UNKNOWN


def test_tank_forecasts_name_tanks_without_forecast_and_are_unknown_without_any():
    module, circuit, a, b = _two_tanks(second=((2.0, 50.0), (1.0, 50.0)))  # tank B did not fall
    result = module.tank_forecasts(circuit.id, NOW, 2.0)
    assert [f.tank_id for f in result.value] == [a.id]
    assert any(b.id in note for note in result.assumptions)
    assert module.tank_forecasts("nope", NOW, 2.0).status is ResultStatus.UNKNOWN


def test_water_uptake_adds_the_falls_of_all_tanks_and_needs_every_tank():
    module, circuit, _, _ = _two_tanks()
    g = ALL_MODULES["G"](module.context)
    assert g.water_uptake(circuit.id, NOW - timedelta(days=2), NOW).value == pytest.approx(20.0)  # 10 + 10
    module, circuit, _, _ = _two_tanks(second=((2.0, 50.0), (1.0, 50.0)))
    assert ALL_MODULES["G"](module.context).water_uptake(circuit.id, NOW - timedelta(days=2), NOW).status is ResultStatus.UNKNOWN


def test_circuit_without_tank_records_keeps_its_implicit_tank():
    module, circuit = _tank([(2.0, 100.0), (1.0, 90.0)])
    assert module.tank_ids(circuit.id) == [None]
    assert module.tank_forecasts(circuit.id, NOW, 2.0).value[0].tank_id is None


def test_tank_forecast_divides_by_the_span_the_readings_cover():
    # A new sensor (or purged history): the readings cover 1 of the 7 days; 10 l fell in that day, 70 l are left.
    module, circuit = _tank([(1.0, 80.0), (0.01, 70.0)])
    result = module.forecast_tank_empty(circuit.id, NOW, 7.0)
    assert result.value.consumption_l_per_day == pytest.approx(10.0)
    assert result.value.days_until_empty == pytest.approx(7.0)
    assert any("cover only the last 1.00 of the 7 days" in a for a in result.assumptions)
    uptake = ALL_MODULES["G"](module.context).water_uptake(circuit.id, NOW - timedelta(days=7), NOW)
    assert uptake.value == pytest.approx(10.0)
    assert any("after the window start" in a for a in uptake.assumptions)

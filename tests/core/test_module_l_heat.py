"""Module L: pure calculation cores and the three filled operations (synthetic numbers only)."""

from datetime import UTC, datetime

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces, IrradiancePoint
from custom_components.hydroponics_manager.core.model.heat import (
    CollectorArray,
    CollectorType,
    DemandSource,
    HeatConsumer,
    HeatSystem,
)
from custom_components.hydroponics_manager.core.modules import ModuleContext
from custom_components.hydroponics_manager.core.modules import l_heat_calc as calc
from custom_components.hydroponics_manager.core.modules.l_heat_energy import HeatEnergyModule
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

T0 = datetime(2026, 6, 1, 10, tzinfo=UTC)
T1 = datetime(2026, 6, 1, 13, tzinfo=UTC)


class FakeIrradiance:
    def forecast(self, latitude, longitude, tilt, azimuth, start, end):
        return Result.valid(tuple(IrradiancePoint(T0, v) for v in (500.0, 800.0, 0.0)))


def _module(irradiance=None):
    interfaces = Interfaces() if irradiance is None else Interfaces(irradiance_forecast=irradiance)
    repo = Repository(ENTRY_KINDS)
    glob = Repository(GLOBAL_KINDS)
    module = HeatEnergyModule(ModuleContext(repository=repo, interfaces=interfaces, global_repository=glob))
    module.glob = glob
    return module, repo


# --- pure cores -----------------------------------------------------------------------------------------------


def test_collector_power_characteristic():
    # 0.8*1000 - 4*(50-20) - 0.01*30^2 = 800 - 120 - 9
    assert calc.collector_power_per_m2(0.8, 4.0, 0.01, 1000.0, 50.0, 20.0) == pytest.approx(671.0)


def test_collector_power_never_negative_and_zero_without_light():
    assert calc.collector_power_per_m2(0.8, 4.0, 0.01, 50.0, 90.0, 0.0) == 0.0
    assert calc.collector_power_per_m2(0.8, 4.0, 0.01, 0.0, 20.0, 20.0) == 0.0


def test_collector_energy_sums_hours_and_scales_with_area():
    kwh = calc.collector_energy_kwh(0.5, 0.0, 0.0, 2.0, [1000.0, 500.0], 20.0, 20.0)
    assert kwh == pytest.approx((500 + 250) * 2.0 / 1000.0)


def test_heat_demand_balance_and_floor():
    # hour 1: 10*(20-0) - 50 = 150 W; hour 2: 10*(20-10) - 500 -> 0
    assert calc.heat_demand_kwh(10.0, 20.0, [0.0, 10.0], [50.0, 500.0]) == pytest.approx(0.15)
    with pytest.raises(ValueError):
        calc.heat_demand_kwh(10.0, 20.0, [0.0], [])


def test_solar_gain_and_storage():
    assert calc.glazing_solar_gain_w(100.0, 3.0, 0.5) == pytest.approx(150.0)
    assert calc.storage_heat_content_kwh(1000.0, 60.0, 20.0) == pytest.approx(1000 * 4186 * 40 / 3.6e6)
    assert calc.storage_heat_content_kwh(1000.0, 10.0, 20.0) == 0.0
    assert calc.storage_loss_kwh(2.0, 60.0, 20.0, 10.0) == pytest.approx(0.8)


def test_distribution_by_priority_and_uncovered():
    entries = [calc.DemandEntry("b", 2, 5.0), calc.DemandEntry("a", 1, 4.0), calc.DemandEntry("c", 3, 2.0)]
    allocated, uncovered = calc.distribute_by_priority(6.0, entries)
    assert allocated == {"a": 4.0, "b": 2.0, "c": 0.0}
    assert uncovered == {"a": 0.0, "b": 3.0, "c": 2.0}


# --- collector_yield ------------------------------------------------------------------------------------------


def _array(module, repo):
    ctype = CollectorType(eta0=0.5, a1=0.0, a2=0.0)
    module.glob.add(ctype)
    array = CollectorArray(collector_type_id=ctype.id, area_m2=2.0, tilt_deg=30.0, azimuth_deg=180.0)
    repo.add(array)
    return ctype, array


INPUTS = {"latitude": 1.0, "longitude": 2.0, "mean_collector_temp_c": 20.0, "ambient_temp_c": 20.0}


def test_yield_unknown_for_missing_array():
    module, _ = _module()
    assert module.collector_yield("nope", T0, T1).status is ResultStatus.UNKNOWN


def test_yield_unknown_names_missing_parameters():
    module, repo = _module(FakeIrradiance())
    ctype = CollectorType()
    module.glob.add(ctype)
    array = CollectorArray(collector_type_id=ctype.id)
    repo.add(array)
    result = module.collector_yield(array.id, T0, T1)
    assert result.status is ResultStatus.UNKNOWN
    for name in ("eta0", "a1", "a2", "area_m2", "latitude", "ambient temperature"):
        assert name in result.causes[0]
    assert not result.allows_control


def test_yield_with_dummy_irradiance_is_unknown():
    module, repo = _module()
    _, array = _array(module, repo)
    result = module.collector_yield(array.id, T0, T1, **INPUTS)
    assert result.status is ResultStatus.UNKNOWN
    assert result.value is None


def test_yield_estimated_with_assumptions():
    module, repo = _module(FakeIrradiance())
    _, array = _array(module, repo)
    result = module.collector_yield(array.id, T0, T1, **INPUTS)
    assert result.status is ResultStatus.ESTIMATED
    assert result.assumptions
    assert result.value.kwh == pytest.approx(0.5 * 1300.0 * 2.0 / 1000.0)


def test_yield_applies_correction_factor():
    module, repo = _module(FakeIrradiance())
    _, array = _array(module, repo)
    array.correction_factor = 0.5
    result = module.collector_yield(array.id, T0, T1, **INPUTS)
    assert result.value.kwh == pytest.approx(0.65)
    assert "learned array correction factor applied" in result.assumptions


def test_yield_end_before_start_is_contradictory():
    module, repo = _module(FakeIrradiance())
    _, array = _array(module, repo)
    assert module.collector_yield(array.id, T1, T0, **INPUTS).status is ResultStatus.CONTRADICTORY


# --- heat_demand ----------------------------------------------------------------------------------------------


def test_demand_unknown_without_solar_gain_series():
    module, repo = _module()
    consumer = HeatConsumer(target_temperature_c=20.0)
    repo.add(consumer)
    result = module.heat_demand(consumer.id, T0, T1, ua_w_per_k=10.0, outdoor_temps_c=[0.0])
    assert result.status is ResultStatus.UNKNOWN
    assert "solar gain" in result.causes[0]


def test_demand_unknown_without_ua_and_target():
    module, repo = _module()
    consumer = HeatConsumer()
    repo.add(consumer)
    result = module.heat_demand(consumer.id, T0, T1)
    assert result.status is ResultStatus.UNKNOWN
    assert "target temperature" in result.causes[0]
    assert "UA" in result.causes[0]


def test_demand_estimated_value():
    module, repo = _module()
    consumer = HeatConsumer(target_temperature_c=20.0)
    repo.add(consumer)
    result = module.heat_demand(
        consumer.id, T0, T1, ua_w_per_k=10.0, outdoor_temps_c=[0.0, 10.0], solar_gains_w=[50.0, 500.0]
    )
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.kwh == pytest.approx(0.15)


def test_demand_measurement_source_not_computed():
    module, repo = _module()
    consumer = HeatConsumer(target_temperature_c=20.0, demand_source=DemandSource.MEASUREMENT)
    repo.add(consumer)
    assert module.heat_demand(consumer.id, T0, T1).status is ResultStatus.UNKNOWN


def test_demand_series_length_mismatch_is_contradictory():
    module, repo = _module()
    consumer = HeatConsumer(target_temperature_c=20.0)
    repo.add(consumer)
    result = module.heat_demand(consumer.id, T0, T1, ua_w_per_k=1.0, outdoor_temps_c=[0.0], solar_gains_w=[])
    assert result.status is ResultStatus.CONTRADICTORY


# --- distribute_by_priority -----------------------------------------------------------------------------------


def _system(repo):
    low = HeatConsumer(priority=2)
    high = HeatConsumer(priority=1)
    repo.add(low)
    repo.add(high)
    system = HeatSystem(heat_consumer_ids=(low.id, high.id))
    repo.add(system)
    return system, high, low


def test_distribution_unknown_without_available_heat_or_demand():
    module, repo = _module()
    system, high, low = _system(repo)
    assert module.distribute_by_priority(system.id, T0, T1).status is ResultStatus.UNKNOWN
    result = module.distribute_by_priority(system.id, T0, T1, available_kwh=3.0, demand_kwh={high.id: 1.0})
    assert result.status is ResultStatus.UNKNOWN
    assert low.id in result.causes[0]


def test_distribution_serves_high_priority_first():
    module, repo = _module()
    system, high, low = _system(repo)
    result = module.distribute_by_priority(
        system.id, T0, T1, available_kwh=3.0, demand_kwh={high.id: 2.0, low.id: 4.0}
    )
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.allocated_kwh == {high.id: 2.0, low.id: 1.0}
    assert result.value.uncovered_kwh == {high.id: 0.0, low.id: 3.0}


def test_season_recommendation_is_still_a_dummy():
    module, _ = _module()
    assert module.season_recommendation("g", "c").status is ResultStatus.NOT_IMPLEMENTED

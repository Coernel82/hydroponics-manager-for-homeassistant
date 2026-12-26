"""Stage HS: heat system V1 capture, core part (synthetic numbers only, nothing from a real installation).

Incidence angles, the modifier table, the collector yield with the incidence angle modifier and the horizon profile, the
temperatures from sensors, the meter energy of the auxiliary heaters, the archive kinds and the guard that no service of
Home Assistant is ever called by the heat services.
"""

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core.archive import ARCHIVE_KINDS, archive_record
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces, IrradiancePoint, SeriesPoint, SunPosition
from custom_components.hydroponics_manager.core.model.circuit import MeasuredQuantity, SensorAssignment
from custom_components.hydroponics_manager.core.model.greenhouse import HorizonProfile
from custom_components.hydroponics_manager.core.model.heat import (
    AuxiliaryHeater,
    CollectorArray,
    CollectorType,
    HeatConsumer,
    HeatStorage,
    HeatSystem,
    IamPoint,
)
from custom_components.hydroponics_manager.core.modules import ModuleContext
from custom_components.hydroponics_manager.core.modules import l_heat_calc as calc
from custom_components.hydroponics_manager.core.modules.l_heat_energy import HeatEnergyModule, WeatherHour
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

ROOT = Path(__file__).resolve().parents[2]
T_END = datetime(2026, 6, 1, 12, tzinfo=UTC)  # the hour 11:00 to 12:00
T_START = T_END - timedelta(hours=1)


# --- pure calculation ------------------------------------------------------------------------------------------------


def test_the_sun_in_front_of_a_south_plane_has_no_incidence_angle():
    cos_i, theta_l, theta_t = calc.incidence_angles(180.0, 60.0, 180.0, 30.0)  # the sun is normal to the plane
    assert cos_i == pytest.approx(1.0)
    assert theta_l == pytest.approx(0.0, abs=1e-6)
    assert theta_t == pytest.approx(0.0, abs=1e-6)


def test_the_longitudinal_angle_runs_along_the_slope_and_the_transversal_across():
    # a horizontal plane, the sun in the north at 45 degrees: the angle lies in the plane along the slope (north-south)
    cos_i, theta_l, theta_t = calc.incidence_angles(0.0, 45.0, 180.0, 0.0)
    assert cos_i == pytest.approx(0.7071, abs=1e-3)
    assert theta_l == pytest.approx(45.0, abs=1e-3)
    assert theta_t == pytest.approx(0.0, abs=1e-6)
    # the sun in the east: the angle lies across the slope
    _, theta_l, theta_t = calc.incidence_angles(90.0, 45.0, 180.0, 0.0)
    assert theta_l == pytest.approx(0.0, abs=1e-6)
    assert theta_t == pytest.approx(45.0, abs=1e-3)


def test_a_sun_behind_the_plane_has_a_negative_cosine():
    cos_i, theta_l, _ = calc.incidence_angles(0.0, 20.0, 180.0, 60.0)
    assert cos_i < 0
    assert theta_l > 90.0


GRID = [(0.0, 0.0, 1.0), (60.0, 0.0, 0.8), (0.0, 60.0, 0.6), (60.0, 60.0, 0.4)]


def test_the_biaxial_table_is_interpolated_and_clamped_at_its_edges():
    assert calc.biaxial_table_modifier(GRID, 0.0, 0.0) == pytest.approx(1.0)
    assert calc.biaxial_table_modifier(GRID, 30.0, 0.0) == pytest.approx(0.9)
    assert calc.biaxial_table_modifier(GRID, 30.0, 30.0) == pytest.approx((1.0 + 0.8 + 0.6 + 0.4) / 4)
    assert calc.biaxial_table_modifier(GRID, 85.0, 0.0) == pytest.approx(0.8)  # no extrapolation


def test_an_incomplete_table_gives_no_modifier():
    assert calc.biaxial_table_modifier(GRID[:3], 10.0, 10.0) is None
    assert calc.biaxial_table_modifier([], 10.0, 10.0) is None


def test_the_split_power_equals_the_total_power_without_modifiers():
    total = calc.collector_power_per_m2(0.8, 4.0, 0.01, 1000.0, 50.0, 20.0)
    assert calc.collector_power_split_per_m2(0.8, 4.0, 0.01, 700.0, 300.0, 1.0, 1.0, 50.0, 20.0) == pytest.approx(total)
    assert calc.collector_power_split_per_m2(0.8, 4.0, 0.01, 0.0, 0.0, 1.0, 1.0, 50.0, 20.0) == 0.0


def test_window_mean_holds_values_and_never_fills_a_gap_before_the_first_one():
    t = datetime(2026, 6, 1, 10, tzinfo=UTC)
    points = [(t, 10.0), (t + timedelta(minutes=30), 20.0)]
    assert calc.window_mean(points, t, t + timedelta(hours=1)) == pytest.approx(15.0)
    assert calc.window_mean(points, t - timedelta(hours=1), t) is None  # nothing in force before the first value
    assert calc.window_mean(points, t + timedelta(minutes=40), t + timedelta(hours=1)) == pytest.approx(20.0)


def test_meter_energy_sums_the_rises_and_reads_a_drop_as_a_reset():
    assert calc.meter_energy_kwh([10.0, 10.0, 12.5]) == (2.5, 0)
    assert calc.meter_energy_kwh([10.0, 12.0, 1.0, 3.0]) == (2.0 + 1.0 + 2.0, 1)
    assert calc.meter_energy_kwh([5.0]) == (0.0, 0)


# --- collector yield -------------------------------------------------------------------------------------------------


class FixedIrradiance:
    def __init__(self, value: float = 800.0, hours: int = 1) -> None:
        self.value, self.hours = value, hours

    def forecast(self, latitude, longitude, tilt, azimuth, start, end):
        return Result.valid(tuple(IrradiancePoint(T_END - timedelta(hours=i), self.value) for i in reversed(range(self.hours))))


class FixedSun:
    def __init__(self, azimuth: float = 180.0, elevation: float = 60.0) -> None:
        self.position_ = SunPosition(azimuth, elevation)

    def position(self, when, latitude, longitude, elevation_m):
        return Result.valid(self.position_)


class FakeSeries:
    """A time-series source with fixed step series per entity."""

    def __init__(self, series: dict[str, list[tuple[datetime, float]]]) -> None:
        self.series = series

    def read(self, entity_id, start, end):
        if entity_id not in self.series:
            return Result.unknown(__import__("custom_components.hydroponics_manager.core.texts", fromlist=["note"]).note("misc.recorder_not_loaded"))
        return Result.valid(tuple(SeriesPoint(t, v) for t, v in self.series[entity_id]))


def _setup(interfaces: Interfaces, *, ctype: CollectorType | None = None, horizon=None):
    repo, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    module = HeatEnergyModule(ModuleContext(repository=repo, interfaces=interfaces, global_repository=glob))
    ctype = ctype or CollectorType(eta0=0.8, a1=4.0, a2=0.01)
    glob.add(ctype)
    profile_id = None
    if horizon is not None:
        profile = HorizonProfile(name="Hedge", points=horizon)
        repo.add(profile)
        profile_id = profile.id
    array = CollectorArray(collector_type_id=ctype.id, area_m2=2.0, tilt_deg=30.0, azimuth_deg=180.0, horizon_profile_id=profile_id)
    repo.add(array)
    repo.add(HeatSystem(name="HS", collector_array_ids=(array.id,)))
    return module, repo, array


WEATHER = (WeatherHour(T_END, direct_normal_w_m2=700.0, temperature_c=20.0),)
KW = {"latitude": 50.0, "longitude": 8.0}


def test_the_modifiers_correct_the_direct_and_the_diffuse_share():
    ctype = CollectorType(eta0=0.8, a1=4.0, a2=0.01, iam_longitudinal=0.9, iam_transversal=0.95, iam_diffuse=0.8)
    module, _, array = _setup(Interfaces(irradiance_forecast=FixedIrradiance(), sun_position=FixedSun()), ctype=ctype)
    result = module.collector_yield(array.id, T_START, T_END, mean_collector_temp_c=50.0, weather=WEATHER, **KW)
    assert result.status is ResultStatus.ESTIMATED
    # beam 700 W/m2 (sun normal to the plane), diffuse 100: 0.8 * (0.855 * 700 + 0.8 * 100) - 4 * 30 - 0.01 * 900
    assert result.value.kwh == pytest.approx((0.8 * (0.855 * 700 + 0.8 * 100) - 120 - 9) * 2.0 / 1000.0)
    texts = [str(a) for a in result.assumptions]
    assert any("incidence angle modifier applied" in t for t in texts)
    assert not any("not applied" in t and "incidence" in t for t in texts)


def test_without_modifier_values_the_total_irradiance_is_used_and_the_result_says_so():
    module, _, array = _setup(Interfaces(irradiance_forecast=FixedIrradiance(), sun_position=FixedSun()))
    result = module.collector_yield(array.id, T_START, T_END, mean_collector_temp_c=50.0, weather=WEATHER, **KW)
    assert result.value.kwh == pytest.approx((0.8 * 800 - 120 - 9) * 2.0 / 1000.0)
    keys = {a.key for a in result.assumptions}
    assert "heat.incidence_angle_modifier_not_applied" in keys
    assert "heat.iam_reason_no_values" in keys
    assert "heat.horizon_none" in keys


def test_without_the_direct_share_the_modifier_is_not_applied_and_the_reason_is_named():
    ctype = CollectorType(eta0=0.8, a1=4.0, a2=0.01, iam_longitudinal=0.9, iam_transversal=0.9, iam_diffuse=0.8)
    module, _, array = _setup(Interfaces(irradiance_forecast=FixedIrradiance(), sun_position=FixedSun()), ctype=ctype)
    result = module.collector_yield(array.id, T_START, T_END, mean_collector_temp_c=50.0, ambient_temp_c=20.0, **KW)
    assert result.value.kwh == pytest.approx((0.8 * 800 - 120 - 9) * 2.0 / 1000.0)
    keys = {a.key for a in result.assumptions}
    assert {"heat.incidence_angle_modifier_not_applied", "heat.iam_reason_no_direct_share"} <= keys


def test_only_the_values_that_are_set_correct_their_share():
    ctype = CollectorType(eta0=0.8, a1=4.0, a2=0.01, iam_diffuse=0.8)  # no direct modifier
    module, _, array = _setup(Interfaces(irradiance_forecast=FixedIrradiance(), sun_position=FixedSun()), ctype=ctype)
    result = module.collector_yield(array.id, T_START, T_END, mean_collector_temp_c=50.0, weather=WEATHER, **KW)
    assert result.value.kwh == pytest.approx((0.8 * (700 + 0.8 * 100) - 129) * 2.0 / 1000.0)
    assert "heat.iam_direct_not_set" in {a.key for a in result.assumptions}


def test_a_biaxial_table_is_used_for_the_direct_share():
    ctype = CollectorType(eta0=0.8, a1=0.0, a2=0.0, iam_biaxial=tuple(IamPoint(longitudinal_deg=a, transversal_deg=b, factor=f) for a, b, f in GRID))
    module, _, array = _setup(Interfaces(irradiance_forecast=FixedIrradiance(), sun_position=FixedSun()), ctype=ctype)
    result = module.collector_yield(array.id, T_START, T_END, mean_collector_temp_c=20.0, weather=WEATHER, **KW)
    # the sun is normal: the table gives 1.0 for the direct share; the diffuse modifier is not set
    assert result.value.kwh == pytest.approx(0.8 * 800 * 2.0 / 1000.0)
    keys = {a.key for a in result.assumptions}
    assert "heat.iam_table_edge" in keys and "heat.iam_diffuse_not_set" in keys


def test_the_horizon_profile_removes_the_direct_share_while_the_sun_is_below_it():
    ctype = CollectorType(eta0=0.8, a1=4.0, a2=0.01)
    module, _, array = _setup(Interfaces(irradiance_forecast=FixedIrradiance(), sun_position=FixedSun(180.0, 60.0)), ctype=ctype, horizon=((0.0, 70.0), (180.0, 70.0)))
    result = module.collector_yield(array.id, T_START, T_END, mean_collector_temp_c=25.0, weather=WEATHER, **KW)
    # only the diffuse 100 W/m2 remains: 0.8 * 100 - 4 * 5 - 0.01 * 25
    assert result.value.kwh == pytest.approx((80.0 - 20.0 - 0.25) * 2.0 / 1000.0)
    shaded = next(a for a in result.assumptions if a.key == "heat.horizon_applied")
    assert shaded.params["hours"] == 1 and shaded.params["name"] == "Hedge"
    # a profile below the sun does not shade
    module, _, array = _setup(Interfaces(irradiance_forecast=FixedIrradiance(), sun_position=FixedSun(180.0, 60.0)), ctype=ctype, horizon=((0.0, 10.0), (180.0, 10.0)))
    free = module.collector_yield(array.id, T_START, T_END, mean_collector_temp_c=25.0, weather=WEATHER, **KW)
    assert free.value.kwh == pytest.approx((0.8 * 800 - 20.0 - 0.25) * 2.0 / 1000.0)


def test_the_temperatures_come_from_the_assigned_sensors_before_the_forecast_and_the_values_given():
    interfaces = Interfaces(irradiance_forecast=FixedIrradiance(), sun_position=FixedSun())
    module, repo, array = _setup(interfaces)
    system = repo.list(HeatSystem)[0]
    for quantity, entity in ((MeasuredQuantity.OUTDOOR_TEMPERATURE, "sensor.out"), (MeasuredQuantity.COLLECTOR_TEMPERATURE, "sensor.col")):
        repo.add(SensorAssignment(name=entity, quantity=quantity, entity_id=entity, input_unit="degC", scope_kind="heat_system", scope_id=system.id))
    interfaces.time_series_source = FakeSeries({"sensor.out": [(T_START, 10.0)], "sensor.col": [(T_START, 40.0)]})
    result = module.collector_yield(array.id, T_START, T_END, mean_collector_temp_c=99.0, ambient_temp_c=99.0, weather=WEATHER, **KW)
    assert result.value.kwh == pytest.approx((0.8 * 800 - 4 * 30 - 0.01 * 900) * 2.0 / 1000.0)
    origin = next(a for a in result.assumptions if a.key == "heat.ambient_temperature_origin")
    assert origin.params == {"sensor": 1, "forecast": 0, "constant": 0}
    # the sensor history is unreadable: the forecast and the value given take over, and the result says so
    interfaces.time_series_source = FakeSeries({})
    fallback = module.collector_yield(array.id, T_START, T_END, mean_collector_temp_c=40.0, weather=WEATHER, **KW)
    assert fallback.value.kwh == pytest.approx((0.8 * 800 - 4 * 20 - 0.01 * 400) * 2.0 / 1000.0)
    assert "heat.measured_series_unavailable" in {a.key for a in fallback.assumptions}


def test_an_hour_without_a_temperature_is_left_out_and_counted():
    interfaces = Interfaces(irradiance_forecast=FixedIrradiance(hours=2), sun_position=FixedSun())
    module, repo, array = _setup(interfaces)
    system = repo.list(HeatSystem)[0]
    repo.add(SensorAssignment(name="col", quantity=MeasuredQuantity.COLLECTOR_TEMPERATURE, entity_id="sensor.col", input_unit="degC", scope_kind="heat_system", scope_id=system.id))
    interfaces.time_series_source = FakeSeries({"sensor.col": [(T_START, 40.0)]})  # nothing in force in the first hour
    result = module.collector_yield(array.id, T_START - timedelta(hours=1), T_END, ambient_temp_c=20.0, **KW)
    assert result.status is ResultStatus.ESTIMATED
    assert (result.value.hours, result.value.skipped_hours) == (1, 1)
    assert result.value.kwh == pytest.approx((0.8 * 800 - 4 * 20 - 0.01 * 400) * 2.0 / 1000.0)
    assert "heat.hours_without_temperature" in {a.key for a in result.assumptions}


def test_without_any_source_of_the_collector_temperature_the_result_is_unknown():
    module, _, array = _setup(Interfaces(irradiance_forecast=FixedIrradiance(), sun_position=FixedSun()))
    result = module.collector_yield(array.id, T_START, T_END, ambient_temp_c=20.0, **KW)
    assert result.status is ResultStatus.UNKNOWN
    assert [m.key for m in result.causes[0].params["missing"]] == ["heat.input_mean_collector_temperature"]


def test_a_missing_value_gives_unknown_with_keyed_causes():
    module, _, array = _setup(Interfaces(irradiance_forecast=FixedIrradiance(), sun_position=FixedSun()), ctype=CollectorType(eta0=0.8))
    result = module.collector_yield(array.id, T_START, T_END, mean_collector_temp_c=30.0, ambient_temp_c=10.0, **KW)
    assert result.status is ResultStatus.UNKNOWN
    assert result.value is None
    assert result.causes[0].key == "heat.missing_inputs"
    assert {m.key for m in result.causes[0].params["missing"]} >= {"heat.input_collector_a1", "heat.input_collector_a2"}


# --- energy of the auxiliary heaters ----------------------------------------------------------------------------------


def _energy_setup(series: dict[str, list[tuple[datetime, float]]]):
    interfaces = Interfaces(time_series_source=FakeSeries(series))
    repo, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    module = HeatEnergyModule(ModuleContext(repository=repo, interfaces=interfaces, global_repository=glob))
    zone, other = HeatConsumer(name="Zone"), HeatConsumer(name="Other")
    for consumer in (zone, other):
        repo.add(consumer)
    mat = AuxiliaryHeater(name="Mat", consumer_ids=(zone.id,), energy_meter_entity="sensor.mat_kwh")
    fan = AuxiliaryHeater(name="Fan", consumer_ids=(zone.id, other.id), energy_meter_entity="sensor.fan_kwh")
    bare = AuxiliaryHeater(name="Bare", consumer_ids=(other.id,))
    for heater in (mat, fan, bare):
        repo.add(heater)
    repo.add(HeatSystem(name="HS", heat_consumer_ids=(zone.id, other.id), auxiliary_heater_ids=(mat.id, fan.id, bare.id)))
    return module, repo, (zone, other), (mat, fan, bare)


D0 = datetime(2026, 6, 1, tzinfo=UTC)
D1 = D0 + timedelta(days=1)


def test_the_energy_of_a_heater_is_the_rise_of_its_meter_and_the_cost_follows_the_price():
    series = {
        "sensor.mat_kwh": [(D0, 100.0), (D0 + timedelta(hours=6), 101.5), (D0 + timedelta(hours=12), 103.0)],
        "sensor.fan_kwh": [(D0, 7.0), (D0 + timedelta(hours=3), 2.0)],  # a reset: counted from zero
    }
    module, _, (zone, other), (mat, fan, bare) = _energy_setup(series)
    result = module.auxiliary_energy(next(iter(module.context.repository.list(HeatSystem))).id, D0, D1, prices={mat.id: 0.5, fan.id: 0.5})
    assert result.status is ResultStatus.ESTIMATED
    rows = {r.heater_id: r for r in result.value.heaters}
    assert rows[mat.id].kwh == pytest.approx(3.0) and rows[mat.id].cost == pytest.approx(1.5)
    assert rows[fan.id].kwh == pytest.approx(2.0) and rows[fan.id].resets == 1
    assert rows[bare.id].kwh is None and rows[bare.id].causes[0].key == "heat.heater_without_meter"
    assert rows[bare.id].cost is None and rows[bare.id].cost_causes[0].key == "heat.no_electricity_price"
    assert result.value.total_kwh is None  # one heater is unknown: no total, never a partial sum
    keys = {a.key for a in result.assumptions}
    assert {"heat.energy_from_meter_rises", "heat.meter_reset_assumed", "heat.shared_heater_not_split", "heat.some_heaters_unknown"} <= keys


def test_a_consumer_gets_only_the_heaters_that_serve_it_alone():
    series = {"sensor.mat_kwh": [(D0, 1.0), (D0 + timedelta(hours=1), 2.0)], "sensor.fan_kwh": [(D0, 0.0), (D0 + timedelta(hours=1), 5.0)]}
    module, repo, (zone, other), (mat, fan, bare) = _energy_setup(series)
    system = repo.list(HeatSystem)[0]
    result = module.auxiliary_energy(system.id, D0, D1, prices={mat.id: 0.25, fan.id: 0.25, bare.id: 0.25})
    consumers = {c.consumer_id: c for c in result.value.consumers}
    assert consumers[zone.id].kwh == pytest.approx(1.0)  # the mat only; the fan also serves the other consumer
    assert consumers[zone.id].cost == pytest.approx(0.25)
    assert consumers[zone.id].shared_heater_ids == (fan.id,)
    assert consumers[other.id].kwh is None  # its only own heater has no meter; the fan is shared and not split
    assert consumers[other.id].causes


def test_a_meter_without_a_value_at_the_start_is_unknown_not_a_guess():
    series = {"sensor.mat_kwh": [(D0 + timedelta(hours=2), 1.0), (D0 + timedelta(hours=5), 2.0)], "sensor.fan_kwh": []}
    module, repo, _, _ = _energy_setup(series)
    result = module.auxiliary_energy(repo.list(HeatSystem)[0].id, D0, D1)
    assert result.status is ResultStatus.UNKNOWN
    assert {c.key for c in result.causes} >= {"heat.meter_not_recorded_at_start", "heat.meter_no_values", "heat.heater_without_meter"}


def test_a_system_without_heaters_is_unknown_and_the_default_sources_are_dummies():
    repo = Repository(ENTRY_KINDS)
    module = HeatEnergyModule(ModuleContext(repository=repo, interfaces=Interfaces(), global_repository=Repository(GLOBAL_KINDS)))
    system = HeatSystem(name="HS")
    repo.add(system)
    assert module.auxiliary_energy(system.id, D0, D1).causes[0].key == "heat.no_auxiliary_heaters"


# --- archive, model and guard -----------------------------------------------------------------------------------------


def test_the_new_kinds_can_be_archived_and_a_consumer_leaves_the_list_of_its_heater():
    repo = Repository(ENTRY_KINDS)
    consumer = HeatConsumer(name="Zone")
    heater = AuxiliaryHeater(name="Mat", consumer_ids=(consumer.id,))
    profile = HorizonProfile(name="Hedge", points=((90.0, 5.0),))
    array = CollectorArray(name="Roof", horizon_profile_id=profile.id)
    for record in (consumer, heater, profile, array):
        repo.add(record)
    now = datetime(2026, 6, 1, tzinfo=UTC)
    assert "auxiliary_heater" in ARCHIVE_KINDS and "horizon_profile" in ARCHIVE_KINDS
    with pytest.raises(ValidationFailed):  # an array still uses the profile
        archive_record("horizon_profile", profile.id, repo, [], now)
    archive_record("heat_consumer", consumer.id, repo, [], now)
    assert repo.get(AuxiliaryHeater, heater.id).consumer_ids == ()
    archive_record("auxiliary_heater", heater.id, repo, [], now)
    assert repo.get(AuxiliaryHeater, heater.id).archived


def test_storage_sensor_ids_leave_the_storage_when_the_assignment_is_archived():
    repo = Repository(ENTRY_KINDS)
    sensor = SensorAssignment(name="top", quantity=MeasuredQuantity.STORAGE_TEMPERATURE, entity_id="sensor.top", input_unit="degC")
    storage = HeatStorage(name="Tank", temperature_sensor_ids=(sensor.id,))
    repo.add(sensor)
    repo.add(storage)
    archive_record("sensor_assignment", sensor.id, repo, [], datetime(2026, 6, 1, tzinfo=UTC))
    assert repo.get(HeatStorage, storage.id).temperature_sensor_ids == ()


def test_the_measured_quantities_of_the_heat_system_exist():
    values = {q.value for q in MeasuredQuantity}
    assert {"storage_temperature", "supply_temperature", "return_temperature", "heat_quantity", "energy", "flow", "collector_temperature"} <= values


def test_the_collector_type_round_trips_with_its_modifier_table():
    from custom_components.hydroponics_manager.core.serde import from_dict, to_dict

    ctype = CollectorType(name="T", iam_longitudinal=0.9, iam_biaxial=(IamPoint(longitudinal_deg=10.0, transversal_deg=20.0, factor=0.95),))
    assert from_dict(CollectorType, to_dict(ctype)) == ctype


def test_the_heat_services_never_call_a_service_of_home_assistant():
    """Capture only: the auxiliary heaters are never switched (no climate, water_heater, light or switch action either)."""
    source = (ROOT / "custom_components" / "hydroponics_manager" / "ha" / "services" / "heat.py").read_text(encoding="utf-8")
    assert not re.search(r"\.async_call\(|services\.call|async_turn_|turn_on|turn_off|set_hvac_mode|set_temperature", source)
    module = (ROOT / "custom_components" / "hydroponics_manager" / "core" / "modules" / "l_heat_energy.py").read_text(encoding="utf-8")
    assert not re.search(r"async_call|turn_on|turn_off|set_hvac_mode|\.write\(", module)

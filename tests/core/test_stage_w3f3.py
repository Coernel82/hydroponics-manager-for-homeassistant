"""Stage W3-F3: planting-out gates, the hourly model with solar gain and heat capacity, the heating power.

The mandatory reality check (owner, 2026-11-03: "tomatoes grow outside here: out in May, ripe in high summer") uses
the hourly climatology of the public location Berlin built from the Open-Meteo archive 2016-2025 (ERA5; weather data
by Open-Meteo.com, CC BY 4.0), stored compactly in ``tests/core/data/berlin_hourly_climatology.json.gz``.
"""

from __future__ import annotations

import dataclasses
import gzip
import json
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core import climate_check as cc
from custom_components.hydroponics_manager.core.climate_model import (
    HourlyClimatology,
    HourlyDay,
    HourlyForecast,
    HourlySeries,
    HouseModel,
    SolarFace,
    SunTable,
    beam_factors,
    build_hourly_climatology,
    simulate_day,
)
from custom_components.hydroponics_manager.core.envelope import (
    floor_preset_build_up,
    heat_capacity_estimate,
    solar_face_rows,
    surface_geometry,
)
from custom_components.hydroponics_manager.core.envelope_catalogue import MATERIALS
from custom_components.hydroponics_manager.core.model.crops import Crop
from custom_components.hydroponics_manager.core.model.greenhouse import FaceGlazing, Greenhouse
from custom_components.hydroponics_manager.core.model.heat import HeatConsumer, HeatConsumerKind
from custom_components.hydroponics_manager.core.model.planting import PlantingEventKind
from custom_components.hydroponics_manager.core.open_meteo import OpenMeteoHourly
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository

from test_stage_w3f2 import seasonal

DATA = Path(__file__).parent / "data" / "berlin_hourly_climatology.json.gz"
BERLIN = (52.52, 13.41)  # a public location, never the owner's site
TOMATO, CUCUMBER = "crop:solanum_lycopersicum", "crop:cucumis_sativus"
STRAWBERRY, LETTUCE = "crop:fragaria_ananassa", "crop:lactuca_sativa"
DARK = (0.0,) * 24
REGISTRY = load_offline_registry()


def _glob() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    for item in (*REGISTRY.crops, *REGISTRY.varieties, *REGISTRY.sources, *REGISTRY.source_values, *REGISTRY.registry_values):
        glob.add(item.__class__(**{f: getattr(item, f) for f in item.__dataclass_fields__}))
    return glob


@pytest.fixture(scope="module")
def berlin() -> cc.ClimateInputs:
    document = json.loads(gzip.open(DATA, "rt", encoding="utf-8").read())
    assert "CC BY 4.0" in document["meta"]["attribution"] and "Berlin" in document["meta"]["location"]
    clim = HourlyClimatology.from_compact(document["statistics"])
    return cc.ClimateInputs(climatology=clim, sun=SunTable.build(*BERLIN))


def _owner_like() -> Greenhouse:
    """The demo greenhouse, modelled on the owner's: 4.1 x 3.1 m, eave 2.0 m, ridge 2.6 m, compass 126 deg,
    Polyclear 16 mm everywhere, the very well insulated floor, class tight."""
    house = Greenhouse(
        name="gh", floor_plan=((0.0, 0.0), (4.1, 0.0), (4.1, 3.1), (0.0, 3.1)), eave_height=2.0, ridge_height=2.6,
        compass_angle=126.0,
    )  # fmt: skip
    faces = {s.key: FaceGlazing(material="polyclear_16") for s in surface_geometry(house)[0]}
    return dataclasses.replace(house, glazing=faces, floor=floor_preset_build_up("very_well_insulated"), infiltration_class="tight")


# ---- the hourly climatology and the data -------------------------------------------------------------------------------


def _series(days: int, temp_of) -> HourlySeries:
    first = datetime(2021, 1, 1, tzinfo=UTC)
    temps = tuple(temp_of(first + timedelta(hours=i)) for i in range(days * 24))
    zero = (0.0,) * len(temps)
    return HourlySeries(first, temps, zero, zero, tuple(100.0 if 10 <= (first + timedelta(hours=i)).hour <= 14 else 0.0 for i in range(len(temps))))


def test_hourly_climatology_median_percentile_window_and_round_trip():
    # three years, each hour = the year offset (0, 10, 20) plus the hour/10: median 10 + h/10, 10th percentile h/10
    series = _series(3 * 365, lambda t: (t.year - 2021) * 10.0 + t.hour / 10.0)
    clim = build_hourly_climatology(series, 1, 10.0, 10.0).value
    day = clim.day(date(2030, 1, 1), "typical")
    assert day is not None and math.isclose(day.temp[5], 10.5) and math.isclose(day.ghi[12], 100.0)
    cold = clim.day(date(2030, 1, 1), "cold")
    assert math.isclose(cold.temp[5], 0.5, abs_tol=1e-9)  # 10th percentile of 0,0,0,10,10,10,20,20,20 (+ 0.5)
    assert clim.samples == 9 and clim.window_days == 1  # 3 days x 3 years
    back = HourlyClimatology.from_compact(json.loads(json.dumps(clim.to_compact())))
    assert back.day(date(2030, 6, 1), "typical").temp == tuple(round(v * 10) / 10 for v in clim.day(date(2030, 6, 1), "typical").temp)
    assert "latitude" not in json.dumps(clim.to_compact())
    short = _series(2, lambda t: 1.0)
    assert build_hourly_climatology(short, 7, 10.0, 10.0).value is None


def test_forecast_and_archive_parsing_keep_only_the_hours():
    stamps = [(datetime(2027, 1, 1, tzinfo=UTC) + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(50)]
    hourly = {
        "time": stamps, "temperature_2m": [1.0] * 50, "direct_normal_irradiance": [0.0] * 50,
        "diffuse_radiation": [0.0] * 50, "shortwave_radiation": [0.0] * 50,
    }  # fmt: skip
    answer = {"latitude": 52.5, "longitude": 13.4, "elevation": 38.0, "hourly": hourly}
    block = OpenMeteoHourly(lambda _url: answer).get("x").value
    assert set(block) == {"time", "temperature_2m", "direct_normal_irradiance", "diffuse_radiation", "shortwave_radiation"}
    forecast = HourlyForecast.from_series(HourlySeries.from_hourly(block))
    assert forecast.first_day == date(2027, 1, 1) and len(forecast.days) == 2  # whole UTC days only
    assert "timezone=GMT" in OpenMeteoHourly.archive_url(1, 2, date(2020, 1, 1), date(2020, 12, 31))
    assert "direct_normal_irradiance" in OpenMeteoHourly.forecast_url(1, 2, date(2027, 1, 1), 16)
    failed = OpenMeteoHourly(lambda _url: (_ for _ in ()).throw(ConnectionError())).get("x")
    assert failed.value is None and failed.causes


# ---- sun, solar gain, thermal model ------------------------------------------------------------------------------------


def test_beam_factor_is_g_area_cos_incidence_and_only_in_front():
    sun = SunTable([[(180.0, 30.0)] * 24] * 365)  # south, 30 deg high all day (a test table)
    south = SolarFace("s", 2.0, 90.0, 180.0)
    north = SolarFace("n", 2.0, 90.0, 0.0)
    flat = SolarFace("f", 1.0, 0.0, 0.0)
    assert math.isclose(beam_factors([south], sun, 0)[12], 2.0 * math.cos(math.radians(30)))
    assert beam_factors([north], sun, 0)[12] == 0.0  # the sun is behind the face
    assert math.isclose(beam_factors([flat], sun, 0)[12], math.sin(math.radians(30)))
    night = SunTable([[(0.0, -5.0)] * 24] * 365)
    assert beam_factors([south], night, 0) == (0.0,) * 24
    # sky factors: a vertical face sees half the sky and half the ground (albedo 0.2)
    house = HouseModel.of(100.0, None, [south], 0.2)
    assert house.sky == pytest.approx((1.0, 0.2))


def test_sun_table_of_berlin_at_noon_in_june():
    sun = SunTable.build(*BERLIN)
    azimuth, elevation = sun.at(date(2001, 6, 21).timetuple().tm_yday - 1, 11)  # 10:30 UTC = 12:30 CEST
    assert 55 < elevation < 62 and 150 < azimuth < 190


def test_thermal_model_steady_state_exponential_ventilation_and_thermostat():
    day = HourlyDay((5.0,) * 24, DARK, (100.0,) * 24, DARK)
    face = SolarFace("f", 1.0, 0.0, 0.0)  # horizontal: diffuse factor 1
    steady = HouseModel.of(100.0, None, [face], 0.2)
    result = simulate_day(day, (0.0,) * 24, steady, None, None, 0.0, 3)
    assert all(math.isclose(t, 5.0 + 100.0 / 100.0) for t in result.temps)  # T_out + Q/H
    # exact exponential approach with C: one hour from 15 degC towards 5 degC
    mass = HouseModel.of(100.0, 200.0, [], 0.2)
    cold = HourlyDay((5.0,) * 24, DARK, DARK, DARK)
    from custom_components.hydroponics_manager.core.climate_model import _hour  # noqa: PLC0415

    t1, _heat = _hour(15.0, 5.0, 5.0, 0.0, mass, None, None, 0.0)
    assert math.isclose(t1, 5.0 + 10.0 * math.exp(-0.5))
    # ventilation caps at max(T_vent, T_out)
    sunny = HourlyDay((5.0,) * 24, DARK, (5000.0,) * 24, DARK)
    capped = simulate_day(sunny, (0.0,) * 24, steady, 20.0, None, 0.0, 3)
    assert max(capped.temps) == 20.0
    # thermostat: enough power holds the set point, a weak heater lifts by P/H (steady state)
    held = simulate_day(cold, (0.0,) * 24, HouseModel.of(100.0, None, [], 0.2), None, 10.0, 2000.0, 3)
    assert all(math.isclose(t, 10.0) for t in held.temps) and math.isclose(held.heat_wh, 24 * 500.0)
    weak = simulate_day(cold, (0.0,) * 24, HouseModel.of(100.0, None, [], 0.2), None, 10.0, 200.0, 3)
    assert all(math.isclose(t, 7.0) for t in weak.temps)
    dynamic = simulate_day(cold, (0.0,) * 24, mass, None, 10.0, 2000.0, 3)
    assert min(dynamic.temps) >= 10.0 - 1e-9


# ---- the envelope: heat capacity, g ------------------------------------------------------------------------------------


def test_heat_capacity_estimate_of_the_owner_like_floor():
    house = _owner_like()
    found = heat_capacity_estimate(house)
    assert found.origin == "estimate"
    parts = {r.name_key: r for r in found.rows}
    assert parts["air"].wh_per_k == pytest.approx(0.34 * 29.2, rel=0.01)
    assert parts["floor_screed"].wh_per_k == pytest.approx(0.061 * 13.0 * 2000 * 1000 / 3600, rel=0.01)  # 440 Wh/K
    assert parts["floor_levelling"].wh_per_k == pytest.approx(0.010 * 13.0 * 1600 * 1000 / 3600, rel=0.01)
    assert parts["floor_spc"].wh_per_k == pytest.approx(0.0038 * 13.0 * 1390 * 900 / 3600, rel=0.01)
    assert not parts["floor_impact"].counted and parts["floor_impact"].reason == "no_table_value"
    assert "floor_slab" not in parts and "floor_gravel" not in parts  # below the insulation
    assert 500 < found.value < 550
    own = heat_capacity_estimate(dataclasses.replace(house, effective_heat_capacity_wh_per_k=800.0))
    assert (own.value, own.origin) == (800.0, "own")
    bare = heat_capacity_estimate(dataclasses.replace(house, floor=None))
    assert bare.value == pytest.approx(0.34 * 29.2, rel=0.01)


def test_g_values_from_the_data_sheets_or_the_light_approximation():
    assert MATERIALS["polyclear_16"].g_value == 0.70 and "1-g" in MATERIALS["polyclear_16"].g_basis
    assert MATERIALS["float_glass_4"].g_value == 0.88 and MATERIALS["pe_film_single"].g_value is None
    house = _owner_like()
    rows = solar_face_rows(house)
    assert all(r.g_value == 0.70 and r.g_origin == "catalogue" for r in rows)
    film = dataclasses.replace(house, glazing={k: FaceGlazing(material="pe_film_single") for k in house.glazing})
    assert all(r.g_value == 0.90 and r.g_origin == "light_approximation" for r in solar_face_rows(film))
    unknown = dataclasses.replace(house, glazing={})
    assert all(r.g_value is None for r in solar_face_rows(unknown))
    solid = dataclasses.replace(house, glazing={k: FaceGlazing(material="solid_wall", u_value=0.3) for k in house.glazing})
    assert all(r.g_value == 0.0 for r in solar_face_rows(solid))


def test_heating_power_of_the_greenhouse_when_the_zone_has_none():
    repo = Repository(ENTRY_KINDS)
    house = dataclasses.replace(_owner_like(), heating_power_w=1500.0, heating_power_note="heating mat")
    assert cc.heating_for("gh1", [], house).power_origin == "greenhouse"
    repo.add(HeatConsumer(name="Zone", kind=HeatConsumerKind.HEATING_ZONE, target_id="gh1", target_temperature_c=8.0))
    found = cc.heating_for("gh1", [repo], house)
    assert (found.state, found.power_w, found.power_origin, found.cap_c, found.note) == ("set", 1500.0, "greenhouse", 8.0, "heating mat")
    repo2 = Repository(ENTRY_KINDS)
    repo2.add(HeatConsumer(name="Zone", kind=HeatConsumerKind.HEATING_ZONE, target_id="gh1", power_limit_w=900.0))
    assert cc.heating_for("gh1", [repo2], house).power_w == 900.0  # the heat system's power comes first


# ---- the crop's gates ------------------------------------------------------------------------------------------------


def test_crop_needs_planting_out_versus_raising():
    glob = _glob()
    tomato = cc.crop_needs(glob, glob.get(Crop, TOMATO))
    assert tomato.tender is True and tomato.frost_basis == "plant_out_frost_rule"
    assert tomato.plant_out_night == (10.0, 15.6) and tomato.raising_night == (15.6, 15.6)
    assert tomato.vent_c == 23.9 and tomato.growth_min == (18.3, 18.3)
    assert tomato.unchecked(False) == ("plant_out_soil",) and tomato.unchecked(True) == ()
    window = cc.StartWindow(date(2027, 5, 1), 90)
    codes = [g.code for g in cc._gates(tomato, window, cc.CLIMATE_DEFAULTS)]
    assert codes == ["frost", "night_min"]  # planting out: never the seedling value, the growth minimum gates nothing
    sown = [g.code for g in cc._gates(tomato, dataclasses.replace(window, sown_in_slot=True), cc.CLIMATE_DEFAULTS)]
    assert sown == ["frost", "raising_night", "germination_min"]
    lettuce = cc.crop_needs(glob, glob.get(Crop, LETTUCE))
    # stage R3: a sourced numeric frost limit (NCSU damage range of hardened lettuce) now gates it; the class alone did not
    assert lettuce.tender is True and lettuce.frost_basis == "frost_tolerance_min" and lettuce.frost_limit == (-6.7, -3.9)
    assert lettuce.plant_out_night is None and "frost" not in lettuce.unchecked(False)
    strawberry = cc.crop_needs(glob, glob.get(Crop, STRAWBERRY))  # stage R2: the planted perennial is winter-hardy (moderate)
    assert strawberry.tender is False and strawberry.frost_basis == "frost_sensitivity" and strawberry.known(False)
    coriander = cc.crop_needs(glob, glob.get(Crop, "crop:coriandrum_sativum"))  # still nothing sourced
    assert coriander.tender is None and not coriander.known(False)


def test_borderline_band_is_plantable_and_growth_minimum_is_information():
    field = cc.GreenhouseThermal.field_conditions()
    needs = cc.CropNeeds("crop:x", plant_out_night=(4.0, 8.0), growth_min=(15.0, 15.0))
    ctx = cc.ClimateContext(cc.ClimateInputs(climatology=seasonal()), {})
    found = cc.verdict(needs, cc.StartWindow(date(2027, 1, 15), 60), ctx, None, date(2028, 1, 15), field)
    assert found.status == cc.TOO_COLD and found.reason == "night_min:4:8" and found.model == "field"
    # the earliest start is the first whose nights stay above the permissive end: borderline, said so
    assert found.earliest is not None and found.borderline == "night_min:4:8"
    at = cc.check_window(needs, cc.StartWindow(found.earliest, 60), ctx, field)
    assert at.status == cc.BORDERLINE
    later = cc.find_earliest(needs, cc.StartWindow(found.earliest, 60), ctx, field, date(2028, 1, 1))
    assert later == found.earliest
    assert found.growth_slow_days is not None and found.growth_slow_days > 0 and found.growth_days == 28
    only_growth = cc.verdict(cc.CropNeeds("crop:y", growth_min=(15.0, 15.0)), cc.StartWindow(date(2027, 1, 15), 60), ctx, None, date(2028, 1, 15), field)
    assert only_growth.status == cc.UNKNOWN and only_growth.growth_slow_days == 28  # information, no gate


def test_needed_power_is_the_smallest_that_makes_the_gates_ok():
    flat = HourlyDay((2.0,) * 24, DARK, DARK, DARK)
    clim = HourlyClimatology((flat,) * 365, (flat,) * 365, date(2016, 1, 1), date(2025, 12, 31), 7, 10.0, 10.0, 150)
    thermal = cc.GreenhouseThermal(100.0, 125.0, "envelope", cc.Heating())  # no C: hourly steady state
    ctx = cc.ClimateContext(cc.ClimateInputs(climatology=clim), {})
    needs = cc.CropNeeds("crop:x", plant_out_night=(6.0, 8.0))
    power = cc.needed_power(needs, cc.StartWindow(date(2027, 3, 1), 30), ctx, thermal)
    assert power == 750.0  # 125 W/K x (8 - 2) K
    heated = dataclasses.replace(thermal, heating=cc.Heating("set", 750.0))
    assert cc.check_window(needs, cc.StartWindow(date(2027, 3, 1), 30), ctx, heated, 750.0).status == cc.OK
    assert cc.check_window(needs, cc.StartWindow(date(2027, 3, 1), 30), ctx, heated, 740.0).status != cc.OK


# ---- the reality check: Berlin ---------------------------------------------------------------------------------------


def _first_harvest_after_planting_out(glob: Repository) -> tuple[int, int]:
    """Days from planting out to the first tomato harvest from sourced values: seed to first harvest (registry,
    112-161 days) minus the home-raising time of the Bavarian source (sown mid-March, planted mid-May: 61 days)."""
    begin = next(v for v in REGISTRY.registry_values if v.crop_id == TOMATO and v.quantity.value == "harvest_begin_day")
    raising = next(
        v for v in REGISTRY.source_values
        if v.crop_id == TOMATO and v.quantity.value == "propagation_duration" and v.minimum == 61.0
    )  # fmt: skip
    return int(begin.minimum - raising.minimum), int(begin.maximum - raising.maximum)


def test_berlin_field_tomato_goes_out_in_may_and_ripens_in_summer(berlin):
    glob = _glob()
    needs = cc.crop_needs(glob, glob.get(Crop, TOMATO))
    ctx = cc.ClimateContext(berlin, {})
    field = cc.GreenhouseThermal.field_conditions()
    shortest, longest = _first_harvest_after_planting_out(glob)
    found = cc.verdict(needs, cc.StartWindow(date(2027, 1, 15), longest), ctx, None, date(2028, 1, 15), field)
    assert found.status == cc.TOO_COLD and found.earliest is not None
    assert date(2027, 5, 10) <= found.earliest <= date(2027, 6, 5), found.earliest
    for days in (shortest, longest):
        assert (found.earliest + timedelta(days=days)).month in (7, 8)


def test_berlin_greenhouse_is_earlier_than_the_field_and_heating_earlier_still(berlin):
    glob = _glob()
    house = _owner_like()
    thermal = cc.greenhouse_thermal(house, "gh", [])
    assert thermal.c_wh_per_k is not None and 107 < thermal.h_low < 108 and 115 < thermal.h_high < 116
    ctx = cc.ClimateContext(berlin, {"gh": thermal})
    field = cc.GreenhouseThermal.field_conditions()
    start = date(2027, 1, 15)
    for crop_id in (TOMATO, CUCUMBER):
        needs = cc.crop_needs(glob, glob.get(Crop, crop_id))
        window = cc.StartWindow(start, 60)
        out = cc.verdict(needs, window, ctx, None, date(2028, 1, 15), field)
        inside = cc.verdict(needs, window, ctx, "gh", date(2028, 1, 15))
        assert inside.earliest is not None and out.earliest is not None and inside.earliest < out.earliest, crop_id
        heated_thermal = dataclasses.replace(thermal, heating=cc.Heating("set", 1500.0, power_origin="greenhouse"))
        heated = cc.verdict(needs, window, cc.ClimateContext(berlin, {"gh": heated_thermal}), "gh", date(2028, 1, 15))
        assert heated.earliest == inside.earliest  # the plan date stays the unheated one (decision 163)
        assert heated.earliest_heated is not None and heated.earliest_heated < inside.earliest, crop_id
        assert inside.needed_power_w and inside.needed_power_w % 10 == 0


def test_berlin_unheated_greenhouse_without_sun_is_not_better_than_the_field_at_night(berlin):
    """Without solar faces and without C the greenhouse is as cold at night as the field (the cold end)."""
    glob = _glob()
    needs = cc.crop_needs(glob, glob.get(Crop, TOMATO))
    dark = cc.GreenhouseThermal(107.6, 115.1, "envelope", cc.Heating())
    ctx = cc.ClimateContext(berlin, {"gh": dark})
    field = cc.GreenhouseThermal.field_conditions()
    window = cc.StartWindow(date(2027, 1, 15), 60)
    assert cc.verdict(needs, window, ctx, "gh", date(2028, 1, 15)).earliest >= cc.verdict(needs, window, ctx, None, date(2028, 1, 15), field).earliest
    assert PlantingEventKind  # imported for the reader: planting out is the default start event

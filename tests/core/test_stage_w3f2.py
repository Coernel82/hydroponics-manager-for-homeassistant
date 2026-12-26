"""Stage W3-F2: climate feasibility in the planting assistant (``core/climate_check.py``).

Adapted in stage W3-F3 to the hourly model (the daily climatology and the night steady state are gone): what stays
from W3-F2 is checked here with synthetic hourly data; the hourly model itself is in ``test_stage_w3f3.py``.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta

from custom_components.hydroponics_manager.core import climate_check as cc
from custom_components.hydroponics_manager.core.assistant import active_plan, plan_steps, proposal_fingerprint, propose_plan
from custom_components.hydroponics_manager.core.climate_model import HourlyClimatology, HourlyDay, HourlyForecast
from custom_components.hydroponics_manager.core.demo import build_demo_world, builtin_global
from custom_components.hydroponics_manager.core.model.assistant import ClimateCheckSettings
from custom_components.hydroponics_manager.core.model.heat import AuxiliaryHeater, HeatConsumer, HeatConsumerKind
from custom_components.hydroponics_manager.core.open_meteo import OpenMeteoArchive, OpenMeteoTemperature
from custom_components.hydroponics_manager.core.presets.loader import load_presets
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository

TOMATO, CUCUMBER = "crop:solanum_lycopersicum", "crop:cucumis_sativus"
DARK = (0.0,) * 24


def _day(mean: float, swing: float = 4.0) -> HourlyDay:
    """A dark day: coldest at 04 UTC, warmest at 16 UTC, ``mean`` +- ``swing``."""
    temps = tuple(round(mean - swing * math.cos(2 * math.pi * (h - 4) / 24), 3) for h in range(24))
    return HourlyDay(temps, DARK, DARK, DARK)


def seasonal(mid: float = 9.0, amp: float = 10.0, cold_offset: float = 4.0) -> HourlyClimatology:
    """A synthetic climatology: typical daily mean = mid - amp cos(2 pi (doy - 15)/365), the cold day ``cold_offset`` colder."""
    typical, cold = [], []
    for index in range(365):
        mean = mid - amp * math.cos(2 * math.pi * (index - 14) / 365)
        typical.append(_day(mean))
        cold.append(_day(mean - cold_offset))
    return HourlyClimatology(tuple(typical), tuple(cold), date(2016, 1, 1), date(2025, 12, 31), 7, 10.0, 10.0, 150)


def _inputs() -> cc.ClimateInputs:
    return cc.ClimateInputs(climatology=seasonal())


def _unheated(h=(100.0, 120.0)) -> cc.GreenhouseThermal:
    return cc.GreenhouseThermal(h[0], h[1], "envelope", cc.Heating())


def test_percentile_day_key_and_location_hash():
    assert cc.percentile([1, 2, 3, 4, 5], 50) == 3
    assert cc.percentile([0, 10], 10) == 1.0
    assert cc.day_key(date(2024, 2, 29)) == (2, 28)
    digest = cc.location_hash(52.52, 13.41)
    assert len(digest) == 12 and "52.52" not in digest  # a digest, never the coordinates
    assert cc.location_hash(52.521, 13.409) == digest  # rounded to 0.01 degrees


def test_heating_from_the_heat_system():
    repo = Repository(ENTRY_KINDS)
    zone = HeatConsumer(name="Zone", kind=HeatConsumerKind.HEATING_ZONE, target_id="gh1", target_temperature_c=12.0)
    repo.add(zone)
    assert cc.heating_for("gh1", [repo]).state == "power_missing"
    assert cc.heating_for("other", [repo]).state == "none"
    repo.add(AuxiliaryHeater(name="Fan", power_w=2000.0, consumer_ids=(zone.id,)))
    found = cc.heating_for("gh1", [repo])
    assert (found.state, found.power_w, found.power_origin, found.cap_c, found.cap_origin) == (
        "set", 2000.0, "auxiliary_heaters", 12.0, "target"
    )


def test_frost_gate_moves_a_tender_crop_to_spring_and_power_makes_it_possible():
    needs = cc.CropNeeds("crop:x", tender=True)
    ctx = cc.ClimateContext(_inputs(), {"gh": _unheated()})
    found = cc.verdict(needs, cc.StartWindow(date(2026, 11, 3), 30), ctx, "gh", date(2027, 11, 3))
    assert found.status == cc.TOO_COLD and found.reason == "frost:0"
    assert found.earliest is not None and date(2027, 2, 15) < found.earliest < date(2027, 5, 1)
    assert found.shift and found.heating == "none" and found.earliest_heated is None
    assert found.needed_power_w is not None and found.needed_power_w % 10 == 0 and found.needed_power_w > 0
    check = cc.check_window(needs, cc.StartWindow(found.earliest, 30), ctx, _unheated())
    assert check.status == cc.OK
    before = cc.check_window(needs, cc.StartWindow(found.earliest - timedelta(days=1), 30), ctx, _unheated())
    assert before.status == cc.TOO_COLD
    # with enough power the wished start works; the planner keeps the unheated date (decision 163)
    heated = cc.GreenhouseThermal(100.0, 120.0, "envelope", cc.Heating("set", 2500.0))
    with_heat = cc.verdict(needs, cc.StartWindow(date(2026, 11, 3), 30), cc.ClimateContext(_inputs(), {"gh": heated}), "gh", date(2027, 11, 3))
    assert with_heat.earliest == found.earliest and with_heat.earliest_heated == date(2026, 11, 3)


def test_unknown_without_data_or_needs():
    needs = cc.CropNeeds("crop:x", tender=True)
    none = cc.verdict(needs, cc.StartWindow(date(2027, 1, 1), 10), None, None, date(2028, 1, 1))
    assert none.status == cc.UNKNOWN and none.causes
    ctx = cc.ClimateContext(_inputs(), {"gh": _unheated()})
    empty = cc.verdict(cc.CropNeeds("crop:y"), cc.StartWindow(date(2027, 1, 1), 10), ctx, "gh", date(2028, 1, 1))
    assert empty.status == cc.UNKNOWN and "source" in empty.causes[0]
    # unknown H: unknown on a cold day (never a pretended ok), ok where the outside alone passes
    no_h = cc.ClimateContext(_inputs(), {"gh": cc.GreenhouseThermal(None, None, None, cc.Heating("set", 1000.0))})
    assert cc.verdict(needs, cc.StartWindow(date(2027, 1, 10), 10), no_h, "gh", date(2028, 1, 1)).status == cc.UNKNOWN
    assert cc.verdict(needs, cc.StartWindow(date(2027, 7, 1), 10), no_h, "gh", date(2028, 1, 1)).status == cc.OK


def test_forecast_wins_over_the_climatology():
    warm = _day(20.0)
    inputs = cc.ClimateInputs(forecast=HourlyForecast(date(2027, 1, 10), (warm,)), climatology=seasonal())
    assert inputs.outside(date(2027, 1, 10), "cold") == (warm, "forecast")
    assert inputs.outside(date(2027, 1, 11), "cold")[1] == "climatology"
    assert cc.ClimateInputs().outside(date(2027, 1, 11), "typical") == (None, None)


def test_open_meteo_daily_parsers_stay():
    daily = {"time": ["2027-01-01", "2027-01-02"], "temperature_2m_min": [-1.0, None], "temperature_2m_mean": [2.0, 3.0]}
    rows = OpenMeteoTemperature(lambda _url: {"daily": daily}).daily_min_mean(52.5, 13.4, date(2027, 1, 1), 2).value
    assert rows == ((date(2027, 1, 1), -1.0, 2.0), (date(2027, 1, 2), None, 3.0))
    assert OpenMeteoArchive.full_years(date(2026, 11, 3), 10) == (date(2016, 1, 1), date(2025, 12, 31))


def test_settings_record_over_the_defaults():
    glob = Repository(GLOBAL_KINDS)
    settings, origins, record = cc.settings_of(glob)
    assert settings == cc.CLIMATE_DEFAULTS and record is None and set(origins.values()) == {"developer default"}
    glob.add(ClimateCheckSettings(name="Climate check", years=5, cold_percentile=20.0, albedo=0.3, spin_up_days=5))
    settings, origins, _record = cc.settings_of(glob)
    assert (settings.years, settings.cold_percentile, settings.window_days, settings.albedo, settings.spin_up_days) == (5, 20.0, 7, 0.3, 5)
    assert origins["years"] == "own" and origins["window_days"] == "developer default" and origins["albedo"] == "own"


def _demo(inputs: cc.ClimateInputs | None):
    now = datetime(2026, 11, 3, 9, tzinfo=UTC)
    world = build_demo_world(builtin_global(load_presets(), load_offline_registry()), "e1", "e1_heat", now, UTC, inputs)
    return world, now


def test_demo_plan_is_gated_and_says_so():
    world, now = _demo(_inputs())
    ctx = cc.climate_context(_inputs(), {"e1": world.entry}, [world.heat])
    heating = ctx.thermal("e1").heating
    # stage W3-F3: the demo's zone has no power; the greenhouse's own 1500 W (the owner's heating mat) count
    assert (heating.state, heating.power_w, heating.power_origin) == ("set", 1500.0, "greenhouse") and "DEVImat" in heating.note
    plan = active_plan(world.glob)
    cucumber = next(i for i in plan.items if i.crop_id == CUCUMBER)
    assert cucumber.sets and cucumber.sets[0].start.date() >= date(2027, 2, 15)  # moved out of the winter frost
    proposal = propose_plan(world.glob, {"e1": world.entry}, now, UTC, climate=ctx)
    for item in proposal.value.items if proposal.value else ():
        assert item.climate is not None or not item.sets
    steps = plan_steps(world.glob, {"e1": world.entry}, plan.id, now, UTC, ctx).value
    # without climate data the steps carry nothing, the dates are unchanged
    bare = plan_steps(world.glob, {"e1": world.entry}, plan.id, now, UTC).value
    assert [s.due for s in bare] == [s.due for s in steps] and all(s.climate is None for s in bare)


def test_demo_without_network_is_unknown_and_fingerprint_ignores_power_and_growth():
    world, now = _demo(None)
    plan = active_plan(world.glob)
    ctx = cc.climate_context(cc.ClimateInputs(causes=("no outside temperatures",)), {"e1": world.entry}, [world.heat])
    world.glob.update(type(plan)(**{**{f: getattr(plan, f) for f in plan.__dataclass_fields__}, "archived": True}))
    proposal = propose_plan(world.glob, {"e1": world.entry}, now, UTC, climate=ctx).value
    assert proposal is not None and all(i.climate.status == cc.UNKNOWN for i in proposal.items if i.climate)
    item = proposal.items[0]

    def with_verdict(power: float, slow: int):
        verdict = cc.ClimateVerdict(cc.UNKNOWN, date(2026, 11, 3), None, None, None, power, "none", growth_slow_days=slow)
        return type(proposal)(**{
            **{f: getattr(proposal, f) for f in proposal.__dataclass_fields__},
            "items": (type(item)(**{**{f: getattr(item, f) for f in item.__dataclass_fields__}, "climate": verdict}), *proposal.items[1:]),
        })  # fmt: skip

    assert proposal_fingerprint(with_verdict(1230.0, 3)) == proposal_fingerprint(with_verdict(990.0, 5))


def test_planting_risks_from_the_forecast_only():
    world, now = _demo(None)
    glob, repo = world.glob, world.entry
    today = now.date()
    forecast = HourlyForecast(today, tuple(_day(-3.0) for _ in range(5)))
    ctx = cc.ClimateContext(cc.ClimateInputs(forecast=forecast), {})
    risks = cc.planting_risks(glob, repo, ctx, _unheated(), today, UTC)
    assert risks, "an active demo planting meets a forecast frost or growth stop"
    assert {r.kind for r in risks} <= {"frost", "night_min", "growth_stops", "frost_unchecked"}
    assert all(r.days >= 1 and r.inside_c < r.threshold_c for r in risks if r.kind != "frost_unchecked")
    clim_only = cc.ClimateContext(_inputs(), {})
    assert cc.planting_risks(glob, repo, clim_only, _unheated(), today, UTC) == []


def test_frost_not_checked_is_said_never_a_silent_ok():
    # lettuce/strawberry-like: hardy class or no class, no sourced frost limit -> no gate, and "frost" is not checked
    ctx = cc.ClimateContext(_inputs(), {"gh": _unheated()})
    start = cc.StartWindow(date(2027, 1, 15), 30)
    for needs in (
        cc.CropNeeds("crop:lettuce", tender=False, frost_basis="frost_sensitivity", plant_out_night=(0.0, 4.0)),
        cc.CropNeeds("crop:strawberry", tender=None, plant_out_night=(0.0, 4.0)),
    ):
        assert "frost" in needs.unchecked(False) and "frost" in needs.unchecked(True)
        assert "frost" in cc.verdict(needs, start, ctx, "gh", date(2028, 1, 1)).unchecked
    hardy = cc.CropNeeds("crop:chard", tender=False, frost_basis="plant_out_frost_rule")
    found = cc.verdict(hardy, start, ctx, "gh", date(2028, 1, 1))
    assert found.status == cc.OK and "frost" in found.unchecked  # nothing was gated, and it says so
    # a sourced frost-sensitive crop keeps its 0 degC gate and does not list frost as unchecked
    tender = cc.CropNeeds("crop:tomato", tender=True, frost_basis="frost_sensitivity")
    assert "frost" not in tender.unchecked(False)
    assert [g.code for g in cc._gates(tender, start, cc.CLIMATE_DEFAULTS)] == ["frost"]
    assert cc.verdict(tender, start, ctx, "gh", date(2028, 1, 1)).status == cc.TOO_COLD


def test_planting_risks_name_unchecked_frost_without_a_risk():
    world, now = _demo(None)
    today = now.date()
    mild = HourlyForecast(today, tuple(_day(25.0) for _ in range(5)))
    ctx = cc.ClimateContext(cc.ClimateInputs(forecast=mild), {})
    risks = cc.planting_risks(world.glob, world.entry, ctx, _unheated(), today, UTC)
    assert {r.kind for r in risks} <= {"frost_unchecked"}  # warm days: no cold risk, but frost-unknown crops are named

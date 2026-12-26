"""Stage C1: the season-shortened lit day in the lamp energy, the finance hours, the planner's dark-phase check and the demo
lamps (the mode of each day from the recorded switches); the demand of heat consumers from a meter, a profile or an estimate;
the end of the season in the climate window.

Pure: synthetic repositories, a scripted history source and the synthetic climatology of stage W3-F2.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from custom_components.hydroponics_manager.core import climate_check as cc
from custom_components.hydroponics_manager.core import reports
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces, SeriesPoint
from custom_components.hydroponics_manager.core.model.crops import Crop
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse, SeasonMode, SeasonModeChange, SeasonOverride
from custom_components.hydroponics_manager.core.model.heat import DemandSource, HeatConsumer
from custom_components.hydroponics_manager.core.model.lighting import (
    AssignmentKind,
    ControlPlan,
    ControlTargetKind,
    GrowLight,
    LightZone,
    PlanKind,
    TimeWindow,
)
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.modules.c_season_climate import SeasonClimateModule
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.season_overrides import mode_at
from custom_components.hydroponics_manager.core.season_switch import switch_season_mode
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

from test_stage_w3f2 import _inputs, _unheated

CET = timezone(timedelta(hours=1))
SWITCH = datetime(2026, 11, 16, 9, tzinfo=CET)  # the winter mode is switched on in the morning of 16 November
NOW = datetime(2026, 11, 20, 10, tzinfo=CET)


def _keys(result) -> list[str]:
    return [getattr(a, "key", "") for a in result.assumptions]


def _note(result, key: str):
    return next(a for a in result.assumptions if getattr(a, "key", "") == key)


# ---- the season mode of a moment ----------------------------------------------------------------------------------------------


def test_the_mode_of_a_moment_comes_from_the_recorded_switches():
    gh = Greenhouse(name="GH", season_mode_id="winter")
    changes = [
        SeasonModeChange(greenhouse_id=gh.id, from_mode_id=None, to_mode_id="spring", at=datetime(2026, 3, 1, tzinfo=UTC)),
        SeasonModeChange(greenhouse_id=gh.id, from_mode_id="spring", to_mode_id="winter", at=datetime(2026, 11, 1, tzinfo=UTC)),
        SeasonModeChange(greenhouse_id="other", from_mode_id=None, to_mode_id="x", at=datetime(2026, 6, 1, tzinfo=UTC)),
    ]
    at = lambda *d: mode_at(changes, gh, datetime(*d, tzinfo=UTC))  # noqa: E731
    assert at(2026, 1, 1) == mode_at(changes, gh, datetime(2026, 2, 28, tzinfo=UTC))  # before the first switch: what it left
    assert at(2026, 1, 1).mode_id is None and at(2026, 1, 1).recorded
    assert at(2026, 6, 1).mode_id == "spring" and at(2026, 6, 1).recorded  # between two switches; the other greenhouse's is ignored
    assert at(2026, 11, 1).mode_id == "winter" and at(2027, 5, 1).mode_id == "winter"  # from the latest on, the future included
    # a mode set without a recorded switch (the demo) is assumed for every moment; no mode and no switch is certain
    assert mode_at([], gh, datetime(2026, 1, 1, tzinfo=UTC)) == mode_at([], gh, datetime(2027, 1, 1, tzinfo=UTC))
    assert not mode_at([], gh, datetime(2026, 1, 1, tzinfo=UTC)).recorded
    assert mode_at([], Greenhouse(name="X"), datetime(2026, 1, 1, tzinfo=UTC)).recorded
    # a moment without a time zone cannot be placed among the switches: the current mode, not recorded
    naive = mode_at(changes, gh, datetime(2026, 6, 1))
    assert naive.mode_id == "winter" and not naive.recorded
    # the latest switch names another mode than the greenhouse holds: the current one is assumed
    assert not mode_at(changes, dataclasses.replace(gh, season_mode_id="spring"), datetime(2026, 12, 1, tzinfo=UTC)).recorded


# ---- the lamp energy and the finance hours ----------------------------------------------------------------------------------


def _world(photoperiod: float | None = 12.0, *, switched: bool = True, dark: float | None = None):
    """06:00-20:00 schedule (14 h), one lamp of 100 W without standby; a winter mode with ``photoperiod`` switched on at SWITCH."""
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    mode = glob.add(SeasonMode(name="Winter"))
    overrides = {mode.id: SeasonOverride(photoperiod_h=photoperiod)} if photoperiod is not None else {}
    gh = entry.add(Greenhouse(name="GH", season_overrides=overrides))
    zone = entry.add(LightZone(name="Z1", dark_phase_hours=dark))
    spot = entry.add(Spot(name="S1", light_zone_id=zone.id))
    slot = entry.add(Slot(spot_id=spot.id, x=1.0, y=1.0, z=0.5))
    light = entry.add(
        GrowLight(name="L", entity_id="light.x", assignment_kind=AssignmentKind.LIGHT_ZONE, assignment_id=zone.id, power_w=100.0, standby_w=0.0)
    )
    plan = entry.add(ControlPlan(
        target_kind=ControlTargetKind.LIGHT_ZONE, target_id=zone.id, kind=PlanKind.SCHEDULE,
        time_windows=(TimeWindow(start_minute=6 * 60, end_minute=20 * 60),),
    ))  # fmt: skip
    entry.update(dataclasses.replace(entry.get(LightZone, zone.id), control_plan_id=plan.id, grow_light_ids=(light.id,)))
    if switched:
        switch_season_mode(entry, gh.id, mode.id, SWITCH)
    context = ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob, timezone=CET)
    return context, entry, glob, gh, mode, zone, slot, light


def test_the_lamp_energy_counts_each_day_with_its_own_season_shortened_lamp_time():
    context, *_rest = _world()
    module = ALL_MODULES["E"](context)
    before = module.lamp_energy(date(2026, 11, 10), CET, NOW)
    lamp = before.value.lamps[0]
    # 1-15 November: no mode yet, 14 h x 100 W; from 16 November (the switch, read at local noon) 12 h; no site: lamps only
    assert lamp.on_hours_per_day == 14.0 and lamp.total_kwh_day == pytest.approx(1.4)
    assert lamp.total_kwh_month == pytest.approx(15 * 1.4 + 15 * 1.2)
    after = module.lamp_energy(date(2026, 11, 20), CET, NOW)
    assert after.value.lamps[0].on_hours_per_day == 12.0 and after.value.total_kwh_month == pytest.approx(39.0)
    keys = _keys(before)
    assert "lighting.energy_plan_same_every_day" not in keys
    days = _note(before, "lighting.energy_season_days")
    assert (days.params["days"], days.params["total"], days.params["shortened"], days.params["modes"]) == (15, 30, 15, "Winter")
    assert "lighting.energy_season_mode_of_the_day" in keys and "lighting.season_daylight_unknown" in keys
    future = _note(before, "lighting.energy_season_future_assumed")
    assert future.params["days"] == 10  # 21 to 30 November lie after today
    assert "lighting.energy_season_mode_assumed" not in keys  # every past day is known from the switches


def test_without_any_stored_photoperiod_the_schedule_is_the_same_every_day():
    context, *_rest = _world(photoperiod=None)
    result = ALL_MODULES["E"](context).lamp_energy(date(2026, 11, 10), CET, NOW)
    assert result.value.total_kwh_month == pytest.approx(30 * 1.4)
    assert "lighting.energy_plan_same_every_day" in _keys(result) and "lighting.energy_season_days" not in _keys(result)


def test_a_mode_set_without_a_recorded_switch_is_assumed_for_the_past_days():
    context, entry, _glob, gh, mode, *_rest = _world(switched=False)
    entry.update(dataclasses.replace(entry.get(Greenhouse, gh.id), season_mode_id=mode.id))  # set directly, like the demo
    result = ALL_MODULES["E"](context).lamp_energy(date(2026, 11, 10), CET, NOW)
    assert result.value.total_kwh_month == pytest.approx(30 * 1.2)
    assert _note(result, "lighting.energy_season_mode_assumed").params["days"] == 20  # 1 to 20 November
    assert _note(result, "lighting.energy_season_future_assumed").params["days"] == 10


def test_the_finance_hours_are_given_per_day():
    context, *_rest = _world()
    days = [date(2026, 11, 10), date(2026, 11, 20)]
    result = ALL_MODULES["E"](context).lamp_hours(days, CET, NOW)
    row = result.value[0]
    assert row.hourly_kwh is None and set(row.by_day) == set(days)
    assert row.by_day[date(2026, 11, 10)][19] == pytest.approx(0.1)  # 19:00-20:00 lit before the switch
    assert row.by_day[date(2026, 11, 20)][19] == 0.0 and row.by_day[date(2026, 11, 20)][17] == pytest.approx(0.1)
    # without days: the stored schedule, the same every day (as before)
    plain = ALL_MODULES["E"](context).lamp_hours()
    assert plain.value[0].by_day is None and plain.value[0].hourly_kwh[19] == pytest.approx(0.1)
    assert "lighting.energy_plan_same_every_day" in _keys(plain)


def test_the_annual_report_merges_the_season_notes_and_gives_a_mean_per_day():
    context, *_rest = _world()
    period, _start, _end = reports.report_period(2026, None, CET, NOW)
    result = reports._lamp_energy(context, period, CET, NOW)  # noqa: SLF001
    assert result.status is ResultStatus.ESTIMATED
    keys = _keys(result)
    assert keys.count("lighting.energy_season_days") == 1 and "lighting.energy_plan_same_every_day" not in keys
    days = _note(result, "lighting.energy_season_days")
    assert (days.params["days"], days.params["total"]) == (15 + 31, 365)  # 16 November to 31 December
    assert _note(result, "lighting.energy_season_future_assumed").params["days"] == 10 + 31
    lamp = result.value.lamps[0]
    assert lamp.kwh_period == pytest.approx(319 * 1.4 + 46 * 1.2) and lamp.kwh_day == pytest.approx(lamp.kwh_period / 365)


# ---- the planner's dark phase and the zone's day ------------------------------------------------------------------------------


def test_the_zone_day_and_the_planner_read_the_season_shortened_day():
    context, _entry, glob, _gh, _mode, zone, slot, _light = _world()
    lighting = ALL_MODULES["E"](context)
    before, season, _notes = lighting.zone_lit_day(zone.id, datetime(2026, 11, 10, 12, tzinfo=CET))
    assert season is None and sum(before) == 14 * 60
    after, season, _notes = lighting.zone_lit_day(zone.id, datetime(2026, 11, 20, 12, tzinfo=UTC))  # read on the clock of the schedule
    assert season is not None and season.value == 12.0 and sum(after) == 12 * 60 and after[17 * 60] and not after[18 * 60]
    crop = glob.add(Crop(name="Short day", scientific_name="Brevis dies", dark_phase_hours=12.0))
    planner = ALL_MODULES["B"](context)
    early = planner.check_planting(crop.id, slot.id, datetime(2026, 11, 10, 8, tzinfo=CET))
    assert f"dark_phase_conflict:{zone.id}" in early.value.warnings  # the stored 06-20 schedule leaves 10 h
    assert "planning.dark_phase_season_day" not in _keys(early)
    late = planner.check_planting(crop.id, slot.id, datetime(2026, 12, 1, 8, tzinfo=CET))
    assert "dark_phase_ok" in late.value.warnings  # the winter mode ends the lamps at 18:00: 12 h dark
    note = _note(late, "planning.dark_phase_season_day")
    assert note.params["day"] == "2026-12-01" and note.params["mode"] == "Winter" and note.params["photoperiod"] == 12.0


# ---- heat consumers: measurement, profile, estimate ---------------------------------------------------------------------------


class ScriptedHistory:
    """A history source answering one entity with given (offset, value) readings from the start of the period."""

    def __init__(self, rows: dict[str, list[tuple[timedelta, float]]]) -> None:
        self.rows = rows

    def read(self, entity_id: str, start: datetime, end: datetime) -> Result:
        if entity_id not in self.rows:
            return Result.valid(())
        return Result.valid(tuple(SeriesPoint(start + offset, value) for offset, value in self.rows[entity_id]))


def _heat(history: ScriptedHistory | None = None) -> tuple:
    repo = Repository(ENTRY_KINDS)
    interfaces = Interfaces(time_series_source=history) if history is not None else Interfaces()
    module = ALL_MODULES["L"](ModuleContext(repository=repo, interfaces=interfaces, global_repository=Repository(GLOBAL_KINDS), timezone=CET))
    return module, repo


def test_a_measured_demand_is_the_rise_of_the_heat_meter():
    start = datetime(2026, 11, 1, tzinfo=CET)
    history = ScriptedHistory({"sensor.house_heat": [(timedelta(0), 100.0), (timedelta(hours=12), 130.0), (timedelta(hours=20), 5.0)]})
    module, repo = _heat(history)
    house = repo.add(HeatConsumer(name="House", demand_source=DemandSource.MEASUREMENT, demand_meter_entity="sensor.house_heat"))
    result = module.heat_demand(house.id, start, start + timedelta(days=1))
    assert result.status is ResultStatus.ESTIMATED and result.value.kwh == pytest.approx(35.0)  # 30, then a reset and 5
    assert _keys(result) == ["heat.demand_from_meter", "heat.meter_reset_assumed"]
    # the model inputs are not needed and not used for a measured consumer
    assert module.heat_demand(house.id, start, start + timedelta(days=1), ua_w_per_k=5.0, outdoor_temps_c=[0.0], solar_gains_w=[0.0]).value.kwh == pytest.approx(35.0)
    late = ScriptedHistory({"sensor.house_heat": [(timedelta(hours=2), 100.0), (timedelta(hours=5), 110.0)]})
    module2, repo2 = _heat(late)
    house2 = repo2.add(HeatConsumer(name="House", demand_source=DemandSource.MEASUREMENT, demand_meter_entity="sensor.house_heat"))
    assert module2.heat_demand(house2.id, start, start + timedelta(days=1)).causes[0].key == "heat.meter_not_recorded_at_start"
    bare = repo2.add(HeatConsumer(name="Pool", demand_source=DemandSource.MEASUREMENT))
    assert module2.heat_demand(bare.id, start, start + timedelta(days=1)).causes[0].key == "heat.demand_meter_not_set"
    empty = repo2.add(HeatConsumer(name="Spa", demand_source=DemandSource.MEASUREMENT, demand_meter_entity="sensor.spa"))
    assert module2.heat_demand(empty.id, start, start + timedelta(days=1)).causes[0].key == "heat.meter_no_values"


def test_a_profile_demand_takes_the_value_of_each_month_by_the_share_of_its_days():
    module, repo = _heat()
    profile = (30.0, 28.0, 20.0, 10.0, None, None, None, None, 5.0, 12.0, 10.0, 20.0)
    house = repo.add(HeatConsumer(name="House", demand_source=DemandSource.PROFILE, demand_profile_kwh_per_day=profile))
    start = datetime(2026, 11, 30, 12, tzinfo=CET)
    result = module.heat_demand(house.id, start, start + timedelta(days=1))
    assert result.value.kwh == pytest.approx(0.5 * 10.0 + 0.5 * 20.0) and _keys(result) == ["heat.demand_from_profile"]
    # the clock of Home Assistant decides the day: 23:00 UTC on 30 November is already 1 December in CET
    utc = module.heat_demand(house.id, datetime(2026, 11, 30, 23, tzinfo=UTC), datetime(2026, 12, 1, 23, tzinfo=UTC))
    assert utc.value.kwh == pytest.approx(20.0)
    summer = module.heat_demand(house.id, datetime(2026, 7, 30, tzinfo=CET), datetime(2026, 8, 2, tzinfo=CET))
    assert summer.status is ResultStatus.UNKNOWN and summer.causes[0].params["months"] == "7, 8"  # not set: never 0
    unset = repo.add(HeatConsumer(name="Spa", demand_source=DemandSource.PROFILE))
    assert module.heat_demand(unset.id, start, start + timedelta(days=1)).causes[0].key == "heat.demand_profile_not_set"


def test_an_estimated_demand_is_the_value_per_day_times_the_days():
    module, repo = _heat()
    house = repo.add(HeatConsumer(name="House", demand_source=DemandSource.ESTIMATE, demand_estimate_kwh_per_day=5.0))
    start = datetime(2026, 11, 1, tzinfo=CET)
    result = module.heat_demand(house.id, start, start + timedelta(days=2, hours=12))
    assert result.value.kwh == pytest.approx(12.5) and _note(result, "heat.demand_from_estimate").params["days"] == pytest.approx(2.5)
    unset = repo.add(HeatConsumer(name="Spa", demand_source=DemandSource.ESTIMATE))
    assert module.heat_demand(unset.id, start, start + timedelta(days=1)).causes[0].key == "heat.demand_estimate_not_set"
    assert module.heat_demand(house.id, start, start).causes[0].key == "heat.demand_period_empty"
    # the model source is unchanged: without its inputs it stays unknown
    model = repo.add(HeatConsumer(name="Zone", demand_source=DemandSource.MODEL, target_temperature_c=18.0))
    assert module.heat_demand(model.id, start, start + timedelta(hours=1)).causes[0].key == "heat.missing_inputs"


def test_the_demand_inputs_are_validated_and_round_trip():
    with pytest.raises(ValidationFailed):
        HeatConsumer(name="X", demand_profile_kwh_per_day=(1.0,) * 13).validate()
    with pytest.raises(ValidationFailed):
        HeatConsumer(name="X", demand_profile_kwh_per_day=(1.0,) * 11 + (-1.0,)).validate()
    with pytest.raises(ValidationFailed):
        HeatConsumer(name="X", demand_estimate_kwh_per_day=-1.0).validate()
    consumer = HeatConsumer(name="X", demand_profile_kwh_per_day=(1.0, None) * 6, demand_meter_entity="sensor.m", demand_estimate_kwh_per_day=2.0)
    consumer.validate()
    assert from_dict(HeatConsumer, to_dict(consumer)) == consumer
    old = to_dict(HeatConsumer(name="Y"))
    for key in ("demand_meter_entity", "demand_profile_kwh_per_day", "demand_estimate_kwh_per_day"):
        old.pop(key)
    assert from_dict(HeatConsumer, old).demand_profile_kwh_per_day == ()  # a stored record from before the stage loads


# ---- the end of the season in the climate window -----------------------------------------------------------------------------


def test_frost_that_ends_the_harvest_early_makes_the_month_borderline_never_too_cold():
    ctx = cc.ClimateContext(_inputs(), {"gh": _unheated()})
    needs = cc.CropNeeds("crop:x", tender=True)
    today = date(2027, 5, 1)
    plain = cc.climate_windows("crop:x", needs, ctx, "gh", today, 60)
    may = plain.months[0]
    assert may.status == cc.OK and may.season_end is None
    assert [getattr(n, "key", "") for n in plain.notes] == ["climate.season_end_not_checked"]
    ended = cc.climate_windows("crop:x", needs, ctx, "gh", today, 60, days_to_end=200)
    may = ended.months[0]
    # first harvest 30 June, planned end 17 November: the synthetic cold scenario brings frost in autumn
    assert may.status == cc.BORDERLINE and may.season_end is not None and date(2027, 9, 1) < may.season_end < date(2027, 11, 17)
    assert may.harvest_days_planned == 140 and 0 < may.harvest_days < 140
    assert ended.status == cc.BORDERLINE  # today's start follows the same rule
    keys = [getattr(n, "key", "") for n in ended.notes]
    assert keys[0] == "climate.season_end_checked" and "climate.season_ends_early" in keys
    assert all(m.status != cc.TOO_COLD or p.status == cc.TOO_COLD for m, p in zip(ended.months, plain.months, strict=True))
    # a crop that frost does not gate has no season end by frost
    hardy = cc.climate_windows("crop:x", cc.CropNeeds("crop:x", tender=False), ctx, "gh", today, 60, days_to_end=200)
    assert all(m.season_end is None for m in hardy.months) and hardy.notes == ()


def test_the_planting_windows_carry_the_season_notes():
    repo, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    gh = repo.add(Greenhouse(name="GH"))
    crop = glob.add(Crop(name="X", scientific_name="X x"))
    module = SeasonClimateModule(ModuleContext(repository=repo, interfaces=Interfaces(), global_repository=glob))
    ctx = cc.ClimateContext(_inputs(), {"gh": _unheated()})
    climate = cc.climate_windows(crop.id, cc.CropNeeds(crop.id, tender=True), ctx, "gh", date(2027, 5, 1), 60, days_to_end=200)
    result = module.planting_windows(crop.id, gh.id, climate)
    keys = _keys(result)
    assert "climate.season_end_checked" in keys and "climate.season_ends_early" in keys
    assert next(w for w in result.value if w.month == 5).suitable  # borderline stays suitable

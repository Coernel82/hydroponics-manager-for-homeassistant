"""Stage Q (owner answers of 2026-11-05): pH in pH units in the nutrient compromise, the two season mode overrides (heating set
temperature, photoperiod), InfluxDB writing only on change, and the calibration default left unchanged.

Pure: synthetic ranges, repositories and a fake poster in place of InfluxDB.
"""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core import climate_check as cc
from custom_components.hydroponics_manager.core import influx_write as iw
from custom_components.hydroponics_manager.core import nutrient_compromise as nc
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.influx_write import InfluxWriteError, WritePoint, WriteStatus
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.light_control import cap_lit_day, lit_minutes, lit_windows, longest_dark_minutes, window_text
from custom_components.hydroponics_manager.core.model.assistant import NutrientCompromiseSettings
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse, SeasonMode, SeasonOverride
from custom_components.hydroponics_manager.core.model.heat import HeatConsumer, HeatConsumerKind
from custom_components.hydroponics_manager.core.model.lighting import (
    AssignmentKind,
    ControlPlan,
    ControlTargetKind,
    GrowLight,
    LightZone,
    PlanKind,
    TimeWindow,
)
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.modules.d_nutrient_tank import CALIBRATION_INTERVAL_DEFAULT_DAYS
from custom_components.hydroponics_manager.core.nutrient_compromise import (
    STATUS_COMPROMISE,
    STATUS_NOT_TOLERATED,
    STATUS_OK,
    STATUS_STRONG,
    compromise,
    group_crops,
    make_crop,
)
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.season_overrides import active_override, dark_hours_of, heating_setpoint, photoperiod
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.sky import sun_path
from custom_components.hydroponics_manager.core.sun import NoaaSunPosition
from custom_components.hydroponics_manager.core.status import ResultStatus

PACKAGE = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager"
NOW = datetime(2026, 11, 5, 10, 30, tzinfo=UTC)


def _ph(key: str, lo: float, hi: float, **more: tuple[float, float]) -> nc.CompromiseCrop:
    return make_crop(key, key, {"ph": (lo, hi), **more})


# ---- 1. pH in pH units ------------------------------------------------------------------------------------------------------


def test_the_ph_limits_are_labelled_developer_defaults_in_ph_units():
    assert (nc.PH_STRONG_UNITS, nc.PH_NOT_TOLERATED_UNITS) == (0.3, 0.6)
    assert nc.ph_settings_of(None) == (0.3, "developer default", 0.6, "developer default")
    assert (nc.STRONG_COMPROMISE_PERCENT, nc.NOT_TOLERATED_PERCENT) == (20.0, 40.0)  # owner Q4: kept


def test_ph_is_measured_in_ph_units_with_the_owner_levels():
    # the value is the midpoint of the gap between the highest lower and the lowest upper bound
    small = compromise([_ph("a", 5.5, 6.0), _ph("b", 6.4, 6.9)])  # gap 0.4: 0.2 pH units off each
    row = next(e for e in small.elements if e.element == "ph")
    assert (row.unit, row.value, row.max_ph, row.max_percent) == ("ph", pytest.approx(6.2), pytest.approx(0.2), 0.0)
    assert small.status == STATUS_COMPROMISE and small.worst_ph == pytest.approx(0.2) and small.worst_percent == 0.0
    assert {c.key: c.ph_deviation for c in small.crops} == {"a": pytest.approx(0.2), "b": pytest.approx(-0.2)}
    assert all(c.deviations == () for c in small.crops)  # pH is never among the percent deviations
    # "from 0.3": exactly 0.3 pH units off is strong (the percent limits count only above them)
    edge = compromise([_ph("a", 5.5, 6.0), _ph("b", 6.6, 7.0)])
    assert edge.worst_ph == pytest.approx(0.3) and edge.status == STATUS_STRONG and edge.intolerances == ()
    assert any(n.key == "nutrient_compromise.status_strong_ph" for n in edge.notes)
    # "from 0.6": not tolerated, a warning with the pH units, basis developer default
    bad = compromise([_ph("a", 5.0, 5.5), _ph("b", 6.7, 7.0)])
    assert bad.worst_ph == pytest.approx(0.6) and bad.status == STATUS_NOT_TOLERATED
    assert {(i.key, i.basis, i.percent) for i in bad.intolerances} == {("a", "developer default", 0.0), ("b", "developer default", 0.0)}
    assert all(i.ph == pytest.approx(0.6) for i in bad.intolerances)
    notes = nc.intolerance_notes(bad.intolerances, "Main")
    assert {n.key for n in notes} == {"nutrient_compromise.not_tolerated_ph"} and "pH units" in str(notes[0])
    # overlapping pH ranges: no deviation
    assert compromise([_ph("a", 5.5, 6.5), _ph("b", 6.0, 7.0)]).status == STATUS_OK


def test_percent_limits_still_count_only_above_them():
    exactly = compromise([make_crop("a", "a", {"nutrient_n": (100.0, 100.0)}), make_crop("b", "b", {"nutrient_n": (150.0, 150.0)})])
    assert exactly.worst_percent == pytest.approx(20.0) and exactly.status == STATUS_COMPROMISE


def test_own_ph_limits_change_the_levels_and_are_labelled_own():
    pair = [_ph("a", 5.5, 6.0), _ph("b", 6.6, 7.0)]  # 0.3 pH units off
    assert compromise(pair, ph_strong=0.4, ph_not_tolerated=0.8).status == STATUS_COMPROMISE
    assert compromise(pair, ph_strong=0.1, ph_not_tolerated=0.25).status == STATUS_NOT_TOLERATED
    glob = Repository(GLOBAL_KINDS)
    glob.add(NutrientCompromiseSettings(name="Nutrient compromise", ph_strong_units=0.4))
    assert nc.ph_settings_of(glob) == (0.4, "own", 0.6, "developer default")
    assert nc.ph_limits_of(glob) == (0.4, 0.6)
    with pytest.raises(ValidationFailed):
        NutrientCompromiseSettings(name="x", ph_not_tolerated_units=0.0).validate()


def test_a_registry_ph_limit_still_decides_first():
    tender = make_crop("a", "a", {"ph": (5.5, 6.0)}, 1, {"ph": (None, 6.2)})
    result = compromise([tender, _ph("b", 6.5, 7.0)])  # value 6.25: 0.25 pH units off (a compromise) but above 6.2
    assert result.status == STATUS_NOT_TOLERATED
    (hit,) = result.intolerances
    assert (hit.key, hit.basis, hit.ph) == ("a", "registry", pytest.approx(0.25))


def test_ph_and_percent_are_compared_as_a_share_of_their_strong_limit():
    mixed = compromise([
        make_crop("a", "a", {"ph": (5.5, 6.0), "nutrient_n": (100.0, 100.0)}),
        make_crop("b", "b", {"ph": (6.3, 6.8), "nutrient_n": (110.0, 110.0)}),
    ])  # fmt: skip
    # pH 0.15 of 0.3 = 0.5 of the limit; N about 4.8 % of 20 % = 0.24 of the limit
    assert mixed.severity == pytest.approx(0.5) and mixed.status == STATUS_COMPROMISE


def test_the_grouping_keeps_crops_apart_that_miss_each_others_ph():
    crops = [_ph("a", 5.5, 6.0), _ph("b", 5.6, 6.1), _ph("c", 6.8, 7.2), _ph("d", 6.9, 7.3)]
    grouping = group_crops(crops, 2)
    assert grouping.status == STATUS_OK and sorted(sorted(g.keys) for g in grouping.groups) == [["a", "b"], ["c", "d"]]
    one = group_crops(crops, 1)
    # one tank: 6.45 lies 0.45 pH units outside a and d (strong, below 0.6)
    assert one.status == STATUS_STRONG and one.not_enough_tanks and one.worst_ph == pytest.approx(0.45) and one.worst_percent == 0.0
    assert any(n.key == "nutrient_compromise.ph_deviation" for n in one.notes)


def test_the_planting_warning_carries_the_ph_part_the_panel_reads():
    panel = (PACKAGE / "www" / "hydroponics-panel.js").read_text(encoding="utf-8")
    assert "(?::ph([^:]+))?$" in panel and 'bad[3] === "ph"' in panel
    source = (PACKAGE / "core" / "modules" / "b_planting_planning.py").read_text(encoding="utf-8")
    assert 'ph_part = f":ph{after.worst_ph:.2f}"' in source


# ---- 2. season mode overrides -----------------------------------------------------------------------------------------------


def _greenhouse(mode_id: str | None, **override: float) -> Greenhouse:
    overrides = {"mode:winter": SeasonOverride(**override)} if override else {}
    return Greenhouse(name="GH", season_mode_id=mode_id, season_overrides=overrides)


def test_no_override_without_an_active_mode_or_a_stored_value():
    assert active_override(None, "photoperiod_h") is None
    assert heating_setpoint(_greenhouse(None, heating_set_temperature_c=8.0)) is None  # the mode is not active
    assert heating_setpoint(_greenhouse("mode:summer", heating_set_temperature_c=8.0)) is None  # another mode is active
    assert photoperiod(_greenhouse("mode:winter", heating_set_temperature_c=8.0)) is None  # None = no override
    found = heating_setpoint(_greenhouse("mode:winter", heating_set_temperature_c=8.0))
    assert (found.value, found.mode_id) == (8.0, "mode:winter")
    assert dark_hours_of(16.0) == 8.0 and dark_hours_of(24.0) == 0.0


def test_the_overrides_are_stored_and_validated():
    gh = _greenhouse("mode:winter", heating_set_temperature_c=5.0, photoperiod_h=10.0)
    back = from_dict(Greenhouse, to_dict(gh))
    assert back.season_overrides == {"mode:winter": SeasonOverride(heating_set_temperature_c=5.0, photoperiod_h=10.0)}
    old = to_dict(Greenhouse(name="GH"))
    del old["season_overrides"]  # a store from before stage Q
    assert from_dict(Greenhouse, old).season_overrides == {}
    with pytest.raises(ValidationFailed):
        _greenhouse("mode:winter", photoperiod_h=25.0).validate()


def test_the_heating_set_temperature_of_the_active_mode_is_used_and_named():
    repo = Repository(ENTRY_KINDS)
    repo.add(HeatConsumer(name="Zone", kind=HeatConsumerKind.HEATING_ZONE, target_id="gh1", target_temperature_c=12.0, power_limit_w=1000.0))
    plain = cc.heating_for("gh1", [repo], _greenhouse(None))
    assert (plain.cap_c, plain.cap_origin) == (12.0, "target")
    winter = cc.heating_for("gh1", [repo], _greenhouse("mode:winter", heating_set_temperature_c=5.0))
    assert (winter.state, winter.cap_c, winter.cap_origin, winter.cap_mode_id) == ("set", 5.0, "season_mode", "mode:winter")
    only_light = cc.heating_for("gh1", [repo], _greenhouse("mode:winter", photoperiod_h=10.0))
    assert only_light.cap_c == 12.0 and only_light.cap_origin == "target"
    # no heating at all: nothing to set
    assert cc.heating_for("other", [repo], _greenhouse("mode:winter", heating_set_temperature_c=5.0)).cap_c is None


def test_the_heat_demand_uses_the_season_set_temperature_and_says_so():
    repo = Repository(ENTRY_KINDS)
    module = ALL_MODULES["L"](ModuleContext(repository=repo, interfaces=Interfaces(), global_repository=Repository(GLOBAL_KINDS)))
    consumer = repo.add(HeatConsumer(target_temperature_c=20.0))
    t0, t1 = NOW, NOW + timedelta(hours=1)
    normal = module.heat_demand(consumer.id, t0, t1, ua_w_per_k=10.0, outdoor_temps_c=[0.0], solar_gains_w=[0.0])
    season = module.heat_demand(
        consumer.id, t0, t1, ua_w_per_k=10.0, outdoor_temps_c=[0.0], solar_gains_w=[0.0], season_setpoint_c=10.0, season_mode="Winter"
    )  # fmt: skip
    assert normal.value.kwh == pytest.approx(0.2) and season.value.kwh == pytest.approx(0.1)
    assert season.assumptions[0].key == "heat.setpoint_from_season_mode" and "Winter" in str(season.assumptions[0])
    assert all(getattr(a, "key", "") != "heat.setpoint_from_season_mode" for a in normal.assumptions)
    # a season set temperature also fills a missing target temperature (it is the value in force)
    bare = repo.add(HeatConsumer())
    assert module.heat_demand(bare.id, t0, t1, ua_w_per_k=10.0, outdoor_temps_c=[0.0], solar_gains_w=[0.0], season_setpoint_c=10.0).value is not None


def _lit_world(windows: list[tuple[int, int]], zone_dark: float | None, site: tuple[float, float, float] | None = None, **greenhouse):
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    mode = glob.add(SeasonMode(name="Winter"))
    gh = entry.add(Greenhouse(name="GH", **greenhouse))
    zone = entry.add(LightZone(name="Z1", dark_phase_hours=zone_dark))
    spot = entry.add(Spot(name="S1", light_zone_id=zone.id))
    entry.add(Slot(spot_id=spot.id, x=1.0, y=1.0, z=1.0))
    light = entry.add(GrowLight(name="L", entity_id="light.x", assignment_kind=AssignmentKind.LIGHT_ZONE, assignment_id=zone.id))
    zone.grow_light_ids = (light.id,)
    plan = entry.add(
        ControlPlan(
            target_kind=ControlTargetKind.LIGHT_ZONE, target_id=zone.id, kind=PlanKind.SCHEDULE,
            time_windows=tuple(TimeWindow(start_minute=a, end_minute=b) for a, b in windows),
        )
    )  # fmt: skip
    zone.control_plan_id = plan.id
    module = ALL_MODULES["E"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob, site=site))
    return module, entry, gh, mode, light


def _season(entry, gh, mode, hours: float | None) -> None:
    current = entry.get(Greenhouse, gh.id)
    entry.update(dataclasses.replace(current, season_mode_id=mode.id, season_overrides={mode.id: SeasonOverride(photoperiod_h=hours)}))


def _keys(result) -> list[str]:
    return [getattr(a, "key", "") for a in result.assumptions]


def _span(a: int, b: int) -> list[bool]:
    return lit_minutes([(a, b)])


def _either(a: list[bool], b: list[bool]) -> list[bool]:
    return [x or y for x, y in zip(a, b, strict=True)]


def test_the_lit_day_is_capped_by_keeping_the_start_and_switching_off_earlier():
    h = 60
    sun = _span(8 * h, 16 * h + 30)  # 08:00 - 16:30
    cut = cap_lit_day(_span(6 * h, 20 * h), sun, 12 * h)  # 14 h lit day, 12 h allowed
    assert cut.changed and cut.lit == _span(6 * h, 18 * h) and cut.start_moved_to is None and cut.daylight_minutes == 8 * h + 30
    # the lit day is daylight OR lamps (not a sum): lamps during daylight do not lengthen it, so 14 h allowed changes nothing
    assert not cap_lit_day(_span(6 * h, 20 * h), sun, 14 * h).changed
    # a schedule already within the photoperiod stays as it is: a maximum, never lengthened
    short = cap_lit_day(_span(6 * h, 14 * h), sun, 12 * h)
    assert not short.changed and short.lit == _span(6 * h, 14 * h)
    # lamps long before sunrise: switching off earlier cannot end a day that the daylight ends, so the start moves later
    early = cap_lit_day(_span(5 * h, 21 * h), sun, 10 * h)
    assert early.lit == _span(6 * h + 30, 16 * h + 30) and early.start_moved_to == 6 * h + 30
    # daylight alone longer than the photoperiod: the lamps stay off that day
    summer = cap_lit_day(_span(6 * h, 22 * h), _span(5 * h, 21 * h + 30), 12 * h)
    assert summer.daylight_too_long and not any(summer.lit) and summer.changed
    # a night break would split the dark phase: it is taken away, the dark phase stays one run of at least 24 - P
    night_break = cap_lit_day(_span(2 * h, 4 * h), sun, 12 * h)
    assert night_break.changed and not any(night_break.lit) and longest_dark_minutes(_either(night_break.lit, sun)) >= 12 * h
    # no daylight known: only the lamps count; over midnight too; 24 h allows anything
    assert cap_lit_day(_span(22 * h, 14 * h), None, 12 * h).lit == _span(22 * h, 10 * h)
    assert cap_lit_day(_span(6 * h, 22 * h), None, 12 * h).daylight_minutes is None
    assert not cap_lit_day(_span(6 * h, 22 * h), sun, 24 * h).changed
    assert lit_windows(_span(22 * h, 6 * h)) == [(22 * h, 6 * h)] and window_text(22 * h, 6 * h) == "22:00-06:00"


def test_the_season_photoperiod_shortens_the_light_plan_instead_of_blocking_it():
    module, entry, gh, mode, light = _lit_world([(360, 1200)], zone_dark=8.0)  # 14 h light, 10 h dark, no site
    noon, evening = datetime(2026, 11, 5, 12, tzinfo=UTC), datetime(2026, 11, 5, 19, tzinfo=UTC)
    plain = module.evaluate_plan(light.id, noon)
    assert plain.status is ResultStatus.VALID and plain.value.windows == ("06:00-20:00",) and not plain.value.season_shortened
    _season(entry, gh, mode, 12.0)  # 12 h of light: the lamps switch off at 18:00 instead of 20:00
    result = module.evaluate_plan(light.id, noon)
    assert result.status is ResultStatus.ESTIMATED and result.value.on
    assert result.value.windows == ("06:00-18:00",) and result.value.season_shortened
    assert _keys(result) == [
        "lighting.photoperiod_from_season_mode", "lighting.season_daylight_unknown", "lighting.on_time_shortened_by_season_mode",
    ]
    shortened = result.assumptions[2]
    assert shortened.params["windows"] == "06:00-18:00" and "Winter" in str(shortened) and "12 h" in str(shortened)
    late = module.evaluate_plan(light.id, evening)
    assert late.status is ResultStatus.ESTIMATED and late.value.on is False
    # the light control reads the shortened day: the next boundary and the end of the on-period
    reading, _ = module.plan_reading(light.id, noon)
    assert reading.allows_control and reading.next_change == datetime(2026, 11, 5, 18, tzinfo=UTC)
    assert reading.until_off_minutes == pytest.approx(360.0)
    # the stored schedule is not modified; clearing the override brings it back
    assert next(p for p in entry.list(ControlPlan)).time_windows == (TimeWindow(start_minute=360, end_minute=1200),)
    entry.update(dataclasses.replace(entry.get(Greenhouse, gh.id), season_mode_id=None))
    back = module.evaluate_plan(light.id, evening)
    assert back.status is ResultStatus.VALID and back.value.on
    # a photoperiod the schedule already keeps changes nothing (a maximum, never lengthened)
    _season(entry, gh, mode, 16.0)
    fits = module.evaluate_plan(light.id, evening)
    assert fits.status is ResultStatus.ESTIMATED and fits.value.on and not fits.value.season_shortened
    assert _keys(fits) == ["lighting.photoperiod_from_season_mode", "lighting.season_daylight_unknown"]


def test_a_season_photoperiod_replaces_the_zone_s_dark_phase_without_a_warning():
    module, entry, gh, mode, light = _lit_world([(360, 1200)], zone_dark=12.0)  # the zone wants 12 h dark, the plan leaves 10 h
    noon = datetime(2026, 11, 5, 12, tzinfo=UTC)
    assert module.evaluate_plan(light.id, noon).status is ResultStatus.CONTRADICTORY  # the zone's own rule, unchanged
    _season(entry, gh, mode, 18.0)  # the mode allows 18 h: the zone's 12 h dark phase does not apply while it is active
    result = module.evaluate_plan(light.id, noon)
    assert result.status is ResultStatus.ESTIMATED and result.value.windows == ("06:00-20:00",)
    _season(entry, gh, mode, 10.0)  # less light than the schedule: shortened, never contradictory
    short = module.evaluate_plan(light.id, noon)
    assert short.status is ResultStatus.ESTIMATED and short.value.windows == ("06:00-16:00",)


def _sun_minutes(day: date, lat: float, lon: float, tz) -> tuple[int, int]:
    path = sun_path(NoaaSunPosition(), day, lat, lon, 0.0, tz).value

    def minute(moment: datetime) -> int:
        local = moment.astimezone(tz)
        return local.hour * 60 + local.minute + round(local.second / 60)

    return minute(path.sunrise), minute(path.sunset)


def test_the_daylight_at_the_site_counts_towards_the_photoperiod():
    cet = timezone(timedelta(hours=1))
    lat, lon = 52.52, 13.40  # Berlin
    module, entry, gh, mode, light = _lit_world([(360, 1200)], zone_dark=None, latitude=lat, longitude=lon)
    winter = datetime(2026, 12, 21, 12, tzinfo=cet)
    rise, sunset = _sun_minutes(winter.date(), lat, lon, cet)
    _season(entry, gh, mode, 12.0)
    result = module.evaluate_plan(light.id, winter)
    # 06:00 start kept; the winter daylight ends long before 18:00, so the lamps switch off at 18:00
    assert result.value.windows == ("06:00-18:00",) and result.status is ResultStatus.ESTIMATED
    assert _keys(result) == [
        "lighting.photoperiod_from_season_mode", "lighting.season_daylight_from_sun", "lighting.on_time_shortened_by_season_mode",
    ]
    assert result.assumptions[1].params["sunrise"] == f"{rise // 60:02d}:{rise % 60:02d}"
    # 9 h: a day from 06:00 would end before sunset, so the window ends with the daylight and the lamps start later
    _season(entry, gh, mode, 9.0)
    early = module.evaluate_plan(light.id, winter)
    assert early.value.windows == (window_text(sunset - 9 * 60, sunset),) and "lighting.season_lamps_start_later" in _keys(early)
    # summer: daylight alone is longer than 12 h, the lamps stay off all day; nothing is blocked
    _season(entry, gh, mode, 12.0)
    june = datetime(2026, 6, 21, 6, 30, tzinfo=cet)
    summer = module.evaluate_plan(light.id, june)
    assert summer.status is ResultStatus.ESTIMATED and summer.value.on is False and summer.value.windows == ()
    assert "lighting.daylight_exceeds_season_photoperiod" in _keys(summer)
    reading, _ = module.plan_reading(light.id, june)
    assert reading.allows_control and reading.on is False and reading.next_change is None


def test_the_home_assistant_location_is_the_site_when_the_greenhouse_has_none():
    module, entry, gh, mode, light = _lit_world([(360, 1200)], zone_dark=None, site=(52.52, 13.40, 34.0))
    _season(entry, gh, mode, 12.0)
    summer = module.evaluate_plan(light.id, datetime(2026, 6, 21, 12, tzinfo=timezone(timedelta(hours=2))))
    assert summer.value.on is False and "lighting.daylight_exceeds_season_photoperiod" in _keys(summer)
    assert "lighting.season_daylight_unknown" not in _keys(summer)


# ---- 3. InfluxDB: only changes -----------------------------------------------------------------------------------------------


class FakePoster:
    """Stands in for InfluxDB's ``/api/v2/write``: records every body; answers with the queued errors."""

    def __init__(self, *errors: str | None) -> None:
        self.bodies: list[str] = []
        self._errors = list(errors)

    async def __call__(self, body: str) -> None:
        self.bodies.append(body)
        error = self._errors.pop(0) if self._errors else None
        if error:
            raise InfluxWriteError(error, "HTTP 500")


def _day(day: int, value: float) -> WritePoint:
    return WritePoint("hydroponics_climate_forecast", {"entry_id": "abc", "bound": "optimistic"}, {"inside_min_c": value}, datetime(2026, 11, day, tzinfo=UTC))


def _write(poster: FakePoster, points: list[WritePoint], status: WriteStatus, written: iw.Written, when: datetime) -> str:
    return asyncio.run(iw.write_points(poster, points, status, when, written=written))


def test_only_changed_values_are_sent_and_nothing_changed_sends_no_request():
    poster, status, written = FakePoster(), WriteStatus(), {}
    assert _write(poster, [_day(5, 3.0), _day(6, 4.0)], status, written, NOW) == "written"
    assert len(poster.bodies) == 1 and poster.bodies[0].count("\n") == 1 and len(written) == 2
    hour = NOW + timedelta(hours=1)
    assert _write(poster, [_day(5, 3.0), _day(6, 4.0)], status, written, hour) == "unchanged"
    assert len(poster.bodies) == 1 and status.unchanged == 1 and status.last_skipped == "unchanged" and status.last_points == 0
    assert not status.due(hour + timedelta(minutes=15))  # the hourly gate still holds: no recomputing every tick
    later = NOW + timedelta(hours=2)
    assert _write(poster, [_day(5, 3.0), _day(6, 4.5), _day(7, 5.0)], status, written, later) == "written"
    assert poster.bodies[-1].count("\n") == 1 and "inside_min_c=4.5" in poster.bodies[-1] and "inside_min_c=3.0" not in poster.bodies[-1]
    assert status.last_unchanged_points == 1


def test_a_failed_write_remembers_nothing_so_the_next_hour_tries_again():
    poster, status, written = FakePoster("write_failed"), WriteStatus(), {}
    assert _write(poster, [_day(5, 3.0)], status, written, NOW) == "failed" and written == {}
    assert _write(poster, [_day(5, 3.0)], status, written, NOW + timedelta(hours=1)) == "written" and len(poster.bodies) == 2


def test_the_remembered_fingerprints_survive_a_restart_and_hold_no_value():
    poster, written = FakePoster(), {}
    _write(poster, [_day(5, 3.25)], WriteStatus(), written, NOW)
    stored = iw.written_document(written)
    text = repr(stored)
    assert "3.25" not in text and "climate" not in text and "abc" not in text  # hashes and times only
    again = iw.written_from(stored)
    assert again == written
    assert _write(poster, [_day(5, 3.25)], WriteStatus(), again, NOW + timedelta(hours=1)) == "unchanged" and len(poster.bodies) == 1
    assert iw.written_from(None) == {} and iw.written_from({"written": {"k": ["x", "y"], 3: ["a", 1]}}) == {}


def test_the_same_value_at_another_time_is_another_series():
    poster, written = FakePoster(), {}
    _write(poster, [_day(5, 3.0)], WriteStatus(), written, NOW)
    assert _write(poster, [_day(6, 3.0)], WriteStatus(), written, NOW + timedelta(hours=1)) == "written"


def test_a_point_stamped_at_its_hour_is_compared_without_its_time():
    poster, written = FakePoster(), {}
    first = iw.sufficiency_point("entry", 2026, 40.0, 5.0, NOW)
    assert first.stamped_now
    _write(poster, [first], WriteStatus(), written, NOW)
    hour = NOW + timedelta(hours=1)
    assert _write(poster, [iw.sufficiency_point("entry", 2026, 40.0, 5.0, hour)], WriteStatus(), written, hour) == "unchanged"
    two = hour + timedelta(hours=1)
    assert _write(poster, [iw.sufficiency_point("entry", 2026, 41.0, 5.0, two)], WriteStatus(), written, two) == "written"


def test_old_fingerprints_are_dropped():
    written: iw.Written = {}
    iw.remember(written, [_day(5, 3.0)], NOW)
    assert len(written) == 1
    iw.remember(written, [], datetime(2026, 11, 5, tzinfo=UTC) + iw.FINGERPRINT_KEEP + timedelta(seconds=1))
    assert written == {}


def test_the_ha_writer_keeps_the_map_in_its_own_store_and_never_the_token():
    source = (PACKAGE / "ha" / "influx_write.py").read_text(encoding="utf-8")
    assert "written_document(self.written)" in source and 'f"{STORE_KEY_ENTRY_PREFIX}{entry_id}.influx_written"' in source
    setup = (PACKAGE / "__init__.py").read_text(encoding="utf-8")
    assert "store=create_written_store(hass, entry.entry_id)" in setup
    assert "await create_written_store(hass, entry.entry_id).async_remove()" in setup


# ---- 4. calibration interval ----------------------------------------------------------------------------------------------------


def test_the_calibration_default_stays_30_days_with_the_milwaukee_support_named():
    assert CALIBRATION_INTERVAL_DEFAULT_DAYS == 30.0
    source = (PACKAGE / "core" / "modules" / "d_nutrient_tank.py").read_text(encoding="utf-8")
    assert "MW100" in source and "at least once a month" in source

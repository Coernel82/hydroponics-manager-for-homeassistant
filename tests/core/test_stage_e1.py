"""Stage E1: EMHASS for the grow lights - the load a zone offers, the plan read back, the follow mode, the prompt.

Everything here is pure. The fixture ``LIVE_SHAPE`` copies the shape of a real EMHASS v0.18.2 plan sensor (string values, the key
is the sensor's object id) with generic entity ids; nothing of an owner's installation is used.
"""

from __future__ import annotations

import dataclasses
import math
import re
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core import emhass
from custom_components.hydroponics_manager.core.emhass import (
    EntitySnapshot,
    PromptZone,
    build_prompt,
    day_window,
    follow_plan,
    lights_prompt_sections,
    offered_hours,
    on_hours,
    parse_plan,
    plan_entity_suggestion,
)
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces, IrradiancePoint, SeriesPoint
from custom_components.hydroponics_manager.core.light_control import (
    ApprovalGrant,
    EntityReading,
    Environment,
    FollowPlan,
    LightInput,
    PlanReading,
    ZonePlanting,
    decide_light,
    lit_day_window,
    lit_minutes,
)
from custom_components.hydroponics_manager.core.model.circuit import MeasuredQuantity
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.model.greenhouse import FaceGlazing, Greenhouse
from custom_components.hydroponics_manager.core.model.lighting import (
    AssignmentKind,
    ControlPlan,
    ControlTargetKind,
    EmhassLoad,
    GrowLight,
    LightZone,
    PlanKind,
    TimeWindow,
)
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.status import Result
from custom_components.hydroponics_manager.core.texts import CATALOGUE

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "custom_components" / "hydroponics_manager"
CET = timezone(timedelta(hours=1))


def _live_shape(start: datetime, values: list[float], object_id: str = "p_deferrable3", step_min: int = 15) -> dict:
    """The attributes of an EMHASS plan sensor as v0.18.2 publishes them (values as strings, key = the object id)."""
    rows = [
        {"date": (start + timedelta(minutes=step_min * i)).isoformat(), object_id: f"{v:.2f}"} for i, v in enumerate(values)
    ]
    return {
        "device_class": "power", "unit_of_measurement": "W", "friendly_name": "Deferrable Load 3", "state_class": "measurement",
        "deferrables_schedule": rows,
    }  # fmt: skip


START = datetime(2026, 11, 5, 17, 15, tzinfo=CET)
LIVE_SHAPE = _live_shape(START, [128.85, 0.0, 0.0, 128.85, 128.85, 0.0])


# -- the plan sensor -------------------------------------------------------------------------------------------------------


def test_the_live_shape_is_parsed_with_string_values_and_the_object_id_as_key():
    steps, problem = parse_plan(LIVE_SHAPE, "p_deferrable3")
    assert problem is None
    assert len(steps) == 6
    assert steps[0].start == START and steps[0].end == START + timedelta(minutes=15) and steps[0].power_w == pytest.approx(128.85)
    assert steps[-1].end - steps[-1].start == timedelta(minutes=15)  # the last step is as long as the one before


def test_a_renamed_sensor_uses_the_only_value_key_and_a_missing_schedule_is_named():
    steps, _ = parse_plan(_live_shape(START, [1.0, 0.0], object_id="my_lamp_plan"), "lamps")
    assert steps is not None and steps[0].power_w == 1.0
    assert parse_plan({}, "p_deferrable3")[1].key == "emhass.plan_no_schedule"
    assert parse_plan(_live_shape(START, [1.0]), "p_deferrable3")[1].key == "emhass.plan_too_short"
    bad = {"deferrables_schedule": [{"date": "x", "p_deferrable3": "1"}, {"date": START.isoformat(), "p_deferrable3": "1"}]}
    assert parse_plan(bad, "p_deferrable3")[1].key == "emhass.plan_row_unreadable"
    naive = {"deferrables_schedule": [{"date": "2026-11-05T17:15:00", "p_deferrable3": "1"}] * 2}
    assert parse_plan(naive, "p_deferrable3")[1].key == "emhass.plan_row_unreadable"


def _plan(attributes=None, *, state="128.85", updated=START) -> EntitySnapshot:
    return EntitySnapshot("sensor.p_deferrable3", state, LIVE_SHAPE if attributes is None else attributes, updated)


def test_a_fresh_plan_is_followed_with_the_power_of_the_step_that_contains_now():
    now = START + timedelta(minutes=20)
    found = follow_plan(now, _plan(), EntitySnapshot("sensor.optim_status", "Optimal"))
    assert found.fresh and found.power_w == 0.0
    assert found.next_change == START + timedelta(minutes=45)
    assert found.note.key == "emhass.plan_followed"
    assert follow_plan(START, _plan(), EntitySnapshot("sensor.optim_status", "Optimal (Relaxed)")).power_w == pytest.approx(128.85)


@pytest.mark.parametrize(
    ("kwargs", "now", "key"),
    [
        ({"plan": None}, START, "emhass.plan_not_assigned"),
        ({"plan": EntitySnapshot("sensor.p_deferrable3", None)}, START, "emhass.plan_entity_unavailable"),
        ({"plan": EntitySnapshot("sensor.p_deferrable3", "unavailable")}, START, "emhass.plan_entity_unavailable"),
        ({}, START + emhass.PLAN_MAX_AGE + timedelta(minutes=1), "emhass.plan_too_old"),
        ({"status": EntitySnapshot("sensor.optim_status", "Infeasible")}, START, "emhass.status_not_optimal"),
        ({"status": EntitySnapshot("sensor.optim_status", None)}, START, "emhass.status_not_optimal"),
        ({"plan": EntitySnapshot("sensor.p_deferrable3", "0", {})}, START, "emhass.plan_unreadable"),
        ({}, START - timedelta(minutes=1), "emhass.plan_does_not_cover_now"),
        ({"offer_known": False}, START, "emhass.offer_unknown"),
    ],
)
def test_a_stale_plan_is_never_followed(kwargs, now, key):
    args = {"plan": _plan(), "status": None, "offer_known": True, **kwargs}
    found = follow_plan(now, args["plan"], args["status"], offer_known=args["offer_known"])
    assert not found.fresh and found.power_w is None
    assert found.note.key == key


def test_the_plan_age_uses_the_developer_default_and_it_is_listed():
    assert any(row["key"] == "emhass_plan_max_age" and row["source"] == "developer default" for row in emhass.parameter_rows())
    assert plan_entity_suggestion(7) == "sensor.p_deferrable7"


# -- the follow mode in the light control ----------------------------------------------------------------------------------


def _env() -> Environment:
    return Environment(
        now=START, release_on=True, demo_world=False, simulation_mode=False, module_enabled=True,
        approvals=(ApprovalGrant("z1", "crop:lettuce", None),), zone_plantings={"z1": (ZonePlanting("p1", "crop:lettuce", None),)},
    )  # fmt: skip


def _light(*, on=True, in_window=True, follow=None, current="off", **kw) -> LightInput:
    base = dict(
        light_id="g1", name="Lamp", entity_id="switch.lamp", zone_id="z1", dimmable=False,
        plan=PlanReading(allows_control=True, on=on, dim_percent=100.0 if on else 0.0, in_window=in_window, on_dim_percent=100.0),
        main=EntityReading("switch.lamp", current), emhass=follow,
    )  # fmt: skip
    base.update(kw)
    return LightInput(**base)


def _fresh(power: float) -> FollowPlan:
    return FollowPlan(True, emhass.follow_plan(START, _plan()).note, power)


def test_follow_mode_switches_on_in_a_planned_step_inside_the_window_even_where_the_schedule_is_off():
    decision = decide_light(_env(), _light(on=False, follow=_fresh(120.0)))
    assert decision.desired_on is True
    assert [(a.service, a.reason.key) for a in decision.actions] == [("turn_on", "light_control.reason_emhass_on")]
    assert decision.emhass.key == "emhass.plan_followed"


def test_follow_mode_switches_off_where_the_plan_has_no_power():
    decision = decide_light(_env(), _light(on=True, current="on", follow=_fresh(0.0)))
    assert decision.desired_on is False
    assert [(a.service, a.reason.key) for a in decision.actions] == [("turn_off", "light_control.reason_emhass_off")]


def test_plant_protection_first_the_plan_never_switches_on_outside_the_window():
    decision = decide_light(_env(), _light(on=False, in_window=False, follow=_fresh(500.0)))
    assert decision.desired_on is False and not decision.actions
    assert decision.emhass.key == "light_control.emhass_outside_window"


def test_a_stale_plan_leaves_the_stored_schedule_with_a_note():
    stale = FollowPlan(False, emhass.follow_plan(START, None).note)
    decision = decide_light(_env(), _light(on=True, follow=stale))
    assert decision.desired_on is True
    assert decision.actions[0].reason.key == "light_control.reason_plan_on"
    assert decision.emhass.key == "light_control.emhass_schedule_applies"
    assert decision.emhass.params["cause"].key == "emhass.plan_not_assigned"


def test_the_blocks_still_come_before_the_plan_release_and_lock():
    env = _env()
    blocked = decide_light(dataclasses.replace(env, release_on=False), _light(on=False, follow=_fresh(100.0)))
    assert "release_off" in blocked.block_codes and not blocked.actions
    locked = decide_light(dataclasses.replace(env, locks=(EntityReading("switch.lock", "on"),)), _light(on=False, follow=_fresh(100.0)))
    assert "maintenance_lock" in locked.block_codes and not locked.actions


def test_follow_mode_off_changes_nothing_and_a_dimmable_light_without_level_falls_back():
    assert decide_light(_env(), _light(on=True)).emhass is None
    dim = _light(on=False, dimmable=True, entity_id="light.lamp", main=EntityReading("light.lamp", "off"), follow=_fresh(50.0))
    dim = dataclasses.replace(dim, plan=PlanReading(True, False, 0.0, in_window=True))
    decision = decide_light(_env(), dim)
    assert decision.desired_on is False and decision.emhass.params["cause"].key == "light_control.emhass_no_level"


def test_the_plan_step_boundary_becomes_the_next_change():
    follow = FollowPlan(True, emhass.follow_plan(START, _plan()).note, 100.0, START + timedelta(minutes=15))
    later = START + timedelta(hours=3)
    light = _light(on=True, current="on", follow=follow)
    light = dataclasses.replace(light, plan=PlanReading(True, True, 100.0, next_change=later, in_window=True, on_dim_percent=100.0))
    assert decide_light(_env(), light).next_change == START + timedelta(minutes=15)


# -- the window, the hours ----------------------------------------------------------------------------------------------------


def test_the_lit_window_is_the_day_minus_its_dark_phase_and_crosses_midnight():
    assert lit_day_window(lit_minutes([(360, 1320)])) == (360, 960)
    assert lit_day_window(lit_minutes([(360, 600), (960, 1320)])) == (360, 960)  # the 6 h gap lies inside, the night is the dark phase
    assert lit_day_window(lit_minutes([(1200, 240)])) == (1200, 480)
    assert lit_day_window([False] * 1440) is None
    assert lit_day_window([True] * 1440) == (0, 1440)
    window = day_window(lit_minutes([(1200, 240)]), date(2026, 11, 5), CET)
    assert window.start == datetime(2026, 11, 5, 20, 0, tzinfo=CET) and window.end == datetime(2026, 11, 6, 4, 0, tzinfo=CET)


def test_the_offered_hours_are_rounded_up_and_cut_to_the_window():
    assert offered_hours(3.2, 0.0, 10.0) == (4, False)
    assert offered_hours(3.2, 1.5, 10.0) == (2, False)
    assert offered_hours(3.0, 0.0, 10.0) == (3, False)
    assert offered_hours(1.0, 2.0, 10.0) == (0, False)
    assert offered_hours(6.0, 0.0, 4.5) == (4, True)


def test_on_hours_from_recorded_states():
    t0 = datetime(2026, 11, 5, 6, 0, tzinfo=UTC)
    points = [(t0, 1.0), (t0 + timedelta(hours=1), 0.0), (t0 + timedelta(hours=2), 1.0)]
    assert on_hours(points, t0, t0 + timedelta(hours=3)) == pytest.approx(2.0)
    assert on_hours(points[1:], t0, t0 + timedelta(hours=3)) is None  # the state at the start is not known
    assert on_hours([], t0, t0) == 0.0


# -- the zone's load (module E) -----------------------------------------------------------------------------------------------

DAY = date(2026, 6, 10)
MIDNIGHT = datetime(2026, 6, 10, tzinfo=UTC)
# three days of 400 W/m2 from 06:00 to 16:00 UTC (hour-ending convention)
IRRADIANCE = tuple(
    IrradiancePoint(MIDNIGHT + timedelta(days=d - 1, hours=h), 400.0 if 7 <= h <= 16 else 0.0) for d in range(3) for h in range(1, 25)
)


class LampHistory:
    """Recorded on/off states of the lamp entities (1 = on), with the state in force at the start of a read."""

    def __init__(self, series: dict[str, list[SeriesPoint]] | None = None):
        self.series = series or {}

    def read(self, entity_id, start, end):
        if entity_id not in self.series:
            return Result.unknown(emhass.follow_plan(START, None).note)
        points = self.series[entity_id]
        inside = [p for p in points if start <= p.time < end]
        before = [p for p in points if p.time < start]
        if before:
            inside.insert(0, SeriesPoint(start, max(before, key=lambda p: p.time).value))
        return Result.valid(tuple(inside))


def _world(*, power=100.0, windows=((360, 1320),), target=30.0, history=None, setting=True):
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    gh = entry.add(Greenhouse(name="G", glazing={"roof": FaceGlazing(par_transmission=0.8)}))
    zone = entry.add(LightZone(
        name="Z", greenhouse_id=gh.id, dli_target_mol_m2_d=target, emhass=EmhassLoad(load_index=3) if setting else None,
    ))  # fmt: skip
    spot = entry.add(Spot(name="S", light_zone_id=zone.id))
    entry.add(Slot(spot_id=spot.id, x=0.0, y=0.0, z=0.0))
    entry.add(GrowLight(
        name="L", entity_id="light.x", assignment_kind=AssignmentKind.LIGHT_ZONE, assignment_id=zone.id, power_w=power, standby_w=1.0,
        ppf_umol_s=2000.0, beam_angle_deg=90.0, mount_height_m=1.0, x_m=0.0, y_m=0.0, tilt_deg=0.0,
    ))  # fmt: skip
    entry.add(ControlPlan(
        name="p", target_kind=ControlTargetKind.LIGHT_ZONE, target_id=zone.id, kind=PlanKind.SCHEDULE,
        time_windows=tuple(TimeWindow(start_minute=a, end_minute=b) for a, b in windows),
    ))  # fmt: skip
    interfaces = Interfaces(time_series_source=LampHistory(history))
    module = ALL_MODULES["E"](ModuleContext(repository=entry, interfaces=interfaces, global_repository=glob, timezone=UTC))
    return module, entry, zone


LAMP_PPFD = 2000.0 / (2 * math.pi * (1 - math.cos(math.radians(45))))
DAYLIGHT = 400.0 * 0.5 * 4.6 * 0.8 * 10 * 3600 / 1e6  # the estimate of test_module_e_daylight: 10.6 mol/m2/d


def test_the_zone_offers_the_hours_of_the_dli_fill_inside_the_fixed_window_before_it_starts():
    module, _entry, zone = _world()
    now = MIDNIGHT + timedelta(hours=3)
    result = module.emhass_load(zone.id, now, irradiance=IRRADIANCE, tz=UTC)
    load = result.value
    needed = (30.0 - DAYLIGHT) / (LAMP_PPFD * 3600 / 1e6)
    assert load.nominal_power_w == 100.0
    assert load.today.window.start == MIDNIGHT + timedelta(hours=6) and load.today.window.end == MIDNIGHT + timedelta(hours=22)
    assert load.today.hours_needed == pytest.approx(needed)
    assert load.today.hours_delivered == 0.0
    assert load.today.hours == math.ceil(needed)
    assert load.current is load.today and load.usable and load.reason() is None
    assert load.tomorrow.window.start == MIDNIGHT + timedelta(days=1, hours=6)
    assert load.tomorrow.hours == math.ceil(needed)  # the same forecast tomorrow, nothing run yet
    data = load.as_dict()
    assert data["status"] == "ok" and data["hours"] == math.ceil(needed) and data["window_start"].startswith("2026-06-10T06:00")


def test_hours_already_run_in_the_window_are_subtracted():
    on = [SeriesPoint(MIDNIGHT, 0.0), SeriesPoint(MIDNIGHT + timedelta(hours=6), 1.0), SeriesPoint(MIDNIGHT + timedelta(hours=8), 0.0)]
    module, _entry, zone = _world(history={"light.x": on})
    load = module.emhass_load(zone.id, MIDNIGHT + timedelta(hours=9), irradiance=IRRADIANCE, tz=UTC).value
    assert load.today.hours_delivered == pytest.approx(2.0)
    assert load.today.hours == max(0, math.ceil(load.today.hours_needed - 2.0))


def test_unknown_history_unknown_power_and_no_target_give_no_usable_load_with_the_reason():
    module, _entry, zone = _world()  # no lamp history at all
    load = module.emhass_load(zone.id, MIDNIGHT + timedelta(hours=9), irradiance=IRRADIANCE, tz=UTC).value
    assert load.today.hours is None and not load.usable and load.reason().key == "emhass.lamp_history_unknown"
    module, _entry, zone = _world(power=None)
    load = module.emhass_load(zone.id, MIDNIGHT + timedelta(hours=3), irradiance=IRRADIANCE, tz=UTC).value
    assert load.nominal_power_w is None and load.reason().key == "emhass.power_unknown"
    module, _entry, zone = _world(target=None)
    load = module.emhass_load(zone.id, MIDNIGHT + timedelta(hours=3), irradiance=IRRADIANCE, tz=UTC).value
    assert load.today.hours is None and load.reason().key == "emhass.dli_fill_unknown"


def test_after_the_window_the_next_window_is_tomorrows_and_a_window_over_midnight_still_counts():
    module, _entry, zone = _world()
    load = module.emhass_load(zone.id, MIDNIGHT + timedelta(hours=23), irradiance=IRRADIANCE, tz=UTC).value
    assert load.today.hours == 0 and load.today.notes[0].key == "emhass.window_over"
    assert load.current is load.tomorrow
    on = [SeriesPoint(MIDNIGHT - timedelta(hours=4), 1.0)]
    module, _entry, zone = _world(windows=((1200, 240),), history={"light.x": on})
    load = module.emhass_load(zone.id, MIDNIGHT + timedelta(hours=2), irradiance=IRRADIANCE, tz=UTC).value
    assert load.current is not None and load.current.day == DAY - timedelta(days=1)  # yesterday's window runs until 04:00
    assert load.current.window.end == MIDNIGHT + timedelta(hours=4)
    assert load.current.hours is not None and load.current.hours <= 2


def test_the_hours_are_cut_to_the_window_left():
    module, _entry, zone = _world(target=60.0, windows=((360, 1320),))
    load = module.emhass_load(zone.id, MIDNIGHT + timedelta(hours=20), irradiance=IRRADIANCE, tz=UTC)
    # the lamp ran nowhere (history says off), 2 h are left in the window
    assert load.value.today.hours is None  # no history -> not known
    off = [SeriesPoint(MIDNIGHT, 0.0)]
    module, _entry, zone = _world(target=60.0, history={"light.x": off})
    load = module.emhass_load(zone.id, MIDNIGHT + timedelta(hours=20), irradiance=IRRADIANCE, tz=UTC).value
    assert load.today.hours == 2 and load.today.capped
    assert any(n.key == "emhass.hours_cut_to_window" for n in load.today.notes)


def test_the_plan_reading_says_whether_now_lies_in_the_window():
    module, entry, zone = _world(windows=((360, 600), (960, 1320)))
    light = next(g for g in entry.list(GrowLight))
    inside, _ = module.plan_reading(light.id, MIDNIGHT + timedelta(hours=12))
    outside, _ = module.plan_reading(light.id, MIDNIGHT + timedelta(hours=23))
    assert inside.on is False and inside.in_window is True and inside.on_dim_percent == 100.0
    assert outside.in_window is False


def test_the_zone_setting_validates_and_round_trips():
    zone = LightZone(name="Z", emhass=EmhassLoad(load_index=2, follow=True, single_constant=True, startup_penalty=0.5))
    assert from_dict(LightZone, to_dict(zone)) == zone
    old = to_dict(LightZone(name="Z"))
    old.pop("emhass", None)
    assert from_dict(LightZone, old).emhass is None  # an older store has no setting
    with pytest.raises(ValidationFailed):
        EmhassLoad(load_index=-1).validate()
    with pytest.raises(ValidationFailed):
        EmhassLoad(load_index=1, startup_penalty=-1.0).validate()
    assert EmhassLoad().follow is False  # follow mode is off by default
    assert {"emhass_plan", "emhass_status"} <= {q.value for q in MeasuredQuantity}


def test_the_lamp_energy_says_the_stored_schedule_is_used_while_a_zone_follows():
    module, entry, zone = _world()
    entry.update(dataclasses.replace(zone, emhass=EmhassLoad(load_index=3, follow=True)))
    result = module.lamp_energy(DAY)
    assert any(getattr(a, "key", "") == "lighting.energy_emhass_follow_not_counted" for a in result.assumptions)


# -- the prompt --------------------------------------------------------------------------------------------------------------


def _zones() -> list[PromptZone]:
    return [
        PromptZone("Bench", 3, True, False, 0.2, "sensor.hydroponics_emhass_load_bench", "sensor.p_deferrable3", "sensor.optim_status", ("light.bench",), 240.0),
        PromptZone("Shelf", None, False, False, None, None, None, None, ("switch.shelf",), None, "the power of these lamps is not set: Shelf lamp"),
    ]  # fmt: skip


def test_the_prompt_names_every_parameter_and_rule_the_ai_needs():
    text = build_prompt(lights_prompt_sections(_zones()))
    for token in (
        "v0.18.8", "v0.11.0", "def_availability", "number_of_deferrable_loads", "nominal_power_of_deferrable_loads",
        "operating_hours_of_each_deferrable_load", "start_timesteps_of_each_deferrable_load", "end_timesteps_of_each_deferrable_load",
        "treat_deferrable_load_as_semi_cont", "set_deferrable_load_single_constant", "set_deferrable_startup_penalty",
        "def_current_state", "operating_timesteps_of_each_deferrable_load", "optimization_time_step", "method_ts_round",
        "deferrables_schedule", "optim_status", "sensor.p_deferrableN", "dark phase",
    ):
        assert token in text, token
    assert re.search(r"Never use `operating_timesteps_of_each_deferrable_load`.*ALL loads", text, re.S)
    assert "An end of 0 means 'no limit'" in text and "explicit positive end" in text
    assert "Never change my other deferrable loads, their order or their indices" in text
    assert "index N = 3" in text and "sensor.hydroponics_emhass_load_bench" in text and "sensor.p_deferrable3" in text
    assert "light.bench" in text and "0.2" in text
    assert "'Shelf': the power of these lamps is not set" in text  # a zone without a usable load, with the reason
    assert "Clausen" in text and "Maekinen" in text  # the split choice carries its source note
    assert text.isascii()  # English and plain: an AI reads it


def test_the_prompt_takes_further_sections_for_step_two():
    extra = emhass.PromptSection("Electric floor heater (thermal load)", ("placeholder of step 2",))
    text = build_prompt([*lights_prompt_sections(_zones()), extra])
    assert text.index("## Grow lights") < text.index("## Electric floor heater") < text.index("## How to turn the allowed window")


def test_the_prompt_without_any_usable_zone_says_so():
    text = build_prompt(lights_prompt_sections([_zones()[1]]))
    assert "No light zone offers a usable load yet." in text


def test_every_new_key_has_an_english_text_and_the_core_imports_no_home_assistant():
    for key in ("emhass.plan_followed", "emhass.offer_rule", "light_control.emhass_schedule_applies", "lighting.energy_emhass_follow_not_counted"):
        assert key in CATALOGUE
    source = (PACKAGE / "core" / "emhass.py").read_text(encoding="utf-8")
    assert "homeassistant" not in source
    assert "sensor.p_deferrable" in source  # only as the documented default name, used as a suggestion

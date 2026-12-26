"""Stage SIM: the simulation scenarios (pure core).

Each scenario of the fixed set produces its expected key events on a copy of the demo world; the run is deterministic,
never changes the world it is given, never reaches a real notifier or lock (they are replaced by recorders whose reports
become timeline events), and uses no wall clock.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core import interfaces
from custom_components.hydroponics_manager.core.demo import build_demo_world, builtin_global
from custom_components.hydroponics_manager.core.presets.loader import load_presets
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.scenarios import DEVELOPER_DEFAULT, SCENARIOS, run_scenario, scenario_rows
from custom_components.hydroponics_manager.core.simulation import ActuatorBlock, SimLockSwitch, SimNotifier
from custom_components.hydroponics_manager.core.status import ResultStatus
from custom_components.hydroponics_manager.core.texts import CATALOGUE, Note

PACKAGE = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager"
START = datetime(2026, 11, 3, 9, 0, tzinfo=timezone(timedelta(hours=1)))
LAT, LON = 52.0, 13.0


@pytest.fixture(scope="module")
def world():
    return build_demo_world(builtin_global(load_presets(), load_offline_registry()), "entry_demo", "entry_demo_demo_heat", START, START.tzinfo)


@pytest.fixture(scope="module")
def results(world):
    return {sid: run_scenario(world, sid, START, s.default_days, latitude=LAT, longitude=LON) for sid, s in SCENARIOS.items()}


def _notes(result, kind):
    return [e.note for e in result.events if e.kind == kind]


def _keys(result, kind):
    return {n.key for n in _notes(result, kind)}


def test_the_scenario_set_is_fixed_and_every_parameter_is_a_labelled_developer_default():
    assert set(SCENARIOS) == {"normal_week", "ph_drift", "pump_failure", "heat_wave", "cold_night", "tank_runs_low", "humid_nights"}
    rows = scenario_rows()
    assert [r["id"] for r in rows] == list(SCENARIOS)
    for row in rows:
        assert isinstance(row["name"], Note) and isinstance(row["description"], Note)
        assert row["parameters"] and {p["provenance"] for p in row["parameters"]} == {DEVELOPER_DEFAULT}


def test_normal_week_has_no_alarm_and_shows_the_routine_checks(results):
    r = results["normal_week"]
    assert "alarm" not in r.kinds() and "watchdog" not in r.kinds() and "skipped" not in r.kinds()
    assert "disease" not in r.kinds()  # stage C2: the disease risk is checked every hour and stays at none
    assert _keys(r, "reminder") == {"simulation.reminder_due"}
    assert _keys(r, "tank_change") == {"simulation.tank_change_due"}  # the demo's last tank change was 6 days before the start
    ph = next(s for s in r.series if s.key == "ph")
    assert max(ph.values) < 6.5
    assert min(ph.values) >= 6.0


def test_ph_drift_leaves_the_alarm_band_and_would_notify(results):
    r = results["ph_drift"]
    assert _keys(r, "alarm") == {"simulation.alarm_high"}
    alarm = _notes(r, "alarm")[0]
    assert alarm.params["quantity"].key == "simulation.quantity_ph"
    assert any(n.params["message"].key == "simulation.alarm_high" for n in _notes(r, "would_notify"))


def test_pump_failure_fires_the_watchdog_locks_in_the_record_only_and_stops_the_level(results):
    r = results["pump_failure"]
    assert _keys(r, "watchdog") == {"simulation.watchdog_no_flow"}
    missed = [n.params["missed"] for n in _notes(r, "watchdog")]
    assert missed[0] == 1
    assert max(missed) >= 2
    assert _keys(r, "would_lock") == {"simulation.would_lock"}
    flow = next(s for s in r.series if s.key == "flow")
    level = next(s for s in r.series if s.key == "tank_level")
    assert flow.values[0] > 0
    assert flow.values[-1] == 0
    assert level.values[-1] == level.values[-10]  # the level stopped falling


def test_heat_wave_raises_the_inside_temperature_alarm(results):
    r = results["heat_wave"]
    highs = [n for n in _notes(r, "alarm") if n.key == "simulation.alarm_high"]
    assert highs
    assert highs[0].params["quantity"].key == "simulation.quantity_inside_temperature"
    inside = next(s for s in r.series if s.key == "inside_temperature")
    assert max(v for v in inside.values if v is not None) > SCENARIOS["heat_wave"].params.inside_high_c


def test_cold_night_the_climate_model_and_the_season_rules_react(results):
    r = results["cold_night"]
    assert any(n.key == "simulation.alarm_low" for n in _notes(r, "alarm"))
    assert _keys(r, "season") == {"simulation.season_recommended"}
    inside = next(s for s in r.series if s.key == "inside_temperature")
    assert min(v for v in inside.values if v is not None) < 0


def test_tank_runs_low_warns_then_runs_empty(results):
    r = results["tank_runs_low"]
    assert _keys(r, "tank") == {"simulation.tank_low", "simulation.tank_empty"}
    order = [n.key for n in _notes(r, "tank")]
    assert order.index("simulation.tank_low") < order.index("simulation.tank_empty")
    assert min(next(s for s in r.series if s.key == "tank_level").values) == 0.0


def test_every_event_is_a_keyed_text_of_the_catalogue_and_the_run_is_framed(results):
    for r in results.values():
        assert r.events[0].note.key == "simulation.started"
        assert r.events[-1].note.key == "simulation.finished"
        times = [e.time for e in r.events]
        assert times == sorted(times)
        for event in r.events:
            assert isinstance(event.note, Note)
            assert event.note.key in CATALOGUE
            assert event.day >= 1


def test_the_light_series_comes_from_the_sun_code_and_is_skipped_without_a_location(world):
    located = run_scenario(world, "normal_week", START, 1, latitude=LAT, longitude=LON)
    elevation = next(s for s in located.series if s.key == "sun_elevation")
    assert max(elevation.values) > 0 > min(elevation.values)
    bare = run_scenario(world, "normal_week", START, 1)
    assert all(s.key != "sun_elevation" for s in bare.series)
    skipped = _notes(bare, "skipped")
    assert [n.params["check"].key for n in skipped] == ["simulation.check_light"]
    assert skipped[0].params["cause"].key == "simulation.no_location"


def test_the_run_is_deterministic_and_the_wire_form_is_complete(world, results):
    again = run_scenario(world, "pump_failure", START, 5, latitude=LAT, longitude=LON)
    first = results["pump_failure"]
    assert [(e.time, e.kind, str(e.note)) for e in again.events] == [(e.time, e.kind, str(e.note)) for e in first.events]
    wire = first.to_dict()
    assert wire["nothing_switched"] is True
    assert wire["nothing_sent"] is True
    assert len(wire["offsets_minutes"]) == len(first.times) == 5 * 24
    assert all(len(s["values"]) == len(first.times) for s in wire["series"])
    assert {"time", "day", "clock", "kind", "severity", "note"} <= set(wire["events"][0])
    assert wire["parameters"]


def test_the_world_given_is_never_changed(world):
    names = ("entry", "heat", "glob")
    before = {name: getattr(world, name).to_document() for name in names}
    run_scenario(world, "pump_failure", START, 5, latitude=LAT, longitude=LON)
    run_scenario(world, "cold_night", START, 8)
    assert {name: getattr(world, name).to_document() for name in names} == before


def test_no_real_notifier_or_lock_is_ever_called(world, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("a real actuation path was reached")

    monkeypatch.setattr(interfaces.DummyNotifier, "notify", refuse)
    monkeypatch.setattr(interfaces.DummyLockSwitch, "set_lock", refuse)
    r = run_scenario(world, "pump_failure", START, 5, latitude=LAT, longitude=LON)
    assert "would_notify" in r.kinds()
    assert "would_lock" in r.kinds()


def test_the_actuator_block_only_records():
    seen = []

    def sink(kind, data):
        seen.append((kind, data))

    assert SimNotifier(sink).notify("phone", "x.y", {"a": 1}).status is ResultStatus.VALID
    assert SimLockSwitch(sink).set_lock("switch.l", True).value is True
    assert ActuatorBlock(sink).switch("light.l", "on").value is True
    assert [k for k, _ in seen] == ["notify", "lock", "switch"]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"scenario": "nope"}, "unknown scenario"),
        ({"start": datetime(2026, 1, 1)}, "timezone-aware"),
        ({"days": 0}, "days"),
        ({"days": 31}, "days"),
        ({"step": timedelta(minutes=5)}, "step"),
        ({"step": timedelta(hours=5)}, "step"),
    ],
)
def test_bad_arguments_are_refused(world, kwargs, message):
    args = {"scenario": "normal_week", "start": START, "days": 1, "step": timedelta(hours=1), **kwargs}
    with pytest.raises(ValueError, match=message):
        run_scenario(world, args["scenario"], args["start"], args["days"], args["step"])


def test_the_scenario_code_uses_no_wall_clock_and_no_home_assistant():
    for name in ("scenarios.py", "simulation.py"):
        source = (PACKAGE / "core" / name).read_text(encoding="utf-8")
        assert not re.search(r"datetime\.(now|utcnow)|time\.time\(|homeassistant|hass\b|async_call", source), name

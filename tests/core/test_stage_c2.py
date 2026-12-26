"""Stage C2: the simulation mode as a dry run and the time lapse's data, the disease risk in the scenarios, the InfluxDB
recommendations, scoping and sink, the sync-back from external to-do lists, the EMHASS view with module E or L, and the plain
"no frost protection" of an empty greenhouse.

Everything here is pure (the Home Assistant layer is read as text). Generic names and entity ids only.
"""

from __future__ import annotations

import ast
import dataclasses
import re
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core import influx_write as iw
from custom_components.hydroponics_manager.core import todo_sync
from custom_components.hydroponics_manager.core.demo import build_demo_world, builtin_global
from custom_components.hydroponics_manager.core.emhass import build_prompt
from custom_components.hydroponics_manager.core.emhass_heater import CropLimit, PromptHeater, SetTemperature, heater_prompt_sections, temperature_band
from custom_components.hydroponics_manager.core.errors import DomainError
from custom_components.hydroponics_manager.core.interfaces import SeriesPoint, TimeSeriesSink
from custom_components.hydroponics_manager.core.model.automation import ExternalTodoItem, TaskListState
from custom_components.hydroponics_manager.core.model.circuit import MeasuredQuantity, SensorAssignment
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.presets.loader import load_presets
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, Repository
from custom_components.hydroponics_manager.core.scenarios import SCENARIOS, run_scenario
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.simulation import SimulationClock, SimulationSession
from custom_components.hydroponics_manager.core.status import ResultStatus
from custom_components.hydroponics_manager.core.texts import CATALOGUE

PACKAGE = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager"
START = datetime(2026, 11, 3, 9, 0, tzinfo=timezone(timedelta(hours=1)))
NOW = datetime(2026, 11, 5, 21, 10, tzinfo=UTC)
LAT, LON = 52.0, 13.0


def _source(*parts: str) -> str:
    return PACKAGE.joinpath(*parts).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def world():
    return build_demo_world(builtin_global(load_presets(), load_offline_registry()), "entry_demo", "entry_demo_demo_heat", START, START.tzinfo)


# ---- item 1: simulation ------------------------------------------------------------------------------------------------------


def test_the_demo_has_a_fake_air_humidity_sensor(world):
    found = [a for a in world.entry.list(SensorAssignment) if a.quantity is MeasuredQuantity.AIR_HUMIDITY]
    assert len(found) == 1 and found[0].entity_id == "sensor.demo_example_air_humidity" and found[0].input_unit == "%"


def test_humid_nights_raises_the_disease_risk_and_lowers_it_again(world):
    r = run_scenario(world, "humid_nights", START, SCENARIOS["humid_nights"].default_days, latitude=LAT, longitude=LON)
    disease = [e for e in r.events if e.kind == "disease"]
    keys = [e.note.key for e in disease]
    assert keys[0] == "simulation.disease_watch" and "simulation.disease_high" in keys
    assert keys[-1] in ("simulation.disease_watch", "simulation.disease_cleared")  # the event is over: the level falls
    high = next(e for e in disease if e.note.key == "simulation.disease_high")
    assert high.severity == "alarm" and high.note.params["rules"]  # the rules fired, as keyed texts
    assert all(rule.key.startswith("safety.rule_") for rule in high.note.params["rules"])
    assert any(e.kind == "would_notify" and e.note.params["message"].key == "simulation.disease_high" for e in r.events)
    humidity = next(s for s in r.series if s.key == "air_humidity")
    assert max(humidity.values) == 100.0 and min(humidity.values) >= 0.0
    assert "skipped" not in r.kinds()


def test_without_a_humidity_sensor_the_disease_check_is_skipped_and_said(world):
    entry = Repository.from_document(world.entry.to_document(), ENTRY_KINDS)
    for a in entry.list(SensorAssignment):
        if a.quantity is MeasuredQuantity.AIR_HUMIDITY:
            entry.update(dataclasses.replace(a, archived=True))  # archived, never deleted
    bare = dataclasses.replace(world, entry=entry)
    r = run_scenario(bare, "normal_week", START, 1, latitude=LAT, longitude=LON)
    skipped = [e.note for e in r.events if e.kind == "skipped"]
    assert any(n.params["check"].key == "simulation.check_disease" for n in skipped)


def test_the_session_runs_a_scenario_from_its_clock_and_records_actuators(world):
    session = SimulationSession(SimulationClock(START), world=world, latitude=LAT, longitude=LON)
    result = session.run_scenario("ph_drift", days=2)
    assert result.status is ResultStatus.VALID and result.value.start == START and result.value.days == 2
    assert session.scenario_id == "ph_drift" and session.last_result is result.value
    assert session.run_scenario("nope").causes[0].key == "simulation.session_unknown_scenario"
    session.advance(timedelta(hours=1))
    assert session.simulate_actuator("light.bench", "turn_on").value is True
    assert session.actuations[-1] == {"time": START + timedelta(hours=1), "kind": "switch", "entity_id": "light.bench", "command": "turn_on"}
    state = ALL_MODULES["J"](ModuleContext(world.entry, Interfaces(), world.glob)).simulation_state(session)
    assert state.status is ResultStatus.VALID and state.value.scenario_id == "ph_drift"


def test_the_wire_form_carries_what_the_time_lapse_replays(world):
    wire = run_scenario(world, "normal_week", START, 1, latitude=LAT, longitude=LON).to_dict()
    n = len(wire["offsets_minutes"])
    assert n == 24 and wire["offsets_minutes"][0] == 0 and wire["offsets_minutes"][-1] == 23 * 60
    assert all(len(s["values"]) == n for s in wire["series"])  # one value per step: the time lapse indexes them
    assert {"air_humidity", "inside_temperature"} <= {s["key"] for s in wire["series"]}
    assert all(e["time"] for e in wire["events"])


def test_every_new_scenario_parameter_has_a_unit_and_the_new_texts_are_in_the_catalogue():
    from custom_components.hydroponics_manager.core import scenarios

    for name in ("humidity_mean_pct", "humidity_amplitude_pct", "humidity_event_pct"):
        assert scenarios._UNITS[name] == "%"  # noqa: SLF001
    for key in ("simulation.name_humid_nights", "simulation.desc_humid_nights", "simulation.check_disease", "simulation.disease_watch",
                "simulation.disease_high", "simulation.disease_cleared", "simulation.no_humidity_sensor", "simulation.session_no_world",
                "simulation.session_unknown_scenario", "demo.air_humidity"):  # fmt: skip
        assert key in CATALOGUE, key
    assert "reminders.simulation_mode_stub_clock_fake" not in CATALOGUE


def test_the_simulation_mode_blocks_every_exit_of_the_integration():
    const = _source("const.py")
    assert "def simulation_mode_on(options" in const
    # the two executors (stages LC and E2)
    assert "simulation_mode=bool(entry.options.get(CONF_SIMULATION_MODE, False))" in _source("ha", "light_control.py")
    assert "simulation_mode=bool(entry.options.get(CONF_SIMULATION_MODE, False))" in _source("ha", "heater_control.py")
    # the automatic delivery: no notifier call while it is on
    automation = _source("ha", "automation.py")
    assert automation.index("if simulation:") < automation.index("notifier.notify, target")
    # the actions that switch or send (deliver, test message, maintenance lock)
    services = _source("ha", "services", "__init__.py")
    assert "_check_simulation(hass, call)" in services and '"simulation_nothing_switched"' in services
    # the InfluxDB write and the modules' sink
    writer = _source("ha", "influx_write.py")
    assert writer.index("simulation_mode_on(entry.options)") < writer.index("async_collect(hass, entry, now, writer.prefix, unscoped)")
    assert 'return "the simulation mode is on"' in writer


# ---- item 2: InfluxDB --------------------------------------------------------------------------------------------------------


def test_the_recommendations_are_new_measurements_written_only_on_change():
    assert {iw.SEASON_SUFFIX, iw.TANK_CHANGE_SUFFIX} <= set(iw.MEASUREMENT_SUFFIXES)
    first = iw.season_point("entry", "mode_winter", "mode_summer", True, None, NOW)
    later = iw.season_point("entry", "mode_winter", "mode_summer", True, None, NOW + timedelta(hours=3))
    assert first.stamped_now and first.tags["kind"] == iw.KIND_RECOMMENDATION and first.tags["entry_id"] == iw.entry_tag("entry")
    written: iw.Written = {}
    assert iw.changed_points([first], written) == [first]
    iw.remember(written, [first], NOW)
    assert iw.changed_points([later], written) == []  # the same recommendation three hours later: nothing to send
    changed = iw.season_point("entry", "mode_summer", "mode_summer", False, None, NOW + timedelta(hours=4))
    assert iw.changed_points([changed], written) == [changed]
    assert iw.season_point("entry", None, None, None, None, NOW) is None
    line = iw.line_of(first)
    assert "recommended_mode_id=\"mode_winter\"" in line and "change_recommended=true" in line and "pending_mode_id" not in line


def test_the_tank_change_advice_is_stable_from_hour_to_hour_and_names_its_circuit_by_a_hash():
    due = date(2026, 11, 9)
    a = iw.tank_change_point("entry", "circuit-1", "due", True, "interval_days", due, NOW)
    b = iw.tank_change_point("entry", "circuit-1", "due", True, "interval_days", due, NOW + timedelta(hours=1))
    other = iw.tank_change_point("entry", "circuit-2", "due", True, "interval_days", due, NOW)
    assert a.tags["circuit"] == iw.entry_tag("circuit-1") and "circuit-1" not in iw.line_of(a)
    assert iw.series_key(a) == iw.series_key(b) and iw.fingerprint(a) == iw.fingerprint(b)
    assert iw.series_key(a) != iw.series_key(other)
    assert 'due_date="2026-11-09"' in iw.line_of(a)
    assert iw.tank_change_point("entry", "c", None, None, None, None, NOW) is None


def test_heat_systems_are_scoped_per_greenhouse_when_there_are_several():
    links = {"heat-a": ["gh-1"], "heat-b": ["gh-2"], "heat-c": []}
    assert iw.heat_systems_of("gh-1", ["gh-1"], links) == (["heat-a", "heat-b", "heat-c"], [])  # one greenhouse: as before
    assert iw.heat_systems_of("gh-1", ["gh-1", "gh-2"], links) == (["heat-a"], ["heat-c"])
    assert iw.heat_systems_of("gh-2", ["gh-1", "gh-2"], links) == (["heat-b"], ["heat-c"])
    assert iw.heat_systems_of("gh-1", ["gh-1", "gh-2"], {"heat-a": ["gh-1", "gh-2"]}) == (["heat-a"], [])


def test_the_buffered_sink_is_the_time_series_sink_and_queues_only_while_allowed():
    reason: list[str | None] = [None]
    sink = iw.BufferedSink("entry", blocked=lambda: reason[0], limit=3)
    assert isinstance(sink, TimeSeriesSink)
    with pytest.raises(DomainError):
        sink.write("cpu_load", (SeriesPoint(NOW, 1.0),))  # the prefix rule first
    assert sink.write("hydroponics_x", (SeriesPoint(NOW, 1.5), SeriesPoint(NOW + timedelta(hours=1), 2.0))).value == 2
    assert sink.write("hydroponics_x", (SeriesPoint(NOW, 1.0), SeriesPoint(NOW, 1.0))).causes[0].key == "misc.influx_sink_full"
    reason[0] = "the simulation mode is on"
    blocked = sink.write("hydroponics_x", (SeriesPoint(NOW, 3.0),))
    assert blocked.status is ResultStatus.UNKNOWN and blocked.causes[0].key == "misc.influx_sink_blocked"
    assert sink.pending() == 2
    points = sink.drain()
    assert sink.pending() == 0 and [p.fields["value"] for p in points] == [1.5, 2.0]
    assert points[0].tags == {"entry_id": iw.entry_tag("entry"), "source": iw.SOURCE_TAG, "kind": iw.KIND_CALCULATED}


def test_the_writer_is_wired_as_the_sink_of_real_greenhouses_only():
    common = _source("ha", "services", "common.py")
    assert "Interfaces(time_series_sink=sink) if sink is not None and not entry.runtime_data.is_demo else Interfaces()" in common
    writer = _source("ha", "influx_write.py")
    assert "self.sink = BufferedSink(entry_id, prefix, blocked=self._sink_blocked)" in writer
    assert writer.count("writer.sink.drain()") == 3  # sent with the hourly step; dropped in the demo and in simulation mode
    assert "/api/v2/write" in writer and set(re.findall(r"/api/v\d[\w/\-]*", writer)) == {"/api/v2/write"}


# ---- item 3: the sync-back from external to-do lists -------------------------------------------------------------------------


def _record(summary="Clean the filter", marker="", reminder="rem-1", stamp=1000, target="todo.shopping") -> ExternalTodoItem:
    return ExternalTodoItem(target=target, summary=summary, marker=marker, reminder_id=reminder, due_stamp=stamp, sent_at=NOW)


def _key(r: ExternalTodoItem) -> str:
    return todo_sync.record_key(r.target, r.reminder_id, r.due_stamp)


def test_a_tick_is_matched_by_the_marker_first():
    mark = todo_sync.marker("entry", "rem-1", 1000)
    record = _record(marker=mark)
    items = [
        todo_sync.ListItem("Clean the filter", "needs_action"),  # an older copy without the marker
        todo_sync.ListItem("Clean the filter (renamed)", "completed", f"note\n{mark}"),
    ]
    result = todo_sync.match_list({_key(record): record}, "todo.shopping", items)
    assert [(m.reminder_id, m.by) for m in result.matches] == [("rem-1", "marker")] and not result.ambiguous
    open_item = [todo_sync.ListItem("Clean the filter", "needs_action", mark)]
    assert todo_sync.match_list({_key(record): record}, "todo.shopping", open_item).matches == ()
    # an escalation sent a second item for the same occurrence: either copy ticked means done (the marker names the occurrence)
    copies = [todo_sync.ListItem("Clean the filter", "needs_action", mark), todo_sync.ListItem("Clean the filter (2)", "completed", mark)]
    result = todo_sync.match_list({_key(record): record}, "todo.shopping", copies)
    assert [m.by for m in result.matches] == ["marker"] and not result.ambiguous


def test_a_tick_is_matched_by_the_summary_only_when_one_item_and_one_reminder_share_it():
    record = _record()
    one = [todo_sync.ListItem("Clean the filter", "completed"), todo_sync.ListItem("Milk", "needs_action")]
    assert [m.by for m in todo_sync.match_list({_key(record): record}, "todo.shopping", one).matches] == ["summary"]
    two_items = [todo_sync.ListItem("Clean the filter", "completed"), todo_sync.ListItem("Clean the filter", "needs_action")]
    result = todo_sync.match_list({_key(record): record}, "todo.shopping", two_items)
    assert result.matches == () and result.ambiguous[0].key == "reminders.todo_sync_ambiguous"
    twin = _record(reminder="rem-2")
    records = {_key(record): record, _key(twin): twin}
    result = todo_sync.match_list(records, "todo.shopping", [todo_sync.ListItem("Clean the filter", "completed")])
    assert result.matches == () and result.ambiguous and result.ambiguous[0].params["reminders"] == 2


def test_a_deleted_item_is_never_taken_for_done_and_other_lists_are_left_alone():
    record = _record()
    elsewhere = _record(target="todo.other", reminder="rem-9")
    result = todo_sync.match_list({_key(record): record, _key(elsewhere): elsewhere}, "todo.shopping", [todo_sync.ListItem("Milk", "completed")])
    assert result.matches == () and result.gone == (_key(record),)


def test_the_get_items_answer_is_read_defensively_and_old_records_are_pruned():
    rows = {"items": [{"summary": "A", "status": "completed", "uid": "1"}, {"summary": "B"}, "junk", {"summary": "C", "status": "needs_action", "description": "d"}]}
    assert todo_sync.items_from_response(rows) == [todo_sync.ListItem("A", "completed"), todo_sync.ListItem("C", "needs_action", "d")]
    assert todo_sync.items_from_response(None) == []
    old = ExternalTodoItem(target="todo.x", summary="s", reminder_id="r", due_stamp=1, sent_at=NOW - todo_sync.KEEP - timedelta(days=1))
    assert todo_sync.prune({"old": old, "new": _record()}, NOW) == {"new": _record()}


def test_the_tracked_items_round_trip_in_the_task_list_state():
    state = TaskListState(name="tasks", external={"k": _record(marker="m")})
    back = from_dict(TaskListState, to_dict(state))
    assert back.external["k"] == _record(marker="m")
    assert from_dict(TaskListState, {"name": "tasks"}).external == {}  # an older store has none


def test_the_sync_back_reads_only_and_marks_done_only_while_the_due_time_holds():
    sync = _source("ha", "todo_sync.py")
    calls = [n for n in ast.walk(ast.parse(sync)) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") in {"call", "async_call"}]
    assert len(calls) == 1 and [a.value for a in calls[0].args[:2]] == ["todo", "get_items"]
    automation = _source("ha", "automation.py")
    body = automation[automation.index("async def async_sync_back"):automation.index("@callback\ndef async_setup_scheduler")]
    assert "int(due.timestamp()) == match.due_stamp" in body and "mark_reminder_done(" in body
    # it runs before the quiet hours stop the run, and only with delivery and module F on
    run = automation[automation.index("async def async_run("):automation.index("def _todo_record(")]
    assert run.index('return finish("module_off")') < run.index("await async_sync_back(") < run.index('return finish("quiet_hours")')
    notifier = _source("ha", "notifier.py")
    assert 'item["description"] = str(data["todo_marker"])' in notifier
    # the marker is added per target, never carried into the next target of the same delivery (a list without descriptions)
    assert "notifier.notify, target, delivery.message_key, payload)" in automation and "message = {**message" not in automation


# ---- item 4: the EMHASS view with module E or L --------------------------------------------------------------------------------


def test_the_emhass_view_opens_while_module_e_or_l_is_on():
    services = _source("ha", "services", "__init__.py")
    e_group = services[services.index("(SERVICE_DAYLIGHT_DLI, SERVICE_PLAN_DLI_FILL"):services.index('"E"\n')]
    assert "SERVICE_EMHASS_OVERVIEW" not in e_group
    emhass = _source("ha", "services", "emhass.py")
    assert 'if not lights_on and not heaters_on:' in emhass and '"lights_module_enabled": lights_on' in emhass
    panel = _source("www", "hydroponics-panel.js")
    assert "loaded.lights_module_enabled === false" in panel and "resp.heater_module_enabled === false" in panel


# ---- item 5: no frost protection in an empty greenhouse ---------------------------------------------------------------------


def test_an_empty_greenhouse_says_plainly_that_there_is_no_frost_protection():
    band = temperature_band(SetTemperature(12.0, "consumer_target"), None, None, no_crop=True)
    assert band.no_crop and band.frost_floor is None and band.minimum == 12.0
    assert [n.key for n in band.notes] == ["emhass.heater_no_crop_no_frost_protection"]
    assert band.as_dict()["no_crop"] is True
    with_crop = temperature_band(SetTemperature(12.0, "x"), None, CropLimit(30.0, "l", "Lettuce", "air_temperature_max"))
    assert [n.key for n in with_crop.notes] == ["emhass.heater_no_frost_limit"] and not with_crop.no_crop
    empty = PromptHeater("Floor mat", 4, False, "sensor.h", "sensor.p_deferrable4", None, "switch.mat", 1500.0, no_crop=True)
    text = build_prompt(heater_prompt_sections([empty]))
    assert "frost protection by the integration: NONE now" in text
    full = PromptHeater("Floor mat", 4, False, "sensor.h", "sensor.p_deferrable4", None, "switch.mat", 1500.0)
    assert "NONE now" not in build_prompt(heater_prompt_sections([full]))
    for key in ("emhass.heater_no_crop_no_frost_protection", "heater_control.no_crop_no_frost_protection"):
        assert key in CATALOGUE
    panel = _source("www", "hydroponics-panel.js")
    assert panel.count("t.emh_no_crop") == 2  # the heat view's heater control card and the EMHASS heater section

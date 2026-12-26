"""Stage D2 (developer decisions 5, 18, 29, 30, 31, 32 and the owner decision "irrigation failure alarm configurable").

Pure core: quiet hours per kind, the reorder threshold, the EC drift, phase reminders marked done, the season switch
with its new checklist rounds, the own to-do list and the round trip of the new fields and records.
"""

import dataclasses
import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.hydroponics_manager.core import task_list as tasks
from custom_components.hydroponics_manager.core.automation import (
    Measured,
    PlanRow,
    break_quiet,
    deliverable_kinds,
    derive,
    kind_in_quiet_hours,
    kind_quiet_window,
    plan,
    quiet_mode,
)
from custom_components.hydroponics_manager.core.automation_defaults import BREAK_QUIET, MAX_MESSAGES_PER_RUN
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.automation import (
    AutomationKind,
    AutomationSettings,
    KindSetting,
    TaskDismissal,
    TaskListState,
    TaskMessage,
)
from custom_components.hydroponics_manager.core.model.circuit import Circuit, CircuitEvent, CircuitEventKind, Fertilizer, Recipe, RecipeItem
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import CareRule, Crop
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse, SeasonChecklistRound, SeasonMode, SeasonModeChange
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting, PlantingEvent, PlantingEventKind, PlantingStatus
from custom_components.hydroponics_manager.core.model.reminder import Reminder, ReminderTrigger, TriggerKind
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.modules.c_season_climate import SeasonRecommendation
from custom_components.hydroponics_manager.core.modules.d_nutrient_tank import FERTILIZER_REORDER_DEFAULT_SHARE
from custom_components.hydroponics_manager.core.modules.g_monitoring_safety import WatchdogFinding
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.season_switch import automatic_target, switch_season_mode
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

NOW = datetime(2026, 6, 10, 21, 0, tzinfo=UTC)  # 23:00 in Berlin summer time: inside the default quiet hours
TZ = timezone(timedelta(hours=2))
ALL = "ABCDEFGIJKL"
PHONE = "notify.mobile_app_phone"


@pytest.fixture
def world():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    house = entry.add(Greenhouse(name="Main house"))
    return entry, glob, house


def _module(code, entry, glob):
    return ALL_MODULES[code](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))


# ---- decision 29 and the owner decision: quiet hours per kind --------------------------------------------------------


def test_irrigation_watchdog_breaks_through_by_developer_default():
    assert BREAK_QUIET == {AutomationKind.IRRIGATION_WATCHDOG: True}
    assert break_quiet(None, AutomationKind.IRRIGATION_WATCHDOG) == (True, "developer default")
    assert break_quiet(None, AutomationKind.INTERVAL_REMINDER) == (False, "developer default")
    stored = AutomationSettings(kinds={"irrigation_watchdog": KindSetting(break_quiet=False)})
    assert break_quiet(stored, AutomationKind.IRRIGATION_WATCHDOG) == (False, "user")
    assert quiet_mode(stored, AutomationKind.IRRIGATION_WATCHDOG) == "global"


def test_own_quiet_hours_and_break_through_per_kind():
    settings = AutomationSettings(
        quiet_start="22:00", quiet_end="07:00",
        kinds={"planned_step": KindSetting(quiet_start="20:00", quiet_end="09:00"), "tank_change": KindSetting(break_quiet=True)},
    )  # fmt: skip
    local = NOW.astimezone(TZ)  # 23:00
    assert quiet_mode(settings, AutomationKind.PLANNED_STEP) == "own"
    assert kind_quiet_window(settings, AutomationKind.PLANNED_STEP) == ("20:00", "09:00")
    assert kind_quiet_window(settings, AutomationKind.TANK_CHANGE) is None
    assert kind_in_quiet_hours(settings, AutomationKind.INTERVAL_REMINDER, local)
    assert not kind_in_quiet_hours(settings, AutomationKind.TANK_CHANGE, local)
    eight = local.replace(hour=8)
    assert kind_in_quiet_hours(settings, AutomationKind.PLANNED_STEP, eight)  # own window until 09:00
    assert not kind_in_quiet_hours(settings, AutomationKind.INTERVAL_REMINDER, eight)
    assert deliverable_kinds(settings, local, ALL) == {"tank_change", "irrigation_watchdog"}
    assert deliverable_kinds(settings, local, "ABCDEF") == {"tank_change"}  # module G off: the watchdog cannot deliver
    # equal own times: no quiet hours for that kind
    open_kind = AutomationSettings(kinds={"interval_reminder": KindSetting(quiet_start="00:00", quiet_end="00:00")})
    assert not kind_in_quiet_hours(open_kind, AutomationKind.INTERVAL_REMINDER, local)
    # own quiet hours of the watchdog mean it waits in them (its break-through default no longer applies)
    own_wd = AutomationSettings(kinds={"irrigation_watchdog": KindSetting(quiet_start="22:00", quiet_end="06:00")})
    assert break_quiet(own_wd, AutomationKind.IRRIGATION_WATCHDOG) == (False, "user")
    assert quiet_mode(own_wd, AutomationKind.IRRIGATION_WATCHDOG) == "own"
    assert kind_in_quiet_hours(own_wd, AutomationKind.IRRIGATION_WATCHDOG, local)


def test_kind_quiet_validation():
    with pytest.raises(ValidationFailed) as err:
        AutomationSettings(kinds={"planned_step": KindSetting(quiet_start="20:00")}).validate()
    assert err.value.translation_key == "kind_quiet_incomplete"
    with pytest.raises(ValidationFailed) as err:
        AutomationSettings(kinds={"planned_step": KindSetting(quiet_start="20:00", quiet_end="07:00", break_quiet=True)}).validate()
    assert err.value.translation_key == "kind_quiet_conflict"
    with pytest.raises(ValidationFailed) as err:
        AutomationSettings(kinds={"planned_step": KindSetting(quiet_start="24:00", quiet_end="07:00")}).validate()
    assert err.value.translation_key == "clock_invalid"


def _watchdog_world(entry):
    circuit = entry.add(Circuit(name="Main"))
    spot = entry.add(Spot(name="Tower 1"))
    return circuit, spot


def test_in_the_quiet_hours_only_the_breaking_kind_goes_out_and_first(world):
    entry, glob, house = world
    circuit, spot = _watchdog_world(entry)
    for i in range(MAX_MESSAGES_PER_RUN + 2):
        entry.add(Reminder(name=f"r{i}", trigger=ReminderTrigger(kind=TriggerKind.INTERVAL, interval_days=7), next_due=NOW - timedelta(days=1)))
    measured = Measured(watchdog={(circuit.id, spot.id): Result.valid(WatchdogFinding(circuit.id, spot.id, False, 1))})
    settings = AutomationSettings(enabled=True, default_channels=(PHONE,))  # default quiet hours 22:00-07:00
    derived = derive(entry, glob, house.id, NOW, TZ, measured, ALL)
    night = plan(derived, settings, {}, NOW, TZ)
    assert [d.kind for d in night.deliveries] == ["irrigation_watchdog"]
    assert {r.status for r in night.rows if r.kind == "interval_reminder"} == {"quiet_hours"}
    # by day the alarm comes first, ahead of the cap
    day = NOW.replace(hour=10)
    by_day = plan(derive(entry, glob, house.id, day, TZ, measured, ALL), settings, {}, day, TZ)
    assert by_day.deliveries[0].kind == "irrigation_watchdog" and len(by_day.deliveries) == MAX_MESSAGES_PER_RUN


# ---- decision 32: reorder threshold ------------------------------------------------------------------------------------


def test_reorder_threshold_default_share_and_own_value(world):
    entry, glob, _house = world
    circuit = entry.add(Circuit(name="Main"))
    grow = glob.add(Fertilizer(name="Grow", stock_ml=1000.0))
    own = glob.add(Fertilizer(name="Own", stock_ml=1000.0, reorder_threshold_ml=300.0))
    entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.DOSING, time=NOW, fertilizer_ml={grow.id: 790.0, own.id: 690.0}))
    module = _module("D", entry, glob)
    a = module.fertilizer_stock(grow.id)
    assert FERTILIZER_REORDER_DEFAULT_SHARE == 0.20
    assert a.value.remaining_ml == 210 and a.value.reorder_threshold_ml == 200 and a.value.reorder_warning is False
    assert a.value.threshold_provenance == "developer default" and any("developer default" in x for x in a.assumptions)
    b = module.fertilizer_stock(own.id)
    assert b.value.reorder_warning is False and b.value.threshold_provenance == "user setting"  # 310 > 300
    entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.DOSING, time=NOW, fertilizer_ml={grow.id: 10.0, own.id: 10.0}))
    assert module.fertilizer_stock(grow.id).value.reorder_warning is True  # 200 <= 200
    assert module.fertilizer_stock(own.id).value.reorder_warning is True  # 300 <= 300


def test_a_restock_counts_only_later_dosing_and_resets_the_default(world):
    entry, glob, _house = world
    circuit = entry.add(Circuit(name="Main"))
    grow = glob.add(Fertilizer(name="Grow", stock_ml=500.0))
    entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.DOSING, time=NOW - timedelta(days=3), fertilizer_ml={grow.id: 450.0}))
    entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.DOSING, fertilizer_ml={grow.id: 5.0}))  # no time
    module = _module("D", entry, glob)
    assert module.fertilizer_stock(grow.id).value.reorder_warning is True  # 45 left of 500
    glob.update(dataclasses.replace(grow, stock_ml=2000.0, stock_set_at=NOW - timedelta(days=1)))
    entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.DOSING, time=NOW, fertilizer_ml={grow.id: 100.0}))
    result = module.fertilizer_stock(grow.id)
    assert result.value.remaining_ml == 1900 and result.value.dosed_ml == 100
    assert result.value.reorder_threshold_ml == 400 and result.value.reorder_warning is False
    assert result.value.stock_set_at == NOW - timedelta(days=1)
    assert any("without a time" in x for x in result.assumptions)


def test_the_fertilizer_kind_uses_the_threshold_and_names_the_numbers(world):
    entry, glob, house = world
    circuit = entry.add(Circuit(name="Main"))
    fert = glob.add(Fertilizer(name="Grow A", stock_ml=100.0, reorder_threshold_ml=30.0))
    glob.add(Recipe(name="r", circuit_id=circuit.id, items=(RecipeItem(fertilizer_id=fert.id, ml_per_l=1.0),)))
    entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.DOSING, time=NOW, fertilizer_ml={fert.id: 75.0}))
    occ = next(o for o in derive(entry, glob, house.id, NOW, TZ, Measured(), ALL).occurrences if o.kind == "fertilizer_empty")
    assert occ.active and occ.data["remaining"] == 25 and occ.data["threshold"] == 30 and occ.subject_id == fert.id
    assert occ.key == f"fertilizer_empty:{fert.id}"  # the stored kind key and marker key stay


def test_fertilizer_validation():
    with pytest.raises(ValidationFailed):
        Fertilizer(reorder_threshold_ml=-1.0).validate()
    with pytest.raises(ValidationFailed):
        Fertilizer(stock_set_at=datetime(2026, 1, 1)).validate()  # noqa: DTZ001 - naive on purpose


# ---- decision 18: EC drift (display only) -------------------------------------------------------------------------------


def _change(entry, circuit, *, ec=None, at=NOW - timedelta(days=5)):
    return entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.TANK_CHANGE, time=at, values_after={"ec": ec} if ec is not None else {}))


def test_ec_drift_from_a_later_event_or_a_newer_sensor_reading(world):
    entry, glob, _house = world
    circuit = entry.add(Circuit(name="Main"))
    module = _module("D", entry, glob)
    _change(entry, circuit, ec=1.6)
    unknown = module.advise_tank_change(circuit.id, NOW)
    assert unknown.value.ec_drift is None and any("no EC reading since" in a for a in unknown.assumptions)
    entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.REFILL, time=NOW - timedelta(days=2), water_l=5, values_after={"ec": 1.9}))
    drift = module.advise_tank_change(circuit.id, NOW).value.ec_drift
    assert drift.source == "event" and drift.ec_now == 1.9 and abs(drift.drift_ms_cm - 0.3) < 1e-9
    newer = module.advise_tank_change(circuit.id, NOW, (NOW - timedelta(hours=1), 2.2)).value.ec_drift
    assert newer.source == "sensor" and abs(newer.drift_ms_cm - 0.6) < 1e-9
    stale = module.advise_tank_change(circuit.id, NOW, (NOW - timedelta(days=9), 0.5)).value.ec_drift
    assert stale.source == "event"  # a reading from before the change is not used
    advice = module.advise_tank_change(circuit.id, NOW).value
    assert [r.name for r in advice.rules] == ["interval_days"]  # display only, never a rule


def test_ec_drift_unknown_without_ec_at_the_change(world):
    entry, glob, _house = world
    circuit = entry.add(Circuit(name="Main"))
    _change(entry, circuit)
    result = _module("D", entry, glob).advise_tank_change(circuit.id, NOW, (NOW, 2.0))
    assert result.value.ec_drift is None and any("no EC was recorded with the last tank change" in a for a in result.assumptions)
    assert _module("D", entry, glob).last_tank_change(circuit.id, NOW) is not None


# ---- decision 5 and 30: phase reminders marked done ----------------------------------------------------------------------


def _phase_world(entry, glob, interval):
    crop = glob.add(Crop(name="Tomato", scientific_name="Solanum lycopersicum", care_rules=(CareRule(key="own_rule", text="t", interval_days=interval),)))
    planting = entry.add(Planting(name="T1", crop_id=crop.id, status=PlantingStatus.ACTIVE))
    entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.PHASE_CHANGE, phase_id="flowering", time=NOW - timedelta(days=3)))
    reminder = entry.add(Reminder(name="care", trigger=ReminderTrigger(kind=TriggerKind.PHASE, crop_id=crop.id, phase_id="flowering", care_rule="own_rule")))
    return planting, reminder


def test_a_once_per_phase_task_done_in_the_phase_is_not_listed_again(world):
    entry, glob, _house = world
    planting, reminder = _phase_world(entry, glob, None)
    module = _module("F", entry, glob)
    listed = module.derive_phase_tasks(planting.id, NOW).value
    assert [(t.care_rule, t.reminder_id) for t in listed] == [("own_rule", reminder.id)]
    assert module.mark_done(reminder.id, NOW).status is ResultStatus.ESTIMATED
    assert module.derive_phase_tasks(planting.id, NOW).value == ()


def test_a_task_with_an_interval_comes_again_after_it(world):
    entry, glob, _house = world
    planting, reminder = _phase_world(entry, glob, 2.0)
    module = _module("F", entry, glob)
    module.mark_done(reminder.id, NOW - timedelta(days=1))
    assert [t.due for t in module.derive_phase_tasks(planting.id, NOW).value] == [NOW + timedelta(days=1)]


# ---- decision 31: season switch ------------------------------------------------------------------------------------------


def test_a_switch_begins_new_checklist_rounds_and_the_same_mode_changes_nothing(world):
    entry, _glob, house = world
    for direction in ("in", "out"):
        entry.add(SeasonChecklistRound(greenhouse_id=house.id, direction=direction, started_at=NOW - timedelta(days=30), done={"test_run": NOW}))
    done = switch_season_mode(entry, house.id, "preset:season_overwintering", NOW, automatic=True)
    assert done.change.automatic and done.change.to_mode_id == "preset:season_overwintering" and len(done.archived_rounds) == 2
    assert entry.get(Greenhouse, house.id).season_mode_id == "preset:season_overwintering"
    assert all(r.archived for r in entry.list(SeasonChecklistRound, include_archived=True))
    assert switch_season_mode(entry, house.id, "preset:season_overwintering", NOW) is None
    assert len(entry.list(SeasonModeChange)) == 1


def _rec(target, current, *, changed=True, pending=None):
    return SeasonRecommendation(season_mode_id=target, reasons=(), current_mode_id=current, changed=changed, pending_mode_id=pending)


def test_automatic_target_needs_the_option_a_fresh_recommendation_and_the_passed_dwell():
    on = Greenhouse(name="h", season_mode_id="m:main", season_auto_switch=True)
    off = dataclasses.replace(on, season_auto_switch=False)
    since = NOW - timedelta(days=20)
    assert automatic_target(on, _rec("m:winter", "m:main"), since, NOW, 14.0) == "m:winter"
    assert automatic_target(off, _rec("m:winter", "m:main"), since, NOW, 14.0) is None  # option off (default)
    assert automatic_target(on, _rec("m:winter", "m:other"), since, NOW, 14.0) is None  # made for another active mode
    assert automatic_target(on, _rec("m:main", "m:main", changed=False, pending="m:winter"), since, NOW, 14.0) is None
    assert automatic_target(on, _rec("m:winter", "m:main"), None, NOW, 14.0) is None  # time of the last switch unknown
    assert automatic_target(on, _rec("m:winter", "m:main"), since, NOW, None) is None  # dwell unknown
    assert automatic_target(on, _rec("m:winter", "m:main"), NOW - timedelta(days=3), NOW, 14.0) is None  # dwell not passed
    fresh = Greenhouse(name="h", season_auto_switch=True)
    assert automatic_target(fresh, _rec("m:main", None), None, NOW, None) == "m:main"  # no active mode, no dwell
    assert Greenhouse(name="x").season_auto_switch is False


def test_an_automatic_switch_is_told_once_and_a_stale_recommendation_is_not_used(world):
    entry, glob, house = world
    glob.add(SeasonMode(id="m:winter", name="Overwintering"))
    switch_season_mode(entry, house.id, "m:winter", NOW - timedelta(hours=1), automatic=True)
    told = [o for o in derive(entry, glob, house.id, NOW, TZ, Measured(), ALL).occurrences if o.message_key == "auto_season_switched"]
    assert len(told) == 1 and told[0].data["mode"] == "Overwintering" and told[0].kind == "season_mode"
    stale = Measured(season=Result.estimated(_rec("m:other", "m:main"), ["test"]))
    derived = derive(entry, glob, house.id, NOW, TZ, stale, ALL)
    assert not any(o.key.startswith("season:") for o in derived.occurrences) and derived.resolved_prefixes == ()
    assert any("another active mode" in n for n in derived.notes)
    switch_season_mode(entry, house.id, "m:main", NOW)  # by hand: no notice any more
    assert not any(o.message_key == "auto_season_switched" for o in derive(entry, glob, house.id, NOW, TZ, Measured(), ALL).occurrences)


# ---- decision 30: the own to-do list --------------------------------------------------------------------------------------


def _task_world(entry, glob, house):
    reminder = entry.add(Reminder(name="Clean filter", trigger=ReminderTrigger(kind=TriggerKind.INTERVAL, interval_days=7), next_due=NOW - timedelta(days=1)))
    later = entry.add(Reminder(name="Later", trigger=ReminderTrigger(kind=TriggerKind.INTERVAL, interval_days=7), next_due=NOW + timedelta(days=3)))
    circuit = entry.add(Circuit(name="Main"))
    fert = glob.add(Fertilizer(name="Grow", stock_ml=100.0))
    glob.add(Recipe(name="r", circuit_id=circuit.id, items=(RecipeItem(fertilizer_id=fert.id, ml_per_l=1.0),)))
    entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.DOSING, time=NOW, fertilizer_ml={fert.id: 90.0}))
    return reminder, later, fert


def test_open_tasks_list_what_is_due_with_the_tick_action(world):
    entry, glob, house = world
    reminder, later, fert = _task_world(entry, glob, house)
    derived = derive(entry, glob, house.id, NOW, TZ, Measured(), ALL)
    items = tasks.open_tasks(derived, None, NOW, None)
    by_kind = {i.kind: i for i in items}
    assert set(by_kind) == {"interval_reminder", "fertilizer_empty"}  # "Later" is not due yet
    assert by_kind["interval_reminder"].action == tasks.TICK_MARK_DONE and by_kind["interval_reminder"].subject_id == reminder.id
    assert by_kind["fertilizer_empty"].action == tasks.TICK_ACKNOWLEDGE
    off = AutomationSettings(kinds={"fertilizer_empty": KindSetting(enabled=False)})
    assert {i.kind for i in tasks.open_tasks(derived, off, NOW, None)} == {"interval_reminder"}  # a kind switched off
    later_due = tasks.open_tasks(derive(entry, glob, house.id, NOW + timedelta(days=4), TZ, Measured(), ALL), None, NOW + timedelta(days=4), None)
    assert any(i.subject_id == later.id for i in later_due)


def test_acknowledged_tasks_stay_hidden_until_a_higher_level_or_a_new_episode(world):
    entry, glob, house = world
    _reminder, _later, fert = _task_world(entry, glob, house)
    derived = derive(entry, glob, house.id, NOW, TZ, Measured(), ALL)
    item = next(i for i in tasks.open_tasks(derived, None, NOW, None) if i.kind == "fertilizer_empty")
    state = TaskListState(dismissed=tasks.acknowledge({}, item, NOW))
    assert not any(i.uid == item.uid for i in tasks.open_tasks(derived, None, NOW, state))
    assert tasks.prune_dismissed(state.dismissed, derived) == state.dismissed  # still the same episode
    glob.update(dataclasses.replace(fert, stock_ml=1000.0, stock_set_at=NOW))  # restocked: the episode is over
    over = derive(entry, glob, house.id, NOW, TZ, Measured(), ALL)
    assert tasks.prune_dismissed(state.dismissed, over) == {}
    higher = TaskListState(dismissed={"x": TaskDismissal(kind="irrigation_watchdog", level=1, at=NOW)})
    assert higher.dismissed["x"].level == 1


def test_confirm_start_is_ticked_by_confirming(world):
    entry, glob, house = world
    crop = glob.add(Crop(name="Lettuce", scientific_name="Lactuca sativa"))
    spot = entry.add(Spot(name="S", greenhouse_id=house.id))
    slot = entry.add(Slot(spot_id=spot.id, level=0, index=0))
    planting = entry.add(Planting(name="L", crop_id=crop.id, status=PlantingStatus.PLANNED, start_event=PlantingEventKind.SOWING))
    entry.add(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - timedelta(days=1)))
    items = tasks.open_tasks(derive(entry, glob, house.id, NOW, TZ, Measured(), ALL), None, NOW, None)
    confirm = next(i for i in items if i.message_key == "auto_confirm_start")
    assert confirm.action == tasks.TICK_CONFIRM_START and confirm.subject_id == planting.id


def test_alarms_from_readings_are_messages_of_the_list_until_the_condition_ends(world):
    entry, glob, house = world
    circuit, spot = _watchdog_world(entry)
    measured = Measured(watchdog={(circuit.id, spot.id): Result.valid(WatchdogFinding(circuit.id, spot.id, False, 2))})
    derived = derive(entry, glob, house.id, NOW, TZ, measured, ALL)
    assert not any(i.kind == "irrigation_watchdog" for i in tasks.open_tasks(derived, None, NOW, None))  # never derived
    alarm = next(o for o in derived.occurrences if o.kind == "irrigation_watchdog")
    messages = tasks.store_message({}, alarm.key, alarm.kind, alarm.message_key, alarm.data, alarm.level, NOW)
    state = TaskListState(messages=messages)
    listed = [i for i in tasks.open_tasks(derived, None, NOW, state) if i.message]
    assert [(i.uid, i.level, i.action) for i in listed] == [(alarm.key, 2, tasks.TICK_ACKNOWLEDGE)]
    row = PlanRow(alarm.key, alarm.kind, "sent", alarm.message_key, {**alarm.data, "level": 4}, None, 4, ())
    assert tasks.sync_messages(messages, [row], (), NOW)[alarm.key].level == 4  # updated in place
    assert tasks.sync_messages(messages, [], (alarm.key,), NOW) == {}  # the condition is over
    assert tasks.sync_messages(messages, [], (), NOW + timedelta(days=61)) == {}  # unseen beyond the retention
    assert tasks.sync_messages(messages, [], (), NOW + timedelta(days=1)) == messages  # not read in this run: kept


# ---- round trip of the new fields and records -------------------------------------------------------------------------------


def test_new_fields_and_records_survive_a_round_trip_and_an_older_reader():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    entry.add(Greenhouse(name="h", season_auto_switch=True))
    entry.add(SeasonModeChange(greenhouse_id="g", to_mode_id="m", at=NOW, automatic=True))
    entry.add(AutomationSettings(kinds={"planned_step": KindSetting(quiet_start="20:00", quiet_end="08:00"), "irrigation_watchdog": KindSetting(break_quiet=False)}))
    entry.add(TaskListState(
        dismissed={"fertilizer_empty:f": TaskDismissal(kind="fertilizer_empty", level=0, at=NOW)},
        messages={"watchdog:c:s": TaskMessage(kind="irrigation_watchdog", message_key="auto_watchdog", data={"spot": "T", "level": 2}, level=2, at=NOW)},
    ))  # fmt: skip
    glob.add(Fertilizer(name="F", stock_ml=10.0, stock_set_at=NOW, reorder_threshold_ml=2.0))
    for repo, kinds in ((entry, ENTRY_KINDS), (glob, GLOBAL_KINDS)):
        document = json.loads(json.dumps(repo.to_document()))
        assert Repository.from_document(document, kinds).to_document() == repo.to_document()
    message = Repository.from_document(json.loads(json.dumps(entry.to_document())), ENTRY_KINDS).list(TaskListState)[0].messages["watchdog:c:s"]
    assert message.data == {"spot": "T", "level": 2}  # numbers stay numbers
    old_kinds = tuple(k for k in ENTRY_KINDS if k is not TaskListState)
    older = Repository.from_document(json.loads(json.dumps(entry.to_document())), old_kinds)
    back = Repository.from_document(json.loads(json.dumps(older.to_document())), ENTRY_KINDS)
    assert back.to_document()["records"]["TaskListState"] == entry.to_document()["records"]["TaskListState"]

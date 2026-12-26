"""Automatic reminders (core/automation.py): derivation from the stock, delivery planning, markers and quiet hours."""

import dataclasses
import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.hydroponics_manager.core.automation import (
    Measured,
    apply_sent,
    derive,
    in_quiet_hours,
    plan,
)
from custom_components.hydroponics_manager.core.automation_defaults import MAX_MESSAGES_PER_RUN
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.model.automation import (
    AutomationKind,
    AutomationSettings,
    DeliveryLog,
    DeliveryMarker,
    KindSetting,
)
from custom_components.hydroponics_manager.core.model.circuit import Circuit, CircuitEvent, CircuitEventKind, Fertilizer, Recipe, RecipeItem
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse, SeasonChecklistRound, SeasonModeChange
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting, PlantingStatus
from custom_components.hydroponics_manager.core.model.reminder import EscalationStep, Reminder, ReminderTrigger, TriggerKind
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.modules.c_season_climate import SeasonRecommendation
from custom_components.hydroponics_manager.core.modules.d_nutrient_tank import TankForecast
from custom_components.hydroponics_manager.core.modules.g_disease_risk import DiseaseRisk
from custom_components.hydroponics_manager.core.modules.g_monitoring_safety import WatchdogFinding
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import Result

NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)  # 14:00 in Berlin summer time
TZ = timezone(timedelta(hours=2))
ALL = "ABCDEFGIJKL"
PHONE = "notify.mobile_app_phone"
TODO = "todo.garden"


@pytest.fixture
def world():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    house = entry.add(Greenhouse(name="Main house"))
    return entry, glob, house


def _settings(**kw):
    kw.setdefault("enabled", True)
    kw.setdefault("default_channels", (PHONE,))
    kw.setdefault("quiet_start", "00:00")
    kw.setdefault("quiet_end", "00:00")  # no quiet hours unless a test sets them
    return AutomationSettings(**kw)


def _reminder(entry, name="Clean filter", due=NOW - timedelta(hours=1), **kw):
    return entry.add(Reminder(name=name, trigger=ReminderTrigger(kind=TriggerKind.INTERVAL, interval_days=14), next_due=due, **kw))


def _run(entry, glob, house, settings, markers=None, now=NOW, measured=None, modules=ALL):
    derived = derive(entry, glob, house.id, now, TZ, measured or Measured(), modules)
    return plan(derived, settings, markers or {}, now, TZ)


def test_due_interval_reminder_is_sent_to_the_default_channel(world):
    entry, glob, house = world
    reminder = _reminder(entry)
    result = _run(entry, glob, house, _settings())
    assert [(d.kind, d.targets, d.message_key) for d in result.deliveries] == [("interval_reminder", (PHONE,), "reminder_due")]
    delivery = result.deliveries[0]
    assert delivery.reminder_id == reminder.id
    assert delivery.data["name"] == "Clean filter" and delivery.data["greenhouse"] == "Main house"


def test_own_targets_of_a_reminder_win_over_the_channels(world):
    entry, glob, house = world
    _reminder(entry, notify_target="mobile_app_other", todo_entity_id=TODO)
    result = _run(entry, glob, house, _settings())
    assert result.deliveries[0].targets == ("mobile_app_other", TODO)


def test_kind_channel_overrides_the_default(world):
    entry, glob, house = world
    _reminder(entry)
    settings = _settings(kinds={"interval_reminder": KindSetting(channels=(TODO,))})
    assert _run(entry, glob, house, settings).deliveries[0].targets == (TODO,)


def test_no_channel_sends_nothing(world):
    entry, glob, house = world
    _reminder(entry)
    result = _run(entry, glob, house, _settings(default_channels=()))
    assert result.deliveries == ()
    assert [r.status for r in result.rows] == ["no_channel"]


def test_kind_switched_off_sends_nothing(world):
    entry, glob, house = world
    _reminder(entry)
    result = _run(entry, glob, house, _settings(kinds={"interval_reminder": KindSetting(enabled=False)}))
    assert result.deliveries == ()
    assert [r.status for r in result.rows] == ["kind_off"]


def test_demo_records_never_produce_a_delivery(world):
    entry, glob, house = world
    _reminder(entry, demo=True)
    result = _run(entry, glob, house, _settings())
    assert result.deliveries == () and result.rows == ()


def test_module_switched_off_skips_its_kinds_and_says_so(world):
    entry, glob, house = world
    _reminder(entry)
    result = _run(entry, glob, house, _settings(), modules="ABCDEGIJKL")  # F off
    assert result.deliveries == ()
    assert any("interval_reminder" in n for n in result.notes)


def test_a_sent_occurrence_is_not_sent_again(world):
    entry, glob, house = world
    _reminder(entry)
    first = _run(entry, glob, house, _settings())
    markers = apply_sent({}, first, {d.key: d.targets for d in first.deliveries}, NOW)
    second = _run(entry, glob, house, _settings(), markers=markers, now=NOW + timedelta(minutes=15))
    assert second.deliveries == ()
    assert [r.status for r in second.rows] == ["sent"]


def test_a_failed_delivery_gets_no_marker_and_is_tried_again(world):
    entry, glob, house = world
    _reminder(entry)
    first = _run(entry, glob, house, _settings())
    markers = apply_sent({}, first, {}, NOW)  # no target accepted
    assert markers == {}
    assert len(_run(entry, glob, house, _settings(), markers=markers).deliveries) == 1


def test_escalation_sends_again_and_leaves_out_todo_lists_that_have_the_item(world):
    entry, glob, house = world
    _reminder(
        entry, due=NOW - timedelta(minutes=10), notify_target=PHONE, todo_entity_id=TODO,
        escalation=(EscalationStep(after_hours=2, recipient="notify.mobile_app_partner"),),
    )
    first = _run(entry, glob, house, _settings())
    assert first.deliveries[0].targets == (PHONE, TODO)
    markers = apply_sent({}, first, {d.key: d.targets for d in first.deliveries}, NOW)
    later = NOW + timedelta(hours=3)
    second = _run(entry, glob, house, _settings(), markers=markers, now=later)
    assert [(d.message_key, d.level, d.targets) for d in second.deliveries] == [
        ("reminder_escalated", 1, (PHONE, "notify.mobile_app_partner"))
    ]
    markers = apply_sent(markers, second, {d.key: d.targets for d in second.deliveries}, later)
    assert _run(entry, glob, house, _settings(), markers=markers, now=later + timedelta(minutes=15)).deliveries == ()


def test_quiet_hours_hold_back_and_release_after_the_end(world):
    entry, glob, house = world
    _reminder(entry)
    settings = _settings(quiet_start="13:00", quiet_end="15:00")  # NOW is 14:00 local
    held = _run(entry, glob, house, settings)
    assert held.quiet and held.deliveries == () and [r.status for r in held.rows] == ["quiet_hours"]
    assert len(_run(entry, glob, house, settings, now=NOW + timedelta(hours=1)).deliveries) == 1


@pytest.mark.parametrize(
    ("start", "end", "clock", "quiet"),
    [("22:00", "07:00", "23:30", True), ("22:00", "07:00", "06:59", True), ("22:00", "07:00", "07:00", False),
     ("22:00", "07:00", "12:00", False), ("01:00", "05:00", "03:00", True), ("08:00", "08:00", "08:00", False)],
)
def test_quiet_window_wraps_midnight(start, end, clock, quiet):
    hour, minute = map(int, clock.split(":"))
    local = datetime(2026, 6, 10, hour, minute, tzinfo=TZ)
    assert in_quiet_hours(AutomationSettings(quiet_start=start, quiet_end=end), local) is quiet


def test_default_quiet_hours_are_the_developer_default():
    assert in_quiet_hours(AutomationSettings(), datetime(2026, 6, 10, 23, 0, tzinfo=TZ))
    assert not in_quiet_hours(AutomationSettings(), datetime(2026, 6, 10, 12, 0, tzinfo=TZ))


def test_at_most_the_cap_is_sent_per_run(world):
    entry, glob, house = world
    for i in range(MAX_MESSAGES_PER_RUN + 2):
        _reminder(entry, name=f"r{i}", due=NOW - timedelta(hours=i + 1))
    result = _run(entry, glob, house, _settings())
    assert len(result.deliveries) == MAX_MESSAGES_PER_RUN
    assert sum(r.status == "deferred" for r in result.rows) == 2


def _planted(entry, house, **planned):
    spot = entry.add(Spot(name="Tower", greenhouse_id=house.id))
    slot = entry.add(Slot(spot_id=spot.id))
    planting = entry.add(Planting(name="Tomato", crop_id="crop:x", status=PlantingStatus.ACTIVE, **planned))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - timedelta(days=5)))
    return planting


def test_planned_step_respects_the_lead_time(world):
    entry, glob, house = world
    _planted(entry, house, planned_first_harvest=NOW + timedelta(days=2))
    assert _run(entry, glob, house, _settings()).deliveries == ()  # developer default lead: 1 day
    result = _run(entry, glob, house, _settings(kinds={"planned_step": KindSetting(lead_days=3)}))
    assert [(d.kind, d.message_key, d.data["planting"]) for d in result.deliveries] == [
        ("planned_step", "auto_first_harvest", "Tomato")
    ]


def test_tank_change_from_the_last_recorded_change(world):
    entry, glob, house = world
    circuit = entry.add(Circuit(name="Main", tank_change_interval_days=14))
    entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.TANK_CHANGE, time=NOW - timedelta(days=13, hours=12)))
    result = _run(entry, glob, house, _settings())
    assert [(d.kind, d.data["circuit"]) for d in result.deliveries] == [("tank_change", "Main")]
    assert result.deliveries[0].key.startswith(f"tank_change:{circuit.id}:")


def _tank_forecast(circuit, days):
    return {circuit.id: Result.estimated((TankForecast(days, 20.0, 5.0, None, ""),), ["test"])}


def test_tank_empty_is_one_episode_until_the_tank_is_refilled(world):
    entry, glob, house = world
    circuit = entry.add(Circuit(name="Main"))
    far = _run(entry, glob, house, _settings(), measured=Measured(tank_forecasts=_tank_forecast(circuit, 10)))
    assert far.deliveries == ()
    near = _run(entry, glob, house, _settings(), measured=Measured(tank_forecasts=_tank_forecast(circuit, 2)))
    assert [(d.kind, d.data["days"]) for d in near.deliveries] == [("tank_empty", 2.0)]
    markers = apply_sent({}, near, {d.key: d.targets for d in near.deliveries}, NOW)
    still = _run(entry, glob, house, _settings(), markers=markers, measured=Measured(tank_forecasts=_tank_forecast(circuit, 1.5)))
    assert still.deliveries == ()
    refilled = _run(entry, glob, house, _settings(), markers=markers, measured=Measured(tank_forecasts=_tank_forecast(circuit, 12)))
    assert refilled.clear_keys == (f"tank_empty:{circuit.id}:circuit",)


def test_unknown_measurement_keeps_markers_and_is_named(world):
    entry, glob, house = world
    circuit = entry.add(Circuit(name="Main"))
    markers = {f"tank_empty:{circuit.id}:circuit": DeliveryMarker(kind="tank_empty", sent_at=NOW, targets=(PHONE,))}
    result = _run(entry, glob, house, _settings(), markers=markers,
                  measured=Measured(tank_forecasts={circuit.id: Result.unknown("no level reading")}))
    assert result.clear_keys == ()
    assert any("no level reading" in n for n in result.notes)


def test_fertilizer_used_up(world):
    entry, glob, house = world
    circuit = entry.add(Circuit(name="Main"))
    fert = glob.add(Fertilizer(name="Grow A", stock_ml=100.0))
    glob.add(Recipe(name="r", circuit_id=circuit.id, items=(RecipeItem(fertilizer_id=fert.id, ml_per_l=1.0),)))
    assert _run(entry, glob, house, _settings()).deliveries == ()  # stock left: nothing to say
    entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.DOSING, time=NOW, fertilizer_ml={fert.id: 100.0}))
    result = _run(entry, glob, house, _settings())
    assert [(d.kind, d.data["fertilizer"]) for d in result.deliveries] == [("fertilizer_empty", "Grow A")]


def test_watchdog_escalates_with_missed_cycles_and_rearms_when_water_flows(world):
    entry, glob, house = world
    circuit = entry.add(Circuit(name="Main"))
    spot = entry.add(Spot(name="Tower 1", greenhouse_id=house.id))

    def finding(ok, level):
        return Measured(watchdog={(circuit.id, spot.id): Result.estimated(WatchdogFinding(circuit.id, spot.id, ok, level), ["test"])})

    first = _run(entry, glob, house, _settings(), measured=finding(False, 1))
    assert [(d.message_key, d.level, d.data["spot"]) for d in first.deliveries] == [("auto_watchdog", 1, "Tower 1")]
    markers = apply_sent({}, first, {d.key: d.targets for d in first.deliveries}, NOW)
    assert _run(entry, glob, house, _settings(), markers=markers, measured=finding(False, 1)).deliveries == ()
    worse = _run(entry, glob, house, _settings(), markers=markers, measured=finding(False, 2))
    assert [d.level for d in worse.deliveries] == [2]
    ok = _run(entry, glob, house, _settings(), markers=markers, measured=finding(True, 0))
    assert ok.clear_keys == (f"watchdog:{circuit.id}:{spot.id}",)


def _risk(level, fired=()):
    return Measured(disease=Result.estimated(DiseaseRisk(greenhouse_id="g", level=level, findings=(), fired=fired, unknown=()), ["test"]))


def test_disease_risk_high_after_watch_is_sent_again(world):
    entry, glob, house = world
    watch = _run(entry, glob, house, _settings(), measured=_risk("watch", ("rh_high_watch",)))
    assert [d.message_key for d in watch.deliveries] == ["auto_disease_watch"]
    markers = apply_sent({}, watch, {d.key: d.targets for d in watch.deliveries}, NOW)
    high = _run(entry, glob, house, _settings(), markers=markers, measured=_risk("high", ("rh_high",)))
    assert [d.message_key for d in high.deliveries] == ["auto_disease_high"]
    none = _run(entry, glob, house, _settings(), markers=markers, measured=_risk("none"))
    assert none.clear_keys == ("disease_risk",)


def _season(changed, target="mode:transition", current=None):
    rec = SeasonRecommendation(season_mode_id=target, reasons=(), season_mode_name="Transition", current_mode_id=current, changed=changed)
    return Measured(season=Result.estimated(rec, ["test"]))


def test_season_recommendation_change_is_sent_once_and_cleared_when_it_agrees(world):
    entry, glob, house = world
    first = _run(entry, glob, house, _settings(), measured=_season(True))
    assert [(d.message_key, d.data["mode"]) for d in first.deliveries] == [("auto_season_mode", "Transition")]
    markers = apply_sent({}, first, {d.key: d.targets for d in first.deliveries}, NOW)
    assert _run(entry, glob, house, _settings(), markers=markers, measured=_season(True)).deliveries == ()
    # Stage D2: a recommendation is used only for the mode it was made for, so the agreeing one follows the switch.
    switched = entry.update(dataclasses.replace(house, season_mode_id="mode:transition"))
    agreed = _run(entry, glob, switched, _settings(), markers=markers, measured=_season(False, current="mode:transition"))
    assert agreed.clear_keys == ("season:-:mode:transition",)


def test_stale_time_bound_markers_are_pruned_after_the_retention(world):
    entry, glob, house = world
    old = {"reminder:gone:2026-01-01T00:00:00+00:00": DeliveryMarker(kind="interval_reminder", sent_at=NOW - timedelta(days=90))}
    recent = {"reminder:gone2:2026-06-01T00:00:00+00:00": DeliveryMarker(kind="interval_reminder", sent_at=NOW - timedelta(days=5))}
    result = _run(entry, glob, house, _settings(), markers={**old, **recent})
    assert result.clear_keys == tuple(old)


def test_settings_validation():
    with pytest.raises(ValidationFailed) as err:
        AutomationSettings(default_channels=("light.lamp",)).validate()
    assert err.value.translation_key == "channel_invalid"
    with pytest.raises(ValidationFailed) as err:
        AutomationSettings(kinds={"nope": KindSetting()}).validate()
    assert err.value.translation_key == "automation_kind_unknown"
    with pytest.raises(ValidationFailed) as err:
        AutomationSettings(kinds={"tank_empty": KindSetting(lead_days=-1)}).validate()
    assert err.value.translation_key == "lead_days_invalid"
    with pytest.raises(ValidationFailed) as err:
        AutomationSettings(quiet_start="25:00").validate()
    assert err.value.translation_key == "clock_invalid"
    AutomationSettings(default_channels=(PHONE, TODO), kinds={k.value: KindSetting() for k in AutomationKind}).validate()


def test_new_records_survive_a_round_trip_and_an_older_reader():
    entry = Repository(ENTRY_KINDS)
    entry.add(AutomationSettings(enabled=True, default_channels=(PHONE,), kinds={"tank_empty": KindSetting(lead_days=2, channels=(TODO,))}))
    entry.add(DeliveryLog(markers={"disease_risk": DeliveryMarker(kind="disease_risk", sent_at=NOW, level=2, targets=(PHONE,))}))
    entry.add(SeasonModeChange(greenhouse_id="g", to_mode_id="mode:x", at=NOW))
    entry.add(SeasonChecklistRound(greenhouse_id="g", direction="in", started_at=NOW, done={"test_run": NOW}))
    document = json.loads(json.dumps(entry.to_document()))
    again = Repository.from_document(document, ENTRY_KINDS)
    assert again.to_document() == entry.to_document()
    # A reader that does not know the new kinds (an older version) keeps them unchanged and writes them back.
    old_kinds = tuple(k for k in ENTRY_KINDS if k not in (AutomationSettings, DeliveryLog, SeasonModeChange, SeasonChecklistRound))
    older = Repository.from_document(json.loads(json.dumps(document)), old_kinds)
    back = Repository.from_document(json.loads(json.dumps(older.to_document())), ENTRY_KINDS)
    assert back.to_document()["records"] == entry.to_document()["records"]


def test_checklist_reads_the_open_round_and_a_reset_round_is_history(world):
    entry, glob, house = world
    module = ALL_MODULES["C"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    assert [i.done for i in module.season_checklist(house.id, "in").value] == [False, False, False]
    current = entry.add(SeasonChecklistRound(greenhouse_id=house.id, direction="in", started_at=NOW, done={"test_run": NOW}))
    items = {i.key: i for i in module.season_checklist(house.id, "in").value}
    assert items["test_run"].done and items["test_run"].done_at == NOW
    assert not items["empty_and_clean_tanks"].done
    assert not any(i.done for i in module.season_checklist(house.id, "out").value)  # rounds are per direction
    import dataclasses

    entry.update(dataclasses.replace(current, archived=True))
    assert not any(i.done for i in module.season_checklist(house.id, "in").value)

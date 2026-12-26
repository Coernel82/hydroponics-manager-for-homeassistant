"""Module F (reminders): due calculation, mark done and phase tasks on a real repository."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.crops import CareRule, Crop
from custom_components.hydroponics_manager.core.model.planting import Planting, PlantingEvent, PlantingEventKind
from custom_components.hydroponics_manager.core.model.reminder import (
    EscalationStep,
    Reminder,
    ReminderTrigger,
    TriggerKind,
)
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def world():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    module = ALL_MODULES["F"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, glob


def _interval(entry, name, days, **kw):
    return entry.add(Reminder(name=name, trigger=ReminderTrigger(kind=TriggerKind.INTERVAL, interval_days=days), **kw))


def test_due_by_next_due_and_by_last_done(world):
    module, entry, _ = world
    a = _interval(entry, "tank", 14, next_due=NOW - timedelta(days=1))
    b = _interval(entry, "probe", 7, last_done=NOW - timedelta(days=8))
    _interval(entry, "later", 7, next_due=NOW + timedelta(hours=1))
    result = module.list_due(NOW)
    assert result.status is ResultStatus.VALID
    assert [d.reminder_id for d in result.value] == [a.id, b.id]  # most overdue first


def test_reminder_without_start_point_is_skipped_and_named(world):
    module, entry, _ = world
    _interval(entry, "never", 7)
    result = module.list_due(NOW)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value == ()
    assert any("never" in a for a in result.assumptions)


def test_phase_and_state_reminders_are_not_evaluated(world):
    module, entry, _ = world
    entry.add(Reminder(name="ph", trigger=ReminderTrigger(kind=TriggerKind.PHASE)))
    entry.add(Reminder(name="st", trigger=ReminderTrigger(kind=TriggerKind.STATE, state_above=1.0)))
    result = module.list_due(NOW)
    assert result.status is ResultStatus.ESTIMATED
    assert len(result.assumptions) == 2


def test_disabled_and_archived_are_ignored(world):
    module, entry, _ = world
    _interval(entry, "off", 7, next_due=NOW - timedelta(days=1), enabled=False)
    gone = _interval(entry, "gone", 7, next_due=NOW - timedelta(days=1))
    entry.archive(type(gone), gone.id)
    assert module.list_due(NOW).value == ()


def test_escalation_level_counts_passed_steps(world):
    module, entry, _ = world
    _interval(
        entry,
        "esc",
        7,
        next_due=NOW - timedelta(hours=30),
        escalation=(EscalationStep(after_hours=0, recipient="a"), EscalationStep(after_hours=24, recipient="b"), EscalationStep(after_hours=48, recipient="c")),
    )
    assert module.list_due(NOW).value[0].escalation_level == 2


def test_mark_done_sets_last_done_and_next_due(world):
    module, entry, _ = world
    r = _interval(entry, "tank", 14, next_due=NOW - timedelta(days=1))
    result = module.mark_done(r.id, NOW)
    assert result.status is ResultStatus.VALID
    assert result.value == NOW + timedelta(days=14)
    stored = entry.get(Reminder, r.id)
    assert stored.last_done == NOW and stored.next_due == NOW + timedelta(days=14)
    assert module.list_due(NOW).value == ()


def test_mark_done_unknown_for_missing_and_state_reminders(world):
    module, entry, _ = world
    assert module.mark_done("nope", NOW).status is ResultStatus.UNKNOWN
    s = entry.add(Reminder(name="st", trigger=ReminderTrigger(kind=TriggerKind.STATE, state_above=1.0)))
    assert module.mark_done(s.id, NOW).status is ResultStatus.UNKNOWN
    assert entry.get(Reminder, s.id).last_done is None


def test_mark_done_of_a_phase_reminder_stores_last_done(world):
    """Stage D2 (developer decision 30, to-do list): a phase reminder can be marked done; before it was unknown."""
    module, entry, _ = world
    p = entry.add(Reminder(name="ph", trigger=ReminderTrigger(kind=TriggerKind.PHASE)))
    result = module.mark_done(p.id, NOW)
    assert result.status is ResultStatus.ESTIMATED and result.value == NOW
    stored = entry.get(Reminder, p.id)
    assert stored.last_done == NOW and stored.next_due is None


def _phase_world(world, *, with_change=True, care_key="pollination_help"):
    module, entry, glob = world
    crop = glob.add(Crop(name="Tomato", scientific_name="Solanum lycopersicum", care_rules=(CareRule(key="pollination_help", text="t"),)))
    planting = entry.add(Planting(name="T1", crop_id=crop.id))
    if with_change:
        entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.PHASE_CHANGE, phase_id="flowering", time=NOW - timedelta(days=3)))
        entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.PHASE_CHANGE, phase_id="growth", time=NOW - timedelta(days=30)))
    entry.add(Reminder(name="pollinate", trigger=ReminderTrigger(kind=TriggerKind.PHASE, crop_id=crop.id, phase_id="flowering", care_rule=care_key)))
    entry.add(Reminder(name="other phase", trigger=ReminderTrigger(kind=TriggerKind.PHASE, crop_id=crop.id, phase_id="growth", care_rule=care_key)))
    return module, planting


def test_phase_task_for_current_phase_only(world):
    module, planting = _phase_world(world)
    result = module.derive_phase_tasks(planting.id, NOW)
    assert result.status is ResultStatus.ESTIMATED
    assert len(result.value) == 1
    assert result.value[0].care_rule == "pollination_help"
    assert result.value[0].due == NOW - timedelta(days=3)


def test_phase_task_unknown_without_phase_change_or_planting(world):
    module, planting = _phase_world(world, with_change=False)
    assert module.derive_phase_tasks(planting.id, NOW).status is ResultStatus.UNKNOWN
    assert module.derive_phase_tasks("nope", NOW).status is ResultStatus.UNKNOWN


def test_phase_task_ignores_unknown_care_rule(world):
    module, planting = _phase_world(world, care_key="missing")
    assert module.derive_phase_tasks(planting.id, NOW).value == ()


class _Recorder:
    """Fake notifier that records calls and answers per target."""

    def __init__(self, answers=None):
        self.calls = []
        self.answers = answers or {}

    def notify(self, target, message_key, data):
        self.calls.append((target, message_key, data))
        return self.answers.get(target, Result.valid(True))


def _deliver_world(world, notifier):
    module, entry, glob = world
    module.context.interfaces.notifier = notifier
    return module, entry


def test_deliver_sends_to_notify_target_and_todo_list(world):
    notifier = _Recorder()
    module, entry = _deliver_world(world, notifier)
    r = _interval(entry, "tank", 14, next_due=NOW - timedelta(days=1), notify_target="mobile_app_x", todo_entity_id="todo.garden")
    result = module.deliver(r.id, NOW)
    assert result.status is ResultStatus.VALID and result.value is True
    assert [c[0] for c in notifier.calls] == ["mobile_app_x", "todo.garden"]
    assert notifier.calls[0][1] == "reminder_due"
    assert notifier.calls[0][2]["name"] == "tank" and notifier.calls[0][2]["level"] == 0


def test_deliver_adds_recipients_of_passed_escalation_steps(world):
    notifier = _Recorder()
    module, entry = _deliver_world(world, notifier)
    r = _interval(
        entry, "tank", 14, next_due=NOW - timedelta(hours=30), notify_target="a",
        escalation=(EscalationStep(after_hours=24, recipient="b"), EscalationStep(after_hours=72, recipient="c")),
    )
    module.deliver(r.id, NOW)
    assert [c[0] for c in notifier.calls] == ["a", "b"]
    assert notifier.calls[0][1] == "reminder_escalated" and notifier.calls[0][2]["level"] == 1


def test_deliver_without_target_sends_nothing_and_is_unknown(world):
    notifier = _Recorder()
    module, entry = _deliver_world(world, notifier)
    r = _interval(entry, "tank", 14, next_due=NOW)
    assert module.deliver(r.id, NOW).status is ResultStatus.UNKNOWN
    assert notifier.calls == []


def test_deliver_with_dummy_notifier_is_unknown(world):
    module, entry, _ = world
    r = _interval(entry, "tank", 14, next_due=NOW, notify_target="a")
    result = module.deliver(r.id, NOW)
    assert result.status is ResultStatus.UNKNOWN
    assert "not_implemented:notifier" in result.causes


def test_deliver_unknown_for_missing_archived_or_disabled(world):
    notifier = _Recorder()
    module, entry = _deliver_world(world, notifier)
    off = _interval(entry, "off", 7, next_due=NOW, notify_target="a", enabled=False)
    assert module.deliver("nope", NOW).status is ResultStatus.UNKNOWN
    assert module.deliver(off.id, NOW).status is ResultStatus.UNKNOWN
    assert notifier.calls == []


def test_deliver_failing_target_propagates(world):
    notifier = _Recorder({"b": Result.unknown("offline"), "c": Result.valid(False)})
    module, entry = _deliver_world(world, notifier)
    r = _interval(entry, "tank", 14, next_due=NOW, notify_target="a", todo_entity_id="b")
    assert module.deliver(r.id, NOW).status is ResultStatus.UNKNOWN
    r2 = _interval(entry, "t2", 14, next_due=NOW, notify_target="c")
    assert module.deliver(r2.id, NOW).status is ResultStatus.UNKNOWN


def test_deliver_phase_reminder_names_level_assumption(world):
    notifier = _Recorder()
    module, entry = _deliver_world(world, notifier)
    r = entry.add(Reminder(name="ph", trigger=ReminderTrigger(kind=TriggerKind.PHASE), notify_target="a"))
    result = module.deliver(r.id, NOW)
    assert result.status is ResultStatus.ESTIMATED and len(notifier.calls) == 1

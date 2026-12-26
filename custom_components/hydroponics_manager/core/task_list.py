"""The own to-do list "Hydroponics tasks" of a greenhouse (developer decision 30; pure, no Home Assistant).

Its items are of two sources:

- **tasks**: the occurrences of the automatic reminders (``core/automation.py``) derived from the stored data that are
  due now: the kind is switched on, its lead time is reached, a condition is active, and the item was not acknowledged.
  They need no delivery: the list shows what the integration knows by itself.
- **messages**: alarms from sensor readings (tank empty soon, irrigation watchdog, disease risk, season recommendation)
  that the automatic delivery sent to this list as a channel (``TaskListState.messages``). One leaves the list when it
  is ticked or when the delivery decides that its condition is over.

Ticking an item marks it done where the integration knows what "done" means without further input, otherwise it
acknowledges it:

- interval and phase reminders: marked done (``RemindersModule.mark_done``, the same path as the service
  ``mark_reminder_done`` and the done button of the companion app);
- the confirmation of a planned start: confirmed at the planned start (the owner's default; a planting of an older
  version without a start kind is refused, its start kind is chosen in the panel);
- a step of the planting assistant's plan (stage W2-B): confirmed like the service ``confirm_assistant_step`` without a
  time (``assistant.confirm_step``): the start step at the planned start, any other step at its due day; a harvest
  step records no amount (a tick has none);
- every other item (planned steps, tank change, probe calibration, fertilizer to reorder, season switch, messages):
  acknowledged. A tank change or a calibration is not recorded from a tick: a tick has no time of the event, no amounts
  and no EC (the EC drift counts from the EC recorded with the tank change); they are recorded in the panel.

An acknowledged task stays hidden until it comes back at a higher level or as a new occurrence (a new due time, or a new
episode of a condition after the condition was over).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .automation import Derived, Occurrence, PlanRow, kind_setting, lead_days
from .automation_defaults import MARKER_RETENTION_DAYS
from .model.automation import AutomationKind, AutomationSettings, TaskDismissal, TaskListState, TaskMessage

__all__ = [
    "TICK_ACKNOWLEDGE", "TICK_CONFIRM_START", "TICK_CONFIRM_STEP", "TICK_MARK_DONE", "TaskItem", "acknowledge", "open_tasks", "prune_dismissed",
    "store_message", "sync_messages", "tick_action",
]  # fmt: skip

#: What ticking an item does.
TICK_MARK_DONE = "mark_done"
TICK_CONFIRM_START = "confirm_start"
TICK_ACKNOWLEDGE = "acknowledge"
TICK_CONFIRM_STEP = "confirm_step"


@dataclass(frozen=True, slots=True)
class TaskItem:
    """One open item of the to-do list. ``uid`` is the key of its occurrence; ``action`` is what a tick does.

    ``message`` marks an alarm the delivery put into the list (``TaskListState.messages``).
    """

    uid: str
    kind: str
    message_key: str
    data: dict[str, Any]
    due: datetime | None
    level: int
    action: str
    subject_id: str | None
    message: bool = False


def tick_action(occurrence: Occurrence) -> str:
    """What ticking the item of ``occurrence`` does (``mark_done``, ``confirm_start``, ``confirm_step`` or ``acknowledge``)."""
    if occurrence.kind in (AutomationKind.INTERVAL_REMINDER, AutomationKind.PHASE_CARE) and occurrence.subject_id:
        return TICK_MARK_DONE
    if occurrence.kind == AutomationKind.PLANNED_STEP and occurrence.message_key == "auto_confirm_start" and occurrence.subject_id:
        return TICK_CONFIRM_START
    if occurrence.kind == AutomationKind.ASSISTANT_STEP and occurrence.subject_id and occurrence.data.get("plan_id"):
        return TICK_CONFIRM_STEP
    return TICK_ACKNOWLEDGE


def _due(occurrence: Occurrence, settings: AutomationSettings | None, now: datetime) -> bool:
    lead = lead_days(settings, occurrence.kind) or 0.0
    return occurrence.active and (occurrence.due is None or now >= occurrence.due - timedelta(days=lead))


def open_tasks(
    derived: Derived, settings: AutomationSettings | None, now: datetime, state: TaskListState | None
) -> tuple[TaskItem, ...]:
    """The items of the to-do list at ``now``.

    Tasks: due occurrences of ``derived`` (derived from stored data) of switched-on kinds that are not acknowledged at
    their level. Messages: the stored alarms of switched-on kinds whose key is not a task already.
    """
    dismissed: Mapping[str, TaskDismissal] = state.dismissed if state is not None else {}
    messages: Mapping[str, TaskMessage] = state.messages if state is not None else {}
    items: list[TaskItem] = []
    for occ in derived.occurrences:
        if occ.measured or not kind_setting(settings, occ.kind).enabled or not _due(occ, settings, now):
            continue
        gone = dismissed.get(occ.key)
        if gone is not None and gone.level >= occ.level:
            continue
        items.append(TaskItem(occ.key, occ.kind, occ.message_key, occ.data, occ.due, occ.level, tick_action(occ), occ.subject_id))
    tasks = {item.uid for item in items}
    for key, msg in messages.items():
        if key in tasks or not kind_setting(settings, msg.kind).enabled:
            continue
        items.append(TaskItem(key, msg.kind, msg.message_key, dict(msg.data), msg.at, msg.level, TICK_ACKNOWLEDGE, None, True))
    items.sort(key=lambda item: (item.due or now, item.uid))
    return tuple(items)


def acknowledge(dismissed: Mapping[str, TaskDismissal], item: TaskItem, now: datetime) -> dict[str, TaskDismissal]:
    """The acknowledgements after ticking the task ``item`` (hidden up to its current level)."""
    return {**dismissed, item.uid: TaskDismissal(kind=item.kind, level=item.level, at=now)}


def prune_dismissed(dismissed: Mapping[str, TaskDismissal], derived: Derived) -> dict[str, TaskDismissal]:
    """The acknowledgements that still matter: kept while their occurrence is derived and active.

    Dropped when the condition is over (a new episode shows again) or the occurrence is gone (done, a new due time, the
    record archived, its module switched off).
    """
    active = {occ.key for occ in derived.occurrences if occ.active}
    return {key: gone for key, gone in dismissed.items() if key in active}


def store_message(
    messages: Mapping[str, TaskMessage], key: str, kind: str, message_key: str, data: Mapping[str, Any], level: int, now: datetime
) -> dict[str, TaskMessage]:
    """The messages after the delivery of an alarm to the list (a second delivery of the key replaces the first)."""
    plain = {k: v for k, v in data.items() if isinstance(v, str | int | float | bool) or v is None}
    return {**messages, key: TaskMessage(kind=kind, message_key=message_key, data=plain, level=level, at=now)}


def sync_messages(
    messages: Mapping[str, TaskMessage], rows: Iterable[PlanRow], clear_keys: Iterable[str], now: datetime
) -> dict[str, TaskMessage]:
    """The messages after a delivery run: a condition decided to be over leaves the list, a current one is updated.

    ``rows`` are the planned occurrences of the run (only kinds read in this run appear); an alarm that a run does not
    see any more stays at most ``MARKER_RETENTION_DAYS`` (developer default) after it was put into the list.
    """
    cleared = set(clear_keys)
    current = {row.key: row for row in rows}
    kept: dict[str, TaskMessage] = {}
    for key, msg in messages.items():
        if key in cleared:
            continue
        row = current.get(key)
        if row is None:
            if msg.at is not None and now - msg.at > timedelta(days=MARKER_RETENTION_DAYS):
                continue
            kept[key] = msg
        elif row.status == "ok":
            continue  # the condition is over
        else:
            plain = {k: v for k, v in row.data.items() if isinstance(v, str | int | float | bool) or v is None}
            kept[key] = TaskMessage(kind=msg.kind, message_key=row.message_key, data=plain, level=row.level, at=msg.at)
    return kept

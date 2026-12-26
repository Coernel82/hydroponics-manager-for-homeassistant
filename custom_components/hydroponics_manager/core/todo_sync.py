"""Sync-back from external to-do lists (stage C2, open item 14 of ``docs/SPEC_GAP.md``): an interval reminder that the opt-in
automatic delivery put into another Home Assistant to-do list (``todo.add_item``) is marked done here when the user ticks it there.

Pure Python. Home Assistant gives no item id across lists, so an item is recognised by:

1. the marker the integration put into the item's description (``marker``), when the list supports descriptions (the marker
   names one occurrence, so a ticked copy counts even when an escalation added a second item with the same marker); else
2. its summary (the text the integration sent), but only when exactly one tracked reminder of that list has this summary AND
   exactly one item of the list has it.

Anything else is ambiguous: nothing is marked done, and the result names the item (``reminders.todo_sync_ambiguous``). An item that is no
longer on the list (deleted, or the list dropped ticked items) is never taken for "done": its record is dropped. Only interval
reminders are tracked (the same ones that get the "done" button of a companion-app notification): their due time tells whether a
tick still belongs to the current occurrence.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from .model.automation import ExternalTodoItem
from .texts import Note, note

#: The first part of the marker written into an item's description.
MARKER_PREFIX = "hydroponics_manager"
#: Status values of a Home Assistant to-do item.
COMPLETED = "completed"
NEEDS_ACTION = "needs_action"
#: Developer default: a tracked item is forgotten after this many days (as the delivery markers are).
KEEP = timedelta(days=60)


def marker(entry_id: str, reminder_id: str, due_stamp: int) -> str:
    """The marker of one delivered occurrence (entry, reminder, due time as unix seconds)."""
    return f"{MARKER_PREFIX}:{entry_id}:{reminder_id}:{due_stamp}"


def record_key(target: str, reminder_id: str, due_stamp: int) -> str:
    """The key of a tracked item in ``TaskListState.external``."""
    return f"{target}|{reminder_id}|{due_stamp}"


@dataclass(frozen=True, slots=True)
class ListItem:
    """An item of an external to-do list as ``todo.get_items`` returns it."""

    summary: str
    status: str
    description: str | None = None


@dataclass(frozen=True, slots=True)
class SyncMatch:
    """A tracked item that was ticked on its list: mark its reminder done (``by`` = ``marker`` or ``summary``)."""

    key: str
    reminder_id: str
    due_stamp: int
    by: str


@dataclass(frozen=True, slots=True)
class SyncResult:
    """What one read of a list gives: the ticked items, the keys of items no longer on the list, the ambiguous ones (notes)."""

    matches: tuple[SyncMatch, ...] = ()
    gone: tuple[str, ...] = ()
    ambiguous: tuple[Note, ...] = ()


def items_from_response(rows: object) -> list[ListItem]:
    """The items of a ``todo.get_items`` answer for one entity (``{"items": [...]}``); unreadable rows are left out."""
    raw = rows.get("items") if isinstance(rows, Mapping) else None
    out: list[ListItem] = []
    for row in raw if isinstance(raw, list) else ():
        if isinstance(row, Mapping) and isinstance(row.get("summary"), str) and isinstance(row.get("status"), str):
            description = row.get("description")
            out.append(ListItem(row["summary"], row["status"], description if isinstance(description, str) else None))
    return out


def _same(a: str, b: str) -> bool:
    return a.strip() == b.strip()


def match_list(records: Mapping[str, ExternalTodoItem], target: str, items: Sequence[ListItem]) -> SyncResult:
    """Match the tracked items of the list ``target`` against its current ``items`` (see the module docstring)."""
    mine = {key: r for key, r in records.items() if r.target == target}
    matches: list[SyncMatch] = []
    gone: list[str] = []
    ambiguous: list[Note] = []
    for key, record in mine.items():
        by_marker = [i for i in items if record.marker and i.description and record.marker in i.description]
        if by_marker:
            if any(i.status == COMPLETED for i in by_marker):
                matches.append(SyncMatch(key, record.reminder_id, record.due_stamp, "marker"))
            continue
        same = [i for i in items if _same(i.summary, record.summary)]
        sharing = [r for r in mine.values() if _same(r.summary, record.summary)]
        if not same:
            gone.append(key)  # deleted, or the list dropped it: never taken for done
            continue
        if len(same) == 1 and len(sharing) == 1:
            if same[0].status == COMPLETED:
                matches.append(SyncMatch(key, record.reminder_id, record.due_stamp, "summary"))
            continue
        if any(i.status == COMPLETED for i in same):
            ambiguous.append(note("reminders.todo_sync_ambiguous", summary=record.summary, target=target, items=len(same), reminders=len(sharing)))
    return SyncResult(tuple(matches), tuple(gone), tuple(dict.fromkeys(ambiguous)))


def prune(records: Mapping[str, ExternalTodoItem], now: datetime, keep: timedelta = KEEP) -> dict[str, ExternalTodoItem]:
    """The tracked items without those sent longer ago than ``keep``."""
    return {k: r for k, r in records.items() if r.sent_at is None or now - r.sent_at <= keep}

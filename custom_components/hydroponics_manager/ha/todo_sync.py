"""Sync-back from external to-do lists on Home Assistant (stage C2): read the lists the automatic delivery wrote to and mark a
reminder done when its item was ticked there (``core/todo_sync.py`` decides).

Read only towards the lists: the one call is ``todo.get_items``; nothing is added, changed or deleted on a list here. It runs inside
the scheduler run of the automatic delivery (opt-in, module F), also in quiet hours (reading sends nothing). A reminder is marked
done only while the due time it was sent for is still the current one (as the companion app's "done" button); an ambiguous item
is never marked, it is logged once and kept in the status of the delivery.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.todo import TodoListEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from ..const import LOGGER
from ..core import todo_sync
from ..core.model.automation import ExternalTodoItem


def supports_description(hass: HomeAssistant, target: str) -> bool:
    """True when the to-do list ``target`` takes a description on its items (feature ``SET_DESCRIPTION_ON_ITEM``)."""
    state = hass.states.get(target)
    features = (getattr(state, "attributes", None) or {}).get("supported_features") or 0
    try:
        return bool(int(features) & TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM)
    except (TypeError, ValueError):
        return False


async def async_read_items(hass: HomeAssistant, target: str) -> list[todo_sync.ListItem] | None:
    """All items (open and ticked) of the list ``target``; ``None`` when the list is missing or cannot be read."""
    if hass.states.get(target) is None:
        return None
    try:
        response = await hass.services.async_call(
            "todo", "get_items", {"status": [todo_sync.NEEDS_ACTION, todo_sync.COMPLETED]}, target={"entity_id": target},
            blocking=True, return_response=True,
        )  # fmt: skip
    except HomeAssistantError as error:
        LOGGER.debug("The to-do list %s could not be read for the sync-back: %s", target, error)
        return None
    rows = response.get(target) if isinstance(response, dict) else None
    return todo_sync.items_from_response(rows)


async def async_sync(
    hass: HomeAssistant, records: dict[str, ExternalTodoItem], now: datetime
) -> tuple[list[todo_sync.SyncMatch], set[str], list[Any], set[str]]:
    """Read every list with a tracked item once and match it. Returns the ticked items, the keys to drop (gone or ticked), the
    ambiguous notes, and the lists that could not be read (their records are kept)."""
    matches: list[todo_sync.SyncMatch] = []
    drop: set[str] = set()
    ambiguous: list[Any] = []
    unread: set[str] = set()
    for target in sorted({r.target for r in records.values()}):
        items = await async_read_items(hass, target)
        if items is None:
            unread.add(target)
            continue
        result = todo_sync.match_list(records, target, items)
        matches.extend(result.matches)
        drop.update(result.gone)
        drop.update(m.key for m in result.matches)
        ambiguous.extend(result.ambiguous)
    del now
    return matches, drop, ambiguous, unread

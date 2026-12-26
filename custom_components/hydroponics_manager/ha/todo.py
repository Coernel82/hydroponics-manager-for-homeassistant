"""To-do platform: the own to-do list "Hydroponics tasks" of a greenhouse (developer decision 30, module F).

One list per greenhouse entry while module F is switched on (developer decision 21: the entities of a switched-off module
disappear); a heat-system entry has none. Its items are the due reminders and tasks the integration knows and the
alarms the automatic delivery sent to it as a channel (``core/task_list.py``). Ticking an item marks it done (interval
and phase reminders: the same path as the service ``mark_reminder_done`` and the companion app's button), confirms a
planned start at the planned day, or acknowledges it. Renaming, unticking, adding, moving or deleting items is not
offered. The list refreshes on every change of the entry's data and every ``TASK_LIST_REFRESH_MIN`` minutes (developer
default), because items become due with the passing time.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from ..const import DOMAIN, ENTRY_TYPE_GREENHOUSE, module_enabled, signal_entry_updated
from ..core.automation_defaults import TASK_LIST_REFRESH_MIN
from ..core.errors import DomainError
from ..core.task_list import TaskItem
from .automation import TASK_LIST_ATTRIBUTE, async_task_items, async_tick_task
from .data import HydroponicsConfigEntry
from .notifier import async_load_message_templates
from .services import _service_error, _to_service_error

PARALLEL_UPDATES = 0
SCAN_INTERVAL = timedelta(minutes=TASK_LIST_REFRESH_MIN)

#: Key of the list (translation key and unique-id suffix).
TASK_LIST_KEY = "tasks"


def task_list_unique_id(entry_id: str) -> str:
    """Unique id of the to-do list of a greenhouse entry."""
    return f"{entry_id}_{TASK_LIST_KEY}"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HydroponicsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the to-do list of a greenhouse entry while module F (reminders and tasks) is on."""
    if entry.runtime_data.entry_type != ENTRY_TYPE_GREENHOUSE or not module_enabled(entry.options, "F"):
        return
    async_add_entities([HydroponicsTaskList(entry)], update_before_add=True)


class HydroponicsTaskList(TodoListEntity):
    """The due reminders and tasks of one greenhouse; ticking an item marks it done.

    The due date and description features are declared only so that an update carrying an item's own fields back (the
    frontend's tick sends the whole item) passes the validation of Home Assistant; such fields are never stored. Only
    ticking (status completed) acts, every other update is refused.
    """

    _attr_has_entity_name = True
    _attr_translation_key = TASK_LIST_KEY
    _attr_supported_features = (
        TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
        | TodoListEntityFeature.SET_DUE_DATETIME_ON_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )
    _attr_should_poll = True

    def __init__(self, entry: HydroponicsConfigEntry) -> None:
        """Initialize the list of ``entry``."""
        self._entry = entry
        self._attr_unique_id = task_list_unique_id(entry.entry_id)
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})
        self._attr_todo_items = []
        self._items: dict[str, TaskItem] = {}
        self._templates: dict[str, str] | None = None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The entry id; the marker lets the automatic delivery and the panel recognise the own list as a channel."""
        return {"entry_id": self._entry.entry_id, TASK_LIST_ATTRIBUTE: True}

    async def async_added_to_hass(self) -> None:
        """Refresh whenever the data of the entry changes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, signal_entry_updated(self._entry.entry_id), self._async_data_changed)
        )

    @callback
    def _async_data_changed(self) -> None:
        self.async_schedule_update_ha_state(force_refresh=True)

    async def async_update(self) -> None:
        """Build the items from the stored data (no reading, no message sent)."""
        if self._templates is None:
            self._templates = await async_load_message_templates(self.hass)
        items = await async_task_items(self.hass, self._entry, dt_util.utcnow())
        self._items = {item.uid: item for item in items}
        self._attr_todo_items = [
            TodoItem(summary=self._summary(item), uid=item.uid, status=TodoItemStatus.NEEDS_ACTION, due=self._due(item.due))
            for item in items
        ]

    def _summary(self, item: TaskItem) -> str:
        """The text of the item: the translated message of the automatic reminders with its data."""
        template = (self._templates or {}).get(item.message_key)
        try:
            return template.format(**item.data) if template else item.uid
        except (KeyError, IndexError, ValueError):
            return item.uid

    @staticmethod
    def _due(due: datetime | None) -> datetime | None:
        return dt_util.as_local(due) if due is not None else None

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Tick an item: done, confirmed or acknowledged. Anything but ticking (rename, untick, a new due date) is refused.

        A tick is an update with status completed; its other fields (summary, due, description) are ignored, so a text
        that changed between showing and ticking (a higher escalation level) does not block it.
        """
        task = self._items.get(item.uid or "")
        if task is None:
            raise _service_error("task_list_item_gone", item=item.summary or "")
        if item.status != TodoItemStatus.COMPLETED:
            raise _service_error("task_list_tick_only")
        try:
            await async_tick_task(self.hass, self._entry, task, dt_util.utcnow())
        except DomainError as error:
            raise _to_service_error(error) from error
        await self.async_update()
        self.async_write_ha_state()

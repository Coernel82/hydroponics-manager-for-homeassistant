"""Stage C2 in the Home Assistant layer: the EMHASS view with module E off, the simulation mode as a dry run, the sync-back of a
ticked item from an external to-do list, and the empty-greenhouse flag of the heater control.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The pure parts are in ``tests/core/test_stage_c2.py``.
Generic entity ids only; every to-do and notify service is mocked; nothing here touches a live instance.
"""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.hydroponics_manager.const import CONF_SIMULATION_MODE
from custom_components.hydroponics_manager.ha.automation import async_run
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

type Call = Callable[..., Awaitable[Any]]

LIST = "todo.shopping"
SET_DESCRIPTION = 64  # TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
CREATE = 1


def _noon() -> datetime:
    return dt_util.utcnow().replace(hour=11, minute=0, second=0, microsecond=0)


async def _deliver_to_list(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, features: int) -> str:
    """A due interval reminder and delivery switched on to the external list ``LIST``."""
    hass.states.async_set(LIST, "0", {"supported_features": features})
    response = await call_service(
        "create_reminder",
        {"entry_id": greenhouse.entry_id, "name": "Clean filter", "interval_days": 14, "first_due": (min(_noon(), dt_util.utcnow()) - timedelta(hours=2)).isoformat()},
        response=True,
    )
    await call_service(
        "set_automation_settings",
        {"entry_id": greenhouse.entry_id, "enabled": True, "default_channels": [LIST], "quiet_start": "00:00", "quiet_end": "00:00"},
    )
    return response["reminder_id"]


async def test_the_emhass_view_opens_with_module_e_off_and_leaves_the_lights_out(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    hass.config_entries.async_update_entry(greenhouse, options={**greenhouse.options, "module_e": False})
    await hass.config_entries.async_reload(greenhouse.entry_id)
    await hass.async_block_till_done()
    out = await call_service("emhass_overview", {"entry_id": greenhouse.entry_id}, response=True)
    assert out["lights_module_enabled"] is False and out["heater_module_enabled"] is True and out["zones"] == []
    hass.config_entries.async_update_entry(greenhouse, options={**greenhouse.options, "module_e": False, "module_l": False})
    await hass.config_entries.async_reload(greenhouse.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError) as refused:
        await call_service("emhass_overview", {"entry_id": greenhouse.entry_id}, response=True)
    assert refused.value.translation_key == "module_disabled"


async def test_the_simulation_mode_sends_nothing_and_refuses_the_switching_actions(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    added = async_mock_service(hass, "todo", "add_item")
    await _deliver_to_list(hass, greenhouse, call_service, CREATE)
    hass.config_entries.async_update_entry(greenhouse, options={**greenhouse.options, CONF_SIMULATION_MODE: True})
    result = await async_run(hass, greenhouse, _noon())
    assert result["sent"] == 0 and added == []
    with pytest.raises(ServiceValidationError) as refused:
        await call_service("send_test_notification", {"entry_id": greenhouse.entry_id, "target": LIST}, response=True)
    assert refused.value.translation_key == "simulation_nothing_switched"
    settings = await call_service("get_automation_settings", {"entry_id": greenhouse.entry_id}, response=True)
    assert settings["simulation_mode"] is True
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert inventory["simulation_mode"] is True


async def test_a_tick_on_the_external_list_marks_the_reminder_done_by_its_marker(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    added = async_mock_service(hass, "todo", "add_item")
    reminder_id = await _deliver_to_list(hass, greenhouse, call_service, CREATE | SET_DESCRIPTION)
    first = await async_run(hass, greenhouse, _noon())
    assert first["sent"] == 1 and len(added) == 1
    marker = added[0].data["description"]
    assert marker.startswith(f"hydroponics_manager:{greenhouse.entry_id}:{reminder_id}:")
    summary = added[0].data["item"]
    async_mock_service(
        hass, "todo", "get_items",
        response={LIST: {"items": [{"summary": summary, "status": "completed", "uid": "1", "description": marker}]}},
        supports_response=SupportsResponse.ONLY,
    )  # fmt: skip
    await async_run(hass, greenhouse, _noon() + timedelta(minutes=15))
    due = await call_service("due_reminders", {"entry_id": greenhouse.entry_id}, response=True)
    assert all(row.get("reminder_id") != reminder_id for row in due.get("value") or [])
    settings = await call_service("get_automation_settings", {"entry_id": greenhouse.entry_id}, response=True)
    assert settings["todo_sync"]["marked_done"] == 1 and settings["todo_sync"]["tracked"] == 0


async def test_an_ambiguous_tick_marks_nothing(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    added = async_mock_service(hass, "todo", "add_item")
    await _deliver_to_list(hass, greenhouse, call_service, CREATE)  # no descriptions: matched by the text only
    await async_run(hass, greenhouse, _noon())
    summary = added[0].data["item"]
    assert "description" not in added[0].data
    async_mock_service(
        hass, "todo", "get_items",
        response={LIST: {"items": [{"summary": summary, "status": "completed", "uid": "1"}, {"summary": summary, "status": "needs_action", "uid": "2"}]}},
        supports_response=SupportsResponse.ONLY,
    )  # fmt: skip
    await async_run(hass, greenhouse, _noon() + timedelta(minutes=15))
    settings = await call_service("get_automation_settings", {"entry_id": greenhouse.entry_id}, response=True)
    assert settings["todo_sync"]["marked_done"] == 0 and settings["todo_sync"]["tracked"] == 1
    assert settings["todo_sync"]["ambiguous"]


async def test_the_heater_control_says_no_frost_protection_in_an_empty_greenhouse(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    out = await call_service("heater_control_status", {"entry_id": greenhouse.entry_id, "log_limit": 5}, response=True)
    assert out["no_crop"] is True and out["plantings"] == []

"""Automatic reminders (scheduler, settings, test message), season mode switch, checklist ticks and watchdog sensors.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI or the live instance. Notify services
are mocked; nothing is sent anywhere.
"""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, async_mock_service

from custom_components.hydroponics_manager.const import DOMAIN
from custom_components.hydroponics_manager.ha.automation import async_run
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

type Call = Callable[..., Awaitable[Any]]

PHONE = "notify.mobile_app_phone"


def _noon() -> datetime:
    """Today 11:00 UTC. The test time zone may put this into the default quiet hours, so tests that send set their own."""
    return dt_util.utcnow().replace(hour=11, minute=0, second=0, microsecond=0)


async def _due_reminder(call_service: Call, entry: MockConfigEntry, name: str = "Clean filter", **extra: Any) -> str:
    response = await call_service(
        "create_reminder",
        {"entry_id": entry.entry_id, "name": name, "interval_days": 14, "first_due": (min(_noon(), dt_util.utcnow()) - timedelta(hours=2)).isoformat(), **extra},
        response=True,
    )
    return response["reminder_id"]


async def test_nothing_is_sent_until_delivery_is_switched_on(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Without settings, and with settings switched off, a run reads and sends nothing; the schedule itself idles."""
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    await _due_reminder(call_service, greenhouse, notify_target="mobile_app_phone")
    assert (await async_run(hass, greenhouse, _noon()))["status"] == "disabled"
    await call_service("set_automation_settings", {"entry_id": greenhouse.entry_id, "enabled": False, "default_channels": [PHONE]})
    assert (await async_run(hass, greenhouse, _noon()))["status"] == "disabled"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=20))
    await hass.async_block_till_done()
    assert calls == []
    settings = await call_service("get_automation_settings", {"entry_id": greenhouse.entry_id}, response=True)
    assert settings["enabled"] is False
    assert settings["quiet_provenance"] == "developer default"


async def test_a_due_reminder_is_sent_once(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Switched on with a default channel: the due reminder goes out once; the next run sends nothing again."""
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    await _due_reminder(call_service, greenhouse)
    await call_service(
        "set_automation_settings",
        {"entry_id": greenhouse.entry_id, "enabled": True, "default_channels": [PHONE], "quiet_start": "00:00", "quiet_end": "00:00"},
    )
    assert calls == []  # saving never sends
    first = await async_run(hass, greenhouse, _noon())
    await hass.async_block_till_done()
    assert first == {"status": "sent", "sent": 1}
    assert len(calls) == 1
    assert "Clean filter" in calls[0].data["message"]
    assert calls[0].data["data"]["actions"][0]["action"].startswith("HYDROPONICS_DONE:")
    again = await async_run(hass, greenhouse, _noon() + timedelta(minutes=15))
    assert again["sent"] == 0
    assert len(calls) == 1


async def test_quiet_hours_and_missing_channel_send_nothing(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    await _due_reminder(call_service, greenhouse)
    await call_service(
        "set_automation_settings",
        {"entry_id": greenhouse.entry_id, "enabled": True, "default_channels": [], "quiet_start": "00:00", "quiet_end": "00:00"},
    )
    assert await async_run(hass, greenhouse, _noon()) == {"status": "nothing_sent", "sent": 0}  # no channel, no quiet hours
    preview = await call_service("automation_preview", {"entry_id": greenhouse.entry_id}, response=True)
    assert [row["status"] for row in preview["rows"]] == ["no_channel"]
    await call_service(
        "set_automation_settings",
        {"entry_id": greenhouse.entry_id, "enabled": True, "default_channels": [PHONE], "quiet_start": "00:00", "quiet_end": "23:59"},
    )
    # Stage D2 (developer decision 29): the irrigation watchdog breaks through the quiet hours by default, so the run
    # evaluates it (there is no valve: nothing to send); before, the run stopped with "quiet_hours".
    assert (await async_run(hass, greenhouse, _noon()))["status"] == "nothing_sent"
    assert calls == []
    await call_service(
        "set_automation_settings",
        {"entry_id": greenhouse.entry_id, "enabled": True, "default_channels": [PHONE], "quiet_start": "00:00", "quiet_end": "23:59",
         "kinds": {"irrigation_watchdog": {"break_quiet": False}}},
    )
    assert (await async_run(hass, greenhouse, _noon()))["status"] == "quiet_hours"  # every kind waits: nothing is read
    assert calls == []
    preview = await call_service("automation_preview", {"entry_id": greenhouse.entry_id}, response=True)
    assert [row["status"] for row in preview["rows"]] == ["quiet_hours"]
    assert calls == []  # the preview never sends


async def test_test_notification_sends_exactly_one_message(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    result = await call_service("send_test_notification", {"entry_id": greenhouse.entry_id, "target": PHONE}, response=True)
    assert result["status"] == "valid"
    assert len(calls) == 1
    with pytest.raises(ServiceValidationError) as error:
        await call_service("send_test_notification", {"entry_id": greenhouse.entry_id, "target": "light.lamp"}, response=True)
    assert error.value.translation_key == "channel_invalid"
    assert len(calls) == 1


async def test_settings_are_validated(greenhouse: MockConfigEntry, call_service: Call) -> None:
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_automation_settings", {"entry_id": greenhouse.entry_id, "enabled": True, "kinds": {"nope": {}}})
    assert error.value.translation_key == "automation_kind_unknown"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_automation_settings", {"entry_id": greenhouse.entry_id, "enabled": True, "quiet_start": "7:00"})
    assert error.value.translation_key == "clock_invalid"


async def test_season_mode_switch_is_kept_as_history(greenhouse: MockConfigEntry, call_service: Call) -> None:
    switched = await call_service("set_season_mode", {"entry_id": greenhouse.entry_id, "season_mode": "Transition"}, response=True)
    assert switched["changed"] is True
    assert switched["season_mode_id"] == "preset:season_transition"
    again = await call_service("set_season_mode", {"entry_id": greenhouse.entry_id, "season_mode": "preset:season_transition"}, response=True)
    assert again["changed"] is False
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert inventory["greenhouse"]["season_mode_id"] == "preset:season_transition"
    assert inventory["greenhouse"]["season_mode_changed_at"] is not None


async def test_checklist_ticks_and_reset(greenhouse: MockConfigEntry, call_service: Call) -> None:
    args = {"entry_id": greenhouse.entry_id, "direction": "in"}
    await call_service("set_checklist_item", {**args, "item": "test_run"}, response=True)
    items = {i["key"]: i for i in (await call_service("season_checklist", args, response=True))["value"]}
    assert items["test_run"]["done"] is True
    assert items["empty_and_clean_tanks"]["done"] is False
    reset = await call_service("reset_season_checklist", args, response=True)
    assert reset["archived_round_id"] is not None
    assert not any(i["done"] for i in (await call_service("season_checklist", args, response=True))["value"])
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_checklist_item", {**args, "item": "dance"}, response=True)
    assert error.value.translation_key == "checklist_item_unknown"


async def test_watchdog_sensor_appears_for_a_circuit_with_a_valve(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    entry_id = greenhouse.entry_id
    circuit = (await call_service("create_circuit", {"entry_id": entry_id, "name": "Main"}, response=True))["circuit_id"]
    await call_service("create_spot", {"entry_id": entry_id, "name": "Tower 1", "container_type": tower_type_id}, response=True)
    registry = er.async_get(hass)
    unique_id = f"{entry_id}_irrigation_watchdog_{circuit}"
    assert registry.async_get_entity_id("binary_sensor", DOMAIN, unique_id) is None
    await call_service(
        "create_valve",
        {"entry_id": entry_id, "name": "V1", "entity_id": "switch.v1", "circuit": "Main", "spots": ["Tower 1"], "interval_min": 30,
         "flow_entity_id": "sensor.flow", "flow_unit": "L/min", "min_flow_l_min": 0.5},
        response=True,
    )
    await hass.async_block_till_done()
    entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, unique_id)
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.attributes["device_class"] == "problem"


async def test_done_action_marks_the_reminder_done(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    """The companion app action marks the reminder done only while its due time is the current one."""
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    reminder_id = await _due_reminder(call_service, greenhouse)
    await call_service(
        "set_automation_settings",
        {"entry_id": greenhouse.entry_id, "enabled": True, "default_channels": [PHONE], "quiet_start": "00:00", "quiet_end": "00:00"},
    )
    await async_run(hass, greenhouse, _noon())
    action = calls[0].data["data"]["actions"][0]["action"]
    hass.bus.async_fire("mobile_app_notification_action", {"action": action})
    await hass.async_block_till_done()
    due = await call_service("due_reminders", {"entry_id": greenhouse.entry_id}, response=True)
    assert reminder_id not in [item["reminder_id"] for item in due["value"]]  # done: its next due time lies ahead
    hass.bus.async_fire("mobile_app_notification_action", {"action": action})  # a late second tap
    await hass.async_block_till_done()
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    reminder = next(r for r in inventory["reminders"] if r["id"] == reminder_id)
    assert datetime.fromisoformat(reminder["next_due"]) < dt_util.utcnow() + timedelta(days=15)  # moved once, not twice

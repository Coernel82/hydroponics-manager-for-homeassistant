"""Stage D2: quiet hours per kind, the own to-do list, entities of switched-off modules, the automatic season switch with
new checklist rounds, the reorder threshold, the EC drift and phase reminders marked done.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. Notify services are mocked; nothing is
sent anywhere. The same behaviour runs on Windows through the handler harness ``review/s2_backend/t_d2.py``.
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.hydroponics_manager.const import DOMAIN
from custom_components.hydroponics_manager.ha.automation import TASK_LIST_ATTRIBUTE, async_run
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

type Call = Callable[..., Awaitable[Any]]

PHONE = "notify.mobile_app_phone"


def _task_list(hass: HomeAssistant, entry: MockConfigEntry) -> str | None:
    return er.async_get(hass).async_get_entity_id("todo", DOMAIN, f"{entry.entry_id}_tasks")


async def _items(hass: HomeAssistant, entity_id: str) -> list[dict[str, Any]]:
    result = await hass.services.async_call("todo", "get_items", {}, target={"entity_id": entity_id}, blocking=True, return_response=True)
    return result[entity_id]["items"]


async def _reload_with(hass: HomeAssistant, entry: MockConfigEntry, options: dict[str, Any]) -> None:
    hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def test_quiet_hours_per_kind_are_stored_and_validated(greenhouse: MockConfigEntry, call_service: Call) -> None:
    base = {"entry_id": greenhouse.entry_id, "enabled": False}
    await call_service("set_automation_settings", {**base, "kinds": {"planned_step": {"quiet_start": "20:00", "quiet_end": "08:00"},
                                                                     "tank_change": {"break_quiet": True}}})
    kinds = {k["kind"]: k for k in (await call_service("get_automation_settings", {"entry_id": greenhouse.entry_id}, response=True))["kinds"]}
    assert kinds["irrigation_watchdog"]["quiet_mode"] == "break" and kinds["irrigation_watchdog"]["break_provenance"] == "developer default"
    assert kinds["planned_step"]["quiet_mode"] == "own" and kinds["planned_step"]["quiet_effective"] == ["20:00", "08:00"]
    assert kinds["tank_change"]["quiet_mode"] == "break" and kinds["interval_reminder"]["quiet_mode"] == "global"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_automation_settings", {**base, "kinds": {"planned_step": {"quiet_start": "20:00", "quiet_end": "08:00", "break_quiet": True}}})
    assert error.value.translation_key == "kind_quiet_conflict"


async def test_the_own_task_list_lists_and_ticks_a_due_reminder(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    entity_id = _task_list(hass, greenhouse)
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state.attributes[TASK_LIST_ATTRIBUTE] is True and state.attributes["entry_id"] == greenhouse.entry_id
    created = await call_service("create_reminder", {"entry_id": greenhouse.entry_id, "name": "Clean filter", "interval_days": 7,
                                                     "first_due": (dt_util.utcnow() - timedelta(hours=1)).isoformat()}, response=True)
    items = await _items(hass, entity_id)
    assert [i["summary"] for i in items] == ["Reminder due: Clean filter"] and items[0]["status"] == "needs_action"
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call("todo", "update_item", {"item": items[0]["uid"], "rename": "x"}, target={"entity_id": entity_id}, blocking=True)
    assert error.value.translation_key == "task_list_tick_only"
    # A tick as the frontend sends it: the whole item back (summary as rename, its due time) with status completed.
    await hass.services.async_call(
        "todo", "update_item",
        {"item": items[0]["uid"], "rename": items[0]["summary"], "status": "completed", "due_datetime": items[0]["due"]},
        target={"entity_id": entity_id}, blocking=True,
    )
    await hass.async_block_till_done()
    assert await _items(hass, entity_id) == []
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    reminder = next(r for r in inventory["reminders"] if r["id"] == created["reminder_id"])
    assert reminder["last_done"] is not None  # the same path as mark_reminder_done


async def test_the_own_task_list_as_a_channel_needs_no_call(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    entity_id = _task_list(hass, greenhouse)
    calls = async_mock_service(hass, "todo", "add_item")
    await call_service("create_reminder", {"entry_id": greenhouse.entry_id, "name": "Probe", "interval_days": 7,
                                           "first_due": (dt_util.utcnow() - timedelta(hours=1)).isoformat()}, response=True)
    await call_service("set_automation_settings", {"entry_id": greenhouse.entry_id, "enabled": True, "default_channels": [entity_id],
                                                   "quiet_start": "00:00", "quiet_end": "00:00"})
    result = await async_run(hass, greenhouse)
    assert result["sent"] == 1 and calls == []  # accepted: the list shows the reminder by itself
    test = await call_service("send_test_notification", {"entry_id": greenhouse.entry_id, "target": entity_id}, response=True)
    assert test["value"] is True and calls == []


async def test_entities_of_switched_off_modules_disappear(
    hass: HomeAssistant, greenhouse: MockConfigEntry, heat_system: MockConfigEntry, call_service: Call
) -> None:
    registry = er.async_get(hass)
    assert _task_list(hass, heat_system) is None  # a heat system has no task list
    assert _task_list(hass, greenhouse) is not None
    await _reload_with(hass, greenhouse, {"module_f": False})
    assert _task_list(hass, greenhouse) is None
    assert registry.async_get_entity_id("sensor", DOMAIN, f"{greenhouse.entry_id}_slots") is not None  # module A stays
    assert registry.async_get_entity_id("sensor", DOMAIN, f"{greenhouse.entry_id}_active_plantings") is not None
    await _reload_with(hass, greenhouse, {})
    assert _task_list(hass, greenhouse) is not None  # back with module F


async def test_growth_space_check_stays_with_module_b_off(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str) -> None:
    await _reload_with(hass, greenhouse, {"module_b": False})
    gh = {"entry_id": greenhouse.entry_id}
    await call_service("create_spot", {**gh, "name": "Tower 1", "container_type": tower_type_id})
    await call_service("create_crop", {"name": "Bench tomato", "scientific_name": "Solanum lycopersicum", "growth_height_m": 1.2})
    start = (dt_util.utcnow() - timedelta(days=1)).isoformat()
    base = {**gh, "crop": "Bench tomato", "spot": "Tower 1", "slot_index": 0, "start_event": "transplanting", "start": start}
    await call_service("plant", {**base, "level": 0}, response=True)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("plant", {**base, "level": 1}, response=True)
    assert error.value.translation_key == "growth_space_conflict"


async def test_a_switch_begins_new_checklist_rounds_and_the_auto_switch_is_an_option(greenhouse: MockConfigEntry, call_service: Call) -> None:
    gh = {"entry_id": greenhouse.entry_id}
    await call_service("set_checklist_item", {**gh, "direction": "in", "item": "test_run"}, response=True)
    switched = await call_service("set_season_mode", {**gh, "season_mode": "preset:season_overwintering"}, response=True)
    assert switched["changed"] is True and len(switched["archived_rounds"]) == 1
    items = (await call_service("season_checklist", {**gh, "direction": "in"}, response=True))["value"]
    assert not any(i["done"] for i in items)
    again = await call_service("set_season_mode", {**gh, "season_mode": "preset:season_overwintering"}, response=True)
    assert again["changed"] is False and again["archived_rounds"] == []
    inventory = await call_service("list_inventory", gh, response=True)
    assert inventory["greenhouse"]["season_auto_switch"] is False  # off by default
    assert (await call_service("set_season_auto_switch", {**gh, "enabled": True}, response=True))["season_auto_switch"] is True
    inventory = await call_service("list_inventory", gh, response=True)
    assert inventory["greenhouse"]["season_auto_switch"] is True and inventory["greenhouse"]["season_mode_changed_automatically"] is False


async def test_reorder_threshold_and_restock(greenhouse: MockConfigEntry, call_service: Call) -> None:
    gh = {"entry_id": greenhouse.entry_id}
    await call_service("create_circuit", {**gh, "name": "Main"}, response=True)
    await call_service("create_fertilizer", {"name": "Grow A", "stock_ml": 500}, response=True)
    await call_service("record_circuit_event", {**gh, "circuit": "Main", "kind": "dosing", "fertilizers": [{"fertilizer": "Grow A", "ml": 420}],
                                                "at": (dt_util.utcnow() - timedelta(days=2)).isoformat()}, response=True)
    stock = (await call_service("fertilizer_stock", {**gh, "fertilizer": "Grow A"}, response=True))["value"]
    assert stock["remaining_ml"] == 80 and stock["reorder_threshold_ml"] == 100 and stock["reorder_warning"] is True
    assert stock["threshold_provenance"] == "developer default"
    await call_service("update_fertilizer", {"fertilizer": "Grow A", "stock_ml": 1000, "reorder_threshold_ml": 50}, response=True)
    stock = (await call_service("fertilizer_stock", {**gh, "fertilizer": "Grow A"}, response=True))["value"]
    assert stock["remaining_ml"] == 1000 and stock["reorder_warning"] is False and stock["threshold_provenance"] == "user setting"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("update_fertilizer", {"fertilizer": "Grow A"}, response=True)
    assert error.value.translation_key == "fertilizer_update_empty"


async def test_ec_drift_is_shown_in_the_tank_change_advice(greenhouse: MockConfigEntry, call_service: Call) -> None:
    gh = {"entry_id": greenhouse.entry_id, "circuit": "Main"}
    await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Main"}, response=True)
    now = dt_util.utcnow()
    await call_service("record_circuit_event", {**gh, "kind": "tank_change", "ec_after": 1.6, "at": (now - timedelta(days=4)).isoformat()}, response=True)
    await call_service("record_circuit_event", {**gh, "kind": "refill", "water_l": 5, "ec_after": 1.9, "at": (now - timedelta(days=1)).isoformat()}, response=True)
    advice = await call_service("advise_tank_change", gh, response=True)
    drift = advice["value"]["ec_drift"]
    assert drift["source"] == "event" and abs(drift["drift_ms_cm"] - 0.3) < 1e-9
    assert [r["name"] for r in advice["value"]["rules"]] == ["interval_days"]  # display only


async def test_a_phase_reminder_can_be_marked_done(greenhouse: MockConfigEntry, call_service: Call) -> None:
    await call_service("create_crop", {"name": "Climber", "scientific_name": "Climber sp."})
    await call_service("set_crop_phases", {"crop": "Climber", "phases": [{"name": "Seedling", "duration_days": 10}, {"name": "Fruiting"}]})
    await call_service("set_crop_values", {"crop": "Climber", "care_rules": [{"key": "tie_up", "text": "Tie up", "interval_days": 7}]})
    library = await call_service("list_library", {}, response=True)
    climber = next(c for g in library["groups"] for c in g["crops"] if c["name"] == "Climber")
    assert [r["key"] for r in climber["care_rules"]] == ["tie_up"]
    created = await call_service("create_reminder", {"entry_id": greenhouse.entry_id, "name": "Tie up", "crop": "Climber", "phase": "fruiting",
                                                     "care_rule": "tie_up"}, response=True)
    done = await call_service("mark_reminder_done", {"entry_id": greenhouse.entry_id, "reminder": created["reminder_id"]}, response=True)
    assert done["status"] == "estimated" and done["value"] is not None

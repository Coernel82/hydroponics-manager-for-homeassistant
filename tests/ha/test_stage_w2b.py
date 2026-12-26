"""Stage W2-B (and W2-C follow-ups): the planting assistant's services, its steps on the own to-do list and in the scheduler.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. Notify services are mocked; nothing is
sent anywhere. The same behaviour, including the acceptance scenario "Erdbeeren, Tomaten, Gurken und Schnittlauch"
end to end, runs on Windows through the handler harness ``review/s2_backend/t_w2b.py``.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.hydroponics_manager.const import DOMAIN
from custom_components.hydroponics_manager.ha.automation import async_run
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

type Call = Callable[..., Awaitable[Any]]

PHONE = "notify.mobile_app_phone"
START = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
WISHED = {"Erdbeere": [5, 6, 7, 8, 9], "Tomate": [6, 7, 8, 9], "Gurke": [6, 7, 8, 9], "Schnittlauch": [4, 5, 6, 7, 8, 9, 10]}
OWN = {"Gurke": {"plant_count": 4}, "Schnittlauch": {"plant_count": 4, "growing_system": "tower"}}


def _task_list(hass: HomeAssistant, entry: MockConfigEntry) -> str | None:
    return er.async_get(hass).async_get_entity_id("todo", DOMAIN, f"{entry.entry_id}_tasks")


async def _items(hass: HomeAssistant, entity_id: str) -> list[dict[str, Any]]:
    result = await hass.services.async_call("todo", "get_items", {}, target={"entity_id": entity_id}, blocking=True, return_response=True)
    return result[entity_id]["items"]


async def _facility_and_wishes(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    """One completed tower template (inherits ``tower``), six own buckets, a household of 3 and the four wishes.

    The plan's days are local days: the zone of the scenario (the test default is US/Pacific).
    """
    await hass.config.async_set_time_zone("Europe/Berlin")
    entry_id = greenhouse.entry_id
    await call_service("create_container_type", {"name": "Turm 4x4", "layout": "ring", "preset": "tower", "levels": 4,
                                                 "slots_per_level": 4, "level_spacing": 0.25, "ring_radius": 0.15})
    await call_service("create_container_type", {"name": "Eimer", "layout": "single", "growing_system": "bucket"})
    await call_service("create_spot", {"entry_id": entry_id, "name": "Turm 1", "container_type": "preset:tower"})
    for i in range(6):
        await call_service("create_spot", {"entry_id": entry_id, "name": f"Eimer {i + 1:02d}", "container_type": "Eimer", "x": 3.0 + i})
    await call_service("set_household", {"person_count": 3})
    for name, months in WISHED.items():
        options = await call_service("assistant_wish_options", {"crop": name}, response=True)
        assert set(months) <= set(options["months"]["months"])
        amount = options["suggestion"]["kg_per_person_week"]
        if amount is None:  # chives: the portion calculator, 3 portions a week
            calc = await call_service("demand_suggestions", {"crop": name, "portion_g": options["suggestion"]["portion_kg"] * 1000,
                                                             "portions_per_week": 3, "months": months}, response=True)
            amount = calc["calculation"]["kg_per_person_week"]
        await call_service("save_assistant_wish", {"crop": name, "months": months, "amount_per_person_per_week": amount,
                                                   "origin": "rule_of_thumb", **OWN.get(name, {})})


async def test_container_growing_system_setter(greenhouse: MockConfigEntry, call_service: Call) -> None:
    created = await call_service("create_container_type", {"name": "Eimer", "layout": "single"}, response=True)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_container_growing_system", {"container_type": "Eimer"})
    assert error.value.translation_key == "container_system_required"
    done = await call_service("set_container_growing_system", {"container_type": "Eimer", "growing_system": "bucket"}, response=True)
    assert done == {"container_type_id": created["container_type_id"], "growing_system": "bucket"}
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert next(r for r in inventory["container_types"] if r["name"] == "Eimer")["growing_system"] == "bucket"


async def test_wish_refusals_store_nothing(greenhouse: MockConfigEntry, call_service: Call) -> None:
    await call_service("set_household", {"person_count": 3})
    with pytest.raises(ServiceValidationError) as error:
        await call_service("save_assistant_wish", {"crop": "Tomate", "months": [1], "amount_per_person_per_week": 0.5})
    assert error.value.translation_key == "assistant_month_not_selectable"
    steps = await call_service("assistant_plan_steps", {}, response=True)
    assert steps["wishes"] == [] and steps["plan"] is None
    with pytest.raises(ServiceValidationError) as error:
        await call_service("accept_assistant_plan", {})
    assert error.value.translation_key == "assistant_no_proposal"


async def test_scenario_propose_accept_steps_confirm_and_tick(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, freezer: Any
) -> None:
    freezer.move_to(START)
    await _facility_and_wishes(hass, greenhouse, call_service)
    proposal = await call_service("propose_assistant_plan", {}, response=True)
    assert proposal["status"] == "estimated" and proposal["value"]["shortfalls"] == []
    items = {i["crop_id"]: i for i in proposal["value"]["items"]}
    # stage W2-C: only the proposal the user saw is accepted (its fingerprint)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("accept_assistant_plan", {"fingerprint": "0" * 16})
    assert error.value.translation_key == "assistant_proposal_changed"
    accepted = await call_service("accept_assistant_plan", {"fingerprint": proposal["fingerprint"]}, response=True)
    assert accepted["planting_ids"] and accepted["pending"] == 0
    # stage W2-C: the task card leaves out the plan's plantings too (decision 104)
    tasks = await call_service("upcoming_tasks", {"entry_id": greenhouse.entry_id, "limit": 50}, response=True)
    assert not set(accepted["planting_ids"]) & {t["subject_id"] for t in tasks["value"]}
    with pytest.raises(ServiceValidationError) as error:
        await call_service("accept_assistant_plan", {})
    assert error.value.translation_key == "assistant_plan_active"

    straw = items["crop:fragaria_ananassa"]["wish_id"]
    tomato = items["crop:solanum_lycopersicum"]["wish_id"]
    before = {s["key"]: s for s in (await call_service("assistant_plan_steps", {}, response=True))["steps"]}
    assert before[f"{straw}/0/start"]["due"] == "2027-02-27"

    freezer.move_to(datetime(2027, 3, 1, 9, 0, tzinfo=UTC))
    done = await call_service("confirm_assistant_step", {"step_key": f"{straw}/0/start", "at": "2027-02-25T10:00:00+01:00"}, response=True)
    assert len(done["planting_ids"]) == 4 and done["step"]["status"] == "done"
    after = {s["key"]: s for s in (await call_service("assistant_plan_steps", {}, response=True))["steps"]}
    assert after[f"{straw}/0/harvest"]["due"] < before[f"{straw}/0/harvest"]["due"]  # the plan moved with the earlier start

    entity_id = _task_list(hass, greenhouse)
    # the confirmation above refreshed the list (dispatcher signal of the entry, like every write)
    listed = await _items(hass, entity_id)
    start_item = next(i for i in listed if f":{tomato}/0/start:" in i["uid"])
    assert start_item["summary"].endswith("(ticking confirms the start)")
    assert not any(i["uid"].startswith(("confirm_start:", "phase_care:")) for i in listed)  # decision 104: no duplicates
    await hass.services.async_call(
        "todo", "update_item", {"item": start_item["uid"], "rename": start_item["summary"], "status": "completed"},
        target={"entity_id": entity_id}, blocking=True,
    )
    await hass.async_block_till_done()
    steps = {s["key"]: s for s in (await call_service("assistant_plan_steps", {}, response=True))["steps"]}
    assert steps[f"{tomato}/0/start"]["status"] == "done"

    archived = await call_service("archive_assistant_plan", {}, response=True)
    assert archived["cancelled_planting_ids"] and (await call_service("assistant_plan_steps", {}, response=True))["plan"] is None


async def test_plan_steps_are_delivered_only_with_delivery_on(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, freezer: Any
) -> None:
    freezer.move_to(START)
    await _facility_and_wishes(hass, greenhouse, call_service)
    await call_service("accept_assistant_plan", {})
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    morning = datetime(2027, 3, 1, 9, 0, tzinfo=UTC)
    freezer.move_to(morning)
    assert (await async_run(hass, greenhouse, morning))["status"] == "disabled"
    assert calls == []
    await call_service("set_automation_settings", {"entry_id": greenhouse.entry_id, "enabled": True, "default_channels": [PHONE]})
    await async_run(hass, greenhouse, morning)
    await hass.async_block_till_done()
    assert calls and len(calls) <= 5
    night = morning + timedelta(hours=13)  # 23:00 Berlin: plan steps wait for the quiet hours
    before = len(calls)
    await async_run(hass, greenhouse, night)
    await hass.async_block_till_done()
    assert len(calls) == before

"""Stage LR (lighting remainders) in the Home Assistant layer: operating hours counted from the entity state, the PPFD sum per
slot, the energy with standby, the lamp calibration, the grow light type with its link and the operating-hours reminder.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The tests also guard the rule that no light or
switch is ever switched: mock services for ``switch.turn_on`` and friends must stay uncalled.
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]


async def _bucket(greenhouse: MockConfigEntry, call_service: Call, name: str = "Eimer 1", **extra: Any) -> dict[str, Any]:
    types = (await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True))["container_types"]
    if not any(row["name"] == "Eimer" for row in types):
        await call_service("create_container_type", {"name": "Eimer", "layout": "single", "orientation_model": "planar"})
    return await call_service(
        "create_spot", {"entry_id": greenhouse.entry_id, "name": name, "container_type": "Eimer", **extra}, response=True
    )


async def _slot_id(greenhouse: MockConfigEntry, call_service: Call, spot: str) -> str:
    slots = (await call_service("list_slots", {"entry_id": greenhouse.entry_id, "spot": spot}, response=True))["slots"]
    return slots[0]["id"]


async def _lamp(greenhouse: MockConfigEntry, call_service: Call, name: str) -> dict[str, Any]:
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    return next(g for g in inventory["grow_lights"] if g["name"] == name)


def _watch_switching(hass: HomeAssistant) -> list[Any]:
    """Mock services for every way a light could be switched; the list collects the calls (it must stay empty)."""
    calls: list[Any] = []
    for domain, name in (("light", "turn_on"), ("light", "turn_off"), ("switch", "turn_on"), ("switch", "turn_off")):
        calls += async_mock_service(hass, domain, name)
    return calls


# -- operating hours --------------------------------------------------------------------------------------------------------


async def test_operating_hours_are_counted_from_the_state_and_switch_nothing(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, freezer: Any
) -> None:
    switched = _watch_switching(hass)
    entry_id = greenhouse.entry_id
    await call_service("create_grow_light", {"entry_id": entry_id, "name": "Lamp", "entity_id": "switch.lamp", "power_w": 80})
    assert (await _lamp(greenhouse, call_service, "Lamp"))["operating_hours"] is None  # not counted yet, never an invented 0
    hass.states.async_set("switch.lamp", "off")
    await hass.async_block_till_done()
    assert (await _lamp(greenhouse, call_service, "Lamp"))["operating_hours"] == 0.0  # a known state starts the count
    hass.states.async_set("switch.lamp", "on")
    await hass.async_block_till_done()
    freezer.tick(timedelta(hours=2))
    hass.states.async_set("switch.lamp", "off")
    await hass.async_block_till_done()
    lamp = await _lamp(greenhouse, call_service, "Lamp")
    assert lamp["operating_hours"] == pytest.approx(2.0, abs=0.01) and lamp["operating_hours_since"]
    # unavailable time is not counted
    hass.states.async_set("switch.lamp", "on")
    await hass.async_block_till_done()
    freezer.tick(timedelta(hours=1))
    hass.states.async_set("switch.lamp", "unavailable")
    await hass.async_block_till_done()
    freezer.tick(timedelta(hours=5))
    hass.states.async_set("switch.lamp", "off")
    await hass.async_block_till_done()
    assert (await _lamp(greenhouse, call_service, "Lamp"))["operating_hours"] == pytest.approx(3.0, abs=0.01)
    assert switched == []


async def test_a_reload_keeps_the_hours_and_does_not_count_the_downtime(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, freezer: Any
) -> None:
    entry_id = greenhouse.entry_id
    await call_service("create_grow_light", {"entry_id": entry_id, "name": "Lamp", "entity_id": "switch.lamp", "power_w": 80})
    hass.states.async_set("switch.lamp", "on")
    await hass.async_block_till_done()
    freezer.tick(timedelta(hours=1))
    assert await hass.config_entries.async_reload(entry_id)
    await hass.async_block_till_done()
    lamp = await _lamp(greenhouse, call_service, "Lamp")
    assert lamp["operating_hours"] == pytest.approx(1.0, abs=0.01)  # the open period was credited when the entry unloaded
    freezer.tick(timedelta(hours=10))
    hass.states.async_set("switch.lamp", "off")
    await hass.async_block_till_done()
    assert (await _lamp(greenhouse, call_service, "Lamp"))["operating_hours"] == pytest.approx(11.0, abs=0.01)


async def test_reset_operating_hours_starts_again_and_resets_the_reminders(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, freezer: Any
) -> None:
    entry_id = greenhouse.entry_id
    await call_service("create_grow_light", {"entry_id": entry_id, "name": "Lamp", "entity_id": "switch.lamp", "power_w": 80})
    hass.states.async_set("switch.lamp", "on")
    await hass.async_block_till_done()
    freezer.tick(timedelta(hours=3))
    hass.states.async_set("switch.lamp", "off")
    await hass.async_block_till_done()
    reminder = await call_service(
        "create_reminder", {"entry_id": entry_id, "name": "Replace lamp", "hours_threshold": 2, "grow_light": "Lamp"}, response=True
    )
    due = await call_service("due_reminders", {"entry_id": entry_id}, response=True)
    assert [d["reminder_id"] for d in due["value"]] == [reminder["reminder_id"]]
    done = await call_service("mark_reminder_done", {"entry_id": entry_id, "reminder": "Replace lamp"}, response=True)
    assert done["value"]
    assert (await call_service("due_reminders", {"entry_id": entry_id}, response=True))["value"] == []
    reset = await call_service("reset_operating_hours", {"entry_id": entry_id, "grow_light": "Lamp"}, response=True)
    assert reset["operating_hours"] == 0.0 and reset["operating_hours_since"]
    inventory = await call_service("list_inventory", {"entry_id": entry_id}, response=True)
    row = next(r for r in inventory["reminders"] if r["name"] == "Replace lamp")
    assert row["trigger_kind"] == "operating_hours" and row["hours_threshold"] == 2 and row["hours_at_done"] == 0.0


async def test_an_hours_reminder_needs_both_the_hours_and_a_lamp_and_only_one_trigger(
    greenhouse: MockConfigEntry, call_service: Call
) -> None:
    entry_id = greenhouse.entry_id
    await call_service("create_grow_light", {"entry_id": entry_id, "name": "Lamp", "entity_id": "switch.lamp", "power_w": 80})
    with pytest.raises(Exception):  # noqa: B017 - the schema (Inclusive) refuses it before the handler
        await call_service("create_reminder", {"entry_id": entry_id, "name": "x", "hours_threshold": 100})
    with pytest.raises(ServiceValidationError) as error:
        await call_service(
            "create_reminder",
            {"entry_id": entry_id, "name": "x", "hours_threshold": 100, "grow_light": "Lamp", "interval_days": 7},
        )
    assert error.value.translation_key == "reminder_one_trigger"


# -- tilted lamps, the sum per slot, calibration ------------------------------------------------------------------------------


async def test_a_tilted_lamp_with_a_heading_and_the_sum_over_all_lamps(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    spot = await _bucket(greenhouse, call_service, "Eimer 1", x=1.0, y=1.0, z=0.0)
    slot_id = await _slot_id(greenhouse, call_service, spot["spot_id"])
    base = {"entry_id": entry_id, "power_w": 100, "ppf_umol_s": 1000, "beam_angle_deg": 120, "x": 1.0, "y": 1.0, "mount_height_m": 2.0}
    await call_service("create_grow_light", {**base, "name": "A", "entity_id": "switch.a", "tilt_deg": 0})
    await call_service("create_grow_light", {**base, "name": "B", "entity_id": "switch.b", "tilt_deg": 20, "heading_deg": 0})
    await call_service("create_grow_light", {**base, "name": "C", "entity_id": "switch.c", "tilt_deg": 20})  # tilted, no heading
    single = {
        name: await call_service("slot_ppfd", {"entry_id": entry_id, "grow_light": name, "slot_id": slot_id}, response=True)
        for name in ("A", "B", "C")
    }
    assert single["A"]["status"] == "estimated" and single["B"]["status"] == "estimated"
    assert single["C"]["status"] == "unknown"  # a tilt needs a heading: the keyed cause says so
    total = await call_service("slot_ppfd_total", {"entry_id": entry_id, "slot_id": slot_id}, response=True)
    row = total["slots"][0]
    assert row["status"] == "estimated" and row["slot_id"] == slot_id
    assert row["value"]["total_umol_m2_s"] == pytest.approx(single["A"]["value"] + single["B"]["value"])
    assert row["value"]["complete"] is False
    lamps = {lamp["name"]: lamp for lamp in row["value"]["lamps"]}
    assert lamps["C"]["ppfd_umol_m2_s"] is None and lamps["C"]["causes"]
    by_spot = await call_service("slot_ppfd_total", {"entry_id": entry_id, "spot": "Eimer 1"}, response=True)
    everything = await call_service("slot_ppfd_total", {"entry_id": entry_id}, response=True)
    assert len(by_spot["slots"]) == 1 and len(everything["slots"]) == 1


async def test_calibrate_grow_light_stores_the_factor_with_its_provenance_and_clear_removes_it(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    switched = _watch_switching(hass)
    entry_id = greenhouse.entry_id
    spot = await _bucket(greenhouse, call_service, "Eimer 1", x=1.0, y=1.0, z=0.0)
    slot_id = await _slot_id(greenhouse, call_service, spot["spot_id"])
    await call_service(
        "create_grow_light",
        {"entry_id": entry_id, "name": "A", "entity_id": "switch.a", "power_w": 100, "ppf_umol_s": 1000, "beam_angle_deg": 120,
         "x": 1.0, "y": 1.0, "mount_height_m": 2.0, "tilt_deg": 0},
    )
    plain = (await call_service("slot_ppfd", {"entry_id": entry_id, "grow_light": "A", "slot_id": slot_id}, response=True))["value"]
    result = await call_service(
        "calibrate_grow_light",
        {"entry_id": entry_id, "grow_light": "A", "slot_id": slot_id, "ppfd_on": plain / 2 + 30, "ppfd_off": 30, "sensor_entity_id": "sensor.par"},
        response=True,
    )
    assert result["stored"] is True and result["value"]["factor"] == pytest.approx(0.5)
    lamp = await _lamp(greenhouse, call_service, "A")
    assert lamp["calibration"]["factor"] == pytest.approx(0.5)
    assert lamp["calibration"]["sensor_entity_id"] == "sensor.par" and lamp["calibration"]["slot_id"] == slot_id
    assert lamp["calibration"]["calibrated_at"] and lamp["calibration"]["source"] == "readings"
    calibrated = await call_service("slot_ppfd", {"entry_id": entry_id, "grow_light": "A", "slot_id": slot_id}, response=True)
    assert calibrated["value"] == pytest.approx(plain * 0.5)
    assert any("calibrat" in str(a).lower() for a in calibrated["assumptions"])
    # a lamp that adds no light is not calibrated: unknown, nothing stored
    bad = await call_service(
        "calibrate_grow_light", {"entry_id": entry_id, "grow_light": "A", "slot_id": slot_id, "ppfd_on": 10, "ppfd_off": 20}, response=True
    )
    assert bad["stored"] is False and bad["status"] == "unknown" and bad["causes"]
    assert (await _lamp(greenhouse, call_service, "A"))["calibration"]["factor"] == pytest.approx(0.5)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("calibrate_grow_light", {"entry_id": entry_id, "grow_light": "A", "slot_id": slot_id, "clear": True})
    assert error.value.translation_key == "calibration_clear_alone"
    cleared = await call_service("calibrate_grow_light", {"entry_id": entry_id, "grow_light": "A", "clear": True}, response=True)
    assert cleared["cleared"] is True
    assert (await _lamp(greenhouse, call_service, "A"))["calibration"] is None
    assert switched == []


# -- energy with standby -----------------------------------------------------------------------------------------------------


async def test_lamp_energy_uses_the_standby_power_and_keeps_missing_values_open(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    await call_service("create_grow_light", {"entry_id": entry_id, "name": "A", "entity_id": "switch.a", "power_w": 100, "standby_w": 2})
    await call_service("create_grow_light", {"entry_id": entry_id, "name": "B", "entity_id": "switch.b", "power_w": 50})
    await call_service("set_light_schedule", {"entry_id": entry_id, "grow_light": "A", "windows": ["06:00-18:00"]})
    await call_service("set_light_schedule", {"entry_id": entry_id, "grow_light": "B", "windows": ["06:00-18:00"]})
    result = await call_service("lamp_energy", {"entry_id": entry_id, "day": "2026-06-15"}, response=True)
    assert result["status"] == "estimated"
    rows = {row["name"]: row for row in result["value"]["lamps"]}
    assert rows["A"]["total_kwh_day"] == pytest.approx(1.2 + 0.024) and rows["A"]["total_kwh_month"] == pytest.approx((1.2 + 0.024) * 30)
    assert rows["B"]["on_kwh_day"] == pytest.approx(0.6) and rows["B"]["standby_kwh_day"] is None and rows["B"]["total_kwh_day"] is None
    assert result["value"]["complete"] is False and result["value"]["month"] == "2026-06"
    assert result["value"]["total_kwh_day"] == pytest.approx(1.224)


# -- grow light type ----------------------------------------------------------------------------------------------------------


async def test_create_grow_light_type_with_a_link_and_a_lamp_that_uses_it(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    created = await call_service(
        "create_grow_light_type",
        {"name": "Model X", "manufacturer": "Acme", "ppf_umol_s": 900, "beam_angle_deg": 110, "source": "datasheet", "link": "https://example.org/x.pdf"},
        response=True,
    )
    inventory = await call_service("list_inventory", {"entry_id": entry_id}, response=True)
    row = next(t for t in inventory["grow_light_types"] if t["id"] == created["grow_light_type_id"])
    assert row["link"] == "https://example.org/x.pdf" and row["ppf_umol_s"] == 900 and row["power_w"] is None
    generic = next(t for t in inventory["grow_light_types"] if t["preset"])
    assert generic["link"] is None and generic["ppf_umol_s"] is None  # the shipped preset stays not set
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_grow_light_type", {"name": "Bad", "link": "ftp://example.org/x"})
    assert error.value.translation_key == "link_invalid"
    with pytest.raises(ServiceValidationError):
        await call_service("create_grow_light_type", {"name": "Model X"})  # names are unique
    lamp = await call_service(
        "create_grow_light", {"entry_id": entry_id, "name": "A", "entity_id": "switch.a", "power_w": 90, "grow_light_type": "Model X"}, response=True
    )
    assert (await _lamp(greenhouse, call_service, "A"))["grow_light_type_id"] == created["grow_light_type_id"]
    cleared = await call_service("update_grow_light", {"entry_id": entry_id, "grow_light": lamp["grow_light_id"], "clear": ["grow_light_type"]}, response=True)
    assert cleared["grow_light_type_id"] is None

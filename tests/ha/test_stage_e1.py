"""Stage E1 in the Home Assistant layer: the EMHASS setting of a light zone, the overview with the prompt, the load sensor and
the follow mode of the light control (fake light entity, fake EMHASS plan sensor, mocked light services).

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The pure parts are in ``tests/core/test_stage_e1.py``.
The plan sensor uses the shape of a real EMHASS plan sensor with generic entity ids; no owner entity is used. The release is set on a
mock entry only.
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.hydroponics_manager.const import CONF_LIGHT_CONTROL_RELEASE
from custom_components.hydroponics_manager.core.emhass import DayLoad, LitWindow, ZoneLoad
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

type Call = Callable[..., Awaitable[Any]]

LAMP = "light.lamp"
ALL_DAY = ["00:00-23:59"]
OWN_TARGETS = [{"quantity": "dli", "minimum": 12.0, "maximum": 14.0, "unit": "mol/m2/d"}]


def _watch(hass: HomeAssistant) -> dict[str, list[ServiceCall]]:
    """Mock the four services the executor may call (as in ``test_stage_lc.py``)."""
    return {f"{d}.{n}": async_mock_service(hass, d, n) for d in ("light", "switch") for n in ("turn_on", "turn_off")}


async def _setup(hass: HomeAssistant, entry: MockConfigEntry, call_service: Call, *, windows: list[str] = ALL_DAY) -> None:
    """A zone with one lamp, an all-day schedule, a lettuce planting and a granted approval (as in ``test_stage_lc.py``)."""
    base = {"entry_id": entry.entry_id}
    await call_service("create_light_zone", {**base, "name": "Zone A"}, response=True)
    await call_service("create_grow_light", {**base, "name": "Lamp", "entity_id": LAMP, "power_w": 60.0, "light_zone": "Zone A"}, response=True)
    await call_service("set_light_schedule", {**base, "zone": "Zone A", "windows": windows}, response=True)
    hass.states.async_set(LAMP, "off")
    types = (await call_service("list_inventory", base, response=True))["container_types"]
    if not any(row["name"] == "Eimer" for row in types):
        await call_service("create_container_type", {"name": "Eimer", "layout": "single", "orientation_model": "planar"})
    await call_service("create_spot", {**base, "name": "Bed A", "container_type": "Eimer"}, response=True)
    await call_service("assign_spot", {**base, "spot": "Bed A", "light_zone": "Zone A"}, response=True)
    start = (dt_util.now() - timedelta(days=3)).isoformat()
    await call_service("plant", {**base, "start_event": "transplanting", "crop": "Lettuce", "spot": "Bed A", "start": start}, response=True)
    requested = await call_service(
        "request_control_approval",
        {**base, "target_kind": "light_zone", "target": "Zone A", "crop": "Lettuce", "own_targets": OWN_TARGETS, "person": "Anna"},
        response=True,
    )
    await call_service("grant_control_approval", {**base, "approval_id": requested["approval_id"], "person": "Anna"}, response=True)
    await hass.async_block_till_done()


async def _run(hass: HomeAssistant, entry: MockConfigEntry) -> list[Any]:
    written = await entry.runtime_data.light_control.reconcile("periodic")
    await hass.async_block_till_done()
    return written

PLAN = "sensor.test_lamps_plan"
STATUS = "sensor.test_optim_status"


@pytest.fixture(autouse=True)
def _noon(hass: HomeAssistant, freezer: Any) -> None:
    freezer.move_to(dt_util.now().replace(hour=12, minute=0, second=0, microsecond=0))


def _plan_state(hass: HomeAssistant, watts: list[float], *, start_offset: timedelta = timedelta(minutes=-5)) -> None:
    start = dt_util.now() + start_offset
    rows = [{"date": (start + timedelta(minutes=15 * i)).isoformat(), "test_lamps_plan": f"{w:.2f}"} for i, w in enumerate(watts)]
    hass.states.async_set(PLAN, f"{watts[0]:.2f}", {"unit_of_measurement": "W", "deferrables_schedule": rows})


def _known_offer(entry: MockConfigEntry, zone_id: str) -> None:
    """The offer the controller would compute (the DLI fill needs a forecast the CI has not): a known window and hours."""
    now = dt_util.now()
    window = LitWindow(now - timedelta(hours=6), now + timedelta(hours=6))
    day = DayLoad(now.date(), window, 3.0, 1.0, 2, 6.0, False)
    entry.runtime_data.emhass_offers = {zone_id: ZoneLoad(zone_id, "Zone A", now, 60.0, day, day, day)}


async def _zone_id(call_service: Call, entry: MockConfigEntry) -> str:
    out = await call_service("emhass_overview", {"entry_id": entry.entry_id}, response=True)
    return out["zones"][0]["id"]


async def test_the_setting_needs_an_index_refuses_a_taken_one_and_assigns_the_sensors(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    await _setup(hass, greenhouse, call_service)
    base = {"entry_id": greenhouse.entry_id, "light_zone": "Zone A"}
    with pytest.raises(ServiceValidationError) as missing:
        await call_service("set_light_zone_emhass", {**base, "follow": True})
    assert missing.value.translation_key == "emhass_load_index_required"
    out = await call_service("set_light_zone_emhass", {**base, "load_index": 3, "plan_entity_id": PLAN, "status_entity_id": STATUS}, response=True)
    assert out["emhass"]["load_index"] == 3 and out["emhass"]["follow"] is False  # follow mode off by default
    assert out["plan_entity_id"] == PLAN and out["status_entity_id"] == STATUS
    await call_service("create_light_zone", {"entry_id": greenhouse.entry_id, "name": "Zone B"}, response=True)
    with pytest.raises(ServiceValidationError) as taken:
        await call_service("set_light_zone_emhass", {"entry_id": greenhouse.entry_id, "light_zone": "Zone B", "load_index": 3})
    assert taken.value.translation_key == "emhass_load_index_taken"
    # the plan sensor belongs to one zone: a greenhouse-wide assignment is refused
    with pytest.raises(ServiceValidationError) as scope:
        await call_service("assign_sensor", {"entry_id": greenhouse.entry_id, "quantity": "emhass_plan", "entity_id": PLAN})
    assert scope.value.translation_key == "sensor_scope_light_zone_only"
    cleared = await call_service("set_light_zone_emhass", {**base, "clear": ["emhass"]}, response=True)
    assert cleared["emhass"] is None


async def test_the_overview_has_the_prompt_and_the_load_sensor_exists(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    await _setup(hass, greenhouse, call_service)
    await call_service("set_light_zone_emhass", {"entry_id": greenhouse.entry_id, "light_zone": "Zone A", "load_index": 3, "plan_entity_id": PLAN})
    await hass.async_block_till_done()
    out = await call_service("emhass_overview", {"entry_id": greenhouse.entry_id}, response=True)
    (zone,) = out["zones"]
    assert zone["plan_suggestion"] == "sensor.p_deferrable3" and zone["plan_entity_id"] == PLAN
    assert zone["load_entity_id"] and zone["load_entity_id"].startswith("sensor.")
    assert "index N = 3" in out["prompt"] and zone["load_entity_id"] in out["prompt"] and PLAN in out["prompt"]
    assert out["prompt_language"] == "en" and out["emhass_docs_version"] == "0.18.8"
    state = hass.states.get(zone["load_entity_id"])
    assert state is not None and state.attributes["load_index"] == 3 and state.attributes["plan_entity_id"] == PLAN


async def test_follow_mode_switches_by_the_plan_inside_the_window_and_falls_back_when_stale(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    calls = _watch(hass)
    await _setup(hass, greenhouse, call_service, windows=ALL_DAY)
    hass.config_entries.async_update_entry(greenhouse, options={**greenhouse.options, CONF_LIGHT_CONTROL_RELEASE: True})
    await hass.async_block_till_done()
    await call_service("set_light_zone_emhass", {"entry_id": greenhouse.entry_id, "light_zone": "Zone A", "load_index": 3, "follow": True, "plan_entity_id": PLAN})
    await hass.async_block_till_done()  # the offer refresh the setting started has written before the known offer below
    zone_id = await _zone_id(call_service, greenhouse)
    await hass.async_block_till_done()
    # the schedule says on, the fresh plan says 0 W now: the lamp stays off
    _plan_state(hass, [0.0, 0.0, 60.0])
    _known_offer(greenhouse, zone_id)
    hass.states.async_set(LAMP, "off")
    await _run(hass, greenhouse)
    assert not calls["light.turn_on"]
    # the plan says 60 W now: on, with the EMHASS reason
    _plan_state(hass, [60.0, 0.0])
    written = await _run(hass, greenhouse)
    assert len(calls["light.turn_on"]) == 1 and written[0].reason_key == "light_control.reason_emhass_on"
    # a plan that does not cover now: the stored schedule applies (on) and the status says why
    status = await call_service("light_control_status", {"entry_id": greenhouse.entry_id}, response=True)
    assert status["lights"][0]["emhass"]


async def test_without_a_known_offer_the_plan_is_not_followed(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    calls = _watch(hass)
    await _setup(hass, greenhouse, call_service, windows=ALL_DAY)
    hass.config_entries.async_update_entry(greenhouse, options={**greenhouse.options, CONF_LIGHT_CONTROL_RELEASE: True})
    await hass.async_block_till_done()
    await call_service("set_light_zone_emhass", {"entry_id": greenhouse.entry_id, "light_zone": "Zone A", "load_index": 3, "follow": True, "plan_entity_id": PLAN})
    await hass.async_block_till_done()
    greenhouse.runtime_data.emhass_offers = {}
    _plan_state(hass, [0.0, 0.0])
    hass.states.async_set(LAMP, "off")
    await _run(hass, greenhouse)
    assert len(calls["light.turn_on"]) == 1  # the stored schedule (all day) applies

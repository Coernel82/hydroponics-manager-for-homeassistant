"""Stage E2 in the Home Assistant layer: the EMHASS setting of an electric heater, the overview with the heater section and the
heater sensor, and the gated heater control (fake switch entity, fake temperature sensor, mocked switch services).

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The pure parts are in ``tests/core/test_stage_e2.py``.
Generic entity ids only; the release is set on a mock entry only. Nothing here touches a live instance.
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.hydroponics_manager.const import CONF_HEATER_CONTROL_RELEASE
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

type Call = Callable[..., Awaitable[Any]]

SWITCH = "switch.test_heater"
TEMP = "sensor.test_floor_temperature"
OWN_TARGETS = [{"quantity": "air_temperature_optimum", "minimum": 10.0, "maximum": 18.0, "unit": "degC"}]


def _watch(hass: HomeAssistant) -> dict[str, list[ServiceCall]]:
    """Mock every service the heater executor may call."""
    calls = {f"switch.{n}": async_mock_service(hass, "switch", n) for n in ("turn_on", "turn_off")}
    calls["climate.set_hvac_mode"] = async_mock_service(hass, "climate", "set_hvac_mode")
    return calls


async def _heater(hass: HomeAssistant, greenhouse: MockConfigEntry, heat_system: MockConfigEntry, call_service: Call) -> None:
    """An auxiliary heater of 1500 W linked through a heating zone consumer (target 16 degC) to the greenhouse."""
    base = {"entry_id": heat_system.entry_id}
    await call_service("create_heat_consumer", {**base, "name": "Zone", "kind": "heating_zone", "target_id": greenhouse.entry_id, "target_temperature_c": 16}, response=True)
    await call_service("create_auxiliary_heater", {**base, "name": "Mat", "kind": "heat_mat", "power_w": 1500, "consumers": ["Zone"]}, response=True)
    hass.states.async_set(SWITCH, "off")
    hass.states.async_set(TEMP, "10.0", {"unit_of_measurement": "°C", "device_class": "temperature"})


async def test_the_heater_setting_needs_an_index_and_shares_the_index_space_with_the_light_zones(
    hass: HomeAssistant, greenhouse: MockConfigEntry, heat_system: MockConfigEntry, call_service: Call
) -> None:
    await _heater(hass, greenhouse, heat_system, call_service)
    base = {"entry_id": greenhouse.entry_id, "heater": "Mat"}
    with pytest.raises(ServiceValidationError) as missing:
        await call_service("set_heater_emhass", {**base, "follow": True})
    assert missing.value.translation_key == "emhass_load_index_required"
    with pytest.raises(ServiceValidationError) as unknown:
        await call_service("set_heater_emhass", {"entry_id": greenhouse.entry_id, "heater": "Nothing", "load_index": 1})
    assert unknown.value.translation_key == "heater_unknown"
    out = await call_service("set_heater_emhass", {**base, "load_index": 4, "control_entity_id": SWITCH, "temperature_entity_id": TEMP}, response=True)
    assert out["emhass"]["load_index"] == 4 and out["emhass"]["follow"] is False and out["temperature_entity_id"] == TEMP
    await call_service("create_light_zone", {"entry_id": greenhouse.entry_id, "name": "Zone A"}, response=True)
    with pytest.raises(ServiceValidationError) as taken:
        await call_service("set_light_zone_emhass", {"entry_id": greenhouse.entry_id, "light_zone": "Zone A", "load_index": 4})
    assert taken.value.translation_key == "emhass_load_index_taken"
    cleared = await call_service("set_heater_emhass", {**base, "clear": ["emhass"]}, response=True)
    assert cleared["emhass"] is None


async def test_the_overview_lists_the_heater_with_its_band_and_the_prompt_has_the_heater_section(
    hass: HomeAssistant, greenhouse: MockConfigEntry, heat_system: MockConfigEntry, call_service: Call
) -> None:
    await _heater(hass, greenhouse, heat_system, call_service)
    await call_service("set_heater_emhass", {"entry_id": greenhouse.entry_id, "heater": "Mat", "load_index": 4, "temperature_entity_id": TEMP})
    out = await call_service("emhass_overview", {"entry_id": greenhouse.entry_id}, response=True)
    (heater,) = out["heaters"]
    assert heater["name"] == "Mat" and heater["power_w"] == 1500
    thermal = heater["thermal"]
    assert thermal["band"]["minimum"] == 16 and thermal["start_temperature"] == 10.0
    assert thermal["heating_rate"]["value"] is None  # no heat capacity set: unknown, never invented
    assert "Electric heaters as thermal loads" in out["prompt"] and "index 4" in out["prompt"]
    assert out["heater_release_on"] is False


async def test_the_heater_control_switches_nothing_without_its_release_and_protects_from_frost_with_it(
    hass: HomeAssistant, greenhouse: MockConfigEntry, heat_system: MockConfigEntry, call_service: Call
) -> None:
    calls = _watch(hass)
    await _heater(hass, greenhouse, heat_system, call_service)
    base = {"entry_id": greenhouse.entry_id}
    await call_service("set_heater_emhass", {**base, "heater": "Mat", "load_index": 4, "control_entity_id": SWITCH, "temperature_entity_id": TEMP})
    types = (await call_service("list_inventory", base, response=True))["container_types"]
    if not any(row["name"] == "Eimer" for row in types):
        await call_service("create_container_type", {"name": "Eimer", "layout": "single", "orientation_model": "planar"})
    await call_service("create_spot", {**base, "name": "Bed A", "container_type": "Eimer"}, response=True)
    start = (dt_util.now() - timedelta(days=3)).isoformat()
    await call_service("plant", {**base, "start_event": "transplanting", "crop": "Lettuce", "spot": "Bed A", "start": start}, response=True)
    controller = greenhouse.runtime_data.heater_control
    assert await controller.reconcile("periodic") == []  # release off (the default): nothing at all
    status = await call_service("heater_control_status", base, response=True)
    assert "release_off" in status["heaters"][0]["block_codes"]
    requested = await call_service(
        "request_control_approval",
        {**base, "target_kind": "heater", "target": "Mat", "crop": "Lettuce", "own_targets": OWN_TARGETS, "person": "Anna"},
        response=True,
    )
    await call_service("grant_control_approval", {**base, "approval_id": requested["approval_id"], "person": "Anna"}, response=True)
    hass.config_entries.async_update_entry(greenhouse, options={**greenhouse.options, CONF_HEATER_CONTROL_RELEASE: True})
    await hass.async_block_till_done()
    controller = greenhouse.runtime_data.heater_control
    written = await controller.reconcile("periodic")
    await hass.async_block_till_done()
    assert [e.service for e in written] == ["switch.turn_on"] and calls["switch.turn_on"]  # 10 degC is below the minimum 16

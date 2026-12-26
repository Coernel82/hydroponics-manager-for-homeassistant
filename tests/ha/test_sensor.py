"""Sensors: greenhouse counts, heat-system stub status and the diagnostic module summary."""

from collections.abc import Awaitable, Callable
from typing import Any

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.const import DOMAIN
from custom_components.hydroponics_manager.core.modules import ALL_MODULES
from custom_components.hydroponics_manager.ha.sensor import count_modules_not_implemented
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er


def _entity(hass: HomeAssistant, entry: MockConfigEntry, key: str) -> er.RegistryEntry:
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{key}")
    assert entity_id is not None, key
    registry_entry = er.async_get(hass).async_get(entity_id)
    assert registry_entry is not None
    return registry_entry


async def test_greenhouse_sensors(
    hass: HomeAssistant, greenhouse: MockConfigEntry, sensor_state: Callable[[MockConfigEntry, str], str]
) -> None:
    """A fresh greenhouse has no slots and no plantings; the module counter follows the core probe, and most modules are filled."""
    assert sensor_state(greenhouse, "slots") == "0"
    assert sensor_state(greenhouse, "active_plantings") == "0"
    not_implemented = count_modules_not_implemented(greenhouse.runtime_data)
    assert sensor_state(greenhouse, "modules_not_implemented") == str(not_implemented)
    assert not_implemented < len(ALL_MODULES)
    assert _entity(hass, greenhouse, "modules_not_implemented").entity_category is EntityCategory.DIAGNOSTIC
    assert _entity(hass, greenhouse, "slots").translation_key == "slots"
    # No heat-system sensor on a greenhouse.
    assert er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{greenhouse.entry_id}_status") is None


async def test_heat_system_sensors(
    hass: HomeAssistant, heat_system: MockConfigEntry, sensor_state: Callable[[MockConfigEntry, str], str]
) -> None:
    """The heat system has a diagnostic status sensor: ``empty`` while it has no members."""
    assert sensor_state(heat_system, "status") == "empty"
    assert _entity(hass, heat_system, "status").entity_category is EntityCategory.DIAGNOSTIC
    not_implemented = count_modules_not_implemented(heat_system.runtime_data)
    assert sensor_state(heat_system, "modules_not_implemented") == str(not_implemented)
    assert not_implemented < len(ALL_MODULES)
    assert er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{heat_system.entry_id}_slots") is None


async def test_sensors_follow_service_changes(
    greenhouse: MockConfigEntry,
    tower_type_id: str,
    call_service: Callable[..., Awaitable[Any]],
    sensor_state: Callable[[MockConfigEntry, str], str],
) -> None:
    """The sensors update on the dispatcher signal sent by the services (no polling)."""
    await call_service(
        "create_spot",
        {"entry_id": greenhouse.entry_id, "name": "Tower", "container_type": tower_type_id},
    )
    assert sensor_state(greenhouse, "slots") == "24"
    assert sensor_state(greenhouse, "active_plantings") == "0"

    await call_service(
        "plant",
        {
            "start_event": "transplanting",
            "entry_id": greenhouse.entry_id,
            "crop": "Lettuce",
            "spot": "Tower",
            "start": "2026-01-01T00:00:00+00:00",
        },
    )
    assert sensor_state(greenhouse, "active_plantings") == "1"

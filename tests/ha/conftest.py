"""Fixtures for the Home Assistant layer tests (pytest-homeassistant-custom-component).

Run this directory on its own: ``pytest tests/ha``. ``tests/core/conftest.py`` installs a stub package into
``sys.modules`` that must not be active in the same session as the Home Assistant loader.
"""

import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

# The repository root (the folder that contains ``custom_components``) must be importable.
_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.const import (
    CONF_COMPASS_ANGLE,
    CONF_DEPTH,
    CONF_ENTRY_TYPE,
    CONF_WIDTH,
    DOMAIN,
    ENTRY_TYPE_GREENHOUSE,
    ENTRY_TYPE_HEAT_SYSTEM,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

COMPASS_ANGLE = 90.0


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Make Home Assistant find ``custom_components/hydroponics_manager``."""


@pytest.fixture(autouse=True)
def mock_storage(hass_storage: dict[str, Any]) -> dict[str, Any]:
    """Keep all stores in memory; the dict is {store key: {"version", "data", ...}}."""
    return hass_storage


async def _setup_entry(hass: HomeAssistant, title: str, data: dict[str, Any]) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title=title, data=data, unique_id=uuid4().hex)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
async def greenhouse(hass: HomeAssistant) -> MockConfigEntry:
    """A loaded greenhouse entry whose x axis points east (compass angle 90)."""
    return await _setup_entry(
        hass,
        "Test greenhouse",
        {
            CONF_ENTRY_TYPE: ENTRY_TYPE_GREENHOUSE,
            CONF_COMPASS_ANGLE: COMPASS_ANGLE,
            CONF_WIDTH: 6.0,
            CONF_DEPTH: 3.0,
        },
    )


@pytest.fixture
async def heat_system(hass: HomeAssistant) -> MockConfigEntry:
    """A loaded heat-system (stub) entry."""
    return await _setup_entry(hass, "Test heat system", {CONF_ENTRY_TYPE: ENTRY_TYPE_HEAT_SYSTEM})


@pytest.fixture
def call_service(hass: HomeAssistant) -> Callable[..., Awaitable[Any]]:
    """Call a service of the integration and wait until all updates are done."""

    async def _call(service: str, data: dict[str, Any], *, response: bool = False) -> Any:
        result = await hass.services.async_call(DOMAIN, service, data, blocking=True, return_response=response)
        await hass.async_block_till_done()
        return result

    return _call


@pytest.fixture
def sensor_state(hass: HomeAssistant) -> Callable[[MockConfigEntry, str], str]:
    """Return the state of the sensor with the given key of an entry."""

    def _state(entry: MockConfigEntry, key: str) -> str:
        entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{key}")
        assert entity_id is not None, f"no sensor {key} for {entry.title}"
        state = hass.states.get(entity_id)
        assert state is not None
        return state.state

    return _state


@pytest.fixture
async def tower_type_id(greenhouse: MockConfigEntry, call_service: Callable[..., Awaitable[Any]]) -> str:
    """An own tower container type with 8 slots per level and 3 levels (the shipped preset has no geometry)."""
    response = await call_service(
        "create_container_type",
        {
            "name": "Test tower",
            "layout": "ring",
            "orientation_model": "radial",
            "levels": 3,
            "slots_per_level": 8,
            "ring_radius": 0.2,
            "level_spacing": 0.3,
        },
        response=True,
    )
    return response["container_type_id"]

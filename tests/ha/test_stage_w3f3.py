"""Stage W3-F3: the hourly climate model, the greenhouse's heating power and the planting-out gates in Home Assistant.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. Open-Meteo is answered by
``aioclient_mock`` with synthetic hourly data (no network, no real site).
"""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
from test_stage_w3f2 import _mock

from custom_components.hydroponics_manager.ha.climate import STORE_KEY
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]


async def _owner_like(greenhouse: MockConfigEntry, call_service: Call) -> str:
    entry_id = greenhouse.entry_id
    await call_service("set_greenhouse_geometry", {"entry_id": entry_id, "compass_angle": 126, "width": 4.1, "depth": 3.1})
    await call_service("set_greenhouse_heights", {"entry_id": entry_id, "eave_height_m": 2.0, "ridge_height_m": 2.6})
    await call_service("set_greenhouse_envelope", {"entry_id": entry_id, "surfaces": [{"surface": "all", "material": "polyclear_16"}], "infiltration_class": "tight"})
    await call_service("set_floor_build_up", {"entry_id": entry_id, "preset": "very_well_insulated"})
    return entry_id


async def test_heating_power_set_note_clear_and_refusals(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = await _owner_like(greenhouse, call_service)
    env = await call_service("set_heating_power", {"entry_id": entry_id, "power_w": 1500, "note": "DEVImat DTIF-150"}, response=True)
    assert env["settings"]["heating_power_w"] == 1500 and env["settings"]["heating_power_note"] == "DEVImat DTIF-150"
    assert 500 < env["heat_capacity"]["value"] < 550 and env["heat_capacity"]["origin"] == "estimate"
    assert all(face["g_value"] == 0.7 for face in env["solar_faces"])
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_heating_power", {"entry_id": entry_id, "power_w": 10, "clear": True})
    assert error.value.translation_key == "value_set_and_cleared"
    env = await call_service("set_heating_power", {"entry_id": entry_id, "clear": True}, response=True)
    assert env["settings"]["heating_power_w"] is None and env["settings"]["heating_power_note"] is None
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_heating_power", {"entry_id": entry_id, "note": "only a note"})
    assert error.value.translation_key == "heating_power_missing"


async def test_climate_check_uses_the_greenhouse_power_and_the_field_mode(
    greenhouse: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock)
    entry_id = await _owner_like(greenhouse, call_service)
    await call_service("set_heating_power", {"entry_id": entry_id, "power_w": 1500, "note": "heating mat"})
    result = await call_service("climate_check", {"crop": "crop:solanum_lycopersicum", "entry_id": entry_id}, response=True)
    verdict = result["value"]["verdict"]
    assert verdict["heating"] == "set" and verdict["heating_power_w"] == 1500 and verdict["heating_origin"] == "greenhouse"
    assert verdict["model"] == "hourly" and "plant_out_soil" in verdict["unchecked"]
    assert result["value"]["greenhouse"]["capacity"]["origin"] == "estimate"
    assert any("heat capacity C" in a for a in result["assumptions"])
    field = await call_service("climate_check", {"crop": "crop:solanum_lycopersicum", "field": True}, response=True)
    assert field["value"]["verdict"]["model"] == "field" and field["value"]["field"] is True
    meta = result["climate"]
    assert meta["solar"] is True and meta["greenhouses"][entry_id]["heating"]["note"] == "heating mat"


async def test_new_settings_and_stale_statistics_are_fetched_again(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker, hass_storage: dict
) -> None:
    _mock(aioclient_mock)
    await call_service("climate_check", {"crop": "crop:solanum_lycopersicum"}, response=True)
    archive_calls = sum(1 for call in aioclient_mock.mock_calls if "archive" in str(call[1]))
    assert archive_calls == 1
    out = await call_service("set_climate_settings", {"albedo": 0.3, "vent_default_c": 24, "radiation_percentile": 20}, response=True)
    assert out["settings"]["albedo"]["value"] == 0.3 and out["settings"]["spin_up_days"]["origin"] == "developer default"
    # the radiation percentile makes the statistics stale; fetched a short time ago, a plain check does not fetch again
    stale = await call_service("climate_check", {"crop": "crop:solanum_lycopersicum"}, response=True)
    assert sum(1 for call in aioclient_mock.mock_calls if "archive" in str(call[1])) == 1
    assert any("other settings" in c for c in stale["climate"]["causes"])
    # "refresh" fetches it now (one request) with the new settings
    await call_service("set_climate_settings", {"refresh": True}, response=True)
    assert sum(1 for call in aioclient_mock.mock_calls if "archive" in str(call[1])) == 2
    assert hass_storage[STORE_KEY]["data"]["settings"]["radiation_percentile"] == 20

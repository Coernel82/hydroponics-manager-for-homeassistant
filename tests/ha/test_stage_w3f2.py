"""Stage W3-F2: climate check of the planting assistant (forecast and archive climatology, settings, cold nights).

Stage W3-F3: the mocked answers are hourly (temperature and radiation), the store keeps the hourly statistics.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. Open-Meteo is answered by
``aioclient_mock`` with synthetic temperatures (no network, no real site); the archive store keeps no coordinates.
"""

import math
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.hydroponics_manager.ha.climate import STORE_KEY
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]


def _hourly(first: date, days: int, frost: bool = False) -> dict[str, list[Any]]:
    """Synthetic hourly data (stage W3-F3 format): a seasonal mean with a daily swing, no sun."""
    times, temps = [], []
    for i in range(days * 24):
        moment = datetime(first.year, first.month, first.day) + timedelta(hours=i)
        mean = 9.0 - 10.0 * math.cos(2 * math.pi * (moment.timetuple().tm_yday - 15) / 365)
        times.append(moment.strftime("%Y-%m-%dT%H:%M"))
        temps.append(-5.0 if frost else round(mean - 4.0 * math.cos(2 * math.pi * (moment.hour - 4) / 24), 2))
    zero = [0.0] * len(times)
    return {"time": times, "temperature_2m": temps, "direct_normal_irradiance": zero, "diffuse_radiation": zero, "shortwave_radiation": zero}


def _mock(aioclient_mock: AiohttpClientMocker, frost: bool = False) -> None:
    today = datetime.now(UTC).date()
    archive_start = date(today.year - 10, 1, 1)
    archive = _hourly(archive_start, (date(today.year, 1, 1) - archive_start).days)
    aioclient_mock.get(
        "https://archive-api.open-meteo.com/v1/archive", params=None,
        json={"latitude": 1.0, "longitude": 2.0, "elevation": 3.0, "hourly": archive},
    )  # fmt: skip
    aioclient_mock.get("https://api.open-meteo.com/v1/forecast", params=None, json={"hourly": _hourly(today, 16, frost)})


async def test_climate_check_of_a_crop_and_the_store_keeps_no_site(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker, hass_storage: dict
) -> None:
    _mock(aioclient_mock)
    result = await call_service("climate_check", {"crop": "crop:fragaria_ananassa"}, response=True)
    assert result["status"] in ("estimated", "unknown")
    verdict = result["value"]["verdict"]
    assert verdict["heating"] == "none" and result["climate"]["climatology"] is True
    assert result["climate"]["archive"]["years"] == 10 and result["attribution"]
    stored = hass_storage[STORE_KEY]["data"]
    assert "latitude" not in str(stored) and "elevation" not in stored and len(stored["location"]) == 12
    assert stored["statistics"]["format"] == "hourly_climatology_v1" and "time" not in stored["statistics"]
    assert len(aioclient_mock.mock_calls) == 2  # one forecast, one archive
    await call_service("climate_check", {"crop": "crop:fragaria_ananassa"}, response=True)
    assert len(aioclient_mock.mock_calls) == 2  # both kept: no new request


async def test_settings_set_clear_and_refusals(greenhouse: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker) -> None:
    _mock(aioclient_mock)
    out = await call_service("set_climate_settings", {"window_days": 5, "cold_percentile": 20}, response=True)
    assert out["settings"]["window_days"] == {"value": 5, "origin": "own", "default": 7, "min": 0, "max": 30}
    out = await call_service("set_climate_settings", {"clear": ["all"]}, response=True)
    assert out["settings"]["window_days"]["origin"] == "developer default"
    with pytest.raises(ServiceValidationError):
        await call_service("set_climate_settings", {"window_days": 5, "clear": ["window_days"]}, response=True)
    with pytest.raises(ServiceValidationError):
        await call_service("climate_check", {}, response=True)


async def test_proposal_and_steps_carry_the_climate(greenhouse: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker) -> None:
    _mock(aioclient_mock)
    steps = await call_service("assistant_plan_steps", {}, response=True)
    assert "climate" not in steps or steps["plan"] is None  # without a plan: no steps
    proposal = await call_service("propose_assistant_plan", {}, response=True)
    assert "climate" in proposal and proposal["climate"]["settings"]["years"]["value"] == 10


async def test_cold_nights_without_plantings_are_empty(
    greenhouse: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock, frost=True)
    risks = await call_service("climate_risks", {}, response=True)
    assert risks["value"] == [] and risks["status"] == "estimated"

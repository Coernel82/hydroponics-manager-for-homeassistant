"""Stage W3-E: InfluxDB 2 as history source (options flow with connection test, source selection, fallback, coverage).

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The same behaviour runs on Windows through
the handler harness ``review/s2_backend/t_w3e.py`` against a fake InfluxDB HTTP server. Here InfluxDB is answered by
``aioclient_mock``; the recorder is not loaded in these tests, so InfluxDB is the only history source. No network, the
token is a fake.
"""

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker, AiohttpClientMockResponse

from custom_components.hydroponics_manager.diagnostics import async_get_config_entry_diagnostics
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util

URL = "http://influx.test:8086"
TOKEN = "fake-token-for-tests-only"
OPTIONS = {
    "influxdb_url": URL,
    "influxdb_token": TOKEN,
    "influxdb_org": "home",
    "influxdb_bucket": "ha",
    "influxdb_verify_ssl": True,
}


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _answer(flux: str) -> str:
    """CSV like InfluxDB 2 for the queries of the integration: the tank level fell 100 -> 90 L in the last two days."""
    now = dt_util.utcnow()
    if "limit(n: 1)" in flux:
        return ",result,table,_time,_value\r\n"
    if "first()" in flux:
        return (
            ",result,table,_time,_measurement,entity_id,domain\r\n"
            f",first,0,{_iso(now - timedelta(days=400))},L,tank,sensor\r\n"
            f",last,1,{_iso(now - timedelta(hours=1))},L,tank,sensor\r\n"
        )
    start = re.search(r"range\(start: ([0-9T:.\-]+Z)", flux).group(1)
    begin = datetime.fromisoformat(start.replace("Z", "+00:00"))
    rows = [(begin + timedelta(hours=2), 100.0), (begin + timedelta(hours=20), 95.0), (now - timedelta(hours=2), 90.0)]
    return ",result,table,_time,_value,_measurement\r\n" + "".join(f",series,0,{_iso(t)},{v},L\r\n" for t, v in rows)


def _mock_influx(aioclient_mock: AiohttpClientMocker, status: int = 200) -> None:
    async def side_effect(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        flux = data.decode() if isinstance(data, bytes) else str(data)
        if status != 200:  # noqa: PLR2004
            return AiohttpClientMockResponse(method, url, status=status, text='{"code":"unauthorized"}')
        return AiohttpClientMockResponse(method, url, text=_answer(flux))

    aioclient_mock.get(f"{URL}/health", json={"status": "pass"})
    aioclient_mock.post(f"{URL}/api/v2/query", side_effect=side_effect)


async def _options_influx_form(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert list(result["menu_options"]) == ["modules", "influxdb"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "influxdb"})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "influxdb"
    return result


async def test_options_flow_connection_ok(hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker) -> None:
    _mock_influx(aioclient_mock)
    result = await _options_influx_form(hass, greenhouse)
    result = await hass.config_entries.options.async_configure(result["flow_id"], dict(OPTIONS))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert greenhouse.options["influxdb_token"] == TOKEN
    assert greenhouse.runtime_data.influx is not None
    sent = [call for call in aioclient_mock.mock_calls if call[0].upper() == "POST"]
    assert len(sent) == 1 and sent[0][3]["Authorization"] == f"Token {TOKEN}"
    diagnostics = await async_get_config_entry_diagnostics(hass, greenhouse)
    assert TOKEN not in str(diagnostics) and URL not in str(diagnostics)


async def test_options_flow_unauthorized_is_not_retried(
    hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock_influx(aioclient_mock, status=401)
    result = await _options_influx_form(hass, greenhouse)
    result = await hass.config_entries.options.async_configure(result["flow_id"], dict(OPTIONS))
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"base": "invalid_auth"}
    assert sum(call[0].upper() == "POST" for call in aioclient_mock.mock_calls) == 1
    assert "influxdb_token" not in greenhouse.options


async def test_options_flow_unreachable(hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker) -> None:
    import aiohttp  # noqa: PLC0415

    aioclient_mock.get(f"{URL}/health", exc=aiohttp.ClientConnectionError())
    result = await _options_influx_form(hass, greenhouse)
    result = await hass.config_entries.options.async_configure(result["flow_id"], dict(OPTIONS))
    assert result["errors"] == {"base": "cannot_connect"}


async def test_options_modules_keep_influx(hass: HomeAssistant, greenhouse: MockConfigEntry) -> None:
    hass.config_entries.async_update_entry(greenhouse, options=dict(OPTIONS))
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(greenhouse.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "modules"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"module_c": False})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert greenhouse.options["influxdb_token"] == TOKEN and greenhouse.options["module_c"] is False


async def test_history_from_influx_and_coverage(
    hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker, call_service: Any
) -> None:
    _mock_influx(aioclient_mock)
    hass.config_entries.async_update_entry(greenhouse, options=dict(OPTIONS))
    await hass.config_entries.async_reload(greenhouse.entry_id)
    await hass.async_block_till_done()
    entry_id = greenhouse.entry_id
    await call_service("create_circuit", {"entry_id": entry_id, "name": "Main"})
    await call_service("set_level_sensor", {"entry_id": entry_id, "circuit": "Main", "level_entity_id": "sensor.tank", "level_unit": "L"})
    out = await call_service("water_uptake", {"entry_id": entry_id, "circuit": "Main", "window_days": 3}, response=True)
    assert out["history_source"] == "influxdb"
    assert out["history_sources"] == {"sensor.tank": "influxdb"}
    assert abs(out["value"] - 10.0) < 1e-9
    coverage = await call_service("history_sources", {"entry_id": entry_id}, response=True)
    assert coverage["influxdb"]["status"] == "ok" and coverage["recorder"] == {"loaded": False}
    row = coverage["sensors"][0]
    assert row["entity_id"] == "sensor.tank" and row["influxdb"]["found"] is True and row["source"] == "influxdb"
    assert TOKEN not in str(coverage) and URL not in str(coverage)


async def test_without_any_history_source(greenhouse: MockConfigEntry, call_service: Any) -> None:
    entry_id = greenhouse.entry_id
    await call_service("create_circuit", {"entry_id": entry_id, "name": "Main"})
    out = await call_service("water_uptake", {"entry_id": entry_id, "circuit": "Main", "window_days": 3}, response=True)
    assert out["status"] == "unknown" and out["history_source"] == "none"
    coverage = await call_service("history_sources", {"entry_id": entry_id}, response=True)
    assert coverage["influxdb"]["configured"] is False and coverage["influxdb"]["status"] == "not_configured"

"""Stage IW: optional InfluxDB writing (switch in the options flow, scheduler step, status service, demo guard).

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The pure parts (prefix, escaping, gate,
backoff, the source-level path check) run in ``tests/core/test_stage_iw.py``. Here InfluxDB is answered by
``aioclient_mock``; nothing leaves the test, the token is a fake, and the collection of values is replaced by a fixed set
of points so that only the HTTP behaviour is under test.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.hydroponics_manager.core.influx_write import WritePoint
from custom_components.hydroponics_manager.diagnostics import async_get_config_entry_diagnostics
from custom_components.hydroponics_manager.ha import influx_write as ha_write
from custom_components.hydroponics_manager.ha.world import WORLD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

URL = "http://influx.test:8086"
TOKEN = "fake-token-for-tests-only"
WRITE_URL = f"{URL}/api/v2/write"
BASE = {"influxdb_url": URL, "influxdb_token": TOKEN, "influxdb_org": "home", "influxdb_bucket": "ha", "influxdb_verify_ssl": True}
HOUR = datetime(2026, 11, 4, 10, 30, tzinfo=UTC)


def _points(*_args: Any, **_kwargs: Any) -> list[WritePoint]:
    return [
        WritePoint("hydroponics_climate_forecast", {"entry_id": "x", "source": "hydroponics_manager", "kind": "calculated"}, {"inside_min_c": 4.5}, HOUR),
        WritePoint("hydroponics_self_sufficiency_forecast", {"entry_id": "x", "source": "hydroponics_manager", "kind": "forecast"}, {"covered_percent": 40.0}, HOUR),
    ]


async def _collect_nothing(*_args: Any, **_kwargs: Any) -> list[WritePoint]:
    return []


async def _collect_fixed(*_args: Any, **_kwargs: Any) -> list[WritePoint]:
    return _points()


def _writes(aioclient_mock: AiohttpClientMocker) -> list[Any]:
    return [call for call in aioclient_mock.mock_calls if call[1].path == "/api/v2/write"]


async def _configure(hass: HomeAssistant, entry: MockConfigEntry, *, write: bool | None) -> None:
    options = dict(BASE) if write is None else {**BASE, "influxdb_write": write}
    hass.config_entries.async_update_entry(entry, options=options)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def test_the_switch_is_off_by_default_in_the_options_flow(
    hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{URL}/health", json={"status": "pass"})
    aioclient_mock.post(f"{URL}/api/v2/query", text=",result,table,_time,_value\r\n")
    result = await hass.config_entries.options.async_init(greenhouse.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "influxdb"})
    assert "influxdb_write" in result["data_schema"].schema
    result = await hass.config_entries.options.async_configure(result["flow_id"], dict(BASE))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert greenhouse.options["influxdb_write"] is False
    assert greenhouse.runtime_data.influx_writer is not None and greenhouse.runtime_data.influx_writer.enabled is False
    assert _writes(aioclient_mock) == []


async def test_switch_off_means_zero_calls(hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker, monkeypatch: pytest.MonkeyPatch) -> None:
    await _configure(hass, greenhouse, write=None)
    monkeypatch.setattr(ha_write, "async_collect", _collect_fixed)
    aioclient_mock.clear_requests()
    assert await ha_write.async_write_influx(hass, greenhouse, HOUR) == "disabled"
    assert aioclient_mock.call_count == 0  # no request of any kind, not even to InfluxDB's read side


async def test_without_influxdb_there_is_no_writer(hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker) -> None:
    assert greenhouse.runtime_data.influx_writer is None
    assert await ha_write.async_write_influx(hass, greenhouse, HOUR) == "disabled"
    assert aioclient_mock.call_count == 0


async def test_switch_on_writes_one_request_to_the_write_endpoint_only(
    hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _configure(hass, greenhouse, write=True)
    monkeypatch.setattr(ha_write, "async_collect", _collect_fixed)
    aioclient_mock.clear_requests()
    aioclient_mock.post(WRITE_URL, status=204)
    assert await ha_write.async_write_influx(hass, greenhouse, HOUR) == "written"
    assert aioclient_mock.call_count == 1
    method, url, data, headers = aioclient_mock.mock_calls[0]
    assert method.upper() == "POST" and str(url).split("?")[0] == WRITE_URL
    assert url.query == {"org": "home", "bucket": "ha", "precision": "s"} or dict(url.query) == {"org": "home", "bucket": "ha", "precision": "s"}
    assert headers["Authorization"] == f"Token {TOKEN}"
    lines = data.decode().split("\n")
    assert len(lines) == 2 and all(line.startswith("hydroponics_") for line in lines)
    assert lines[0].endswith(f" {int(HOUR.timestamp())}")
    # the status service, and nothing secret in it
    out = await hass.services.async_call("hydroponics_manager", "influx_write_status", {"entry_id": greenhouse.entry_id}, blocking=True, return_response=True)
    assert out["state"] == "on" and out["writes"] == 1 and out["points"] == 2 and out["last_error"] is None
    assert out["measurement_prefix"] == "hydroponics_" and out["written_measurements"] == sorted(p.measurement for p in _points())
    assert TOKEN not in str(out) and URL not in str(out)
    diagnostics = await async_get_config_entry_diagnostics(hass, greenhouse)
    assert TOKEN not in str(diagnostics) and URL not in str(diagnostics)
    # the same hour again: no second request
    assert await ha_write.async_write_influx(hass, greenhouse, HOUR + timedelta(minutes=15)) == "not_due"
    assert aioclient_mock.call_count == 1


async def test_unknown_values_are_skipped_and_nothing_is_sent(
    hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _configure(hass, greenhouse, write=True)
    monkeypatch.setattr(ha_write, "async_collect", _collect_nothing)
    aioclient_mock.clear_requests()
    assert await ha_write.async_write_influx(hass, greenhouse, HOUR) == "nothing"
    assert aioclient_mock.call_count == 0
    assert greenhouse.runtime_data.influx_writer.status.last_skipped == "nothing_known"


async def test_the_demo_never_writes(
    hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _configure(hass, greenhouse, write=True)
    monkeypatch.setattr(ha_write, "async_collect", _collect_fixed)
    aioclient_mock.clear_requests()
    aioclient_mock.post(WRITE_URL, status=204)
    # the demo of the greenhouse is on: the scheduler step is skipped
    greenhouse.runtime_data.demo = object()
    assert await ha_write.async_write_influx(hass, greenhouse, HOUR) == "demo"
    greenhouse.runtime_data.demo = None
    # a call inside the demo world: the writer itself refuses
    token = WORLD.set(object())  # type: ignore[arg-type]
    try:
        assert await greenhouse.runtime_data.influx_writer.async_write(_points(), HOUR) == "demo"
    finally:
        WORLD.reset(token)
    assert aioclient_mock.call_count == 0
    out = await hass.services.async_call("hydroponics_manager", "influx_write_status", {"entry_id": greenhouse.entry_id}, blocking=True, return_response=True)
    assert out["writes"] == 0 and out["last_skipped"] == "demo"


async def test_an_http_error_is_reported_and_not_retried_in_a_loop(
    hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _configure(hass, greenhouse, write=True)
    monkeypatch.setattr(ha_write, "async_collect", _collect_fixed)
    aioclient_mock.clear_requests()
    aioclient_mock.post(WRITE_URL, status=500, text="boom")
    assert await ha_write.async_write_influx(hass, greenhouse, HOUR) == "failed"
    assert aioclient_mock.call_count == 1
    for minutes in (1, 15, 29):
        assert await ha_write.async_write_influx(hass, greenhouse, HOUR + timedelta(minutes=minutes)) == "not_due"
    assert aioclient_mock.call_count == 1
    out = await hass.services.async_call("hydroponics_manager", "influx_write_status", {"entry_id": greenhouse.entry_id}, blocking=True, return_response=True)
    assert out["state"] == "error" and out["last_error"] == "write_failed" and out["failures"] == 1 and out["writes"] == 0
    assert "boom" not in str(out)
    # the next clock hour tries once more
    aioclient_mock.clear_requests()
    aioclient_mock.post(WRITE_URL, status=204)
    assert await ha_write.async_write_influx(hass, greenhouse, HOUR + timedelta(hours=1)) == "written"
    assert aioclient_mock.call_count == 1


async def test_a_refused_token_stops_all_writing_until_the_options_are_saved(
    hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _configure(hass, greenhouse, write=True)
    monkeypatch.setattr(ha_write, "async_collect", _collect_fixed)
    aioclient_mock.clear_requests()
    aioclient_mock.post(WRITE_URL, status=401, text='{"code":"unauthorized"}')
    assert await ha_write.async_write_influx(hass, greenhouse, HOUR) == "refused"
    for hours in (1, 2, 5):
        assert await ha_write.async_write_influx(hass, greenhouse, HOUR + timedelta(hours=hours)) == "refused"
    assert aioclient_mock.call_count == 1
    out = await hass.services.async_call("hydroponics_manager", "influx_write_status", {"entry_id": greenhouse.entry_id}, blocking=True, return_response=True)
    assert out["state"] == "refused" and out["refused"] is True


async def test_unreachable_is_reported_once_per_hour(
    hass: HomeAssistant, greenhouse: MockConfigEntry, aioclient_mock: AiohttpClientMocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    import aiohttp  # noqa: PLC0415

    await _configure(hass, greenhouse, write=True)
    monkeypatch.setattr(ha_write, "async_collect", _collect_fixed)
    aioclient_mock.clear_requests()
    aioclient_mock.post(WRITE_URL, exc=aiohttp.ClientConnectionError())
    assert await ha_write.async_write_influx(hass, greenhouse, HOUR) == "failed"
    assert await ha_write.async_write_influx(hass, greenhouse, HOUR + timedelta(minutes=20)) == "not_due"
    assert aioclient_mock.call_count == 1
    assert greenhouse.runtime_data.influx_writer.status.last_error == "unreachable"


async def test_the_status_service_without_influxdb(greenhouse: MockConfigEntry, call_service: Any) -> None:
    out = await call_service("influx_write_status", {"entry_id": greenhouse.entry_id}, response=True)
    assert out["state"] == "not_configured" and out["enabled"] is False and out["configured"] is False
    assert out["measurements"] == [
        "hydroponics_climate_forecast", "hydroponics_collector_yield_forecast", "hydroponics_self_sufficiency_forecast",
    ]

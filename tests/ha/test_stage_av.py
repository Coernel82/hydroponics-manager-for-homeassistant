"""Stage AV: the availability switch per heat source (owner decision 2026-11-04) in the Home Assistant layer.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. Open-Meteo is answered by ``aioclient_mock``
(no network). The switch is information only: mock services that could switch a heater must stay uncalled.
"""

from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
from test_stage_hs import _open_meteo, _watch_switching
from test_stage_w3f2 import _mock
from test_stage_w3f3 import _owner_like

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]

NOT_MOUNTED = "noch nicht montiert"


async def _listed(call_service: Call, entry: MockConfigEntry) -> dict[str, Any]:
    return await call_service("list_heat_system", {"entry_id": entry.entry_id}, response=True)


async def _arrays(call_service: Call, entry_id: str, names: tuple[str, ...]) -> None:
    await call_service("create_collector_type", {"name": "Test flat", "design": "flat_plate", "eta0": 0.8, "a1": 4.0, "a2": 0.01})
    for name in names:
        await call_service(
            "create_collector_array",
            {"entry_id": entry_id, "name": name, "collector_type": "Test flat", "area_m2": 2.0, "azimuth_deg": 180, "tilt_deg": 30},
        )


async def test_every_heat_source_kind_can_be_marked_with_a_note_and_restored(
    hass: HomeAssistant, heat_system: MockConfigEntry, call_service: Call
) -> None:
    switching = _watch_switching(hass)
    entry_id = heat_system.entry_id
    await _arrays(call_service, entry_id, ("Roof 1",))
    await call_service("create_heat_storage", {"entry_id": entry_id, "name": "Buffer", "volume_l": 500})
    await call_service("create_auxiliary_heater", {"entry_id": entry_id, "name": "DEVImat", "kind": "heat_mat", "power_w": 1500})
    for kind, source in (("collector_array", "Roof 1"), ("heat_storage", "Buffer"), ("auxiliary_heater", "DEVImat")):
        answer = await call_service(
            "set_heat_source_available",
            {"entry_id": entry_id, "kind": kind, "source": source, "available": False, "note": NOT_MOUNTED},
            response=True,
        )
        assert answer["available"] is False and answer["available_note"] == NOT_MOUNTED and answer["kind"] == kind
    listed = await _listed(call_service, heat_system)
    for row in (listed["collector_arrays"][0], listed["heat_storages"][0], listed["auxiliary_heaters"][0]):
        assert row["available"] is False and row["available_note"] == NOT_MOUNTED and row["available_changed_at"]
    # available again without a note: the old note stays unless an empty one is given
    await call_service("set_heat_source_available", {"entry_id": entry_id, "kind": "collector_array", "source": "Roof 1", "available": True})
    row = (await _listed(call_service, heat_system))["collector_arrays"][0]
    assert row["available"] is True and row["available_note"] == NOT_MOUNTED
    await call_service("set_heat_source_available", {"entry_id": entry_id, "kind": "collector_array", "source": "Roof 1", "available": True, "note": ""})
    assert (await _listed(call_service, heat_system))["collector_arrays"][0]["available_note"] is None
    assert not switching  # the switch actuates nothing


async def test_the_availability_service_refuses_a_missing_source_and_a_missing_heating_power(
    heat_system: MockConfigEntry, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_heat_source_available", {"entry_id": heat_system.entry_id, "kind": "heat_storage", "available": False})
    assert error.value.translation_key == "availability_source_required"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_heat_source_available", {"entry_id": greenhouse.entry_id, "kind": "greenhouse_heating", "available": False})
    assert error.value.translation_key == "availability_heating_power_missing"


async def test_the_yield_lists_an_unavailable_array_as_excluded_and_sums_the_others(
    heat_system: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker
) -> None:
    entry_id = heat_system.entry_id
    _open_meteo(aioclient_mock, date(2026, 6, 1))
    await _arrays(call_service, entry_id, ("Roof 1", "Roof 2"))
    both = await call_service("collector_yield", {"entry_id": entry_id, "day": "2026-06-01", "mean_collector_temp_c": 50}, response=True)
    await call_service("set_heat_source_available", {"entry_id": entry_id, "kind": "collector_array", "source": "Roof 2", "available": False, "note": NOT_MOUNTED})
    one = await call_service("collector_yield", {"entry_id": entry_id, "day": "2026-06-01", "mean_collector_temp_c": 50}, response=True)
    rows = {r["name"]: r for r in one["arrays"]}
    assert rows["Roof 2"]["status"] == "excluded" and rows["Roof 2"]["excluded"] is True and rows["Roof 2"]["value"] is None
    assert rows["Roof 2"]["causes_keys"][0]["key"] == "availability.collector_array_excluded"
    assert rows["Roof 1"]["value"]["kwh"] == pytest.approx(both["total_kwh"] / 2)
    assert one["total_kwh"] == pytest.approx(rows["Roof 1"]["value"]["kwh"])  # the total counts the available array only
    assert "availability.collector_array_excluded" in {n["key"] for n in one["assumptions_keys"]}
    await call_service("set_heat_source_available", {"entry_id": entry_id, "kind": "collector_array", "source": "Roof 1", "available": False})
    none = await call_service("collector_yield", {"entry_id": entry_id, "day": "2026-06-01"}, response=True)
    assert none["status"] == "unknown" and none["total_kwh"] is None  # the InfluxDB write skips it: no forecast point
    assert [c["key"] for c in none["causes_keys"]][0] == "availability.no_collector_available"
    assert all(r["status"] == "excluded" for r in none["arrays"])


async def test_the_climate_check_runs_without_the_heating_when_it_is_marked_as_not_available(
    greenhouse: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock)
    entry_id = await _owner_like(greenhouse, call_service)
    await call_service("set_heating_power", {"entry_id": entry_id, "power_w": 1500, "note": "DEVImat"})
    on = await call_service("climate_check", {"crop": "crop:solanum_lycopersicum", "entry_id": entry_id}, response=True)
    assert on["value"]["verdict"]["heating"] == "set"
    marked = await call_service(
        "set_heat_source_available", {"entry_id": entry_id, "kind": "greenhouse_heating", "available": False, "note": NOT_MOUNTED}, response=True
    )
    assert marked["available"] is False and marked["available_note"] == NOT_MOUNTED
    env = await call_service("greenhouse_envelope", {"entry_id": entry_id}, response=True)
    assert env["settings"]["heating_available"] is False and env["settings"]["heating_available_note"] == NOT_MOUNTED
    assert env["settings"]["heating_power_w"] == 1500  # the number stays; only the mark changes
    off = await call_service("climate_check", {"crop": "crop:solanum_lycopersicum", "entry_id": entry_id}, response=True)
    verdict = off["value"]["verdict"]
    assert verdict["heating"] == "unavailable" and verdict["heating_power_w"] is None and verdict["earliest_heated"] is None
    keys = {n["key"] for n in off["assumptions_keys"]}
    assert {"availability.greenhouse_heating_excluded", "availability.climate_as_if_absent"} <= keys
    assert verdict["needed_power_w"] == on["value"]["verdict"]["needed_power_w"]  # the need itself does not depend on the mark
    await call_service("set_heat_source_available", {"entry_id": entry_id, "kind": "greenhouse_heating", "available": True})
    again = await call_service("climate_check", {"crop": "crop:solanum_lycopersicum", "entry_id": entry_id}, response=True)
    assert again["value"]["verdict"]["heating"] == "set"

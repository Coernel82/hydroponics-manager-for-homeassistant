"""Stage W3-D: greenhouse envelope (materials per surface, floor build-up, infiltration, H = H_T + H_V), wind source,
heat demand from the envelope and the night-cooling calibration without history.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The same behaviour runs on Windows through
the handler harness ``review/s2_backend/t_w3d.py`` (with a synthetic recorder history for the calibration fit). No
network, no real site.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]


async def _shell(greenhouse: MockConfigEntry, call_service: Call) -> str:
    entry_id = greenhouse.entry_id
    await call_service("set_greenhouse_geometry", {"entry_id": entry_id, "compass_angle": 126, "width": 4.1, "depth": 3.1})
    await call_service("set_greenhouse_heights", {"entry_id": entry_id, "eave_height_m": 2.0, "ridge_height_m": 2.6})
    return entry_id


async def test_envelope_is_unknown_until_materials_floor_and_class_are_set(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = await _shell(greenhouse, call_service)
    env = await call_service("greenhouse_envelope", {"entry_id": entry_id}, response=True)
    assert env["status"] == "unknown" and env["value"]["floor"] is None
    assert [s["key"] for s in env["value"]["surfaces"]] == ["wall_0", "roof_0", "wall_1", "wall_2", "roof_2", "wall_3", "floor"]
    env = await call_service(
        "set_greenhouse_envelope",
        {"entry_id": entry_id, "surfaces": [{"surface": "all", "material": "twin_wall_unknown"}], "infiltration_class": "tight"},
        response=True,
    )
    assert env["value"]["h_t"] is None and env["status"] == "unknown"
    env = await call_service("set_floor_build_up", {"entry_id": entry_id, "preset": "very_well_insulated"}, response=True)
    assert env["value"]["floor"]["u_whole"] == pytest.approx(0.212, abs=0.0005)
    assert env["value"]["floor"]["u_below_heating_plane"] == pytest.approx(0.216, abs=0.0005)
    env = await call_service("set_greenhouse_envelope", {"entry_id": entry_id, "surfaces": [{"surface": "all", "material": "pc_twin_16"}]}, response=True)
    assert env["status"] == "estimated"
    total = env["value"]["h_total"]
    assert total["low"] < total["high"] and env["value"]["h_used_origin"] == "envelope"


async def test_refusals(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = await _shell(greenhouse, call_service)
    for data, key in (
        ({"surfaces": [{"surface": "roof_1", "material": "pc_twin_8"}]}, "surface_unknown"),
        ({"surfaces": [{"surface": "all", "u_value": 2.0, "clear": ["u_value"]}]}, "value_set_and_cleared"),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await call_service("set_greenhouse_envelope", {"entry_id": entry_id, **data})
        assert error.value.translation_key == key
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_floor_build_up", {"entry_id": entry_id, "wall_thickness_m": 0.1})
    assert error.value.translation_key == "floor_not_set"


async def test_wind_sensor_and_heat_demand_range(
    hass: HomeAssistant, greenhouse: MockConfigEntry, heat_system: MockConfigEntry, call_service: Call
) -> None:
    entry_id = await _shell(greenhouse, call_service)
    await call_service("set_floor_build_up", {"entry_id": entry_id, "preset": "very_well_insulated"})
    await call_service(
        "set_greenhouse_envelope",
        {"entry_id": entry_id, "surfaces": [{"surface": "all", "material": "pc_twin_10"}], "infiltration_class": "tight"},
    )
    hass.states.async_set("sensor.wind", "7.2", {"unit_of_measurement": "km/h"})
    await call_service("assign_sensor", {"entry_id": entry_id, "quantity": "wind_speed", "entity_id": "sensor.wind"})
    env = await call_service("greenhouse_envelope", {"entry_id": entry_id}, response=True)
    assert env["wind"]["source"] == "sensor" and env["wind"]["speed_m_s"] == pytest.approx(2.0)
    hass.states.async_set("switch.floor_heating", "off")
    out = await call_service("assign_sensor", {"entry_id": entry_id, "quantity": "heating_state", "entity_id": "switch.floor_heating"}, response=True)
    assert out["unit"] == "state"
    await call_service(
        "create_heat_consumer",
        {"entry_id": heat_system.entry_id, "name": "Zone", "kind": "heating_zone", "target_id": entry_id, "target_temperature_c": 18},
    )
    demand = await call_service(
        "heat_demand", {"entry_id": heat_system.entry_id, "consumer": "Zone", "outdoor_temps_c": [8], "solar_gains_w": [0]}, response=True
    )
    total = env["value"]["h_total"]
    assert demand["value"]["kwh"] is None and demand["ua_w_per_k"]["origin"] == "envelope"
    assert demand["value"]["kwh_low"] == pytest.approx(total["low"] * 10 / 1000)
    assert demand["value"]["kwh_high"] == pytest.approx(total["high"] * 10 / 1000)


async def test_calibration_names_what_is_missing(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = await _shell(greenhouse, call_service)
    cal = await call_service("envelope_calibration", {"entry_id": entry_id}, response=True)
    assert cal["status"] == "unknown" and cal["value"] is None and len(cal["causes"]) == 2
    scene = await call_service("greenhouse_scene", {"entry_id": entry_id}, response=True)
    assert {s["kind"] for s in scene["value"]["greenhouse"]["surfaces"]} == {None}

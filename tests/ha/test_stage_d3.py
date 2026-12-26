"""Stage D3: dimmable grow lights and update_grow_light (developer decision 7), the dim value of a schedule, the dew rule
default (10), the lock request only with a lock entity (23), heat-system sensors in their own entry with the migration
at entry setup (27). Decisions 24 and 25 are in ``test_services_heat.py``.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The same behaviour runs on Windows
through the handler harness ``review/s2_backend/t_d3.py``.
"""

import json
from collections.abc import Awaitable, Callable
from typing import Any

import probatio as vol
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.core.disease_defaults import DEFAULTS
from custom_components.hydroponics_manager.core.model.circuit import MeasuredQuantity, SensorAssignment
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]

#: Local noon without an offset: the service reads a naive time in the Home Assistant time zone, so it lies inside the
#: 06:00-21:00 window whatever zone the test instance uses (an aware 12:00 UTC would be 05:00 in US/Pacific).
NOON = "2026-05-01T12:00:00"


async def test_dimmable_lamp_and_update_grow_light(greenhouse: MockConfigEntry, call_service: Call) -> None:
    gh = {"entry_id": greenhouse.entry_id}
    await call_service("create_light_zone", {**gh, "name": "Zone"})
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_grow_light", {**gh, "name": "Lamp", "entity_id": "switch.lamp", "power_w": 80, "dim_entity_id": "number.dim"})
    assert error.value.translation_key == "dim_settings_need_dimmable"
    created = await call_service(
        "create_grow_light",
        {**gh, "name": "Lamp", "entity_id": "light.lamp", "power_w": 80, "light_zone": "Zone", "dimmable": True, "dim_entity_id": "number.dim",
         "min_dim_percent": 20, "efficiency_umol_j": 2.5, "spectrum_preset": "custom", "spectrum_shares": {"blue": 0.2, "red": 0.7}, "standby_w": 0.5},
        response=True,
    )
    row = next(g for g in (await call_service("list_inventory", gh, response=True))["grow_lights"] if g["id"] == created["grow_light_id"])
    assert row["dimmable"] is True and row["dim_entity_id"] == "number.dim" and row["min_dim_percent"] == 20
    assert row["spectrum_shares"] == {"blue": 0.2, "green": None, "red": 0.7, "far_red": None} and row["standby_w"] == 0.5
    lamp = {**gh, "grow_light": "Lamp"}
    with pytest.raises(ServiceValidationError) as error:
        await call_service("update_grow_light", lamp)
    assert error.value.translation_key == "grow_light_update_empty"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("update_grow_light", {**lamp, "ppf_umol_s": 150, "clear": ["ppf_umol_s"]})
    assert error.value.translation_key == "light_value_set_and_cleared"
    with pytest.raises(vol.Invalid):
        await call_service("update_grow_light", {**lamp, "clear": ["power_w"]})  # entity and power are required
    updated = await call_service("update_grow_light", {**lamp, "power_w": 95, "ppf_umol_s": 230, "clear": ["efficiency_umol_j"]}, response=True)
    assert updated["power_w"] == 95 and updated["ppf_umol_s"] == 230 and updated["efficiency_umol_j"] is None
    assert updated["dim_entity_id"] == "number.dim"  # omitted values stay
    with pytest.raises(ServiceValidationError) as error:
        await call_service("update_grow_light", {**lamp, "dimmable": False})  # a dim entity needs a dimmable light
    assert error.value.translation_key == "dim_settings_need_dimmable"
    off = await call_service("update_grow_light", {**lamp, "dimmable": False, "clear": ["dim_entity_id", "min_dim_percent"]}, response=True)
    assert off["dimmable"] is False and off["dim_entity_id"] is None and off["min_dim_percent"] is None


async def test_schedule_dim_value_can_be_cleared_and_minimum_dim_level(greenhouse: MockConfigEntry, call_service: Call) -> None:
    gh = {"entry_id": greenhouse.entry_id}
    await call_service("create_light_zone", {**gh, "name": "Zone"})
    await call_service(
        "create_grow_light",
        {**gh, "name": "Lamp", "entity_id": "light.lamp", "power_w": 80, "light_zone": "Zone", "dimmable": True, "min_dim_percent": 25},
    )
    zone = {**gh, "zone": "Zone", "windows": ["06:00-21:00"]}
    assert (await call_service("set_light_schedule", {**zone, "dim_percent": 60}, response=True))["dim_percent"] == 60
    assert (await call_service("set_light_schedule", zone, response=True))["dim_percent"] == 60  # omitted: kept
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_light_schedule", {**zone, "dim_percent": 50, "clear": ["dim_percent"]})
    assert error.value.translation_key == "light_value_set_and_cleared"
    assert (await call_service("set_light_schedule", {**zone, "clear": ["dim_percent"]}, response=True))["dim_percent"] is None
    plan = await call_service("light_plan", {**gh, "grow_light": "Lamp", "start": NOON}, response=True)
    assert plan["status"] == "unknown"  # a dimmable lamp needs a dim value
    await call_service("set_light_schedule", {**zone, "dim_percent": 10})
    low = await call_service("light_plan", {**gh, "grow_light": "Lamp", "start": NOON}, response=True)
    assert low["status"] == "unknown" and "minimum dim level 25" in low["causes"][0]
    await call_service("set_light_schedule", {**zone, "dim_percent": 40})
    ok = await call_service("light_plan", {**gh, "grow_light": "Lamp", "start": NOON}, response=True)
    assert ok["value"]["dim_percent"] == 40


async def test_dew_rule_counts_every_hour_by_default(greenhouse: MockConfigEntry, call_service: Call) -> None:
    listed = await call_service("list_disease_thresholds", {"entry_id": greenhouse.entry_id}, response=True)
    assert '"dew_condensation_high.night_only"' in json.dumps(listed)
    assert DEFAULTS["dew_condensation_high.night_only"].value == 0.0


async def test_lock_request_without_a_lock_entity_switches_nothing(greenhouse: MockConfigEntry, call_service: Call) -> None:
    gh = {"entry_id": greenhouse.entry_id}
    await call_service("create_circuit", {**gh, "name": "Main"})
    circuit = (await call_service("list_inventory", gh, response=True))["circuits"][0]
    assert circuit["maintenance_lock_entity_id"] is None and circuit["maintenance_lock_auto_off_min"] is None
    request = await call_service("request_maintenance_lock", {**gh, "circuit": "Main", "minutes": 5}, response=True)
    assert request["status"] == "unknown" and "no maintenance lock entity" in request["causes"][0]


async def test_heat_system_sensors_live_in_the_heat_system_entry(
    hass: HomeAssistant, greenhouse: MockConfigEntry, heat_system: MockConfigEntry, call_service: Call
) -> None:
    hass.states.async_set("sensor.out", "8", {"unit_of_measurement": "°C"})
    gh, hs = {"entry_id": greenhouse.entry_id}, {"entry_id": heat_system.entry_id}
    out = await call_service(
        "assign_sensor", {**gh, "quantity": "outdoor_temperature", "entity_id": "sensor.out", "scope_kind": "heat_system", "scope": "Test heat system"},
        response=True,
    )
    assert out["entry_id"] == heat_system.entry_id
    assert [s["entity_id"] for s in (await call_service("list_sensors", hs, response=True))["sensors"]] == ["sensor.out"]
    assert all(s["entity_id"] != "sensor.out" for s in (await call_service("list_sensors", gh, response=True))["sensors"])
    with pytest.raises(ServiceValidationError) as error:
        await call_service("assign_sensor", {**hs, "quantity": "ec", "entity_id": "sensor.out", "scope_kind": "circuit", "scope": "x"})
    assert error.value.translation_key == "sensor_scope_heat_system_only"
    await call_service("unassign_sensor", {**hs, "assignment_id": out["assignment_id"]})
    assert (await call_service("list_sensors", hs, response=True))["sensors"] == []


async def test_old_heat_system_sensors_move_at_entry_setup(
    hass: HomeAssistant, greenhouse: MockConfigEntry, heat_system: MockConfigEntry
) -> None:
    """An assignment stored the old way in the greenhouse moves into the heat-system entry when an entry is set up."""
    repo = greenhouse.runtime_data.repository
    old = repo.add(
        SensorAssignment(name="outdoor", quantity=MeasuredQuantity.OUTDOOR_TEMPERATURE, entity_id="sensor.out", input_unit="°C",
                         scope_kind="heat_system", scope_id=heat_system.runtime_data.heat_system_id)
    )  # fmt: skip
    assert await hass.config_entries.async_reload(greenhouse.entry_id)
    await hass.async_block_till_done()
    moved = heat_system.runtime_data.repository.get(SensorAssignment, old.id)
    assert not moved.archived and moved.scope_id == heat_system.runtime_data.heat_system_id
    assert greenhouse.runtime_data.repository.get(SensorAssignment, old.id).archived  # archived, never deleted
    assert await hass.config_entries.async_reload(greenhouse.entry_id)  # a second setup moves nothing
    await hass.async_block_till_done()
    assert len(heat_system.runtime_data.repository.list(SensorAssignment, include_archived=True)) == 1

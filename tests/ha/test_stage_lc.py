"""Stage LC in the Home Assistant layer: the light control executor with fake light entities and mocked services.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The mocked ``light``/``switch`` services are the
only way a lamp could be switched; the tests check that the executor calls them exactly when ALL conditions hold and never
otherwise. No test switches the release on in a live instance: the release is set on a mock entry only.
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.hydroponics_manager.const import (
    CONF_LIGHT_CONTROL_RELEASE,
    CONF_SIMULATION_MODE,
)
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util

type Call = Callable[..., Awaitable[Any]]

LAMP = "light.lamp"
OWN_TARGETS = [{"quantity": "dli", "minimum": 12.0, "maximum": 14.0, "unit": "mol/m2/d"}]
ALL_DAY = ["00:00-23:59"]  # lit now (the tests freeze the time at local noon)
NIGHT_ONLY = ["00:00-01:00"]  # dark now


def _watch(hass: HomeAssistant) -> dict[str, list[ServiceCall]]:
    """Mock the four services the executor may call; every call is collected per service."""
    return {
        f"{domain}.{name}": async_mock_service(hass, domain, name)
        for domain in ("light", "switch")
        for name in ("turn_on", "turn_off")
    }


def _no_calls(calls: dict[str, list[ServiceCall]]) -> bool:
    return not any(calls.values())


def _release(hass: HomeAssistant, entry: MockConfigEntry, on: bool) -> None:
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_LIGHT_CONTROL_RELEASE: on})


async def _setup(
    hass: HomeAssistant, entry: MockConfigEntry, call_service: Call, *, windows: list[str] = ALL_DAY, approval: bool = True,
    entity: str = LAMP, state: str | None = "off", dimmable: bool = False, dim_percent: float | None = None, in_zone: bool = True,
    planted: bool = True,
) -> str:
    """A zone with one lamp, a schedule, a fake entity state and (by default) a granted approval. Returns the lamp id.

    Stage LC2: an approval covers a zone only together with a planting standing in it, so (by default) a bucket in the zone holds
    an active lettuce planting; the approval names lettuce without a phase (every phase).
    """
    base = {"entry_id": entry.entry_id}
    await call_service("create_light_zone", {**base, "name": "Zone A"}, response=True)
    lamp = await call_service(
        "create_grow_light",
        {**base, "name": "Lamp", "entity_id": entity, "power_w": 60.0, "dimmable": dimmable, **({"light_zone": "Zone A"} if in_zone else {})},
        response=True,
    )
    schedule: dict[str, Any] = {**base, "windows": windows}
    schedule["zone" if in_zone else "grow_light"] = "Zone A" if in_zone else "Lamp"
    if dim_percent is not None:
        schedule["dim_percent"] = dim_percent
    await call_service("set_light_schedule", schedule, response=True)
    if state is not None:
        hass.states.async_set(entity, state)
    if planted:
        types = (await call_service("list_inventory", base, response=True))["container_types"]
        if not any(row["name"] == "Eimer" for row in types):
            await call_service("create_container_type", {"name": "Eimer", "layout": "single", "orientation_model": "planar"})
        await call_service("create_spot", {**base, "name": "Bed A", "container_type": "Eimer"}, response=True)
        await call_service("assign_spot", {**base, "spot": "Bed A", "light_zone": "Zone A"}, response=True)
        start = (dt_util.now() - timedelta(days=3)).isoformat()
        await call_service("plant", {**base, "start_event": "transplanting", "crop": "Lettuce", "spot": "Bed A", "start": start}, response=True)
    if approval:
        requested = await call_service(
            "request_control_approval",
            {**base, "target_kind": "light_zone", "target": "Zone A", "crop": "Lettuce", "own_targets": OWN_TARGETS, "person": "Anna"},
            response=True,
        )
        await call_service("grant_control_approval", {**base, "approval_id": requested["approval_id"], "person": "Anna"}, response=True)
    await hass.async_block_till_done()
    return lamp["grow_light_id"]


async def _run(hass: HomeAssistant, entry: MockConfigEntry) -> list[Any]:
    written = await entry.runtime_data.light_control.reconcile("periodic")
    await hass.async_block_till_done()
    return written


async def _status(call_service: Call, entry: MockConfigEntry) -> dict[str, Any]:
    return await call_service("light_control_status", {"entry_id": entry.entry_id}, response=True)


@pytest.fixture(autouse=True)
def _noon(hass: HomeAssistant, freezer: Any) -> None:
    """Freeze the time at local noon of the Home Assistant time zone (the fixture depends on ``hass``, which sets the zone first)."""
    freezer.move_to(dt_util.now().replace(hour=12, minute=0, second=0, microsecond=0))


# -- the default and the executor that switches ------------------------------------------------------------------------------


async def test_the_release_is_off_by_default_and_a_fresh_entry_has_no_such_option(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    calls = _watch(hass)
    assert CONF_LIGHT_CONTROL_RELEASE not in greenhouse.options  # an entry created before this stage behaves the same
    await _setup(hass, greenhouse, call_service)
    assert await _run(hass, greenhouse) == []
    assert _no_calls(calls)
    status = await _status(call_service, greenhouse)
    assert status["release_on"] is False and status["acting_possible"] is False
    assert [b["key"] for b in status["environment_blocks_keys"]] == ["light_control.blocked_release_off"]
    (zone,) = status["zones"]
    assert zone["approval"] == "granted"


async def test_with_every_condition_met_the_executor_turns_the_lamp_on_once_and_logs_it(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, freezer: Any
) -> None:
    calls = _watch(hass)
    await _setup(hass, greenhouse, call_service)
    _release(hass, greenhouse, True)
    (event,) = await _run(hass, greenhouse)
    assert [c.data["entity_id"] for c in calls["light.turn_on"]] == [LAMP]
    assert "brightness_pct" not in calls["light.turn_on"][0].data  # not dimmable: never a brightness
    assert not calls["light.turn_off"] and not calls["switch.turn_on"] and not calls["switch.turn_off"]
    assert (event.entity_id, event.from_state, event.to_state, event.outcome, event.trigger) == (LAMP, "off", "on", "done", "periodic")
    status = await _status(call_service, greenhouse)
    assert status["log"][0]["reason_key"]["key"] == "light_control.reason_plan_on"
    assert status["last_action"]["entity_id"] == LAMP and status["lights"][0]["current_on"] is False  # the mocked call changed nothing
    assert status["lights"][0]["deferred_until"] and status["lights"][0]["status_key"]["key"] == "light_control.deferred_min_interval"

    # the mocked service does not change the state: within the minimum interval nothing is sent again (no flapping)
    assert await _run(hass, greenhouse) == [] and len(calls["light.turn_on"]) == 1
    freezer.tick(timedelta(minutes=6))
    assert len(await _run(hass, greenhouse)) == 1 and len(calls["light.turn_on"]) == 2
    # the lamp now follows the plan: nothing to do
    hass.states.async_set(LAMP, "on")
    freezer.tick(timedelta(minutes=6))
    assert await _run(hass, greenhouse) == []


async def test_a_switch_entity_is_switched_with_the_switch_domain_and_turned_off_when_the_plan_says_off(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    calls = _watch(hass)
    await _setup(hass, greenhouse, call_service, entity="switch.lamp", windows=NIGHT_ONLY, state="on")
    _release(hass, greenhouse, True)
    await _run(hass, greenhouse)
    assert [c.data["entity_id"] for c in calls["switch.turn_off"]] == ["switch.lamp"]
    assert not calls["light.turn_on"] and not calls["light.turn_off"] and not calls["switch.turn_on"]


async def test_dimming_is_sent_to_a_dimmable_light_only(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    calls = _watch(hass)
    await _setup(hass, greenhouse, call_service, dimmable=True, dim_percent=60.0)
    _release(hass, greenhouse, True)
    await _run(hass, greenhouse)
    (sent,) = calls["light.turn_on"]
    assert sent.data == {"entity_id": LAMP, "brightness_pct": 60}


# -- each missing condition: no call -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["release", "approval", "zone", "entity", "unavailable", "lock", "lock_unknown", "simulation", "module", "demo", "plan"])
async def test_each_missing_condition_means_no_call_and_a_keyed_reason(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, missing: str
) -> None:
    calls = _watch(hass)
    base = {"entry_id": greenhouse.entry_id}
    await _setup(
        hass, greenhouse, call_service,
        approval=missing != "approval", in_zone=missing != "zone", state=None if missing == "entity" else "unavailable" if missing == "unavailable" else "off",
        windows=ALL_DAY, dimmable=missing == "plan",  # a dimmable lamp without a dim level has no decided plan
    )  # fmt: skip
    _release(hass, greenhouse, missing != "release")
    if missing in {"lock", "lock_unknown"}:
        await call_service("create_circuit", {**base, "name": "Main"}, response=True)
        await call_service("configure_maintenance_lock", {**base, "circuit": "Main", "lock_entity_id": "switch.lock", "auto_off_min": 30}, response=True)
        if missing == "lock":
            hass.states.async_set("switch.lock", "on")
    if missing == "simulation":
        hass.config_entries.async_update_entry(greenhouse, options={**greenhouse.options, CONF_SIMULATION_MODE: True})
    if missing == "module":
        hass.config_entries.async_update_entry(greenhouse, options={**greenhouse.options, "module_e": False})
    if missing == "demo":
        await call_service("set_demo_mode", {**base, "enabled": True}, response=True)
    await hass.async_block_till_done()
    assert await _run(hass, greenhouse) == []
    assert _no_calls(calls), missing
    if missing != "demo":
        status = await _status(call_service, greenhouse)
        reasons = [b["key"] for b in status["environment_blocks_keys"]] + [b["key"] for light in status["lights"] for b in light["blocks_keys"]]
        assert reasons and all(key.startswith("light_control.blocked_") for key in reasons), (missing, reasons)


async def test_in_the_demo_world_nothing_is_switched_and_the_status_says_so(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    calls = _watch(hass)
    await _setup(hass, greenhouse, call_service)
    _release(hass, greenhouse, True)
    await call_service("set_demo_mode", {"entry_id": greenhouse.entry_id, "enabled": True}, response=True)
    assert await _run(hass, greenhouse) == [] and _no_calls(calls)
    status = await _status(call_service, greenhouse)
    assert status["demo_world"] is True
    assert "light_control.blocked_demo_world" in [b["key"] for b in status["environment_blocks_keys"]]
    assert all(light["blocked"] for light in status["lights"])
    # the demo's own entry never gets an executor
    world_entry = greenhouse.runtime_data.demo.greenhouse
    assert world_entry.runtime_data.light_control is None


async def test_a_scenario_of_the_simulation_never_switches_even_with_the_release_on_and_an_approval(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    calls = _watch(hass)
    await _setup(hass, greenhouse, call_service)
    _release(hass, greenhouse, True)
    await call_service("set_demo_mode", {"entry_id": greenhouse.entry_id, "enabled": True}, response=True)
    result = await call_service("run_scenario", {"entry_id": greenhouse.entry_id, "scenario": "normal_week", "days": 2}, response=True)
    assert result["scenario"] == "normal_week"
    await hass.async_block_till_done()
    assert _no_calls(calls)


# -- failures, the log and the removal of the approval ----------------------------------------------------------------------


async def test_a_refused_call_is_logged_as_failed_and_raises_nothing(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    async def refuse(call: ServiceCall) -> None:
        raise HomeAssistantError("lamp offline")

    hass.services.async_register("light", "turn_on", refuse)
    await _setup(hass, greenhouse, call_service)
    _release(hass, greenhouse, True)
    (event,) = await _run(hass, greenhouse)
    assert event.outcome == "failed" and "lamp offline" in event.error
    status = await _status(call_service, greenhouse)
    assert status["log"][0]["outcome"] == "failed" and status["log"][0]["reason_key"]["key"] == "light_control.call_failed"


async def test_a_revoked_approval_stops_the_switching_and_the_log_stays(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, freezer: Any
) -> None:
    calls = _watch(hass)
    await _setup(hass, greenhouse, call_service)
    _release(hass, greenhouse, True)
    await _run(hass, greenhouse)
    approval = (await call_service("list_control_approvals", {"entry_id": greenhouse.entry_id}, response=True))["approvals"][0]
    await call_service("revoke_control_approval", {"entry_id": greenhouse.entry_id, "approval_id": approval["approval_id"], "person": "Anna"}, response=True)
    freezer.tick(timedelta(minutes=10))
    assert await _run(hass, greenhouse) == [] and len(calls["light.turn_on"]) == 1
    status = await _status(call_service, greenhouse)
    assert status["zones"][0]["approval"] == "none" and len(status["log"]) == 1


async def test_the_periodic_check_and_the_boundary_timer_exist_and_are_cancelled_on_unload(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    await _setup(hass, greenhouse, call_service, windows=["12:30-23:00"])  # the next boundary is in the future
    controller = greenhouse.runtime_data.light_control
    await _run(hass, greenhouse)  # re-arms the boundary timer
    assert controller._boundary is not None
    assert await hass.config_entries.async_unload(greenhouse.entry_id)
    assert controller._boundary is None


# -- dimming settings and the schedule value -------------------------------------------------------------------------------


async def test_dimming_is_settable_and_a_stored_level_can_be_removed(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    base = {"entry_id": greenhouse.entry_id}
    await call_service("create_light_zone", {**base, "name": "Zone A"}, response=True)
    await call_service("create_grow_light", {**base, "name": "Lamp", "entity_id": LAMP, "power_w": 60.0, "light_zone": "Zone A"}, response=True)
    updated = await call_service("update_grow_light", {**base, "grow_light": "Lamp", "dimmable": True, "dim_entity_id": "light.dimmer", "min_dim_percent": 20.0}, response=True)
    assert updated["dimmable"] is True and updated["dim_entity_id"] == "light.dimmer"
    with pytest.raises(ServiceValidationError):  # a dim entity without dimmable is refused
        await call_service("update_grow_light", {**base, "grow_light": "Lamp", "dimmable": False}, response=True)
    first = await call_service("set_light_schedule", {**base, "zone": "Zone A", "windows": ALL_DAY, "dim_percent": 70.0}, response=True)
    assert first["dim_percent"] == 70.0
    kept = await call_service("set_light_schedule", {**base, "zone": "Zone A", "windows": ALL_DAY}, response=True)
    assert kept["dim_percent"] == 70.0  # omitted: stays
    cleared = await call_service("set_light_schedule", {**base, "zone": "Zone A", "windows": ALL_DAY, "clear": ["dim_percent"]}, response=True)
    assert cleared["dim_percent"] is None


# -- the options flow ------------------------------------------------------------------------------------------------------


async def test_the_release_is_changed_only_in_the_options_flow_and_switching_it_on_needs_the_confirmation(
    hass: HomeAssistant, greenhouse: MockConfigEntry
) -> None:
    assert greenhouse.options.get(CONF_LIGHT_CONTROL_RELEASE, False) is False
    menu = await hass.config_entries.options.async_init(greenhouse.entry_id)
    assert "light_control" in menu["menu_options"]
    form = await hass.config_entries.options.async_configure(menu["flow_id"], {"next_step_id": "light_control"})
    assert form["type"] is FlowResultType.FORM and form["step_id"] == "light_control"
    refused = await hass.config_entries.options.async_configure(form["flow_id"], {"light_control_release": True})
    assert refused["type"] is FlowResultType.FORM and refused["errors"] == {"base": "light_control_confirm_missing"}
    assert greenhouse.options.get(CONF_LIGHT_CONTROL_RELEASE, False) is False
    done = await hass.config_entries.options.async_configure(refused["flow_id"], {"light_control_release": True, "light_control_confirm": True})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert greenhouse.options[CONF_LIGHT_CONTROL_RELEASE] is True and "light_control_confirm" not in greenhouse.options
    # switching it off again needs no confirmation
    menu = await hass.config_entries.options.async_init(greenhouse.entry_id)
    form = await hass.config_entries.options.async_configure(menu["flow_id"], {"next_step_id": "light_control"})
    off = await hass.config_entries.options.async_configure(form["flow_id"], {"light_control_release": False})
    assert off["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert greenhouse.options[CONF_LIGHT_CONTROL_RELEASE] is False

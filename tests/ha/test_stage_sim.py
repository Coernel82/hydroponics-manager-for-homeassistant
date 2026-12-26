"""Stage SIM in the Home Assistant layer: the services ``list_scenarios`` and ``run_scenario``.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The simulation runs on the demo world only,
refuses real data, and switches, sends and stores nothing: mock services of every switching and notifying domain must stay
uncalled, and no Home Assistant state may appear.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]

_DOMAINS = ("switch", "light", "valve", "fan", "climate", "water_heater", "input_boolean", "homeassistant", "number", "button", "notify", "persistent_notification", "todo")
_ACTIONS = ("turn_on", "turn_off", "toggle", "open_valve", "close_valve", "set_temperature", "set_value", "press", "send_message", "create", "add_item")

SCENARIOS = {"normal_week", "ph_drift", "pump_failure", "heat_wave", "cold_night", "tank_runs_low"}


def _watch_switching(hass: HomeAssistant) -> list[Any]:
    calls: list[Any] = []
    for domain in _DOMAINS:
        for action in _ACTIONS:
            calls += async_mock_service(hass, domain, action)
    return calls


async def test_list_scenarios_names_the_fixed_set_with_labelled_parameters(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    result = await call_service("list_scenarios", {"entry_id": greenhouse.entry_id}, response=True)
    assert {s["id"] for s in result["scenarios"]} == SCENARIOS
    assert result["demo"] is False
    for scenario in result["scenarios"]:
        assert scenario["name_key"]["key"].startswith("simulation.name_")
        assert scenario["parameters"]
        assert {p["provenance"] for p in scenario["parameters"]} == {"developer default"}


async def test_run_scenario_refuses_the_real_data(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    with pytest.raises(ServiceValidationError) as refused:
        await call_service("run_scenario", {"entry_id": greenhouse.entry_id, "scenario": "normal_week"}, response=True)
    assert refused.value.translation_key == "simulation_needs_demo"


async def test_run_scenario_on_the_demo_world_returns_the_result_and_touches_nothing(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    switching = _watch_switching(hass)
    entry_id = greenhouse.entry_id
    await call_service("set_demo_mode", {"entry_id": entry_id, "enabled": True}, response=True)
    states = set(hass.states.async_entity_ids())
    records = len(greenhouse.runtime_data.repository.records())
    result = await call_service("run_scenario", {"entry_id": entry_id, "scenario": "pump_failure", "days": 4}, response=True)
    assert result["scenario"] == "pump_failure"
    assert result["days"] == 4
    assert result["nothing_switched"] is True
    assert result["nothing_sent"] is True
    kinds = {e["kind"] for e in result["events"]}
    assert {"watchdog", "would_lock", "would_notify"} <= kinds
    assert all(e["note_key"]["key"].startswith(("simulation.", "demo.")) for e in result["events"])
    assert {s["key"] for s in result["series"]} >= {"ph", "ec", "tank_level", "flow"}
    # nothing stored, nothing switched, no state written, the real data untouched
    assert set(hass.states.async_entity_ids()) == states
    assert len(greenhouse.runtime_data.repository.records()) == records
    assert switching == []
    await call_service("set_demo_mode", {"entry_id": entry_id, "enabled": False}, response=True)
    with pytest.raises(ServiceValidationError):
        await call_service("run_scenario", {"entry_id": entry_id, "scenario": "normal_week"}, response=True)


async def test_run_scenario_checks_its_arguments(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    await call_service("set_demo_mode", {"entry_id": entry_id, "enabled": True}, response=True)
    for bad in ({"scenario": "nope"}, {"scenario": "normal_week", "days": 0}, {"scenario": "normal_week", "days": 31}, {"scenario": "normal_week", "step_minutes": 5}):
        with pytest.raises(Exception):  # noqa: B017, PT011 - a schema error (vol.Invalid) before the handler runs
            await call_service("run_scenario", {"entry_id": entry_id, **bad}, response=True)
    await call_service("set_demo_mode", {"entry_id": entry_id, "enabled": False}, response=True)

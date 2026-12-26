"""Stage TS in the Home Assistant layer: actuator assignment services and the technology schematic.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The integration only READS entity states:
mock services of every switching domain must stay uncalled after every call.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]

_DOMAINS = ("switch", "light", "valve", "fan", "climate", "water_heater", "input_boolean", "homeassistant", "number", "button")
_ACTIONS = ("turn_on", "turn_off", "toggle", "open_valve", "close_valve", "set_temperature", "set_value", "press")


def _watch_switching(hass: HomeAssistant) -> list[Any]:
    calls: list[Any] = []
    for domain in _DOMAINS:
        for action in _ACTIONS:
            calls += async_mock_service(hass, domain, action)
    return calls


async def _circuit(call_service: Call, entry: MockConfigEntry) -> str:
    return (await call_service("create_circuit", {"entry_id": entry.entry_id, "name": "Main"}, response=True))["circuit_id"]


async def _schematic(call_service: Call, entry: MockConfigEntry) -> dict[str, Any]:
    return await call_service("technology_schematic", {"entry_id": entry.entry_id}, response=True)


def _nodes(result: dict[str, Any], kind: str, lane: str | None = None) -> list[dict[str, Any]]:
    return [n for n in result["nodes"] if n["kind"] == kind and (lane is None or n["lane"] == lane)]


async def test_assign_list_and_unassign_an_actuator_without_switching_anything(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    switching = _watch_switching(hass)
    entry_id = greenhouse.entry_id
    circuit = await _circuit(call_service, greenhouse)
    hass.states.async_set("switch.main_pump", "on")
    assigned = await call_service(
        "assign_actuator", {"entry_id": entry_id, "role": "pump", "entity_id": "switch.main_pump", "circuit": "Main"}, response=True
    )
    listed = await call_service("list_actuators", {"entry_id": entry_id}, response=True)
    (row,) = listed["actuators"]
    assert row["assignment_id"] == assigned["assignment_id"] and row["role"] == "pump" and row["circuit_id"] == circuit
    assert (row["state"], row["entity_exists"]) == ("on", True)
    inventory = await call_service("list_inventory", {"entry_id": entry_id}, response=True)
    assert [(v["kind"], v["entity_id"]) for v in inventory["valves"]] == [("pump", "switch.main_pump")]
    # the same role and entity again moves the assignment (same id), it does not duplicate
    again = await call_service(
        "assign_actuator", {"entry_id": entry_id, "role": "pump", "entity_id": "switch.main_pump", "circuit": circuit, "name": "Main pump"}, response=True
    )
    assert again["assignment_id"] == assigned["assignment_id"]
    assert [a["name"] for a in (await call_service("list_actuators", {"entry_id": entry_id}, response=True))["actuators"]] == ["Main pump"]
    await call_service("unassign_actuator", {"entry_id": entry_id, "assignment_id": assigned["assignment_id"]})
    assert (await call_service("list_actuators", {"entry_id": entry_id}, response=True))["actuators"] == []
    assert hass.states.get("switch.main_pump").state == "on"  # the entity is untouched
    assert switching == []


async def test_a_dosing_pump_is_also_listed_in_the_circuit_and_an_actuator_needs_a_place(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    entry_id = greenhouse.entry_id
    await _circuit(call_service, greenhouse)
    with pytest.raises(ServiceValidationError) as refused:
        await call_service("assign_actuator", {"entry_id": entry_id, "role": "valve", "entity_id": "valve.free"})
    assert refused.value.translation_key == "actuator_place_missing"
    with pytest.raises(ServiceValidationError) as unknown:
        await call_service("assign_actuator", {"entry_id": entry_id, "role": "heater", "entity_id": "switch.h", "heat_consumer": "Nowhere"})
    assert unknown.value.translation_key == "actuator_consumer_unknown"
    dose = await call_service(
        "assign_actuator", {"entry_id": entry_id, "role": "dosing_pump", "entity_id": "switch.dose", "circuit": "Main"}, response=True
    )
    inventory = await call_service("list_inventory", {"entry_id": entry_id}, response=True)
    main = next(c for c in inventory["circuits"] if c["name"] == "Main")
    assert main["dosing_pump_ids"] == [dose["assignment_id"]]


async def test_the_schematic_reads_live_states_and_marks_what_is_unknown_or_unassigned(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    switching = _watch_switching(hass)
    entry_id = greenhouse.entry_id
    await _circuit(call_service, greenhouse)
    empty = await _schematic(call_service, greenhouse)
    (pump,) = _nodes(empty, "pump")
    assert (pump["state"], pump["assigned"]) == ("unassigned", False)
    await call_service("assign_actuator", {"entry_id": entry_id, "role": "pump", "entity_id": "switch.main_pump", "circuit": "Main"})
    missing = await _schematic(call_service, greenhouse)
    assert (_nodes(missing, "pump")[0]["state"], _nodes(missing, "pump")[0]["reason"]) == ("unknown", "entity_not_found")
    hass.states.async_set("switch.main_pump", "on")
    running = await _schematic(call_service, greenhouse)
    assert _nodes(running, "pump")[0]["state"] == "on" and running["demo"] is False
    hass.states.async_set("switch.main_pump", "unavailable")
    assert _nodes(await _schematic(call_service, greenhouse), "pump")[0]["reason"] == "entity_unavailable"
    assert switching == []


async def test_a_heater_of_a_heat_consumer_appears_in_the_heat_lane(
    hass: HomeAssistant, greenhouse: MockConfigEntry, heat_system: MockConfigEntry, call_service: Call
) -> None:
    switching = _watch_switching(hass)
    consumer = await call_service(
        "create_heat_consumer", {"entry_id": heat_system.entry_id, "name": "House", "kind": "third_party", "priority": 1}, response=True
    )
    await call_service("assign_actuator", {"entry_id": greenhouse.entry_id, "role": "heater", "entity_id": "switch.mat", "heat_consumer": "House"})
    hass.states.async_set("switch.mat", "on")
    result = await _schematic(call_service, greenhouse)
    heaters = [n for n in result["nodes"] if n["role"] == "heater"]
    assert [(n["state"], n["lane"].startswith("heat:")) for n in heaters] == [("on", True)]
    assert result["heat_consumers"][0]["id"] == consumer["heat_consumer_id"]
    assert switching == []


async def test_the_demo_world_has_a_schematic_from_demo_states_and_writes_no_state(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    switching = _watch_switching(hass)
    entry_id = greenhouse.entry_id
    await call_service("set_demo_mode", {"entry_id": entry_id, "enabled": True}, response=True)
    before = set(hass.states.async_entity_ids())
    result = await _schematic(call_service, greenhouse)
    assert result["demo"] is True
    assert sum(1 for x in result["lanes"] if x["kind"] == "circuit") == 2 and any(x["kind"] == "heat" for x in result["lanes"])
    assert any(e["flow"] == "flowing" for e in result["edges"])
    assert any(n["state"] == "unassigned" for n in _nodes(result, "pump"))  # the bucket circuit has no pump
    assert set(hass.states.async_entity_ids()) == before  # the demo never writes a Home Assistant state
    await call_service("set_demo_mode", {"entry_id": entry_id, "enabled": False}, response=True)
    assert switching == []

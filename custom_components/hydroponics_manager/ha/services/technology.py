"""Technology schematic and actuator assignments (stage TS).

An actuator (pump, dosing pump, valve, heater) is a generic assignment of a Home Assistant entity (``PumpValve``), linked to
a circuit, to spots or to a heat consumer. The integration only READS the entity state (on/off, open/closed) to draw the
schematic; it never switches anything, and this module calls no service of Home Assistant.
"""

import dataclasses
from typing import Any

import probatio as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv

from ...const import ENTRY_TYPE_GREENHOUSE, ENTRY_TYPE_HEAT_SYSTEM
from ...core.demo import demo_live_states
from ...core.model.circuit import Circuit, PumpKind, PumpValve
from ...core.model.container import Spot
from ...core.model.heat import HeatConsumer
from ...core.technology import LiveState, build_schematic
from .common import (
    ATTR_ASSIGNMENT_ID,
    ATTR_CIRCUIT,
    ATTR_ENTITY,
    ATTR_ENTRY_ID,
    ATTR_NAME,
    ATTR_SPOTS,
    _commit,
    _entries,
    _get_active,
    _get_entry,
    _resolve,
    _service_error,
)

ATTR_ROLE = "role"
ATTR_HEAT_CONSUMER = "heat_consumer"

ROLES = [kind.value for kind in PumpKind]

ASSIGN_ACTUATOR_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_ROLE): vol.In(ROLES),
        vol.Required(ATTR_ENTITY): cv.entity_id,
        vol.Optional(ATTR_NAME): cv.string,
        vol.Optional(ATTR_CIRCUIT): cv.string,
        vol.Optional(ATTR_SPOTS): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional(ATTR_HEAT_CONSUMER): cv.string,
    }
)
UNASSIGN_ACTUATOR_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_ASSIGNMENT_ID): cv.string})
LIST_ACTUATORS_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})
TECHNOLOGY_SCHEMATIC_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})


def _heat_repositories(hass: HomeAssistant) -> list[Any]:
    """The stores of the loaded heat-system entries of the running call (the demo world's during a demo call)."""
    return [
        e.runtime_data.repository
        for e in _entries(hass)
        if e.state is ConfigEntryState.LOADED and e.runtime_data.entry_type == ENTRY_TYPE_HEAT_SYSTEM
    ]


def _resolve_consumer(hass: HomeAssistant, reference: str) -> HeatConsumer:
    """The heat consumer (id or case-insensitive name) of any loaded heat system."""
    wanted = reference.casefold()
    for repo in _heat_repositories(hass):
        for consumer in repo.list(HeatConsumer):
            if isinstance(consumer, HeatConsumer) and (consumer.id == reference or str(consumer.name).casefold() == wanted):
                return consumer
    raise _service_error("actuator_consumer_unknown", consumer=reference)


async def _async_assign_actuator(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Assign a Home Assistant entity as pump, dosing pump, valve or heater of a circuit, spots or a heat consumer.

    Read only: the entity is never switched. Assigning the same role and entity again moves the existing assignment to the
    new place (same id, so references stay valid). A dosing pump of a circuit is also listed in the circuit's dosing pumps.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    role = PumpKind(call.data[ATTR_ROLE])
    entity_id = call.data[ATTR_ENTITY]
    circuit = _resolve(repo, Circuit, call.data[ATTR_CIRCUIT]) if call.data.get(ATTR_CIRCUIT) else None
    spots = tuple(_resolve(repo, Spot, name).id for name in call.data.get(ATTR_SPOTS, []))
    consumer = _resolve_consumer(hass, call.data[ATTR_HEAT_CONSUMER]) if call.data.get(ATTR_HEAT_CONSUMER) else None
    if circuit is None and not spots and consumer is None:
        raise _service_error("actuator_place_missing", role=role.value)
    name = call.data.get(ATTR_NAME) or f"{role.value} {entity_id}"
    fields = {
        "circuit_id": circuit.id if circuit else None, "spot_ids": spots, "heat_consumer_id": consumer.id if consumer else None,
    }  # fmt: skip
    existing = next((a for a in repo.list(PumpValve) if isinstance(a, PumpValve) and a.kind is role and a.entity_id == entity_id), None)
    if existing is not None:
        actuator = repo.update(dataclasses.replace(existing, name=call.data.get(ATTR_NAME) or existing.name, **fields))
    else:
        actuator = repo.add(PumpValve(name=name, kind=role, entity_id=entity_id, **fields))
    if role is PumpKind.DOSING_PUMP and circuit is not None and actuator.id not in circuit.dosing_pump_ids:
        repo.update(dataclasses.replace(circuit, dosing_pump_ids=(*circuit.dosing_pump_ids, actuator.id)))
    _commit(hass, entry)
    return {"assignment_id": actuator.id, "entry_id": entry.entry_id}


async def _async_unassign_actuator(hass: HomeAssistant, call: ServiceCall) -> None:
    """Archive an actuator assignment (never deleted). The entity is not touched."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    repo.update(dataclasses.replace(_get_active(repo, PumpValve, call.data[ATTR_ASSIGNMENT_ID]), archived=True))
    _commit(hass, entry)


def _read_states(hass: HomeAssistant, entity_ids: set[str]) -> dict[str, LiveState]:
    """The states of the entities that exist, read only (``hass.states.get``)."""
    found: dict[str, LiveState] = {}
    for entity_id in entity_ids:
        state = hass.states.get(entity_id)
        if state is not None:
            unit = state.attributes.get("unit_of_measurement")
            found[entity_id] = LiveState(state.state, unit if isinstance(unit, str) else None)
    return found


async def _async_list_actuators(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The active actuator assignments of a greenhouse entry with the state of their entities (read only)."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    actuators = [a for a in entry.runtime_data.repository.list(PumpValve) if isinstance(a, PumpValve)]
    live = demo_live_states() if entry.runtime_data.is_demo else _read_states(hass, {a.entity_id for a in actuators if a.entity_id})
    return {
        "actuators": [
            {
                "assignment_id": a.id, "name": a.name, "role": a.kind.value, "entity_id": a.entity_id, "circuit_id": a.circuit_id,
                "spot_ids": list(a.spot_ids), "heat_consumer_id": a.heat_consumer_id,
                "state": live[a.entity_id].state if a.entity_id in live else None, "entity_exists": a.entity_id in live,
            }  # fmt: skip
            for a in actuators
        ]
    }


async def _async_technology_schematic(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The technology schematic of a greenhouse: lanes, nodes and edges with the live states of the entities.

    Read only: states come from ``hass.states.get``; nothing is switched or written. In the demo world the states come from
    the demo itself (in memory, never from or into Home Assistant).
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    heat = _heat_repositories(hass)
    greenhouse_id = data.greenhouse_id or ""
    first = build_schematic(data.repository, heat, greenhouse_id, {})
    if data.is_demo:
        live = demo_live_states()
    else:
        live = _read_states(hass, {n["entity_id"] for n in first["nodes"] if n["entity_id"]})
    result = build_schematic(data.repository, heat, greenhouse_id, live)
    return {**result, "demo": bool(data.is_demo)}

"""Technology schematic (stage TS): a graph of the technology built from the data, with the live state read in.

Pure Python, no Home Assistant imports. ``build_schematic`` turns the repositories of a greenhouse (and its heat systems) plus
a map of live entity states into lanes, nodes and edges for the panel:

* one lane per nutrient circuit: dosing -> tank -> pump -> valves -> supplied containers, and the circuit's sensors (pH, EC,
  solution temperature, flow) in a band below; one lane per heat system (collectors, storage, pumps and valves, consumers,
  heaters); one lane "unplaced" for what belongs to no circuit and no heat consumer;
* every state is explicit: an actuator is ``on``, ``off``, ``unknown`` (the entity gives no usable state) or ``unassigned``
  (no entity assigned; a missing pump of a circuit is a grey placeholder node); a sensor or tank is ``ok``, ``unknown`` or
  ``unassigned``; the ``reason`` says why in a code the panel translates (no sentences are produced here);
* an edge carries ``flow``: ``flowing`` (everything on the way is on), ``idle`` (something on the way is off) or ``unknown``;
  an edge of kind ``sense`` has ``none``.

The integration only READS entity states: nothing here (or in the service that fills the states) switches anything. The
actuators are the generic assignments ``PumpValve`` (kind pump, dosing pump, valve or heater).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .errors import DomainError, NotFound
from .model.circuit import Circuit, MeasuredQuantity, PumpKind, PumpValve, SensorAssignment, Tank
from .model.container import Spot
from .availability import is_available
from .model.heat import AuxiliaryHeater, CollectorArray, HeatConsumer, HeatStorage, HeatSystem
from .repository import Repository
from .sensors import find_assignment
from .units import convert

__all__ = ["LiveState", "build_schematic", "COLUMNS"]

UNAVAILABLE = ("unavailable", "unknown", "none", "")
_ON = frozenset({"on", "open", "opening", "true", "running", "heat", "heating"})
_OFF = frozenset({"off", "closed", "closing", "false", "idle", "standby"})

#: Columns of a circuit lane (left to right).
COLUMNS = {"dosing": 0, "tank": 1, "pump": 2, "valve": 3, "container": 4}
#: Columns of a heat lane.
HEAT_COLUMNS = {"source": 0, "storage": 1, "actuator": 2, "consumer": 3}

#: Sensor band of a circuit lane: (quantity, dimension of the internal unit, internal unit).
CIRCUIT_SENSORS = (
    (MeasuredQuantity.PH, None, ""),
    (MeasuredQuantity.EC, "ec", "mS/cm"),
    (MeasuredQuantity.SOLUTION_TEMPERATURE, "temperature", "°C"),
    (MeasuredQuantity.FLOW, "flow", "l/min"),
)
HEAT_SENSORS = (
    (MeasuredQuantity.STORAGE_TEMPERATURE, "temperature", "°C"),
    (MeasuredQuantity.SUPPLY_TEMPERATURE, "temperature", "°C"),
    (MeasuredQuantity.RETURN_TEMPERATURE, "temperature", "°C"),
    (MeasuredQuantity.FLOW, "flow", "l/min"),
)


@dataclass(frozen=True, slots=True)
class LiveState:
    """The state of one entity as read (``state`` text, ``unit`` = its ``unit_of_measurement``)."""

    state: str
    unit: str | None = None


def _on_off(entity_id: str | None, states: Mapping[str, LiveState]) -> tuple[bool | None, str | None]:
    """``(True | False | None, reason)`` for an actuator entity; ``None`` = not readable."""
    if not entity_id:
        return None, "no_entity"
    live = states.get(entity_id)
    if live is None:
        return None, "entity_not_found"
    text = str(live.state).strip().lower()
    if text in _ON:
        return True, None
    if text in _OFF:
        return False, None
    return None, "entity_unavailable" if text in UNAVAILABLE else "state_not_understood"


def _number(entity_id: str | None, states: Mapping[str, LiveState]) -> tuple[float | None, str | None, str | None]:
    """``(value, unit, reason)`` of a numeric entity."""
    if not entity_id:
        return None, None, "no_entity"
    live = states.get(entity_id)
    if live is None:
        return None, None, "entity_not_found"
    if str(live.state).strip().lower() in UNAVAILABLE:
        return None, live.unit, "entity_unavailable"
    try:
        value = float(live.state)
    except (TypeError, ValueError):
        return None, live.unit, "not_numeric"
    if value != value or value in (float("inf"), float("-inf")):  # noqa: PLR0124 - NaN check
        return None, live.unit, "not_numeric"
    return value, live.unit, None


def _flow(*parts: bool | None) -> str:
    """Flow of an edge from the on/off states along the way: any off = idle, all on = flowing, else unknown."""
    if any(p is False for p in parts):
        return "idle"
    if parts and all(p is True for p in parts):
        return "flowing"
    return "unknown"


class _Graph:
    """Collects nodes, edges and the row counters of one lane."""

    def __init__(self) -> None:
        self.nodes: list[dict[str, Any]] = []
        self.edges: list[dict[str, Any]] = []
        self.lanes: list[dict[str, Any]] = []
        self._rows: dict[tuple[str, int], int] = {}

    def node(self, lane: str, column: int, kind: str, node_id: str, label: Any, **fields: Any) -> dict[str, Any]:
        row = self._rows.get((lane, column), 0)
        self._rows[(lane, column)] = row + 1
        node = {
            "id": node_id, "kind": kind, "role": None, "lane": lane, "column": column, "row": row, "label": label,
            "assigned": True, "state": "ok", "reason": None, "entity_id": None, "ref": None, "value": None, "unit": None,
            "quantity": None, "level_pct": None, "level_l": None, "volume_l": None,
        }  # fmt: skip
        node.update(fields)
        if node["state"] == "unassigned":
            node["assigned"] = False
        self.nodes.append(node)
        return node

    def rows_in(self, lane: str, up_to_column: int = 99) -> int:
        """Rows used so far in the columns ``0..up_to_column`` of a lane."""
        return max((n for (name, column), n in self._rows.items() if name == lane and column <= up_to_column), default=0)

    def edge(self, source: str, target: str, kind: str, flow: str) -> None:
        self.edges.append({"id": f"{source}>{target}", "from": source, "to": target, "kind": kind, "flow": flow})

    def lane(self, lane_id: str, kind: str, name: Any, ref: dict[str, Any] | None) -> None:
        nodes = [n for n in self.nodes if n["lane"] == lane_id]
        columns = max((n["column"] for n in nodes), default=-1) + 1
        self.lanes.append(
            {"id": lane_id, "kind": kind, "name": name, "ref": ref, "columns": columns, "rows": max((n["row"] for n in nodes), default=-1) + 1,
             "node_ids": [n["id"] for n in nodes]}  # fmt: skip
        )


def _actuator_node(g: _Graph, lane: str, column: int, v: PumpValve, states: Mapping[str, LiveState], kind: str, role: str) -> tuple[dict[str, Any], bool | None]:
    on, reason = _on_off(v.entity_id, states)
    state = "unassigned" if not v.entity_id else "on" if on else "off" if on is False else "unknown"
    node = g.node(
        lane, column, kind, f"{kind}:{v.id}", v.name, role=role, state=state, reason=reason if state == "unknown" else None,
        entity_id=v.entity_id or None, ref={"kind": "actuator", "id": v.id, "role": v.kind.value},
    )  # fmt: skip
    return node, on


def _placeholder(g: _Graph, lane: str, column: int, kind: str, role: str, ref: dict[str, Any]) -> dict[str, Any]:
    return g.node(lane, column, kind, f"{kind}:{lane}:missing:{role}", None, role=role, state="unassigned", reason="no_entity", ref=ref)


def _sensor_nodes(
    g: _Graph, lane: str, repo: Repository, scope: tuple[str, str], states: Mapping[str, LiveState], band_row: int,
    sensors: Sequence[tuple[MeasuredQuantity, str | None, str]], extra_flow: Any = None,
) -> list[dict[str, Any]]:  # fmt: skip
    """The sensor band of a lane: one node per quantity, grey when not assigned."""
    nodes = []
    for index, (quantity, dimension, internal_unit) in enumerate(sensors):
        assignment = find_assignment(repo, quantity, scope[0], scope[1])
        if assignment is None and quantity is MeasuredQuantity.FLOW and extra_flow is not None:
            assignment = extra_flow
        node_id = f"sensor:{lane}:{quantity.value}"
        ref = {"kind": "sensor", "quantity": quantity.value}
        if assignment is None:
            nodes.append(g.node(lane, index, "sensor", node_id, None, quantity=quantity.value, state="unassigned", reason="no_entity", ref=ref))
            nodes[-1]["row"] = band_row
            continue
        raw, unit, reason = _number(assignment.entity_id, states)
        unit = unit or assignment.input_unit
        value = None
        if raw is not None:
            try:
                if dimension is None:
                    value = raw
                else:
                    use = f"ppm{assignment.ppm_scale}" if unit == "ppm" and assignment.ppm_scale else unit
                    value = convert(raw, use, dimension)
            except DomainError:
                reason = "unit_unknown"
            if value is not None and (
                (assignment.valid_min is not None and value < assignment.valid_min) or (assignment.valid_max is not None and value > assignment.valid_max)
            ):
                value, reason = None, "out_of_range"
        node = g.node(
            lane, index, "sensor", node_id, None, quantity=quantity.value, entity_id=assignment.entity_id, ref=ref, value=value,
            unit=internal_unit or None, state="ok" if value is not None else "unknown", reason=None if value is not None else reason,
        )  # fmt: skip
        node["row"] = band_row
        nodes.append(node)
    return nodes


def _tank_level(volume_l: float | None, entity_id: str | None, states: Mapping[str, LiveState]) -> dict[str, Any]:
    """Fields of a tank node from its level entity: ``%`` is a fill percentage, a volume unit is litres."""
    raw, unit, reason = _number(entity_id, states)
    if raw is None:
        return {"state": "unassigned" if not entity_id else "unknown", "reason": reason}
    litres: float | None = None
    pct: float | None = None
    try:
        if unit == "%":
            pct = raw
            litres = volume_l * raw / 100 if volume_l else None
        else:
            litres = convert(raw, unit, "volume")
            pct = litres / volume_l * 100 if volume_l else None
    except DomainError:
        return {"state": "unknown", "reason": "unit_unknown"}
    if pct is not None:
        pct = max(0.0, min(100.0, pct))
    return {"state": "ok", "reason": None, "level_pct": pct, "level_l": litres}


def _circuit_lane(g: _Graph, repo: Repository, circuit: Circuit, spots: list[Spot], actuators: list[PumpValve], states: Mapping[str, LiveState]) -> None:  # noqa: PLR0912, PLR0915
    lane = f"circuit:{circuit.id}"
    cref = {"kind": "circuit", "id": circuit.id}
    # tanks: the Tank records, else the implicit tank of the circuit
    tank_records = [t for t in repo.list(Tank) if isinstance(t, Tank) and t.circuit_id == circuit.id]
    tanks: list[dict[str, Any]] = []
    level_assignment = find_assignment(repo, MeasuredQuantity.LEVEL, "circuit", circuit.id)
    single = len(tank_records) <= 1
    for record in tank_records or [None]:
        volume = record.volume_l if record is not None else circuit.volume_l
        entity = (record.level_source_entity if record is not None else None) or (
            (circuit.level_source_entity or (level_assignment.entity_id if level_assignment else None)) if single else None
        )
        fields = _tank_level(volume, entity, states)
        tanks.append(
            g.node(
                lane, COLUMNS["tank"], "tank", f"tank:{record.id if record is not None else circuit.id}",
                record.name if record is not None else circuit.name, entity_id=entity, volume_l=volume, ref={**cref, "kind": "circuit"}, **fields,
            )
        )  # fmt: skip
    dosing_ids = set(circuit.dosing_pump_ids)
    dosing = [a for a in actuators if a.kind is PumpKind.DOSING_PUMP and (a.id in dosing_ids or a.circuit_id == circuit.id)]
    pumps = [a for a in actuators if a.kind is PumpKind.PUMP]
    valves = [a for a in actuators if a.kind is PumpKind.VALVE]
    heaters = [a for a in actuators if a.kind is PumpKind.HEATER]
    # dosing -> tank
    dosing_nodes = []
    for d in dosing or [None]:
        if d is None:
            node = _placeholder(g, lane, COLUMNS["dosing"], "dosing", "dosing_pump", {"kind": "actuator", "role": "dosing_pump", "circuit_id": circuit.id})
            on = None
        else:
            node, on = _actuator_node(g, lane, COLUMNS["dosing"], d, states, "dosing", "dosing_pump")
        dosing_nodes.append(node)
        g.edge(node["id"], tanks[0]["id"], "dosing", _flow(on) if node["assigned"] else "unknown")
    # tank -> pump
    pump_nodes: list[tuple[dict[str, Any], bool | None]] = []
    for p in pumps or [None]:
        if p is None:
            node, on = _placeholder(g, lane, COLUMNS["pump"], "pump", "pump", {"kind": "actuator", "role": "pump", "circuit_id": circuit.id}), None
        else:
            node, on = _actuator_node(g, lane, COLUMNS["pump"], p, states, "pump", "pump")
        pump_nodes.append((node, on))
        for tank in tanks:
            g.edge(tank["id"], node["id"], "water", _flow(on))
    # the containers of this circuit: the spots of the circuit and the spots a valve of the circuit supplies
    spot_by_id = {s.id: s for s in spots}
    wanted = [s for s in spots if s.circuit_id == circuit.id]
    for valve in valves:
        wanted += [spot_by_id[i] for i in valve.spot_ids if i in spot_by_id and spot_by_id[i] not in wanted]
    container_nodes: dict[str, dict[str, Any]] = {}
    for s in sorted(wanted, key=lambda s: str(s.name).casefold()):
        container_nodes[s.id] = g.node(lane, COLUMNS["container"], "container", f"container:{s.id}", s.name, ref={"kind": "spot", "id": s.id})
    # pump -> valves -> containers
    covered: set[str] = set()
    for valve in valves:
        v_node, v_on = _actuator_node(g, lane, COLUMNS["valve"], valve, states, "valve", "valve")
        for p_node, p_on in pump_nodes:
            g.edge(p_node["id"], v_node["id"], "water", _flow(p_on, v_on))
        for sid in valve.spot_ids:
            if sid in container_nodes:
                covered.add(sid)
                g.edge(v_node["id"], container_nodes[sid]["id"], "water", _flow(v_on, *[on for _, on in pump_nodes]))
    for sid, c_node in container_nodes.items():
        if sid not in covered:
            for p_node, p_on in pump_nodes:
                g.edge(p_node["id"], c_node["id"], "water", _flow(p_on))
    # heaters of the circuit (tank heater) or of one of its spots
    for h in heaters:
        node, on = _actuator_node(g, lane, COLUMNS["dosing"], h, states, "heat", "heater")
        target = next((container_nodes[i]["id"] for i in h.spot_ids if i in container_nodes), tanks[0]["id"])
        g.edge(node["id"], target, "heat", _flow(on) if node["assigned"] else "unknown")
    # sensors in a band below the chain
    band = g.rows_in(lane, COLUMNS["valve"])  # the sensors sit under the chain, beside the (taller) column of containers
    flow_ids = {v.flow_check.flow_sensor_assignment_id for v in valves if v.flow_check and v.flow_check.flow_sensor_assignment_id}
    flow_check = next((a for a in repo.list(SensorAssignment) if a.id in flow_ids), None)
    for sensor in _sensor_nodes(g, lane, repo, ("circuit", circuit.id), states, band, CIRCUIT_SENSORS, flow_check):
        g.edge(tanks[0]["id"], sensor["id"], "sense", "none")
    g.lane(lane, "circuit", circuit.name, cref)


def _members(repo: Repository, cls: type, ids: Sequence[str]) -> list[Any]:
    """The active records of ``ids`` (an id that is not there is skipped)."""
    found = []
    for record_id in ids:
        try:
            record = repo.get(cls, record_id)
        except NotFound:
            continue
        if not record.archived:
            found.append(record)
    return found


def _unavailable_fields(record: Any) -> dict[str, Any]:
    """Stage AV: a heat source marked as not available is a grey node "not available" (its note is carried along); an
    available one adds nothing. Information only: nothing is switched."""
    if is_available(record):
        return {}
    return {"state": "unavailable", "reason": "marked_unavailable", "available": False, "available_note": record.available_note}


def _heat_lane(g: _Graph, heat_repo: Repository, system: HeatSystem, actuators: list[PumpValve], aux: list[AuxiliaryHeater], states: Mapping[str, LiveState]) -> None:  # noqa: PLR0912
    lane = f"heat:{system.id}"
    ref = {"kind": "heat", "id": system.id}
    arrays = _members(heat_repo, CollectorArray, system.collector_array_ids)
    storages = _members(heat_repo, HeatStorage, system.heat_storage_ids)
    consumers = _members(heat_repo, HeatConsumer, system.heat_consumer_ids)
    consumer_ids = {c.id for c in consumers}
    storage_nodes = [g.node(lane, HEAT_COLUMNS["storage"], "heat", f"heat:{s.id}", s.name, role="storage", ref=ref, **_unavailable_fields(s)) for s in storages]
    source_nodes = [g.node(lane, HEAT_COLUMNS["source"], "heat", f"heat:{a.id}", a.name, role="collector", ref=ref, **_unavailable_fields(a)) for a in arrays]
    consumer_nodes = {c.id: g.node(lane, HEAT_COLUMNS["consumer"], "heat", f"heat:{c.id}", c.name, role="consumer", ref=ref) for c in consumers}
    own = [a for a in actuators if a.heat_consumer_id in consumer_ids]
    through: dict[str, list[tuple[dict[str, Any], bool | None]]] = {}
    for a in own:
        if a.kind is PumpKind.HEATER:
            continue
        kind = "pump" if a.kind in (PumpKind.PUMP, PumpKind.DOSING_PUMP) else "valve"
        node, on = _actuator_node(g, lane, HEAT_COLUMNS["actuator"], a, states, kind, a.kind.value)
        through.setdefault(a.heat_consumer_id or "", []).append((node, on))
    for source in source_nodes:
        for storage in storage_nodes:
            g.edge(source["id"], storage["id"], "heat", "none" if "unavailable" in (source["state"], storage["state"]) else "unknown")
    for cid, c_node in consumer_nodes.items():
        parts = through.get(cid, [])
        for storage in storage_nodes:
            if not parts:
                g.edge(storage["id"], c_node["id"], "heat", "none" if storage["state"] == "unavailable" else "unknown")
            for node, on in parts:
                flow = "none" if storage["state"] == "unavailable" else _flow(on)
                g.edge(storage["id"], node["id"], "heat", flow)
                g.edge(node["id"], c_node["id"], "heat", flow)
    heaters: list[tuple[dict[str, Any], bool | None, tuple[str, ...]]] = []
    for a in own:
        if a.kind is PumpKind.HEATER:
            node, on = _actuator_node(g, lane, HEAT_COLUMNS["source"], a, states, "heat", "heater")
            heaters.append((node, on, (a.heat_consumer_id or "",)))
    for h in aux:
        if h.archived or not (set(h.consumer_ids) & consumer_ids):
            continue
        on, reason = _on_off(h.entity_id, states)
        state = "unassigned" if not h.entity_id else "on" if on else "off" if on is False else "unknown"
        node = g.node(
            lane, HEAT_COLUMNS["source"], "heat", f"heat:{h.id}", h.name, role="heater", state=state, reason=reason if state == "unknown" else None,
            entity_id=h.entity_id, ref=ref,
        )  # fmt: skip
        node.update(_unavailable_fields(h))
        heaters.append((node, on, tuple(h.consumer_ids)))
    for node, on, targets in heaters:
        for cid in targets:
            if cid in consumer_nodes:
                flow = "none" if node["state"] == "unavailable" else _flow(on) if node["assigned"] else "unknown"
                g.edge(node["id"], consumer_nodes[cid]["id"], "heat", flow)
    band = g.rows_in(lane)
    sensors = _sensor_nodes(g, lane, heat_repo, ("heat_system", system.id), states, band, HEAT_SENSORS)
    if storage_nodes:
        for sensor in sensors:
            g.edge(storage_nodes[0]["id"], sensor["id"], "sense", "none")
    g.lane(lane, "heat", system.name, ref)


def build_schematic(
    repo: Repository, heat_repos: Sequence[Repository], greenhouse_id: str, states: Mapping[str, LiveState]
) -> dict[str, Any]:  # fmt: skip
    """The schematic of one greenhouse: ``{"lanes", "nodes", "edges", "heat_consumers", "counts"}`` (see the module docstring).

    ``states`` maps an entity id to its live state; an entity that is not in it is ``entity_not_found`` (unknown). Nothing is
    invented: a missing assignment is an explicit ``unassigned`` node, an unreadable entity an explicit ``unknown`` one.
    """
    g = _Graph()
    circuits = sorted(
        (c for c in repo.list(Circuit) if isinstance(c, Circuit) and (not greenhouse_id or c.greenhouse_id == greenhouse_id)),
        key=lambda c: str(c.name).casefold(),
    )  # fmt: skip
    circuit_ids = {c.id for c in circuits}
    spots = [s for s in repo.list(Spot) if isinstance(s, Spot) and (not greenhouse_id or s.greenhouse_id == greenhouse_id)]
    spot_circuit = {s.id: s.circuit_id for s in spots}
    all_actuators = [a for a in repo.list(PumpValve) if isinstance(a, PumpValve)]
    consumers_known: dict[str, str] = {}
    systems: list[tuple[Repository, HeatSystem]] = []
    for hr in heat_repos:
        for system in hr.list(HeatSystem):
            if isinstance(system, HeatSystem):
                systems.append((hr, system))
                consumers_known.update({cid: system.id for cid in system.heat_consumer_ids})

    def circuit_of(a: PumpValve) -> str | None:
        if a.heat_consumer_id in consumers_known:
            return None
        if a.circuit_id in circuit_ids:
            return a.circuit_id
        return next((spot_circuit[i] for i in a.spot_ids if spot_circuit.get(i) in circuit_ids), None)

    placed: set[str] = set()
    for circuit in circuits:
        mine = [a for a in all_actuators if circuit_of(a) == circuit.id]
        placed.update(a.id for a in mine)
        _circuit_lane(g, repo, circuit, spots, mine, states)
    heat_actuators = [a for a in all_actuators if a.heat_consumer_id in consumers_known]
    for heat_repo, system in systems:
        aux = [a for a in heat_repo.list(AuxiliaryHeater) if isinstance(a, AuxiliaryHeater)]
        _heat_lane(g, heat_repo, system, heat_actuators, aux, states)
    placed.update(a.id for a in heat_actuators)
    # what belongs nowhere: actuators without a place and containers without a circuit
    lane = "unplaced"
    for a in all_actuators:
        if a.id not in placed:
            kind = {"heater": "heat", "dosing_pump": "dosing"}.get(a.kind.value, a.kind.value)
            _actuator_node(g, lane, 0, a, states, kind, a.kind.value)
            g.nodes[-1]["reason"] = g.nodes[-1]["reason"] or "no_place"
    for s in spots:
        if s.circuit_id not in circuit_ids and not any(s.id in a.spot_ids for a in all_actuators if circuit_of(a)):
            g.node(lane, 1, "container", f"container:{s.id}", s.name, ref={"kind": "spot", "id": s.id}, state="unassigned", reason="no_circuit")
    if any(n["lane"] == lane for n in g.nodes):
        g.lane(lane, "unplaced", None, None)
    names = {}
    for hr, _ in systems:
        for c in hr.list(HeatConsumer):
            names[c.id] = c.name
    consumers = [{"id": cid, "name": names.get(cid, cid), "heat_system_id": sid} for cid, sid in sorted(consumers_known.items())]
    return {
        "lanes": g.lanes, "nodes": g.nodes, "edges": g.edges, "heat_consumers": consumers,
        "counts": {
            "nodes": len(g.nodes), "unassigned": sum(1 for n in g.nodes if n["state"] == "unassigned"),
            "unknown": sum(1 for n in g.nodes if n["state"] == "unknown"),
        },
    }  # fmt: skip

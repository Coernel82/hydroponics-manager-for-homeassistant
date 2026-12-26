"""Stage TS: the technology schematic (core graph, actuator assignment fields, demo, no actuation).

Pure tests (no Home Assistant): the graph is built from a repository and a map of live states.
"""

from __future__ import annotations

import ast
import dataclasses
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from custom_components.hydroponics_manager.core.demo import build_demo_world, builtin_global, demo_live_states
from custom_components.hydroponics_manager.core.model.circuit import (
    Circuit,
    MeasuredQuantity,
    PumpKind,
    PumpValve,
    SensorAssignment,
    Tank,
)
from custom_components.hydroponics_manager.core.model.container import Spot
from custom_components.hydroponics_manager.core.model.heat import AuxiliaryHeater, HeatConsumer, HeatStorage, HeatSystem
from custom_components.hydroponics_manager.core.presets.loader import load_presets
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, Repository
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.technology import LiveState, build_schematic

PACKAGE = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager"
GH = "gh1"


def _basic() -> tuple[Repository, Circuit, list[Spot]]:
    repo = Repository(ENTRY_KINDS)
    circuit = repo.add(Circuit(name="Main", greenhouse_id=GH, volume_l=60.0))
    repo.add(Tank(name="Tank 1", circuit_id=circuit.id, volume_l=60.0, level_source_entity="sensor.level"))
    spots = [repo.add(Spot(name=f"Spot {i}", greenhouse_id=GH, circuit_id=circuit.id)) for i in (1, 2)]
    return repo, circuit, spots


def _node(result: dict, node_id: str) -> dict:
    return next(n for n in result["nodes"] if n["id"] == node_id)


def _by(result: dict, kind: str, lane: str | None = None, role: str | None = None) -> list[dict]:
    return [n for n in result["nodes"] if n["kind"] == kind and (lane is None or n["lane"] == lane) and (role is None or n["role"] == role)]


def test_a_circuit_lane_runs_dosing_tank_pump_valve_containers_and_flows_when_everything_is_on() -> None:
    repo, circuit, spots = _basic()
    repo.add(PumpValve(name="P", kind=PumpKind.PUMP, circuit_id=circuit.id, entity_id="switch.pump"))
    repo.add(PumpValve(name="V", kind=PumpKind.VALVE, circuit_id=circuit.id, entity_id="valve.v", spot_ids=(spots[0].id,)))
    repo.add(PumpValve(name="D", kind=PumpKind.DOSING_PUMP, circuit_id=circuit.id, entity_id="switch.dose"))
    states = {
        "switch.pump": LiveState("on"), "valve.v": LiveState("open"), "switch.dose": LiveState("off"),
        "sensor.level": LiveState("30", "L"),
    }  # fmt: skip
    result = build_schematic(repo, [], GH, states)
    lane = f"circuit:{circuit.id}"
    assert [x["id"] for x in result["lanes"]] == [lane]
    assert [n["kind"] for n in sorted(result["nodes"], key=lambda n: (n["column"], n["row"])) if n["kind"] != "sensor"] == [
        "dosing", "tank", "pump", "valve", "container", "container",
    ]
    tank = _by(result, "tank")[0]
    assert tank["state"] == "ok" and tank["level_pct"] == 50.0 and tank["level_l"] == 30.0
    valve = _by(result, "valve")[0]
    assert valve["state"] == "on"  # the valve domain reports "open"
    edges = {(e["from"], e["to"]): e for e in result["edges"]}
    pump = _by(result, "pump")[0]
    assert edges[(tank["id"], pump["id"])]["flow"] == "flowing"
    assert edges[(pump["id"], valve["id"])]["flow"] == "flowing"
    assert edges[(valve["id"], f"container:{spots[0].id}")]["flow"] == "flowing"
    assert edges[(pump["id"], f"container:{spots[1].id}")]["flow"] == "flowing"  # a spot without a valve hangs on the pump
    dosing = _by(result, "dosing")[0]
    assert edges[(dosing["id"], tank["id"])]["flow"] == "idle"


def test_a_closed_valve_or_a_stopped_pump_is_idle() -> None:
    repo, circuit, spots = _basic()
    repo.add(PumpValve(name="P", kind=PumpKind.PUMP, circuit_id=circuit.id, entity_id="switch.pump"))
    repo.add(PumpValve(name="V", kind=PumpKind.VALVE, circuit_id=circuit.id, entity_id="valve.v", spot_ids=(spots[0].id,)))
    result = build_schematic(repo, [], GH, {"switch.pump": LiveState("on"), "valve.v": LiveState("closed")})
    edges = {(e["from"], e["to"]): e["flow"] for e in result["edges"]}
    pump, valve = _by(result, "pump")[0]["id"], _by(result, "valve")[0]["id"]
    assert edges[(pump, valve)] == "idle" and edges[(valve, f"container:{spots[0].id}")] == "idle"
    result = build_schematic(repo, [], GH, {"switch.pump": LiveState("off"), "valve.v": LiveState("open")})
    assert {(e["from"], e["to"]): e["flow"] for e in result["edges"]}[(pump, valve)] == "idle"


def test_missing_parts_are_explicit_grey_placeholders_not_invented() -> None:
    repo, circuit, _ = _basic()
    result = build_schematic(repo, [], GH, {})
    pump = _by(result, "pump")[0]
    assert pump["state"] == "unassigned" and pump["assigned"] is False and pump["entity_id"] is None
    assert pump["ref"] == {"kind": "actuator", "role": "pump", "circuit_id": circuit.id}
    dosing = _by(result, "dosing")[0]
    assert dosing["state"] == "unassigned"
    sensors = {n["quantity"]: n for n in _by(result, "sensor")}
    assert set(sensors) == {"ph", "ec", "solution_temperature", "flow"} and all(n["state"] == "unassigned" for n in sensors.values())
    pump_edge = next(e for e in result["edges"] if e["to"] == pump["id"])
    assert pump_edge["flow"] == "unknown"  # nothing is known about an unassigned pump
    assert result["counts"]["unassigned"] >= 6


def test_a_missing_or_unavailable_entity_is_unknown_with_a_reason_never_off() -> None:
    repo, circuit, _ = _basic()
    repo.add(PumpValve(name="P", kind=PumpKind.PUMP, circuit_id=circuit.id, entity_id="switch.pump"))
    repo.add(SensorAssignment(name="ph", quantity=MeasuredQuantity.PH, entity_id="sensor.ph", scope_kind="circuit", scope_id=circuit.id))
    result = build_schematic(repo, [], GH, {})
    pump, tank = _by(result, "pump")[0], _by(result, "tank")[0]
    assert (pump["state"], pump["reason"]) == ("unknown", "entity_not_found")
    assert (tank["state"], tank["reason"]) == ("unknown", "entity_not_found") and tank["level_pct"] is None
    ph = next(n for n in _by(result, "sensor") if n["quantity"] == "ph")
    assert (ph["state"], ph["reason"], ph["value"]) == ("unknown", "entity_not_found", None)
    result = build_schematic(repo, [], GH, {"switch.pump": LiveState("unavailable"), "sensor.ph": LiveState("abc"), "sensor.level": LiveState("unknown", "L")})
    assert _by(result, "pump")[0]["reason"] == "entity_unavailable"
    assert next(n for n in _by(result, "sensor") if n["quantity"] == "ph")["reason"] == "not_numeric"
    assert _by(result, "tank")[0]["reason"] == "entity_unavailable"
    assert {(e["from"], e["to"]): e["flow"] for e in result["edges"]}[(_by(result, "tank")[0]["id"], _by(result, "pump")[0]["id"])] == "unknown"


def test_tank_level_in_percent_litres_and_unknown_units() -> None:
    repo, _, _ = _basic()
    percent = _by(build_schematic(repo, [], GH, {"sensor.level": LiveState("80", "%")}), "tank")[0]
    assert percent["level_pct"] == 80.0 and percent["level_l"] == 48.0
    over = _by(build_schematic(repo, [], GH, {"sensor.level": LiveState("90", "L")}), "tank")[0]
    assert over["level_pct"] == 100.0  # clamped
    strange = _by(build_schematic(repo, [], GH, {"sensor.level": LiveState("5", "furlongs")}), "tank")[0]
    assert (strange["state"], strange["reason"]) == ("unknown", "unit_unknown")


def test_sensor_values_are_converted_and_range_checked() -> None:
    repo, circuit, _ = _basic()
    for quantity, entity, unit in (
        (MeasuredQuantity.EC, "sensor.ec", "uS/cm"), (MeasuredQuantity.SOLUTION_TEMPERATURE, "sensor.t", "degF"),
        (MeasuredQuantity.PH, "sensor.ph", None),
    ):  # fmt: skip
        repo.add(
            SensorAssignment(name=entity, quantity=quantity, entity_id=entity, input_unit=unit, scope_kind="circuit", scope_id=circuit.id, valid_max=9.0 if quantity is MeasuredQuantity.PH else None)
        )
    result = build_schematic(repo, [], GH, {"sensor.ec": LiveState("1600"), "sensor.t": LiveState("68"), "sensor.ph": LiveState("14.0")})
    values = {n["quantity"]: n for n in _by(result, "sensor")}
    assert values["ec"]["value"] == 1.6 and values["ec"]["unit"] == "mS/cm"
    assert abs(values["solution_temperature"]["value"] - 20.0) < 1e-9
    assert (values["ph"]["state"], values["ph"]["reason"]) == ("unknown", "out_of_range")


def test_unplaced_actuators_and_containers_go_to_the_unplaced_lane_grey() -> None:
    repo, circuit, _ = _basic()
    repo.add(PumpValve(name="Orphan", kind=PumpKind.PUMP, entity_id="switch.orphan"))
    repo.add(PumpValve(name="Heater", kind=PumpKind.HEATER, entity_id="switch.heater"))
    repo.add(Spot(name="Loose", greenhouse_id=GH))
    result = build_schematic(repo, [], GH, {"switch.orphan": LiveState("on")})
    lane = next(x for x in result["lanes"] if x["kind"] == "unplaced")
    nodes = [n for n in result["nodes"] if n["lane"] == lane["id"]]
    assert {n["role"] for n in nodes if n["kind"] != "container"} == {"pump", "heater"}
    loose = next(n for n in nodes if n["kind"] == "container")
    assert (loose["state"], loose["reason"], loose["assigned"]) == ("unassigned", "no_circuit", False)
    orphan = next(n for n in nodes if n["role"] == "pump")
    assert (orphan["state"], orphan["reason"]) == ("on", "no_place")  # the entity is assigned and on; only its place is open (grey in the panel)
    assert [x["kind"] for x in result["lanes"]] == ["circuit", "unplaced"]


def test_a_valve_without_a_circuit_is_placed_by_its_spots() -> None:
    repo, circuit, spots = _basic()
    repo.add(PumpValve(name="V", kind=PumpKind.VALVE, entity_id="valve.v", spot_ids=(spots[0].id,)))
    result = build_schematic(repo, [], GH, {"valve.v": LiveState("open")})
    assert _by(result, "valve")[0]["lane"] == f"circuit:{circuit.id}"
    assert not any(x["kind"] == "unplaced" for x in result["lanes"])


def test_a_heat_lane_with_consumer_pump_and_heater_and_an_unassigned_sensor() -> None:
    repo, _, _ = _basic()
    heat = Repository(ENTRY_KINDS)
    storage, consumer = heat.add(HeatStorage(name="Buffer")), heat.add(HeatConsumer(name="Greenhouse"))
    aux = heat.add(AuxiliaryHeater(name="Mat", entity_id="switch.mat", consumer_ids=(consumer.id,)))
    system = heat.add(HeatSystem(name="Heating", heat_storage_ids=(storage.id,), heat_consumer_ids=(consumer.id,), auxiliary_heater_ids=(aux.id,)))
    heat.add(SensorAssignment(name="t", quantity=MeasuredQuantity.STORAGE_TEMPERATURE, entity_id="sensor.buf", input_unit="°C", scope_kind="heat_system", scope_id=system.id))
    repo.add(PumpValve(name="HP", kind=PumpKind.PUMP, entity_id="switch.hp", heat_consumer_id=consumer.id))
    repo.add(PumpValve(name="HE", kind=PumpKind.HEATER, entity_id="switch.he", heat_consumer_id=consumer.id))
    result = build_schematic(repo, [heat], GH, {"switch.hp": LiveState("on"), "switch.he": LiveState("off"), "switch.mat": LiveState("on"), "sensor.buf": LiveState("47.5", "°C")})
    lane = f"heat:{system.id}"
    roles = sorted((n["role"], n["state"]) for n in result["nodes"] if n["lane"] == lane and n["kind"] != "sensor")
    assert roles == [("consumer", "ok"), ("heater", "off"), ("heater", "on"), ("pump", "on"), ("storage", "ok")]
    edges = {(e["from"], e["to"]): e["flow"] for e in result["edges"]}
    assert edges[(f"heat:{aux.id}", f"heat:{consumer.id}")] == "flowing"
    assert edges[(f"pump:{next(a.id for a in repo.list(PumpValve) if a.name == 'HP')}", f"heat:{consumer.id}")] == "flowing"
    sensors = {n["quantity"]: n for n in result["nodes"] if n["lane"] == lane and n["kind"] == "sensor"}
    assert sensors["storage_temperature"]["value"] == 47.5 and sensors["supply_temperature"]["state"] == "unassigned"
    assert result["heat_consumers"] == [{"id": consumer.id, "name": "Greenhouse", "heat_system_id": system.id}]
    assert not any(x["kind"] == "unplaced" for x in result["lanes"])


def test_archived_actuators_are_not_drawn() -> None:
    repo, circuit, _ = _basic()
    pump = repo.add(PumpValve(name="P", kind=PumpKind.PUMP, circuit_id=circuit.id, entity_id="switch.pump"))
    repo.update(dataclasses.replace(pump, archived=True))
    assert _by(build_schematic(repo, [], GH, {}), "pump")[0]["state"] == "unassigned"


def test_the_new_actuator_fields_survive_the_store_without_a_schema_change() -> None:
    valve = PumpValve(name="H", kind=PumpKind.HEATER, entity_id="switch.h", heat_consumer_id="c1")
    again = from_dict(PumpValve, to_dict(valve))
    assert again.kind is PumpKind.HEATER and again.heat_consumer_id == "c1"
    old = to_dict(valve)
    del old["heat_consumer_id"]  # a record stored before stage TS
    assert from_dict(PumpValve, old).heat_consumer_id is None


def test_the_demo_world_shows_a_complete_schematic_with_demo_states_and_a_grey_gap() -> None:
    world = build_demo_world(builtin_global(load_presets(), load_offline_registry()), "e1", "e1_demo_heat", datetime(2026, 11, 3, 9, tzinfo=UTC), timezone(timedelta(hours=1)))
    greenhouse_id = world.greenhouse_id
    result = build_schematic(world.entry, [world.heat], greenhouse_id, demo_live_states())
    kinds = [x["kind"] for x in result["lanes"]]
    assert kinds.count("circuit") == 2 and kinds.count("heat") == 1 and "unplaced" not in kinds
    tower = next(x for x in result["lanes"] if x["kind"] == "circuit" and any(n["role"] == "pump" and n["assigned"] for n in result["nodes"] if n["lane"] == x["id"]))
    bucket = next(x for x in result["lanes"] if x["kind"] == "circuit" and x is not tower)
    assert next(n for n in result["nodes"] if n["lane"] == tower["id"] and n["kind"] == "tank")["level_pct"] == 70.0
    assert any(e["flow"] == "flowing" for e in result["edges"])
    assert next(n for n in result["nodes"] if n["lane"] == bucket["id"] and n["kind"] == "pump")["state"] == "unassigned"
    assert next(n for n in result["nodes"] if n["lane"] == bucket["id"] and n["kind"] == "tank")["state"] == "unassigned"  # level not assigned
    heat = next(x for x in result["lanes"] if x["kind"] == "heat")
    assert {n["role"] for n in result["nodes"] if n["lane"] == heat["id"] and n["kind"] == "heat"} >= {"storage", "consumer", "heater"}
    assert all(n["entity_id"] is None or n["entity_id"] in demo_live_states() for n in result["nodes"])  # demo entities only


def test_the_integration_never_actuates_anything_for_the_schematic() -> None:
    """The schematic only reads: neither the core graph nor the service module calls a Home Assistant service."""
    for path in (PACKAGE / "core" / "technology.py", PACKAGE / "ha" / "services" / "technology.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        calls = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        assert not calls & {"async_call", "async_create_task", "async_set", "turn_on", "turn_off", "toggle", "open_valve", "close_valve"}, path.name
        source = path.read_text(encoding="utf-8")
        for domain in ("switch", "light", "valve", "pump", "climate", "water_heater", "fan"):
            assert f'"{domain}", "turn' not in source and f"'{domain}', 'turn" not in source, (path.name, domain)
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
        assert "async_call" not in imported

"""Stage LC (light control, package 8): the decision of the executor, the schedule rules, the dark phase check, the log, the guard.

Everything here is pure and runs on any machine. The executor itself (``ha/light_control.py``) only sends what
``core/light_control.decide_light`` allows; its tests with fake light entities are in ``tests/ha/test_stage_lc.py``.
"""

from __future__ import annotations

import ast
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core import light_control as lc
from custom_components.hydroponics_manager.core.errors import DomainError
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.light_control import (
    ApprovalGrant,
    EntityReading,
    Environment,
    LightInput,
    PlanReading,
    ZonePlanting,
    decide_light,
    lit_minutes,
    longest_dark_minutes,
    next_change,
)
from custom_components.hydroponics_manager.core.model.common import Layout, OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType, Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import Crop
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.lighting import (
    ControlPlan,
    ControlTargetKind,
    GrowLight,
    LightSwitchEvent,
    LightZone,
    PlanKind,
    TimeWindow,
)
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, HISTORY_KINDS, Repository
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.slotgen import generate_slots
from custom_components.hydroponics_manager.core.texts import Note

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "custom_components" / "hydroponics_manager"
NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)


# -- the decision ----------------------------------------------------------------------------------------------------------


def _env(**kw) -> Environment:
    base = dict(
        now=NOW, release_on=True, demo_world=False, simulation_mode=False, module_enabled=True,
        locks=(EntityReading("switch.lock", "off"),), approvals=(ApprovalGrant("z1", "crop:lettuce", None),),
        zone_plantings={"z1": (ZonePlanting("p1", "crop:lettuce", "to_harvest"),)},
    )  # fmt: skip
    base.update(kw)
    return Environment(**base)


def _light(**kw) -> LightInput:
    base = dict(
        light_id="g1", name="Lamp", entity_id="switch.lamp", zone_id="z1", dimmable=False,
        plan=PlanReading(allows_control=True, on=True, dim_percent=100.0),
        main=EntityReading("switch.lamp", "off"),
    )  # fmt: skip
    base.update(kw)
    return LightInput(**base)


def test_all_conditions_met_and_the_light_is_off_but_planned_on_gives_one_turn_on():
    decision = decide_light(_env(), _light())
    assert decision.block_codes == () and decision.blocks == ()
    (action,) = decision.actions
    assert (action.domain, action.service, action.entity_id, action.brightness_pct, action.from_state) == ("switch", "turn_on", "switch.lamp", None, "off")
    assert action.to_state == "on" and isinstance(action.reason, Note) and action.reason.key == "light_control.reason_plan_on"


@pytest.mark.parametrize(
    ("env_kw", "light_kw", "code"),
    [
        ({"release_on": False}, {}, "release_off"),
        ({"demo_world": True}, {}, "demo_world"),
        ({"simulation_mode": True}, {}, "simulation_mode"),
        ({"module_enabled": False}, {}, "module_disabled"),
        ({"locks": (EntityReading("switch.lock", "on"),)}, {}, "maintenance_lock"),
        ({"locks": (EntityReading("switch.lock", "unavailable"),)}, {}, "maintenance_lock_unknown"),
        ({"locks": (EntityReading("switch.lock", None),)}, {}, "maintenance_lock_unknown"),
        ({"approvals": ()}, {}, "no_approval"),
        ({"approvals": (ApprovalGrant("other", "crop:lettuce", None),)}, {}, "no_approval"),
        ({"zone_plantings": {}}, {}, "no_active_planting"),
        ({"approvals": (ApprovalGrant("z1", "crop:basil", None),)}, {}, "approval_not_matching"),
        ({}, {"zone_id": None}, "no_light_zone"),
        ({}, {"main": None}, "entity_missing"),
        ({}, {"main": EntityReading("switch.lamp", None)}, "entity_missing"),
        ({}, {"main": EntityReading("switch.lamp", "unavailable")}, "entity_unavailable"),
        ({}, {"main": EntityReading("switch.lamp", "unknown")}, "entity_unavailable"),
        ({}, {"entity_id": "", "main": None}, "entity_not_assigned"),
        ({}, {"entity_id": "fan.lamp", "main": EntityReading("fan.lamp", "off")}, "entity_domain"),
        ({}, {"plan": PlanReading(allows_control=False, causes=("no plan",))}, "plan_not_decided"),
        ({}, {"plan": PlanReading(allows_control=True, on=None)}, "plan_not_decided"),
    ],
)
def test_each_missing_condition_gives_no_call_and_a_keyed_reason(env_kw, light_kw, code):
    decision = decide_light(_env(**env_kw), _light(**light_kw))
    assert decision.actions == ()
    assert code in decision.block_codes
    assert all(isinstance(n, Note) and n.key.startswith("light_control.blocked_") for n in decision.blocks)
    assert len(decision.blocks) == len(decision.block_codes)


def test_a_lock_that_is_on_blocks_even_with_everything_else_in_order_and_one_free_lock_does_not_release_it():
    env = _env(locks=(EntityReading("switch.a", "off"), EntityReading("switch.b", "on")))
    assert decide_light(env, _light()).block_codes == ("maintenance_lock",)


def test_the_release_defaults_to_off_in_the_environment_helper_semantics():
    # the executor reads ``option is True``: anything but an explicit True (missing, None, "on", 1) is off
    source = (PACKAGE / "ha" / "light_control.py").read_text(encoding="utf-8")
    assert 'entry.options.get(CONF_LIGHT_CONTROL_RELEASE, False) is True' in source
    flow = (PACKAGE / "config_flow.py").read_text(encoding="utf-8")
    assert re.search(r"vol\.Optional\(CONF_LIGHT_CONTROL_RELEASE, default=False\)", flow)
    assert "light_control_confirm_missing" in flow


def test_nothing_to_do_when_the_entity_already_has_the_planned_state():
    assert decide_light(_env(), _light(main=EntityReading("switch.lamp", "on"))).actions == ()
    off = decide_light(_env(), _light(plan=PlanReading(True, False), main=EntityReading("switch.lamp", "off")))
    assert off.actions == () and off.in_sync and off.status is not None and off.status.key == "light_control.in_sync"


def test_planned_off_and_currently_on_gives_turn_off_and_a_light_entity_uses_the_light_domain():
    decision = decide_light(_env(), _light(entity_id="light.lamp", plan=PlanReading(True, False), main=EntityReading("light.lamp", "on", 80.0)))
    (action,) = decision.actions
    assert (action.domain, action.service, action.brightness_pct, action.from_state) == ("light", "turn_off", None, "on")
    assert action.reason.key == "light_control.reason_plan_off"


def test_the_minimum_interval_holds_a_due_switch_back_and_releases_it_afterwards():
    recent = NOW - timedelta(minutes=2)
    held = decide_light(_env(), _light(last_switch_at=recent))
    assert held.actions == () and held.deferred_until == recent + lc.MIN_SWITCH_INTERVAL and not held.block_codes
    assert held.status is not None and held.status.key == "light_control.deferred_min_interval"
    later = decide_light(_env(now=NOW + timedelta(minutes=4)), _light(last_switch_at=recent))
    assert len(later.actions) == 1 and later.deferred_until is None
    assert lc.MIN_SWITCH_INTERVAL == timedelta(minutes=5)  # developer default, labelled in the status
    assert {p["source"] for p in lc.parameter_rows()} == {"developer default"}


def test_the_interval_is_not_a_reason_to_hold_back_when_nothing_is_due():
    assert decide_light(_env(), _light(main=EntityReading("switch.lamp", "on"), last_switch_at=NOW)).deferred_until is None


# -- dimming ---------------------------------------------------------------------------------------------------------------


def _dim(level, **kw):
    return _light(
        entity_id="light.lamp", dimmable=True, plan=PlanReading(True, True, level), main=EntityReading("light.lamp", kw.pop("state", "off"), kw.pop("pct", None)), **kw
    )


def test_a_dimmable_light_is_switched_on_with_its_level_and_corrected_when_it_differs():
    (on,) = decide_light(_env(), _dim(60.0)).actions
    assert (on.service, on.brightness_pct) == ("turn_on", 60.0)
    (corrected,) = decide_light(_env(), _dim(60.0, state="on", pct=100.0)).actions
    assert (corrected.service, corrected.brightness_pct, corrected.from_state) == ("turn_on", 60.0, "on")
    assert decide_light(_env(), _dim(60.0, state="on", pct=61.0)).actions == ()  # inside the tolerance: no flapping on rounding
    assert decide_light(_env(), _dim(60.0, state="on", pct=None)).actions == ()  # a level that is not reported is not corrected


def test_a_light_that_is_not_dimmable_never_gets_a_brightness():
    (action,) = decide_light(_env(), _light(entity_id="light.lamp", main=EntityReading("light.lamp", "off"))).actions
    assert action.brightness_pct is None
    corrected = decide_light(_env(), _light(entity_id="light.lamp", main=EntityReading("light.lamp", "on", 30.0)))
    assert corrected.actions == ()  # on is on; its level is not ours to change


def test_a_level_below_100_on_a_switch_is_blocked_and_100_percent_needs_no_dimming():
    blocked = decide_light(_env(), _light(dimmable=True, plan=PlanReading(True, True, 50.0)))
    assert "dim_entity_not_a_light" in blocked.block_codes and blocked.actions == ()
    (plain,) = decide_light(_env(), _light(dimmable=True, plan=PlanReading(True, True, 100.0))).actions
    assert plain.service == "turn_on" and plain.brightness_pct is None


def test_a_separate_dim_entity_gets_the_level_and_must_be_a_light_and_available():
    separate = _light(
        dimmable=True, plan=PlanReading(True, True, 40.0), dim_entity_id="light.dimmer", dim=EntityReading("light.dimmer", "off")
    )
    actions = decide_light(_env(), separate).actions
    assert [(a.domain, a.service, a.entity_id, a.brightness_pct) for a in actions] == [
        ("switch", "turn_on", "switch.lamp", None), ("light", "turn_on", "light.dimmer", 40.0),
    ]
    assert "entity_unavailable" in decide_light(_env(), replace(separate, dim=EntityReading("light.dimmer", "unavailable"))).block_codes
    number = replace(separate, dim_entity_id="number.dimmer", dim=EntityReading("number.dimmer", "5"))
    codes = decide_light(_env(), number).block_codes
    assert "entity_domain" in codes and "dim_entity_not_a_light" in codes  # a number is never set by the executor


def test_no_dimming_is_sent_when_the_light_is_planned_off():
    decision = decide_light(_env(), _dim(60.0, state="on", pct=60.0))
    assert decision.actions == ()
    off = decide_light(_env(), _light(entity_id="light.lamp", dimmable=True, plan=PlanReading(True, False, 0.0), main=EntityReading("light.lamp", "on", 60.0)))
    (action,) = off.actions
    assert action.service == "turn_off" and action.brightness_pct is None


# -- the desired state from the schedule -----------------------------------------------------------------------------------


def test_lit_minutes_and_the_next_change_across_midnight():
    lit = lit_minutes([(22 * 60, 6 * 60)])  # 22:00 - 06:00
    assert lit[23 * 60] and lit[0] and lit[5 * 60 + 59] and not lit[6 * 60] and not lit[21 * 60 + 59]
    assert longest_dark_minutes(lit) == 16 * 60
    assert next_change(lit, datetime(2026, 11, 4, 23, 30, tzinfo=UTC)) == datetime(2026, 11, 5, 6, 0, tzinfo=UTC)
    assert next_change(lit, datetime(2026, 11, 4, 12, 0, 30, tzinfo=UTC)) == datetime(2026, 11, 4, 22, 0, tzinfo=UTC)
    assert next_change(lit_minutes([(0, 1439), (1439, 0)]), NOW) is None  # always lit: never changes
    assert next_change(lit_minutes([]), NOW) is None
    assert longest_dark_minutes(lit_minutes([(0, 1439), (1439, 0)])) == 0
    assert longest_dark_minutes(lit_minutes([])) == 1440


@pytest.fixture
def world():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    greenhouse = entry.add(Greenhouse(name="GH", compass_angle=180.0))
    zone = entry.add(LightZone(name="Z1", greenhouse_id=greenhouse.id))
    light = entry.add(GrowLight(name="L1", entity_id="light.l1", assignment_id=zone.id, power_w=50.0, dimmable=True))
    entry.update(replace(zone, grow_light_ids=(light.id,)))
    module = ALL_MODULES["E"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, glob, entry.get(LightZone, zone.id), light


def _schedule(entry, zone, windows, **setpoints):
    plan = entry.add(
        ControlPlan(
            name="p", target_kind=ControlTargetKind.LIGHT_ZONE, target_id=zone.id, kind=PlanKind.SCHEDULE,
            time_windows=tuple(TimeWindow(start_minute=a, end_minute=b) for a, b in windows), setpoints=dict(setpoints),
        )
    )
    entry.update(replace(entry.get(LightZone, zone.id), control_plan_id=plan.id))
    return plan


def test_the_plan_reading_gives_on_off_dim_zone_and_the_next_boundary_over_midnight(world):
    module, entry, _glob, zone, light = world
    _schedule(entry, zone, [(20 * 60, 4 * 60)], dim_percent=70.0)
    late = datetime(2026, 11, 4, 23, 0, tzinfo=timezone.utc)
    reading, zone_id = module.plan_reading(light.id, late)
    assert zone_id == zone.id and reading.allows_control and reading.on is True and reading.dim_percent == 70.0
    assert reading.next_change == datetime(2026, 11, 5, 4, 0, tzinfo=timezone.utc)
    noon, _ = module.plan_reading(light.id, datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc))
    assert noon.on is False and noon.dim_percent == 0.0 and noon.next_change == datetime(2026, 11, 4, 20, 0, tzinfo=timezone.utc)


def test_a_dimmable_light_without_a_level_and_a_dark_phase_violation_are_not_decided(world):
    module, entry, _glob, zone, light = world
    lit_now = datetime(2026, 11, 4, 5, 0, tzinfo=UTC)
    _schedule(entry, zone, [(0, 600)])  # dimmable, no dim_percent
    reading, _ = module.plan_reading(light.id, lit_now)
    assert not reading.allows_control and reading.causes
    assert not decide_light(_env(), _light(plan=reading)).actions
    plan = entry.list(ControlPlan)[0]
    entry.update(replace(plan, setpoints={"dim_percent": 80.0}))
    entry.update(replace(entry.get(LightZone, zone.id), dark_phase_hours=10.0))  # the windows leave 14 h: enough
    assert module.plan_reading(light.id, lit_now)[0].allows_control
    entry.update(replace(entry.get(LightZone, zone.id), dark_phase_hours=20.0))  # 14 h < 20 h: contradictory, never switched
    bad, _ = module.plan_reading(light.id, lit_now)
    assert not bad.allows_control and bad.causes


def test_no_plan_and_a_light_in_no_zone_are_reported_not_guessed(world):
    module, entry, _glob, zone, light = world
    reading, zone_id = module.plan_reading(light.id, NOW)
    assert zone_id == zone.id and not reading.allows_control
    loose = entry.add(GrowLight(name="Loose", entity_id="switch.x", power_w=10.0))
    _, loose_zone = module.plan_reading(loose.id, NOW)
    assert loose_zone is None
    assert module.plan_reading("nope", NOW)[1] is None


# -- the dark phase check when planting ------------------------------------------------------------------------------------


@pytest.fixture
def planting_world():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    greenhouse = entry.add(Greenhouse(name="GH", compass_angle=180.0))
    bucket = glob.add(ContainerType(name="Bucket", layout=Layout.SINGLE, orientation_model=OrientationModel.NONE))
    zone = entry.add(LightZone(name="Z1", greenhouse_id=greenhouse.id))
    spot = entry.add(Spot(name="B1", container_type_id=bucket.id, greenhouse_id=greenhouse.id, light_zone_id=zone.id))
    slot = entry.add(generate_slots(bucket, spot, greenhouse.compass_angle)[0])
    module = ALL_MODULES["B"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, glob, zone, slot


def _check(module, crop, slot):
    return module.check_planting(crop.id, slot.id, datetime(2026, 5, 1, tzinfo=UTC)).value.warnings


def test_a_plan_that_leaves_too_little_darkness_warns_for_the_crop_and_enough_darkness_does_not(planting_world):
    module, entry, glob, zone, slot = planting_world
    crop = glob.add(Crop(name="Strawberry", scientific_name="Fragaria", dark_phase_hours=10.0))
    _schedule(entry, zone, [(5 * 60, 23 * 60)])  # lit 18 h, dark 6 h
    warnings = _check(module, crop, slot)
    assert f"dark_phase_conflict:{zone.id}" in warnings and "dark_phase_not_checked" not in warnings
    _schedule_update = entry.list(ControlPlan)[0]
    entry.update(replace(_schedule_update, time_windows=(TimeWindow(start_minute=6 * 60, end_minute=18 * 60),)))  # dark 12 h
    ok = _check(module, crop, slot)
    assert "dark_phase_ok" in ok and not any(w.startswith("dark_phase_conflict") for w in ok)


def test_a_plan_over_midnight_counts_the_dark_run_across_midnight(planting_world):
    module, entry, glob, zone, slot = planting_world
    crop = glob.add(Crop(name="Chrysanthemum", scientific_name="Chrysanthemum", dark_phase_hours=12.0))
    _schedule(entry, zone, [(20 * 60, 8 * 60)])  # lit 12 h across midnight, dark 12 h (08:00 - 20:00)
    assert "dark_phase_ok" in _check(module, crop, slot)
    entry.update(replace(entry.list(ControlPlan)[0], time_windows=(TimeWindow(start_minute=19 * 60, end_minute=8 * 60),)))  # dark 11 h
    assert f"dark_phase_conflict:{zone.id}" in _check(module, crop, slot)


def test_where_a_side_is_missing_the_dark_phase_is_reported_as_not_checked(planting_world):
    module, entry, glob, zone, slot = planting_world
    crop = glob.add(Crop(name="Basil", scientific_name="Ocimum"))  # no dark phase value (registry or own)
    _schedule(entry, zone, [(0, 600)])
    assert "dark_phase_not_checked" in _check(module, crop, slot)
    with_value = glob.add(Crop(name="Strawberry", scientific_name="Fragaria", dark_phase_hours=8.0))
    entry.update(replace(entry.list(ControlPlan)[0], kind=PlanKind.DLI_TARGET))
    assert "dark_phase_not_checked" in _check(module, with_value, slot)  # no usable schedule
    other = entry.add(Spot(name="B2", greenhouse_id=zone.greenhouse_id))
    loose = entry.add(Slot(spot_id=other.id, x=1.0, y=1.0, z=1.0))
    assert "dark_phase_not_checked" in _check(module, with_value, loose)  # the spot has no light zone


def test_a_registry_value_counts_like_an_own_value(planting_world):
    from custom_components.hydroponics_manager.core.model.crops import Quantity, RegistryValue

    module, entry, glob, zone, slot = planting_world
    crop = glob.add(Crop(name="Strawberry", scientific_name="Fragaria"))
    glob.add(RegistryValue(crop_id=crop.id, quantity=Quantity.DARK_PERIOD, minimum=10.0, maximum=10.0, unit="h", source_value_ids=()))
    _schedule(entry, zone, [(5 * 60, 23 * 60)])
    assert f"dark_phase_conflict:{zone.id}" in _check(module, crop, slot)


# -- the log ---------------------------------------------------------------------------------------------------------------


def test_the_log_is_an_entry_kind_append_only_history_and_survives_a_round_trip():
    assert LightSwitchEvent in ENTRY_KINDS and LightSwitchEvent.__name__ in HISTORY_KINDS
    entry = Repository(ENTRY_KINDS)
    event = entry.add(
        LightSwitchEvent(
            name="x", grow_light_id="g1", entity_id="light.l", at=NOW, from_state="off", to_state="on", brightness_pct=60.0,
            trigger="boundary", reason_key="light_control.reason_plan_dim", params={"dim": "60.0"},
        )
    )
    with pytest.raises(DomainError):
        entry.delete(LightSwitchEvent, event.id)  # the log cannot be deleted
    back = Repository.from_document(entry.to_document(), ENTRY_KINDS)
    assert back.get(LightSwitchEvent, event.id) == event
    assert from_dict(LightSwitchEvent, to_dict(event)) == event


def test_an_older_reader_keeps_the_log_it_does_not_know():
    entry = Repository(ENTRY_KINDS)
    entry.add(LightSwitchEvent(name="x", grow_light_id="g1", entity_id="light.l", at=NOW, to_state="on"))
    older_kinds = tuple(k for k in ENTRY_KINDS if k is not LightSwitchEvent)
    older = Repository.from_document(entry.to_document(), older_kinds)
    assert Repository.from_document(older.to_document(), ENTRY_KINDS).list(LightSwitchEvent)  # kept and readable again


# -- the guard: one module may switch --------------------------------------------------------------------------------------

#: The only file of the integration allowed to call a service that switches a light or a switch.
EXECUTOR = Path("ha") / "light_control.py"
#: Stage E2: the heater executor, the only other file that switches (a heater's switch or climate entity).
HEATER_EXECUTOR = Path("ha") / "heater_control.py"
SWITCH_SERVICES = {"turn_on", "turn_off", "toggle"}
#: Other files that call a Home Assistant service, with the (domain, service) pairs they may call.
OTHER_CALLERS = {
    # the maintenance lock entity of a circuit (stage G): ``homeassistant.turn_on`` / ``turn_off`` chosen by a conditional
    Path("ha") / "lock.py": {("homeassistant", None)},
    Path("ha") / "notifier.py": {("todo", "add_item"), ("notify", None)},  # reminders
    Path("ha") / "influx_write.py": {(None, None)},  # the integration's own service (domain constant)
    Path("ha") / "todo_sync.py": {("todo", "get_items")},  # stage C2: reads the external to-do lists (sync-back), changes nothing
    Path("ha") / "llm_api.py": {("hydroponics_manager", None)},  # stage MCP: the AI tools call only the integration's own actions
}


def _service_calls(tree: ast.AST):
    """Every ``x.call(...)`` / ``x.async_call(...)``: the literal domain and service (``None`` when not a literal)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {"call", "async_call"} and len(node.args) >= 2:
            domain, service = (a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else None for a in node.args[:2])
            if isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "services":
                yield node.lineno, domain, service


def _python_files():
    return [p for p in (PACKAGE).rglob("*.py")]


def test_only_the_executor_calls_a_light_or_switch_service_and_nothing_else_anywhere_does():
    offenders = []
    seen_executor = False
    for path in _python_files():
        relative = path.relative_to(PACKAGE)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        calls = list(_service_calls(tree))
        if relative in (EXECUTOR, HEATER_EXECUTOR):
            seen_executor = seen_executor or relative == EXECUTOR
            # an executor sends exactly one kind of call: the one built from the Action (domain and service are variables there)
            assert len(calls) == 1 and calls[0][1] is None and calls[0][2] is None
            continue
        allowed = OTHER_CALLERS.get(relative, set())
        for line, domain, service in calls:
            if (domain, service) in allowed or (domain, None) in allowed or (None, None) in allowed:
                if domain in {"light", "switch"}:
                    offenders.append(f"{relative}:{line}")
                continue
            offenders.append(f"{relative}:{line}: {domain}.{service}")
    assert seen_executor
    assert not offenders, offenders


def test_no_other_module_names_a_switching_service_for_the_light_and_switch_domains():
    pattern = re.compile(r"""["'](light|switch)["']\s*,\s*["'](turn_on|turn_off|toggle)["']""")
    for path in _python_files():
        # the executors send the calls; the pure decisions (``core/light_control.py``, stage E2 ``core/heater_control.py``) only
        # name them in the actions they return
        if path.relative_to(PACKAGE) in {EXECUTOR, HEATER_EXECUTOR, Path("core") / "light_control.py", Path("core") / "heater_control.py"}:
            continue
        assert not pattern.search(path.read_text(encoding="utf-8")), path.name


def test_the_executor_has_no_other_service_call_and_every_call_is_awaited_from_the_decision():
    source = (PACKAGE / EXECUTOR).read_text(encoding="utf-8")
    assert source.count("services.async_call(") == 1
    assert "action.domain, action.service" in source
    assert not re.search(r"set_value|number\.|input_number|\.toggle", source)


def test_the_heater_executor_has_one_service_call_built_from_the_decision():
    source = (PACKAGE / HEATER_EXECUTOR).read_text(encoding="utf-8")
    assert source.count("services.async_call(") == 1
    assert "action.domain, action.service, action.payload()" in source
    assert not re.search(r"set_value|number\.|input_number|\.toggle|set_temperature", source)
    core = (PACKAGE / "core" / "heater_control.py").read_text(encoding="utf-8")
    assert "homeassistant" not in core and "async_call" not in core


def test_nothing_changes_the_heater_release_switch_but_the_options_flow():
    hits = []
    for path in _python_files():
        text = path.read_text(encoding="utf-8")
        if "CONF_HEATER_CONTROL_RELEASE" in text and path.name not in {"const.py", "config_flow.py", "heater_control.py"}:
            hits.append(path.name)
    assert not hits, hits
    assert "async_update_entry" not in (PACKAGE / HEATER_EXECUTOR).read_text(encoding="utf-8")


def test_the_core_light_control_imports_nothing_from_home_assistant_and_calls_nothing():
    source = (PACKAGE / "core" / "light_control.py").read_text(encoding="utf-8")
    assert "homeassistant" not in source and "async_call" not in source


def test_nothing_changes_the_release_switch_but_the_options_flow():
    hits = []
    for path in _python_files():
        text = path.read_text(encoding="utf-8")
        if "CONF_LIGHT_CONTROL_RELEASE" in text and path.name not in {"const.py", "config_flow.py", "light_control.py"}:
            hits.append(path.name)
    assert not hits, hits
    assert "async_update_entry" not in (PACKAGE / "ha" / "light_control.py").read_text(encoding="utf-8")


def test_the_simulation_modules_never_reach_the_executor():
    for name in ("simulation.py", "scenarios.py"):
        assert "light_control" not in (PACKAGE / "core" / name).read_text(encoding="utf-8").replace("ActuatorBlock", "")
    for name in ("simulation.py",):
        source = (PACKAGE / "ha" / "services" / name).read_text(encoding="utf-8")
        assert "light_control" not in source and "LightController" not in source

"""Stage LC2 (light control remainders): approval per crop and phase, sunrise and sunset ramps, the lock per light zone, the log size.

Everything here is pure. The executor (``ha/light_control.py``) only reads the world and sends what ``decide_light`` allows.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core import light_control as lc
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.light_control import (
    ApprovalGrant,
    EntityReading,
    Environment,
    LightInput,
    PlanReading,
    ZonePlanting,
    approval_blocks,
    decide_light,
    lit_minutes,
    lit_run,
    lock_blocks,
    log_to_archive,
    ramp_level,
    zone_circuit_ids,
)
from custom_components.hydroponics_manager.core.model.circuit import Circuit
from custom_components.hydroponics_manager.core.model.common import EventOrigin, Layout, OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType, Spot
from custom_components.hydroponics_manager.core.model.crops import ApprovalTargetKind, ControlApproval, Crop, Phase
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.lighting import (
    ControlPlan,
    ControlTargetKind,
    DimmingKind,
    DimmingProfile,
    DimPoint,
    GrowLight,
    LightSwitchEvent,
    LightZone,
    PlanKind,
    TimeWindow,
)
from custom_components.hydroponics_manager.core.model.planting import (
    Occupancy,
    Planting,
    PlantingEvent,
    PlantingEventKind,
    PlantingStatus,
)
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.slotgen import generate_slots

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
LETTUCE, BASIL = "crop:lettuce", "crop:basil"


def _env(**kw) -> Environment:
    base = dict(
        now=NOW, release_on=True, demo_world=False, simulation_mode=False, module_enabled=True,
        approvals=(ApprovalGrant("z1", LETTUCE, "to_harvest"),), zone_plantings={"z1": (ZonePlanting("p1", LETTUCE, "to_harvest"),)},
    )  # fmt: skip
    base.update(kw)
    return Environment(**base)


def _light(**kw) -> LightInput:
    base = dict(
        light_id="g1", name="Lamp", entity_id="switch.lamp", zone_id="z1", dimmable=False,
        plan=PlanReading(allows_control=True, on=True, dim_percent=100.0), main=EntityReading("switch.lamp", "off"),
    )  # fmt: skip
    base.update(kw)
    return LightInput(**base)


# -- 1. approval per crop and phase ----------------------------------------------------------------------------------------------


def _codes(blocks):
    return [code for code, _ in blocks]


def _keys(blocks):
    return [n.key for _, n in blocks]


def test_an_approval_for_the_crop_and_its_current_phase_covers_the_zone():
    assert approval_blocks("z1", (ZonePlanting("p1", LETTUCE, "to_harvest"),), (ApprovalGrant("z1", LETTUCE, "to_harvest"),)) == []
    assert decide_light(_env(), _light()).actions  # and the executor switches


def test_an_approval_without_a_phase_covers_every_phase_of_its_crop_and_an_unknown_phase():
    whole = (ApprovalGrant("z1", LETTUCE, None),)
    assert approval_blocks("z1", (ZonePlanting("p1", LETTUCE, "propagation"), ZonePlanting("p2", LETTUCE, None)), whole) == []


def test_an_approval_for_another_phase_or_another_crop_does_not_cover_and_says_which():
    other_phase = approval_blocks("z1", (ZonePlanting("p1", LETTUCE, "propagation"),), (ApprovalGrant("z1", LETTUCE, "to_harvest"),))
    assert _codes(other_phase) == ["approval_not_matching"]
    (note,) = (n for _, n in other_phase)
    assert note.key == "light_control.blocked_approval_not_matching" and note.params == {"zone": "z1", "crop": LETTUCE, "phase": "propagation"}
    other_crop = approval_blocks("z1", (ZonePlanting("p1", BASIL, "to_harvest"),), (ApprovalGrant("z1", LETTUCE, "to_harvest"),))
    assert _codes(other_crop) == ["approval_not_matching"]


def test_a_phase_that_is_not_known_is_covered_only_by_an_approval_for_every_phase():
    blocks = approval_blocks("z1", (ZonePlanting("p1", LETTUCE, None),), (ApprovalGrant("z1", LETTUCE, "to_harvest"),))
    assert _keys(blocks) == ["light_control.blocked_approval_phase_unknown"]


def test_every_planting_of_the_zone_must_be_covered_and_one_reason_per_crop_and_phase():
    plantings = (
        ZonePlanting("p1", LETTUCE, "to_harvest"), ZonePlanting("p2", BASIL, "to_harvest"), ZonePlanting("p3", BASIL, "to_harvest"),
    )  # fmt: skip
    blocks = approval_blocks("z1", plantings, (ApprovalGrant("z1", LETTUCE, "to_harvest"),))
    assert _codes(blocks) == ["approval_not_matching"]  # basil twice, named once
    decision = decide_light(_env(zone_plantings={"z1": plantings}), _light())
    assert decision.actions == () and "approval_not_matching" in decision.block_codes


def test_approvals_of_another_zone_do_not_count_and_no_approval_is_its_own_reason():
    plantings = (ZonePlanting("p1", LETTUCE, "to_harvest"),)
    assert _codes(approval_blocks("z1", plantings, (ApprovalGrant("z2", LETTUCE, "to_harvest"),))) == ["no_approval"]
    assert _codes(approval_blocks("z1", plantings, ())) == ["no_approval"]


def test_a_zone_without_an_active_planting_is_never_switched_conservative_reading():
    blocks = approval_blocks("z1", (), (ApprovalGrant("z1", LETTUCE, None),))
    assert _keys(blocks) == ["light_control.blocked_no_active_planting"]
    decision = decide_light(_env(zone_plantings={}), _light())
    assert decision.actions == () and decision.block_codes == ("no_active_planting",)


@pytest.fixture
def zone_world():
    """A greenhouse with one zone, two buckets on it (one on a circuit), a crop with phases and a lettuce planting standing now."""
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    greenhouse = entry.add(Greenhouse(name="GH", compass_angle=180.0))
    bucket = glob.add(ContainerType(name="Bucket", layout=Layout.SINGLE, orientation_model=OrientationModel.NONE))
    crop = glob.add(Crop(name="Lettuce", scientific_name="Lactuca", phases=(Phase(name="Seedling", key="seedling"), Phase(name="Leaf", key="leaf"))))
    zone = entry.add(LightZone(name="Z1", greenhouse_id=greenhouse.id))
    circuit = entry.add(Circuit(name="C1", greenhouse_id=greenhouse.id))
    spot = entry.add(Spot(name="B1", container_type_id=bucket.id, greenhouse_id=greenhouse.id, light_zone_id=zone.id, circuit_id=circuit.id))
    slot = entry.add(generate_slots(bucket, spot, greenhouse.compass_angle)[0])
    planting = entry.add(Planting(name="P", crop_id=crop.id, status=PlantingStatus.ACTIVE))
    entry.add(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - timedelta(days=10)))
    module = ALL_MODULES["E"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, glob, zone, crop, planting, circuit, spot


def _approval(entry, zone, crop, phase, *, granted=True, revoked=False):
    return entry.add(ControlApproval(
        name="a", target_kind=ApprovalTargetKind.LIGHT_ZONE, target_id=zone.id, crop_id=crop.id, phase_id=phase,
        registry_value_ids=("rv",), approved_at=NOW - timedelta(days=1) if granted else None, approved_by="Anna" if granted else "",
        revoked=revoked, archived=revoked,
    ))  # fmt: skip


def test_the_world_reader_finds_the_planting_its_phase_and_the_granted_approvals_only(zone_world):
    module, entry, _glob, zone, crop, planting, circuit, _spot = zone_world
    _approval(entry, zone, crop, "leaf")
    _approval(entry, zone, crop, "seedling", granted=False)  # pending: does not count
    _approval(entry, zone, crop, None, revoked=True)  # revoked: does not count
    grants, plantings, circuits = module.light_control_world(NOW)
    assert grants == (ApprovalGrant(zone.id, crop.id, "leaf"),)
    # no phase change recorded: the first phase of the crop
    assert plantings == {zone.id: (ZonePlanting(planting.id, crop.id, "seedling"),)}
    assert circuits == {zone.id: frozenset({circuit.id})}
    assert approval_blocks(zone.id, plantings[zone.id], grants)  # leaf approved, the planting is a seedling: blocked
    entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.PHASE_CHANGE, time=NOW - timedelta(days=2), phase_id="leaf", origin=EventOrigin.ACTUAL))
    _, plantings, _ = module.light_control_world(NOW)
    assert plantings[zone.id][0].phase_id == "leaf" and approval_blocks(zone.id, plantings[zone.id], grants) == []
    # before the phase change it was still a seedling
    assert module.light_control_world(NOW - timedelta(days=3))[1][zone.id][0].phase_id == "seedling"


def test_the_world_reader_counts_only_plantings_standing_now(zone_world):
    module, entry, _glob, zone, _crop, planting, _circuit, _spot = zone_world
    (occ,) = entry.list(Occupancy)
    entry.update(replace(occ, end=NOW - timedelta(hours=1)))
    assert module.light_control_world(NOW)[1] == {}  # the slot was left an hour ago
    entry.update(replace(entry.get(Occupancy, occ.id), end=None, start=NOW + timedelta(days=1)))
    assert module.light_control_world(NOW)[1] == {}  # booked from tomorrow
    entry.update(replace(entry.get(Occupancy, occ.id), start=NOW - timedelta(days=1)))
    entry.update(replace(entry.get(Planting, planting.id), status=PlantingStatus.PLANNED))
    assert zone.id in module.light_control_world(NOW)[1]  # planned but holding the slot: counted (stricter)
    entry.update(replace(entry.get(Planting, planting.id), status=PlantingStatus.ENDED))
    assert module.light_control_world(NOW)[1] == {}


# -- 3. the maintenance lock per light zone -----------------------------------------------------------------------------------


def test_zone_circuits_are_known_only_when_every_spot_of_the_zone_is_on_a_circuit():
    assert zone_circuit_ids([("z1", "c1"), ("z1", "c2"), ("z2", "c3")], "z1") == frozenset({"c1", "c2"})
    assert zone_circuit_ids([("z1", "c1"), ("z1", None)], "z1") is None  # a spot on no circuit: not known
    assert zone_circuit_ids([("z2", "c3")], "z1") is None  # no spot: not known


def test_a_lock_blocks_only_the_zones_on_its_circuit():
    env = _env(
        locks=(EntityReading("switch.lock_a", "on"),), lock_circuits={"switch.lock_a": frozenset({"c1"})},
        zone_circuits={"z1": frozenset({"c2"}), "z2": frozenset({"c1"})},
    )  # fmt: skip
    assert lock_blocks(env, "z1") == []
    assert _codes(lock_blocks(env, "z2")) == ["maintenance_lock"]
    assert decide_light(env, _light()).actions  # zone z1 is not on the locked circuit


def test_a_lock_blocks_every_zone_when_a_relation_is_not_known():
    on = (EntityReading("switch.lock_a", "on"),)
    # the circuits of the zone are not known
    assert _codes(lock_blocks(_env(locks=on, lock_circuits={"switch.lock_a": frozenset({"c1"})}), "z1")) == ["maintenance_lock"]
    # the circuits of the lock are not known
    assert _codes(lock_blocks(_env(locks=on, zone_circuits={"z1": frozenset({"c2"})}), "z1")) == ["maintenance_lock"]
    # a light in no zone
    assert _codes(lock_blocks(_env(locks=on, lock_circuits={"switch.lock_a": frozenset({"c1"})}, zone_circuits={"z1": frozenset({"c2"})}), None)) == ["maintenance_lock"]
    # an unknown lock state on the zone's own circuit blocks too
    unknown = _env(locks=(EntityReading("switch.lock_a", "unavailable"),), lock_circuits={"switch.lock_a": frozenset({"c1"})}, zone_circuits={"z1": frozenset({"c1"})})
    assert _codes(lock_blocks(unknown, "z1")) == ["maintenance_lock_unknown"]


def test_the_environment_blocks_no_longer_list_the_locks():
    env = _env(locks=(EntityReading("switch.lock_a", "on"),))
    assert lc.environment_blocks(env) == []
    assert "maintenance_lock" in decide_light(env, _light()).block_codes  # still per light


# -- 2. sunrise and sunset ramps -----------------------------------------------------------------------------------------------


SUNRISE = DimmingProfile(kind=DimmingKind.SUNRISE_SIMULATION, ramp_minutes=30.0)


def test_the_position_in_the_on_period_counts_over_midnight_and_seconds():
    lit = lit_minutes([(6 * 60, 22 * 60)])
    assert lit_run(lit, datetime(2026, 11, 5, 6, 0, tzinfo=UTC)) == (0.0, 960.0)
    assert lit_run(lit, datetime(2026, 11, 5, 21, 59, 30, tzinfo=UTC)) == (959.5, 0.5)
    assert lit_run(lit, datetime(2026, 11, 5, 23, 0, tzinfo=UTC)) is None  # off
    night = lit_minutes([(22 * 60, 6 * 60)])
    assert lit_run(night, datetime(2026, 11, 5, 0, 0, tzinfo=UTC)) == (120.0, 360.0)
    assert lit_run(lit_minutes([(0, 1439), (1439, 0)]), NOW) is None  # always on: no edge


def test_the_sunrise_ramp_rises_from_the_minimum_and_the_sunset_ramp_falls_to_it():
    assert ramp_level(SUNRISE, 0.0, 960.0, 80.0, 20.0).level == 20.0
    rising = ramp_level(SUNRISE, 15.0, 945.0, 80.0, 20.0)
    assert rising.level == 50.0 and rising.note.key == "light_control.ramp_sunrise" and rising.reason.key == "light_control.reason_ramp_sunrise"
    middle = ramp_level(SUNRISE, 300.0, 660.0, 80.0, 20.0)
    assert middle.level is None and middle.note.key == "light_control.ramp_outside"
    falling = ramp_level(SUNRISE, 950.0, 10.0, 80.0, 20.0)
    assert falling.level == 40.0 and falling.note.key == "light_control.ramp_sunset"
    short = ramp_level(SUNRISE, 20.0, 10.0, 80.0, 20.0)  # a 30 min period: both ramps overlap, the lower one counts
    assert short.level == 40.0


def test_no_ramp_without_its_inputs_and_never_an_invented_minimum():
    assert ramp_level(None, 0.0, 10.0, 80.0, 20.0).level is None
    assert ramp_level(DimmingProfile(), 0.0, 10.0, 80.0, 20.0) == lc.Ramp(None, None)
    assert ramp_level(DimmingProfile(kind=DimmingKind.SUNRISE_SIMULATION), 0.0, 10.0, 80.0, 20.0).note.key == "light_control.ramp_profile_incomplete"
    assert ramp_level(DimmingProfile(kind=DimmingKind.SUNRISE_SIMULATION, ramp_minutes=0), 0.0, 10.0, 80.0, 20.0).level is None
    assert ramp_level(SUNRISE, 0.0, 10.0, 80.0, None).note.key == "light_control.ramp_needs_minimum"
    assert ramp_level(SUNRISE, 0.0, 10.0, 20.0, 20.0).note.key == "light_control.ramp_minimum_not_below"


def test_a_custom_profile_follows_its_points_from_the_start_of_the_period():
    custom = DimmingProfile(kind=DimmingKind.CUSTOM, points=(DimPoint(minute=60, level_percent=80.0), DimPoint(minute=0, level_percent=20.0)))
    assert ramp_level(custom, 0.0, 600.0, 100.0, 10.0).level == 20.0
    assert ramp_level(custom, 30.0, 570.0, 100.0, 10.0).level == 50.0
    assert ramp_level(custom, 500.0, 5.0, 100.0, 10.0).level == 80.0  # the last level holds to the end
    low = DimmingProfile(kind=DimmingKind.CUSTOM, points=(DimPoint(minute=0, level_percent=5.0),))
    assert ramp_level(low, 0.0, 600.0, 100.0, 10.0).note.key == "light_control.ramp_point_outside"
    assert ramp_level(DimmingProfile(kind=DimmingKind.CUSTOM), 0.0, 600.0, 100.0, 10.0).note.key == "light_control.ramp_profile_incomplete"


def _ramp_light(since, until, *, state="off", pct=None, **kw):
    plan = PlanReading(True, True, 80.0, since_on_minutes=since, until_off_minutes=until, dimming=SUNRISE)
    base = dict(entity_id="light.lamp", dimmable=True, plan=plan, main=EntityReading("light.lamp", state, pct), min_dim_percent=20.0)
    base.update(kw)
    return _light(**base)


def test_the_executor_switches_on_at_the_minimum_and_steps_the_ramp_at_its_runs():
    (on,) = decide_light(_env(), _ramp_light(0.0, 960.0)).actions
    assert (on.service, on.brightness_pct, on.reason.key) == ("turn_on", 20.0, "light_control.reason_ramp_sunrise")
    step = decide_light(_env(), _ramp_light(15.0, 945.0, state="on", pct=20.0))
    (action,) = step.actions
    assert (action.brightness_pct, action.from_state) == (50.0, "on") and step.desired_dim_percent == 50.0
    assert step.ramp.key == "light_control.ramp_sunrise"
    # a step is a call: it waits for the minimum interval like any other switch
    held = decide_light(_env(), _ramp_light(15.0, 945.0, state="on", pct=20.0, last_switch_at=NOW - timedelta(minutes=2)))
    assert held.actions == () and held.deferred_until == NOW + timedelta(minutes=3)
    # after the ramp the schedule's level, at the end the sunset ramp, then off at the edge as before
    (full,) = decide_light(_env(), _ramp_light(300.0, 660.0, state="on", pct=50.0)).actions
    assert full.brightness_pct == 80.0 and full.reason.key == "light_control.reason_plan_dim"
    (down,) = decide_light(_env(), _ramp_light(950.0, 10.0, state="on", pct=80.0)).actions
    assert down.brightness_pct == 40.0 and down.reason.key == "light_control.reason_ramp_sunset"


def test_a_light_that_is_not_dimmable_ignores_the_ramp_and_a_switch_dim_entity_keeps_its_old_behaviour():
    plain = _light(plan=PlanReading(True, True, 100.0, since_on_minutes=0.0, until_off_minutes=960.0, dimming=SUNRISE))
    (on,) = decide_light(_env(), plain).actions
    assert on.brightness_pct is None and decide_light(_env(), plain).ramp is None
    switch = _ramp_light(0.0, 960.0, entity_id="switch.lamp", main=EntityReading("switch.lamp", "off"))
    switch = replace(switch, plan=replace(switch.plan, dim_percent=100.0))
    decision = decide_light(_env(), switch)
    (action,) = decision.actions
    assert action.brightness_pct is None and decision.ramp.key == "light_control.ramp_needs_light_entity"


def test_a_dimmable_light_without_a_minimum_switches_at_the_edges_and_says_why():
    decision = decide_light(_env(), _ramp_light(0.0, 960.0, min_dim_percent=None))
    (on,) = decision.actions
    assert on.brightness_pct == 80.0 and decision.ramp.key == "light_control.ramp_needs_minimum"


def test_the_plan_reading_carries_the_position_and_the_zone_profile():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    greenhouse = entry.add(Greenhouse(name="GH", compass_angle=180.0))
    zone = entry.add(LightZone(name="Z1", greenhouse_id=greenhouse.id, dimming_profile=SUNRISE))
    light = entry.add(GrowLight(name="L1", entity_id="light.l1", assignment_id=zone.id, power_w=50.0, dimmable=True, min_dim_percent=20.0))
    entry.update(replace(zone, grow_light_ids=(light.id,)))
    plan = entry.add(ControlPlan(
        name="p", target_kind=ControlTargetKind.LIGHT_ZONE, target_id=zone.id, kind=PlanKind.SCHEDULE,
        time_windows=(TimeWindow(start_minute=6 * 60, end_minute=22 * 60),), setpoints={"dim_percent": 80.0},
    ))  # fmt: skip
    entry.update(replace(entry.get(LightZone, zone.id), control_plan_id=plan.id))
    module = ALL_MODULES["E"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    reading, _ = module.plan_reading(light.id, datetime(2026, 11, 5, 6, 10, tzinfo=UTC))
    assert (reading.since_on_minutes, reading.until_off_minutes, reading.dimming) == (10.0, 950.0, SUNRISE)
    off, _ = module.plan_reading(light.id, datetime(2026, 11, 5, 23, 0, tzinfo=UTC))
    assert off.since_on_minutes is None and off.until_off_minutes is None


# -- 4. the size of the switch log ---------------------------------------------------------------------------------------------


def _line(light, minutes):
    return LightSwitchEvent(name="x", grow_light_id=light, entity_id="light.l", at=NOW - timedelta(minutes=minutes), to_state="on")


def test_nothing_moves_until_the_log_is_over_the_kept_size_plus_the_batch():
    lines = [_line("g1", m) for m in range(12)]
    assert log_to_archive(lines, keep_newest=10, batch=2) == []
    lines.append(_line("g1", 100))
    moved = log_to_archive(lines, keep_newest=10, batch=2)
    assert [e.at for e in moved] == sorted(e.at for e in moved)  # oldest first
    assert len(moved) == 3 and all(e.at <= NOW - timedelta(minutes=10) for e in moved)


def test_the_newest_line_of_every_light_always_stays_for_the_minimum_interval():
    lines = [_line("g1", m) for m in range(20)] + [_line("g2", 500)]
    moved = log_to_archive(lines, keep_newest=5, batch=0)
    assert not any(e.grow_light_id == "g2" for e in moved)  # its only line, far older than the kept five
    assert len(moved) == 15


def test_the_defaults_are_labelled_and_lines_leave_only_through_the_archive_store_path():
    rows = {r["key"]: r for r in lc.parameter_rows()}
    assert rows["log_keep_newest"]["value"] == lc.LOG_KEEP_NEWEST and rows["log_keep_newest"]["source"] == "developer default"
    entry = Repository(ENTRY_KINDS)
    line = entry.add(_line("g1", 1))
    with pytest.raises(ValidationFailed):
        entry.delete(LightSwitchEvent, line.id)  # history: never deleted
    with pytest.raises(ValidationFailed):
        entry.move_to_archive_store(Planting, ["x"])  # only the switch log may move to an archive store
    assert entry.move_to_archive_store(LightSwitchEvent, [line.id, "unknown"]) == [line]
    assert entry.list(LightSwitchEvent, include_archived=True) == []

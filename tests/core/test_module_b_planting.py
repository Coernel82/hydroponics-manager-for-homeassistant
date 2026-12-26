"""Module B (planting and planning): overlap check, yearly calendar, backward planning on a real repository."""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.common import Layout, OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType, Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import Crop, Phase
from custom_components.hydroponics_manager.core.model.lighting import AssignmentKind, GrowLight
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting, PlantingStatus
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.slotgen import generate_slots
from custom_components.hydroponics_manager.core.status import ResultStatus


def _t(month, day, year=2026):
    return datetime(year, month, day, tzinfo=UTC)


@pytest.fixture
def world():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    greenhouse = entry.add(Greenhouse(name="GH", compass_angle=180.0))
    bucket = glob.add(ContainerType(name="Bucket", layout=Layout.SINGLE, orientation_model=OrientationModel.NONE))
    spot = entry.add(Spot(name="B1", container_type_id=bucket.id, greenhouse_id=greenhouse.id))
    slot = generate_slots(bucket, spot, greenhouse.compass_angle)[0]
    entry.add(slot)
    lettuce = glob.add(Crop(scientific_name="Lactuca sativa", total_growth_days=60, harvest_begin_day=45))
    herb = glob.add(Crop(scientific_name="Mentha spicata"))  # no durations
    module = ALL_MODULES["B"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, greenhouse, slot, lettuce, herb


def _occupy(entry, slot, start, end, **planting_kwargs):
    planting = entry.add(Planting(crop_id="x", **planting_kwargs))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=start, end=end))
    return planting


def test_check_planting_free_slot(world):
    module, _, _, slot, lettuce, _ = world
    result = module.check_planting(lettuce.id, slot.id, _t(3, 1))
    assert result.status is ResultStatus.ESTIMATED
    assert result.assumptions
    assert result.value.planting_allowed
    assert "tank_conflict_not_checked" in result.value.warnings  # never reported as "no conflict"


def test_check_planting_rejects_overlap_but_allows_back_to_back(world):
    module, entry, _, slot, lettuce, _ = world
    _occupy(entry, slot, _t(3, 1), _t(4, 1))
    clash = module.check_planting(lettuce.id, slot.id, _t(3, 20))
    assert not clash.value.planting_allowed
    assert any(w.startswith("occupancy_overlap:") for w in clash.value.warnings)
    assert module.check_planting(lettuce.id, slot.id, _t(4, 1)).value.planting_allowed  # [from, to)
    # growth duration reaches into a later occupancy
    _occupy(entry, slot, _t(6, 1), _t(7, 1))
    assert not module.check_planting(lettuce.id, slot.id, _t(4, 15)).value.planting_allowed  # ends 14 Jun


def test_a_later_booking_counts_because_the_planting_is_stored_open_ended(world):
    """plant stores an open occupancy, so a booking after the planned end (60 days) still collides; free_slots agrees."""
    module, entry, _, slot, lettuce, _ = world
    _occupy(entry, slot, _t(9, 1), None)
    check = module.check_planting(lettuce.id, slot.id, _t(5, 1))  # planned end 30 Jun, before the booking
    assert not check.value.planting_allowed
    assert any(w.startswith("occupancy_overlap:") for w in check.value.warnings)
    assert slot.id not in module.free_slots(lettuce.id, _t(5, 1)).value


def test_check_planting_without_growth_days_is_open_ended(world):
    module, entry, _, slot, _, herb = world
    _occupy(entry, slot, _t(9, 1), None)
    assert not module.check_planting(herb.id, slot.id, _t(5, 1)).value.planting_allowed


def test_check_planting_unknown_input(world):
    module, _, _, slot, lettuce, _ = world
    assert module.check_planting("nope", slot.id, _t(3, 1)).status is ResultStatus.UNKNOWN
    assert module.check_planting(lettuce.id, "nope", _t(3, 1)).status is ResultStatus.UNKNOWN
    assert module.check_planting(lettuce.id, slot.id, datetime(2026, 3, 1)).status is ResultStatus.UNKNOWN


def test_year_calendar(world):
    module, entry, greenhouse, slot, *_ = world
    _occupy(entry, slot, _t(3, 1), _t(5, 1), planned_first_harvest=_t(4, 15))
    _occupy(entry, slot, _t(5, 1), _t(7, 1))
    _occupy(entry, slot, _t(1, 1, 2025), _t(2, 1, 2025))  # other year
    cancelled = _occupy(entry, slot, _t(8, 1), _t(8, 5), status=PlantingStatus.CANCELLED)
    result = module.year_calendar(greenhouse.id, 2026)
    assert result.status is ResultStatus.VALID
    assert [(e.occupied_from, e.free_from, e.ripe_from) for e in result.value] == [
        (date(2026, 3, 1), date(2026, 5, 1), date(2026, 4, 15)),
        (date(2026, 5, 1), date(2026, 7, 1), None),
    ]
    assert cancelled.id not in {e.planting_id for e in result.value}
    assert module.year_calendar(greenhouse.id, 2025).value[0].occupied_from == date(2025, 1, 1)
    assert module.year_calendar("nope", 2026).status is ResultStatus.UNKNOWN


def test_plan_backwards(world):
    module, _, _, _, lettuce, herb = world
    result = module.plan_backwards(lettuce.id, date(2026, 6, 15))
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.sow_date == date(2026, 6, 15) - timedelta(days=45)
    assert result.value.transplant_date is None
    assert module.plan_backwards(herb.id, date(2026, 6, 15)).status is ResultStatus.UNKNOWN
    assert module.plan_backwards("nope", date(2026, 6, 15)).status is ResultStatus.UNKNOWN


def _column():
    """Three slots above each other (z 0.5, 1.0, 1.5 m) in one column."""
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    spot = entry.add(Spot(name="Tower"))
    slots = [entry.add(Slot(spot_id=spot.id, level=i, index=0, x=0.0, y=0.0, z=0.5 + 0.5 * i)) for i in range(3)]
    module = ALL_MODULES["B"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, glob, slots


def _grown(entry, glob, slot, height, start=None):
    crop = glob.add(Crop(name=f"c{height}", scientific_name="x", growth_height_m=height))
    planting = entry.add(Planting(crop_id=crop.id))
    entry.add(Occupancy(slot_id=slot.id, planting_id=planting.id, start=start or _t(5, 1), end=None))
    return crop, planting


def test_climbing_crop_blocks_the_slots_above_it():
    module, entry, glob, slots = _column()
    tomato = glob.add(Crop(name="Tomato", scientific_name="Solanum", growth_height_m=1.0))  # reaches z 0.5 .. 1.5
    other, _ = _grown(entry, glob, slots[1], 0.0)  # a flat crop one level up
    result = module.check_planting(tomato.id, slots[0].id, _t(6, 1))
    assert not result.value.planting_allowed
    assert f"growth_space_taken:{slots[1].id}" in result.value.warnings


def test_hanging_crop_blocks_the_slot_below_and_is_blocked_from_above():
    module, entry, glob, slots = _column()
    berry = glob.add(Crop(name="Berry", scientific_name="Fragaria", growth_height_m=-0.5))  # reaches z 1.0 .. 0.5
    _grown(entry, glob, slots[0], 0.0)
    result = module.check_planting(berry.id, slots[1].id, _t(6, 1))
    assert f"growth_space_taken:{slots[0].id}" in result.value.warnings
    # the other way round: a planted hanger blocks a new planting one level below
    module2, entry2, glob2, slots2 = _column()
    _grown(entry2, glob2, slots2[1], -0.5)
    flat = glob2.add(Crop(name="Flat", scientific_name="Y", growth_height_m=0.0))
    blocked = module2.check_planting(flat.id, slots2[0].id, _t(6, 1))
    assert not blocked.value.planting_allowed
    assert any(w.startswith("growth_space_of:") for w in blocked.value.warnings)


def test_growth_space_free_unknown_height_and_other_columns():
    module, entry, glob, slots = _column()
    short = glob.add(Crop(name="Short", scientific_name="S", growth_height_m=0.2))  # reaches only up to z 0.7
    _grown(entry, glob, slots[1], 0.0)
    result = module.check_planting(short.id, slots[0].id, _t(6, 1))
    assert result.value.planting_allowed
    unknown = glob.add(Crop(name="Unknown", scientific_name="U"))
    result = module.check_planting(unknown.id, slots[2].id, _t(6, 1))
    assert "growth_height_unknown" in result.value.warnings  # never read as "needs no space"
    assert result.value.planting_allowed
    # a slot of another column is never touched
    other = entry.add(Slot(spot_id=slots[0].spot_id, level=1, index=1, x=0.1, y=0.0, z=1.0))
    _grown(entry, glob, other, 0.0)
    tall = glob.add(Crop(name="Tall", scientific_name="T", growth_height_m=2.0))
    assert module.check_planting(tall.id, slots[0].id, _t(6, 1)).value.warnings.count("growth_space_taken:" + other.id) == 0


def test_free_slots_leaves_the_growth_space_of_the_column_free():
    module, entry, glob, slots = _column()
    _grown(entry, glob, slots[1], 0.0)  # a flat crop on the middle level
    tomato = glob.add(Crop(name="Tomato", scientific_name="Solanum", growth_height_m=1.0))
    result = module.free_slots(tomato.id, _t(6, 1))
    # the bottom slot would grow into the occupied middle slot, the middle one is taken, the top one is free
    assert result.value == (slots[2].id,)
    flat = glob.add(Crop(name="Flat", scientific_name="F", growth_height_m=0.0))
    assert set(module.free_slots(flat.id, _t(6, 1)).value) == {slots[0].id, slots[2].id}
    assert module.free_slots("crop:nope", _t(6, 1)).status.value == "unknown"


def test_growth_blocked_slots_names_the_levels_kept_free():
    module, entry, glob, slots = _column()
    _grown(entry, glob, slots[0], 1.0)  # reaches z 0.5 .. 1.5: both slots above stay free
    result = module.growth_blocked_slots(_t(6, 1))
    assert [b.slot_id for b in result.value] == sorted([slots[1].id, slots[2].id])
    assert result.status.value == "valid"
    # an occupied slot in the interval is not listed; a planting without height is named in the assumptions
    _grown(entry, glob, slots[1], 0.0)
    assert [b.slot_id for b in module.growth_blocked_slots(_t(6, 1)).value] == [slots[2].id]
    unknown = glob.add(Crop(name="U", scientific_name="U"))
    other = entry.add(Planting(crop_id=unknown.id))
    entry.add(Occupancy(slot_id=slots[2].id, planting_id=other.id, start=_t(5, 1), end=None))
    result = module.growth_blocked_slots(_t(6, 1))
    assert result.status.value == "estimated" and any(other.id in a for a in result.assumptions)


def test_growth_below_floor_is_a_conflict_and_above_eave_a_note():
    module, entry, glob, slots = _column()
    hanger = glob.add(Crop(name="Hanger", scientific_name="H", growth_height_m=-0.8))  # slot 0 sits at z 0.5
    result = module.check_planting(hanger.id, slots[0].id, _t(6, 1))
    assert not result.value.planting_allowed
    assert f"growth_space_below_floor:{slots[0].id}" in result.value.warnings
    assert module.check_planting(hanger.id, slots[1].id, _t(6, 1)).value.planting_allowed
    entry.add(Greenhouse(name="G", eave_height=1.8))
    climber = glob.add(Crop(name="Climber", scientific_name="C", growth_height_m=1.0))
    result = module.check_planting(climber.id, slots[2].id, _t(6, 1))  # z 1.5 + 1.0 > 1.8
    assert result.value.planting_allowed and "growth_above_eave" in result.value.warnings


def test_check_planting_can_leave_the_moved_planting_out():
    module, entry, glob, slots = _column()
    tomato, planting = _grown(entry, glob, slots[0], 1.0)  # reaches z 0.5 .. 1.5, sits in slot 0
    blocked = module.check_planting(tomato.id, slots[1].id, _t(6, 1))
    assert not blocked.value.planting_allowed  # its own old position blocks the target
    moved = module.check_planting(tomato.id, slots[1].id, _t(6, 1), planting.id)
    assert moved.value.planting_allowed


def _phased(glob, *heights, days=10.0):
    phases = tuple(Phase(name=f"p{i}", duration_days=days, growth_height_m=h) for i, h in enumerate(heights))
    return glob.add(Crop(name="Phased", scientific_name="Ph", phases=phases, total_growth_days=days * len(heights)))


def test_phase_heights_are_checked_over_time():
    module, entry, glob, slots = _column()
    grower = _phased(glob, 0.0, 1.0)  # flat for 10 days, then reaches 1.0 m up
    _, planting = _grown(entry, glob, slots[1], 0.0, start=_t(5, 1))
    # the neighbour above stays 20 days, the grower in slot 0 climbs after 10 days -> conflict only in the second half
    early = module.check_planting(grower.id, slots[0].id, _t(5, 1))
    assert f"growth_space_taken:{slots[1].id}" in early.value.warnings
    flat_only = _phased(glob, 0.0, 0.0)
    assert module.check_planting(flat_only.id, slots[0].id, _t(5, 1)).value.planting_allowed
    # the neighbour is gone before the climbing phase starts: no conflict
    module2, entry2, glob2, slots2 = _column()
    grower2 = _phased(glob2, 0.0, 1.0)
    other = glob2.add(Crop(name="Short", scientific_name="S", growth_height_m=0.0))
    entry2.add_occupancy(Occupancy(slot_id=slots2[1].id, planting_id=entry2.add(Planting(crop_id=other.id)).id, start=_t(5, 1), end=_t(5, 8)))
    assert module2.check_planting(grower2.id, slots2[0].id, _t(5, 1)).value.planting_allowed


def test_growth_blocked_slots_follows_the_phase_at_that_time():
    module, entry, glob, slots = _column()
    crop = _phased(glob, 0.0, 1.0)
    planting = entry.add(Planting(crop_id=crop.id))
    entry.add_occupancy(Occupancy(slot_id=slots[0].id, planting_id=planting.id, start=_t(5, 1), end=None))
    assert module.growth_blocked_slots(_t(5, 5)).value == ()
    assert {b.slot_id for b in module.growth_blocked_slots(_t(5, 15)).value} == {slots[1].id, slots[2].id}


def test_grow_light_and_ridge_limit_the_growth_upwards():
    module, entry, glob, slots = _column()
    spot_id = slots[0].spot_id
    entry.add(Greenhouse(name="G", eave_height=1.8, ridge_height=2.4))
    entry.add(GrowLight(name="L", assignment_kind=AssignmentKind.SPOT, assignment_id=spot_id, mount_height_m=1.4))
    tall = glob.add(Crop(name="Tall", scientific_name="T", growth_height_m=1.0))  # slot 0 at 0.5 -> top 1.5 > 1.4
    check = module.check_planting(tall.id, slots[0].id, _t(6, 1))
    assert not check.value.planting_allowed
    assert any(w.startswith("growth_reaches_light:") for w in check.value.warnings)
    giant = glob.add(Crop(name="Giant", scientific_name="G", growth_height_m=2.5))
    assert "growth_above_ridge" in module.check_planting(giant.id, slots[2].id, _t(6, 1)).value.warnings


def test_growth_preview_lists_the_heights_phase_by_phase():
    module, entry, glob, slots = _column()
    entry.add(Greenhouse(name="G", ridge_height=2.4))
    entry.add(GrowLight(name="L", assignment_kind=AssignmentKind.SPOT, assignment_id=slots[0].spot_id, mount_height_m=1.6))
    crop = _phased(glob, 0.1, 0.6)
    result = module.growth_preview(crop.id, slots[0].id, _t(6, 1))
    rows = result.value.rows
    assert [r.height_m for r in rows[:2]] == [0.1, 0.6]
    assert rows[1].high_z == pytest.approx(1.1)
    assert rows[1].light_headroom_m == pytest.approx(0.5) and rows[1].roof_headroom_m == pytest.approx(1.3)
    assert rows[-1].height_m is None  # after the last phase the height is unknown
    assert module.growth_preview("nope", slots[0].id, _t(6, 1)).status.value == "unknown"


def test_light_in_the_zone_of_the_spot_limits_the_growth():
    from custom_components.hydroponics_manager.core.model.lighting import LightZone

    module, entry, glob, slots = _column()
    spot = entry.get(Spot, slots[0].spot_id)
    light = entry.add(GrowLight(name="L", assignment_kind=AssignmentKind.GREENHOUSE, assignment_id="x", mount_height_m=1.4))
    zone = entry.add(LightZone(name="Z", grow_light_ids=(light.id,)))
    spot.light_zone_id = zone.id
    tall = glob.add(Crop(name="Tall", scientific_name="T", growth_height_m=1.0))
    assert f"growth_reaches_light:{light.id}" in module.check_planting(tall.id, slots[0].id, _t(6, 1)).value.warnings


def test_variety_growth_values_replace_the_crop_values():
    from custom_components.hydroponics_manager.core.model.crops import CropVariety

    module, entry, glob, slots = _column()
    tomato = glob.add(Crop(name="Tomato", scientific_name="Solanum lycopersicum"))  # the crop itself states no height
    bush = glob.add(CropVariety(name="Tiny Tim", crop_id=tomato.id, growth_habit="determinate", growth_height_m=0.4))
    vine = glob.add(CropVariety(name="Sunray", crop_id=tomato.id, growth_habit="indeterminate", growth_height_m=1.2))
    plain = module.check_planting(tomato.id, slots[0].id, _t(6, 1))
    assert "growth_height_unknown" in plain.value.warnings  # no variety: unknown, not "no space"
    # a neighbour above at 1.0 m: the 0.4 m bush leaves it alone, the 1.2 m vine does not
    _grown(entry, glob, slots[1], 0.0)
    assert module.check_planting(tomato.id, slots[0].id, _t(6, 1), None, bush.id).value.planting_allowed
    assert not module.check_planting(tomato.id, slots[0].id, _t(6, 1), None, vine.id).value.planting_allowed
    assert module.growth_preview(tomato.id, slots[0].id, _t(6, 1), vine.id).value.rows[0].height_m == 1.2


def test_a_planting_blocks_the_column_with_the_height_of_its_variety():
    from custom_components.hydroponics_manager.core.model.crops import CropVariety

    module, entry, glob, slots = _column()
    tomato = glob.add(Crop(name="Tomato", scientific_name="Solanum lycopersicum"))
    vine = glob.add(CropVariety(name="Sunray", crop_id=tomato.id, growth_height_m=1.2))
    planting = entry.add(Planting(crop_id=tomato.id, variety=vine.id))
    entry.add_occupancy(Occupancy(slot_id=slots[0].id, planting_id=planting.id, start=_t(5, 1), end=None))
    assert {b.slot_id for b in module.growth_blocked_slots(_t(5, 2)).value} == {slots[1].id, slots[2].id}


# --- tank conflict, oversupply note, column report, gable roof -----------------------------------------------------

from custom_components.hydroponics_manager.core.model.crops import DemandUnit, Quantity, RegistryValue  # noqa: E402
from custom_components.hydroponics_manager.core.model.household import SupplyTarget  # noqa: E402


def _range(glob, crop, quantity, low, high):
    glob.add(RegistryValue(crop_id=crop.id, quantity=quantity, minimum=low, maximum=high))


def _tank_world():
    """Two spots on one circuit, one planting standing in the second."""
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    a = entry.add(Spot(name="A", circuit_id="c1"))
    b = entry.add(Spot(name="B", circuit_id="c1"))
    slot_a = entry.add(Slot(spot_id=a.id, x=0.0, y=0.0, z=0.0))
    slot_b = entry.add(Slot(spot_id=b.id, x=1.0, y=0.0, z=0.0))
    new = glob.add(Crop(name="New", scientific_name="N", total_growth_days=30))
    old = glob.add(Crop(name="Old", scientific_name="O", total_growth_days=30))
    planting = entry.add(Planting(crop_id=old.id))
    entry.add(Occupancy(slot_id=slot_b.id, planting_id=planting.id, start=_t(5, 1), end=None))
    module = ALL_MODULES["B"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, glob, slot_a, new, old, planting


def test_tank_conflict_needs_disjoint_registry_ranges_on_both_sides():
    module, _, glob, slot, new, old, planting = _tank_world()
    _range(glob, new, Quantity.PH, 5.5, 6.0)
    _range(glob, new, Quantity.EC, 1.0, 2.0)
    warnings = module.check_planting(new.id, slot.id, _t(5, 10)).value.warnings
    assert "tank_conflict_not_checked" in warnings  # the other crop has no ranges: never "no conflict"
    assert not any(w.startswith("tank_conflict:") for w in warnings)
    _range(glob, old, Quantity.PH, 6.5, 7.0)  # disjoint
    _range(glob, old, Quantity.EC, 1.5, 2.5)  # overlapping
    result = module.check_planting(new.id, slot.id, _t(5, 10))
    assert f"tank_conflict:{planting.id}:ph" in result.value.warnings
    assert f"tank_conflict:{planting.id}:ec" not in result.value.warnings
    assert result.value.planting_allowed  # a warning, not a block


def test_tank_ranges_overlap_note_and_other_circuit_or_time_do_not_count():
    module, entry, glob, slot, new, old, _ = _tank_world()
    for crop in (new, old):
        _range(glob, crop, Quantity.PH, 5.5, 6.5)
        _range(glob, crop, Quantity.EC, 1.0, 2.0)
    assert "tank_ranges_overlap" in module.check_planting(new.id, slot.id, _t(5, 10)).value.warnings
    spot = entry.get(Spot, slot.spot_id)
    spot.circuit_id = "other"
    entry.update(spot)
    assert "tank_circuit_has_no_other_planting" in module.check_planting(new.id, slot.id, _t(5, 10)).value.warnings
    spot.circuit_id = None
    entry.update(spot)
    assert "tank_conflict_not_checked" in module.check_planting(new.id, slot.id, _t(5, 10)).value.warnings


def test_oversupply_note_does_not_block():
    module, entry, glob, slot, new, old, _ = _tank_world()
    old.expected_yield_per_plant = 1.0
    old.harvest_duration_days = 1
    glob.update(old)
    for p in entry.list(Planting):
        p.plant_count, p.planned_first_harvest = 100, _t(6, 10)
        entry.update(p)
    warnings = module.check_planting(new.id, slot.id, _t(5, 10)).value.warnings
    assert "oversupply_not_checked" in warnings  # no target yet
    target = glob.add(SupplyTarget(name="t", crop_id=old.id, amount_per_week=1.0, unit=DemandUnit.KG, surplus_tolerance=0.1, months=(6,)))
    check = module.check_planting(new.id, slot.id, _t(5, 10))
    assert f"oversupply:{target.id}" in check.value.warnings
    assert "oversupply_not_checked" not in check.value.warnings
    assert check.value.planting_allowed


def test_column_growth_report_lists_occupied_and_free_levels():
    module, entry, glob, slots = _column()
    tomato, _ = _grown(entry, glob, slots[0], 1.0)  # z 0.5 reaches 0.5 .. 1.5
    entry.add(Slot(spot_id=slots[0].spot_id, level=0, index=1, x=1.0, y=0.0, z=0.5))
    report = module.column_growth_report(slots[0].spot_id, _t(6, 1))
    assert report.status is ResultStatus.VALID
    first, second = report.value
    assert [lv.slot_id for lv in first.occupied] == [slots[0].id]
    assert first.occupied[0].height_m == 1.0 and first.occupied[0].high_z == pytest.approx(1.5)
    free = {lv.slot_id: lv for lv in first.free}
    assert free[slots[1].id].blocked_by == first.occupied[0].planting_id  # z 1.0 is inside the plant
    assert free[slots[2].id].blocked_by == first.occupied[0].planting_id  # z 1.5 is the tip
    assert second.index == 1 and not second.occupied and len(second.free) == 1
    assert module.column_growth_report("nope", _t(6, 1)).status is ResultStatus.UNKNOWN
    assert module.column_growth_report(slots[0].spot_id, datetime(2026, 6, 1)).status is ResultStatus.UNKNOWN


def test_column_growth_report_names_unknown_heights():
    module, entry, glob, slots = _column()
    crop = glob.add(Crop(name="NoHeight", scientific_name="x"))
    planting = entry.add(Planting(crop_id=crop.id))
    entry.add(Occupancy(slot_id=slots[1].id, planting_id=planting.id, start=_t(5, 1), end=None))
    report = module.column_growth_report(slots[0].spot_id, _t(6, 1))
    assert report.status is ResultStatus.ESTIMATED
    assert any(planting.id in a for a in report.assumptions)
    assert report.value[0].occupied[0].height_m is None
    assert all(lv.blocked_by is None for lv in report.value[0].free)


def test_gable_roof_limits_growth_by_the_roof_height_at_the_slot():
    module, entry, glob, slots = _column()
    # 10 m x 4 m, ridge along x at y = 2 (2.4 m), eaves at y = 0 and y = 4 (1.2 m)
    entry.add(Greenhouse(name="G", floor_plan=((0, 0), (10, 0), (10, 4), (0, 4)), eave_height=1.2, ridge_height=2.4))
    plant = glob.add(Crop(name="P", scientific_name="P", growth_height_m=0.6))  # slot 2 at z 1.5 -> top 2.1
    centre, edge = slots[2], entry.add(Slot(spot_id=slots[0].spot_id, level=2, index=5, x=5.0, y=0.5, z=1.5))
    centre.x, centre.y = 5.0, 2.0
    entry.update(centre)
    ok = module.check_planting(plant.id, centre.id, _t(6, 1))
    assert ok.value.planting_allowed and "growth_roof_gable_assumed" in ok.value.warnings
    assert any("gable" in a for a in ok.assumptions)
    low = module.check_planting(plant.id, edge.id, _t(6, 1))  # roof there: 1.2 + 1.2 * 0.25 = 1.5 < 2.1
    assert not low.value.planting_allowed and "growth_above_roof" in low.value.warnings
    giant = glob.add(Crop(name="Giant", scientific_name="G", growth_height_m=2.5))
    assert "growth_above_ridge" in module.check_planting(giant.id, centre.id, _t(6, 1)).value.warnings


def test_without_a_rectangular_plan_the_ridge_only_limit_stays():
    module, entry, glob, slots = _column()
    entry.add(Greenhouse(name="G", floor_plan=((0, 0), (10, 0), (10, 4)), eave_height=1.2, ridge_height=2.4))  # triangle
    plant = glob.add(Crop(name="P", scientific_name="P", growth_height_m=0.6))
    check = module.check_planting(plant.id, slots[2].id, _t(6, 1))
    assert check.value.planting_allowed
    assert "growth_roof_gable_assumed" not in check.value.warnings
    assert "growth_above_roof" not in check.value.warnings


def test_a_moved_plant_keeps_its_age():
    # The plant was planted on 1 May in another spot; on 1 June it is past its 10-day seedling phase and 1.0 m tall.
    module, entry, glob, slots = _column()
    nursery = entry.add(Slot(spot_id=entry.add(Spot(name="Nursery")).id, level=0, index=0, x=5.0, y=5.0, z=0.5))
    grower = _phased(glob, 0.1, 1.0, days=20.0)  # 0.1 m for 20 days, then 1.0 m for 20 days
    planting = entry.add(Planting(crop_id=grower.id))
    entry.add(Occupancy(slot_id=nursery.id, planting_id=planting.id, start=_t(5, 1)))
    other = glob.add(Crop(name="Flat", scientific_name="F", growth_height_m=0.0))
    entry.add(Occupancy(slot_id=slots[1].id, planting_id=entry.add(Planting(crop_id=other.id)).id, start=_t(5, 1), end=_t(6, 5)))
    as_seedling = module.check_planting(grower.id, slots[0].id, _t(6, 1), planting.id, None, _t(6, 1))  # age from the move
    assert as_seedling.value.planting_allowed
    real_age = module.check_planting(grower.id, slots[0].id, _t(6, 1), planting.id)  # the age of the moved planting
    assert f"growth_space_taken:{slots[1].id}" in real_age.value.warnings and not real_age.value.planting_allowed
    assert any("first planting of the moved plant" in a for a in real_age.assumptions)
    # a plant older than its growth duration: the stay is open-ended (not empty) and its height is unknown, not zero
    short = _phased(glob, 0.1, 1.0, days=10.0)
    old_plant = module.check_planting(short.id, slots[0].id, _t(6, 1), planting.id, None, _t(5, 1))
    assert any("already older than the growth duration" in a for a in old_plant.assumptions)
    assert "growth_height_unknown" in old_plant.value.warnings


def test_year_calendar_uses_local_dates_with_a_time_zone(world):
    module, entry, greenhouse, slot, *_ = world
    cet = timezone(timedelta(hours=1))
    _occupy(entry, slot, datetime(2027, 1, 1, 0, 30, tzinfo=cet).astimezone(UTC), None)  # stored as 31 Dec 23:30 UTC
    assert module.year_calendar(greenhouse.id, 2026, cet).value == ()
    assert module.year_calendar(greenhouse.id, 2027, cet).value[0].occupied_from == date(2027, 1, 1)
    assert module.year_calendar(greenhouse.id, 2026).value[0].occupied_from == date(2026, 12, 31)  # UTC without a zone

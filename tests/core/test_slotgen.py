"""Slot generation: azimuth, positions, count direction, planar column order, unsupported combinations."""

import math

import pytest

from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.model.common import CountDirection, Layout, OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType, SlotSide, Spot
from custom_components.hydroponics_manager.core.slotgen import generate_slots


def tower(n=8, levels=1, offset=0.0, direction=CountDirection.CLOCKWISE, radius=0.2):
    return ContainerType(
        layout=Layout.RING, orientation_model=OrientationModel.RADIAL, count_direction=direction,
        levels=levels, slots_per_level=n, level_spacing=0.25, ring_radius=radius, level_offset=offset,
        first_slot_height=0.3,
    )  # fmt: skip


def wall(sides=1, rows=2, cols=3):
    return ContainerType(
        layout=Layout.GRID, orientation_model=OrientationModel.PLANAR,
        rows=rows, columns=cols, row_spacing=0.3, column_spacing=0.2, sides=sides, first_slot_height=0.1,
    )  # fmt: skip


def circ_diff(a, b):
    return abs((a - b + 180) % 360 - 180)


def bearing(slot, spot, compass):
    """Compass bearing of the slot position seen from the spot centre."""
    return (compass + math.degrees(math.atan2(-(slot.y - spot.y), slot.x - spot.x))) % 360


def by(slots, level=0, index=0, side=None):
    return next(s for s in slots if s.level == level and s.index == index and s.side == side)


@pytest.mark.parametrize("compass", [0.0, 90.0, 200.0, 350.0])
@pytest.mark.parametrize("heading", [0.0, 30.0, 90.0, 270.0])
@pytest.mark.parametrize("direction", list(CountDirection))
@pytest.mark.parametrize("offset", [0.0, 22.5])
def test_tower_bearing_equals_azimuth(compass, heading, direction, offset):
    spot = Spot(x=1.0, y=2.0, z=0.5, heading=heading)
    slots = generate_slots(tower(levels=3, offset=offset, direction=direction), spot, compass)
    assert len(slots) == 24
    d = 1 if direction is CountDirection.CLOCKWISE else -1
    for s in slots:
        expected = (compass + heading + d * (s.index * 45 + s.level * offset)) % 360
        assert circ_diff(s.azimuth, expected) < 1e-9
        assert circ_diff(bearing(s, spot, compass), s.azimuth) < 1e-9
        assert math.hypot(s.x - spot.x, s.y - spot.y) == pytest.approx(0.2)
        assert s.z == pytest.approx(0.5 + 0.3 + s.level * 0.25)
        assert s.spot_id == spot.id
        assert s.light_factor is None


def test_eight_slot_tower_has_45_degree_spacing():
    slots = generate_slots(tower(), Spot(heading=0.0), 0.0)
    assert [round(s.azimuth, 6) for s in slots] == [0, 45, 90, 135, 180, 225, 270, 315]


def test_counterclockwise_reverses_order():
    slots = generate_slots(tower(direction=CountDirection.COUNTERCLOCKWISE), Spot(), 0.0)
    assert [round(s.azimuth, 6) for s in slots][:3] == [0, 315, 270]


def test_slot_zero_points_to_heading_and_heading_90_is_minus_y():
    spot = Spot(x=5.0, y=5.0, heading=90.0)
    s0 = by(generate_slots(tower(), spot, 0.0))
    assert s0.x == pytest.approx(5.0)
    assert s0.y == pytest.approx(5.0 - 0.2)
    assert s0.azimuth == pytest.approx(90.0)


def test_heading_zero_points_to_plus_x():
    s0 = by(generate_slots(tower(), Spot(heading=0.0), 10.0))
    assert (s0.x, s0.y) == (pytest.approx(0.2), pytest.approx(0.0))
    assert s0.azimuth == pytest.approx(10.0)


def test_level_offset_rotates_upper_levels():
    slots = generate_slots(tower(levels=2, offset=22.5), Spot(), 0.0)
    assert by(slots, level=1).azimuth == pytest.approx(22.5)


def test_clockwise_slot_one_is_clockwise_of_slot_zero_seen_from_above():
    slots = generate_slots(tower(), Spot(heading=0.0), 0.0)
    assert by(slots, index=2).y < 0  # 90 deg clockwise from +x points to -y


@pytest.mark.parametrize("compass", [0.0, 45.0, 270.0])
def test_ring_without_orientation_has_no_azimuth(compass):
    c = tower()
    c.orientation_model = OrientationModel.NONE
    slots = generate_slots(c, Spot(), compass)
    assert len(slots) == 8
    assert all(s.azimuth is None for s in slots)
    assert all(math.hypot(s.x, s.y) == pytest.approx(0.2) for s in slots)


def test_single_none_and_planar():
    c = ContainerType(layout=Layout.SINGLE, orientation_model=OrientationModel.NONE, first_slot_height=0.2)
    spot = Spot(x=1, y=2, z=0.1, heading=40)
    (s,) = generate_slots(c, spot, 20.0)
    assert (s.x, s.y, s.z, s.azimuth) == (1, 2, pytest.approx(0.3), None)
    c.orientation_model = OrientationModel.PLANAR
    (s,) = generate_slots(c, spot, 20.0)
    assert s.azimuth == pytest.approx(60.0)


@pytest.mark.parametrize(("heading", "compass", "front"), [(0, 0, 0), (90, 0, 90), (90, 300, 30), (350, 20, 10)])
def test_planar_azimuths_front_and_back(heading, compass, front):
    slots = generate_slots(wall(sides=2), Spot(heading=heading), compass)
    assert len(slots) == 2 * 3 * 2
    for s in slots:
        want = front if s.side is SlotSide.FRONT else (front + 180) % 360
        assert circ_diff(s.azimuth, want) < 1e-9


def test_planar_single_sided_has_front_only():
    slots = generate_slots(wall(sides=1), Spot(), 0.0)
    assert {s.side for s in slots} == {SlotSide.FRONT}
    assert len(slots) == 6


def test_planar_column_order_heading_zero():
    # facing +x, viewer looks toward -x: left is -y, so column 0 is at the -y end
    slots = generate_slots(wall(), Spot(x=2.0, y=1.0, heading=0.0), 0.0)
    ys = [by(slots, 0, c, SlotSide.FRONT).y for c in range(3)]
    assert ys == pytest.approx([0.8, 1.0, 1.2])
    assert all(s.x == pytest.approx(2.0) for s in slots)


def test_planar_column_order_heading_ninety():
    # facing -y, viewer looks toward +y: left is -x, column 0 at the -x end
    slots = generate_slots(wall(), Spot(x=2.0, y=1.0, heading=90.0), 0.0)
    xs = [by(slots, 0, c, SlotSide.FRONT).x for c in range(3)]
    assert xs == pytest.approx([1.8, 2.0, 2.2])
    assert all(s.y == pytest.approx(1.0) for s in slots)


def test_planar_back_side_is_mirrored_in_same_plane():
    slots = generate_slots(wall(sides=2), Spot(heading=0.0), 0.0)
    back = [by(slots, 0, c, SlotSide.BACK).y for c in range(3)]
    assert back == pytest.approx([0.2, 0.0, -0.2])
    assert all(s.x == pytest.approx(0.0) for s in slots)


def test_planar_rows_are_heights():
    slots = generate_slots(wall(), Spot(z=0.5), 0.0)
    assert by(slots, 0, 0, SlotSide.FRONT).z == pytest.approx(0.6)
    assert by(slots, 1, 0, SlotSide.FRONT).z == pytest.approx(0.9)


def test_grid_without_orientation_is_horizontal_table():
    c = ContainerType(
        layout=Layout.GRID, orientation_model=OrientationModel.NONE, rows=2, columns=3,
        row_spacing=0.4, column_spacing=0.2, first_slot_height=0.8,
    )  # fmt: skip
    slots = generate_slots(c, Spot(heading=0.0), 123.0)
    assert all(s.z == pytest.approx(0.8) for s in slots)
    assert all(s.azimuth is None and s.side is None for s in slots)
    assert by(slots, 0, 0).x == pytest.approx(-0.2)  # rows run along the heading (x)
    assert by(slots, 1, 0).x == pytest.approx(0.2)
    assert by(slots, 0, 0).y == pytest.approx(-0.2)  # columns along +y for heading 0


@pytest.mark.parametrize(
    ("layout", "model"),
    [
        (Layout.GRID, OrientationModel.RADIAL),
        (Layout.SINGLE, OrientationModel.RADIAL),
        (Layout.RING, OrientationModel.PLANAR),
    ],
)
def test_unsupported_combination_raises(layout, model):
    c = ContainerType(
        layout=layout, orientation_model=model, rows=1, columns=1, levels=1, slots_per_level=4, ring_radius=0.1,
    )  # fmt: skip
    with pytest.raises(ValidationFailed) as err:
        generate_slots(c, Spot(), 0.0)
    assert err.value.translation_key == "unsupported_layout_combination"


def test_invalid_container_is_rejected_first():
    c = ContainerType(layout=Layout.RING, orientation_model=OrientationModel.RADIAL)
    with pytest.raises(ValidationFailed) as err:
        generate_slots(c, Spot(), 0.0)
    assert err.value.translation_key == "ring_needs_levels_slots"


def test_missing_spacing_raises():
    c = tower(levels=2)
    c.level_spacing = None
    with pytest.raises(ValidationFailed) as err:
        generate_slots(c, Spot(), 0.0)
    assert err.value.translation_key == "missing_geometry_value"


def test_deterministic_apart_from_ids():
    spot = Spot(x=1, y=2, heading=33)
    a = generate_slots(tower(levels=2, offset=10), spot, 77.0)
    b = generate_slots(tower(levels=2, offset=10), spot, 77.0)
    assert len({s.id for s in a} | {s.id for s in b}) == 2 * len(a)
    for s, t in zip(a, b, strict=True):
        s.id = t.id = ""
        assert s == t


def test_refresh_slots_keeps_ids_and_follows_a_corrected_compass_angle():
    """A corrected compass angle (or a moved spot) refreshes the cached geometry; the slot ids stay."""
    from custom_components.hydroponics_manager.core.slotgen import refresh_slots

    spot = Spot(x=1.0, y=2.0, heading=30.0)
    stored = generate_slots(tower(levels=2), spot, 0.0)
    refreshed = refresh_slots(tower(levels=2), spot, 90.0, stored)
    assert [s.id for s in refreshed] == [s.id for s in stored]
    for old, new in zip(stored, refreshed, strict=True):
        assert circ_diff(new.azimuth, old.azimuth + 90.0) < 1e-9
        assert (new.x, new.y, new.z) == pytest.approx((old.x, old.y, old.z))
    moved = refresh_slots(tower(levels=2), Spot(id=spot.id, x=3.0, y=2.0, heading=30.0), 0.0, stored)
    assert [s.x - o.x for s, o in zip(moved, stored, strict=True)] == pytest.approx([2.0] * len(stored))

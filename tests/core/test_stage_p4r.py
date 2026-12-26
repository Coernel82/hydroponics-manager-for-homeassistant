"""Stage P4R (Paket 4 leftovers): compass headings, glazed areas inside a face, light zone colour, preset body shapes."""

import math

import pytest

from custom_components.hydroponics_manager.core.compass import (
    COMPASS_POINTS,
    bearing_of_heading,
    compass_point,
    heading_of_bearing,
)
from custom_components.hydroponics_manager.core.envelope import compute_envelope, face_extents, surface_geometry
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.model.common import BodyShape
from custom_components.hydroponics_manager.core.model.greenhouse import FaceGlazing, GlazedArea, Greenhouse
from custom_components.hydroponics_manager.core.model.lighting import LightZone
from custom_components.hydroponics_manager.core.presets.loader import load_presets
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.slotgen import generate_slots
from custom_components.hydroponics_manager.core.model.common import Layout, OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType, Spot

PLAN = ((0.0, 0.0), (4.1, 0.0), (4.1, 3.1), (0.0, 3.1))


def _house(**changes):
    base = {"name": "GH", "floor_plan": PLAN, "eave_height": 2.0, "ridge_height": 2.6, "compass_angle": 126.0}
    return Greenhouse(**{**base, **changes})


# -- compass -------------------------------------------------------------------------------------------------------


def test_compass_points_cover_the_circle_and_round_to_the_nearest():
    assert COMPASS_POINTS == ("n", "ne", "e", "se", "s", "sw", "w", "nw")
    assert [compass_point(b) for b in (0, 44, 46, 90, 135, 180, 225, 270, 315, 359, 360, -10)] == [
        "n", "ne", "ne", "e", "se", "s", "sw", "w", "nw", "n", "n", "n"
    ]
    assert compass_point(22.5) == "ne" and compass_point(22.4) == "n"


def test_heading_and_bearing_are_inverse_and_follow_the_compass_angle():
    assert bearing_of_heading(126.0, 0.0) == 126.0  # heading 0 = the x axis, whose compass direction is the compass angle
    assert bearing_of_heading(126.0, 100.0) == 226.0
    assert bearing_of_heading(300.0, 100.0) == 40.0
    for compass in (0.0, 126.0, 359.0):
        for bearing in (0.0, 45.0, 225.0, 359.5):
            heading = heading_of_bearing(compass, bearing)
            assert 0.0 <= heading < 360.0
            assert math.isclose(bearing_of_heading(compass, heading), bearing)


def test_the_heading_of_a_compass_direction_gives_that_azimuth_to_a_planar_slot():
    wall = ContainerType(name="W", layout=Layout.GRID, orientation_model=OrientationModel.PLANAR, rows=1, columns=1)
    compass = 126.0
    spot = Spot(name="S", heading=heading_of_bearing(compass, 225.0))  # a wall whose front faces south-west
    (slot,) = generate_slots(wall, spot, compass)
    assert math.isclose(slot.azimuth, 225.0)
    assert compass_point(slot.azimuth) == "sw"


# -- glazed areas inside a face --------------------------------------------------------------------------------------


def test_face_extents_walls_roof_and_gable_ends():
    extents = face_extents(_house())
    # the ridge runs along x (the plan is wider than deep): wall_0 and wall_2 are eaves, wall_1 and wall_3 are gable ends
    assert extents["wall_0"] == (4.1, 2.0)
    assert extents["wall_1"] == (3.1, pytest.approx(2.6))
    assert extents["roof_0"][0] == 4.1
    assert extents["roof_0"][1] == pytest.approx(math.hypot(3.1 / 2, 0.6))
    assert set(extents) == {s.key for s in surface_geometry(_house())[0]}


def test_face_extents_are_empty_without_the_data():
    assert face_extents(_house(eave_height=None)) == {}
    assert face_extents(_house(floor_plan=())) == {}
    assert set(face_extents(_house(ridge_height=None))) == {"wall_0", "wall_1", "wall_2", "wall_3"}


def test_glazed_areas_round_trip_and_default_to_unset():
    area = GlazedArea(x=0.5, y=0.4, width=1.2, height=1.0)
    house = _house(glazing={"wall_0": FaceGlazing(material="float_glass_4", glazed_areas=(area,)), "wall_1": FaceGlazing()})
    restored = from_dict(Greenhouse, to_dict(house))
    assert restored.glazing["wall_0"].glazed_areas == (area,)
    assert restored.glazing["wall_1"].glazed_areas == ()
    # data stored before this stage has no such key: the face stays "not set"
    legacy = to_dict(house)
    del legacy["glazing"]["wall_0"]["glazed_areas"]
    assert from_dict(Greenhouse, legacy).glazing["wall_0"].glazed_areas == ()


@pytest.mark.parametrize(
    "bad",
    [
        GlazedArea(x=-0.1, y=0.0, width=1.0, height=1.0),
        GlazedArea(x=0.0, y=-0.1, width=1.0, height=1.0),
        GlazedArea(x=0.0, y=0.0, width=0.0, height=1.0),
        GlazedArea(x=0.0, y=0.0, width=1.0, height=-1.0),
        GlazedArea(x=0.0, y=0.0, width=math.nan, height=1.0),
        GlazedArea(x=math.inf, y=0.0, width=1.0, height=1.0),
    ],
)
def test_a_glazed_area_must_have_a_positive_size_and_a_non_negative_origin(bad):
    with pytest.raises(ValidationFailed) as error:
        _house(glazing={"wall_0": FaceGlazing(glazed_areas=(bad,))}).validate()
    assert error.value.translation_key == "glazed_area_invalid"


def test_the_envelope_row_carries_the_glazed_areas_and_the_heat_numbers_do_not_change():
    area = GlazedArea(x=0.5, y=0.4, width=1.2, height=1.0)
    plain = {k: FaceGlazing(material="pc_twin_16") for k in ("wall_0", "wall_1", "wall_2", "wall_3", "roof_0", "roof_2")}
    with_areas = {**plain, "wall_0": FaceGlazing(material="pc_twin_16", glazed_areas=(area,))}
    before = compute_envelope(_house(glazing=plain)).value
    after = compute_envelope(_house(glazing=with_areas)).value
    assert before.glazed_area_m2 == after.glazed_area_m2 and before.h_t == after.h_t
    rows = {row.key: row for row in after.surfaces}
    assert rows["wall_0"].glazed_areas == (area,) and rows["wall_1"].glazed_areas == ()


# -- light zone colour -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("colour", [None, "#1a8f3c", "#AABBCC"])
def test_a_light_zone_accepts_no_colour_or_a_hex_colour(colour):
    LightZone(name="Z", colour=colour).validate()


@pytest.mark.parametrize("colour", ["red", "#12345", "#1234567", "1a8f3c", "#ggg000", ""])
def test_a_light_zone_refuses_a_colour_that_is_not_hex(colour):
    with pytest.raises(ValidationFailed) as error:
        LightZone(name="Z", colour=colour).validate()
    assert error.value.translation_key == "colour_invalid"


def test_a_stored_light_zone_without_a_colour_loads():
    stored = to_dict(LightZone(name="Z"))
    del stored["colour"]
    assert from_dict(LightZone, stored).colour is None


# -- body shape of the shipped templates ---------------------------------------------------------------------------------


def test_the_shipped_templates_carry_a_labelled_developer_default_shape_and_no_sizes():
    types = {t.id: t for t in load_presets()["container_types"]}
    expected = {"preset:tower": BodyShape.CYLINDER, "preset:wall": BodyShape.BOX, "preset:bucket": BodyShape.BOX}
    for key, shape in expected.items():
        assert types[key].body_shape is shape and types[key].body_shape_origin == "developer_default", key
    for template in types.values():  # no invented sizes
        assert (template.body_diameter, template.body_length, template.body_width, template.body_height) == (None,) * 4
    assert types["preset:propagation_tray"].body_shape_origin is None  # not named in the brief: unchanged

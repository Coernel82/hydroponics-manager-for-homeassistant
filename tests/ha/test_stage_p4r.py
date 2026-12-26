"""Stage P4R (Paket 4 leftovers): spot update and compass heading, light zone colour and update, glazed areas inside a face,
the labelled body shape of the shipped templates, and the inventory fields the panel's floor plan reads.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The greenhouse fixture has a compass angle
of 90 (the x axis points east) and a floor plan of 6 x 3 m; its ridge runs along x, so ``wall_0`` is an eave wall.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]


async def _bucket(greenhouse: MockConfigEntry, call_service: Call, name: str = "Eimer 1", **extra: Any) -> dict[str, Any]:
    """A spot of a single planar container (one slot whose azimuth is compass angle + heading)."""
    types = (await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True))["container_types"]
    if not any(row["name"] == "Eimer" for row in types):
        await call_service("create_container_type", {"name": "Eimer", "layout": "single", "orientation_model": "planar"})
    return await call_service(
        "create_spot", {"entry_id": greenhouse.entry_id, "name": name, "container_type": "Eimer", **extra}, response=True
    )


async def _slot(greenhouse: MockConfigEntry, call_service: Call, spot: str) -> dict[str, Any]:
    slots = (await call_service("list_slots", {"entry_id": greenhouse.entry_id, "spot": spot}, response=True))["slots"]
    assert len(slots) == 1
    return slots[0]


# -- compass direction instead of a plan angle ---------------------------------------------------------------------


async def test_create_spot_takes_a_compass_direction(greenhouse: MockConfigEntry, call_service: Call) -> None:
    south = await _bucket(greenhouse, call_service, "Sued", compass_direction=180.0)
    assert (await _slot(greenhouse, call_service, south["spot_id"]))["azimuth"] == pytest.approx(180.0)
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    row = next(s for s in inventory["spots"] if s["name"] == "Sued")
    assert row["heading"] == pytest.approx(90.0)  # compass 90 + heading 90 = 180: stored as a plan angle, as before
    plain = await _bucket(greenhouse, call_service, "Plan", heading=30.0)
    assert (await _slot(greenhouse, call_service, plain["spot_id"]))["azimuth"] == pytest.approx(120.0)
    default = await _bucket(greenhouse, call_service, "Ohne")
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert next(s for s in inventory["spots"] if s["name"] == "Ohne")["heading"] == 0.0
    assert default["slot_count"] == 1


async def test_inventory_has_the_floor_plan_and_the_slot_azimuth(greenhouse: MockConfigEntry, call_service: Call) -> None:
    await _bucket(greenhouse, call_service, "Ost", compass_direction=90.0)
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert inventory["greenhouse"]["floor_plan"] == [[0.0, 0.0], [6.0, 0.0], [6.0, 3.0], [0.0, 3.0]]
    assert inventory["greenhouse"]["compass_angle"] == 90.0
    assert [s["azimuth"] for s in inventory["slots"]] == [pytest.approx(90.0)]


# -- update_spot -----------------------------------------------------------------------------------------------------


async def test_update_spot_moves_turns_and_renames_keeping_the_slot_ids(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    created = await _bucket(greenhouse, call_service, "Eimer 1", x=1.0, y=1.0)
    before = await _slot(greenhouse, call_service, created["spot_id"])
    result = await call_service(
        "update_spot", {"entry_id": entry_id, "spot": "Eimer 1", "x": 2.5, "y": 0.5, "z": 0.2, "compass_direction": 0.0}, response=True
    )
    assert result["spot_id"] == created["spot_id"] and result["slots_updated"] == 1
    assert (result["x"], result["y"], result["z"]) == (2.5, 0.5, 0.2)
    assert result["heading"] == pytest.approx(270.0)  # north with the x axis pointing east
    after = await _slot(greenhouse, call_service, created["spot_id"])
    assert after["id"] == before["id"]  # plantings refer to the slot id
    assert (after["x"], after["y"]) == (2.5, 0.5) and after["z"] == pytest.approx(0.2) and after["azimuth"] == pytest.approx(0.0)
    # a plan angle works as well, and omitted values stay
    result = await call_service("update_spot", {"entry_id": entry_id, "spot": created["spot_id"], "heading": 90.0}, response=True)
    assert (result["x"], result["heading"]) == (2.5, 90.0)
    assert (await _slot(greenhouse, call_service, created["spot_id"]))["azimuth"] == pytest.approx(180.0)
    # rename only: no slot is touched
    result = await call_service("update_spot", {"entry_id": entry_id, "spot": "Eimer 1", "name": "Eimer A"}, response=True)
    assert result["name"] == "Eimer A" and result["slots_updated"] == 0
    inventory = await call_service("list_inventory", {"entry_id": entry_id}, response=True)
    assert [s["name"] for s in inventory["spots"]] == ["Eimer A"]


async def test_update_spot_refusals(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    await _bucket(greenhouse, call_service, "Eimer 1")
    await _bucket(greenhouse, call_service, "Eimer 2")
    with pytest.raises(ServiceValidationError) as error:
        await call_service("update_spot", {"entry_id": entry_id, "spot": "Eimer 1"})
    assert error.value.translation_key == "spot_update_empty"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("update_spot", {"entry_id": entry_id, "spot": "Eimer 1", "name": "eimer 2"})
    assert error.value.translation_key == "name_taken"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("update_spot", {"entry_id": entry_id, "spot": "Gibt es nicht", "x": 1.0})
    assert error.value.translation_key == "not_found"
    await call_service("archive_record", {"entry_id": entry_id, "kind": "spot", "record": "Eimer 2"})
    with pytest.raises(ServiceValidationError) as error:
        await call_service("update_spot", {"entry_id": entry_id, "spot": "Eimer 2", "x": 1.0})
    assert error.value.translation_key == "archived"
    inventory = await call_service("list_inventory", {"entry_id": entry_id}, response=True)
    assert [(s["name"], s["x"]) for s in inventory["spots"]] == [("Eimer 1", 0.0)]  # nothing changed by the refusals


# -- light zones -----------------------------------------------------------------------------------------------------


async def test_light_zone_colour_and_update(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_light_zone", {"entry_id": entry_id, "name": "Zone", "colour": "rot"})
    assert error.value.translation_key == "colour_invalid"
    await call_service("create_light_zone", {"entry_id": entry_id, "name": "Zone", "colour": "#1A8F3C", "dark_phase_hours": 8})
    zones = (await call_service("list_inventory", {"entry_id": entry_id}, response=True))["light_zones"]
    assert zones[0]["colour"] == "#1a8f3c" and zones[0]["dark_phase_hours"] == 8
    result = await call_service(
        "update_light_zone", {"entry_id": entry_id, "light_zone": "Zone", "dli_target_mol_m2_d": 14, "colour": "#0044cc"}, response=True
    )
    assert result["colour"] == "#0044cc" and result["dli_target_mol_m2_d"] == 14 and result["dark_phase_hours"] == 8  # kept
    result = await call_service(
        "update_light_zone", {"entry_id": entry_id, "light_zone": "Zone", "clear": ["colour", "dark_phase_hours"]}, response=True
    )
    assert result["colour"] is None and result["dark_phase_hours"] is None and result["dli_target_mol_m2_d"] == 14
    for data, key in (
        ({}, "light_zone_update_empty"),
        ({"colour": "#123456", "clear": ["colour"]}, "value_set_and_cleared"),
        ({"colour": "nope"}, "colour_invalid"),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await call_service("update_light_zone", {"entry_id": entry_id, "light_zone": "Zone", **data})
        assert error.value.translation_key == key
    await call_service("archive_record", {"entry_id": entry_id, "kind": "light_zone", "record": "Zone"})
    with pytest.raises(ServiceValidationError) as error:
        await call_service("update_light_zone", {"entry_id": entry_id, "light_zone": "Zone", "colour": "#123456"})
    assert error.value.translation_key == "archived"


# -- glazed areas inside a face ------------------------------------------------------------------------------------------


async def test_glazed_areas_of_a_face(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    area = {"x": 0.5, "y": 0.4, "width": 1.2, "height": 1.0}
    # without heights the size of a face is not known: a rectangle cannot be checked and is refused
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_greenhouse_envelope", {"entry_id": entry_id, "surfaces": [{"surface": "wall_0", "glazed_areas": [area]}]})
    assert error.value.translation_key in ("glazed_area_face_unknown", "surface_unknown")
    await call_service("set_greenhouse_heights", {"entry_id": entry_id, "eave_height_m": 2.0, "ridge_height_m": 2.6})
    env = await call_service(
        "set_greenhouse_envelope",
        {"entry_id": entry_id, "surfaces": [{"surface": "wall_0", "material": "float_glass_4", "glazed_areas": [area]}]},
        response=True,
    )
    rows = {row["key"]: row for row in env["value"]["surfaces"]}
    assert rows["wall_0"]["glazed_areas"] == [area] and rows["wall_2"]["glazed_areas"] == []
    scene = await call_service("greenhouse_scene", {"entry_id": entry_id}, response=True)
    faces = {face["key"]: face for face in scene["value"]["greenhouse"]["surfaces"]}
    assert faces["wall_0"]["glazed_areas"] == [area] and faces["wall_1"]["glazed_areas"] == []
    # the rectangle must lie inside the face (wall_0 is 6 m wide and 2 m high), and its size must be positive
    for bad, key in (
        ({**area, "x": 5.5}, "glazed_area_outside_face"),
        ({**area, "y": 1.5}, "glazed_area_outside_face"),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await call_service("set_greenhouse_envelope", {"entry_id": entry_id, "surfaces": [{"surface": "wall_0", "glazed_areas": [bad]}]})
        assert error.value.translation_key == key
    with pytest.raises(ServiceValidationError) as error:
        await call_service(
            "set_greenhouse_envelope",
            {"entry_id": entry_id, "surfaces": [{"surface": "wall_0", "glazed_areas": [area], "clear": ["glazed_areas"]}]},
        )
    assert error.value.translation_key == "value_set_and_cleared"
    # a gable end counts up to the ridge: 2.6 m is fine on wall_1, not on the eave wall
    await call_service("set_greenhouse_envelope", {"entry_id": entry_id, "surfaces": [{"surface": "wall_1", "glazed_areas": [{**area, "y": 1.5, "height": 1.1}]}]})
    # material and the other values of the face stay when only the rectangles change; clearing restores "not set"
    env = await call_service(
        "set_greenhouse_envelope", {"entry_id": entry_id, "surfaces": [{"surface": "wall_0", "clear": ["glazed_areas"]}]}, response=True
    )
    rows = {row["key"]: row for row in env["value"]["surfaces"]}
    assert rows["wall_0"]["glazed_areas"] == [] and rows["wall_0"]["material"] == "float_glass_4"
    assert len(rows["wall_1"]["glazed_areas"]) == 1


# -- body shape of the shipped templates --------------------------------------------------------------------------------


async def test_template_body_shape_is_a_labelled_developer_default(greenhouse: MockConfigEntry, call_service: Call) -> None:
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    types = {row["id"]: row for row in inventory["container_types"]}
    assert (types["preset:tower"]["body"]["body_shape"], types["preset:tower"]["body_shape_origin"]) == ("cylinder", "developer_default")
    for key in ("preset:wall", "preset:bucket"):
        assert (types[key]["body"]["body_shape"], types[key]["body_shape_origin"]) == ("box", "developer_default"), key
        assert [types[key]["body"][f] for f in ("body_length_m", "body_width_m", "body_height_m", "body_diameter_m")] == [None] * 4
    assert types["preset:propagation_tray"]["body_shape_origin"] is None
    # completing the wall keeps the labelled default; stating a shape by hand removes the label
    done = await call_service(
        "create_container_type", {"name": "Wand", "preset": "wall", "layout": "grid", "orientation_model": "planar", "rows": 2, "columns": 2,
                                  "row_spacing": 0.3, "column_spacing": 0.3}, response=True,
    )
    assert done["completed_preset"] is True
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    wall = next(row for row in inventory["container_types"] if row["id"] == "preset:wall")
    assert wall["body"]["body_shape"] == "box" and wall["body_shape_origin"] == "developer_default"
    await call_service("set_container_body", {"container_type": "preset:wall", "body_shape": "box", "body_height_m": 1.5})
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    wall = next(row for row in inventory["container_types"] if row["id"] == "preset:wall")
    assert wall["body_shape_origin"] is None and wall["body"]["body_height_m"] == 1.5

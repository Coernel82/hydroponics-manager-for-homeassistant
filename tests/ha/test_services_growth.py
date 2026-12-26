"""Service actions around growth space and the crop library: conflicts, varieties, groups, phases, heights.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI or the live instance.
The tower of the ``tower_type_id`` fixture has 3 levels 0.3 m apart on a spot at z=0: the slot heights are 0.0, 0.3, 0.6.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
import voluptuous as vol
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.const import DOMAIN
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr

type Call = Callable[..., Awaitable[Any]]

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-02T00:00:00+00:00"


async def _tower(greenhouse: MockConfigEntry, call_service: Call, type_id: str) -> dict[tuple[int, int], str]:
    """Create the spot "Tower 1" from the container type and return its slot ids by (level, index)."""
    await call_service(
        "create_spot",
        {"entry_id": greenhouse.entry_id, "name": "Tower 1", "container_type": type_id, "x": 1.0, "y": 2.0},
        response=True,
    )
    listed = await call_service("list_slots", {"entry_id": greenhouse.entry_id, "spot": "Tower 1"}, response=True)
    return {(slot["level"], slot["index"]): slot["id"] for slot in listed["slots"]}


async def _crop(call_service: Call, name: str, height: float | None = None) -> str:
    data: dict[str, Any] = {"name": name, "scientific_name": f"{name} sp."}
    if height is not None:
        data["growth_height_m"] = height
    return (await call_service("create_crop", data, response=True))["crop_id"]


async def _library_crop(call_service: Call, name: str) -> tuple[str | None, dict[str, Any]]:
    """Return ``(group, crop entry)`` of the crop with the given name from ``list_library``."""
    library = await call_service("list_library", {}, response=True)
    for group in library["groups"]:
        for crop in group["crops"]:
            if crop["name"] == name:
                return group["group"], crop
    raise AssertionError(f"crop {name} not in the library")


async def test_plant_refuses_growth_space_conflict(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """A 0.5 m crop at level 0 reaches the slot at 0.3 m: planting is refused while that slot is occupied."""
    slots = await _tower(greenhouse, call_service, tower_type_id)
    await _crop(call_service, "Small")
    await _crop(call_service, "Tall", 0.5)
    await call_service(
        "plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Small", "slot_id": slots[(1, 0)], "start": T0}, response=True
    )

    with pytest.raises(ServiceValidationError) as error:
        await call_service(
            "plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Tall", "slot_id": slots[(0, 0)], "start": T0}, response=True
        )
    assert error.value.translation_key == "growth_space_conflict"

    listed = await call_service("list_slots", {"entry_id": greenhouse.entry_id, "spot": "Tower 1"}, response=True)
    occupied = {s["id"]: s["planting_id"] for s in listed["slots"] if s["planting_id"]}
    assert list(occupied) == [slots[(1, 0)]]  # the refused planting left no trace

    # Another column is not affected.
    other = await call_service(
        "plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Tall", "slot_id": slots[(0, 1)], "start": T0}, response=True
    )
    assert other["slot_id"] == slots[(0, 1)]


async def test_move_planting_refuses_growth_space_conflict(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """Moving a tall planting below an occupied slot of another column is refused and changes nothing."""
    slots = await _tower(greenhouse, call_service, tower_type_id)
    await _crop(call_service, "Small")
    await _crop(call_service, "Tall", 0.5)
    await call_service(
        "plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Small", "slot_id": slots[(1, 0)], "start": T0}, response=True
    )
    tall = await call_service(
        "plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Tall", "slot_id": slots[(0, 1)], "start": T0}, response=True
    )

    with pytest.raises(ServiceValidationError) as error:
        await call_service(
            "move_planting",
            {
                "entry_id": greenhouse.entry_id,
                "planting_id": tall["planting_id"],
                "to_slot_id": slots[(0, 0)],
                "at": T1,
            },
        )
    assert error.value.translation_key == "growth_space_conflict"

    listed = await call_service("list_slots", {"entry_id": greenhouse.entry_id, "spot": "Tower 1"}, response=True)
    occupied = {s["id"]: s["planting_id"] for s in listed["slots"] if s["planting_id"]}
    assert occupied[slots[(0, 1)]] == tall["planting_id"]
    assert slots[(0, 0)] not in occupied


async def test_variety_height_drives_check_free_slots_preview_and_plant(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """The crop alone has no height (nothing to refuse); the tall variety makes the same slot a conflict."""
    slots = await _tower(greenhouse, call_service, tower_type_id)
    await _crop(call_service, "Small")
    await _crop(call_service, "Climber")
    created = await call_service(
        "create_variety", {"crop": "Climber", "name": "Tall one", "growth_height_m": 0.5}, response=True
    )
    assert created["variety_id"]
    await call_service(
        "plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Small", "slot_id": slots[(1, 0)], "start": T0}, response=True
    )
    base = {"entry_id": greenhouse.entry_id, "crop": "Climber", "slot_id": slots[(0, 0)], "start": T0, "start_event": "transplanting"}

    plain = await call_service("check_planting", base, response=True)
    assert plain["value"]["planting_allowed"] is True
    assert "growth_height_unknown" in plain["value"]["warnings"]

    tall = await call_service("check_planting", {**base, "variety": "Tall one"}, response=True)
    assert tall["value"]["planting_allowed"] is False
    assert f"growth_space_taken:{slots[(1, 0)]}" in tall["value"]["warnings"]

    preview = await call_service("growth_preview", {**base, "variety": "Tall one"}, response=True)
    assert f"growth_space_taken:{slots[(1, 0)]}" in preview["value"]["conflicts"]
    assert preview["value"]["rows"][0]["height_m"] == pytest.approx(0.5)
    assert preview["value"]["rows"][0]["high_z"] == pytest.approx(0.5)

    free = await call_service(
        "free_slots",
        {"entry_id": greenhouse.entry_id, "crop": "Climber", "start": T0, "variety": "Tall one"},
        response=True,
    )
    assert slots[(0, 0)] not in free["value"]  # its growth space is taken
    assert slots[(1, 0)] not in free["value"]  # occupied
    assert slots[(0, 1)] in free["value"]  # another column

    with pytest.raises(ServiceValidationError) as error:
        await call_service("plant", {**base, "variety": "Tall one"}, response=True)
    assert error.value.translation_key == "growth_space_conflict"

    # Without the variety the plant service accepts the slot (the height is unknown, which is only a note).
    planted = await call_service("plant", base, response=True)
    assert planted["slot_id"] == slots[(0, 0)]


async def test_variety_create_duplicate_set_growth_and_library(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Varieties appear under their crop in the library; set_variety_growth replaces the height, the phases only when given."""
    await _crop(call_service, "Climber")
    await call_service("create_variety", {"crop": "Climber", "name": "Bush", "growth_habit": "determinate"}, response=True)
    with pytest.raises(ServiceValidationError):
        await call_service("create_variety", {"crop": "Climber", "name": "bush"}, response=True)

    _, crop = await _library_crop(call_service, "Climber")
    variety = next(v for v in crop["varieties"] if v["name"] == "Bush")
    assert variety["growth_habit"] == "determinate"
    assert variety["growth_height_m"] is None  # unknown stays unknown
    assert variety["has_phase_heights"] is False

    await call_service("set_variety_growth", {"crop": "Climber", "variety": "Bush", "growth_height_m": 0.8})
    _, crop = await _library_crop(call_service, "Climber")
    variety = next(v for v in crop["varieties"] if v["name"] == "Bush")
    assert variety["growth_height_m"] == pytest.approx(0.8)
    assert variety["growth_habit"] == "determinate"  # kept when not given

    await call_service(
        "set_variety_growth",
        {
            "crop": "Climber",
            "variety": "Bush",
            "phases": [
                {"name": "Seedling", "duration_days": 10, "growth_height_m": 0.1},
                {"name": "Fruiting", "growth_height_m": 0.8},
            ],
        },
    )
    _, crop = await _library_crop(call_service, "Climber")
    variety = next(v for v in crop["varieties"] if v["name"] == "Bush")
    assert variety["has_phase_heights"] is True
    assert variety["growth_height_m"] is None  # replaced: no height given this time
    assert [p["name"] for p in variety["phases"]] == ["Seedling", "Fruiting"]
    # stage D1: every phase carries its stable key (developer decision 8)
    assert variety["phases"][0] == {"name": "Seedling", "key": "seedling", "duration_days": 10, "growth_height_m": 0.1}

    # The library form sends only the height: the phases stay (an explicit empty list clears them).
    await call_service("set_variety_growth", {"crop": "Climber", "variety": "Bush", "growth_height_m": 0.5})
    _, crop = await _library_crop(call_service, "Climber")
    variety = next(v for v in crop["varieties"] if v["name"] == "Bush")
    assert [p["name"] for p in variety["phases"]] == ["Seedling", "Fruiting"]
    assert variety["growth_height_m"] == pytest.approx(0.5)
    await call_service("set_variety_growth", {"crop": "Climber", "variety": "Bush", "phases": []})
    _, crop = await _library_crop(call_service, "Climber")
    variety = next(v for v in crop["varieties"] if v["name"] == "Bush")
    assert variety["phases"] == []
    assert variety["has_phase_heights"] is False


async def test_set_crop_group_moves_the_crop_in_the_library(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """A new crop has no group (listed under null); set_crop_group files it under its group."""
    await _crop(call_service, "Tomato2")
    group, _ = await _library_crop(call_service, "Tomato2")
    assert group is None

    await call_service("set_crop_group", {"crop": "Tomato2", "group": "vegetable"})
    group, _ = await _library_crop(call_service, "Tomato2")
    assert group == "vegetable"

    with pytest.raises(vol.Invalid):
        await call_service("set_crop_group", {"crop": "Tomato2", "group": "stone"})


async def test_move_planting_checks_the_plant_with_its_real_age(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """A plant past its flat seedling phase is checked with its real height when moved, not as a new seedling."""
    slots = await _tower(greenhouse, call_service, tower_type_id)
    await _crop(call_service, "Small")
    await _crop(call_service, "Grower")
    await call_service(
        "set_crop_phases",
        {
            "crop": "Grower",
            "phases": [
                {"name": "Seedling", "duration_days": 10, "growth_height_m": 0.0},
                {"name": "Vine", "duration_days": 50, "growth_height_m": 0.5},
            ],
        },
    )
    small = await call_service(
        "plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Small", "slot_id": slots[(1, 0)], "start": T0}, response=True
    )
    # the neighbour above leaves on 25 January, before a "new seedling" would have grown
    await call_service(
        "end_planting", {"entry_id": greenhouse.entry_id, "planting_id": small["planting_id"], "at": "2026-01-25T00:00:00+00:00"}
    )
    grower = await call_service(
        "plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Grower", "slot_id": slots[(0, 1)], "start": T0}, response=True
    )
    with pytest.raises(ServiceValidationError) as error:  # 20 days old: 0.5 m, reaches the occupied slot at 0.3 m
        await call_service(
            "move_planting",
            {
                "entry_id": greenhouse.entry_id,
                "planting_id": grower["planting_id"],
                "to_slot_id": slots[(0, 0)],
                "at": "2026-01-21T00:00:00+00:00",
            },
        )
    assert error.value.translation_key == "growth_space_conflict"


async def test_set_crop_phases_and_growth_height(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Phases replace the whole list; omitting the height clears it again (unknown, never 0)."""
    await _crop(call_service, "Climber", 0.4)
    _, crop = await _library_crop(call_service, "Climber")
    assert crop["growth_height_m"] == pytest.approx(0.4)
    assert crop["has_phase_heights"] is False

    await call_service("set_crop_growth_height", {"crop": "Climber", "growth_height_m": 0.6})
    _, crop = await _library_crop(call_service, "Climber")
    assert crop["growth_height_m"] == pytest.approx(0.6)

    await call_service("set_crop_growth_height", {"crop": "Climber"})
    _, crop = await _library_crop(call_service, "Climber")
    assert crop["growth_height_m"] is None

    await call_service(
        "set_crop_phases",
        {
            "crop": "Climber",
            "phases": [
                {"name": "Seedling", "duration_days": 14, "growth_height_m": 0.2},
                {"name": "Fruiting", "duration_days": 60, "growth_height_m": 1.4},
            ],
        },
    )
    _, crop = await _library_crop(call_service, "Climber")
    assert crop["has_phase_heights"] is True

    await call_service("set_crop_phases", {"crop": "Climber", "phases": [{"name": "Only", "duration_days": 5}]})
    _, crop = await _library_crop(call_service, "Climber")
    assert crop["has_phase_heights"] is False  # the list was replaced; this phase has no height


async def test_set_demo_mode_status_on_off_on(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Stage W3-C2: the demo is a separate world. On shows it (real data untouched), off shows the real data again, on
    again builds a fresh demo; the state is kept in the entry data."""
    entry_id = greenhouse.entry_id
    status = await call_service("set_demo_mode", {"entry_id": entry_id}, response=True)
    assert (status["exists"], status["active"], status["created"]) == (False, False, False)
    real = await call_service("list_inventory", {"entry_id": entry_id}, response=True)

    on = await call_service("set_demo_mode", {"entry_id": entry_id, "enabled": True}, response=True)
    assert on["created"] is True and on["active"] is True and on["record_count"] > 0
    assert greenhouse.data.get("demo_mode") is True
    inventory = await call_service("list_inventory", {"entry_id": entry_id}, response=True)
    assert inventory["demo"]["active"] is True and inventory["greenhouse"]["name"] == "Demo greenhouse"
    assert {"Tower 1", "Wall", "Bucket 1"} <= {s["name"] for s in inventory["spots"]}
    library = await call_service("list_library", {}, response=True)
    assert not any(c["name"].startswith("Demo ") for g in library["groups"] for c in g["crops"])  # registry crops only
    heat = await call_service("list_heat_system", {"entry_id": on["heat_entry_id"]}, response=True)
    assert heat["heat_consumers"]
    tower = next(s for s in inventory["spots"] if s["name"] == "Tower 1")["id"]
    assert dr.async_get(hass).async_get_device_by_identifier((DOMAIN, tower), entry_id) is None  # the demo has no devices
    await call_service("create_spot", {"entry_id": entry_id, "name": "Tried", "container_type": "bucket"})

    off = await call_service("set_demo_mode", {"entry_id": entry_id, "enabled": False}, response=True)
    assert off["active"] is False and greenhouse.data.get("demo_mode") is False
    after = await call_service("list_inventory", {"entry_id": entry_id}, response=True)
    assert after["spots"] == real["spots"] and after["greenhouse"] == real["greenhouse"]

    again = await call_service("set_demo_mode", {"entry_id": entry_id, "enabled": True}, response=True)
    assert again["created"] is True
    fresh = await call_service("list_inventory", {"entry_id": entry_id}, response=True)
    assert "Tried" not in {s["name"] for s in fresh["spots"]}  # a fresh demo every time it is switched on
    await call_service("set_demo_mode", {"entry_id": entry_id, "enabled": False}, response=True)


async def test_assign_grow_light_to_spot_zone_and_greenhouse(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """A light is reassigned between a spot, a light zone and the greenhouse; it belongs to one place only."""
    entry_id = greenhouse.entry_id
    spot = await call_service(
        "create_spot", {"entry_id": entry_id, "name": "Tower 1", "container_type": tower_type_id}, response=True
    )
    zone = await call_service("create_light_zone", {"entry_id": entry_id, "name": "Zone A"}, response=True)
    light = await call_service(
        "create_grow_light",
        {"entry_id": entry_id, "name": "Lamp 1", "entity_id": "light.test_lamp", "power_w": 50},
        response=True,
    )
    assert light["grow_light_id"]

    to_spot = await call_service(
        "assign_grow_light", {"entry_id": entry_id, "grow_light": "Lamp 1", "spot": "Tower 1"}, response=True
    )
    assert to_spot["grow_light_id"] == light["grow_light_id"]
    assert to_spot["assignment_kind"] == "spot"
    assert to_spot["assignment_id"] == spot["spot_id"]

    to_zone = await call_service(
        "assign_grow_light", {"entry_id": entry_id, "grow_light": "Lamp 1", "light_zone": "Zone A"}, response=True
    )
    assert to_zone["assignment_kind"] == "light_zone"
    assert to_zone["assignment_id"] == zone["light_zone_id"]

    to_greenhouse = await call_service("assign_grow_light", {"entry_id": entry_id, "grow_light": "Lamp 1"}, response=True)
    assert to_greenhouse["assignment_kind"] == "greenhouse"
    assert to_greenhouse["assignment_id"] == greenhouse.runtime_data.greenhouse_id

    again = await call_service(
        "assign_grow_light", {"entry_id": entry_id, "grow_light": "Lamp 1", "light_zone": "Zone A"}, response=True
    )
    assert again["assignment_kind"] == "light_zone"

    with pytest.raises(vol.Invalid):  # spot and light_zone are exclusive
        await call_service(
            "assign_grow_light",
            {"entry_id": entry_id, "grow_light": "Lamp 1", "spot": "Tower 1", "light_zone": "Zone A"},
            response=True,
        )


async def test_set_greenhouse_heights(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Heights are stored; a ridge below the eave is refused with a service error and nothing changes."""

    def stored() -> Greenhouse:
        repo = greenhouse.runtime_data.repository
        return next(g for g in repo.list(Greenhouse) if isinstance(g, Greenhouse))

    assert stored().eave_height is None
    assert stored().ridge_height is None

    await call_service(
        "set_greenhouse_heights", {"entry_id": greenhouse.entry_id, "eave_height_m": 2.0, "ridge_height_m": 3.0}
    )
    assert stored().eave_height == pytest.approx(2.0)
    assert stored().ridge_height == pytest.approx(3.0)

    await call_service("set_greenhouse_heights", {"entry_id": greenhouse.entry_id, "ridge_height_m": 3.5})
    assert stored().eave_height == pytest.approx(2.0)  # kept when not given
    assert stored().ridge_height == pytest.approx(3.5)

    with pytest.raises(ServiceValidationError):
        await call_service("set_greenhouse_heights", {"entry_id": greenhouse.entry_id, "ridge_height_m": 1.0})
    assert stored().ridge_height == pytest.approx(3.5)

    with pytest.raises(vol.Invalid):  # the schema rejects 0
        await call_service("set_greenhouse_heights", {"entry_id": greenhouse.entry_id, "eave_height_m": 0})

"""Service actions: spots and slots, plantings (overlap, move, end), listing and error mapping."""

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.const import DOMAIN
from custom_components.hydroponics_manager.ha.notifier import MESSAGE_KEYS
from custom_components.hydroponics_manager.ha.services import ALL_ERROR_KEYS
from homeassistant.exceptions import ServiceValidationError
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

TRANSLATIONS = Path(__file__).parents[2] / "custom_components" / DOMAIN / "translations"

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-02T00:00:00+00:00"
T2 = "2026-01-03T00:00:00+00:00"

type Call = Callable[..., Awaitable[Any]]


async def _create_tower_spot(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str, name: str = "Tower 1"
) -> dict[str, Any]:
    return await call_service(
        "create_spot",
        {"entry_id": greenhouse.entry_id, "name": name, "container_type": tower_type_id, "x": 1.0, "y": 2.0},
        response=True,
    )


async def test_create_spot_with_tower_creates_slots(
    hass: HomeAssistant,
    greenhouse: MockConfigEntry,
    call_service: Call,
    tower_type_id: str,
    sensor_state: Callable[[MockConfigEntry, str], str],
) -> None:
    """A tower with 3 levels of 8 slots gives 24 slots, a device below the entry and an updated sensor."""
    spot = await _create_tower_spot(greenhouse, call_service, tower_type_id)
    assert spot["slot_count"] == 8 * 3

    listed = await call_service("list_slots", {"entry_id": greenhouse.entry_id, "spot": "Tower 1"}, response=True)
    slots = listed["slots"]
    assert len(slots) == 24
    first = next(slot for slot in slots if slot["level"] == 0 and slot["index"] == 0)
    # radial model: azimuth = greenhouse compass angle (90) + plan angle of the slot (0 for index 0)
    assert first["azimuth"] == pytest.approx(90.0)
    assert first["z"] == pytest.approx(0.0)
    assert next(slot for slot in slots if slot["level"] == 2)["z"] == pytest.approx(0.6)

    registry = dr.async_get(hass)
    entry_device = registry.async_get_device(identifiers={(DOMAIN, greenhouse.entry_id)})
    spot_device = registry.async_get_device(identifiers={(DOMAIN, spot["spot_id"])})
    assert spot_device is not None
    assert spot_device.name == "Tower 1"
    assert spot_device.via_device_id == entry_device.id

    assert sensor_state(greenhouse, "slots") == "24"


async def test_create_spot_with_bare_preset_is_a_translated_error(
    greenhouse: MockConfigEntry, call_service: Call
) -> None:
    """The shipped tower preset has no geometry, so no slots can be generated and nothing is stored."""
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_spot", {"entry_id": greenhouse.entry_id, "name": "Bad", "container_type": "tower"})
    assert error.value.translation_domain == DOMAIN
    assert error.value.translation_key == "preset_incomplete"  # names the template instead of the missing count
    assert error.value.translation_placeholders == {"preset": "Tower"}

    listed = await call_service("list_slots", {"entry_id": greenhouse.entry_id}, response=True)
    assert listed["slots"] == []


async def test_own_container_type_wins_over_a_preset_of_the_same_name(
    greenhouse: MockConfigEntry, call_service: Call
) -> None:
    """An own type named like a preset ('Tower', 'tower') is found by name; the bare preset never shadows it."""
    own = {"layout": "ring", "orientation_model": "radial", "levels": 2, "slots_per_level": 3, "ring_radius": 0.2, "level_spacing": 0.3}
    await call_service("create_container_type", {"name": "Tower", **own}, response=True)
    for reference in ("Tower", "tower"):
        spot = await call_service(
            "create_spot", {"entry_id": greenhouse.entry_id, "name": f"Spot {reference}", "container_type": reference}, response=True
        )
        assert spot["slot_count"] == 6
    await call_service("create_container_type", {"name": "TOWER", **own}, response=True)
    with pytest.raises(ServiceValidationError) as error:  # two own types named alike are ambiguous
        await call_service("create_spot", {"entry_id": greenhouse.entry_id, "name": "X", "container_type": "tower"})
    assert error.value.translation_key == "ambiguous_reference"
    bucket = await call_service("create_spot", {"entry_id": greenhouse.entry_id, "name": "B", "container_type": "bucket"}, response=True)
    assert bucket["slot_count"] == 1


async def test_unknown_container_type_is_not_found(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """An unknown container type maps to the translated not_found error with placeholders."""
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_spot", {"entry_id": greenhouse.entry_id, "name": "X", "container_type": "nope"})
    assert error.value.translation_key == "not_found"
    assert error.value.translation_placeholders == {"kind": "ContainerType", "id": "nope"}


async def test_plant_overlap_move_and_end(
    greenhouse: MockConfigEntry,
    call_service: Call,
    tower_type_id: str,
    sensor_state: Callable[[MockConfigEntry, str], str],
) -> None:
    """Planting opens an occupancy, a second planting in the slot overlaps, move and end close occupancies."""
    await _create_tower_spot(greenhouse, call_service, tower_type_id)
    crop = await call_service("create_crop", {"name": "Bench basil", "scientific_name": "Ocimum basilicum"}, response=True)

    planted = await call_service(
        "plant",
        {
            "start_event": "transplanting",
            "entry_id": greenhouse.entry_id,
            "crop": crop["crop_id"],
            "spot": "Tower 1",
            "level": 1,
            "slot_index": 3,
            "plant_count": 2,
            "start": T0,
        },
        response=True,
    )
    assert sensor_state(greenhouse, "active_plantings") == "1"

    # The same slot again, overlapping in time: translated occupancy_overlap, nothing changes.
    with pytest.raises(ServiceValidationError) as error:
        await call_service(
            "plant",
            {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Bench basil", "slot_id": planted["slot_id"], "start": T1},
        )
    assert error.value.translation_key == "occupancy_overlap"
    assert sensor_state(greenhouse, "active_plantings") == "1"

    # Move to another slot (explicit increasing times).
    target = await call_service(
        "list_slots", {"entry_id": greenhouse.entry_id, "spot": "Tower 1"}, response=True
    )
    target_slot = next(slot for slot in target["slots"] if slot["level"] == 0 and slot["index"] == 0)
    await call_service(
        "move_planting",
        {
            "entry_id": greenhouse.entry_id,
            "planting_id": planted["planting_id"],
            "to_slot_id": target_slot["id"],
            "at": T1,
        },
    )
    listed = await call_service("list_slots", {"entry_id": greenhouse.entry_id}, response=True)
    occupied = {slot["id"]: slot["planting_id"] for slot in listed["slots"] if slot["planting_id"]}
    assert occupied == {target_slot["id"]: planted["planting_id"]}

    # Moving into the slot it is already in, or into an unknown slot, fails with translated errors.
    with pytest.raises(ServiceValidationError) as same:
        await call_service(
            "move_planting",
            {
                "entry_id": greenhouse.entry_id,
                "planting_id": planted["planting_id"],
                "to_slot_id": target_slot["id"],
                "at": T2,
            },
        )
    assert same.value.translation_key == "same_slot"
    with pytest.raises(ServiceValidationError) as unknown:
        await call_service(
            "move_planting",
            {
                "entry_id": greenhouse.entry_id,
                "planting_id": planted["planting_id"],
                "to_slot_id": "slot_missing",
                "at": T2,
            },
        )
    assert unknown.value.translation_key == "not_found"

    # End the planting: the occupancy is closed, the sensor drops to 0, ending twice fails.
    await call_service(
        "end_planting", {"entry_id": greenhouse.entry_id, "planting_id": planted["planting_id"], "at": T2}
    )
    assert sensor_state(greenhouse, "active_plantings") == "0"
    with pytest.raises(ServiceValidationError) as ended:
        await call_service(
            "end_planting", {"entry_id": greenhouse.entry_id, "planting_id": planted["planting_id"], "at": T2}
        )
    assert ended.value.translation_key == "no_open_occupancy"


async def test_plant_registry_crop_by_name(greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str) -> None:
    """The shipped registry crop can be addressed by its name."""
    await _create_tower_spot(greenhouse, call_service, tower_type_id)
    planted = await call_service(
        "plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Lettuce", "spot": "Tower 1", "start": T0}, response=True
    )
    assert planted["planting_id"]


async def test_plant_needs_a_slot(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Neither slot id nor spot: translated slot_required."""
    with pytest.raises(ServiceValidationError) as error:
        await call_service("plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Lettuce"})
    assert error.value.translation_key == "slot_required"


async def test_create_container_type_validation(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """A grid without rows and columns is rejected by the model (translated), an unknown layout by the schema."""
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_container_type", {"name": "Grid", "layout": "grid"}, response=True)
    assert error.value.translation_key == "grid_needs_rows_columns"
    with pytest.raises(Exception):  # noqa: B017, PT011 - schema error type belongs to the validation library
        await call_service("create_container_type", {"name": "Odd", "layout": "triangle"}, response=True)


async def test_entry_errors(
    greenhouse: MockConfigEntry, heat_system: MockConfigEntry, call_service: Call
) -> None:
    """Unknown entries and entries of the wrong type give translated errors."""
    with pytest.raises(ServiceValidationError) as unknown:
        await call_service("list_slots", {"entry_id": "does-not-exist"}, response=True)
    assert unknown.value.translation_key == "entry_not_found"
    with pytest.raises(ServiceValidationError) as wrong:
        await call_service("list_slots", {"entry_id": heat_system.entry_id}, response=True)
    assert wrong.value.translation_key == "wrong_entry_type"


def _keys(tree: Any, prefix: str = "") -> set[str]:
    if not isinstance(tree, dict):
        return {prefix}
    result: set[str] = set()
    for key, value in tree.items():
        result |= _keys(value, f"{prefix}.{key}" if prefix else key)
    return result


@pytest.mark.parametrize("language", ["en", "de"])
def test_translations_cover_all_error_keys(language: str) -> None:
    """Every translation key a domain error or the layer can raise exists in the exceptions section.

    The section also holds the notifier message texts (reminder_due, reminder_escalated), which are not errors.
    """
    data = json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8"))
    assert set(data["exceptions"]) == set(ALL_ERROR_KEYS) | set(MESSAGE_KEYS)
    assert all(entry["message"] for entry in data["exceptions"].values())


def test_translation_files_have_the_same_structure() -> None:
    """German and English translations contain exactly the same keys."""
    en = json.loads((TRANSLATIONS / "en.json").read_text(encoding="utf-8"))
    de = json.loads((TRANSLATIONS / "de.json").read_text(encoding="utf-8"))
    assert _keys(en) == _keys(de)

"""Stage D1 service actions: unique names (22), hiding and showing library crops (26), completing a container type
template (12), the heated greenhouse (34), crop groups as categories (6), phase keys (8) and variety values (36).

Not runnable on Windows (Home Assistant does not start there): run on Linux CI or the live instance.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import probatio as vol
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.const import DOMAIN
from custom_components.hydroponics_manager.core.model.common import OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]


async def test_names_are_unique_per_kind_and_entry(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Developer decision 22: a second spot, circuit, light zone, grow light or tank of the same name is refused."""
    eid = greenhouse.entry_id
    await call_service("create_spot", {"entry_id": eid, "name": "Bucket 1", "container_type": "bucket"}, response=True)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_spot", {"entry_id": eid, "name": " bucket  1", "container_type": "bucket"})
    assert error.value.translation_key == "name_taken"
    await call_service("create_circuit", {"entry_id": eid, "name": "Main"}, response=True)
    await call_service("create_circuit", {"entry_id": eid, "name": "Bucket 1"}, response=True)  # another kind may share it
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_circuit", {"entry_id": eid, "name": "MAIN"})
    assert error.value.translation_key == "name_taken"
    await call_service("add_tank", {"entry_id": eid, "circuit": "Main", "name": "Tank A"}, response=True)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("add_tank", {"entry_id": eid, "circuit": "Main", "name": "tank a"})
    assert error.value.translation_key == "name_taken"
    await call_service("create_light_zone", {"entry_id": eid, "name": "Zone"}, response=True)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_light_zone", {"entry_id": eid, "name": "Zone"})
    assert error.value.translation_key == "name_taken"
    await call_service("create_spot", {"entry_id": eid, "name": "Bucket 2", "container_type": "bucket"}, response=True)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("rename_record", {"entry_id": eid, "kind": "spot", "record": "Bucket 2", "name": "Bucket 1"})
    assert error.value.translation_key == "name_taken"
    renamed = await call_service("rename_record", {"entry_id": eid, "kind": "spot", "record": "Bucket 2", "name": "Bucket 3"}, response=True)
    assert renamed["name"] == "Bucket 3"


async def test_a_registry_crop_is_hidden_and_shown_again(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Developer decision 26: hiding archives the crop for the user; the library can list it and show it again."""
    await call_service("archive_record", {"kind": "crop", "record": "crop:ocimum_basilicum"}, response=True)
    library = await call_service("list_library", {}, response=True)
    assert "crop:ocimum_basilicum" not in {c["id"] for g in library["groups"] for c in g["crops"]}
    hidden = await call_service("list_library", {"include_archived": True}, response=True)
    basil = next(c for g in hidden["groups"] for c in g["crops"] if c["id"] == "crop:ocimum_basilicum")
    assert basil["archived"] is True
    restored = await call_service("restore_record", {"kind": "crop", "record": "crop:ocimum_basilicum"}, response=True)
    assert restored["restored"][-1] == {"kind": "Crop", "id": "crop:ocimum_basilicum"}
    library = await call_service("list_library", {}, response=True)
    assert "crop:ocimum_basilicum" in {c["id"] for g in library["groups"] for c in g["crops"]}


async def test_a_template_is_completed_once_in_place(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Developer decision 12: create_container_type with ``preset`` completes the template; a second time is refused.

    The template keeps what the call does not give (its radial orientation; no schema default overwrites it) and is
    listed with the user's name (``customized``).
    """
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_container_type", {"name": "Tower", "layout": "grid", "preset": "tower", "rows": 2, "columns": 2})
    assert error.value.translation_key == "preset_layout_mismatch"
    done = await call_service(
        "create_container_type",
        {"name": "My tower", "layout": "ring", "preset": "tower", "levels": 4, "slots_per_level": 4, "level_spacing": 0.3, "ring_radius": 0.15},
        response=True,
    )
    assert done["container_type_id"] == "preset:tower" and done["completed_preset"] is True
    tower = hass.data[DOMAIN].repository.get(ContainerType, "preset:tower")
    assert tower.orientation_model is OrientationModel.RADIAL and tower.name == "My tower"
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    rows = {row["id"]: row for row in inventory["container_types"]}
    assert rows["preset:tower"]["customized"] is True and rows["preset:bucket"]["customized"] is False
    spot = await call_service("create_spot", {"entry_id": greenhouse.entry_id, "name": "T1", "container_type": "preset:tower"}, response=True)
    assert spot["slot_count"] == 16
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_container_type", {"name": "Again", "layout": "ring", "preset": "tower", "levels": 2, "slots_per_level": 2})
    assert error.value.translation_key == "preset_complete"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_container_type", {"name": "X", "layout": "ring", "preset": "nope"})
    assert error.value.translation_key == "preset_unknown"


async def test_heated_greenhouse_and_crop_group_categories(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Decisions 34 and 6: the heated flag is stored and listed; a demand category must be a crop group."""
    eid = greenhouse.entry_id
    assert (await call_service("set_greenhouse_heated", {"entry_id": eid, "heated": True}, response=True)) == {"heated": True}
    inventory = await call_service("list_inventory", {"entry_id": eid}, response=True)
    assert inventory["greenhouse"]["heated"] is True
    await call_service("set_demand", {"category": "herb", "amount_per_person_per_week": 0.1, "unit": "kg"}, response=True)
    with pytest.raises(vol.Invalid):
        await call_service("set_demand", {"category": "herbs", "amount_per_person_per_week": 0.1, "unit": "kg"})


async def test_phase_keys_survive_a_rename(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Decision 8: renaming a phase with its key keeps the key; duplicate keys are refused."""
    await call_service("create_crop", {"name": "Climber", "scientific_name": "Climber sp."}, response=True)
    await call_service("set_crop_phases", {"crop": "Climber", "phases": [{"name": "Seedling", "duration_days": 10}, {"name": "Fruiting"}]})
    await call_service("set_crop_phases", {"crop": "Climber", "phases": [{"name": "Keimling", "key": "seedling", "duration_days": 12}, {"name": "Fruiting"}]})
    library = await call_service("list_library", {}, response=True)
    crop = next(c for g in library["groups"] for c in g["crops"] if c["name"] == "Climber")
    assert [(p["name"], p["key"]) for p in crop["phases"]] == [("Keimling", "seedling"), ("Fruiting", "fruiting")]
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_crop_phases", {"crop": "Climber", "phases": [{"name": "A", "key": "x"}, {"name": "B", "key": "x"}]})
    assert error.value.translation_key == "phase_key_duplicate"


async def test_crop_details_of_a_variety_use_its_registry_values(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Decision 36: the berry weight of 'Albion' replaces the crop value; the dark period holds for its type only."""
    crop = {v["field"]: v for v in (await call_service("crop_details", {"crop": "crop:fragaria_ananassa"}, response=True))["values"]}
    assert crop["piece_weight"]["value"] == pytest.approx(0.012)
    assert crop["dark_phase_hours"]["value"] is None and crop["dark_phase_hours"]["limited_to"] == ["day_neutral", "everbearing"]
    albion = await call_service("crop_details", {"crop": "crop:fragaria_ananassa", "variety": "Albion"}, response=True)
    values = {v["field"]: v for v in albion["values"]}
    assert values["piece_weight"]["value"] == pytest.approx(0.023) and values["dark_phase_hours"]["value"] == 8
    assert values["piece_weight"]["registry"]["variety_id"] == "variety:strawberry_albion"  # the panel names the variety
    assert values["dark_phase_hours"]["registry"]["flowering_types"] == ["day_neutral", "everbearing"]

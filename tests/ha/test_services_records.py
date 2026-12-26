"""Archive, rename, cancel, geometry, module toggles and the corrected handlers of stage S2 (HA layer)."""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

type Call = Callable[..., Awaitable[Any]]


async def _bucket(greenhouse: MockConfigEntry, call_service: Call, name: str) -> dict[str, Any]:
    return await call_service(
        "create_spot", {"entry_id": greenhouse.entry_id, "name": name, "container_type": "bucket"}, response=True
    )


async def test_create_crop_refuses_a_taken_name(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """A shipped crop name (or common name) is refused; the same species under an own name is fine."""
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_crop", {"name": "basil", "scientific_name": "Ocimum basilicum"}, response=True)
    assert error.value.translation_key == "crop_exists"
    await call_service("create_crop", {"name": "Bench basil", "scientific_name": "Ocimum basilicum"}, response=True)
    await call_service("set_demand", {"crop": "Basil", "amount_per_person_per_week": 0.2, "unit": "kg"}, response=True)


async def test_set_demand_corrects_instead_of_adding(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Setting the demand of the same crop and months again replaces the amount; other months are a second demand."""
    first = await call_service("set_demand", {"crop": "Lettuce", "amount_per_person_per_week": 0.25, "unit": "kg"}, response=True)
    again = await call_service("set_demand", {"crop": "Lettuce", "amount_per_person_per_week": 0.5, "unit": "kg"}, response=True)
    assert again == {"demand_id": first["demand_id"], "replaced": True}
    seasonal = await call_service(
        "set_demand", {"crop": "Lettuce", "amount_per_person_per_week": 1, "unit": "kg", "months": [6, 7]}, response=True
    )
    assert seasonal["replaced"] is False
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert sorted(d["amount_per_person_per_week"] for d in inventory["demands"]) == [0.5, 1.0]
    assert {d["name"] for d in inventory["demands"]} == {"Lettuce"}  # named after the crop, not the raw reference


async def test_assign_sensor_keeps_the_old_mapping_on_a_refused_call(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    """A replacement that fails validation leaves the working assignment; a missing place is a translated error."""
    hass.states.async_set("sensor.t1", "20", {"unit_of_measurement": "°C"})
    base = {"entry_id": greenhouse.entry_id, "quantity": "air_temperature", "entity_id": "sensor.t1"}
    await call_service("assign_sensor", base)  # a write action: no response needed
    with pytest.raises(ServiceValidationError) as error:
        await call_service("assign_sensor", {**base, "valid_min": 10, "valid_max": 0}, response=True)
    assert error.value.translation_key == "range_min_above_max"
    listed = await call_service("list_sensors", {"entry_id": greenhouse.entry_id}, response=True)
    assert [row["entity_id"] for row in listed["sensors"]] == ["sensor.t1"]
    with pytest.raises(ServiceValidationError) as error:
        await call_service("assign_sensor", {**base, "scope_kind": "circuit"}, response=True)
    assert error.value.translation_key == "sensor_scope_missing"


async def test_plant_refuses_a_grow_light_in_the_way(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """A plant growing into a lamp above the slot is refused with the lamp named, not only the column conflict."""
    await _bucket(greenhouse, call_service, "Bucket 1")
    await call_service("create_crop", {"name": "Tall climber", "scientific_name": "Climbus altus", "growth_height_m": 2.0}, response=True)
    await call_service(
        "create_grow_light",
        {"entry_id": greenhouse.entry_id, "name": "Lamp 1", "entity_id": "light.l1", "power_w": 50, "spot": "Bucket 1", "mount_height_m": 1.2},
        response=True,
    )
    with pytest.raises(ServiceValidationError) as error:
        await call_service("plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Tall climber", "spot": "Bucket 1"}, response=True)
    assert error.value.translation_key == "growth_light_conflict"
    assert error.value.translation_placeholders == {"light": "Lamp 1"}
    planted = await call_service("plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Lettuce", "spot": "Bucket 1"}, response=True)
    assert isinstance(planted["warnings"], list)


async def test_future_planting_is_listed_and_can_be_cancelled(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """A planting with a future start is planned: ending it is refused, cancelling archives it and frees the slot."""
    await _bucket(greenhouse, call_service, "Bucket 1")
    start = (dt_util.utcnow() + timedelta(days=20)).isoformat()
    planted = await call_service(
        "plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Lettuce", "spot": "Bucket 1", "start": start}, response=True
    )
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    row = next(p for p in inventory["plantings"] if p["id"] == planted["planting_id"])
    assert row["planned"] is True
    assert row["planned_slot_id"] == planted["slot_id"]
    args = {"entry_id": greenhouse.entry_id, "planting_id": planted["planting_id"]}
    with pytest.raises(ServiceValidationError) as error:
        await call_service("end_planting", args)
    assert error.value.translation_key == "planting_not_started"
    assert (await call_service("cancel_planting", args, response=True))["status"] == "cancelled"
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert planted["planting_id"] not in [p["id"] for p in inventory["plantings"]]
    await call_service("plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Lettuce", "spot": "Bucket 1"}, response=True)


async def test_archive_spot_removes_its_device_and_is_refused_while_planted(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    """A planted spot cannot be archived; an empty one is archived with its slots and loses its device."""
    used = await _bucket(greenhouse, call_service, "Bucket 1")
    empty = await _bucket(greenhouse, call_service, "Bucket 2")
    await call_service("plant", {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": "Lettuce", "spot": "Bucket 1"}, response=True)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("archive_record", {"entry_id": greenhouse.entry_id, "kind": "spot", "record": used["spot_id"]})
    assert error.value.translation_key == "still_referenced"
    result = await call_service("archive_record", {"entry_id": greenhouse.entry_id, "kind": "spot", "record": "Bucket 2"}, response=True)
    assert {item["kind"] for item in result["archived"]} == {"Spot", "Slot"}
    registry = dr.async_get(hass)
    assert registry.async_get_device_by_identifier((DOMAIN, empty["spot_id"]), greenhouse.entry_id) is None
    assert registry.async_get_device_by_identifier((DOMAIN, used["spot_id"]), greenhouse.entry_id) is not None
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert [s["name"] for s in inventory["spots"]] == ["Bucket 1"]


async def test_archive_global_records_and_entry_scope(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Crops are checked against every greenhouse; entry kinds need the entry."""
    await call_service("create_crop", {"name": "Spare herb", "scientific_name": "Herba spare"}, response=True)
    result = await call_service("archive_record", {"kind": "crop", "record": "Spare herb"}, response=True)
    assert result["archived"][0]["kind"] == "Crop"
    library = await call_service("list_library", {}, response=True)
    assert "Spare herb" not in [c["name"] for g in library["groups"] for c in g["crops"]]
    with pytest.raises(ServiceValidationError) as error:
        await call_service("archive_record", {"kind": "circuit", "record": "Main"})
    assert error.value.translation_key == "entry_required"


async def test_rename_spot_and_crop(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Renaming a spot renames its device; a crop cannot take a name that is already used."""
    spot = await _bucket(greenhouse, call_service, "Bucket 1")
    await call_service("rename_record", {"entry_id": greenhouse.entry_id, "kind": "spot", "record": "Bucket 1", "name": "Front bucket"})
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, spot["spot_id"]), greenhouse.entry_id)
    assert device is not None
    assert device.name == "Front bucket"
    await call_service("create_crop", {"name": "Spare herb", "scientific_name": "Herba spare"}, response=True)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("rename_record", {"kind": "crop", "record": "Spare herb", "name": "Lettuce"})
    assert error.value.translation_key == "crop_exists"


async def test_set_greenhouse_geometry_turns_the_slots(greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str) -> None:
    """A corrected compass angle turns the slot azimuths; the slot ids stay."""
    await call_service(
        "create_spot", {"entry_id": greenhouse.entry_id, "name": "Tower 1", "container_type": tower_type_id}, response=True
    )
    before = {s["id"]: s["azimuth"] for s in (await call_service("list_slots", {"entry_id": greenhouse.entry_id}, response=True))["slots"]}
    result = await call_service("set_greenhouse_geometry", {"entry_id": greenhouse.entry_id, "compass_angle": 180, "depth": 4}, response=True)
    assert result["slots_updated"] == len(before)
    after = {s["id"]: s["azimuth"] for s in (await call_service("list_slots", {"entry_id": greenhouse.entry_id}, response=True))["slots"]}
    assert set(after) == set(before)
    assert all(after[k] == pytest.approx((before[k] + 90.0) % 360.0) for k in before)  # the fixture angle is 90
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert (inventory["greenhouse"]["compass_angle"], inventory["greenhouse"]["width"], inventory["greenhouse"]["depth"]) == (180.0, 6.0, 4.0)


async def test_a_switched_off_module_refuses_its_actions(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    """With module B off its checks are refused; module A, records and the overview stay usable."""
    hass.config_entries.async_update_entry(greenhouse, options={"module_b": False})
    await hass.async_block_till_done()
    await _bucket(greenhouse, call_service, "Bucket 1")
    with pytest.raises(ServiceValidationError) as error:
        await call_service("free_slots", {"entry_id": greenhouse.entry_id, "crop": "Lettuce"}, response=True)
    assert error.value.translation_key == "module_disabled"
    assert error.value.translation_placeholders["module"] == "B"
    await call_service("overview", {"entry_id": greenhouse.entry_id}, response=True)
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert inventory["modules"]["A"] is True
    assert inventory["modules"]["B"] is False


async def test_list_inventory_lists_container_types_and_the_records_for_forms(
    greenhouse: MockConfigEntry, call_service: Call
) -> None:
    """Container types say whether a spot can be made from them; reminders, recipes, tanks have ids and names."""
    await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Main"}, response=True)
    await call_service("add_tank", {"entry_id": greenhouse.entry_id, "circuit": "Main", "name": "Tank A", "volume_l": 40}, response=True)
    await call_service("create_fertilizer", {"name": "Grow A"}, response=True)
    await call_service(
        "create_recipe",
        {"entry_id": greenhouse.entry_id, "circuit": "Main", "items": [{"fertilizer": "Grow A", "ml_per_l": 1.5}]},
        response=True,
    )
    await call_service("create_reminder", {"entry_id": greenhouse.entry_id, "name": "Clean filter", "interval_days": 14}, response=True)
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    types = {c["id"]: c for c in inventory["container_types"]}
    assert types["preset:bucket"]["slots_possible"] is True
    assert types["preset:tower"]["slots_possible"] is False
    assert [t["name"] for t in inventory["tanks"]] == ["Tank A"]
    assert inventory["recipes"][0]["items"][0]["ml_per_l"] == 1.5
    assert inventory["reminders"][0]["interval_days"] == 14
    assert inventory["household"] is None


async def test_list_inventory_returns_stored_settings_for_prefilling(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """The panel prefills tank change settings and light schedules, so saving one value does not clear another unseen."""
    entry = {"entry_id": greenhouse.entry_id}
    await call_service("create_circuit", {**entry, "name": "Main"}, response=True)
    await call_service("set_tank_change_settings", {**entry, "circuit": "Main", "interval_days": 14, "topup_ratio": 0.5})
    await call_service("create_light_zone", {**entry, "name": "Zone A"}, response=True)
    await call_service("create_grow_light", {**entry, "name": "Lamp 1", "entity_id": "light.l1", "power_w": 50}, response=True)
    await call_service("set_light_schedule", {**entry, "zone": "Zone A", "windows": ["06:00-22:00"], "dim_percent": 80}, response=True)
    await call_service("set_light_schedule", {**entry, "grow_light": "Lamp 1", "windows": ["22:30-01:05", "8:00-9:15"]}, response=True)
    inventory = await call_service("list_inventory", entry, response=True)
    circuit = inventory["circuits"][0]
    assert (circuit["tank_change_interval_days"], circuit["tank_change_topup_ratio"]) == (14.0, 0.5)
    assert inventory["light_zones"][0]["schedule"] == {"windows": ["06:00-22:00"], "dim_percent": 80.0}
    assert inventory["grow_lights"][0]["schedule"] == {"windows": ["22:30-01:05", "08:00-09:15"], "dim_percent": None}


async def test_supply_target_is_named_after_the_crop(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """A target given by crop id is listed with the crop name, not the raw id (it appears in oversupply notes)."""
    library = await call_service("list_library", {}, response=True)
    lettuce = next(c["id"] for g in library["groups"] for c in g["crops"] if c["name"] == "Lettuce")
    await call_service(
        "set_supply_target", {"crop": lettuce, "amount_per_week": 1, "unit": "kg", "surplus_tolerance": 0.2}, response=True
    )
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert [t["name"] for t in inventory["supply_targets"]] == ["Lettuce"]


async def test_archive_circuit_is_refused_while_a_heat_consumer_targets_it(
    greenhouse: MockConfigEntry, heat_system: MockConfigEntry, call_service: Call
) -> None:
    """An entry record is also checked against the other entries: a heat consumer can target a greenhouse circuit."""
    circuit = await call_service(
        "create_circuit", {"entry_id": greenhouse.entry_id, "name": "Pond circuit"}, response=True
    )
    await call_service(
        "create_heat_consumer",
        {"entry_id": heat_system.entry_id, "name": "Pond", "kind": "circuit", "target_id": circuit["circuit_id"]},
        response=True,
    )
    with pytest.raises(ServiceValidationError) as error:
        await call_service(
            "archive_record", {"entry_id": greenhouse.entry_id, "kind": "circuit", "record": "Pond circuit"}
        )
    assert error.value.translation_key == "still_referenced"
    assert error.value.translation_placeholders["first_kind"] == "HeatConsumer"


async def test_set_level_sensor_again_replaces_the_old_assignment(
    greenhouse: MockConfigEntry, call_service: Call
) -> None:
    """Setting a circuit's level sensor a second time archives the first assignment: one active level sensor stays."""
    await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Main"}, response=True)
    for entity in ("sensor.level_a", "sensor.level_b"):
        await call_service(
            "set_level_sensor",
            {"entry_id": greenhouse.entry_id, "circuit": "Main", "level_entity_id": entity, "level_unit": "l"},
            response=True,
        )
    listed = await call_service("list_sensors", {"entry_id": greenhouse.entry_id}, response=True)
    assert [s["entity_id"] for s in listed["sensors"] if s["quantity"] == "level"] == ["sensor.level_b"]

"""Archiving records: refused while active records use them, parts archived along, history never blocks."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.archive import ARCHIVE_KINDS, GLOBAL_ARCHIVE_KINDS, archive_record
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.model.circuit import (
    Circuit, Fertilizer, MeasuredQuantity, Recipe, RecipeItem, SensorAssignment,
)  # fmt: skip
from custom_components.hydroponics_manager.core.model.container import ContainerType, Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import Crop, CropVariety
from custom_components.hydroponics_manager.core.model.lighting import AssignmentKind, ControlPlan, ControlTargetKind, GrowLight, LightZone
from custom_components.hydroponics_manager.core.model.planting import Harvest, Occupancy, Planting, PlantingStatus
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository

NOW = datetime(2026, 6, 1, tzinfo=UTC)


@pytest.fixture
def stores():
    entry = Repository(ENTRY_KINDS)
    glob = Repository(GLOBAL_KINDS)
    return entry, glob


def _spot(entry, glob):
    container = glob.add(ContainerType(name="Bucket"))
    spot = entry.add(Spot(name="Tower", container_type_id=container.id))
    slot = entry.add(Slot(spot_id=spot.id))
    return container, spot, slot


def test_kinds_and_scopes():
    assert {"crop", "variety", "container_type", "fertilizer", "recipe", "demand", "collector_type"} <= GLOBAL_ARCHIVE_KINDS
    assert "spot" not in GLOBAL_ARCHIVE_KINDS
    assert set(GLOBAL_ARCHIVE_KINDS) <= set(ARCHIVE_KINDS)


def test_spot_with_an_active_planting_is_refused_and_unchanged(stores):
    entry, glob = stores
    _container, spot, slot = _spot(entry, glob)
    planting = entry.add(Planting(crop_id="c", status=PlantingStatus.ACTIVE))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - timedelta(days=3)))
    with pytest.raises(ValidationFailed) as err:
        archive_record("spot", spot.id, entry, [glob], NOW)
    assert err.value.translation_key == "still_referenced"
    assert err.value.placeholders["first_kind"] == "Planting"  # an occupancy is named by its planting
    assert not entry.get(Spot, spot.id).archived
    assert not entry.get(Slot, slot.id).archived


def test_spot_with_history_only_is_archived_with_its_slots(stores):
    entry, glob = stores
    _container, spot, slot = _spot(entry, glob)
    planting = entry.add(Planting(crop_id="c", status=PlantingStatus.ENDED))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - timedelta(days=30), end=NOW - timedelta(days=1)))
    entry.add(Harvest(planting_id=planting.id, time=NOW - timedelta(days=2), weight_kg=1.0))
    archived = archive_record("spot", spot.id, entry, [glob], NOW)
    assert {type(r).__name__ for r in archived} == {"Spot", "Slot"}
    assert entry.get(Spot, spot.id).archived and entry.get(Slot, slot.id).archived
    assert archive_record("spot", spot.id, entry, [glob], NOW) == []  # idempotent


def test_future_occupancy_blocks(stores):
    entry, glob = stores
    _container, spot, slot = _spot(entry, glob)
    planting = entry.add(Planting(crop_id="c", status=PlantingStatus.ACTIVE))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW + timedelta(days=10)))
    with pytest.raises(ValidationFailed):
        archive_record("spot", spot.id, entry, [glob], NOW)


def test_container_type_in_use_by_a_spot_of_another_store(stores):
    entry, glob = stores
    container, spot, _slot = _spot(entry, glob)
    with pytest.raises(ValidationFailed) as err:
        archive_record("container_type", container.id, glob, [entry], NOW)
    assert err.value.placeholders["first_kind"] == "Spot"
    archive_record("spot", spot.id, entry, [glob], NOW)  # an archived spot no longer blocks
    assert archive_record("container_type", container.id, glob, [entry], NOW)[0].archived


def test_crop_archives_its_varieties_and_is_blocked_by_active_plantings(stores):
    entry, glob = stores
    crop = glob.add(Crop(name="Herb", scientific_name="Herba"))
    variety = glob.add(CropVariety(name="Small", crop_id=crop.id))
    planting = entry.add(Planting(crop_id=crop.id, variety=variety.id, status=PlantingStatus.ACTIVE))
    with pytest.raises(ValidationFailed):
        archive_record("crop", crop.id, glob, [entry], NOW)
    entry.update(Planting(id=planting.id, crop_id=crop.id, variety=variety.id, status=PlantingStatus.ENDED))
    archived = archive_record("crop", crop.id, glob, [entry], NOW)
    assert {r.id for r in archived} == {crop.id, variety.id}
    assert glob.get(CropVariety, variety.id).archived


def test_fertilizer_used_by_a_recipe_and_circuit_used_by_a_recipe(stores):
    entry, glob = stores
    circuit = entry.add(Circuit(name="C1"))
    fertilizer = glob.add(Fertilizer(name="A"))
    recipe = glob.add(Recipe(name="R", circuit_id=circuit.id, items=(RecipeItem(fertilizer_id=fertilizer.id, ml_per_l=1.0),)))
    with pytest.raises(ValidationFailed):
        archive_record("fertilizer", fertilizer.id, glob, [entry], NOW)
    with pytest.raises(ValidationFailed):
        archive_record("circuit", circuit.id, entry, [glob], NOW)
    archive_record("recipe", recipe.id, glob, [entry], NOW)
    assert archive_record("fertilizer", fertilizer.id, glob, [entry], NOW)[0].archived
    assert archive_record("circuit", circuit.id, entry, [glob], NOW)[0].archived


def test_grow_light_leaves_its_zone_and_takes_its_plan_along(stores):
    entry, glob = stores
    light = entry.add(GrowLight(name="Lamp", entity_id="light.l", power_w=50.0))
    zone = entry.add(LightZone(name="Z", grow_light_ids=(light.id,)))
    entry.update(GrowLight(id=light.id, name="Lamp", entity_id="light.l", power_w=50.0,
                           assignment_kind=AssignmentKind.LIGHT_ZONE, assignment_id=zone.id))  # fmt: skip
    with pytest.raises(ValidationFailed):  # the zone still has a light assigned to it
        archive_record("light_zone", zone.id, entry, [glob], NOW)
    own_plan = entry.add(ControlPlan(name="p", target_kind=ControlTargetKind.GROW_LIGHT, target_id=light.id))
    archived = archive_record("grow_light", light.id, entry, [glob], NOW)
    assert {r.id for r in archived} == {light.id, own_plan.id}
    assert entry.get(LightZone, zone.id).grow_light_ids == ()
    zone_plan = entry.add(ControlPlan(name="zp", target_kind=ControlTargetKind.LIGHT_ZONE, target_id=zone.id))
    entry.update(LightZone(id=zone.id, name="Z", control_plan_id=zone_plan.id))
    assert {r.id for r in archive_record("light_zone", zone.id, entry, [glob], NOW)} == {zone.id, zone_plan.id}


def test_a_member_leaves_the_list_of_its_parent_instead_of_being_blocked(stores):
    """A variety listed in Crop.varieties and a sensor assignment listed by its circuit can be archived."""
    entry, glob = stores
    crop = glob.add(Crop(name="Herb", scientific_name="Herba"))
    variety = glob.add(CropVariety(name="Small", crop_id=crop.id))
    glob.update(Crop(id=crop.id, name="Herb", scientific_name="Herba", varieties=(variety.id,)))
    assert archive_record("variety", variety.id, glob, [entry], NOW)[0].archived
    assert glob.get(Crop, crop.id).varieties == ()
    assignment = entry.add(SensorAssignment(name="ph", quantity=MeasuredQuantity.PH, entity_id="sensor.ph", input_unit="pH"))
    circuit = entry.add(Circuit(name="C1", sensor_assignment_ids=(assignment.id,)))
    assert archive_record("sensor_assignment", assignment.id, entry, [glob], NOW)[0].archived
    assert entry.get(Circuit, circuit.id).sensor_assignment_ids == ()

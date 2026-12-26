"""Module A (facility): slots, layout description and azimuth resolution on a real repository."""

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.common import Layout, OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType, Spot
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.slotgen import generate_slots
from custom_components.hydroponics_manager.core.status import ResultStatus


@pytest.fixture
def world():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    greenhouse = entry.add(Greenhouse(name="GH", compass_angle=180.0))
    tower = glob.add(ContainerType(
        name="Tower", layout=Layout.RING, orientation_model=OrientationModel.RADIAL,
        levels=3, slots_per_level=8, level_spacing=0.2, ring_radius=0.1,
    ))  # fmt: skip
    bucket = glob.add(ContainerType(name="Bucket", layout=Layout.SINGLE, orientation_model=OrientationModel.NONE))
    spot = Spot(name="T1", container_type_id=tower.id, greenhouse_id=greenhouse.id, heading=0.0)
    entry.add(spot)
    for slot in generate_slots(tower, spot, greenhouse.compass_angle):
        entry.add(slot)
    bucket_spot = Spot(name="B1", container_type_id=bucket.id, greenhouse_id=greenhouse.id)
    entry.add(bucket_spot)
    for slot in generate_slots(bucket, bucket_spot, greenhouse.compass_angle):
        entry.add(slot)
    module = ALL_MODULES["A"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, greenhouse, tower, spot, bucket_spot


def test_list_slots_all_and_by_spot(world):
    module, _, greenhouse, _, spot, bucket_spot = world
    everything = module.list_slots(greenhouse.id)
    assert everything.status is ResultStatus.VALID
    assert len(everything.value) == 24 + 1
    only_tower = module.list_slots(greenhouse.id, spot.id)
    assert len(only_tower.value) == 24
    assert {v.spot_id for v in module.list_slots(greenhouse.id, bucket_spot.id).value} == {bucket_spot.id}


def test_list_slots_unknown_input(world):
    module, _, greenhouse, *_ = world
    assert module.list_slots("nope").status is ResultStatus.UNKNOWN
    assert module.list_slots(greenhouse.id, "nope").status is ResultStatus.UNKNOWN


def test_describe_layout(world):
    module, _, _, tower, *_ = world
    result = module.describe_layout(tower.id)
    assert result.status is ResultStatus.VALID
    assert (result.value.layout, result.value.orientation_model, result.value.slot_count) == ("ring", "radial", 24)
    assert module.describe_layout("nope").status is ResultStatus.UNKNOWN


def test_resolve_azimuth_follows_a_corrected_compass_angle(world):
    module, entry, greenhouse, _, spot, _ = world
    slot = next(s for s in module.list_slots(greenhouse.id, spot.id).value)
    first = module.resolve_slot_azimuth(greenhouse.id, slot.slot_id)
    assert first.status is ResultStatus.VALID
    greenhouse.compass_angle = 90.0  # the stored slot cache is now stale, the resolution must not be
    entry.update(greenhouse)
    second = module.resolve_slot_azimuth(greenhouse.id, slot.slot_id)
    assert (first.value.azimuth_deg - second.value.azimuth_deg) % 360 == pytest.approx(90.0)


def test_resolve_azimuth_unknown_without_orientation_model(world):
    module, entry, greenhouse, _, _, bucket_spot = world
    bucket_slot = module.list_slots(greenhouse.id, bucket_spot.id).value[0]
    result = module.resolve_slot_azimuth(greenhouse.id, bucket_slot.slot_id)
    assert result.status is ResultStatus.UNKNOWN
    assert result.value is None
    assert module.resolve_slot_azimuth(greenhouse.id, "nope").status is ResultStatus.UNKNOWN

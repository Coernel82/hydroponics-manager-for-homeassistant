"""Shared fixtures of the planting-assistant tests: the shipped offline registry, a household and a facility.

No private data: the greenhouse has no site, the household is a person count.
"""

from __future__ import annotations

from datetime import UTC, datetime

from custom_components.hydroponics_manager.core.model.circuit import Circuit
from custom_components.hydroponics_manager.core.model.common import Layout, OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType, Spot
from custom_components.hydroponics_manager.core.model.crops import Crop, CropVariety, GrowingSystem
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.household import Household
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.slotgen import generate_slots

REGISTRY = load_offline_registry()
NOW = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
STRAWBERRY = "crop:fragaria_ananassa"
TOMATO = "crop:solanum_lycopersicum"
CUCUMBER = "crop:cucumis_sativus"
CHIVES = "crop:allium_schoenoprasum"
LETTUCE = "crop:lactuca_sativa"
ENTRY = "entry_a"


def crop_by_german_name(glob: Repository, name: str) -> Crop:
    """The crop whose German main name is ``name`` (how a user picks a crop)."""
    return next(c for c in glob.list(Crop) if isinstance(c, Crop) and c.common_names_de and c.common_names_de[0] == name)


def global_repo(persons: float | None = 3) -> Repository:
    glob = Repository(GLOBAL_KINDS)
    for item in (*REGISTRY.crops, *REGISTRY.varieties, *REGISTRY.sources, *REGISTRY.source_values, *REGISTRY.registry_values):
        glob.add(item.__class__(**{f: getattr(item, f) for f in item.__dataclass_fields__}))
    glob.add(Household(name="Household", person_count=persons))
    glob.add(ContainerType(id="ct_tower", name="Tower 4x4", layout=Layout.RING, orientation_model=OrientationModel.RADIAL,
                           levels=4, slots_per_level=4, level_spacing=0.25, ring_radius=0.15, growing_system=GrowingSystem.TOWER))
    glob.add(ContainerType(id="ct_bucket", name="Bucket", layout=Layout.SINGLE, growing_system=GrowingSystem.BUCKET))
    return glob


def facility(glob: Repository, towers: int = 1, buckets: int = 0, heated: bool = False, circuits: str = "") -> Repository:  # noqa: FBT001, FBT002
    """A greenhouse with towers and buckets. ``circuits``: ``""`` none, ``"split"`` one for the towers and one for the
    buckets (ids ``circuit_tower``, ``circuit_bucket``), ``"one"`` one circuit for every spot (``circuit_all``)."""
    entry = Repository(ENTRY_KINDS)
    greenhouse = Greenhouse(name="Greenhouse", heated=heated)
    entry.add(greenhouse)
    tower_circuit = bucket_circuit = None
    if circuits == "split":
        tower_circuit, bucket_circuit = "circuit_tower", "circuit_bucket"
        entry.add(Circuit(id=tower_circuit, name="Tower circuit", greenhouse_id=greenhouse.id, volume_l=100.0))
        entry.add(Circuit(id=bucket_circuit, name="Bucket circuit", greenhouse_id=greenhouse.id, volume_l=200.0))
    elif circuits == "one":
        tower_circuit = bucket_circuit = "circuit_all"
        entry.add(Circuit(id=tower_circuit, name="Main circuit", greenhouse_id=greenhouse.id, volume_l=300.0))
    for i in range(towers):
        spot = Spot(name=f"Tower {i + 1}", container_type_id="ct_tower", greenhouse_id=greenhouse.id, x=1.0 + i,
                    circuit_id=tower_circuit)
        entry.add(spot)
        for slot in generate_slots(glob.get(ContainerType, "ct_tower"), spot, greenhouse.compass_angle):
            entry.add(slot)
    for i in range(buckets):
        spot = Spot(name=f"Bucket {i + 1:02d}", container_type_id="ct_bucket", greenhouse_id=greenhouse.id, x=3.0 + i,
                    circuit_id=bucket_circuit)
        entry.add(spot)
        for slot in generate_slots(glob.get(ContainerType, "ct_bucket"), spot, greenhouse.compass_angle):
            entry.add(slot)
    return entry


def variety_name(glob: Repository, variety_id: str | None) -> str | None:
    return glob.get(CropVariety, variety_id).name if variety_id else None

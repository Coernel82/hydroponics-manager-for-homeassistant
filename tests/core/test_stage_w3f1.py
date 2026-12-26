"""Stage W3-F1: sourced crop temperatures in the registry (offline-6) and how they reach the effective crop.

Cardinal minimum air temperature fills ``climate.air_temperature_min`` (own value first); optimum, day, night and
germination temperatures are read with ``climate_values``; frost sensitivity is a crop trait with a source.
"""

from __future__ import annotations

import dataclasses

from custom_components.hydroponics_manager.core.crop_values import CLIMATE_QUANTITIES, climate_values, effective_crop
from custom_components.hydroponics_manager.core.model.crops import (
    Crop,
    CropTraitKind,
    FrostSensitivity,
    Quantity,
)
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.repository import GLOBAL_KINDS, Repository

REGISTRY = load_offline_registry()
CROPS = {c.id: c for c in REGISTRY.crops}
SVS = {v.id: v for v in REGISTRY.source_values}
SOURCES = {s.id: s for s in REGISTRY.sources}
TEMPERATURE_QUANTITIES = {Quantity.AIR_TEMPERATURE_MIN_GROWTH, *CLIMATE_QUANTITIES}
TOMATO = "crop:solanum_lycopersicum"
STRAWBERRY = "crop:fragaria_ananassa"


def _global() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    for item in (*REGISTRY.crops, *REGISTRY.varieties, *REGISTRY.sources, *REGISTRY.source_values, *REGISTRY.registry_values):
        glob.add(item.__class__(**{f: getattr(item, f) for f in item.__dataclass_fields__}))
    return glob


def _effective(crop_id: str):
    glob = _global()
    return effective_crop(glob, glob.get(Crop, crop_id))


def test_every_temperature_registry_value_has_a_source():
    values = [v for v in REGISTRY.registry_values if v.quantity in TEMPERATURE_QUANTITIES]
    assert values
    for value in values:
        assert value.registry_version in ("offline-6", "offline-7", "offline-8", "offline-9", "offline-10", "offline-11"), value.id  # R2, R3 and R4 added and widened some
        assert value.unit == "degC", value.id
        assert value.source_value_ids, value.id
        assert value.rationale, value.id
        for sv_id in value.source_value_ids:
            sv = SVS[sv_id]
            assert sv.quantity is value.quantity, sv_id
            assert sv.source_id in SOURCES, sv_id
            assert SOURCES[sv.source_id].retrieved_on is not None
            assert sv.original_unit in ("degC", "degF"), sv_id
            assert sv.minimum is not None and sv.maximum is not None, sv_id
        assert min(SVS[i].minimum for i in value.source_value_ids) <= value.minimum <= value.maximum


def test_growth_minimum_is_a_single_sourced_value():
    for value in REGISTRY.registry_values:
        if value.quantity is Quantity.AIR_TEMPERATURE_MIN_GROWTH:
            assert value.minimum == value.maximum, value.id  # a threshold, never a midpoint of a range


def test_knott_secondary_source_is_named_as_origin():
    assert SOURCES["source:usu_high_tunnel_temp_2010"].origin_source_id == "source:knott_handbook_4"
    assert SOURCES["source:ucce_sacramento_gn154"].origin_source_id == "source:california_mg_handbook"


def test_tomato_and_strawberry_get_a_filled_minimum_from_the_registry():
    tomato = _effective(TOMATO)
    assert tomato.crop.climate.air_temperature_min == 18.3  # 65 F, USU table 3 (Knott)
    origin = tomato.origins["climate.air_temperature_min"]
    assert origin.origin == "registry"
    assert origin.registry_value_ids == ("rv:solanum_lycopersicum_air_min_growth",)
    assert {s.source_id for s in origin.sources} == {"source:usu_high_tunnel_temp_2010", "source:wvu_jett_high_tunnel_temp"}
    assert "Utah State" in tomato.assumptions("climate.air_temperature_min")[0] or tomato.assumptions("climate.air_temperature_min")
    strawberry = _effective(STRAWBERRY)
    assert strawberry.crop.climate.air_temperature_min == 4.4  # 40 F
    assert strawberry.origins["climate.air_temperature_min"].origin == "registry"
    assert strawberry.crop.climate.air_temperature_max is None  # no source: stays unknown


def test_own_minimum_wins_over_the_registry():
    glob = _global()
    tomato = glob.get(Crop, TOMATO)
    own = dataclasses.replace(tomato, climate=dataclasses.replace(tomato.climate, air_temperature_min=12.0))
    effective = effective_crop(glob, own)
    assert effective.crop.climate.air_temperature_min == 12.0
    assert effective.origins["climate.air_temperature_min"].origin == "own"


def test_crops_without_a_source_keep_no_value():
    for crop_id in ("crop:brassica_rapa_chinensis", "crop:diplotaxis_tenuifolia", "crop:brassica_rapa_nipposinica", "crop:physalis_peruviana"):
        effective = _effective(crop_id)
        assert effective.crop.climate.air_temperature_min is None, crop_id
        assert "climate.air_temperature_min" not in effective.origins
        assert not any(v.crop_id == crop_id and v.quantity in TEMPERATURE_QUANTITIES for v in REGISTRY.registry_values)


def test_priority_crops_have_a_minimum_and_a_germination_value():
    for crop_id in (
        TOMATO, STRAWBERRY, "crop:lactuca_sativa", "crop:cucumis_sativus", "crop:capsicum_annuum", "crop:solanum_melongena",
        "crop:phaseolus_vulgaris", "crop:spinacia_oleracea",
    ):
        assert _effective(crop_id).crop.climate.air_temperature_min is not None, crop_id
    glob = _global()
    for crop_id in (TOMATO, "crop:lactuca_sativa", "crop:cucumis_sativus", "crop:ocimum_basilicum"):
        assert Quantity.GERMINATION_TEMPERATURE_MIN in climate_values(glob, glob.get(Crop, crop_id)), crop_id


def test_climate_values_keep_range_stage_and_sources():
    glob = _global()
    values = climate_values(glob, glob.get(Crop, TOMATO))
    (night,) = values[Quantity.NIGHT_TEMPERATURE_MIN]
    assert night.field == "night_temperature_min.transplant_production"
    assert (night.minimum, night.maximum) == (15.6, 15.6)  # 60 F, transplant production only
    assert night.sources and night.sources[0].original_unit == "degF"
    (germination,) = values[Quantity.GERMINATION_TEMPERATURE_MIN]
    assert (germination.minimum, germination.maximum) == (10.0, 10.0)  # four tables agree
    assert len(germination.sources) == 4
    lettuce = climate_values(glob, glob.get(Crop, "crop:lactuca_sativa"))[Quantity.GERMINATION_TEMPERATURE_MIN][0]
    assert (lettuce.minimum, lettuce.maximum) == (0.0, 1.7)  # the tables differ: a range, not an average
    assert "not an average" in lettuce.rationale


def test_frost_sensitivity_comes_from_a_sourced_trait():
    expected = {
        TOMATO: FrostSensitivity.SENSITIVE,
        "crop:lactuca_sativa": FrostSensitivity.MODERATE,
        "crop:spinacia_oleracea": FrostSensitivity.HARDY,
    }
    for crop_id, level in expected.items():
        effective = _effective(crop_id)
        assert effective.crop.climate.frost_sensitivity is level, crop_id
        origin = effective.origins["climate.frost_sensitivity"]
        assert origin.origin == "registry" and origin.sources and origin.sources[0].source_id == "source:umd_veg_spring_fall"
    basil = _effective("crop:ocimum_basilicum")  # stage R2: LWG 'bereits leichter Frost schadet'
    assert basil.crop.climate.frost_sensitivity is FrostSensitivity.SENSITIVE
    assert basil.origins["climate.frost_sensitivity"].sources[0].source_id == "source:r2_kr_src_lwg_basilikum"
    assert _effective("crop:coriandrum_sativum").crop.climate.frost_sensitivity is None  # no source
    for crop in REGISTRY.crops:
        for trait in crop.traits:
            if trait.kind is CropTraitKind.FROST_SENSITIVITY:
                assert trait.source_id in SOURCES and trait.note, crop.id


def test_registry_crops_still_hold_no_climate_numbers():
    assert all(c.climate.air_temperature_min is None for c in CROPS.values())

"""Stage W3-F3a: sourced planting-out thresholds (registry offline-7).

Night minimum and soil minimum when planting out are read with ``climate_values`` (stage ``planting_out``); the frost rule
("after the last frost") is a crop trait without a number.
"""

from __future__ import annotations

from custom_components.hydroponics_manager.core.crop_values import CLIMATE_QUANTITIES, climate_values, traits_for
from custom_components.hydroponics_manager.core.model.crops import Crop, CropTraitKind, PlantOutFrostRule, Quantity
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.repository import GLOBAL_KINDS, Repository

REGISTRY = load_offline_registry()
CROPS = {c.id: c for c in REGISTRY.crops}
SVS = {v.id: v for v in REGISTRY.source_values}
SOURCES = {s.id: s for s in REGISTRY.sources}
PLANT_OUT = (Quantity.PLANT_OUT_NIGHT_MIN, Quantity.PLANT_OUT_SOIL_MIN)
TOMATO = "crop:solanum_lycopersicum"


def _global() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    for item in (*REGISTRY.crops, *REGISTRY.varieties, *REGISTRY.sources, *REGISTRY.source_values, *REGISTRY.registry_values):
        glob.add(item.__class__(**{f: getattr(item, f) for f in item.__dataclass_fields__}))
    return glob


def test_registry_version_and_quantities_are_wired():
    assert REGISTRY.version == "offline-11"  # stage R2/R3/R4 imported the checked research; the planting-out values are offline-7 or (R3: pepper widened, melon formed) offline-9
    assert all(q in CLIMATE_QUANTITIES for q in PLANT_OUT)


def test_every_planting_out_value_has_a_source():
    values = [v for v in REGISTRY.registry_values if v.quantity in PLANT_OUT]
    assert values
    for value in values:
        assert value.registry_version in ("offline-7", "offline-9"), value.id
        assert value.unit == "degC" and value.growing_method == "planting_out", value.id
        assert value.source_value_ids and value.rationale, value.id
        for sv_id in value.source_value_ids:
            sv = SVS[sv_id]
            assert sv.quantity is value.quantity, sv_id
            assert sv.original_unit in ("degC", "degF"), sv_id
            source = SOURCES[sv.source_id]
            assert source.retrieved_on is not None and source.url.startswith("https://"), sv_id
            assert sv.note and sv.minimum is not None and sv.maximum is not None, sv_id
        assert min(SVS[i].minimum for i in value.source_value_ids) == value.minimum
        assert max(SVS[i].maximum for i in value.source_value_ids) == value.maximum
        if value.minimum != value.maximum and len(value.source_value_ids) > 1:  # a single source's own range (melon, R3) needs no span text
            assert "not an average" in value.rationale, value.id


def test_tomato_has_a_planting_out_night_minimum_and_soil_minimum():
    glob = _global()
    values = climate_values(glob, glob.get(Crop, TOMATO))
    (night,) = values[Quantity.PLANT_OUT_NIGHT_MIN]
    assert night.field == "plant_out_night_min.planting_out"
    assert (night.minimum, night.maximum) == (10.0, 15.6)  # RHS 10 degC .. Penn State 60 F, a range, not an average
    assert len(night.sources) == 2 and night.sources[0].original_unit in ("degC", "degF")
    (soil,) = values[Quantity.PLANT_OUT_SOIL_MIN]
    assert (soil.minimum, soil.maximum) == (15.6, 15.6)  # Cornell and UMD: 60 F
    # the raising value is a different quantity and stays untouched
    assert Quantity.NIGHT_TEMPERATURE_MIN in values


def test_planting_out_nights_are_below_the_raising_night():
    glob = _global()
    for crop_id in (TOMATO, "crop:capsicum_annuum", "crop:cucumis_sativus", "crop:solanum_melongena"):
        values = climate_values(glob, glob.get(Crop, crop_id))
        (night,) = values[Quantity.PLANT_OUT_NIGHT_MIN]
        assert night.minimum < 18.3, crop_id  # not the greenhouse seedling value


def test_frost_rule_is_a_sourced_trait_without_a_number():
    for crop_id in (TOMATO, "crop:capsicum_annuum", "crop:capsicum_chinense", "crop:solanum_melongena", "crop:cucumis_sativus",
                    "crop:phaseolus_vulgaris", "crop:lactuca_sativa"):
        traits = traits_for(CROPS[crop_id], kind=CropTraitKind.PLANT_OUT_FROST_RULE)
        assert traits, crop_id
        for trait in traits:
            assert trait.source_id in SOURCES and trait.note, crop_id
            assert trait.value in {v.value for v in PlantOutFrostRule}
    tomato = {t.value for t in traits_for(CROPS[TOMATO], kind=CropTraitKind.PLANT_OUT_FROST_RULE)}
    assert tomato == {"after_last_frost"}
    lettuce = traits_for(CROPS["crop:lactuca_sativa"], kind=CropTraitKind.PLANT_OUT_FROST_RULE)
    assert lettuce[0].value == "before_last_frost"


def test_crops_without_a_planting_out_source_keep_no_value():
    for crop_id in ("crop:fragaria_ananassa", "crop:lactuca_sativa", "crop:thymus_vulgaris"):
        assert not any(v.crop_id == crop_id and v.quantity in PLANT_OUT for v in REGISTRY.registry_values), crop_id

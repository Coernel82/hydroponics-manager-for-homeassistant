"""Stage R-int: the research of 2026-10-26 in the registry (offline-5) and how the new values are reached.

Names checked against GRIN and the Catalogue of Life (developer decision 38), BMEL per-capita values with their
attribution, traits with sources (propagation, growing systems, support, life cycle, harvest mode, pollination,
recommendations), new crop values (productive years, regrowth and succession interval, plant spacing), plants per slot by
growing system and sourced care intervals.
"""

from __future__ import annotations

import copy
import dataclasses
import json
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.care_defaults import DEVELOPER_DEFAULT, care_interval
from custom_components.hydroponics_manager.core.crop_values import care_intervals, effective_crop, system_values, traits_for
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.crops import (
    CROP_VALUE_FIELDS,
    TRAIT_VALUES,
    CareRule,
    Crop,
    CropTraitKind,
    CropVariety,
    GrowthForm,
    Quantity,
    RegistryValue,
)
from custom_components.hydroponics_manager.core.model.planting import Planting, PlantingEvent, PlantingEventKind
from custom_components.hydroponics_manager.core.model.reminder import Reminder, ReminderTrigger, TriggerKind
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.registry.loader import OFFLINE_REGISTRY_PATH, load_offline_registry
from custom_components.hydroponics_manager.core.registry.merge import refresh_registry_fields
from custom_components.hydroponics_manager.core.registry.schema import validate_registry_document
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.serde import to_dict
from custom_components.hydroponics_manager.core.status import ResultStatus

REGISTRY = load_offline_registry()
CROPS = {c.id: c for c in REGISTRY.crops}
RVS = {v.id: v for v in REGISTRY.registry_values}
SVS = {v.id: v for v in REGISTRY.source_values}
SOURCES = {s.id: s for s in REGISTRY.sources}
NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


def _global() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    for item in (*REGISTRY.crops, *REGISTRY.varieties, *REGISTRY.sources, *REGISTRY.source_values, *REGISTRY.registry_values):
        glob.add(item.__class__(**{f: getattr(item, f) for f in item.__dataclass_fields__}))
    return glob


def _variety(crop_id: str, name: str) -> CropVariety:
    return next(v for v in REGISTRY.varieties if v.crop_id == crop_id and v.name == name)


# --- release, names (developer decision 38) -------------------------------------------------------------------------


def test_release_offline_5_keeps_every_earlier_id():
    assert REGISTRY.version == "offline-11"  # W3-F1 crop temperatures, W3-F3a planting-out thresholds, R2/R3/R4 the checked research; offline-5 ids are all kept (below)
    assert len(REGISTRY.crops) == 49  # stage R-int filled the 34 crops and added none; stage R2 added 15 (test_stage_r2)
    document = json.loads(OFFLINE_REGISTRY_PATH.read_text(encoding="utf-8"))
    assert validate_registry_document(document) == []
    for key in ("strawberry_albion", "tomato_campari", "lettuce_rex", "tomato_red_robin"):
        assert f"variety:{key}" in {v.id for v in REGISTRY.varieties}


def test_botanical_names_checked_at_grin_and_the_catalogue_of_life():
    rosemary = CROPS["crop:salvia_rosmarinus"]
    assert rosemary.scientific_name == "Salvia rosmarinus" and "Rosmarinus officinalis" in rosemary.former_scientific_names
    assert rosemary.common_names_de[0] == "Rosmarin"
    assert "GRIN Taxonomy" in rosemary.registry_note and "Catalogue of Life" in rosemary.registry_note
    assert rosemary.registry_note.startswith("Scientific name and common names: Wikidata Q")  # the earlier source stays first
    kale = CROPS["crop:brassica_oleracea_sabellica"]
    assert kale.name == "Curly kale" and kale.common_names_de[0] == "Grünkohl" and "curly kale" in kale.common_names_en
    assert "kale" not in {n.casefold() for n in kale.common_names_en}  # GRIN gives the plain name to var. viridis
    assert "Brassica oleracea var. acephala" in kale.former_scientific_names  # former names stay
    pak_choi = CROPS["crop:brassica_rapa_chinensis"]
    assert {"pak-choi", "bok-choy"} <= set(pak_choi.common_names_en) and "Chinakohl" not in pak_choi.common_names_de
    rocket = CROPS["crop:eruca_vesicaria_sativa"]
    assert rocket.common_names_de[0] == "Rukola" and "Garten-Senfrauke" in rocket.common_names_de
    assert "weiße Minze" in CROPS["crop:mentha_piperita"].common_names_de


# --- BMEL ----------------------------------------------------------------------------------------------------------


def test_bmel_per_capita_years_with_the_exact_attribution():
    for source_id in ("source:bmel_4040500", "source:bmel_4040800"):
        note = SOURCES[source_id].license_note
        assert "'Quelle: BLE (624).'" in note and "Ernährung und Heimat" in note and "not covered by the MIT licence" in note
    years = sorted(v.id for v in REGISTRY.source_values if v.crop_id == "crop:solanum_lycopersicum" and v.quantity is Quantity.PER_CAPITA_CONSUMPTION
                   and v.source_id == "source:bmel_4040500")  # fmt: skip
    assert years == [f"sv:tomato_per_capita_{y}" for y in ("2021", "2122", "2223", "2324", "2425")]
    tomato_2021 = SVS["sv:tomato_per_capita_2021"]
    assert (tomato_2021.original_minimum, tomato_2021.original_unit) == (31.92, "kg/person/year")
    assert tomato_2021.minimum == pytest.approx(31.92 * 7 / 365.25, abs=1e-4)
    # the registry value stays the latest year (suggestions unchanged); onion has its own row now
    assert RVS["rv:tomato_per_capita"].source_value_ids == ("sv:tomato_per_capita_2425",)
    assert RVS["rv:onion_per_capita"].minimum == pytest.approx(10.71 * 7 / 365.25, abs=1e-4)
    # group rows are never a value of one crop: kale, corn salad, rockets and radish have no per-capita value
    for crop_id in ("crop:brassica_oleracea_sabellica", "crop:valerianella_locusta", "crop:eruca_vesicaria_sativa", "crop:diplotaxis_tenuifolia",
                    "crop:raphanus_sativus"):
        assert not any(v.crop_id == crop_id and v.quantity is Quantity.PER_CAPITA_CONSUMPTION for v in REGISTRY.source_values), crop_id
    # the bean row stays a source value only (the species is an assumption)
    assert not any(v.crop_id == "crop:phaseolus_vulgaris" and v.quantity is Quantity.PER_CAPITA_CONSUMPTION for v in REGISTRY.registry_values)


def test_portions_for_every_crop_with_the_specific_amounts_first():
    glob = _global()
    portion = {c.id: effective_crop(glob, c).crop.portion_size for c in glob.list(Crop)}
    # every crop up to offline-7 has one; the 15 crops of stage R2 have no sourced portion yet and stay unknown (never invented)
    new = {c.id for c in glob.list(Crop) if any(v.crop_id == c.id for v in REGISTRY.source_values if v.id.startswith("sv:r2_"))
           and not any(v.crop_id == c.id for v in REGISTRY.source_values if not v.id.startswith("sv:r2_"))}
    new |= {c.id for c in glob.list(Crop) if not any(v.crop_id == c.id for v in REGISTRY.source_values)}
    assert len(new) == 15
    assert all(value is not None for crop_id, value in portion.items() if crop_id not in new)
    assert all(portion[crop_id] is None for crop_id in new)
    assert portion["crop:allium_schoenoprasum"] == pytest.approx(0.004)  # herbs: the US reference amount (assumption)
    assert portion["crop:capsicum_chinense"] == pytest.approx(0.030) and portion["crop:allium_fistulosum"] == pytest.approx(0.030)
    assert portion["crop:spinacia_oleracea"] == pytest.approx(0.110) and portion["crop:capsicum_annuum"] == pytest.approx(0.110)


# --- traits ----------------------------------------------------------------------------------------------------------


def test_every_trait_has_a_source_and_a_value_of_its_kind():
    names = {(v.crop_id, v.name) for v in REGISTRY.varieties}
    count = 0
    for crop in REGISTRY.crops:
        for trait in crop.traits:
            count += 1
            assert trait.source_id in SOURCES, (crop.id, trait)
            assert trait.value in {item.value for item in TRAIT_VALUES[trait.kind]}, (crop.id, trait)
            assert (trait.rating is not None) == (trait.kind is CropTraitKind.GROWING_SYSTEM), (crop.id, trait)
            assert trait.variety is None or (crop.id, trait.variety) in names, (crop.id, trait)
    assert count > 200


def test_core_crop_traits_for_the_planting_assistant():
    chives, cucumber, tomato = CROPS["crop:allium_schoenoprasum"], CROPS["crop:cucumis_sativus"], CROPS["crop:solanum_lycopersicum"]
    assert {t.value for t in traits_for(chives, kind=CropTraitKind.PROPAGATION)} == {"seed", "young_plant", "division"}
    assert {t.value for t in traits_for(chives, kind=CropTraitKind.LIFE_CYCLE)} == {"perennial"}
    assert {t.value for t in traits_for(cucumber, kind=CropTraitKind.POLLINATION)} >= {"not_needed", "avoid"}
    assert {t.value for t in traits_for(cucumber, kind=CropTraitKind.SUPPORT)} == {"trellis"}
    strawberry = CROPS["crop:fragaria_ananassa"]
    assert {"frigo_plant", "young_plant", "runners"} <= {t.value for t in traits_for(strawberry, kind=CropTraitKind.PROPAGATION)}
    assert any(t.value == "tower" and t.rating.value == "recommended" for t in traits_for(strawberry, kind=CropTraitKind.GROWING_SYSTEM))
    # a trait limited to a growth form holds for varieties of that form only; a variety's own trait only for it
    bucket = [t for t in traits_for(tomato, kind=CropTraitKind.GROWING_SYSTEM) if t.value == "bucket" and t.growth_forms]
    assert bucket and bucket[0].growth_forms == (GrowthForm.INDETERMINATE,)
    trust, robin = _variety(tomato.id, "Trust"), _variety(tomato.id, "Red Robin")
    assert any(t.value == "bucket" and t.growth_forms for t in traits_for(tomato, trust, CropTraitKind.GROWING_SYSTEM))
    assert not any(t.value == "bucket" and t.growth_forms for t in traits_for(tomato, robin, CropTraitKind.GROWING_SYSTEM))
    assert not any(t.variety for t in traits_for(tomato, robin))
    tumbling = _variety(tomato.id, "Tumbling Tom Red")
    assert any(t.variety == "Tumbling Tom Red" and t.value == "pot" for t in traits_for(tomato, tumbling))
    assert tumbling.growth_form is GrowthForm.DETERMINATE and tumbling.provenance["growth_form"].source_id == "source:lwg_2103_sorten"
    suckering = next(r for r in tomato.care_rules if r.key == "suckering")
    assert suckering.growth_forms == (GrowthForm.INDETERMINATE,) and suckering.interval_days is None


def test_recommended_varieties_with_traits():
    katrina = _variety("crop:cucumis_sativus", "Katrina")
    assert katrina.hydroponic_suitability.value == "recommended" and katrina.provenance["hydroponic_suitability"].evidence_level.value == "vendor"
    # a garden variety list is no hydroponic statement: the varieties carry a recommendation trait instead
    printo = _variety("crop:cucumis_sativus", "Printo")
    assert printo.hydroponic_suitability is None
    recommended = {(t.variety, t.value) for t in CROPS["crop:cucumis_sativus"].traits if t.kind is CropTraitKind.RECOMMENDATION}
    assert {("Printo", "hobby"), ("Printo", "protected"), ("Iznik", "hobby")} <= recommended
    assert _variety("crop:fragaria_ananassa", "Elan").flowering_type.value == "day_neutral"
    assert _variety("crop:fragaria_ananassa", "Ostara").flowering_type.value == "everbearing"
    assert {"Dolores", "Polyvert", "Polyup", "Staro", "Marlau"} <= {v.name for v in REGISTRY.varieties if v.crop_id == "crop:allium_schoenoprasum"}
    assert all(v.growth_height_m is None and not v.phases for v in REGISTRY.varieties)


# --- crop values, systems, care intervals -------------------------------------------------------------------------------


def test_new_crop_values_come_from_the_registry_and_own_values_win():
    glob = _global()
    assert {"productive_years", "regrowth_interval_days", "succession_interval_days", "plant_spacing_m"} <= set(CROP_VALUE_FIELDS)
    strawberry = effective_crop(glob, glob.get(Crop, "crop:fragaria_ananassa"))
    assert strawberry.crop.productive_years == 2 and strawberry.origins["productive_years"].registry_value_ids == ("rv:strawberry_productive_years",)
    chives = effective_crop(glob, glob.get(Crop, "crop:allium_schoenoprasum"))
    assert chives.crop.regrowth_interval_days == pytest.approx(35)  # midpoint of 28 to 42 days
    assert "midpoint of the range 28 to 42 d" in chives.origins["regrowth_interval_days"].assumption()
    assert chives.crop.seasonal.harvest_months == ()  # garden months only: no registry harvest months (stage P1 rule)
    lettuce = effective_crop(glob, glob.get(Crop, "crop:lactuca_sativa"))
    assert lettuce.crop.succession_interval_days == 14
    own = dataclasses.replace(glob.get(Crop, "crop:fragaria_ananassa"), productive_years=3.0)
    assert effective_crop(glob, own).crop.productive_years == 3.0
    with pytest.raises(ValidationFailed):  # a negative own value is refused like every crop value
        dataclasses.replace(own, plant_spacing_m=-1.0).validate()


def test_strawberry_variety_values_and_the_everbearing_harvest_duration():
    glob = _global()
    crop = glob.get(Crop, "crop:fragaria_ananassa")
    karima = effective_crop(glob, crop, "variety:strawberry_karima")
    assert karima.crop.piece_weight == pytest.approx(0.0135) and karima.crop.expected_yield_per_plant == pytest.approx((1.075 + 1.275) / 2)
    assert karima.crop.harvest_duration_days == pytest.approx((147 + 174) / 2)  # everbearing: the remontant trials hold
    albion = effective_crop(glob, crop, "variety:strawberry_albion")
    assert albion.crop.harvest_duration_days is None and albion.restricted["harvest_duration_days"] == ("everbearing",)
    elsanta = effective_crop(glob, crop, "variety:strawberry_elsanta")
    assert elsanta.crop.harvest_duration_days == 35  # the single-cropping variety has its own value


def test_plants_per_slot_by_growing_system():
    glob = _global()
    tomato = system_values(glob, glob.get(Crop, "crop:solanum_lycopersicum"))
    assert {k: o.value for k, o in tomato.items()} == {"bucket": 2, "slab": 2}
    assert tomato["bucket"].sources[0].source_id == "source:cropking_dutch_bucket"
    assert {k: o.value for k, o in system_values(glob, glob.get(Crop, "crop:cucumis_sativus")).items()} == {"bucket": 2}
    # towers: the sources count plants per stacked pot, not per planting position, so no tower value (unknown)
    assert "tower" not in system_values(glob, glob.get(Crop, "crop:fragaria_ananassa"))
    # a variety value replaces the crop-wide value of its system
    glob.add(RegistryValue(id="rv:test_trust_bucket", crop_id="crop:solanum_lycopersicum", variety_id="variety:tomato_trust",
                           quantity=Quantity.PLANTS_PER_SLOT, minimum=1, maximum=1, unit="plants", growing_method="bucket",
                           source_value_ids=("sv:solanum_lycopersicum_plants_per_slot_cropking_dutch_bucket",), rationale="test"))
    trust = system_values(glob, glob.get(Crop, "crop:solanum_lycopersicum"), "variety:tomato_trust")
    assert trust["bucket"].value == 1 and trust["slab"].value == 2


def test_sourced_care_intervals_win_over_developer_defaults():
    glob = _global()
    chives = glob.get(Crop, "crop:allium_schoenoprasum")
    sourced = care_intervals(glob, chives)
    assert sourced["harvest"].value == pytest.approx(35) and sourced["division"].value == pytest.approx((730 + 1095) / 2)
    harvest = next(r for r in chives.care_rules if r.key == "harvest")
    assert care_interval(chives.id, harvest, sourced["harvest"].value) == (pytest.approx(35), "registry")
    assert care_interval(chives.id, harvest) == (7.0, DEVELOPER_DEFAULT)  # without the sourced value: the default
    own = CareRule(key="harvest", text="mine", interval_days=10.0)
    assert care_interval(chives.id, own, 35.0) == (10.0, "own")  # an own interval wins
    cucumber = glob.get(Crop, "crop:cucumis_sativus")
    assert care_intervals(glob, cucumber)["leaf_removal"].value == 7
    for value in REGISTRY.registry_values:  # every sourced interval names a care rule of its crop
        if value.quantity is Quantity.CARE_INTERVAL:
            assert value.care_rule in {r.key for r in CROPS[value.crop_id].care_rules}, value.id


def test_phase_task_uses_the_sourced_interval():
    entry, glob = Repository(ENTRY_KINDS), _global()
    module = ALL_MODULES["F"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    planting = entry.add(Planting(name="Chives", crop_id="crop:allium_schoenoprasum"))
    entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.PHASE_CHANGE, phase_id="harvest", time=NOW - timedelta(days=60)))
    entry.add(Reminder(name="cut", trigger=ReminderTrigger(kind=TriggerKind.PHASE, crop_id="crop:allium_schoenoprasum", phase_id="harvest",
                                                           care_rule="harvest"), last_done=NOW - timedelta(days=10)))  # fmt: skip
    result = module.derive_phase_tasks(planting.id, NOW)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value[0].due == NOW - timedelta(days=10) + timedelta(days=35)  # sourced 28 to 42 days, not the default 7
    assert any("rv:chives_care_harvest" in a for a in result.assumptions)


def test_tomato_ph_read_at_the_source():
    ph = RVS["rv:tomato_ph"]
    # UF/IFAS 5.8-6.2 read at the source; stage R2 widened it by the checked Alabama Extension range 5.5-6.5 (a span, no average)
    assert (ph.minimum, ph.maximum) == (5.5, 6.5)
    assert ph.source_value_ids == ("sv:solanum_lycopersicum_ph_uf_cv216", "sv:r2_fg109_solanum_lycopersicum_ph", "sv:r2_tz038_solanum_lycopersicum_ph")  # R4: UKY 5.5-6.0, range unchanged
    old = next(v for v in REGISTRY.source_values if v.source_id == "source:okstate_ec_ph" and v.crop_id == "crop:solanum_lycopersicum"
               and v.quantity is Quantity.PH)  # fmt: skip
    assert "deviating" in {m.value for m in old.validation_marks}


# --- merge and schema -----------------------------------------------------------------------------------------------------


def test_a_stored_override_gets_the_traits_of_the_release():
    shipped = to_dict(CROPS["crop:allium_schoenoprasum"])
    stored = {k: v for k, v in shipped.items() if k != "traits"}  # changed by the user in an earlier version (no traits)
    stored["care_rules"] = [{"key": "mine", "text": "own", "interval_days": 5, "source_id": None, "note": ""}]
    stored["regrowth_interval_days"] = 21.0
    merged = refresh_registry_fields("Crop", stored, shipped)
    assert merged["traits"] == shipped["traits"] and merged["regrowth_interval_days"] == 21.0
    assert [r["key"] for r in merged["care_rules"]] == [*(r["key"] for r in shipped["care_rules"]), "mine"]


def test_schema_checks_traits_care_rules_and_systems():
    document = json.loads(OFFLINE_REGISTRY_PATH.read_text(encoding="utf-8"))
    bad = copy.deepcopy(document)
    index = next(i for i, c in enumerate(bad["crops"]) if c["id"] == "crop:allium_schoenoprasum")
    traits = bad["crops"][index]["traits"]
    traits[0]["value"] = "rocket science"
    traits[1]["rating"] = "suited"  # not a growing system
    traits[2]["source_id"] = "source:nope"
    traits[3]["variety"] = "No such variety"
    values = bad["registry_values"]
    care = next(i for i, v in enumerate(values) if v["id"] == "rv:chives_care_harvest")
    values[care]["care_rule"] = "no_such_rule"
    other = next(i for i, v in enumerate(values) if v["id"] == "rv:chives_propagation")
    values[other]["care_rule"] = "harvest"
    slot = next(i for i, v in enumerate(values) if v["id"] == "rv:tomato_plants_per_slot_bucket")
    values[slot]["growing_method"] = "Dutch bucket"
    codes = {(p.path, p.code) for p in validate_registry_document(bad)}
    assert (f"crops[{index}].traits[0].value", "invalid_trait_value") in codes
    assert (f"crops[{index}].traits[1].rating", "rating_not_allowed") in codes
    assert (f"crops[{index}].traits[2].source_id", "unknown_reference") in codes
    assert (f"crops[{index}].traits[3].variety", "unknown_reference") in codes
    assert (f"registry_values[{care}].care_rule", "unknown_reference") in codes
    assert (f"registry_values[{other}].care_rule", "care_rule_not_allowed") in codes
    assert (f"registry_values[{slot}].growing_method", "growing_system_required") in codes
    missing = copy.deepcopy(document)
    value = next(v for v in missing["registry_values"] if v["id"] == "rv:chives_care_harvest")
    value["care_rule"] = ""
    position = missing["registry_values"].index(value)
    assert (f"registry_values[{position}].care_rule", "care_rule_required") in {(p.path, p.code) for p in validate_registry_document(missing)}
    unrated = copy.deepcopy(document)
    crop = next(c for c in unrated["crops"] if c["id"] == "crop:cucumis_sativus")
    position = next(i for i, t in enumerate(crop["traits"]) if t["kind"] == "growing_system")
    crop["traits"][position]["rating"] = None
    where = unrated["crops"].index(crop)
    assert (f"crops[{where}].traits[{position}].rating", "rating_required") in {(p.path, p.code) for p in validate_registry_document(unrated)}

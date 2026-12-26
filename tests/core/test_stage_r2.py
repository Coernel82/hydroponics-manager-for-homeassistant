"""Stage R2: import of the verified ChatGPT research into the offline registry (offline-8; stages R3 and R4 added offline-9 and offline-10 on top).

Only values with the verdict ``verified`` are source values (one owner exception: the cucumber DLI "30 or greater" as a
lower bound). Values the verification names a trial setting or result, an observed condition, microgreens only, soil culture
or a self-contradictory source carry that ``context`` and never form a registry value. New quantities (nutrient element
targets as recipes, germination optimum, night optimum, heat stress, root zone, VPD, plants per m2), 15 new crops and the
traits of checked sources. The import tool is ``tools/import_research.py``; this test reads only the verdict files (JSON).
The five R2 groups are tested here; the group LUECKEN (ids ``sv:r2_lk...``, stage R3) in ``test_stage_r3.py``.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from custom_components.hydroponics_manager.core.crop_values import CLIMATE_QUANTITIES, climate_values, effective_crop, nutrient_recipes
from custom_components.hydroponics_manager.core.model.crops import (
    NUTRIENT_QUANTITIES,
    Crop,
    CropTraitKind,
    FrostSensitivity,
    Quantity,
    ValueContext,
)
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.registry.schema import validate_registry_document
from custom_components.hydroponics_manager.core.repository import GLOBAL_KINDS, Repository

REGISTRY = load_offline_registry()
CROPS = {c.id: c for c in REGISTRY.crops}
SVS = {v.id: v for v in REGISTRY.source_values}
RVS = {v.id: v for v in REGISTRY.registry_values}
SOURCES = {s.id: s for s in REGISTRY.sources}
INCOMING = Path(__file__).resolve().parents[2] / "docs" / "research" / "incoming"
GROUPS = {"fg": "FRUCHTGEMUESE", "bg": "BLATTGEMUESE", "kr": "KRAEUTER", "wz": "WURZEL_ZWIEBEL", "nk": "NEUE_KULTUREN"}  # stage R2 (LUECKEN: test_stage_r3)
R2_ID = re.compile(r"^sv:r2_(fg|bg|kr|wz|nk)(\d{3})_")
LOWER_BOUND = "sv:r2_fg151_cucumis_sativus_dli"  # verdict mismatch: "DLI 30 or greater", imported as a minimum only
ALREADY_PRESENT = {("fg", 183), ("fg", 192), ("fg", 193)}  # BZfE harvest windows the registry already had
NEW_CROPS = {
    "crop:cucurbita_pepo", "crop:cucumis_melo", "crop:pisum_sativum", "crop:brassica_oleracea_gongylodes",
    "crop:brassica_rapa_nipposinica", "crop:brassica_rapa_narinosa", "crop:cichorium_endivia", "crop:apium_graveolens_dulce",
    "crop:anthriscus_cerefolium", "crop:nasturtium_officinale", "crop:physalis_peruviana", "crop:brassica_oleracea_italica",
    "crop:helianthus_annuus", "crop:zingiber_officinale", "crop:ipomoea_aquatica",
}  # fmt: skip
R2_SVS = [v for v in REGISTRY.source_values if v.id.startswith("sv:r2_") and not v.id.startswith(("sv:r2_lk", "sv:r2_tz", "sv:r2_tk", "sv:r2_tb", "sv:r2_tf"))]
R2_RVS = [v for v in REGISTRY.registry_values if v.id.startswith("rv:r2_") and v.registry_version == "offline-8"]  # formed by stage R2 only


def _verdicts(prefix: str) -> list[dict]:
    return json.loads((INCOMING / f"hm_research_{GROUPS[prefix]}.verdicts.json").read_text(encoding="utf-8"))


def _global() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    for item in (*REGISTRY.crops, *REGISTRY.varieties, *REGISTRY.sources, *REGISTRY.source_values, *REGISTRY.registry_values):
        glob.add(item.__class__(**{f: getattr(item, f) for f in item.__dataclass_fields__}))
    return glob


def test_registry_version_and_counts():
    assert REGISTRY.version == "offline-11"  # stage R3 (LUECKEN, offline-9) and R4 (TOLERANZ, offline-10) on top of the offline-8 import
    assert len(R2_SVS) == 473  # 161 + 130 + 70 + 28 + 84 verified values (3 BZfE windows were already in the registry)
    assert len(REGISTRY.crops) == 49 and NEW_CROPS <= set(CROPS)
    assert len(R2_RVS) == 178


def test_every_imported_value_was_verified_and_has_a_checked_source():
    verdicts = {prefix: _verdicts(prefix) for prefix in GROUPS}
    imported: set[tuple[str, int]] = set()
    for value in R2_SVS:
        prefix, index = R2_ID.match(value.id).groups()  # type: ignore[union-attr]
        verdict = verdicts[prefix][int(index)]
        assert verdict["value_index"] == int(index)
        imported.add((prefix, int(index)))
        marks = {m.value for m in value.validation_marks}
        assert {"source_checked", "taken_over"} <= marks, value.id
        if value.id == LOWER_BOUND:
            assert verdict["verdict"] == "mismatch" and value.minimum == 30 and value.maximum is None and "deviating" in marks
        else:
            assert verdict["verdict"] == "verified", value.id  # no mismatch, not_checked or unreachable value
        source = SOURCES[value.source_id]
        assert source.url.startswith("https://") and source.retrieved_on is not None, value.id
        assert value.note and value.unit, value.id
    for prefix in GROUPS:  # every verified value is in the registry (imported now or already there)
        verified = {(prefix, v["value_index"]) for v in _verdicts(prefix) if v["verdict"] == "verified"}
        assert verified - imported == {k for k in ALREADY_PRESENT if k[0] == prefix}, prefix


def test_the_ginger_humidity_target_is_held_back():
    assert not any(v.id.startswith("sv:r2_nk160_") for v in R2_SVS)  # verdict mismatch: a target that was not reached
    assert not any(LOWER_BOUND in v.source_value_ids for v in REGISTRY.registry_values)  # a lower bound forms nothing


def test_context_values_never_form_a_registry_value():
    flagged = {v.id for v in R2_SVS if v.context}
    assert len(flagged) == 202
    for value in REGISTRY.registry_values:
        assert not flagged & set(value.source_value_ids), value.id
        if value.registry_version == "offline-8":
            assert any(not SVS[i].context for i in value.source_value_ids), value.id
            if value.minimum != value.maximum and len(value.source_value_ids) > 1:
                assert "not an average" in value.rationale, value.id
    contexts = Counter(c for v in R2_SVS for c in v.context)
    assert contexts[ValueContext.EXPERIMENT_SETTING] and contexts[ValueContext.EXPERIMENT_RESULT] and contexts[ValueContext.MICROGREENS]
    trial = SVS["sv:r2_kr060_ocimum_basilicum_ec"]  # Currey/Litvin: EC held at 1.5 in the trial
    assert trial.context == (ValueContext.EXPERIMENT_SETTING,) and trial.basis.value == "ec_total"
    spinach = SVS["sv:r2_bg070_spinacia_oleracea_root_zone_temperature_optimum"]
    assert spinach.context == (ValueContext.SOURCE_INCONSISTENT,)
    for crop_id in ("crop:brassica_oleracea_italica", "crop:helianthus_annuus"):  # microgreens only: no target
        assert not any(v.crop_id == crop_id and v.registry_version == "offline-8" for v in REGISTRY.registry_values), crop_id  # TC-R added temperature values later
        assert all(ValueContext.MICROGREENS in v.context for v in R2_SVS if v.crop_id == crop_id)
        assert "microgreens" in CROPS[crop_id].registry_note


def test_new_crops_load_with_names_from_their_source():
    glob = _global()
    for crop_id in NEW_CROPS:
        crop = CROPS[crop_id]
        assert crop.group is not None and crop.common_names_de and crop.common_names_en and crop.from_registry, crop_id
        assert crop.registry_note.startswith("Scientific name and common names: Wikidata Q"), crop_id
        assert crop.climate.air_temperature_min is None and crop.phases == (), crop_id  # numbers live in registry values
        effective_crop(glob, crop)  # loads and resolves
    assert CROPS["crop:brassica_rapa_narinosa"].common_names_de == ("Tatsoi",)  # no Wikidata common name: research file
    assert "research file" in CROPS["crop:brassica_rapa_narinosa"].registry_note
    zucchini = effective_crop(glob, CROPS["crop:cucurbita_pepo"])
    assert zucchini.crop.plant_spacing_m == 0.8 and zucchini.origins["plant_spacing_m"].origin == "registry"
    assert not any(v.crop_id == "crop:ipomoea_aquatica" for v in R2_SVS)  # no value of stage R2 could be checked (TC-R added temperatures later)


def test_nutrient_recipes_are_complete_per_crop_stage_and_system():
    glob = _global()
    recipes = {r.group_id: r for r in nutrient_recipes(glob, "crop:solanum_lycopersicum")}
    early = next(r for r in recipes.values() if r.stage == "vegetative" and r.source_id == "source:uf_cv216")
    late = next(r for r in recipes.values() if r.stage == "flowering_fruiting" and r.source_id == "source:uf_cv216")
    assert len(early.elements) == 12 and early.context == ()  # N P K Ca Mg S Fe Cu Mn Zn B Mo of one table column
    assert early.elements["nutrient_n"] == (70.0, 70.0) and late.elements["nutrient_n"] == (150.0, 150.0)
    assert "Hochmuth" in early.name
    basil = nutrient_recipes(glob, "crop:ocimum_basilicum")
    assert basil and all("experiment_setting" in r.context for r in basil)  # a trial solution, no recommendation
    assert not any(v.crop_id == "crop:ocimum_basilicum" and v.quantity in NUTRIENT_QUANTITIES for v in REGISTRY.registry_values)
    n_late = RVS["rv:r2_solanum_lycopersicum_nutrient_n_flowering_fruiting"]
    assert (n_late.minimum, n_late.maximum, n_late.unit, n_late.growing_method) == (150.0, 150.0, "mg/L", "flowering_fruiting")


def test_new_temperatures_are_climate_values_with_stage_and_sources():
    for quantity in (Quantity.GERMINATION_TEMPERATURE_OPTIMUM, Quantity.NIGHT_TEMPERATURE_OPTIMUM, Quantity.HEAT_STRESS_MAX,
                     Quantity.ROOT_ZONE_TEMPERATURE_OPTIMUM):  # fmt: skip
        assert quantity in CLIMATE_QUANTITIES
    glob = _global()
    values = climate_values(glob, glob.get(Crop, "crop:cucumis_sativus"))
    (germination,) = values[Quantity.GERMINATION_TEMPERATURE_OPTIMUM]
    assert (germination.minimum, germination.maximum) == (21.1, 27.8)  # Iowa, LWG, Alaska seeded and seedless: a span
    assert len(germination.sources) == 4 and "not an average" in germination.rationale
    strawberry = climate_values(glob, glob.get(Crop, "crop:fragaria_ananassa"))
    (night,) = strawberry[Quantity.NIGHT_TEMPERATURE_OPTIMUM]
    assert night.field == "night_temperature_optimum.flowering_fruiting" and (night.minimum, night.maximum) == (12.8, 12.8)
    assert Quantity.NIGHT_TEMPERATURE_MIN not in strawberry  # an optimum is not a minimum
    for value in REGISTRY.registry_values:
        if value.quantity in CLIMATE_QUANTITIES:
            assert all(SVS[i].original_unit in ("degC", "degF") for i in value.source_value_ids), value.id


def test_harvest_months_field_windows_stay_source_values():
    field = [v for v in R2_SVS if v.quantity is Quantity.HARVEST_MONTHS and v.growing_method == "outdoor"]
    assert len(field) == 17
    assert not any(v.quantity is Quantity.HARVEST_MONTHS and v.growing_method == "outdoor" for v in REGISTRY.registry_values)
    gala = RVS["rv:r2_valerianella_locusta_harvest_months_protected_gala"]
    assert gala.variety_id == "variety:r2_valerianella_locusta_gala" and (gala.minimum, gala.maximum) == (1, 12)
    document = {"version": "x", "crops": [{"id": "crop:a", "scientific_name": "A a"}], "source_values": [],
                "registry_values": [{"id": "rv:a", "crop_id": "crop:a", "quantity": "harvest_months", "minimum": 5, "maximum": 9,
                                     "growing_method": "outdoor"}]}  # fmt: skip
    assert "outdoor_window_not_a_registry_value" in {p.code for p in validate_registry_document(document)}


def test_traits_of_checked_sources():
    r2 = [(c.id, t) for c in REGISTRY.crops for t in c.traits if t.note.startswith("[R2] ")]
    assert len(r2) == 63 + 12 + 16  # stage R2, the 12 traits of stage R3 and the 16 salt classes of stage R4 (same marker)
    for crop_id, trait in r2:
        assert trait.source_id in SOURCES and SOURCES[trait.source_id].url.startswith("https://"), crop_id
    day_length = {(c, t.value) for c, t in r2 if t.kind is CropTraitKind.DAY_LENGTH_RESPONSE}
    assert ("crop:spinacia_oleracea", "long_day") in day_length and ("crop:fragaria_ananassa", "neutral") in day_length
    glob = _global()
    basil = effective_crop(glob, glob.get(Crop, "crop:ocimum_basilicum"))
    assert basil.crop.climate.frost_sensitivity is FrostSensitivity.SENSITIVE  # LWG: light frost already harms it
    varieties = {(v.crop_id, v.name) for v in REGISTRY.varieties}
    assert ("crop:cucurbita_pepo", "Partenon") in varieties and ("crop:cucumis_melo", "Albizu") in varieties


def test_coverage_table():
    """Per quantity: R2 source values, how many carry a context, and the registry values formed or widened (printed)."""
    sources = Counter(v.quantity.value for v in R2_SVS)
    flagged = Counter(v.quantity.value for v in R2_SVS if v.context)
    formed = Counter(v.quantity.value for v in R2_RVS)
    widened = Counter(
        v.quantity.value for v in REGISTRY.registry_values
        if not v.id.startswith("rv:r2_") and any(i.startswith("sv:r2_") and not i.startswith(("sv:r2_lk", "sv:r2_tz", "sv:r2_tk", "sv:r2_tb", "sv:r2_tf")) for i in v.source_value_ids)
    )  # fmt: skip
    lines = [f"{'quantity':34} {'source':>6} {'context':>7} {'formed':>6} {'widened':>7}"]
    for quantity in sorted(set(sources) | set(formed) | set(widened)):
        lines.append(f"{quantity:34} {sources[quantity]:6} {flagged[quantity]:7} {formed[quantity]:6} {widened[quantity]:7}")
    lines.append(f"{'total':34} {sum(sources.values()):6} {sum(flagged.values()):7} {sum(formed.values()):6} {sum(widened.values()):7}")
    print("\n" + "\n".join(lines))
    assert sum(sources.values()) == len(R2_SVS) and sum(formed.values()) == 178
    assert sum(widened.values()) == 29

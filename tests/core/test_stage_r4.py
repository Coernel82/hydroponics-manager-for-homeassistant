"""Stage R4: the verified research run TOLERANZ in the offline registry (offline-10), tolerance limits, mixing rules and collector datasets.

The import tool is ``tools/import_research.py`` (needs PyYAML, so it is not run here); this test reads the registry, the verdict file
and the two data files it writes. Two principles are pinned: a value for the soil saturation extract (FAO ECe) never decides whether a
nutrient solution is tolerated, and an "optimum, not a limit" value is never a limit.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core.assistant.planner import _registry_version
from custom_components.hydroponics_manager.core.fertilizer_fit import fit_dose
from custom_components.hydroponics_manager.core.mixing_rules import (
    RULES_PATH,
    general_notes,
    hint_notes,
    load_mixing_rules,
    mixing_hints,
)
from custom_components.hydroponics_manager.core.model.circuit import Fertilizer
from custom_components.hydroponics_manager.core.model.common import ValidationMark
from custom_components.hydroponics_manager.core.model.crops import (
    TOLERANCE_QUANTITIES,
    Crop,
    CropTraitKind,
    CropVariety,
    Quantity,
    RegistryValue,
    SaltToleranceClass,
    Source,
    SourceValue,
    ValueBasis,
    ValueContext,
)
from custom_components.hydroponics_manager.core.nutrient_circuit import (
    salt_tolerance_info,
    salt_tolerance_notes,
    tolerance_limits,
)
from custom_components.hydroponics_manager.core.nutrient_compromise import STATUS_NOT_TOLERATED, compromise, make_crop
from custom_components.hydroponics_manager.core.nutrient_recipes import ElementTarget, RecipeEntry
from custom_components.hydroponics_manager.core.presets.loader import load_collector_certificates, load_presets
from custom_components.hydroponics_manager.core.registry.checker import check_registry_data
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.registry.versions import newest_version, version_key
from custom_components.hydroponics_manager.core.repository import GLOBAL_KINDS, Repository

REGISTRY = load_offline_registry()
INCOMING = Path(__file__).resolve().parents[2] / "docs" / "research" / "incoming"
VERDICTS = json.loads((INCOMING / "hm_research_TOLERANZ.verdicts.json").read_text(encoding="utf-8"))
VALUE_VERDICTS = {v["value_index"]: v for v in VERDICTS if "kind" not in v}
TZ_SVS = [v for v in REGISTRY.source_values if v.id.startswith("sv:r2_tz")]
SVS = {v.id: v for v in REGISTRY.source_values}


def _glob() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    for item in (*REGISTRY.crops, *REGISTRY.varieties, *REGISTRY.sources, *REGISTRY.source_values, *REGISTRY.registry_values):
        glob.add(item.__class__(**{f: getattr(item, f) for f in item.__dataclass_fields__}))
    return glob


# ---- the import --------------------------------------------------------------------------------------------------------------


def test_version_and_counts():
    assert REGISTRY.version == "offline-11"
    assert len(TZ_SVS) == 46 and len(REGISTRY.crops) == 49
    assert len(REGISTRY.sources) == 272 and len(REGISTRY.source_values) == 1578 and len(REGISTRY.registry_values) == 567  # 238 / 1450 / 469 before the temperature groups (stage TC-R)
    assert Counter(v["verdict"] for v in VERDICTS) == {"verified": 60, "not_checked": 3}
    assert sum(1 for v in VERDICTS if v.get("kind") == "rule") == 2 and sum(1 for v in VERDICTS if v.get("kind") == "equipment") == 2


def test_only_verified_values_are_imported_and_a_general_row_of_no_crop_is_held():
    indices = {int(v.id.split("_")[1][2:]) for v in TZ_SVS}  # sv:r2_tz<index>_<crop>_<quantity>
    assert all(VALUE_VERDICTS[i]["verdict"] == "verified" for i in indices)
    assert not indices & {32, 33, 34}  # not_checked: the root zone temperatures of lettuce
    assert 37 not in indices  # the UNH pH range of "home hydroponics water" belongs to no crop of the registry: held
    for value in TZ_SVS:
        assert {ValidationMark.SOURCE_CHECKED, ValidationMark.TAKEN_OVER} <= value.validation_marks, value.id
        assert value.note and value.unit and SVS[value.id].source_id, value.id


def test_the_new_tolerance_quantities_are_defined_as_a_set():
    assert {q.value for q in TOLERANCE_QUANTITIES} == {
        "ec_threshold", "ec_slope", "ec_damage", "ph_tolerance_min", "ph_tolerance_max", "nutrient_b_max", "nutrient_mn_max",
        "nutrient_zn_max", "nutrient_cu_max", "nutrient_na_max", "nutrient_cl_max", "nh4_share_max",
    }  # fmt: skip
    from custom_components.hydroponics_manager.core.model.crops import NUTRIENT_QUANTITIES  # noqa: PLC0415

    assert not set(TOLERANCE_QUANTITIES) & set(NUTRIENT_QUANTITIES)  # limits are no recipe targets


def test_fao_values_are_soil_extract_source_values_that_form_no_registry_value():
    fao = [v for v in TZ_SVS if v.quantity in (Quantity.EC_THRESHOLD, Quantity.EC_SLOPE)]
    assert len(fao) == 32 and Counter(v.quantity for v in fao) == {Quantity.EC_THRESHOLD: 16, Quantity.EC_SLOPE: 16}
    for value in fao:
        assert value.basis is ValueBasis.EC_SOIL_EXTRACT and value.context == (ValueContext.SOIL_CULTURE,), value.id
        assert value.unit == ("mS/cm" if value.quantity is Quantity.EC_THRESHOLD else "%/(mS/cm)"), value.id
        assert "not the EC of a nutrient solution" in value.note, value.id
    assert not [v for v in REGISTRY.registry_values if v.quantity in TOLERANCE_QUANTITIES]  # no tolerance registry value at all
    lettuce = SVS["sv:r2_tz010_lactuca_sativa_ec_threshold"]
    assert (lettuce.minimum, lettuce.maximum, lettuce.original_unit) == (1.3, 1.3, "dS/m")
    assert SVS["sv:r2_tz011_lactuca_sativa_ec_slope"].minimum == 13


def test_the_romaine_ec_damage_is_an_experiment_result_and_information_only():
    value = SVS["sv:r2_tz035_lactuca_sativa_ec_damage"]
    assert value.basis is ValueBasis.EC_TOTAL and set(value.context) == {ValueContext.EXPERIMENT_RESULT, ValueContext.OBSERVED_CONDITION}
    assert not any(value.id in rv.source_value_ids for rv in REGISTRY.registry_values)


def test_optimum_values_are_recommendation_values_never_limits():
    ph = SVS["sv:r2_tz038_solanum_lycopersicum_ph"]
    assert (ph.minimum, ph.maximum, ph.quantity, ph.context) == (5.5, 6.0, Quantity.PH, ())
    assert "optimum, not a limit" in ph.note
    assert not [v for v in TZ_SVS if v.quantity in (Quantity.PH_TOLERANCE_MIN, Quantity.PH_TOLERANCE_MAX)]
    for rv in REGISTRY.registry_values:  # the tolerance quantities hold no recipe or optimum value
        assert rv.quantity not in TOLERANCE_QUANTITIES
    by_id = {v.id: v for v in REGISTRY.registry_values}
    for rv_id, span in (("rv:tomato_ph", (5.5, 6.5)), ("rv:tomato_ec", (2.0, 4.0)), ("rv:cucumber_ph", (5.5, 6.0))):  # widened by span, range unchanged
        assert by_id[rv_id].registry_version == "offline-10" and (by_id[rv_id].minimum, by_id[rv_id].maximum) == span, rv_id
    assert SVS["sv:r2_tz040_capsicum_annuum_ec"].note.count("earlier release kept the sources of this quantity without one")
    cornell = [v for v in TZ_SVS if "cornell" in (v.source_id or "")]
    assert not cornell  # all 13 Cornell rows repeat values the lettuce handbook already gave (same publication, alias source)


def test_the_experiment_settings_of_the_frontiers_trial_form_no_registry_value():
    settings = [v for v in TZ_SVS if v.context == (ValueContext.EXPERIMENT_SETTING,)]
    assert len(settings) == 7  # the pH setting and the six basic solution elements N, P, K, Ca, Mg, S
    registry_ids = {i for rv in REGISTRY.registry_values for i in rv.source_value_ids}
    assert not {v.id for v in settings} & registry_ids


def test_traits_salt_tolerance_classes():
    traits = [(c.id, t) for c in REGISTRY.crops for t in c.traits if t.kind is CropTraitKind.SALT_TOLERANCE_CLASS]
    assert len(traits) == 16
    classes = {crop: t.value for crop, t in traits}
    assert classes["crop:phaseolus_vulgaris"] == SaltToleranceClass.SENSITIVE.value
    assert classes["crop:beta_vulgaris_vulgaris"] == SaltToleranceClass.MODERATELY_TOLERANT.value
    assert classes["crop:lactuca_sativa"] == SaltToleranceClass.MODERATELY_SENSITIVE.value
    for _crop, trait in traits:
        assert "soil saturation extract" in trait.note and trait.source_id
    kale = next(t for c, t in traits if c == "crop:brassica_oleracea_sabellica")
    assert "asterisk" in kale.note


def test_the_checker_finds_no_error():
    report = check_registry_data(REGISTRY)
    issues = report.value.issues if hasattr(report.value, "issues") else report.value
    assert not [i for i in issues if i.severity.value == "error"]


# ---- natural order of release names -------------------------------------------------------------------------------------------


def test_registry_versions_sort_naturally():
    assert version_key("offline-9") < version_key("offline-10")
    assert newest_version(["offline-8", "offline-10", "offline-9"]) == "offline-10"
    assert newest_version([]) is None
    glob = Repository(GLOBAL_KINDS)
    for number in (9, 10, 8):
        glob.add(RegistryValue(id=f"rv:{number}", crop_id="crop:a", registry_version=f"offline-{number}"))
    assert _registry_version(glob) == "offline-10"


# ---- tolerance limits ---------------------------------------------------------------------------------------------------------


def _limits_repo() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    glob.add(Source(id="source:t", name="t", url="https://example.org"))
    glob.add(Crop(id="crop:a", name="a", scientific_name="a"))
    glob.add(Crop(id="crop:b", name="b", scientific_name="b"))
    glob.add(CropVariety(id="variety:v", name="V", crop_id="crop:a"))

    def source_value(sid: str, quantity: Quantity, basis: ValueBasis | None, context: tuple[ValueContext, ...] = ()) -> None:
        glob.add(SourceValue(
            id=sid, crop_id="crop:a", quantity=quantity, minimum=1.0, maximum=1.0, unit="x", basis=basis, source_id="source:t", context=context,
        ))  # fmt: skip

    source_value("sv:ph_min", Quantity.PH_TOLERANCE_MIN, ValueBasis.PH_NUTRIENT_SOLUTION)
    source_value("sv:ph_max", Quantity.PH_TOLERANCE_MAX, ValueBasis.PH_NUTRIENT_SOLUTION)
    source_value("sv:damage", Quantity.EC_DAMAGE, ValueBasis.EC_TOTAL)
    source_value("sv:damage_trial", Quantity.EC_DAMAGE, ValueBasis.EC_TOTAL, (ValueContext.EXPERIMENT_RESULT,))
    source_value("sv:b", Quantity.NUTRIENT_B_MAX, None)
    source_value("sv:ece", Quantity.EC_DAMAGE, ValueBasis.EC_SOIL_EXTRACT)

    def registry_value(rid: str, quantity: Quantity, low: float, high: float, source_ids: tuple[str, ...], basis: ValueBasis | None, variety: str | None = None) -> None:
        glob.add(RegistryValue(
            id=rid, crop_id="crop:a", variety_id=variety, quantity=quantity, minimum=low, maximum=high, unit="x", basis=basis,
            source_value_ids=source_ids, registry_version="offline-10",
        ))  # fmt: skip

    registry_value("rv:ph_min", Quantity.PH_TOLERANCE_MIN, 4.5, 5.0, ("sv:ph_min",), ValueBasis.PH_NUTRIENT_SOLUTION)
    registry_value("rv:ph_max", Quantity.PH_TOLERANCE_MAX, 7.5, 8.0, ("sv:ph_max",), ValueBasis.PH_NUTRIENT_SOLUTION)
    registry_value("rv:damage", Quantity.EC_DAMAGE, 3.5, 4.0, ("sv:damage",), ValueBasis.EC_TOTAL)
    registry_value("rv:b", Quantity.NUTRIENT_B_MAX, 0.5, 0.8, ("sv:b",), None)
    return glob


def test_no_tolerance_limit_is_read_from_the_shipped_registry():
    glob = _glob()
    for crop in REGISTRY.crops:
        assert tolerance_limits(glob, crop.id, None) == {}, crop.id


def test_tolerance_limits_read_the_solution_values_with_the_lenient_end():
    limits = tolerance_limits(_limits_repo(), "crop:a", None)
    assert limits == {"ph": (4.5, 8.0), "ec": (None, 4.0), "nutrient_b": (None, 0.8)}  # lowest lower limit, highest upper limit
    assert tolerance_limits(_limits_repo(), "crop:b", None) == {}


def test_a_limit_of_the_soil_extract_an_experiment_or_the_wrong_basis_never_decides():
    glob = _limits_repo()
    for value_id, quantity, basis, sources in (
        ("rv:ece", Quantity.EC_DAMAGE, ValueBasis.EC_SOIL_EXTRACT, ("sv:ece",)),
        ("rv:trial", Quantity.EC_DAMAGE, ValueBasis.EC_TOTAL, ("sv:damage_trial",)),
        ("rv:drain", Quantity.EC_DAMAGE, ValueBasis.EC_DRAINAGE, ()),
        ("rv:threshold", Quantity.EC_THRESHOLD, ValueBasis.EC_TOTAL, ()),
        ("rv:soilph", Quantity.PH_TOLERANCE_MAX, ValueBasis.PH_SOIL, ()),
    ):
        glob.add(RegistryValue(id=value_id, crop_id="crop:a", quantity=quantity, minimum=0.1, maximum=0.2, unit="x", basis=basis, source_value_ids=sources))
    assert tolerance_limits(glob, "crop:a", None) == {"ph": (4.5, 8.0), "ec": (None, 4.0), "nutrient_b": (None, 0.8)}  # unchanged by all five


def test_a_variety_limit_replaces_the_crop_limit():
    glob = _limits_repo()
    glob.add(RegistryValue(id="rv:v_ph", crop_id="crop:a", variety_id="variety:v", quantity=Quantity.PH_TOLERANCE_MAX, minimum=7.0, maximum=7.2,
                           unit="pH", basis=ValueBasis.PH_NUTRIENT_SOLUTION))  # fmt: skip
    assert tolerance_limits(glob, "crop:a", "variety:v")["ph"] == (4.5, 7.2)
    assert tolerance_limits(glob, "crop:a", None)["ph"] == (4.5, 8.0)  # the variety value is not a crop-wide limit


def test_a_registry_limit_decides_not_tolerated_with_the_basis_registry():
    limits = tolerance_limits(_limits_repo(), "crop:a", None)
    tender = make_crop("a", "crop:a", {"ph": (5.5, 6.0)}, 1, {"ph": (None, 6.2)})  # an upper limit of 6.2 (made up for the test); the compromise is 6.24
    other = make_crop("b", "crop:b", {"ph": (6.5, 7.0)}, 1, {"ph": limits["ph"]})
    result = compromise([tender, other])
    assert result.status == STATUS_NOT_TOLERATED
    hit = result.intolerances[0]
    assert hit.crop_id == "crop:a" and hit.basis == "registry" and hit.element == "ph"


# ---- FAO values as information ------------------------------------------------------------------------------------------------


def test_the_salt_information_names_the_fao_row_and_never_decides():
    glob = _glob()
    lettuce = salt_tolerance_info(glob, "crop:lactuca_sativa")
    assert [(i.threshold, i.slope, i.scope) for i in lettuce] == [(1.3, 13.0, "")]
    beet = salt_tolerance_info(glob, "crop:beta_vulgaris_vulgaris")
    assert len(beet) == 1 and "Rote Bete" in beet[0].scope and "Mangold" in beet[0].scope  # red beet only, not chard
    squash = salt_tolerance_info(glob, "crop:cucurbita_pepo")
    assert sorted(i.threshold for i in squash) == [3.2, 4.9] and all(i.scope for i in squash)  # patisson and zucchini apart
    assert salt_tolerance_info(glob, "crop:allium_schoenoprasum") == []  # no FAO row: nothing shown

    result = compromise([make_crop("l", "crop:lactuca_sativa", {"ec": (0.8, 1.2)}), make_crop("t", "crop:solanum_lycopersicum", {"ec": (2.0, 4.0)})])
    assert result.status != "ok"
    notes = salt_tolerance_notes(glob, result)
    assert {n.key for n in notes} == {"nutrient_compromise.salt_tolerance_fao"}
    assert {n.params["crop_id"] for n in notes} == {"crop:lactuca_sativa", "crop:solanum_lycopersicum"}
    text = str(notes[0])
    assert "salt tolerance according to FAO (soil extract)" in text and "not directly transferable to a nutrient solution" in text
    assert not result.intolerances or all(i.basis == "developer default" for i in result.intolerances)  # ECe decided nothing
    fine = compromise([make_crop("l", "crop:lactuca_sativa", {"ec": (1.0, 1.5)}), make_crop("t", "crop:solanum_lycopersicum", {"ec": (1.2, 4.0)})])
    assert salt_tolerance_notes(glob, fine) == []  # no compromise warning: no information
    only_ph = compromise([make_crop("l", "crop:lactuca_sativa", {"ph": (5.5, 6.0)}), make_crop("t", "crop:solanum_lycopersicum", {"ph": (6.5, 7.0)})])
    assert salt_tolerance_notes(glob, only_ph) == []  # the compromise misses pH, not EC


# ---- mixing rules -------------------------------------------------------------------------------------------------------------


def test_the_two_verified_mixing_rules_are_stored_with_their_source():
    rules = {r.key: r for r in load_mixing_rules()}
    assert set(rules) == {"ca_phosphate", "ca_sulfate"}
    verdicts = {v["index"]: v for v in VERDICTS if v.get("kind") == "rule"}
    document = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    assert [r["verification"]["verdict"] for r in document["rules"]] == ["verified", "verified"] == [verdicts[0]["verdict"], verdicts[1]["verdict"]]
    assert rules["ca_phosphate"].first == ("nutrient_ca",) and rules["ca_phosphate"].second == ("nutrient_p",)
    assert rules["ca_sulfate"].second == ("nutrient_s",) and rules["ca_sulfate"].second_anion == "sulfate"
    assert "Cornell" in rules["ca_phosphate"].source_name and rules["ca_phosphate"].source_url.startswith("https://")


def test_a_hint_is_given_only_when_the_compositions_make_the_combination_identifiable():
    ca = ("Calcium nitrate", {"nutrient_ca": 190.0, "nutrient_n": 150.0})
    mkp = ("MKP", {"nutrient_p": 220.0, "nutrient_k": 280.0})
    sulfate = ("Epsom", {"nutrient_mg": 98.0, "nutrient_s": 130.0})
    npk = ("NPK", {"nutrient_n": 100.0, "nutrient_k": 100.0})
    both = ("Gypsum", {"nutrient_ca": 230.0, "nutrient_s": 186.0})
    hints = {h.rule.key: h for h in mixing_hints([ca, mkp, sulfate])}
    assert set(hints) == {"ca_phosphate", "ca_sulfate"}
    assert hints["ca_phosphate"].first_products == ("Calcium nitrate",) and hints["ca_phosphate"].second_products == ("MKP",)
    assert set(mixing_hints([ca, npk])) == set() and mixing_hints([mkp, sulfate]) == []  # no calcium, or no partner
    assert mixing_hints([both]) == [] and mixing_hints([both, ca]) == []  # a product stating both sides is ambiguous
    notes = hint_notes(mixing_hints([ca, mkp]))
    assert [n.key for n in notes] == ["nutrient_recipes.mix_separate_concentrates"] and notes[0].params["calcium"] == "Calcium nitrate"
    general = general_notes(skip=["ca_phosphate"])
    assert [n.params["rule"] for n in general] == ["ca_sulfate"] and general[0].key == "nutrient_recipes.mix_rule_general"


def _entry(targets: dict[str, float]) -> RecipeEntry:
    return RecipeEntry(
        group_id="recipe:t", name="t", crop_id="crop:a", stage="", system="", variety=None, kind="recommendation", context=(), proposable=True,
        elements=tuple(ElementTarget(e, v, v) for e, v in targets.items()), sources=(), evidence="unset", order=0,
    )  # fmt: skip


def _fert(name: str, composition: dict[str, float]) -> Fertilizer:
    return Fertilizer(name=name, composition=composition, composition_basis="ml")


def test_the_dose_hints_the_products_that_belong_in_separate_concentrates():
    entry = _entry({"nutrient_ca": 100.0, "nutrient_p": 30.0, "nutrient_k": 150.0})
    result = fit_dose(entry, [_fert("CalNit", {"nutrient_ca": 100.0}), _fert("MKP", {"nutrient_p": 30.0, "nutrient_k": 40.0}), _fert("K", {"nutrient_k": 100.0})])
    keys = [n.key for n in result.assumptions]
    assert "nutrient_recipes.mix_separate_concentrates" in keys
    hint = next(n for n in result.assumptions if n.key == "nutrient_recipes.mix_separate_concentrates")
    assert hint.params["rule"] == "ca_phosphate" and hint.params["calcium"] == "CalNit" and hint.params["other"] == "MKP"
    general = [n.params["rule"] for n in result.assumptions if n.key == "nutrient_recipes.mix_rule_general"]
    assert general == ["ca_sulfate"]  # no sulfur product: that rule is general information
    assert "nutrient_recipes.dose_no_mixing_rules" not in keys


def test_the_dose_shows_the_rules_as_general_information_when_the_compositions_do_not_show_it():
    result = fit_dose(_entry({"nutrient_n": 100.0, "nutrient_k": 100.0}), [_fert("NPK", {"nutrient_n": 100.0, "nutrient_k": 100.0})])
    keys = [n.key for n in result.assumptions]
    assert keys.count("nutrient_recipes.mix_rule_general") == 2 and "nutrient_recipes.mix_separate_concentrates" not in keys
    # a product that is not dosed (no use for its element) is no partner
    unused = fit_dose(_entry({"nutrient_ca": 100.0}), [_fert("CalNit", {"nutrient_ca": 100.0}), _fert("MKP", {"nutrient_p": 30.0})])
    assert "nutrient_recipes.mix_separate_concentrates" not in [n.key for n in unused.assumptions]


# ---- collector datasets -------------------------------------------------------------------------------------------------------


def test_the_two_collector_datasets_are_sourced_with_their_iam_tables():
    datasets = {d["id"]: d for d in load_collector_certificates()}
    assert set(datasets) == {"tz_eq_weiser_power_3000_df_reflector", "tz_eq_weiser_power_2400_df_no_reflector"}
    big = datasets["tz_eq_weiser_power_3000_df_reflector"]
    plain = datasets["tz_eq_weiser_power_2400_df_no_reflector"]
    assert (big["certificate"], big["reference_area_m2"], big["reference_area_kind"], big["aperture_area_m2"]) == ("Solar Keymark 011-7S471 R", 4.74, "gross", 4.33)
    assert (big["eta0"], big["a1"], big["a2"], big["iam_diffuse"], big["heat_capacity_kj_per_m2k"]) == (0.583, 1.08, 0.004, 0.93, 4.1)
    assert (plain["certificate"], plain["aperture_area_m2"], plain["eta0"], plain["a1"], plain["a2"]) == ("Solar Keymark 011-7S2994 R", 3.04, 0.495, 0.8, 0.007)
    for dataset in datasets.values():
        for table in ("iam_transversal", "iam_longitudinal"):
            assert [p["angle_deg"] for p in dataset[table]] == list(range(10, 100, 10)) and dataset[table][-1]["value"] == 0.0
        assert dataset["variant_in_document"] is False and dataset["name_in_document"].startswith("Weiser Power")
        assert dataset["verification"]["verdict"] == "verified" and dataset["source"]["url"].startswith("https://akotec.eu/")
    assert big["iam_transversal"][1]["value"] == 1.05 and plain["iam_longitudinal"][6]["value"] == 0.75


def test_the_collector_type_presets_carry_the_certified_values_and_name_the_source():
    types = {t.id: t for t in load_presets()["collector_types"]}
    generic = types["preset:collector_generic"]
    assert generic.source == "none" and generic.eta0 is None  # the generic preset stays unset
    datasets = {d["id"]: d for d in load_collector_certificates()}
    for preset_id, dataset_id in (
        ("preset:collector_akotec_weiser_power_3000", "tz_eq_weiser_power_3000_df_reflector"),
        ("preset:collector_akotec_weiser_power_2400", "tz_eq_weiser_power_2400_df_no_reflector"),
    ):
        preset, dataset = types[preset_id], datasets[dataset_id]
        assert (preset.reference_area_m2, preset.eta0, preset.a1, preset.a2, preset.iam_diffuse) == pytest.approx(
            (dataset["reference_area_m2"], dataset["eta0"], dataset["a1"], dataset["a2"], dataset["iam_diffuse"])
        )
        assert dataset["certificate"].removeprefix("Solar Keymark ") in preset.source and dataset["id"] in preset.source
        assert preset.iam_longitudinal is None and preset.iam_transversal is None and preset.iam_biaxial == ()  # no table in the model

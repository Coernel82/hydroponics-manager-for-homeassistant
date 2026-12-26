"""Registry: schema validation, offline registry, loader round trip, checker (stage RC), signature default.

The expected-outcome tests for the checker describe the behaviour of the checker (spec lines 413-428); since stage RC they
run without an xfail marker. The checker-specific tests of stage RC are in ``tests/core/test_stage_rc.py``.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import math
from pathlib import Path
from typing import Any

import pytest

from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import RegistrySnapshot
from custom_components.hydroponics_manager.core.model.common import EvidenceLevel, ValidationMark
from custom_components.hydroponics_manager.core.model.crops import (
    Crop,
    Source,
    SourceValue,
    TimeReference,
    ValueBasis,
)
from custom_components.hydroponics_manager.core.registry.checker import (
    DLI_FACTOR,
    CheckReport,
    ParameterGroupContext,
    RegistryChecker,
)
from custom_components.hydroponics_manager.core.registry.loader import (
    OFFLINE_REGISTRY_PATH,
    RegistryData,
    dump_registry,
    load_offline_registry,
    load_registry_document,
)
from custom_components.hydroponics_manager.core.registry.schema import validate_registry_document
from custom_components.hydroponics_manager.core.registry.signature import (
    DummyReleaseVerifier,
    ReleaseVerifier,
    may_adopt,
    verify_release,
)
from custom_components.hydroponics_manager.core.serde import from_dict
from custom_components.hydroponics_manager.core.status import Result, ResultStatus


def _load_cases() -> list[dict[str, Any]]:
    path = Path(__file__).parent / "data" / "checker_cases.py"
    spec = importlib.util.spec_from_file_location("checker_cases", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.CASES


CASES = _load_cases()
CASES_BY_ID = {case["id"]: case for case in CASES}
CASE_PARAMS = [pytest.param(case, id=case["id"]) for case in CASES]
CHECKER_CASE_PARAMS = [pytest.param(case, id=case["id"]) for case in CASES if "values" in case["expected"] or "confirmations" in case["expected"]]


def _document(case: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "version": "test-0",
        "crops": copy.deepcopy(case["crops"]),
        "sources": copy.deepcopy(case["sources"]),
        "source_values": copy.deepcopy(case["source_values"]),
        "registry_values": [],
    }


def _inputs(case: dict[str, Any]) -> tuple[list[SourceValue], ParameterGroupContext | None]:
    values = [from_dict(SourceValue, v) for v in case["source_values"]]
    if case["context"] is None:
        return values, None
    context = ParameterGroupContext(
        sources={s["id"]: from_dict(Source, s) for s in case["sources"]},
        time_references={k: TimeReference(v) for k, v in case["context"]["time_references"].items()},
    )
    return values, context


# --- offline registry ----------------------------------------------------------------------------


def _numeric_leaves(node: Any) -> list[Any]:
    if isinstance(node, dict):
        return [n for v in node.values() for n in _numeric_leaves(v)]
    if isinstance(node, list):
        return [n for v in node for n in _numeric_leaves(v)]
    return [node] if isinstance(node, int | float) and not isinstance(node, bool) else []


def test_offline_registry_file_is_structurally_valid():
    document = json.loads(OFFLINE_REGISTRY_PATH.read_text(encoding="utf-8"))
    assert validate_registry_document(document) == []


def test_offline_registry_loads_into_model_objects():
    data = load_offline_registry()
    assert isinstance(data, RegistryData)
    assert data.version
    assert len(data.crops) == 49  # offline-3: 34 researched crops (was 4 in offline-2); offline-8 (stage R2): 15 new crops
    crop = data.crops[0]
    assert isinstance(crop, Crop)
    assert crop.scientific_name == "Lactuca sativa"
    assert crop.common_names_de
    assert crop.common_names_en
    assert crop.from_registry is True
    crop.validate()
    assert data.sources and data.source_values and data.registry_values


def test_offline_registry_snapshot_for_the_registry_source_interface():
    snapshot = load_offline_registry().to_snapshot()
    assert isinstance(snapshot, RegistrySnapshot)
    assert snapshot.version == load_offline_registry().version
    assert set(snapshot.crops) == {c.id for c in load_offline_registry().crops}


def test_offline_registry_crop_entries_have_no_numbers():
    document = json.loads(OFFLINE_REGISTRY_PATH.read_text(encoding="utf-8"))
    for crop in document["crops"]:
        assert _numeric_leaves(crop) == []  # numbers live in the source values only, each with a source
    loaded = load_offline_registry().crops[0]
    for name in (
        "total_growth_days",
        "harvest_begin_day",
        "harvest_duration_days",
        "expected_yield_per_plant",
        "piece_weight",
        "demand_per_person_per_week",
        "dark_phase_hours",
        "base_temperature",
        "light_class",
        "harvest_mode",
        "demand_unit",
    ):
        assert getattr(loaded, name) is None, name
    assert loaded.phases == ()
    assert loaded.demand_evidence_level is EvidenceLevel.UNSET
    assert loaded.provenance == {}
    assert loaded.seasonal.day_length_min is None
    assert loaded.climate.air_temperature_min is None


def test_every_registry_value_is_traceable_and_inside_its_sources():
    data = load_offline_registry()
    sources = {s.id: s for s in data.sources}
    values = {v.id: v for v in data.source_values}
    for value in data.source_values:
        assert value.source_id in sources, value.id  # no number without a source
        assert value.crop_id in {c.id for c in data.crops}
        assert value.validation_marks, value.id
    for chosen in data.registry_values:
        assert chosen.source_value_ids and all(i in values for i in chosen.source_value_ids), chosen.id
        assert chosen.rationale, chosen.id
        picked = [values[i] for i in chosen.source_value_ids]
        assert all(p.crop_id == chosen.crop_id and p.quantity == chosen.quantity for p in picked), chosen.id
        # a chosen range never reaches beyond what the picked sources state
        assert chosen.minimum >= min(p.minimum for p in picked) - 1e-9, chosen.id
        assert chosen.maximum <= max(p.maximum for p in picked) + 1e-9, chosen.id


def test_registry_round_trip():
    data = load_offline_registry()
    document = dump_registry(data)
    assert validate_registry_document(document) == []
    assert load_registry_document(json.loads(json.dumps(document))) == data


def test_round_trip_keeps_source_values_with_marks():
    case = CASES_BY_ID["cornell_lettuce_without_context"]
    data = load_registry_document(_document(case))
    assert load_registry_document(json.loads(json.dumps(dump_registry(data)))) == data
    ec = next(v for v in data.source_values if v.id == "sv:cornell_lettuce_ec")
    assert ec.validation_marks == frozenset({ValidationMark.TAKEN_OVER})
    assert ec.evidence_level is EvidenceLevel.UNIVERSITY_EXTENSION


# --- schema validation -----------------------------------------------------------------------------


def _valid_document() -> dict[str, Any]:
    return _document(CASES_BY_ID["cornell_lettuce_without_context"])


def _codes(document: Any) -> set[tuple[str, str]]:
    return {(p.path, p.code) for p in validate_registry_document(document)}


def test_schema_accepts_case_documents():
    for case in CASES:
        if case["schema_valid"]:
            assert validate_registry_document(_document(case)) == [], case["id"]


def test_schema_reports_inverted_range_case():
    case = CASES_BY_ID["synthetic_range_inverted_unit_missing"]
    codes = {p.code for p in validate_registry_document(_document(case))}
    assert codes == set(case["expected"]["schema_problem_codes"])


def test_schema_rejects_non_object():
    assert _codes([]) == {("$", "document_not_an_object")}


def test_schema_requires_version():
    document = _valid_document()
    del document["version"]
    assert ("version", "registry_version_required") in _codes(document)


def test_schema_rejects_newer_schema_version():
    document = _valid_document()
    document["schema_version"] = 999
    assert ("schema_version", "schema_version_newer_than_supported") in _codes(document)


def test_schema_rejects_unknown_fields():
    document = _valid_document()
    document["extra"] = 1
    document["crops"][0]["colour"] = "green"
    codes = _codes(document)
    assert ("extra", "unknown_field") in codes
    assert ("crops[0].colour", "unknown_field") in codes


def test_schema_rejects_bad_enum_type_and_nan():
    document = _valid_document()
    document["source_values"][0]["quantity"] = "wetness"
    document["source_values"][1]["minimum"] = "5.6"
    document["source_values"][2]["maximum"] = True
    document["source_values"][0]["original_minimum"] = math.inf
    codes = _codes(document)
    assert ("source_values[0].quantity", "invalid_enum_value") in codes
    assert ("source_values[1].minimum", "expected_number") in codes
    assert ("source_values[2].maximum", "expected_number") in codes
    assert ("source_values[0].original_minimum", "expected_number") in codes


def test_schema_rejects_bad_date_and_marks():
    document = _valid_document()
    document["sources"][0]["retrieved_on"] = "yesterday"
    document["source_values"][0]["validation_marks"] = ["taken_over", "approved"]
    codes = _codes(document)
    assert ("sources[0].retrieved_on", "invalid_date") in codes
    assert ("source_values[0].validation_marks[1]", "invalid_enum_value") in codes


def test_schema_rejects_duplicate_ids_and_names():
    document = _valid_document()
    document["source_values"][1]["id"] = document["source_values"][0]["id"]
    document["crops"].append({**document["crops"][0], "id": "crop:other", "scientific_name": "LACTUCA SATIVA"})
    codes = _codes(document)
    assert ("source_values[1].id", "duplicate_id") in codes
    assert ("crops[1].scientific_name", "duplicate_scientific_name") in codes


def test_schema_rejects_dangling_references():
    document = _valid_document()
    document["source_values"][0]["crop_id"] = "crop:nope"
    document["source_values"][1]["source_id"] = "src:nope"
    document["source_values"][2]["phase_id"] = "phase:nope"
    document["registry_values"].append(
        {"id": "rv:1", "crop_id": "crop:lactuca_sativa", "source_value_ids": ["sv:nope"], "quantity": "ph"}
    )
    document["sources"][0]["origin_source_id"] = "src:nope"
    codes = _codes(document)
    assert ("source_values[0].crop_id", "unknown_reference") in codes
    assert ("source_values[1].source_id", "unknown_reference") in codes
    assert ("source_values[2].phase_id", "unknown_reference") in codes
    assert ("registry_values[0].source_value_ids[0]", "unknown_reference") in codes
    assert ("sources[0].origin_source_id", "unknown_reference") in codes


def test_schema_rejects_origin_cycle():
    document = _valid_document()
    document["sources"] = [
        {"id": "src:a", "name": "A", "origin_source_id": "src:b"},
        {"id": "src:b", "name": "B", "origin_source_id": "src:a"},
    ]
    for value in document["source_values"]:
        value["source_id"] = "src:a"
    assert ("sources[0].origin_source_id", "origin_cycle") in _codes(document)


def test_loader_raises_validation_failed_on_problems():
    document = _valid_document()
    document["source_values"][0]["quantity"] = "wetness"
    with pytest.raises(ValidationFailed):
        load_registry_document(document)


# --- Cornell import: EC basis must survive (spec line 428) ------------------------------------------


@pytest.mark.parametrize("case", [c for c in CASE_PARAMS if "basis_after_import" in c.values[0]["expected"]])
def test_ec_basis_survives_import(case):
    data = load_registry_document(_document(case))
    reloaded = load_registry_document(json.loads(json.dumps(dump_registry(data))))
    for registry in (data, reloaded):
        by_id = {v.id: v for v in registry.source_values}
        for value_id, basis in case["expected"]["basis_after_import"].items():
            assert by_id[value_id].basis is ValueBasis(basis)
    ec = {v.id: v for v in data.source_values}["sv:cornell_lettuce_ec"]
    assert ec.basis is ValueBasis.EC_ADDITION_TO_SOURCE_WATER
    assert (ec.original_minimum, ec.original_maximum, ec.original_unit) == (1.15, 1.25, "mS/cm")


# --- checker: test data sanity ---------------------------------------------------------------------


def test_case_ids_are_unique_and_cover_the_spec_cases():
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids))
    for name in ("strawberry", "asplenium", "blueberry", "broad_bean", "cornell_lettuce"):
        variants = {c["variant"] for c in CASES if c["id"].startswith(name)}
        assert len(variants) == 2, name  # each in two variants: with/without group or context


def test_case_values_load_via_serde():
    for case in CASES:
        values, _ = _inputs(case)
        assert [v.id for v in values] == [v["id"] for v in case["source_values"]]


def test_expected_computed_dli_matches_the_formula():
    strawberry = (400 * 14 * DLI_FACTOR, 600 * 16 * DLI_FACTOR)
    expected = CASES_BY_ID["strawberry_with_group"]["expected"]["values"]["sv:strawberry_dli"]["computed"]["dli"]
    assert expected == pytest.approx(strawberry)
    asplenium = (20 * 24 * DLI_FACTOR, 40 * 24 * DLI_FACTOR)
    expected = CASES_BY_ID["asplenium_with_group"]["expected"]["values"]["sv:asplenium_dli"]["computed"]["dli"]
    assert expected == pytest.approx(asplenium)


# --- checker: contract ---------------------------------


@pytest.mark.parametrize("case", CASE_PARAMS)
def test_checker_contract(case):
    values, context = _inputs(case)
    result = RegistryChecker().check(values, context)
    assert isinstance(result, Result)
    # A dummy answers NOT_IMPLEMENTED and never allows control; a real checker returns a CheckReport.
    if result.status is ResultStatus.NOT_IMPLEMENTED:
        assert not result.allows_control
        assert result.value is None
    else:
        assert isinstance(result.value, CheckReport)
    # The check never needs a context to be callable.
    assert isinstance(RegistryChecker().check(values), Result)


# --- checker: expected outcomes of the future implementation -----------------------------------------


@pytest.mark.parametrize("case", CHECKER_CASE_PARAMS)
def test_checker_expected_outcome(case):
    values, context = _inputs(case)
    result = RegistryChecker().check(values, context)
    assert result.status is not ResultStatus.NOT_IMPLEMENTED
    report = result.value
    assert isinstance(report, CheckReport)
    expected = case["expected"]
    for value_id, want in expected.get("values", {}).items():
        finding = report.finding(value_id)
        assert finding is not None, value_id
        if "marks" in want:
            assert finding.marks == frozenset(ValidationMark(m) for m in want["marks"]), value_id
        for mark in want.get("absent_marks", []):
            assert ValidationMark(mark) not in finding.marks, (value_id, mark)
        if "notes" in want:
            assert list(finding.notes) == want["notes"], value_id
        for name, interval in want.get("computed", {}).items():
            assert finding.computed[name] == pytest.approx(interval), (value_id, name)
    for confirmation in expected.get("confirmations", []):
        match = [c for c in report.confirmations if set(c.source_value_ids) == set(confirmation["value_ids"])]
        assert len(match) == 1
        assert match[0].independent_count == confirmation["independent_count"]


# --- signature dummy ---------------------------------------------------------------------------------


def test_verify_release_is_a_dummy_and_adopts_nothing():
    result = verify_release(b"data", b"signature", b"public key")
    assert result.status is ResultStatus.NOT_IMPLEMENTED
    assert not result.allows_control
    assert may_adopt(result) is False


def test_dummy_verifier_matches_protocol():
    verifier = DummyReleaseVerifier()
    assert isinstance(verifier, ReleaseVerifier)
    assert verifier.verify(b"", b"", b"").status is ResultStatus.NOT_IMPLEMENTED


def test_may_adopt_only_accepts_a_valid_true_result():
    assert may_adopt(Result.valid(True)) is True
    assert may_adopt(Result.valid(False)) is False
    assert may_adopt(Result.unknown("no key")) is False
    assert may_adopt(Result.contradictory("bad")) is False
    assert may_adopt(Result.estimated(True, ["guess"])) is False


def test_library_has_three_levels_group_crop_variety():
    data = load_offline_registry()
    crop_ids = {c.id for c in data.crops}
    assert all(c.group is not None for c in data.crops)
    names = [(v.crop_id, v.name.casefold()) for v in data.varieties]
    assert len(names) == len(set(names))  # one variety name per crop
    assert all(v.crop_id in crop_ids and v.from_registry for v in data.varieties)
    assert all(v.growth_height_m is None and not v.phases for v in data.varieties)  # no height without the owner's choice
    named = {(v.crop_id, v.name) for v in data.varieties}
    for value in data.source_values:
        if value.variety is not None:
            assert (value.crop_id, value.variety) in named, value.id
    # offline-3: 34 crops; the groups follow the kitchen use (tomato and pepper are vegetables, not fruit); offline-8 adds
    # melon and Cape gooseberry as fruit (stage R2)
    assert {c.name for c in data.crops if c.group.value == "fruit"} == {"Strawberry", "Woodland strawberry", "Melon", "Cape gooseberry"}
    vegetables = {c.name for c in data.crops if c.group.value == "vegetable"}
    assert {"Lettuce", "Tomato", "Pepper", "Cucumber"} <= vegetables
    assert {"Basil", "Parsley", "Chives"} <= {c.name for c in data.crops if c.group.value == "herb"}
    assert not vegetables & {"Basil", "Strawberry"}


def test_offline_registry_ids_of_earlier_releases_are_kept():
    """Stored plantings and demands refer to these ids: a release may rename, never drop them."""
    data = load_offline_registry()
    crops = {c.id for c in data.crops}
    varieties = {v.id: v for v in data.varieties}
    assert {"crop:lactuca_sativa", "crop:ocimum_basilicum", "crop:solanum_lycopersicum", "crop:fragaria_ananassa"} <= crops
    for key in ("tomato_tiny_tim", "tomato_uf_micro_tom", "lettuce_looseleaf", "lettuce_romaine", "basil_thai", "strawberry_albion",
                "strawberry_san_andreas", "strawberry_chandler", "strawberry_monterey", "strawberry_radiance"):
        assert f"variety:{key}" in varieties, key
    assert varieties["variety:tomato_uf_micro_tom"].name == "Micro Tom"  # spelled as UF/IFAS writes it
    strawberry = next(c for c in data.crops if c.id == "crop:fragaria_ananassa")
    assert strawberry.scientific_name == "Fragaria × ananassa"
    assert "Fragaria x ananassa" in strawberry.former_scientific_names


def test_offline_registry_names_are_unique_across_crops():
    """A crop is found by its name or a common name; one name on two crops would make the reference ambiguous."""
    seen: dict[str, str] = {}
    for crop in load_offline_registry().crops:
        for name in {n.casefold() for n in (crop.name, *crop.common_names_de, *crop.common_names_en)}:
            assert seen.setdefault(name, crop.id) == crop.id, name
        assert crop.registry_note.startswith("Scientific name and common names: Wikidata Q")  # the names carry their source


def test_offline_registry_variety_traits_have_sources():
    data = load_offline_registry()
    sources = {s.id for s in data.sources}
    for variety in data.varieties:
        for trait in ("flowering_type", "growth_form", "hydroponic_suitability"):
            if getattr(variety, trait) is not None:
                assert variety.provenance[trait].source_id in sources, (variety.id, trait)
        for trait in variety.trait_conflicts:
            assert trait in variety.provenance, (variety.id, trait)
    by_name = {(v.crop_id, v.name): v for v in data.varieties}
    assert by_name[("crop:fragaria_ananassa", "Albion")].flowering_type.value == "day_neutral"
    assert by_name[("crop:fragaria_ananassa", "Chandler")].flowering_type.value == "short_day"
    assert by_name[("crop:fragaria_ananassa", "San Andreas")].trait_conflicts == ("flowering_type",)
    assert by_name[("crop:solanum_lycopersicum", "Trust")].growth_form.value == "indeterminate"
    assert by_name[("crop:fragaria_ananassa", "Malling Ace")].hydroponic_suitability.value == "not_recommended"


def test_offline_registry_crop_values_keep_their_units_and_rules():
    """Crop values of offline-3: months as a window 1..12, per-capita consumption per week with the yearly original."""
    data = load_offline_registry()
    chosen = {v.id: v for v in data.registry_values}
    picked = {v.id: v for v in data.source_values}
    months = chosen["rv:tomato_harvest_months"]
    assert (months.minimum, months.maximum, months.unit) == (3, 12, "month")
    tomato = picked["sv:tomato_per_capita_2425"]
    assert (tomato.original_minimum, tomato.original_unit) == (27.6, "kg/person/year")
    assert tomato.minimum == pytest.approx(27.6 * 7 / 365.25, abs=1e-4)
    # sources that disagree stay side by side without a chosen value
    assert not any(v.crop_id == "crop:cucumis_sativus" and v.quantity.value in ("yield_per_plant", "piece_weight") for v in data.registry_values)
    assert not any(v.crop_id == "crop:fragaria_ananassa" and v.quantity.value == "ec" for v in data.registry_values)
    # no registry harvest months where only field seasons are known
    assert not any(v.crop_id in ("crop:fragaria_ananassa", "crop:ocimum_basilicum") and v.quantity.value == "harvest_months" for v in data.registry_values)
    for crop in data.crops:
        assert crop.phases == () and all(rule.interval_days is None for rule in crop.care_rules), crop.id


def test_schema_checks_crop_value_ranges():
    document = _valid_document()
    base = {"crop_id": "crop:lactuca_sativa", "source_id": document["sources"][0]["id"], "validation_marks": ["taken_over"]}
    document["source_values"] += [
        {**base, "id": "sv:m", "quantity": "harvest_months", "minimum": 0, "maximum": 13},
        {**base, "id": "sv:d", "quantity": "dark_period", "minimum": 0, "maximum": 30},
        {**base, "id": "sv:y", "quantity": "yield_per_plant", "minimum": -1, "maximum": 1},
        {**base, "id": "sv:h", "quantity": "harvest_months", "minimum": 3, "maximum": None},
    ]
    codes = {p.code for p in validate_registry_document(document)}
    assert {"month_out_of_range", "value_out_of_range", "value_negative", "month_window_needs_both_bounds"} <= codes


def test_every_registry_source_has_a_license_status():
    """Licence guard: no offline registry source may lack a licence status (unclarified must be said, never empty)."""
    data = load_offline_registry()
    assert data.sources
    missing = [s.id for s in data.sources if not getattr(s.license_status, "value", s.license_status)]
    assert missing == []

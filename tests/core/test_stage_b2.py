"""Stage B2: registry values per growth stage, own climate values, own crop names, the checker marks beside the source values.

Pure: synthetic registries give the cases (a registry value of a stage, a value built from stage-tagged source values, the
crop-wide fallback, excluded source values, varieties); the shipped offline registry gives the real counts (lettuce EC for the
seedling stage, the tank check scopes).
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.hydroponics_manager.core.check_marks import (
    CHECK_MARKS_ID,
    check_marks_of,
    loaded_version,
    marks_row,
    record_check_marks,
)
from custom_components.hydroponics_manager.core.climate_check import crop_needs
from custom_components.hydroponics_manager.core.crop_conditions import (
    STATE_BORDERLINE,
    STATE_NOT_CHECKED,
    STATE_OK,
    STATE_TOO_COLD,
    STATE_TOO_WARM,
    root_zone_check,
)
from custom_components.hydroponics_manager.core.crop_names import clean_names, rename_crop
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.model.common import ValidationMark
from custom_components.hydroponics_manager.core.model.crops import (
    ClimateData,
    Crop,
    CropVariety,
    FrostSensitivity,
    Quantity,
    RegistryCheckMarks,
    RegistryValue,
    SourceValue,
    ValueBasis,
    ValueContext,
)
from custom_components.hydroponics_manager.core.modules.b_planting_planning import registry_ranges
from custom_components.hydroponics_manager.core.registry import checker
from custom_components.hydroponics_manager.core.registry.checker import check_source_values
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.repository import GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.stage_values import (
    ORIGIN_CROP_WIDE,
    ORIGIN_REGISTRY_STAGE,
    ORIGIN_SOURCES_STAGE,
    ORIGIN_UNKNOWN,
    STAGE_ID_PREFIX,
    stage_of_phase,
    stage_specific,
    stage_table,
    stage_value,
)

REGISTRY = load_offline_registry()
LETTUCE = "crop:lactuca_sativa"
TOMATO = "crop:solanum_lycopersicum"
CROP = "crop:test"


def _registry() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    for item in (*REGISTRY.crops, *REGISTRY.varieties, *REGISTRY.sources, *REGISTRY.source_values, *REGISTRY.registry_values):
        glob.add(item.__class__(**{f: getattr(item, f) for f in item.__dataclass_fields__}))
    return glob


def _glob() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    glob.add(Crop(id=CROP, name="Test crop", scientific_name="Testus testus", from_registry=True))
    return glob


def _sv(glob: Repository, sv_id: str, quantity: Quantity, low: float | None, high: float | None, stage: str = "", **kw: object) -> SourceValue:
    value = SourceValue(id=sv_id, crop_id=CROP, quantity=quantity, minimum=low, maximum=high, unit=kw.pop("unit", "mS/cm"), stage=stage, **kw)
    glob.add(value)
    return value


def _rv(glob: Repository, rv_id: str, quantity: Quantity, low: float, high: float, method: str = "", ids: tuple[str, ...] = (), **kw: object) -> RegistryValue:
    value = RegistryValue(
        id=rv_id, crop_id=CROP, quantity=quantity, minimum=low, maximum=high, unit=kw.pop("unit", "mS/cm"), growing_method=method,
        source_value_ids=ids, **kw,
    )  # fmt: skip
    glob.add(value)
    return value


# ---- the phase-to-stage table ------------------------------------------------------------------------------------------


def test_phase_keys_map_to_stages_and_unknown_phases_are_not_guessed():
    assert stage_of_phase("propagation") == "seedling"
    assert stage_of_phase("vegetative") == "vegetative"
    assert stage_of_phase("flowering") == stage_of_phase("fruiting") == "flowering_fruiting"
    assert stage_of_phase("to_harvest") is None
    assert stage_of_phase("my own phase") is None
    assert stage_of_phase(None) is None


# ---- the resolver ------------------------------------------------------------------------------------------------------


def test_registry_value_of_the_stage_wins():
    glob = _glob()
    _sv(glob, "sv:a", Quantity.DLI, 10, 12, "seedling", unit="mol/m2/d")
    _rv(glob, "rv:stage", Quantity.DLI, 10, 12, "transplant_production", ("sv:a",), unit="mol/m2/d")
    _rv(glob, "rv:wide", Quantity.DLI, 14, 17, "", unit="mol/m2/d")
    value = stage_value(glob, CROP, Quantity.DLI, "seedling")
    assert value.origin == ORIGIN_REGISTRY_STAGE and value.stage_specific
    assert (value.minimum, value.maximum, value.id) == (10, 12, "rv:stage")
    assert value.note.key == "registry.stage_value_registry"


def test_value_built_from_unused_stage_source_values_spans_them():
    glob = _glob()
    _sv(glob, "sv:veg1", Quantity.EC, 1.2, 1.4, "vegetative", basis=ValueBasis.EC_TOTAL)
    _sv(glob, "sv:veg2", Quantity.EC, 1.6, 1.8, "vegetative", basis=ValueBasis.EC_TOTAL)
    _sv(glob, "sv:wide", Quantity.EC, 1.5, 2.5, "", basis=ValueBasis.EC_TOTAL)
    _rv(glob, "rv:wide", Quantity.EC, 1.5, 2.5, "hydroponic", ("sv:wide",), basis=ValueBasis.EC_TOTAL)
    value = stage_value(glob, CROP, Quantity.EC, "vegetative")
    assert value.origin == ORIGIN_SOURCES_STAGE
    assert (value.minimum, value.maximum) == (1.2, 1.8)  # the span of the sources, never their mean
    assert value.source_value_ids == ("sv:veg1", "sv:veg2") and value.registry_value_ids == ()
    assert value.id.startswith(STAGE_ID_PREFIX) and value.basis == ValueBasis.EC_TOTAL.value
    assert value.note.key == "registry.stage_value_sources" and value.note.params["count"] == 2


@pytest.mark.parametrize(
    ("stage_bases", "crop_basis"),
    [
        ((ValueBasis.EC_ADDITION_TO_SOURCE_WATER,), ValueBasis.EC_TOTAL),  # another basis than the value it replaces
        ((ValueBasis.EC_TOTAL, ValueBasis.EC_ADDITION_TO_SOURCE_WATER), ValueBasis.EC_TOTAL),  # mixed stage sources: unknown
        ((ValueBasis.EC_TOTAL,), ValueBasis.EC_UNKNOWN),  # the crop-wide basis is unknown
        ((None,), ValueBasis.EC_TOTAL),  # the stage basis is not stated
    ],
)
def test_ec_stage_value_needs_the_basis_of_the_crop_wide_value(stage_bases, crop_basis):
    glob = _glob()
    for index, basis in enumerate(stage_bases):
        _sv(glob, f"sv:s{index}", Quantity.EC, 1.2, 1.2, "seedling", basis=basis)
    _rv(glob, "rv:wide", Quantity.EC, 1.5, 2.5, "hydroponic", basis=crop_basis)
    assert stage_specific(glob, CROP, Quantity.EC, "seedling") is None
    value = stage_value(glob, CROP, Quantity.EC, "seedling")
    assert value.origin == ORIGIN_CROP_WIDE and (value.minimum, value.maximum) == (1.5, 2.5)
    assert value.note.key == "registry.stage_value_basis_mismatch"
    assert value.note.params["crop_basis"] == crop_basis.value


def test_ec_stage_value_without_a_crop_wide_value_to_compare_is_not_built():
    glob = _glob()
    _sv(glob, "sv:s", Quantity.EC, 1.2, 1.2, "seedling", basis=ValueBasis.EC_TOTAL)
    assert stage_specific(glob, CROP, Quantity.EC, "seedling") is None
    assert stage_value(glob, CROP, Quantity.EC, "seedling").origin == ORIGIN_UNKNOWN


def test_ph_stage_value_needs_the_same_basis_too():
    glob = _glob()
    _sv(glob, "sv:s", Quantity.PH, 5.8, 6.2, "flowering_fruiting", unit="pH", basis=ValueBasis.PH_SUBSTRATE)
    _rv(glob, "rv:wide", Quantity.PH, 5.5, 6.5, "hydroponic", unit="pH", basis=ValueBasis.PH_NUTRIENT_SOLUTION)
    assert stage_value(glob, CROP, Quantity.PH, "flowering_fruiting").note.key == "registry.stage_value_basis_mismatch"
    glob.update(SourceValue(id="sv:s", crop_id=CROP, quantity=Quantity.PH, minimum=5.8, maximum=6.2, unit="pH", stage="flowering_fruiting",
                            basis=ValueBasis.PH_NUTRIENT_SOLUTION))
    built = stage_value(glob, CROP, Quantity.PH, "flowering_fruiting")
    assert built.origin == ORIGIN_SOURCES_STAGE and (built.minimum, built.maximum) == (5.8, 6.2)


@pytest.mark.parametrize(
    "extra",
    [
        {"context": (ValueContext.EXPERIMENT_SETTING,)},
        {"context": (ValueContext.MICROGREENS,)},
        {"variety": "Some cultivar"},
        {"system": "soil"},
        {"growing_method": "soil"},
        {"basis": ValueBasis.PH_SOIL},
    ],
)
def test_excluded_source_values_form_no_stage_value_and_the_crop_wide_value_says_so(extra):
    glob = _glob()
    _sv(glob, "sv:stage", Quantity.PH, 5.0, 5.2, "vegetative", unit="pH", **extra)
    _rv(glob, "rv:wide", Quantity.PH, 5.5, 6.5, "hydroponic", unit="pH")
    value = stage_value(glob, CROP, Quantity.PH, "vegetative")
    assert value.origin == ORIGIN_CROP_WIDE and not value.stage_specific
    assert (value.minimum, value.maximum) == (5.5, 6.5)
    assert value.note.key == "registry.stage_value_crop_wide"


def test_an_open_bound_forms_no_stage_value():
    glob = _glob()
    _sv(glob, "sv:open", Quantity.DLI, 30, None, "flowering_fruiting", unit="mol/m2/d")
    assert stage_specific(glob, CROP, Quantity.DLI, "flowering_fruiting") is None


def test_crop_wide_value_that_already_holds_the_stage_sources_says_it_covers_the_stage():
    glob = _glob()
    _sv(glob, "sv:veg", Quantity.PH, 5.6, 6.0, "vegetative", unit="pH")
    _rv(glob, "rv:wide", Quantity.PH, 5.5, 6.0, "hydroponic", ("sv:veg",), unit="pH")
    value = stage_value(glob, CROP, Quantity.PH, "vegetative")
    assert value.origin == ORIGIN_CROP_WIDE and value.note.key == "registry.stage_value_crop_wide_covers"
    assert (value.minimum, value.maximum) == (5.5, 6.0)


def test_nothing_known_is_unknown_and_never_invented():
    glob = _glob()
    value = stage_value(glob, CROP, Quantity.PPFD, "seedling")
    assert value.origin == ORIGIN_UNKNOWN and value.minimum is None and value.maximum is None
    assert value.note.key == "registry.stage_value_unknown"


def test_units_that_do_not_compare_build_no_value():
    glob = _glob()
    _sv(glob, "sv:1", Quantity.EC, 1.2, 1.2, "seedling", unit="mS/cm")
    _sv(glob, "sv:2", Quantity.EC, 800, 800, "seedling", unit="ppm")
    assert stage_specific(glob, CROP, Quantity.EC, "seedling") is None


def test_a_variety_value_of_the_stage_replaces_the_crop_value_and_its_named_sources_count():
    glob = _glob()
    glob.add(CropVariety(id="variety:x", name="Cultivar X", crop_id=CROP))
    _rv(glob, "rv:crop_stage", Quantity.DLI, 12, 14, "vegetative", unit="mol/m2/d")
    _rv(glob, "rv:var_stage", Quantity.DLI, 16, 18, "vegetative", unit="mol/m2/d", variety_id="variety:x")
    assert stage_value(glob, CROP, Quantity.DLI, "vegetative").id == "rv:crop_stage"
    assert stage_value(glob, CROP, Quantity.DLI, "vegetative", "variety:x").id == "rv:var_stage"
    _sv(glob, "sv:var", Quantity.PPFD, 300, 400, "vegetative", unit="umol/m2/s", variety="cultivar x")
    assert stage_specific(glob, CROP, Quantity.PPFD, "vegetative") is None  # another variety's statement
    built = stage_specific(glob, CROP, Quantity.PPFD, "vegetative", "variety:x")
    assert built is not None and (built.minimum, built.maximum) == (300, 400)


def test_stage_table_lists_quantities_with_a_stage_value_for_every_stage():
    glob = _glob()
    _sv(glob, "sv:s", Quantity.EC, 1.2, 1.2, "seedling", basis=ValueBasis.EC_TOTAL)
    _rv(glob, "rv:wide", Quantity.EC, 1.5, 2.5, "hydroponic", basis=ValueBasis.EC_TOTAL)
    _rv(glob, "rv:dli", Quantity.DLI, 14, 17, "", unit="mol/m2/d")  # crop-wide only: shown elsewhere, not in the table
    rows = stage_table(glob, glob.get(Crop, CROP))
    assert [(r.quantity, r.stage, r.origin) for r in rows] == [
        ("ec", "seedling", ORIGIN_SOURCES_STAGE), ("ec", "vegetative", ORIGIN_CROP_WIDE), ("ec", "flowering_fruiting", ORIGIN_CROP_WIDE),
    ]  # fmt: skip
    assert rows[0].as_dict()["note"].key == "registry.stage_value_sources"


# ---- the shipped registry and the pH/EC selection of the tank check ------------------------------------------------------


def test_shipped_registry_gives_stage_values_only_where_sources_state_them():
    glob = _registry()
    counts: dict[str, int] = {}
    built = set()
    for crop in glob.list(Crop):
        for row in stage_table(glob, crop):
            counts[row.origin] = counts.get(row.origin, 0) + 1
            if row.origin == ORIGIN_SOURCES_STAGE:
                built.add((crop.id, row.quantity, row.stage))
                assert row.source_value_ids and all(glob.get(SourceValue, s).stage == row.stage for s in row.source_value_ids)
    assert (LETTUCE, "ec", "seedling") not in built  # an EC "addition to source water" against a crop-wide EC of unknown basis
    assert ("crop:mentha_piperita", "day_temperature_optimum", "seedling") in built
    lettuce = stage_value(glob, LETTUCE, Quantity.EC, "seedling")
    assert lettuce.origin == ORIGIN_CROP_WIDE and lettuce.note.key == "registry.stage_value_basis_mismatch"
    assert lettuce.note.params["stage_basis"] == "ec_addition_to_source_water" and lettuce.note.params["crop_basis"] == "ec_unknown"
    rows = {(r.quantity, r.stage): r for r in stage_table(glob, glob.get(Crop, LETTUCE))}
    assert rows[("ec", "seedling")].note.key == "registry.stage_value_basis_mismatch"  # the library says why
    assert counts[ORIGIN_REGISTRY_STAGE] > 0 and counts[ORIGIN_CROP_WIDE] > 0
    for crop_id, quantity, stage in built:  # every built value rests on context-free source values of its stage
        for sv in glob.list(SourceValue):
            if sv.crop_id == crop_id and sv.quantity.value == quantity and sv.stage == stage and sv.id in stage_value(glob, crop_id, Quantity(quantity), stage).source_value_ids:
                assert not sv.context


def test_tank_check_ranges_use_the_stage_value_and_name_the_fallback():
    glob = _glob()
    _sv(glob, "sv:s", Quantity.EC, 1.2, 1.2, "seedling", basis=ValueBasis.EC_TOTAL)
    _rv(glob, "rv:wide", Quantity.EC, 1.5, 2.5, "hydroponic", basis=ValueBasis.EC_TOTAL)
    low, high, pool, scope = registry_ranges(glob, CROP, None, "propagation")[Quantity.EC]
    assert (low, high) == (1.2, 1.2) and scope == ["stage seedling"]
    assert pool[0].id.startswith(STAGE_ID_PREFIX)  # a transient value, never a stored registry value
    assert all(v.id != pool[0].id for v in glob.list(RegistryValue))
    glob = _registry()
    seedling = registry_ranges(glob, LETTUCE, None, "propagation")  # the basis differs: no false tank conflict
    assert (seedling[Quantity.EC][0], seedling[Quantity.EC][1]) == (1.4, 1.8)
    assert seedling[Quantity.EC][3] == ["crop-wide, no own value for stage seedling", "hydroponics"]
    assert seedling[Quantity.PH][3] == ["crop-wide, no own value for stage seedling", "hydroponics"]
    later = registry_ranges(glob, LETTUCE, None, "to_harvest")  # not mapped to a stage: crop-wide, said as before
    assert later[Quantity.EC][3] == ["hydroponics"] and (later[Quantity.EC][0], later[Quantity.EC][1]) == (1.4, 1.8)
    tomato = registry_ranges(glob, TOMATO, None, "flowering")
    assert tomato[Quantity.PH][3][0] == "crop-wide, no own value for stage flowering_fruiting"


# ---- own climate values -----------------------------------------------------------------------------------------------


def _own_crop(glob: Repository, **climate: object) -> Crop:
    crop = Crop(id="crop:own", name="My crop", scientific_name="Ownus cropus", climate=ClimateData(**climate))
    glob.add(crop)
    return crop


def test_own_crop_without_climate_values_stays_unknown():
    needs = crop_needs(Repository(GLOBAL_KINDS), _own_crop(Repository(GLOBAL_KINDS)))
    assert not needs.known(False) and needs.tender is None


def test_own_frost_limit_is_the_frost_gate():
    glob = Repository(GLOBAL_KINDS)
    needs = crop_needs(glob, _own_crop(glob, frost_limit=-2.0))
    assert needs.known(False) and needs.tender is True and needs.frost_basis == "own_frost_limit"
    assert needs.frost_gate == (-2.0, -2.0)
    assert any(getattr(b, "key", "") == "climate.own_frost_limit" for b in needs.basis)


def test_own_frost_limit_wins_over_the_class_and_the_registry_limit():
    glob = _registry()
    crop = next(c for c in glob.list(Crop) if c.id == "crop:spinacia_oleracea")
    plain = crop_needs(glob, crop)
    import dataclasses

    own = dataclasses.replace(crop, climate=dataclasses.replace(crop.climate, frost_limit=1.5, frost_sensitivity=FrostSensitivity.HARDY))
    glob.update(own)
    needs = crop_needs(glob, own)
    assert needs.frost_gate == (1.5, 1.5) and needs.frost_basis == "own_frost_limit"
    assert plain.frost_basis != "own_frost_limit"


def test_own_frost_class_makes_the_check_known():
    glob = Repository(GLOBAL_KINDS)
    needs = crop_needs(glob, _own_crop(glob, frost_sensitivity=FrostSensitivity.SENSITIVE))
    assert needs.known(False) and needs.frost_gate == (0.0, 0.0)


def test_climate_pairs_are_validated():
    with pytest.raises(ValidationFailed):
        Crop(name="x", scientific_name="X x", climate=ClimateData(root_zone_temperature_min=25, root_zone_temperature_max=18)).validate()
    Crop(name="x", scientific_name="X x", climate=ClimateData(frost_limit=-30)).validate()  # no plausibility limit is invented


def test_own_root_zone_limits_check_the_solution_temperature():
    glob = Repository(GLOBAL_KINDS)
    _own_crop(glob, root_zone_temperature_min=18.0, root_zone_temperature_max=24.0)
    assert root_zone_check(glob, "crop:own", None, 16.0).state == STATE_TOO_COLD
    assert root_zone_check(glob, "crop:own", None, 26.0).state == STATE_TOO_WARM
    ok = root_zone_check(glob, "crop:own", None, 20.0)
    assert ok.state == STATE_OK and (ok.minimum, ok.maximum) == (18.0, 24.0)
    assert ok.reasons[0].key == "conditions.root_zone_own_limits"
    missing = root_zone_check(glob, "crop:own", None, None)
    assert missing.state == STATE_NOT_CHECKED and [r.key for r in missing.reasons] == ["conditions.root_zone_own_limits", "conditions.no_reading"]


def test_own_root_zone_minimum_replaces_the_registry_minimum_only():
    glob = _glob()
    glob.update(Crop(id=CROP, name="Test crop", scientific_name="Testus testus", climate=ClimateData(root_zone_temperature_min=15.0)))
    _rv(glob, "rv:min", Quantity.ROOT_ZONE_TEMPERATURE_MIN, 18, 20, unit="degC")
    _rv(glob, "rv:max", Quantity.ROOT_ZONE_TEMPERATURE_MAX, 26, 28, unit="degC")
    assert root_zone_check(glob, CROP, None, 16.0).state == STATE_OK  # the own 15 degC, not the registry 18..20
    assert root_zone_check(glob, CROP, None, 27.0).state == STATE_BORDERLINE  # the registry maximum still holds


# ---- own crop names ----------------------------------------------------------------------------------------------------


def test_rename_keeps_the_old_name_as_a_former_name():
    crop = Crop(id="crop:own", name="Mine", scientific_name="Ocimum basilicum var. x")
    renamed = rename_crop(crop, "Ocimum minimum")
    assert renamed.id == crop.id and renamed.scientific_name == "Ocimum minimum"
    assert renamed.former_scientific_names == ("Ocimum basilicum var. x",)
    back = rename_crop(renamed, "ocimum basilicum var. X")  # renamed back: the current name is never also a former one
    assert back.scientific_name == "ocimum basilicum var. X" and back.former_scientific_names == ("Ocimum minimum",)


def test_same_name_in_another_spelling_is_no_rename():
    crop = Crop(id="crop:own", name="Mine", scientific_name="Ocimum minimum")
    assert rename_crop(crop, "OCIMUM MINIMUM").former_scientific_names == ()


def test_synonym_lists_are_replaced_cleaned_and_cleared():
    crop = Crop(id="crop:own", name="Mine", scientific_name="Ocimum minimum", common_names_de=("Alt",))
    named = rename_crop(crop, lists={"common_names_de": [" Buschbasilikum ", "Griechischer Basilikum", "buschbasilikum", ""]})
    assert named.common_names_de == ("Buschbasilikum", "Griechischer Basilikum") and named.common_names_en == ()
    assert rename_crop(named, cleared=["common_names_de"]).common_names_de == ()
    assert clean_names(["a", "A", " b "]) == ("a", "b")


def test_registry_crop_names_are_refused():
    with pytest.raises(ValidationFailed) as caught:
        rename_crop(Crop(name="Reg", scientific_name="Regus", from_registry=True), "Other")
    assert caught.value.translation_key == "crop_names_registry_owned"


def test_empty_scientific_name_is_refused():
    with pytest.raises(ValidationFailed):
        rename_crop(Crop(name="Mine", scientific_name="Ocimum minimum"), "  ")


# ---- the checker marks beside the source values -------------------------------------------------------------------------


def test_check_marks_are_kept_beside_the_source_values_and_replaced_on_the_next_check():
    glob = _registry()
    before = {v.id: v.validation_marks for v in glob.list(SourceValue)}
    report = check_source_values(list(REGISTRY.source_values), list(REGISTRY.sources)).value
    assert report is not None
    at = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
    record = record_check_marks(glob, report, loaded_version(glob), at)
    assert record.id == CHECK_MARKS_ID and record.registry_version == "offline-11" and record.checked_at == at
    assert record.marks and all(isinstance(m, str) for marks in record.marks.values() for m in marks)
    marked = {f.value_id for f in report.findings if f.marks}
    assert set(record.marks) == marked
    assert {v.id: v.validation_marks for v in glob.list(SourceValue)} == before  # the source values are not touched
    later = record_check_marks(glob, report, "offline-12", at)  # a release after the loaded one
    assert check_marks_of(glob) == later and len(glob.list(RegistryCheckMarks)) == 1
    assert marks_row(later, loaded_version(glob))["current"] is False
    assert marks_row(None, "offline-10") == {"checked_at": None, "registry_version": None, "current": False}


def test_check_marks_survive_the_store_round_trip():
    glob = Repository(GLOBAL_KINDS)
    report = checker.CheckReport(findings=(checker.ValueFinding("sv:x", frozenset({ValidationMark.DEVIATING})),))
    record_check_marks(glob, report, "offline-10", datetime(2026, 11, 5, tzinfo=UTC))
    reloaded = Repository.from_document(glob.to_document(), GLOBAL_KINDS)
    assert check_marks_of(reloaded).marks == {"sv:x": ("deviating",)}


def test_a_document_without_check_marks_loads():
    glob = Repository(GLOBAL_KINDS)
    document = glob.to_document()
    document["records"].pop("RegistryCheckMarks", None)
    assert check_marks_of(Repository.from_document(document, GLOBAL_KINDS)) is None


def test_plausible_ranges_stay_unset():
    """Stage B2 decision (BACKLOG): a recommendation range is no plausibility limit; no sourced plausibility limit exists."""
    assert checker.PLAUSIBLE_RANGES == {Quantity.PH: (None, None), Quantity.EC: (None, None)}

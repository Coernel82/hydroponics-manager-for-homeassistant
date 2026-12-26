"""Stage NR: nutrient recipes from the registry (view, choice, proposal), the fertilizer dose (NNLS) and crop conditions.

Pure: the offline registry gives real recipes (tomato, basil ...); synthetic source values give the cases the registry does not
hold (a contradictory recipe, a soil recipe, two crops with different recipes).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.crop_conditions import (
    STATE_BORDERLINE,
    STATE_NOT_CHECKED,
    STATE_OK,
    STATE_TOO_COLD,
    STATE_TOO_HIGH,
    STATE_TOO_WARM,
    plants_per_m2,
    root_zone_check,
    vpd_check,
)
from custom_components.hydroponics_manager.core.fertilizer_fit import fit_dose, nnls
from custom_components.hydroponics_manager.core.interfaces import Interfaces, SeriesPoint
from custom_components.hydroponics_manager.core.model.circuit import (
    Circuit,
    Fertilizer,
    MeasuredQuantity,
    Recipe,
    RecipeItem,
    SensorAssignment,
)
from custom_components.hydroponics_manager.core.model.container import ContainerType, Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import (
    Crop,
    GrowingSystem,
    ParameterGroup,
    Quantity,
    RegistryValue,
    Source,
    SourceValue,
    ValueContext,
)
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting, PlantingEvent, PlantingEventKind, PlantingStatus
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.nutrient_recipes import (
    ELEMENTS,
    KIND_CONTRADICTORY,
    KIND_MICROGREENS,
    KIND_RECOMMENDATION,
    KIND_SOIL,
    KIND_TRIAL,
    choose_for_crop,
    circuit_crops,
    circuit_system,
    classify,
    deviations,
    find_entry,
    propose_for_circuit,
    recipe_entries,
)
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import ResultStatus

REGISTRY = load_offline_registry()
TOMATO = "crop:solanum_lycopersicum"
BASIL = "crop:ocimum_basilicum"
NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)


def _registry() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    for item in (*REGISTRY.crops, *REGISTRY.varieties, *REGISTRY.sources, *REGISTRY.source_values, *REGISTRY.registry_values):
        glob.add(item.__class__(**{f: getattr(item, f) for f in item.__dataclass_fields__}))
    return glob


def _recipe(glob: Repository, crop: str, group: str, values: dict[str, float], *, stage: str = "", system: str = "",
            context: tuple[ValueContext, ...] = (), source: str = "source:test", name: str = "Test recipe") -> None:  # fmt: skip
    for element, value in values.items():
        glob.add(
            SourceValue(
                id=f"sv:{group}:{element}", name=f"sv:{group}:{element}", crop_id=crop, quantity=Quantity(element), minimum=value,
                maximum=value, unit="mg/L", parameter_group=ParameterGroup(group_id=group, context=name), source_id=source,
                stage=stage, system=system, context=context,
            )
        )  # fmt: skip


def _synthetic() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    glob.add(Source(id="source:test", name="Test source", url="https://example.org"))
    for crop_id in ("crop:a", "crop:b", "crop:c"):
        glob.add(Crop(id=crop_id, name=crop_id, scientific_name=crop_id))
    return glob


# ---- classification and the registry data ------------------------------------------------------------------------------


def test_classification_most_restrictive_context_wins():
    assert classify(()) == KIND_RECOMMENDATION
    assert classify(("experiment_setting",)) == KIND_TRIAL
    assert classify(("experiment_result",)) == KIND_TRIAL
    assert classify(("microgreens", "experiment_setting")) == KIND_MICROGREENS
    assert classify(("soil_culture", "experiment_setting")) == KIND_SOIL
    assert classify((), "soil") == KIND_SOIL
    assert classify(("soil_culture", "source_inconsistent")) == KIND_CONTRADICTORY


def test_registry_recipes_carry_kind_stage_system_sources_and_evidence():
    glob = _registry()
    tomato = recipe_entries(glob, TOMATO)
    assert {(e.stage, e.system, e.kind) for e in tomato} >= {
        ("vegetative", "", KIND_RECOMMENDATION), ("flowering_fruiting", "", KIND_RECOMMENDATION), ("", "substrate", KIND_RECOMMENDATION),
    }  # fmt: skip
    early = next(e for e in tomato if e.stage == "vegetative")
    assert early.proposable and early.sources and early.sources[0].url and early.evidence == "university_extension"
    assert early.target("nutrient_n").mid == 70.0
    assert [t.element for t in early.elements] == [e for e in ELEMENTS if early.target(e) is not None]  # table order
    basil = recipe_entries(glob, BASIL)
    assert basil and all(e.kind == KIND_TRIAL for e in basil)
    micro = recipe_entries(glob, "crop:brassica_juncea")
    assert micro and all(e.kind == KIND_MICROGREENS and not e.proposable for e in micro)


def test_deviation_in_percent_of_the_midpoint_and_unknown_is_not_zero():
    glob = _registry()
    early = next(e for e in recipe_entries(glob, TOMATO) if e.stage == "vegetative")
    rows = {d.element: d for d in deviations({"nutrient_n": 77.0, "nutrient_k": None}, early)}
    assert rows["nutrient_n"].percent == pytest.approx(10.0) and rows["nutrient_n"].inside is False
    assert rows["nutrient_k"].percent is None and rows["nutrient_k"].inside is None
    assert rows["nutrient_ca"].value is None and rows["nutrient_ca"].percent is None  # not given: unknown, never 0


# ---- choosing a recipe for a crop ---------------------------------------------------------------------------------------


def test_the_phase_maps_to_the_stage_and_the_stage_decides():
    glob = _registry()
    veg = choose_for_crop(glob, TOMATO, phase_key="vegetative")
    assert veg.chosen.stage == "vegetative" and veg.stage == "vegetative"
    assert any(n.key == "nutrient_recipes.stage_from_phase" for n in veg.reasons)
    fruit = choose_for_crop(glob, TOMATO, phase_key="flowering")
    assert fruit.chosen.stage == "flowering_fruiting"
    assert fruit.chosen.target("nutrient_n").mid == 150.0
    given = choose_for_crop(glob, TOMATO, phase_key="to_harvest", stage="flowering_fruiting")
    assert given.chosen.stage == "flowering_fruiting" and any(n.key == "nutrient_recipes.stage_given" for n in given.reasons)


def test_an_unmapped_phase_uses_stage_free_recipes_and_is_never_guessed():
    glob = _registry()
    unmapped = choose_for_crop(glob, TOMATO, phase_key="to_harvest")
    assert unmapped.chosen.stage == "" and unmapped.chosen.system == "substrate"  # the whole-crop recipe
    assert any(n.key == "nutrient_recipes.stage_unmapped_neutral" for n in unmapped.reasons)
    pepper = choose_for_crop(glob, "crop:capsicum_annuum", phase_key="to_harvest")  # vegetative AND fruiting, no neutral one
    assert pepper.chosen is None and any(c.key == "nutrient_recipes.cause_stage_ambiguous" for c in pepper.causes)
    still = choose_for_crop(glob, "crop:capsicum_annuum", phase_key="to_harvest", stage="vegetative")
    assert still.chosen.stage == "vegetative"


def test_trial_only_crops_get_a_labelled_trial_and_microgreens_nothing():
    glob = _registry()
    basil = choose_for_crop(glob, BASIL, phase_key="vegetative", system="dwc")
    assert basil.chosen.kind == KIND_TRIAL and any(n.key == "nutrient_recipes.trial_fallback" for n in basil.reasons)
    mustard = choose_for_crop(glob, "crop:brassica_juncea", phase_key="propagation")
    assert mustard.chosen is None and mustard.entries  # shown, never proposed
    assert any(c.key == "nutrient_recipes.cause_no_usable_recipe" for c in mustard.causes)
    assert all(reason.startswith("kind:") for _, reason in mustard.excluded)
    none = choose_for_crop(glob, "crop:allium_cepa", phase_key="vegetative")
    assert none.chosen is None and any(c.key == "nutrient_recipes.cause_no_recipe" for c in none.causes)


def test_contradictory_and_soil_recipes_are_shown_and_never_the_default():
    glob = _synthetic()
    _recipe(glob, "crop:a", "recipe:bad", {"nutrient_n": 10.0, "nutrient_k": 10.0}, context=(ValueContext.SOURCE_INCONSISTENT,), name="Bad")
    _recipe(glob, "crop:a", "recipe:soil", {"nutrient_n": 20.0}, context=(ValueContext.SOIL_CULTURE,), system="soil", name="Soil")
    shown = recipe_entries(glob, "crop:a")
    assert {e.kind for e in shown} == {KIND_CONTRADICTORY, KIND_SOIL} and not any(e.proposable for e in shown)
    picked = choose_for_crop(glob, "crop:a", phase_key="vegetative")
    assert picked.chosen is None and len(picked.entries) == 2
    # even with a good recipe beside them (listed first, lower numbers, better evidence) they stay out
    _recipe(glob, "crop:a", "recipe:ok", {"nutrient_n": 150.0, "nutrient_k": 200.0}, name="OK")
    picked = choose_for_crop(glob, "crop:a", phase_key="vegetative")
    assert picked.chosen.group_id == "recipe:ok"
    assert {g for g, _ in picked.excluded} == {"recipe:bad", "recipe:soil"}
    assert find_entry(glob, "recipe:bad").kind == KIND_CONTRADICTORY


def test_ranking_prefers_recommendation_stage_system_and_variety():
    glob = _synthetic()
    _recipe(glob, "crop:a", "recipe:trial_exact", {"nutrient_n": 100.0}, stage="vegetative", system="nft", context=(ValueContext.EXPERIMENT_SETTING,))
    _recipe(glob, "crop:a", "recipe:neutral", {"nutrient_n": 110.0})
    _recipe(glob, "crop:a", "recipe:stage", {"nutrient_n": 120.0}, stage="vegetative")
    _recipe(glob, "crop:a", "recipe:stage_nft", {"nutrient_n": 130.0}, stage="vegetative", system="nft")
    _recipe(glob, "crop:a", "recipe:stage_dwc", {"nutrient_n": 140.0}, stage="vegetative", system="dwc")
    nft = choose_for_crop(glob, "crop:a", phase_key="vegetative", system="nft")
    assert nft.chosen.group_id == "recipe:stage_nft"
    assert "recipe:stage_dwc" in {g for g, r in nft.excluded if r == "system"}  # another system is left out, not ranked
    assert [a.group_id for a in nft.alternatives][:2] == ["recipe:stage", "recipe:neutral"]  # alternatives stay listed
    free = choose_for_crop(glob, "crop:a", phase_key="vegetative")
    assert free.chosen.group_id == "recipe:stage"  # no system known: a system-free recipe of the stage first, by registry order
    assert free.chosen.kind == KIND_RECOMMENDATION


# ---- crops sharing a circuit -------------------------------------------------------------------------------------------


def _two_crops() -> Repository:
    glob = _synthetic()
    _recipe(glob, "crop:a", "recipe:a", {"nutrient_n": 150.0, "nutrient_k": 300.0}, stage="vegetative", name="A")
    _recipe(glob, "crop:b", "recipe:b", {"nutrient_n": 80.0, "nutrient_k": 120.0, "nutrient_ca": 90.0}, stage="vegetative", name="B")
    _recipe(glob, "crop:c", "recipe:c", {"nutrient_n": 150.0, "nutrient_k": 300.0}, stage="vegetative", name="C")
    return glob


def test_one_recipe_for_one_crop_is_no_conflict():
    glob = _two_crops()
    proposal = propose_for_circuit("c1", None, [choose_for_crop(glob, "crop:a", phase_key="vegetative")])
    assert proposal.chosen.group_id == "recipe:a" and proposal.chosen_crop_id == "crop:a" and not proposal.conflict


def test_crops_with_different_recipes_conflict_and_the_compromise_is_proposed_with_the_old_pick_as_alternative():
    glob = _two_crops()
    per_crop = [choose_for_crop(glob, c, phase_key="vegetative") for c in ("crop:a", "crop:b")]
    proposal = propose_for_circuit("c1", None, per_crop)
    assert proposal.conflict and proposal.chosen.kind == "compromise" and proposal.chosen_crop_id is None
    assert proposal.chosen.group_id == "compromise:c1" and proposal.chosen.sources == ()
    values = {t.element: t.mid for t in proposal.chosen.elements}
    assert values["nutrient_n"] == pytest.approx(2 / (1 / 80 + 1 / 150))  # minimax between the two single values
    assert values["nutrient_k"] == pytest.approx(2 / (1 / 120 + 1 / 300))
    assert values["nutrient_ca"] == 90.0  # only crop b states it: it is the only constraint
    assert {c.element for c in proposal.element_conflicts} == {"nutrient_n", "nutrient_k"}  # targets that do not even overlap
    assert proposal.compromise.status == "not_tolerated" and proposal.compromise.worst_percent == pytest.approx(42.857, abs=0.01)
    assert any(r.key == "nutrient_compromise.chosen_compromise" for r in proposal.reasons)
    alternative = proposal.alternative_single_recipe  # the old conservative pick stays available, labelled
    assert alternative.recipe.group_id == "recipe:b" and alternative.crop_id == "crop:b"
    assert any(r.key == "nutrient_recipes.rule_conservative" for r in alternative.reasons)
    ((other, loss),) = alternative.against_others
    assert other == "crop:a" and {d.element: round(d.percent) for d in loss} == {"nutrient_n": -47, "nutrient_k": -60}
    assert {c for c, _ in proposal.against_others} == {"crop:a", "crop:b"}


def test_equal_recipes_of_two_crops_do_not_conflict_and_a_crop_without_recipe_is_named():
    glob = _two_crops()
    same = propose_for_circuit("c1", None, [choose_for_crop(glob, c, phase_key="vegetative") for c in ("crop:a", "crop:c")])
    assert same.conflict is True and same.chosen is not None  # two distinct recipes (even equal numbers) are still two sources
    missing = propose_for_circuit("c1", None, [choose_for_crop(glob, "crop:a", phase_key="vegetative"), choose_for_crop(glob, "crop:zz")])
    assert missing.chosen.group_id == "recipe:a" and any(c.key == "nutrient_recipes.crop_without_recipe" for c in missing.causes)
    empty = propose_for_circuit("c1", None, [])
    assert empty.chosen is None and empty.causes[0].key == "nutrient_recipes.no_crops"


def test_recipes_sharing_no_element_get_a_compromise_that_constrains_nothing_and_no_alternative():
    glob = _synthetic()
    _recipe(glob, "crop:a", "recipe:a", {"nutrient_n": 100.0}, stage="vegetative")
    _recipe(glob, "crop:b", "recipe:b", {"nutrient_k": 100.0}, stage="vegetative")
    proposal = propose_for_circuit("c1", None, [choose_for_crop(glob, c, phase_key="vegetative") for c in ("crop:a", "crop:b")])
    assert proposal.conflict and proposal.compromise.status == "ok"
    assert {t.element: t.mid for t in proposal.chosen.elements} == {"nutrient_n": 100.0, "nutrient_k": 100.0}
    assert proposal.alternative_single_recipe is None
    assert any(c.key == "nutrient_recipes.cause_no_common_elements" for c in proposal.causes)


# ---- NNLS and the fertilizer dose --------------------------------------------------------------------------------------


def test_nnls_solves_exact_and_clips_negative_solutions():
    x = nnls([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]], [2.0, 3.0, 5.0])
    assert x == pytest.approx([2.0, 3.0], abs=1e-8)
    # the unconstrained solution would be (2, -1): the constrained one has x2 = 0
    x = nnls([[1.0, 1.0], [0.0, 1.0]], [2.0, -1.0])
    assert x[1] == 0.0 and x[0] >= 0
    assert nnls([[1.0]], [-4.0]) == [0.0]
    assert nnls([], []) == []


def test_nnls_handles_collinear_columns_and_is_deterministic():
    a = [[1.0, 2.0], [2.0, 4.0], [3.0, 6.0]]
    first = nnls(a, [1.0, 2.0, 3.0])
    assert nnls(a, [1.0, 2.0, 3.0]) == first
    assert 1.0 * first[0] + 2.0 * first[1] == pytest.approx(1.0, abs=1e-6)
    assert all(v >= 0 for v in first)


def _fert(name: str, composition: dict[str, float], basis: str | None = "ml") -> Fertilizer:
    return Fertilizer(name=name, composition=composition, composition_basis=basis if composition else None)


def test_the_dose_meets_the_recipe_exactly_when_the_compositions_allow_it():
    glob = _synthetic()
    _recipe(glob, "crop:a", "recipe:r", {"nutrient_n": 100.0, "nutrient_p": 20.0, "nutrient_k": 150.0})
    entry = find_entry(glob, "recipe:r")
    a = _fert("A", {"nutrient_n": 100.0, "nutrient_k": 50.0})  # mg per ml
    b = _fert("B", {"nutrient_p": 20.0, "nutrient_k": 100.0})
    result = fit_dose(entry, [b, a])
    assert result.status is ResultStatus.ESTIMATED
    doses = {d.name: d.amount for d in result.value.doses}
    assert doses == {"A": pytest.approx(1.0, abs=1e-6), "B": pytest.approx(1.0, abs=1e-6)}  # 1 ml each per litre
    assert [d.name for d in result.value.doses] == ["A", "B"]  # stable order, whatever the input order
    for element in result.value.elements:
        assert element.covered and element.percent == pytest.approx(0.0, abs=1e-6) and element.inside
    assert result.value.rms_percent == pytest.approx(0.0, abs=1e-6)
    keys = {n.key for n in result.assumptions}
    assert "nutrient_recipes.mix_rule_general" in keys and "nutrient_recipes.dose_least_squares" in keys  # stage R4: the sourced rules replace the "none stored" note


def test_the_remaining_deviation_is_reported_when_the_compositions_cannot_meet_the_recipe():
    glob = _synthetic()
    _recipe(glob, "crop:a", "recipe:r", {"nutrient_n": 100.0, "nutrient_k": 100.0})
    a = _fert("A", {"nutrient_n": 100.0, "nutrient_k": 200.0})  # K always twice N
    result = fit_dose(find_entry(glob, "recipe:r"), [a])
    elements = {e.element: e for e in result.value.elements}
    # relative least squares: x = 0.6 ml gives N 60 (-40 %) and K 120 (+20 %)
    assert elements["nutrient_n"].percent == pytest.approx(-40.0) and elements["nutrient_k"].percent == pytest.approx(20.0)
    assert not elements["nutrient_n"].inside
    assert result.value.doses[0].amount == pytest.approx(0.6) and result.value.rms_percent > 0


def test_an_element_no_product_states_is_not_fitted_and_not_zero():
    glob = _synthetic()
    _recipe(glob, "crop:a", "recipe:r", {"nutrient_n": 100.0, "nutrient_fe": 2.0})
    result = fit_dose(find_entry(glob, "recipe:r"), [_fert("A", {"nutrient_n": 50.0})])
    iron = next(e for e in result.value.elements if e.element == "nutrient_fe")
    assert not iron.covered and iron.achieved is None and iron.percent is None and iron.inside is None
    assert any(n.key == "nutrient_recipes.dose_element_uncovered" for n in result.assumptions)
    assert result.value.doses[0].amount == pytest.approx(2.0)


def test_no_composition_gives_unknown_with_a_keyed_cause_and_nothing_is_invented():
    glob = _synthetic()
    _recipe(glob, "crop:a", "recipe:r", {"nutrient_n": 100.0})
    entry = find_entry(glob, "recipe:r")
    bare = Fertilizer(name="Bare", concentration="3-1-2")  # free text only: nothing is derived from it
    result = fit_dose(entry, [bare])
    assert result.status is ResultStatus.UNKNOWN and result.value is None
    assert result.causes[0].key == "nutrient_recipes.dose_no_products"
    assert any(c.key == "nutrient_recipes.dose_product_no_composition" and c.params["fertilizer"] == "Bare" for c in result.causes)
    assert fit_dose(entry, []).status is ResultStatus.UNKNOWN
    mixed = fit_dose(entry, [bare, _fert("A", {"nutrient_n": 100.0})])  # a product without one is named and left out
    assert mixed.value.missing == ((bare.id, "Bare"),) and [d.name for d in mixed.value.doses] == ["A"]


def test_total_n_is_derived_from_nitrate_and_ammonium_only_and_g_products_are_dosed_in_g():
    glob = _synthetic()
    _recipe(glob, "crop:a", "recipe:r", {"nutrient_n": 90.0})
    result = fit_dose(find_entry(glob, "recipe:r"), [_fert("Salt", {"nutrient_no3_n": 100.0, "nutrient_nh4_n": 50.0}, basis="g")])
    dose = result.value.doses[0]
    assert dose.unit == "g" and dose.amount == pytest.approx(0.6)  # 150 mg N per g
    assert any(n.key == "nutrient_recipes.dose_solid_in_g" for n in result.assumptions)


def test_a_recipe_without_targets_is_unknown():
    glob = _synthetic()
    _recipe(glob, "crop:a", "recipe:r", {"nutrient_n": 100.0})
    entry = find_entry(glob, "recipe:r")
    empty = type(entry)(**{**{f: getattr(entry, f) for f in entry.__dataclass_fields__}, "elements": ()})
    assert fit_dose(empty, [_fert("A", {"nutrient_n": 1.0})]).status is ResultStatus.UNKNOWN


def test_fertilizer_composition_is_validated():
    from custom_components.hydroponics_manager.core.errors import ValidationFailed

    _fert("ok", {"nutrient_n": 1.0}).validate()
    for bad in (
        Fertilizer(name="x", composition={"nitrogen": 1.0}, composition_basis="ml"),
        Fertilizer(name="x", composition={"nutrient_n": -1.0}, composition_basis="ml"),
        Fertilizer(name="x", composition={"nutrient_n": 1.0}),
        Fertilizer(name="x", composition={"nutrient_n": 1.0}, composition_basis="l"),
        Fertilizer(name="x", composition_basis="ml"),
    ):
        with pytest.raises(ValidationFailed):
            bad.validate()


# ---- module D on a circuit ---------------------------------------------------------------------------------------------


def _world(crops=("crop:a",), system: GrowingSystem | None = None, phase_recipes=True):
    glob = _two_crops() if phase_recipes else _synthetic()
    entry = Repository(ENTRY_KINDS)
    glob.add(ContainerType(id="ct:1", name="CT", growing_system=system))
    circuit = entry.add(Circuit(name="C1", volume_l=100.0, greenhouse_id="gh"))
    spot = entry.add(Spot(container_type_id="ct:1", greenhouse_id="gh", circuit_id=circuit.id))
    for index, crop in enumerate(crops):
        slot = entry.add(Slot(spot_id=spot.id, index=index))
        planting = entry.add(Planting(crop_id=crop, status=PlantingStatus.ACTIVE))
        entry.add(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - timedelta(days=5)))
    return glob, entry, circuit


def _module(glob, entry, interfaces=None):
    return ALL_MODULES["D"](ModuleContext(repository=entry, interfaces=interfaces or Interfaces(), global_repository=glob))


def test_module_view_shows_registry_recipes_next_to_the_current_recipe_with_percent():
    glob, entry, circuit = _world(("crop:a",))
    a = glob.add(_fert("A", {"nutrient_n": 100.0, "nutrient_k": 200.0}))
    glob.add(Recipe(name="Mine", circuit_id=circuit.id, items=(RecipeItem(fertilizer_id=a.id, ml_per_l=1.0),)))
    result = _module(glob, entry).nutrient_recipes(circuit.id, None, NOW)
    assert result.status is ResultStatus.ESTIMATED
    view = result.value
    assert view.current.elements == {"nutrient_n": 100.0, "nutrient_k": 200.0}
    (crop,) = view.crops
    assert crop.proposal.chosen.group_id == "recipe:a"
    deviation = {d.element: d for d in dict(crop.against_current)["recipe:a"]}
    assert deviation["nutrient_n"].percent == pytest.approx(-100 / 3) and deviation["nutrient_k"].percent == pytest.approx(-100 / 3)


def test_module_view_current_recipe_is_unknown_without_composition():
    glob, entry, circuit = _world(("crop:a",))
    bare = glob.add(Fertilizer(name="Bare"))
    glob.add(Recipe(name="Mine", circuit_id=circuit.id, items=(RecipeItem(fertilizer_id=bare.id, ml_per_l=2.0),)))
    view = _module(glob, entry).nutrient_recipes(circuit.id, None, NOW).value
    assert view.current.elements == {} and view.current_causes[0].key == "nutrient_recipes.current_fertilizer_no_composition"
    assert view.crops[0].against_current == ()  # no deviation is invented


def test_module_proposal_for_two_crops_on_one_circuit_shows_the_conflict():
    glob, entry, circuit = _world(("crop:a", "crop:b"))
    result = _module(glob, entry).propose_nutrient_recipe(circuit.id, NOW)
    assert result.status is ResultStatus.ESTIMATED
    proposal = result.value
    assert proposal.conflict and proposal.chosen.kind == "compromise" and len(proposal.crops) == 2
    assert proposal.alternative_single_recipe.recipe.group_id == "recipe:b"
    keys = {n.key for n in result.assumptions}
    assert {"nutrient_recipes.conflict_crops", "nutrient_compromise.chosen_compromise", "nutrient_recipes.proposal_only_shown"} <= keys


def test_module_system_comes_from_the_containers_and_filters_the_recipes():
    glob, entry, circuit = _world(("crop:a",), system=GrowingSystem.GUTTER)
    _recipe(glob, "crop:a", "recipe:a_nft", {"nutrient_n": 99.0}, stage="vegetative", system="nft")
    _recipe(glob, "crop:a", "recipe:a_dwc", {"nutrient_n": 98.0}, stage="vegetative", system="dwc")
    assert circuit_system(entry, glob, circuit.id) == "nft"
    proposal = _module(glob, entry).propose_nutrient_recipe(circuit.id, NOW).value
    assert proposal.chosen.group_id == "recipe:a_nft" and proposal.system == "nft"
    other = _module(glob, entry).propose_nutrient_recipe(circuit.id, NOW, system="dwc").value
    assert other.chosen.group_id == "recipe:a_dwc"


def test_module_unknown_cases_have_keyed_causes():
    glob, entry, circuit = _world(())
    module = _module(glob, entry)
    assert module.nutrient_recipes(circuit.id, None, NOW).causes[0].key == "nutrient_recipes.no_crops"
    assert module.propose_nutrient_recipe(circuit.id, NOW).status is ResultStatus.UNKNOWN
    assert module.nutrient_recipes("nope", None, NOW).status is ResultStatus.UNKNOWN
    assert module.nutrient_recipes(None, None, NOW).causes[0].key == "nutrient_recipes.need_circuit_or_crop"
    assert module.nutrient_recipes(None, "crop:zz", NOW).causes[0].key == "nutrient_recipes.crop_not_found"
    by_crop = module.nutrient_recipes(None, "crop:a", NOW)
    assert by_crop.status is ResultStatus.ESTIMATED and by_crop.value.crops[0].proposal.chosen.group_id == "recipe:a"


def test_module_dose_uses_the_proposal_or_a_named_recipe_and_is_unknown_without_compositions():
    glob, entry, circuit = _world(("crop:a",))
    module = _module(glob, entry)
    glob.add(Fertilizer(name="Bare"))
    none = module.fertilizer_dose(circuit.id, None, NOW)
    assert none.status is ResultStatus.UNKNOWN and none.causes[0].key == "nutrient_recipes.dose_no_products"
    glob.add(_fert("A", {"nutrient_n": 150.0, "nutrient_k": 300.0}))
    dose = module.fertilizer_dose(circuit.id, None, NOW)
    assert dose.status is ResultStatus.ESTIMATED and dose.value.recipe.group_id == "recipe:a"
    assert [(d.name, round(d.amount, 6)) for d in dose.value.fit.doses] == [("A", 1.0)]
    assert module.fertilizer_dose(None, "recipe:b", NOW).value.recipe.group_id == "recipe:b"
    assert module.fertilizer_dose(None, "recipe:missing", NOW).causes[0].key == "nutrient_recipes.recipe_not_found"
    assert module.fertilizer_dose(None, None, NOW).status is ResultStatus.UNKNOWN


# ---- the climate quantities ---------------------------------------------------------------------------------------------


def _range(glob: Repository, crop: str, quantity: Quantity, low: float, high: float, method: str = "") -> None:
    glob.add(RegistryValue(id=f"rv:{crop}:{quantity.value}", name="rv", crop_id=crop, quantity=quantity, minimum=low, maximum=high, growing_method=method))


def test_root_zone_without_a_range_or_a_reading_is_not_checked_with_reasons():
    glob = _registry()
    check = root_zone_check(glob, BASIL, None, 24.0)  # the registry holds only trial values for basil's root zone
    assert check.state == STATE_NOT_CHECKED and check.reasons[0].key == "conditions.root_zone_no_range"
    assert check.reasons[0].params["unpicked"] == 2  # the source values exist but none is adopted
    assert root_zone_check(glob, BASIL, None, None).reasons[-1].key == "conditions.no_reading"
    ranged = _synthetic()
    _range(ranged, "crop:a", Quantity.ROOT_ZONE_TEMPERATURE_OPTIMUM, 18.0, 22.0)
    assert root_zone_check(ranged, "crop:a", None, None).state == STATE_NOT_CHECKED


def test_root_zone_against_a_sourced_range():
    glob = _synthetic()
    _range(glob, "crop:a", Quantity.ROOT_ZONE_TEMPERATURE_MIN, 12.0, 15.0)  # lenient..strict
    _range(glob, "crop:a", Quantity.ROOT_ZONE_TEMPERATURE_MAX, 24.0, 28.0)  # strict..lenient
    _range(glob, "crop:a", Quantity.ROOT_ZONE_TEMPERATURE_OPTIMUM, 18.0, 22.0)
    states = {t: root_zone_check(glob, "crop:a", None, t).state for t in (10.0, 13.0, 16.0, 20.0, 25.0, 30.0)}
    assert states == {10.0: STATE_TOO_COLD, 13.0: STATE_BORDERLINE, 16.0: STATE_BORDERLINE, 20.0: STATE_OK, 25.0: STATE_BORDERLINE, 30.0: STATE_TOO_WARM}
    ok = root_zone_check(glob, "crop:a", None, 20.0)
    assert (ok.minimum, ok.maximum, ok.unit) == (18.0, 22.0, "degC")


def test_vpd_checks_only_with_a_range_and_a_reading():
    glob = _synthetic()
    assert vpd_check(glob, "crop:a", None, 1.0).state == STATE_NOT_CHECKED
    assert vpd_check(glob, "crop:a", None, 1.0).reasons[0].key == "conditions.vpd_no_range"
    _range(glob, "crop:a", Quantity.VPD, 0.8, 1.2)
    assert vpd_check(glob, "crop:a", None, None).reasons[0].key == "conditions.no_reading"
    assert [vpd_check(glob, "crop:a", None, v).state for v in (0.5, 1.0, 1.5)] == ["too_low", STATE_OK, STATE_TOO_HIGH]


def test_plants_per_m2_is_information_with_its_growing_method():
    glob = _registry()
    (zucchini,) = plants_per_m2(glob, "crop:cucurbita_pepo", None)
    assert (zucchini.minimum, zucchini.maximum, zucchini.method) == (1.25, 1.25, "soil") and zucchini.sources
    assert plants_per_m2(glob, BASIL, None) == []  # only trial settings exist: not adopted


def _series(values: dict[str, float]):
    class Source:
        def read(self, entity_id, start, end):
            from custom_components.hydroponics_manager.core.status import Result

            if entity_id not in values:
                return Result.unknown("no")
            return Result.valid((SeriesPoint(time=NOW - timedelta(minutes=10), value=values[entity_id]),))

    return Source()


def test_module_conditions_use_the_circuit_solution_sensor_and_the_greenhouse_air_sensors():
    glob, entry, circuit = _world(("crop:a",))
    _range(glob, "crop:a", Quantity.ROOT_ZONE_TEMPERATURE_OPTIMUM, 18.0, 22.0)
    _range(glob, "crop:a", Quantity.VPD, 0.8, 1.2)
    for quantity, entity, scope in (
        (MeasuredQuantity.SOLUTION_TEMPERATURE, "sensor.sol", ("circuit", circuit.id)),
        (MeasuredQuantity.AIR_TEMPERATURE, "sensor.air", ("greenhouse", "gh")),
        (MeasuredQuantity.AIR_HUMIDITY, "sensor.rh", ("greenhouse", "gh")),
    ):
        entry.add(SensorAssignment(quantity=quantity, entity_id=entity, scope_kind=scope[0], scope_id=scope[1]))
    interfaces = Interfaces()
    interfaces.time_series_source = _series({"sensor.sol": 20.0, "sensor.air": 24.0, "sensor.rh": 60.0})
    result = _module(glob, entry, interfaces).crop_conditions(circuit.id, NOW)
    (row,) = result.value
    assert row.root_zone.state == STATE_OK and row.root_zone.value == 20.0
    assert row.vpd.state == STATE_OK and row.vpd.value == pytest.approx(1.19, abs=0.02)
    # no readings: both checks say so
    (bare,) = _module(glob, entry).crop_conditions(circuit.id, NOW).value
    assert bare.root_zone.state == STATE_NOT_CHECKED and bare.vpd.state == STATE_NOT_CHECKED


def test_the_four_new_operations_are_listed_and_probed():
    module = ALL_MODULES["D"](ModuleContext(repository=None, interfaces=Interfaces()))
    assert {"nutrient_recipes", "propose_nutrient_recipe", "fertilizer_dose", "crop_conditions"} <= set(module.info.operations)
    assert set(module.probe()) == set(module.info.operations)


def test_the_phase_of_a_planting_is_its_last_phase_change_else_the_first_phase_of_its_crop():
    glob = _registry()
    entry = Repository(ENTRY_KINDS)
    circuit = entry.add(Circuit(name="C1", volume_l=100.0, greenhouse_id="gh"))
    spot = entry.add(Spot(container_type_id="ct:1", greenhouse_id="gh", circuit_id=circuit.id))
    ended = entry.add(Planting(crop_id=BASIL, status=PlantingStatus.ENDED))
    new = entry.add(Planting(crop_id=TOMATO, status=PlantingStatus.ACTIVE))
    old = entry.add(Planting(crop_id=BASIL, status=PlantingStatus.ACTIVE))
    for index, planting in enumerate((ended, new, old)):
        slot = entry.add(Slot(spot_id=spot.id, index=index))
        entry.add(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - timedelta(days=9)))
    entry.add(PlantingEvent(planting_id=old.id, kind=PlantingEventKind.PHASE_CHANGE, phase_id="vegetative", time=NOW - timedelta(days=2)))
    entry.add(PlantingEvent(planting_id=old.id, kind=PlantingEventKind.PHASE_CHANGE, phase_id="flowering", time=NOW + timedelta(days=2)))  # not yet
    found = {c.crop_id: c for c in circuit_crops(entry, glob, [entry], circuit.id, NOW)}
    assert set(found) == {TOMATO, BASIL}  # the ended planting does not count
    assert found[BASIL].phase_key == "vegetative" and found[BASIL].planting_ids == (old.id,)
    assert found[TOMATO].phase_key == "propagation"  # no phase change recorded: the first phase of the crop
    later = {c.crop_id: c.phase_key for c in circuit_crops(entry, glob, [entry], circuit.id, NOW + timedelta(days=3))}
    assert later[BASIL] == "flowering"
    assert circuit_crops(entry, glob, [entry], circuit.id, NOW - timedelta(days=30)) == []  # before any occupancy


def test_the_planner_names_the_registry_plants_per_m2_as_information():
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from assistant_fixtures import ENTRY, crop_by_german_name, facility, global_repo

    from custom_components.hydroponics_manager.core.assistant import propose_plan, save_wish
    from custom_components.hydroponics_manager.core.model.household import DemandOrigin

    glob = global_repo(persons=3)
    entry = facility(glob, towers=0, buckets=4)
    zucchini = crop_by_german_name(glob, "Zucchini")
    save_wish(glob, zucchini.id, (6, 7, 8), 0.3, heated=False, origin=DemandOrigin.RULE_OF_THUMB, plant_count=2)
    proposal = propose_plan(glob, {ENTRY: entry}, NOW).value
    texts = [n for item in proposal.items for n in item.assumptions]
    info = [n for n in texts if getattr(n, "key", "") == "conditions.plants_per_m2_info_single"]
    assert info and info[0].params["value"] == 1.25 and info[0].params["method"] == "soil"

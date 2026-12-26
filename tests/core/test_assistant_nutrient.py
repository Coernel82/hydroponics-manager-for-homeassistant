"""Stage W2-D: the nutrient solution advice of the planting assistant, per circuit (developer decision 107).

"Du brauchst die und die Nährflüssigkeit": per circuit of the booked slots the combined pH/EC range of the crops on it,
from the registry with sources and evidence (the values of the tank check), crops whose ranges do not overlap named with
the advice to use separate circuits, an own recipe of the circuit only where one exists (else unknown), the tank change
interval with its origin, and a dated step "prepare the nutrient solution" before the first planting on the circuit.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from custom_components.hydroponics_manager.core.assistant import (
    accept_plan,
    confirm_step,
    plan_nutrients,
    plan_steps,
    proposal_fingerprint,
    propose_plan,
    save_wish,
)
from custom_components.hydroponics_manager.core.assistant.nutrient import NO_OVERLAP, OK, PARTIAL, SEQUENTIAL, UNKNOWN
from custom_components.hydroponics_manager.core.automation import Measured, derive
from custom_components.hydroponics_manager.core.model.assistant import AssistantStepDone
from custom_components.hydroponics_manager.core.model.circuit import Circuit, CircuitEvent, CircuitEventKind, Fertilizer, Recipe, RecipeItem
from custom_components.hydroponics_manager.core.model.container import Slot
from custom_components.hydroponics_manager.core.model.crops import GrowingSystem, Quantity, RegistryValue
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.household import DemandOrigin
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting, PlantingStatus

from assistant_fixtures import CHIVES, CUCUMBER, ENTRY, LETTUCE, NOW, STRAWBERRY, TOMATO, facility, global_repo


def _wishes(glob) -> None:
    """The scenario wishes with own counts for cucumber and chives (chives in the tower), as in the big facility."""
    save_wish(glob, STRAWBERRY, (5, 6, 7, 8, 9), 0.0629, heated=False, origin=DemandOrigin.RULE_OF_THUMB)
    save_wish(glob, TOMATO, (6, 7, 8, 9), 0.529, heated=False, origin=DemandOrigin.RULE_OF_THUMB)
    save_wish(glob, CUCUMBER, (6, 7, 8, 9), 0.2, heated=False, plant_count=4)
    save_wish(glob, CHIVES, (4, 5, 6, 7, 8, 9, 10), 0.01, heated=False, plant_count=4, growing_system=GrowingSystem.TOWER)


def _scenario(circuits: str = "split"):
    glob = global_repo(persons=3)
    entry = facility(glob, towers=1, buckets=6, circuits=circuits)
    _wishes(glob)
    return glob, entry, propose_plan(glob, {ENTRY: entry}, NOW).value


def _by_circuit(nutrients):
    return {n.circuit_id: n for n in nutrients}


def test_combined_range_per_circuit_with_sources_and_named_unknowns():
    _glob, _entry, proposal = _scenario()
    advice = _by_circuit(proposal.nutrients)
    assert set(advice) == {"circuit_tower", "circuit_bucket"}
    tower, bucket = advice["circuit_tower"], advice["circuit_bucket"]
    assert tower.circuit_name == "Tower circuit" and tower.entry_id == ENTRY
    assert {c.crop_id for c in tower.crops} == {STRAWBERRY, CHIVES}
    assert {c.crop_id for c in bucket.crops} == {TOMATO, CUCUMBER}
    # buckets: tomato pH 5.5-6.5 (UF/IFAS 5.8-6.2 widened by Alabama Extension 5.5-6.5, stage R2) and cucumber pH 5.5-6.0
    # -> one solution keeps pH 5.5-6.0
    assert (bucket.ph.minimum, bucket.ph.maximum, bucket.ph.status) == (5.5, 6.0, OK)
    # EC: only tomato has a registry range (2.0-4.0); cucumber's source values are not chosen in the registry
    assert (bucket.ec.minimum, bucket.ec.maximum, bucket.ec.status) == (2.0, 4.0, PARTIAL)
    assert bucket.ec.crops_unknown == (CUCUMBER,)
    cucumber = next(c for c in bucket.crops if c.crop_id == CUCUMBER)
    assert cucumber.unknown == ("ec",) and cucumber.unpicked == ("ec",)  # sources exist, the registry has none yet
    tomato = next(c for c in bucket.crops if c.crop_id == TOMATO)
    ph = next(r for r in tomato.ranges if r.quantity == "ph")
    assert ph.registry_value_ids == ("rv:tomato_ph",) and ph.unit == "pH" and "hydroponics" in ph.scope
    assert ph.sources and all(s.evidence_level == "university_extension" and s.name for s in ph.sources)
    # tower: strawberry pH 5.5-6.0; chives has no registry range at all; no EC for either
    assert (tower.ph.minimum, tower.ph.maximum, tower.ph.status) == (5.5, 6.0, PARTIAL)
    assert tower.ph.crops_unknown == (CHIVES,) and tower.ec.status == UNKNOWN and "ec_unknown" in tower.unknowns
    # no recipe of the user: unknown, never invented; the tank change interval is the labelled developer default
    assert all("recipe_unknown" in a.unknowns and a.recipes == () for a in (tower, bucket))
    assert (bucket.tank_change_interval_days, bucket.tank_change_origin) == (21.0, "developer default")
    assert bucket.first_start is not None and not bucket.running
    assert bucket.sets and all(ref.endswith("/0") for ref in bucket.sets)


def test_spots_without_a_circuit_and_unbooked_crops_are_said():
    _glob, _entry, proposal = _scenario(circuits="")
    assert [(n.entry_id, n.circuit_id) for n in proposal.nutrients] == [(ENTRY, None)]
    assert proposal.nutrients[0].unknowns[0] == "no_circuit" and proposal.nutrients[0].recipes == ()
    glob = global_repo(persons=3)
    entry = facility(glob, towers=1, buckets=0, circuits="split")
    save_wish(glob, CHIVES, (4, 5, 6), 0.01, heated=False, plant_count=4)  # no growing system: nothing booked
    nutrients = propose_plan(glob, {ENTRY: entry}, NOW).value.nutrients
    assert [(n.entry_id, n.circuit_id, n.unknowns[0]) for n in nutrients] == [(None, None, "not_booked")]


def test_ranges_that_do_not_overlap_recommend_separate_circuits():
    glob = global_repo(persons=3)
    entry = facility(glob, towers=1, buckets=6, circuits="one")
    # a synthetic registry value: tomato pH 6.5-7.0 (cannot be kept together with strawberry pH 5.5-6.0)
    glob.update(RegistryValue(id="rv:tomato_ph", crop_id=TOMATO, quantity=Quantity.PH, minimum=6.5, maximum=7.0, unit="pH",
                              growing_method="hydroponic", source_value_ids=("sv:solanum_lycopersicum_ph_uf_cv216",)))
    _wishes(glob)
    advice = propose_plan(glob, {ENTRY: entry}, NOW).value.nutrients
    assert [a.circuit_id for a in advice] == ["circuit_all"]
    ph = advice[0].ph
    assert ph.status == NO_OVERLAP and ph.minimum is None
    assert {frozenset(p) for p in ph.conflicts} == {frozenset((STRAWBERRY, TOMATO)), frozenset((TOMATO, CUCUMBER))}


def test_ranges_that_do_not_overlap_but_never_meet_ask_for_a_change_between():
    glob = global_repo(persons=3)
    entry = facility(glob, towers=0, buckets=2, heated=True, circuits="one")
    # synthetic lettuce pH above the tomato registry range (5.5-6.5 since stage R2), so the two cannot share a solution
    glob.update(RegistryValue(id="rv:lettuce_ph", crop_id=LETTUCE, quantity=Quantity.PH, minimum=6.6, maximum=7.0, unit="pH",
                              growing_method="hydroponic"))
    # lettuce in December (heated), tomatoes sown in March for August: they never stand in the circuit together
    save_wish(glob, LETTUCE, (12,), 0.05, heated=True, plant_count=2, growing_system=GrowingSystem.BUCKET, plants_per_slot=2)
    save_wish(glob, TOMATO, (8, 9), 0.2, heated=True, plant_count=2)
    advice = propose_plan(glob, {ENTRY: entry}, NOW).value.nutrients[0]
    assert advice.ph.status == SEQUENTIAL and advice.ph.conflicts == ((LETTUCE, TOMATO),)


def test_phase_values_are_listed_per_crop():
    glob = global_repo(persons=3)
    glob.add(RegistryValue(id="rv:test_strawberry_ec_flowering", crop_id=STRAWBERRY, phase_id="flowering", quantity=Quantity.EC,
                           minimum=1.0, maximum=1.2, unit="mS/cm", growing_method="hydroponic",
                           source_value_ids=("sv:strawberry_ec_arizona",)))
    entry = facility(glob, towers=1, buckets=0, circuits="split")
    save_wish(glob, STRAWBERRY, (5, 6, 7, 8, 9), 0.0629, heated=False)
    strawberry = propose_plan(glob, {ENTRY: entry}, NOW).value.nutrients[0].crops[0]
    assert [(r.phase, r.quantity, r.minimum, r.maximum) for r in strawberry.phases] == [("flowering", "ec", 1.0, 1.2)]
    assert strawberry.phases[0].sources[0].name
    # without a value for all phases the range of the crop is the envelope of its phase values (module B's rule)
    assert [(r.quantity, r.minimum, r.maximum) for r in strawberry.ranges if r.quantity == "ec"] == [("ec", 1.0, 1.2)]


def test_an_own_recipe_of_the_circuit_is_suggested_only_when_it_fits():
    glob, entry, _proposal = _scenario()
    glob.add(Fertilizer(id="fert_a", name="Hydro A"))
    glob.add(Fertilizer(id="fert_b", name="Hydro B"))
    glob.add(Recipe(id="r_fit", name="Fruit veg", circuit_id="circuit_bucket", target_ph=5.9, target_ec_ms_cm=2.5,
                    items=(RecipeItem(fertilizer_id="fert_a", ml_per_l=2.0), RecipeItem(fertilizer_id="fert_b", ml_per_l=2.0))))
    glob.add(Recipe(id="r_acid", name="Acid", circuit_id="circuit_tower", target_ph=4.5))
    glob.add(Recipe(id="r_other", name="Lettuce only", circuit_id="circuit_bucket", crop_id=LETTUCE, target_ph=5.9))
    advice = _by_circuit(propose_plan(glob, {ENTRY: entry}, NOW).value.nutrients)
    bucket, tower = advice["circuit_bucket"], advice["circuit_tower"]
    assert [(r.recipe_id, r.fits) for r in bucket.recipes] == [("r_fit", True)]  # a recipe of another crop is left out
    assert bucket.recipes[0].items == (("fert_a", "Hydro A", 2.0), ("fert_b", "Hydro B", 2.0))
    assert "recipe_unknown" not in bucket.unknowns and bucket.fertilizers == ()
    assert [(r.recipe_id, r.fits) for r in tower.recipes] == [("r_acid", False)]
    assert "recipe_unknown" in tower.unknowns and tower.fertilizers == ("Hydro A", "Hydro B")
    # an own recipe without targets (the service create_recipe stores none) is listed, not checkable, and counts
    glob.add(Recipe(id="r_plain", name="Plain", circuit_id="circuit_tower", items=(RecipeItem(fertilizer_id="fert_a", ml_per_l=1.0),)))
    tower = _by_circuit(propose_plan(glob, {ENTRY: entry}, NOW).value.nutrients)["circuit_tower"]
    assert [(r.recipe_id, r.fits) for r in tower.recipes] == [("r_plain", None), ("r_acid", False)]
    assert "recipe_unknown" not in tower.unknowns


def test_the_proposal_fingerprint_stays_stable_with_the_advice():
    glob, entry, proposal = _scenario()
    assert proposal_fingerprint(proposal) == proposal_fingerprint(propose_plan(glob, {ENTRY: entry}, NOW).value)


def test_a_nutrient_step_per_circuit_before_the_first_planting():
    glob, entry, proposal = _scenario()
    plan = accept_plan(glob, {ENTRY: entry}, proposal, NOW)
    steps = plan_steps(glob, {ENTRY: entry}, plan.id, NOW).value
    nutrient = {s.circuit_id: s for s in steps if s.kind == "nutrient"}
    assert set(nutrient) == {"circuit_tower", "circuit_bucket"}
    starts = {s.key.rsplit("/", 1)[0]: s for s in steps if s.key.endswith("/start")}
    for circuit, step in nutrient.items():
        assert step.entry_id == ENTRY and step.detail == "prepare" and step.status == "open"
        first = min(s.due for ref, s in starts.items() if ref in _by_circuit(proposal.nutrients)[circuit].sets)
        assert step.due == first
        assert step.key.startswith(step.wish_id) and step.key.endswith(f"/nutrient/{circuit}")
    # tower: the strawberries are planted on 27 Feb 2027, so the tower solution is due then, listed before the planting
    assert nutrient["circuit_tower"].due == date(2027, 2, 27)
    keys = [s.key for s in steps]
    strawberry_start = next(s for s in steps if s.crop_id == STRAWBERRY and s.key.endswith("/start"))
    assert keys.index(nutrient["circuit_tower"].key) < keys.index(strawberry_start.key)
    # the advice of the accepted plan is the proposal's, and the plan's own plantings are not "existing" ones
    accepted = _by_circuit(plan_nutrients(glob, {ENTRY: entry}, plan.id, NOW).value)
    assert {c.crop_id for c in accepted["circuit_bucket"].crops} == {TOMATO, CUCUMBER}
    assert not any(c.existing for a in accepted.values() for c in a.crops)


def test_confirming_the_nutrient_step_and_the_start():
    glob, entry, proposal = _scenario()
    plan = accept_plan(glob, {ENTRY: entry}, proposal, NOW)
    later = NOW.replace(year=2027, month=3, day=5)
    step = next(s for s in plan_steps(glob, {ENTRY: entry}, plan.id, later).value if s.circuit_id == "circuit_tower")
    assert step.status == "due"
    done = confirm_step(glob, {ENTRY: entry}, plan.id, step.key, later, at=later - timedelta(days=7))  # back-dated
    assert done.done_at == later - timedelta(days=7)
    assert [r.step_key for r in glob.list(AssistantStepDone)] == [step.key]
    again = next(s for s in plan_steps(glob, {ENTRY: entry}, plan.id, later).value if s.key == step.key)
    assert again.status == "done" and again.done_at == later - timedelta(days=7)
    # nothing is recorded in the circuit: preparing the solution is not taken as a tank change (it is the user's record)
    assert entry.list(CircuitEvent) == []
    # the bucket solution is done with the first confirmed start on the bucket circuit (like buying before planting)
    bucket = next(s for s in plan_steps(glob, {ENTRY: entry}, plan.id, later).value if s.circuit_id == "circuit_bucket")
    tomato_start = next(s for s in plan_steps(glob, {ENTRY: entry}, plan.id, later).value if s.crop_id == TOMATO and s.key.endswith("/start"))
    confirm_step(glob, {ENTRY: entry}, plan.id, tomato_start.key, later)
    bucket = next(s for s in plan_steps(glob, {ENTRY: entry}, plan.id, later).value if s.key == bucket.key)
    assert bucket.status == "done"


def test_a_running_circuit_is_checked_not_prepared_and_counts_its_plantings():
    glob = global_repo(persons=3)
    entry = facility(glob, towers=1, buckets=6, circuits="split")
    slot = entry.list(Slot)[0]  # a tower slot
    lettuce = Planting(crop_id=LETTUCE, plant_count=1, status=PlantingStatus.ACTIVE)
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=lettuce.id, start=NOW - timedelta(days=5)))
    entry.add(lettuce)
    entry.add(CircuitEvent(circuit_id="circuit_bucket", kind=CircuitEventKind.TANK_CHANGE, time=NOW - timedelta(days=3)))
    entry.update(Circuit(id="circuit_bucket", name="Bucket circuit", greenhouse_id=entry.list(Greenhouse)[0].id,
                         tank_change_interval_days=14.0))
    _wishes(glob)
    advice = _by_circuit(propose_plan(glob, {ENTRY: entry}, NOW).value.nutrients)
    tower = advice["circuit_tower"]
    assert tower.running and any(c.existing and c.crop_id == LETTUCE for c in tower.crops)
    assert LETTUCE in tower.ph.crops_known
    bucket = advice["circuit_bucket"]
    assert bucket.running and bucket.last_tank_change == NOW - timedelta(days=3)
    assert (bucket.tank_change_interval_days, bucket.tank_change_origin) == (14.0, "user setting")
    plan = accept_plan(glob, {ENTRY: entry}, propose_plan(glob, {ENTRY: entry}, NOW).value, NOW)
    steps = [s for s in plan_steps(glob, {ENTRY: entry}, plan.id, NOW).value if s.kind == "nutrient"]
    assert {s.detail for s in steps} == {"check"}


def test_the_nutrient_step_reaches_the_to_do_list_of_its_greenhouse():
    glob, entry, proposal = _scenario()
    plan = accept_plan(glob, {ENTRY: entry}, proposal, NOW)
    house = entry.list(Greenhouse)[0]
    march = NOW.replace(year=2027, month=3, day=1)
    derived = derive(entry, glob, house.id, march, NOW.tzinfo, Measured(), "ABCDEFGIJKL", entry_id=ENTRY, household={ENTRY: entry})
    found = [o for o in derived.occurrences if o.subject_id.endswith("/nutrient/circuit_tower")]
    assert len(found) == 1 and found[0].message_key == "auto_assistant_nutrient_prepare"
    assert found[0].data["subject"] == "Tower circuit" and found[0].key.startswith(f"assistant_step:{plan.id}:")
    # another entry of the household does not list it
    other = facility(glob, towers=0, buckets=0)
    house2 = other.list(Greenhouse)[0]
    derived2 = derive(other, glob, house2.id, march, NOW.tzinfo, Measured(), "ABCDEFGIJKL", entry_id="entry_b",
                      household={ENTRY: entry, "entry_b": other})
    assert not [o for o in derived2.occurrences if "/nutrient/" in (o.subject_id or "")]


@pytest.mark.parametrize("quantity", ["ph", "ec"])
def test_unknown_quantity_codes(quantity):
    glob = global_repo(persons=3)
    entry = facility(glob, towers=1, buckets=0, circuits="split")
    save_wish(glob, CHIVES, (4, 5, 6), 0.01, heated=False, plant_count=4, growing_system=GrowingSystem.TOWER)
    advice = propose_plan(glob, {ENTRY: entry}, NOW).value.nutrients[0]
    assert f"{quantity}_unknown" in advice.unknowns  # chives: no registry pH or EC at all

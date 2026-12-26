"""Acceptance test of the planting assistant (stage W2-A, core): "Erdbeeren, Tomaten, Gurken und Schnittlauch".

A household of 3 persons wishes strawberries, tomatoes, cucumbers and chives, picked by their German names from the
shipped offline registry (offline-5). The quantities come from the sourced suggestions (BMEL per-capita consumption) and,
for chives (no per-capita value), from the portion calculator with the registry portion. The assistant chooses
varieties, plant counts and containers, names the shortfall of a facility that is too small, books a facility that is
big enough, dates the steps (buy, sow, plant, care, harvest), plans perennials over years and names what the registry
does not know instead of inventing it. Succession is shown with lettuce (the four crops need no second set).
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from custom_components.hydroponics_manager.core.assistant import (
    accept_plan,
    archive_plan,
    confirm_step,
    plan_steps,
    propose_plan,
    save_wish,
    wish_options,
)
from custom_components.hydroponics_manager.core.demand import portion_demand
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.model.assistant import AssistantPlan
from custom_components.hydroponics_manager.core.model.crops import CropVariety, FloweringType, GrowingSystem, GrowthForm
from custom_components.hydroponics_manager.core.model.household import Demand, DemandOrigin
from custom_components.hydroponics_manager.core.model.planting import Planting, PlantingStatus
from custom_components.hydroponics_manager.core.status import ResultStatus

from assistant_fixtures import (
    CHIVES,
    CUCUMBER,
    ENTRY,
    LETTUCE,
    NOW,
    STRAWBERRY,
    TOMATO,
    crop_by_german_name,
    facility,
    global_repo,
)

WISHED = {"Erdbeere": (5, 6, 7, 8, 9), "Tomate": (6, 7, 8, 9), "Gurke": (6, 7, 8, 9), "Schnittlauch": (4, 5, 6, 7, 8, 9, 10)}
CHIVES_PORTIONS_PER_WEEK = 3  # the user's habit in the scenario (input, not a registry value)


def _wish_all(glob, own: dict | None = None) -> None:
    """The user's wishes, quantities from the suggestions (taken over as rules of thumb) or the portion calculator."""
    for name, months in WISHED.items():
        crop = crop_by_german_name(glob, name)
        options = wish_options(glob, crop.id, 3, False)
        assert options.status is ResultStatus.ESTIMATED
        assert set(months) <= set(options.value.months.months)
        suggestion = options.value.suggestion
        amount = suggestion.kg_per_person_week
        if amount is None:  # chives: no per-capita value, so the portion calculator with the registry portion
            calc = portion_demand(suggestion.portion_kg, CHIVES_PORTIONS_PER_WEEK, 3, months, 2027)
            amount = calc.value.kg_per_person_week
        save_wish(glob, crop.id, months, amount, heated=False, origin=DemandOrigin.RULE_OF_THUMB, **(own or {}).get(name, {}))


def _items(proposal):
    return {item.crop_id: item for item in proposal.items}


# --- small facility: one tower, no bucket -----------------------------------------------------------------------------


@pytest.fixture
def small():
    glob = global_repo(persons=3)
    entry = facility(glob, towers=1, buckets=0)
    _wish_all(glob)
    result = propose_plan(glob, {ENTRY: entry}, NOW)
    assert result.status is ResultStatus.ESTIMATED
    return glob, entry, result.value


def test_wishes_are_demands_of_the_household(small):
    glob, _entry, _proposal = small
    demands = {d.crop_id: d for d in glob.list(Demand)}
    assert set(demands) == {STRAWBERRY, TOMATO, CUCUMBER, CHIVES}
    assert demands[TOMATO].amount_per_person_per_week == pytest.approx(0.529)  # BMEL, registry value
    assert demands[TOMATO].months == (6, 7, 8, 9)
    assert demands[CHIVES].amount_per_person_per_week == pytest.approx(0.004 * CHIVES_PORTIONS_PER_WEEK)  # 4 g portion


def test_varieties_are_chosen_from_the_registry(small):
    glob, _entry, proposal = small
    items = _items(proposal)
    strawberry = glob.get(CropVariety, items[STRAWBERRY].variety.variety_id)
    assert strawberry.flowering_type in (FloweringType.EVERBEARING, FloweringType.DAY_NEUTRAL)  # repeat flowering
    assert "yield_known" in items[STRAWBERRY].variety.reasons
    tomato = glob.get(CropVariety, items[TOMATO].variety.variety_id)
    assert tomato.growth_form is GrowthForm.INDETERMINATE  # a cordon tomato for the bucket
    cucumber = glob.get(CropVariety, items[CUCUMBER].variety.variety_id)
    assert cucumber.hydroponic_suitability is not None and cucumber.hydroponic_suitability.value == "recommended"
    assert all(i.variety.origin == "registry" for i in items.values())


def test_container_per_crop_with_support(small):
    _glob, _entry, proposal = small
    items = _items(proposal)
    assert items[STRAWBERRY].system.value == GrowingSystem.TOWER.value
    assert items[TOMATO].system.value == GrowingSystem.BUCKET.value
    assert items[CUCUMBER].system.value == GrowingSystem.BUCKET.value
    assert items[TOMATO].support and items[CUCUMBER].support and not items[STRAWBERRY].support  # trellis where sourced
    # chives: no source rates them for a growing system, so the assistant does not pick one
    assert items[CHIVES].system.value is None and "growing_system_unknown" in items[CHIVES].unknowns


def test_plant_counts_from_demand_and_yield(small):
    glob, _entry, proposal = small
    items = _items(proposal)
    tomato = items[TOMATO]
    assert [s.plant_count for s in tomato.sets] == [7]
    # 3 persons x 0.529 kg per week against 8.55 kg per plant spread over 255 days (registry midpoints)
    daily = 3 * 0.529 / 7
    assert math.ceil(daily * tomato.harvest_duration_days / tomato.yield_per_plant) == 7
    assert tomato.plants_per_slot.value == 2 and tomato.plants_per_slot.origin == "registry"  # CropKing: 2 per bucket
    assert tomato.sets[0].slots_needed == 4
    strawberry = items[STRAWBERRY]
    assert [s.plant_count for s in strawberry.sets] == [4]
    assert math.ceil(3 * 0.0629 / 7 * strawberry.harvest_duration_days / strawberry.yield_per_plant) == 4
    assert strawberry.plants_per_slot.value == 1 and strawberry.plants_per_slot.origin == "developer default"


def test_shortfall_is_named(small):
    _glob, _entry, proposal = small
    items = _items(proposal)
    assert items[TOMATO].sets[0].bookings == ()
    assert items[TOMATO].shortfall is not None
    shortfall = {s.system: s for s in proposal.shortfalls}["bucket"]
    assert (shortfall.slots_missing, shortfall.containers_missing) == (4, 4)  # "Du brauchst noch 4 Eimer"
    assert len(items[STRAWBERRY].sets[0].bookings) == 4 and items[STRAWBERRY].shortfall is None  # the tower suffices
    tomato_months = {(c.month, c.covered) for c in items[TOMATO].coverage}
    assert tomato_months == {(6, 0.0), (7, 0.0), (8, 0.0), (9, 0.0)}  # without buckets the demand stays open


def test_unknowns_are_named_not_invented(small):
    _glob, _entry, proposal = small
    items = _items(proposal)
    cucumber = items[CUCUMBER]
    assert "yield_unknown" in cucumber.unknowns and "harvest_duration_unknown" in cucumber.unknowns
    assert cucumber.sets[0].plant_count is None and cucumber.sets[0].slots_needed is None and cucumber.sets[0].bookings == ()
    assert all(c.plan_kg is None and c.covered is None for c in cucumber.coverage)
    chives = items[CHIVES]
    assert {"yield_unknown", "first_harvest_unknown"} <= set(chives.unknowns)
    assert chives.sets[0].first_harvest is None
    tomato = items[TOMATO]
    assert "transplant_date_unknown" in tomato.unknowns and "propagation_unknown" in tomato.unknowns
    assert "pollination_conflict:crop:cucumis_sativus:crop:solanum_lycopersicum" in proposal.hints


# --- big enough: one tower and six buckets, own plant counts where the registry has no yield ---------------------------

OWN = {"Gurke": {"plant_count": 4}, "Schnittlauch": {"plant_count": 4, "growing_system": GrowingSystem.TOWER}}


@pytest.fixture
def big():
    glob = global_repo(persons=3)
    entry = facility(glob, towers=1, buckets=6)
    _wish_all(glob, OWN)
    result = propose_plan(glob, {ENTRY: entry}, NOW)
    return glob, entry, result.value


def test_no_shortfall_when_the_facility_is_big_enough(big):
    _glob, _entry, proposal = big
    assert proposal.shortfalls == ()
    items = _items(proposal)
    assert all(i.shortfall is None for i in items.values())
    booked = {crop: sum(len(s.bookings) for s in i.sets) for crop, i in items.items()}
    assert booked == {STRAWBERRY: 4, TOMATO: 4, CUCUMBER: 2, CHIVES: 4}
    assert all(not b.pending for i in items.values() for s in i.sets for b in s.bookings)
    assert items[CHIVES].system.origin == "own" and items[CUCUMBER].sets[0].plant_count == 4
    assert {(c.month, c.covered) for c in items[TOMATO].coverage} == {(6, 1.0), (7, 1.0), (8, 1.0), (9, 1.0)}


def _steps(glob, entry, plan, now=NOW):
    return {(s.crop_id, s.key.split("/", 1)[1]): s for s in plan_steps(glob, {ENTRY: entry}, plan.id, now).value}


def test_accepted_plan_has_dated_steps(big):
    glob, entry, proposal = big
    plan = accept_plan(glob, {ENTRY: entry}, proposal, NOW)
    plantings = [p for p in entry.list(Planting) if isinstance(p, Planting)]
    assert len(plantings) == 14 and all(p.status is PlantingStatus.PLANNED for p in plantings)
    steps = _steps(glob, entry, plan)
    # strawberry: buy frigo plants, plant them, care (runners), harvest twice a week (sourced), renew after 2 years
    assert steps[(STRAWBERRY, "0/buy")].detail == "frigo_plant"
    planted = steps[(STRAWBERRY, "0/start")]
    assert planted.kind == "plant" and planted.due == date(2027, 2, 27)  # 63 days before 1 May
    assert steps[(STRAWBERRY, "0/buy")].due == planted.due
    harvest = steps[(STRAWBERRY, "0/harvest")]
    assert harvest.due == date(2027, 5, 1) and harvest.interval_days == 3.5 and harvest.interval_origin == "registry"
    runners = steps[(STRAWBERRY, "0/care/runner_removal")]
    assert runners.interval_origin == "developer default" and runners.due == date(2027, 3, 6)
    # tomato: sown in the bucket (no propagation duration in the registry), care undated until the plants are planted out
    sow = steps[(TOMATO, "0/start")]
    assert sow.kind == "sow" and sow.due == date(2027, 6, 1) - timedelta(days=136)
    assert steps[(TOMATO, "0/support")].due == sow.due
    assert steps[(TOMATO, "0/harvest")].due == date(2027, 6, 1)
    assert steps[(TOMATO, "0/care/suckering")].due is None  # only for indeterminate varieties; start unknown, named
    # cucumber: sown for raising 21 days before planting out (midpoint of 14 to 28 days since stage R2 added Iowa State and
    # Alaska to the earlier single value of 20 days), 19 days to the first harvest
    assert steps[(CUCUMBER, "0/sow")].due == date(2027, 4, 22)
    assert steps[(CUCUMBER, "0/start")].due == date(2027, 5, 13)
    # chives: young plants at the start of April; first harvest unknown, named
    assert steps[(CHIVES, "0/start")].due == date(2027, 4, 1) and steps[(CHIVES, "0/buy")].detail == "young_plant"
    assert steps[(CHIVES, "0/harvest")].due is None and steps[(CHIVES, "0/harvest")].notes


def test_perennials_over_years(big):
    glob, entry, proposal = big
    plan = accept_plan(glob, {ENTRY: entry}, proposal, NOW)
    steps = _steps(glob, entry, plan)
    assert steps[(STRAWBERRY, "0/renew")].due == date(2029, 2, 27)  # 2 productive years (registry)
    division = steps[(CHIVES, "0/care/division")]
    assert division.interval_days == pytest.approx(912.5) and division.due.year == 2029  # divide every 2-3 years
    assert (CHIVES, "0/renew") not in steps  # no productive years known: the chives stay


def test_confirming_a_late_start_moves_the_plan(big):
    glob, entry, proposal = big
    plan = accept_plan(glob, {ENTRY: entry}, proposal, NOW)
    later = NOW.replace(year=2027, month=3, day=5)
    start_key = _steps(glob, entry, plan, later)[(STRAWBERRY, "0/start")].key
    done = confirm_step(glob, {ENTRY: entry}, plan.id, start_key, later, at=later.replace(day=2))  # back-dated
    assert len(done.planting_ids) == 4
    steps = _steps(glob, entry, plan, later)
    assert steps[(STRAWBERRY, "0/start")].status == "done"
    assert steps[(STRAWBERRY, "0/buy")].status == "done"  # implied by the start
    assert steps[(STRAWBERRY, "0/harvest")].due == date(2027, 5, 4)  # moved by the 3 days of the late start
    assert steps[(STRAWBERRY, "0/renew")].due == date(2029, 3, 2)
    # a recurring care step comes back one interval after it was done
    pollination = steps[(STRAWBERRY, "0/care/pollination")]
    assert pollination.due == date(2027, 3, 4)  # 2 days (developer default) after the confirmed start
    confirm_step(glob, {ENTRY: entry}, plan.id, pollination.key, later)  # without a date: done on the day it was due
    assert _steps(glob, entry, plan, later)[(STRAWBERRY, "0/care/pollination")].due == date(2027, 3, 6)
    confirm_step(glob, {ENTRY: entry}, plan.id, pollination.key, later, at=later)  # the next round, done today
    assert _steps(glob, entry, plan, later)[(STRAWBERRY, "0/care/pollination")].due == later.date() + timedelta(days=2)
    with pytest.raises(ValidationFailed) as err:
        confirm_step(glob, {ENTRY: entry}, plan.id, start_key, later)
    assert err.value.translation_key == "assistant_step_done"
    with pytest.raises(ValidationFailed) as err:
        confirm_step(glob, {ENTRY: entry}, plan.id, pollination.key, later, at=later + timedelta(days=1))
    assert err.value.translation_key == "event_in_future"


def test_plan_is_stored_once_and_archived_with_its_waiting_plantings(big):
    glob, entry, proposal = big
    plan = accept_plan(glob, {ENTRY: entry}, proposal, NOW)
    with pytest.raises(ValidationFailed) as err:
        accept_plan(glob, {ENTRY: entry}, proposal, NOW)
    assert err.value.translation_key == "assistant_plan_active"
    cancelled = archive_plan(glob, {ENTRY: entry}, plan.id)
    assert len(cancelled) == 14
    assert glob.get(AssistantPlan, plan.id).archived
    assert all(p.archived for p in entry.list(Planting, include_archived=True))


# --- succession ------------------------------------------------------------------------------------------------------


def test_succession_sowing_for_a_continuous_harvest():
    glob = global_repo(persons=3)
    entry = facility(glob, towers=1)
    lettuce = crop_by_german_name(glob, "Gartensalat")
    assert lettuce.id == LETTUCE
    amount = wish_options(glob, LETTUCE, 3, False).value.suggestion.kg_per_person_week
    save_wish(glob, LETTUCE, (5, 6, 7), amount, heated=False)
    item = propose_plan(glob, {ENTRY: entry}, NOW).value.items[0]
    assert item.succession_interval_days == 14  # registry: a sowing every 14 days
    starts = [s.start for s in item.sets]
    assert len(starts) >= 6 and all(b - a == timedelta(days=14) for a, b in zip(starts, starts[1:], strict=False))
    assert all(s.plant_count for s in item.sets)
    assert "plants_per_slot_unknown:gutter" in item.unknowns  # no plants per gutter slot in the registry

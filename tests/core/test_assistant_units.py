"""Unit tests of the planting assistant (stage W2-A): choices, wishes, booking, pending slots, records."""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest

from custom_components.hydroponics_manager.core.assistant import (
    accept_plan,
    archive_wish,
    book_pending,
    confirm_step,
    plan_steps,
    propose_plan,
    save_wish,
    wish_options,
)
from custom_components.hydroponics_manager.core.assistant.choose import (
    MONTHS_HARVEST,
    MONTHS_HEATED,
    MONTHS_UNKNOWN,
    choose_propagation,
    choose_system,
    choose_variety,
    container_slot_count,
    container_system,
    plants_per_slot,
    selectable_months,
)
from custom_components.hydroponics_manager.core.assistant.defaults import PLANTS_PER_SLOT_DEFAULTS
from custom_components.hydroponics_manager.core.crop_values import effective_crop
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.model.assistant import AssistantPlan, AssistantStepDone, AssistantWish
from custom_components.hydroponics_manager.core.model.common import Layout
from custom_components.hydroponics_manager.core.model.container import ContainerType, Slot
from custom_components.hydroponics_manager.core.model.crops import Crop, GrowingSystem, PropagationMethod
from custom_components.hydroponics_manager.core.model.household import Demand
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting, PlantingEventKind, PlantingStatus
from custom_components.hydroponics_manager.core.presets.loader import load_presets
from custom_components.hydroponics_manager.core.repository import GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import ResultStatus

from assistant_fixtures import CHIVES, CUCUMBER, ENTRY, LETTUCE, NOW, STRAWBERRY, TOMATO, facility, global_repo

PAK_CHOI = "crop:brassica_rapa_chinensis"


@pytest.fixture(scope="module")
def glob():
    return global_repo()


# --- months ----------------------------------------------------------------------------------------------------------


def test_selectable_months_follow_harvest_months_heating_and_unknown(glob):
    tomato = effective_crop(glob, glob.get(Crop, TOMATO))
    assert selectable_months(tomato, False).months == tuple(range(3, 13))
    assert selectable_months(tomato, False).basis == MONTHS_HARVEST
    assert selectable_months(tomato, True).basis == MONTHS_HEATED and len(selectable_months(tomato, True).months) == 12
    strawberry = selectable_months(effective_crop(glob, glob.get(Crop, STRAWBERRY)), False)
    assert strawberry.basis == MONTHS_UNKNOWN and len(strawberry.months) == 12  # harvest time unknown: all, said so


def test_a_wish_refuses_months_outside_the_harvest_months():
    glob = global_repo()
    with pytest.raises(ValidationFailed) as err:
        save_wish(glob, TOMATO, (1, 6), 0.5, heated=False)
    assert err.value.translation_key == "assistant_month_not_selectable"
    with pytest.raises(ValidationFailed) as err:
        save_wish(glob, TOMATO, (), 0.5, heated=False)
    assert err.value.translation_key == "assistant_months_required"
    assert glob.list(AssistantWish) == [] and glob.list(Demand) == []  # nothing stored on a refusal
    save_wish(glob, TOMATO, (1, 6), 0.5, heated=True)  # a heated greenhouse: every month (decision 34)


def test_a_wish_takes_over_the_demand_of_the_same_months_and_archives_it_with_the_wish():
    glob = global_repo()
    glob.add(Demand(name="Tomato", crop_id=TOMATO, amount_per_person_per_week=0.2, months=(6, 7)))
    wish = save_wish(glob, TOMATO, (7, 6), 0.529, heated=False)
    assert len(glob.list(Demand)) == 1 and glob.get(Demand, wish.demand_id).amount_per_person_per_week == 0.529
    again = save_wish(glob, TOMATO, (6, 7, 8), 0.4, heated=False)  # one wish per crop: replaced, its demand follows
    assert again.id == wish.id and [d.months for d in glob.list(Demand)] == [(6, 7, 8)]
    with pytest.raises(ValidationFailed) as err:
        save_wish(glob, TOMATO, (6,), 0.4, heated=False, variety_id="variety:cucumber_katrina")
    assert err.value.translation_key == "variety_of_other_crop"
    archive_wish(glob, wish.id)
    assert glob.list(AssistantWish) == [] and glob.list(Demand) == []


def test_wish_options_offer_the_sourced_suggestion(glob):
    options = wish_options(glob, CUCUMBER, 3, False).value
    assert options.suggestion.kg_per_person_week == pytest.approx(0.1629)  # BMEL via the registry
    assert options.suggestion.kg_per_week == pytest.approx(3 * 0.1629)
    assert options.months.months == tuple(range(3, 11))
    assert wish_options(glob, "crop:unknown", 3, False).status is ResultStatus.UNKNOWN


# --- growing system, variety, propagation, plants per slot -----------------------------------------------------------


def test_system_choice_prefers_unscoped_statements_and_never_a_problematic_system(glob):
    tomato = choose_system(glob.get(Crop, TOMATO), None)
    assert tomato.value == "bucket" and "tower" in tomato.alternatives  # the tower statement is for cherry tomatoes
    pak_choi = choose_system(glob.get(Crop, PAK_CHOI), None)
    assert pak_choi.value == "raft" and pak_choi.value != "tower"  # tower is "problematic" for pak choi
    assert choose_system(glob.get(Crop, CHIVES), None).value is None
    own = choose_system(glob.get(Crop, CHIVES), GrowingSystem.TOWER)
    assert (own.value, own.origin, own.reasons) == ("tower", "own", ("not_rated",))


def test_variety_choice_never_takes_a_variety_advised_against(glob):
    strawberry = glob.get(Crop, STRAWBERRY)
    chosen = choose_variety(glob, strawberry, "tower", None)
    assert chosen.variety_id not in ("variety:strawberry_malling_ace",)  # not recommended for soilless culture
    assert "variety:strawberry_malling_ace" not in chosen.alternatives
    assert choose_variety(glob, strawberry, "tower", "variety:strawberry_albion").origin == "own"


def test_propagation_order_and_own_stock(glob):
    strawberry = glob.get(Crop, STRAWBERRY)
    assert choose_propagation(strawberry, None, None).value == PropagationMethod.FRIGO_PLANT.value
    mint = glob.get(Crop, "crop:mentha_piperita")
    chosen = choose_propagation(mint, None, None)  # only cuttings and division: needs own mother plants
    assert chosen.value is None and chosen.reasons == ("propagation_own_stock_only",)
    tomato = choose_propagation(glob.get(Crop, TOMATO), None, None)
    assert tomato.value is None and tomato.reasons == ("propagation_unknown",)


def test_plants_per_slot_registry_default_and_unknown(glob):
    tomato = glob.get(Crop, TOMATO)
    bucket = plants_per_slot(glob, tomato, None, "bucket", None)
    assert (bucket.value, bucket.origin) == (2.0, "registry")
    tower = plants_per_slot(glob, glob.get(Crop, STRAWBERRY), None, "tower", None)
    assert (tower.value, tower.origin) == (PLANTS_PER_SLOT_DEFAULTS[GrowingSystem.TOWER], "developer default")
    gutter = plants_per_slot(glob, tomato, None, "gutter", None)
    assert gutter.value is None and gutter.reasons == ("plants_per_slot_unknown:gutter",)
    assert plants_per_slot(glob, tomato, None, "bucket", 1.0).origin == "own"


def test_container_system_and_slot_count():
    shipped = {c.id: c for c in load_presets()["container_types"]}
    assert shipped["preset:tower"].growing_system is GrowingSystem.TOWER
    assert shipped["preset:bucket"].growing_system is GrowingSystem.BUCKET
    assert shipped["preset:wall"].growing_system is None
    stored_by_0135 = ContainerType(id="preset:tower", name="My tower", layout=Layout.RING, levels=5, slots_per_level=6)
    assert container_system(stored_by_0135, shipped) is GrowingSystem.TOWER  # completed template keeps its system
    assert container_system(ContainerType(id="own", name="Own"), shipped) is None
    assert container_slot_count(stored_by_0135) == 30
    assert container_slot_count(shipped["preset:tower"]) is None and container_slot_count(shipped["preset:bucket"]) == 1


# --- planner edge cases ----------------------------------------------------------------------------------------------


def test_propose_is_unknown_without_wish_or_persons():
    glob = global_repo(persons=None)
    entry = facility(glob)
    assert propose_plan(glob, {ENTRY: entry}, NOW).causes == ("no wish: the assistant plans the wishes of the household",)
    save_wish(glob, TOMATO, (6,), 0.5, heated=False)
    result = propose_plan(glob, {ENTRY: entry}, NOW)
    assert result.status is ResultStatus.UNKNOWN and "persons" in result.causes[0]


def test_existing_plantings_reduce_what_the_plan_needs():
    glob = global_repo()
    entry = facility(glob, towers=1, buckets=6)
    save_wish(glob, TOMATO, (6, 7, 8, 9), 0.529, heated=False)
    alone = propose_plan(glob, {ENTRY: entry}, NOW).value.items[0].sets[0].plant_count
    slot = next(s for s in entry.list(Slot) if isinstance(s, Slot))
    start = NOW.replace(year=2027, month=1, day=16)
    planting = Planting(crop_id=TOMATO, plant_count=4, status=PlantingStatus.PLANNED, start_event=PlantingEventKind.SOWING,
                        planned_first_harvest=start + timedelta(days=136), planned_end=start + timedelta(days=391))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=start))
    entry.add(planting)
    item = propose_plan(glob, {ENTRY: entry}, NOW).value.items[0]
    assert item.sets[0].plant_count == alone - 4
    assert all(c.existing_kg > 0 for c in item.coverage)


def test_proposal_fingerprint_is_stable_and_follows_the_proposal():
    """Stage W2-C: the panel accepts only the proposal the user saw; the fingerprint tells a changed one apart."""
    from custom_components.hydroponics_manager.core.assistant import proposal_fingerprint

    glob = global_repo()
    entry = facility(glob, towers=1, buckets=6)
    save_wish(glob, TOMATO, (6, 7, 8, 9), 0.529, heated=False)
    first = proposal_fingerprint(propose_plan(glob, {ENTRY: entry}, NOW).value)
    assert first == proposal_fingerprint(propose_plan(glob, {ENTRY: entry}, NOW).value)
    assert len(first) == 16
    save_wish(glob, TOMATO, (6, 7, 8, 9), 0.8, heated=False)  # more tomatoes: more plants
    assert proposal_fingerprint(propose_plan(glob, {ENTRY: entry}, NOW).value) != first
    save_wish(glob, TOMATO, (6, 7, 8, 9), 0.529, heated=False)
    assert proposal_fingerprint(propose_plan(glob, {ENTRY: entry}, NOW).value) == first
    assert proposal_fingerprint(propose_plan(glob, {ENTRY: entry}, NOW + timedelta(days=1)).value) != first  # another day


def test_a_slot_that_frees_up_by_plan_is_booked_pending_and_created_when_free():
    glob = global_repo()
    entry = facility(glob, towers=0, buckets=1)
    save_wish(glob, TOMATO, (6, 7, 8, 9), 0.529, heated=False, plant_count=2)
    slot = next(s for s in entry.list(Slot) if isinstance(s, Slot))
    old = Planting(crop_id=CUCUMBER, plant_count=1, status=PlantingStatus.ACTIVE, planned_end=NOW + timedelta(days=30))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=old.id, start=NOW - timedelta(days=10)))
    entry.add(old)
    proposal = propose_plan(glob, {ENTRY: entry}, NOW).value
    booking = proposal.items[0].sets[0].bookings[0]
    assert booking.slot_id == slot.id and booking.pending
    plan = accept_plan(glob, {ENTRY: entry}, proposal, NOW)
    steps = {s.key.split("/", 1)[1]: s for s in plan_steps(glob, {ENTRY: entry}, plan.id, NOW).value}
    assert steps["0/start"].status == "waiting"
    assert book_pending(glob, {ENTRY: entry}, plan.id) == []  # still held
    with pytest.raises(ValidationFailed) as err:
        confirm_step(glob, {ENTRY: entry}, plan.id, steps["0/start"].key, NOW)
    assert err.value.translation_key == "assistant_slot_not_free"
    occupancy = next(o for o in entry.list(Occupancy) if o.planting_id == old.id)
    entry.update(dataclasses.replace(occupancy, end=NOW + timedelta(days=20)))  # the user ended the old planting
    created = book_pending(glob, {ENTRY: entry}, plan.id)
    assert len(created) == 1 and entry.get(Planting, created[0]).status is PlantingStatus.PLANNED
    assert glob.get(AssistantPlan, plan.id).items[0].sets[0].bookings[0].planting_id == created[0]


def test_a_later_set_in_a_slot_the_plan_booked_before_waits_and_accept_does_not_overlap():
    """Stage W2-C: succession sets that reuse one slot. An accepted booking holds its slot with an open occupancy, so the
    later set is booked pending (created when the user ends the earlier planting) instead of overlapping on accept."""
    glob = global_repo()
    entry = facility(glob, towers=0, buckets=1)
    save_wish(glob, LETTUCE, (11, 12), 0.041, heated=False, plant_count=2, growing_system=GrowingSystem.BUCKET, plants_per_slot=2)
    proposal = propose_plan(glob, {ENTRY: entry}, NOW).value
    bookings = [b for s in proposal.items[0].sets for b in s.bookings]
    assert len(bookings) > 1 and len({b.slot_id for b in bookings}) == 1
    assert not bookings[0].pending and all(b.pending for b in bookings[1:])
    plan = accept_plan(glob, {ENTRY: entry}, proposal, NOW)  # no OccupancyOverlap
    assert len([p for p in entry.list(Planting) if isinstance(p, Planting)]) == 1
    waiting = [s for s in plan_steps(glob, {ENTRY: entry}, plan.id, NOW).value if s.key.endswith("/start") and s.status == "waiting"]
    assert len(waiting) == len(bookings) - 1


def test_the_later_set_is_created_when_the_user_ends_the_earlier_planting():
    """Stage W2-D review of decision 105: the waiting set gets its planting only once the earlier one has ended (not
    merely when its planned end has passed), one set at a time; until then its start is refused."""
    glob = global_repo()
    entry = facility(glob, towers=0, buckets=1)
    save_wish(glob, LETTUCE, (11, 12), 0.041, heated=False, plant_count=2, growing_system=GrowingSystem.BUCKET, plants_per_slot=2)
    plan = accept_plan(glob, {ENTRY: entry}, propose_plan(glob, {ENTRY: entry}, NOW).value, NOW)
    booked = [s for s in plan.items[0].sets if s.bookings]  # a set that overlaps the first one has no slot at all
    first, second = booked[0], booked[1]
    assert first.bookings[0].planting_id and second.bookings[0].planting_id is None
    late = second.start + timedelta(days=30)  # long after the first set's planned end
    assert book_pending(glob, {ENTRY: entry}, plan.id) == []
    start = next(s for s in plan_steps(glob, {ENTRY: entry}, plan.id, late).value if s.key.endswith(f"/{second.index}/start"))
    assert start.status == "waiting"
    with pytest.raises(ValidationFailed) as err:
        confirm_step(glob, {ENTRY: entry}, plan.id, start.key, late)
    assert err.value.translation_key == "assistant_slot_not_free"
    occupancy = next(o for o in entry.list(Occupancy) if o.planting_id == first.bookings[0].planting_id)
    entry.update(dataclasses.replace(occupancy, end=second.start - timedelta(days=1)))  # the user ended the first set
    created = book_pending(glob, {ENTRY: entry}, plan.id)
    assert len(created) == 1  # the second booked set only; a later one still waits for it
    stored = [s for s in glob.get(AssistantPlan, plan.id).items[0].sets if s.bookings]
    assert stored[1].bookings[0].planting_id == created[0] and all(b.planting_id is None for s in stored[2:] for b in s.bookings)
    assert entry.get(Planting, created[0]).status is PlantingStatus.PLANNED


def test_accept_changes_nothing_when_a_slot_was_taken_meanwhile():
    glob = global_repo()
    entry = facility(glob, towers=0, buckets=2)
    save_wish(glob, TOMATO, (6, 7, 8, 9), 0.529, heated=False, plant_count=4)
    proposal = propose_plan(glob, {ENTRY: entry}, NOW).value
    second = proposal.items[0].sets[0].bookings[1].slot_id
    intruder = Planting(crop_id=CUCUMBER, status=PlantingStatus.ACTIVE)
    entry.add_occupancy(Occupancy(slot_id=second, planting_id=intruder.id, start=NOW))
    entry.add(intruder)
    with pytest.raises(Exception) as err:  # noqa: PT011
        accept_plan(glob, {ENTRY: entry}, proposal, NOW)
    assert getattr(err.value, "translation_key", "") == "occupancy_overlap"
    assert glob.list(AssistantPlan) == [] and [p.id for p in entry.list(Planting)] == [intruder.id]


# --- records ---------------------------------------------------------------------------------------------------------


def test_plan_records_round_trip_and_an_older_reader_keeps_them():
    glob = global_repo()
    entry = facility(glob, towers=1, buckets=4)
    save_wish(glob, TOMATO, (6, 7, 8, 9), 0.529, heated=False)
    plan = accept_plan(glob, {ENTRY: entry}, propose_plan(glob, {ENTRY: entry}, NOW).value, NOW)
    buy = next(s for s in plan_steps(glob, {ENTRY: entry}, plan.id, NOW).value if s.kind == "buy")
    confirm_step(glob, {ENTRY: entry}, plan.id, buy.key, NOW, at=NOW)
    document = glob.to_document()
    again = Repository.from_document(document, GLOBAL_KINDS)
    assert again.get(AssistantPlan, plan.id) == glob.get(AssistantPlan, plan.id)
    assert [w.crop_id for w in again.list(AssistantWish)] == [TOMATO]
    older = tuple(k for k in GLOBAL_KINDS if not k.__name__.startswith("Assistant"))  # a version before W2-A
    kept = Repository.from_document(document, older).to_document()
    assert {u["kind"] for u in kept["unknown"]} >= {"AssistantWish", "AssistantPlan"}
    back = Repository.from_document(kept, GLOBAL_KINDS)
    assert back.get(AssistantPlan, plan.id) == glob.get(AssistantPlan, plan.id)
    assert len(back.list(AssistantStepDone)) == len(glob.list(AssistantStepDone))


def test_wish_validation():
    with pytest.raises(ValidationFailed) as err:
        AssistantWish(crop_id=TOMATO).validate()
    assert err.value.translation_key == "assistant_wish_incomplete"
    with pytest.raises(ValidationFailed):
        AssistantWish(crop_id=TOMATO, demand_id="d", plant_count=0).validate()

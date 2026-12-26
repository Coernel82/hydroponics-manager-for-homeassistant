"""Stage NC: the nutrient compromise per tank (minimax per element, status, grouping onto the tanks) and its use in planning.

Pure. The minimax and the grouping run on synthetic target ranges (known optima); the planner, ``check_planting`` and the
service operation run on the shipped offline registry or on synthetic recipes.
"""

from __future__ import annotations

import itertools
import time
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core import nutrient_compromise as nc
from custom_components.hydroponics_manager.core.assistant.planner import propose_plan
from custom_components.hydroponics_manager.core.assistant.wishes import save_wish
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.assistant import NutrientCompromiseSettings
from custom_components.hydroponics_manager.core.model.circuit import Circuit
from custom_components.hydroponics_manager.core.model.container import ContainerType, Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import Crop, GrowingSystem, ParameterGroup, Quantity, Source, SourceValue
from custom_components.hydroponics_manager.core.model.household import DemandOrigin
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting, PlantingStatus
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.nutrient_circuit import compromise_with_new, nutrient_grouping
from custom_components.hydroponics_manager.core.nutrient_compromise import (
    STATUS_COMPROMISE,
    STATUS_NOT_TOLERATED,
    STATUS_OK,
    STATUS_STRONG,
    STATUS_UNKNOWN,
    STRONG_COMPROMISE_PERCENT,
    compromise,
    group_crops,
    make_crop,
    minimax_value,
    settings_of,
)
from custom_components.hydroponics_manager.core.nutrient_recipes import choose_for_crop, propose_for_circuit
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import ResultStatus

from assistant_fixtures import CUCUMBER, ENTRY, LETTUCE, TOMATO, facility, global_repo

NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)


def _crop(key: str, **ranges: tuple[float, float] | float) -> nc.CompromiseCrop:
    return make_crop(key, key, {e: (v, v) if isinstance(v, float | int) else v for e, v in ranges.items()}, 1)


# ---- the minimax value ---------------------------------------------------------------------------------------------------


def test_overlapping_ranges_give_the_midpoint_of_the_intersection_and_no_deviation():
    x, worst, overlap = minimax_value([(100.0, 200.0), (150.0, 300.0)])
    assert (x, worst, overlap) == (175.0, 0.0, True)
    result = compromise([_crop("a", nutrient_n=(100.0, 200.0)), _crop("b", nutrient_n=(150.0, 300.0))])
    assert result.status == STATUS_OK and result.values == {"nutrient_n": 175.0} and result.worst_percent == 0.0


def test_non_overlapping_ranges_give_the_harmonic_meeting_point_of_the_two_branches():
    # a ends at 80, b starts at 150: the deviations (x-80)/80 and (150-x)/150 meet at the harmonic mean of the two bounds
    x, worst, overlap = minimax_value([(60.0, 80.0), (150.0, 200.0)])
    assert overlap is False and x == pytest.approx(2 / (1 / 80 + 1 / 150))
    assert worst == pytest.approx((x - 80) / 80) == pytest.approx((150 - x) / 150)
    result = compromise([_crop("a", nutrient_n=(60.0, 80.0)), _crop("b", nutrient_n=(150.0, 200.0))])
    fits = {f.key: dict(f.deviations)["nutrient_n"] for f in result.crops}
    assert fits["a"] > 0 > fits["b"]  # the compromise lies above a's range and below b's
    assert abs(fits["a"]) == pytest.approx(abs(fits["b"]))  # and costs both the same
    assert result.status == STATUS_STRONG


def test_the_minimax_is_never_beaten_by_a_value_on_a_fine_grid():
    cases = [
        [(10.0, 20.0), (30.0, 35.0), (50.0, 60.0)],
        [(100.0, 100.0), (120.0, 120.0), (90.0, 95.0), (300.0, 310.0)],
        [(5.0, 6.0), (6.0, 7.0), (8.0, 9.0)],
    ]
    for ranges in cases:
        x, worst, _ = minimax_value(ranges)
        grid = [min(r[0] for r in ranges) + i * 0.01 for i in range(int((max(r[1] for r in ranges) - min(r[0] for r in ranges)) / 0.01) + 1)]
        best_grid = min(max(nc._dev(g, lo, hi) for lo, hi in ranges) for g in grid)
        assert worst <= best_grid + 1e-9


def test_a_missing_element_does_not_constrain_the_crop_and_is_said_per_element():
    result = compromise([_crop("a", nutrient_n=100.0, nutrient_ca=50.0), _crop("b", nutrient_n=100.0)])
    ca = next(e for e in result.elements if e.element == "nutrient_ca")
    assert ca.value == 50.0 and ca.stated_by == ("a",) and ca.unstated_by == ("b",)
    fit_b = next(f for f in result.crops if f.key == "b")
    assert fit_b.unstated == ("nutrient_ca",) and "nutrient_ca" not in dict(fit_b.deviations)  # no invented 0 or deviation
    assert any(n.key == "nutrient_compromise.unstated" for n in result.notes)
    assert result.status == STATUS_OK


def test_ph_and_ec_take_part_like_elements_where_the_crops_have_ranges():
    a = make_crop("a", "a", {"nutrient_n": (100.0, 100.0), "ph": (5.5, 6.0), "ec": (1.0, 1.4)})
    b = make_crop("b", "b", {"nutrient_n": (100.0, 100.0), "ph": (6.5, 7.0)})  # no EC range: it does not constrain EC
    result = compromise([a, b])
    ph = next(e for e in result.elements if e.element == "ph")
    # stage Q: pH in pH units (midpoint of the gap 6.0..6.5, 0.25 pH units off), never in percent
    assert not ph.overlapping and ph.value == pytest.approx(6.25) and ph.unit == "ph" and ph.max_ph == pytest.approx(0.25) and ph.max_percent == 0.0
    ec = next(e for e in result.elements if e.element == "ec")
    assert ec.value == pytest.approx(1.2) and ec.unstated_by == ("b",)
    assert result.status == STATUS_COMPROMISE and result.worst_percent == 0.0 and result.worst_ph == pytest.approx(0.25)  # below 0.3


def test_crops_without_a_recipe_are_unknown_and_never_guessed():
    result = compromise([_crop("a", nutrient_n=100.0), make_crop("z", "z", None)])
    assert result.unknown_keys == ("z",) and [f.key for f in result.crops] == ["a"]
    assert any(n.key == "nutrient_compromise.unknown_crop" for n in result.notes)
    only_unknown = compromise([make_crop("z", "z", None)])
    assert only_unknown.status == STATUS_UNKNOWN and only_unknown.elements == ()


def test_the_strong_limit_is_a_labelled_developer_default_and_changeable():
    pair = [_crop("a", nutrient_n=100.0), _crop("b", nutrient_n=130.0)]  # the middle is 15 % off the lower one's 100 ... worst 13.04 %
    assert compromise(pair).status == STATUS_COMPROMISE
    assert compromise(pair, strong_percent=10.0).status == STATUS_STRONG
    glob = Repository(GLOBAL_KINDS)
    assert settings_of(glob) == (STRONG_COMPROMISE_PERCENT, "developer default") and STRONG_COMPROMISE_PERCENT == 20.0
    glob.add(NutrientCompromiseSettings(name="n", strong_percent=10.0))
    assert settings_of(glob) == (10.0, "own")
    with pytest.raises(Exception):  # noqa: B017, PT011  (a non-positive limit is refused)
        NutrientCompromiseSettings(name="x", strong_percent=0.0).validate()


# ---- the grouping onto the tanks ---------------------------------------------------------------------------------------


def _score(g) -> tuple[float, float, float]:
    return (sum(x.compromise.not_tolerated_weight for x in g.groups), round(g.worst_percent, 9), round(g.sum_percent, 9))


def _brute_force(crops: list[nc.CompromiseCrop], k: int) -> tuple[float, float, float]:
    """The best (largest worst deviation, sum) over all assignments to at most k groups, by trying every assignment."""
    best = (float("inf"),) * 3
    for assignment in itertools.product(range(k), repeat=len(crops)):
        groups = [[c for c, g in zip(crops, assignment, strict=True) if g == i] for i in range(k)]
        results = [compromise(g) for g in groups if g]
        score = (sum(r.not_tolerated_weight for r in results), round(max(r.worst_percent for r in results), 9), round(sum(r.weighted_sum for r in results), 9))
        best = min(best, score)
    return best


def test_the_exact_grouping_finds_the_known_optimum_on_small_cases():
    crops = [_crop("a", nutrient_n=100.0), _crop("b", nutrient_n=105.0), _crop("c", nutrient_n=200.0), _crop("d", nutrient_n=210.0)]
    grouping = group_crops(crops, 2)
    assert grouping.method == "exact"
    assert sorted(sorted(g.keys) for g in grouping.groups) == [["a", "b"], ["c", "d"]]
    assert _score(grouping) == _brute_force(crops, 2)
    one = group_crops(crops, 1)
    assert len(one.groups) == 1 and _score(one) == _brute_force(crops, 1)
    mixed = [_crop("a", nutrient_n=100.0, nutrient_k=300.0), _crop("b", nutrient_n=150.0, nutrient_k=120.0), _crop("c", nutrient_n=90.0, nutrient_k=310.0), _crop("d", nutrient_n=160.0, nutrient_k=110.0), _crop("e", nutrient_n=400.0, nutrient_k=50.0)]
    for k in (1, 2, 3):
        result = group_crops(mixed, k)
        assert _score(result) == _brute_force(mixed, k)


def test_the_largest_deviation_counts_before_the_sum():
    # three groups' worth of crops on two tanks: putting the far crop alone and the rest together has the smaller largest deviation
    crops = [_crop("a", nutrient_n=100.0), _crop("b", nutrient_n=110.0), _crop("c", nutrient_n=120.0), _crop("d", nutrient_n=1000.0)]
    result = group_crops(crops, 2)
    assert sorted(sorted(g.keys) for g in result.groups) == [["a", "b", "c"], ["d"]]


def test_greedy_clustering_above_the_exact_limit_and_on_a_small_case_when_forced(monkeypatch):
    # forced on a small case: it finds the same clusters as the exact search here
    crops = [_crop("a", nutrient_n=100.0), _crop("b", nutrient_n=105.0), _crop("c", nutrient_n=200.0), _crop("d", nutrient_n=210.0), _crop("e", nutrient_n=400.0)]
    exact = group_crops(crops, 3)
    monkeypatch.setattr(nc, "EXACT_MAX_CLASSES", 2)
    greedy = group_crops(crops, 3)
    assert exact.method == "exact" and greedy.method == "greedy"
    assert sorted(sorted(g.keys) for g in greedy.groups) == sorted(sorted(g.keys) for g in exact.groups)
    assert any(n.key == "nutrient_compromise.greedy_not_optimal" for n in greedy.notes)
    monkeypatch.undo()
    # above the limit for real: twelve crops in three tight clusters
    twelve = [_crop(f"{base}{i}", nutrient_n=float(base + i)) for base in (100, 200, 400) for i in range(4)]
    started = time.perf_counter()
    result = group_crops(twelve, 3)
    assert result.method == "greedy" and result.classes == 12 and time.perf_counter() - started < 10
    assert sorted(sorted(k[:3] for k in g.keys) for g in result.groups) == [["100"] * 4, ["200"] * 4, ["400"] * 4]
    assert result.status == STATUS_OK or result.worst_percent < 5


def test_with_at_least_as_many_tanks_as_distinct_recipes_every_deviation_is_zero():
    crops = [_crop("a", nutrient_n=100.0), _crop("b", nutrient_n=100.0), _crop("c", nutrient_n=300.0), _crop("d", nutrient_n=700.0)]
    for k in (3, 4, 9):
        result = group_crops(crops, k)
        assert result.method == "singletons" and result.worst_percent == 0.0 and result.status == STATUS_OK
        assert len(result.groups) == 3  # a and b have identical targets: one class, never split
        assert not result.not_enough_tanks
    one_tank = group_crops(crops, 1)
    assert one_tank.not_enough_tanks and one_tank.status == STATUS_NOT_TOLERATED  # 75 % off: beyond the strong limit
    assert any(n.key == "nutrient_compromise.not_enough_tanks" for n in one_tank.notes)  # warns, returns a result all the same
    same = group_crops(crops[:2], 1)
    assert same.worst_percent == 0.0 and len(same.groups) == 1 and sorted(same.groups[0].keys) == ["a", "b"]


def test_grouping_edge_cases_never_raise():
    assert group_crops([], 2).method == "none"
    assert group_crops([_crop("a", nutrient_n=1.0)], 0).groups == ()
    unknown = group_crops([make_crop("z", "z", None), _crop("a", nutrient_n=1.0)], 2)
    assert unknown.unknown_keys == ("z",) and [g.keys for g in unknown.groups] == [("a",)]


def test_the_exact_search_with_ten_classes_is_fast_enough():
    crops = [_crop(f"c{i}", nutrient_n=float(60 * (i + 1) ** 1.3), nutrient_k=float(500 / (i + 1))) for i in range(10)]
    started = time.perf_counter()
    result = group_crops(crops, 4)
    assert result.method == "exact" and len(result.groups) <= 4 and time.perf_counter() - started < 30


# ---- the proposal for a circuit ----------------------------------------------------------------------------------------


def _synthetic() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    glob.add(Source(id="source:test", name="Test source", url="https://example.org"))
    for crop_id in ("crop:a", "crop:b", "crop:c"):
        glob.add(Crop(id=crop_id, name=crop_id, scientific_name=crop_id))
    return glob


def _recipe(glob: Repository, crop: str, values: dict[str, float]) -> None:
    for element, value in values.items():
        glob.add(
            SourceValue(
                id=f"sv:{crop}:{element}", name="sv", crop_id=crop, quantity=Quantity(element), minimum=value, maximum=value, unit="mg/L",
                parameter_group=ParameterGroup(group_id=f"recipe:{crop}", context="t"), source_id="source:test", stage="vegetative",
            )
        )  # fmt: skip


def test_the_proposal_for_a_circuit_is_the_compromise_with_deviations_and_the_old_pick_as_alternative():
    glob = _synthetic()
    _recipe(glob, "crop:a", {"nutrient_n": 100.0, "nutrient_k": 200.0})
    _recipe(glob, "crop:b", {"nutrient_n": 110.0, "nutrient_k": 220.0})
    per_crop = [choose_for_crop(glob, c, phase_key="vegetative") for c in ("crop:a", "crop:b")]
    proposal = propose_for_circuit("c1", None, per_crop)
    assert proposal.chosen.kind == "compromise" and proposal.compromise.status == STATUS_COMPROMISE
    assert proposal.alternative_single_recipe.crop_id in ("crop:a", "crop:b")
    worst = {f.crop_id: f.worst_percent for f in proposal.compromise.crops}
    assert max(worst.values()) == pytest.approx(proposal.compromise.worst_percent)
    # a changed limit changes the status, not the values
    strict = propose_for_circuit("c1", None, per_crop, strong_percent=1.0)
    assert strict.compromise.status == STATUS_STRONG and strict.compromise.values == proposal.compromise.values
    # a crop without a recipe is listed as unknown, the proposal is still made
    missing = propose_for_circuit("c1", None, [*per_crop, choose_for_crop(glob, "crop:c", phase_key="vegetative")])
    assert missing.chosen.kind == "compromise" and missing.compromise.unknown_keys and any(c.key == "nutrient_recipes.crop_without_recipe" for c in missing.causes)


def test_pH_and_EC_ranges_from_the_caller_move_the_proposal_status():
    glob = _synthetic()
    _recipe(glob, "crop:a", {"nutrient_n": 100.0})
    _recipe(glob, "crop:b", {"nutrient_n": 100.0})
    per_crop = [choose_for_crop(glob, c, phase_key="vegetative") for c in ("crop:a", "crop:b")]
    ranges = {"crop:a": {"ph": (5.0, 5.5)}, "crop:b": {"ph": (6.2, 6.7)}}  # stage Q: 0.35 pH units off each: strong, below 0.6
    proposal = propose_for_circuit("c1", None, per_crop, lambda p: ranges[p.crop_id])
    assert proposal.compromise.status == STATUS_STRONG and "ph" in proposal.compromise.values
    assert all(t.element != "ph" for t in proposal.chosen.elements)  # pH is not a fertilizer element: never in the dose recipe


def test_the_fertilizer_dose_works_on_the_compromise_recipe_by_default():
    glob = _synthetic()
    _recipe(glob, "crop:a", {"nutrient_n": 100.0})
    _recipe(glob, "crop:b", {"nutrient_n": 140.0})
    from custom_components.hydroponics_manager.core.model.circuit import Fertilizer  # noqa: PLC0415

    glob.add(Fertilizer(name="N", composition={"nutrient_n": 100.0}, composition_basis="ml"))
    entry = _entry_with(glob, ("crop:a", "crop:b"))
    module = ALL_MODULES["D"](ModuleContext(repository=entry[0], interfaces=Interfaces(), global_repository=glob))
    dose = module.fertilizer_dose(entry[1].id, None, NOW, stage="vegetative")
    assert dose.status is ResultStatus.ESTIMATED and dose.value.recipe.kind == "compromise"
    (item,) = dose.value.fit.doses
    assert item.amount == pytest.approx(2 / (1 / 100 + 1 / 140) / 100)  # ml per litre meeting the compromise value exactly


def _entry_with(glob: Repository, crops: tuple[str, ...], circuits: int = 1):
    entry = Repository(ENTRY_KINDS)
    glob.add(ContainerType(id="ct:1", name="CT", growing_system=GrowingSystem.BUCKET))
    made = [entry.add(Circuit(name=f"C{i + 1}", volume_l=100.0, greenhouse_id="gh")) for i in range(circuits)]
    spot = entry.add(Spot(container_type_id="ct:1", greenhouse_id="gh", circuit_id=made[0].id))
    for index, crop in enumerate(crops):
        slot = entry.add(Slot(spot_id=spot.id, index=index))
        planting = entry.add(Planting(crop_id=crop, status=PlantingStatus.ACTIVE))
        entry.add(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - timedelta(days=5)))
    return entry, made[0]


# ---- the grouping service operation ------------------------------------------------------------------------------------


def test_the_grouping_operation_compares_with_the_current_circuits_and_names_plantings_on_a_strong_one():
    glob = _synthetic()
    _recipe(glob, "crop:a", {"nutrient_n": 80.0})
    _recipe(glob, "crop:b", {"nutrient_n": 200.0})
    _recipe(glob, "crop:c", {"nutrient_n": 82.0})
    entry, circuit = _entry_with(glob, ("crop:a", "crop:b"), circuits=2)  # a and b share the first circuit, the second is empty
    module = ALL_MODULES["D"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    result = module.nutrient_grouping(NOW)
    assert result.status is ResultStatus.ESTIMATED
    view = result.value
    assert view.tanks == 2 and view.tanks_from == "circuits" and view.circuits == 2
    assert view.suggested.status == STATUS_OK and view.suggested.method == "singletons"  # two tanks, two recipes: no compromise needed
    current = {row.name: row for row in view.current}
    assert current["C1"].compromise.status == STATUS_NOT_TOLERATED and current["C2"].compromise is None
    assert {crop for _, crop, _ in view.strong_plantings} == {"crop:a", "crop:b"}
    assert {row[1] for row in view.assignment} == {0, 1}  # the suggested tank of each crop
    assert view.strong_origin == "developer default" and view.strong_percent == 20.0
    # what if: one tank only
    one = module.nutrient_grouping(NOW, tanks=1).value
    assert one.tanks_from == "given" and one.suggested.not_enough_tanks
    # named crops instead of the plantings
    named = module.nutrient_grouping(NOW, tanks=1, crops=["crop:a", "crop:c"]).value
    assert [c.crop_id for c in named.crops] == ["crop:a", "crop:c"] and not named.suggested.not_enough_tanks
    assert module.nutrient_grouping(NOW, tanks=0).status is ResultStatus.UNKNOWN
    empty = ALL_MODULES["D"](ModuleContext(repository=Repository(ENTRY_KINDS), interfaces=Interfaces(), global_repository=glob))
    assert empty.nutrient_grouping(NOW).status is ResultStatus.UNKNOWN


def test_the_grouping_uses_the_accepted_plan_and_the_wishes_by_default():
    glob = global_repo()
    entry = facility(glob, towers=0, buckets=2, circuits="one")
    save_wish(glob, TOMATO, (6, 7), 0.5, heated=False, origin=DemandOrigin.RULE_OF_THUMB)
    save_wish(glob, CUCUMBER, (6, 7), 0.2, heated=False, plant_count=4)
    module = ALL_MODULES["D"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    view = module.nutrient_grouping(NOW).value
    assert {c.crop_id for c in view.crops} == {TOMATO, CUCUMBER} and all(c.sources == ("wish",) for c in view.crops)
    assert view.tanks == 1 and {c.circuits for c in view.crops} == {()}  # nothing stands on a circuit yet


# ---- planning: the planner prefers the circuit with the smaller deviation, warnings never block -----------------------


def _two_circuit_facility(glob: Repository, far_crop: str, near_crop: str):
    """Four buckets, the circuits alternate (1, 2, 1, 2); the first two hold the given crops, the last two are free."""
    import dataclasses  # noqa: PLC0415

    entry = facility(glob, towers=0, buckets=4, circuits="")
    spots = sorted(entry.list(Spot), key=lambda s: s.name)
    c1 = entry.add(Circuit(name="Circuit 1", greenhouse_id=spots[0].greenhouse_id, volume_l=100.0))
    c2 = entry.add(Circuit(name="Circuit 2", greenhouse_id=spots[0].greenhouse_id, volume_l=100.0))
    for index, spot in enumerate(spots):
        entry.update(dataclasses.replace(spot, circuit_id=(c1, c2)[index % 2].id))
    for spot, crop in zip(spots[:2], (far_crop, near_crop), strict=True):
        slot = next(s for s in entry.list(Slot) if s.spot_id == spot.id)
        planting = entry.add(Planting(crop_id=crop, status=PlantingStatus.ACTIVE, plant_count=1))
        entry.add(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - timedelta(days=20)))
    return entry, c1, c2


def _deviation(glob: Repository, entry: Repository, circuit: str, crop: str) -> float:
    return compromise_with_new(entry, glob, [entry], circuit, NOW, None, crop, None)[1].worst_percent


def test_the_planner_books_the_circuit_where_the_crop_gives_the_smallest_compromise_and_warns_without_blocking():
    glob = global_repo()
    candidates = [TOMATO, LETTUCE, "crop:capsicum_annuum", "crop:ocimum_basilicum"]
    probe = facility(glob, towers=0, buckets=0)
    devs = {}
    for other in candidates:
        scratch, c1, _c2 = _two_circuit_facility(glob, other, other)
        devs[other] = _deviation(glob, scratch, c1.id, CUCUMBER)
    near, far = min(devs, key=devs.get), max(devs, key=devs.get)
    assert devs[near] < devs[far], devs  # the registry gives crops with different recipes
    del probe
    entry, c1, c2 = _two_circuit_facility(glob, far, near)  # the far crop on circuit 1: the old order would book it first
    assert _deviation(glob, entry, c2.id, CUCUMBER) < _deviation(glob, entry, c1.id, CUCUMBER)
    save_wish(glob, CUCUMBER, (6, 7, 8), 0.2, heated=False, plant_count=1, growing_system=GrowingSystem.BUCKET)
    proposal = propose_plan(glob, {ENTRY: entry}, NOW)
    item = proposal.value.items[0]
    booked = [b for s in item.sets for b in s.bookings]
    assert booked, "the plan must still book a slot: a compromise only warns"
    spot_of = {s.id: s for s in entry.list(Spot)}
    slot_spot = {s.id: spot_of[s.spot_id] for s in entry.list(Slot)}
    assert slot_spot[booked[0].slot_id].circuit_id == c2.id  # the circuit with the smaller deviation, though circuit 1 sorts first
    notes = [n for n in item.assumptions if hasattr(n, "key")]
    assert any(n.key == "nutrient_compromise.planned_status" for n in notes)
    after = _deviation(glob, entry, c2.id, CUCUMBER)
    if after > STRONG_COMPROMISE_PERCENT:  # a strong compromise on the best circuit: the "too few tanks" note, still booked
        assert any(n.key == "nutrient_compromise.too_few_tanks_for_crops" for n in notes)


def test_check_planting_warns_when_a_planting_would_turn_the_compromise_strong_and_still_allows_it():
    glob = _synthetic()
    _recipe(glob, "crop:a", {"nutrient_n": 80.0})
    _recipe(glob, "crop:b", {"nutrient_n": 200.0})
    entry, circuit = _entry_with(glob, ("crop:a",))
    spot = next(iter(entry.list(Spot)))
    free = entry.add(Slot(spot_id=spot.id, index=5))
    module = ALL_MODULES["B"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob, household_repositories=(entry,)))
    result = module.check_planting("crop:b", free.id, NOW)
    assert result.value is not None and result.value.planting_allowed  # never blocks
    strong = [w for w in result.value.warnings if w.startswith("tank_compromise_strong:")]
    assert len(strong) == 1 and strong[0].split(":")[1] == circuit.id and float(strong[0].split(":")[2]) > STRONG_COMPROMISE_PERCENT
    assert any(n.key == "nutrient_compromise.would_turn_strong" for n in result.assumptions)
    same = module.check_planting("crop:a", free.id, NOW)  # the same crop in the same phase adds no deviation
    assert not [w for w in same.value.warnings if w.startswith("tank_compromise")]
    glob.add(Crop(id="crop:d", name="d", scientific_name="d"))
    unknown = module.check_planting("crop:d", free.id, NOW)  # no recipe: nothing is invented, nothing is reported
    assert not [w for w in unknown.value.warnings if w.startswith("tank_compromise")]


def test_grouping_helper_is_pure_and_probes_do_not_raise():
    glob = _synthetic()
    entry = Repository(ENTRY_KINDS)
    assert nutrient_grouping(entry, glob, [entry], NOW).crops == ()
    module = ALL_MODULES["D"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    assert "nutrient_grouping" in module.probe() and "nutrient_grouping" in module.info.operations


def test_when_no_circuit_fits_without_a_strong_compromise_the_planner_warns_and_still_books():
    glob = global_repo()
    glob.add(NutrientCompromiseSettings(name="Own limit", strong_percent=0.5))  # every real difference is strong now
    entry, _c1, _c2 = _two_circuit_facility(glob, TOMATO, TOMATO)
    save_wish(glob, CUCUMBER, (6, 7, 8), 0.2, heated=False, plant_count=1, growing_system=GrowingSystem.BUCKET)
    item = propose_plan(glob, {ENTRY: entry}, NOW).value.items[0]
    assert [b for s in item.sets for b in s.bookings]  # booked all the same
    keys = {n.key for n in item.assumptions if hasattr(n, "key")}
    assert "nutrient_compromise.too_few_tanks_for_crops" in keys and "nutrient_compromise.planned_status" in keys


# ---- not tolerated: the third level -------------------------------------------------------------------------------------


def test_not_tolerated_is_a_separate_level_above_strong_with_a_labelled_developer_default():
    assert nc.NOT_TOLERATED_PERCENT == 40.0 > nc.STRONG_COMPROMISE_PERCENT
    moderate = compromise([_crop("a", nutrient_n=100.0), _crop("b", nutrient_n=130.0)])
    strong = compromise([_crop("a", nutrient_n=100.0), _crop("b", nutrient_n=160.0)])  # 23 % off: beyond 20, below 40
    bad = compromise([_crop("a", nutrient_n=100.0), _crop("b", nutrient_n=300.0)])  # the value 150 is 50 % off for crop a
    assert (moderate.status, strong.status, bad.status) == (STATUS_COMPROMISE, STATUS_STRONG, STATUS_NOT_TOLERATED)
    assert moderate.intolerances == () and strong.intolerances == ()
    assert {i.key for i in bad.intolerances} == {"a", "b"}
    assert all(i.basis == "developer default" and i.element == "nutrient_n" for i in bad.intolerances)
    first = next(i for i in bad.intolerances if i.key == "a")
    assert (first.value, first.minimum, first.maximum, first.percent) == (pytest.approx(150.0), 100.0, 100.0, pytest.approx(50.0))
    assert all(f.not_tolerated for f in bad.crops)
    # a higher own threshold turns it back into a strong compromise
    assert compromise([_crop("a", nutrient_n=100.0), _crop("b", nutrient_n=300.0)], not_tolerated_percent=60.0).status == STATUS_STRONG


def test_registry_tolerance_limits_decide_before_the_developer_default():
    # the value is 23 % off (below the 40 % default) but above the registry maximum of 110 for crop a: not tolerated, basis registry
    a = make_crop("a", "a", {"nutrient_n": (100.0, 100.0)}, limits={"nutrient_n": (None, 110.0)})
    result = compromise([a, _crop("b", nutrient_n=160.0)])
    assert result.status == STATUS_NOT_TOLERATED
    (hit,) = result.intolerances
    assert hit.key == "a" and hit.basis == "registry" and hit.percent < 40.0
    # 50 % off, but inside the registry tolerance limit of both crops: tolerated, the deviation alone says strong
    wide = [make_crop(k, k, {"nutrient_n": (v, v)}, limits={"nutrient_n": (50.0, 400.0)}) for k, v in (("a", 100.0), ("b", 300.0))]
    inside = compromise(wide)
    assert inside.intolerances == () and inside.status == STATUS_STRONG


def test_the_warning_is_keyed_names_crop_element_value_range_and_deviation():
    bad = compromise([_crop("a", nutrient_n=100.0), _crop("b", nutrient_n=300.0)])
    notes = nc.intolerance_notes(bad.intolerances, "Main")
    assert len(notes) == 2 and {n.key for n in notes} == {"nutrient_compromise.not_tolerated"}
    n = next(n for n in notes if n.params["crop_id"] == "a")
    assert n.params["circuit"] == "Main" and n.params["element"] == "nutrient_n" and n.params["range"] == "100-100"
    assert n.params["value"] == pytest.approx(150.0) and n.params["percent"] == pytest.approx(50.0)
    assert "a probably does not tolerate the nutrient solution of circuit Main" in str(n)


def test_the_limit_can_be_set_and_is_labelled():
    glob = Repository(GLOBAL_KINDS)
    assert nc.tolerance_of(glob) == (40.0, "developer default")
    glob.add(NutrientCompromiseSettings(name="n", not_tolerated_percent=60.0))
    assert nc.tolerance_of(glob) == (60.0, "own") and nc.settings_of(glob) == (20.0, "developer default")
    with pytest.raises(Exception):  # noqa: B017, PT011
        NutrientCompromiseSettings(name="x", not_tolerated_percent=-1.0).validate()


def test_the_grouping_treats_one_not_tolerated_crop_as_worse_than_any_number_of_strong_compromises():
    a = make_crop("a", "a", {"nutrient_n": (100.0, 100.0)}, limits={"nutrient_n": (None, 110.0)})
    crops = [a, _crop("b", nutrient_n=150.0), _crop("c", nutrient_n=250.0)]
    # {a, b} costs 20 % but a does not tolerate 120; {b, c} costs 25 % and is only strong: the second must win
    result = group_crops(crops, 2)
    assert sorted(sorted(g.keys) for g in result.groups) == [["a"], ["b", "c"]]
    assert result.status == STATUS_STRONG and not any(g.compromise.intolerances for g in result.groups)
    assert _score(result) == _brute_force(crops, 2)
    forced = group_crops(crops, 1)  # one tank: nothing helps, the warning names the crop
    assert forced.status == STATUS_NOT_TOLERATED and forced.not_enough_tanks
    assert any(n.key == "nutrient_compromise.not_tolerated" for n in forced.notes)


def test_propose_check_grouping_and_overview_surface_the_warning_without_blocking():
    from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse  # noqa: PLC0415

    glob = _synthetic()
    _recipe(glob, "crop:a", {"nutrient_n": 80.0})
    _recipe(glob, "crop:b", {"nutrient_n": 200.0})
    entry, circuit = _entry_with(glob, ("crop:a", "crop:b"))
    entry.add(Greenhouse(id="gh", name="GH"))
    ctx = ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob, household_repositories=(entry,))
    proposal = ALL_MODULES["D"](ctx).propose_nutrient_recipe(circuit.id, NOW, stage="vegetative")
    assert proposal.value.compromise.status == STATUS_NOT_TOLERATED and proposal.value.chosen is not None  # still proposed
    texts = [n for n in proposal.assumptions if n.key == "nutrient_compromise.not_tolerated"]
    assert {n.params["crop_id"] for n in texts} == {"crop:a", "crop:b"} and texts[0].params["circuit"] == "C1"
    grouping = ALL_MODULES["D"](ctx).nutrient_grouping(NOW, tanks=1)
    view = grouping.value
    assert view.suggested.status == STATUS_NOT_TOLERATED and view.warnings
    assert {crop for _, crop, _ in view.not_tolerated_plantings} == {"crop:a", "crop:b"}
    assert (view.not_tolerated_percent, view.not_tolerated_origin) == (40.0, "developer default")
    assert any(n.key == "nutrient_compromise.not_tolerated" for n in grouping.assumptions)
    overview = ALL_MODULES["J"](ctx).overview("gh", NOW)
    assert overview.value is not None
    assert {n.params["crop_id"] for n in overview.value.nutrient_warnings} == {"crop:a", "crop:b"}  # among the overview warnings
    # check_planting: a third crop far from both is reported for itself; the planting stays allowed
    spot = next(iter(entry.list(Spot)))
    free = entry.add(Slot(spot_id=spot.id, index=9))
    glob.add(Crop(id="crop:e", name="e", scientific_name="e"))
    _recipe(glob, "crop:e", {"nutrient_n": 600.0})
    check = ALL_MODULES["B"](ctx).check_planting("crop:e", free.id, NOW)
    assert check.value.planting_allowed  # never blocks
    assert any(w.startswith("tank_not_tolerated:") and ":crop:e:" in w for w in check.value.warnings)
    assert any(getattr(n, "key", "") == "nutrient_compromise.not_tolerated" for n in check.assumptions)


def test_the_planner_names_the_plant_that_does_not_tolerate_the_circuit_and_still_books():
    glob = global_repo()
    glob.add(NutrientCompromiseSettings(name="Own", not_tolerated_percent=0.5))
    entry, _c1, _c2 = _two_circuit_facility(glob, TOMATO, TOMATO)
    save_wish(glob, CUCUMBER, (6, 7, 8), 0.2, heated=False, plant_count=1, growing_system=GrowingSystem.BUCKET)
    item = propose_plan(glob, {ENTRY: entry}, NOW).value.items[0]
    assert [b for s in item.sets for b in s.bookings]
    assert any(getattr(n, "key", "") == "nutrient_compromise.not_tolerated" for n in item.assumptions)

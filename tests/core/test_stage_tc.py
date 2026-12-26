"""Stage TC: temperature conflicts and the compromise temperature of one greenhouse air (fixture values, nothing from the registry)."""

from __future__ import annotations

from datetime import UTC, datetime

from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.assistant import NutrientCompromiseSettings
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import Crop, Quantity, RegistryValue
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.temperature_compromise import (
    STATUS_COMPROMISE,
    STATUS_IMPOSSIBLE,
    STATUS_OK,
    STATUS_STRONG,
    STATUS_UNKNOWN,
    STRONG_COMPROMISE_KELVIN,
    TemperatureNeeds,
    strong_limit_of,
    temperature_compromise,
)


def _t(month: int, day: int) -> datetime:
    return datetime(2026, month, day, tzinfo=UTC)


def _needs(crop_id, day=None, night=None, lower=None, upper=None, count=1):
    return TemperatureNeeds(crop_id, day, "day_temperature_optimum" if day else "", night, lower, upper, count)


# ---- the pure compromise ------------------------------------------------------------------------------------------------


def test_overlapping_optima_give_the_midpoint_of_the_intersection_and_ok():
    result = temperature_compromise([_needs("a", (18, 24)), _needs("b", (20, 28))])
    assert result.status == STATUS_OK
    assert result.day.value == 22.0 and result.day.worst_kelvin == 0.0 and result.day.overlap


def test_disjoint_optima_give_the_gap_midpoint_and_a_graded_status_in_kelvin():
    result = temperature_compromise([_needs("a", (15, 18)), _needs("b", (20, 24))])  # gap 2 K -> 1 K each
    assert (result.day.value, result.day.worst_kelvin, result.status) == (19.0, 1.0, STATUS_COMPROMISE)
    strong = temperature_compromise([_needs("a", (10, 12)), _needs("b", (20, 24))])  # gap 8 K -> 4 K each
    assert (strong.day.value, strong.day.worst_kelvin, strong.status) == (16.0, 4.0, STATUS_STRONG)
    assert not strong.impossible  # disjoint optima alone are never impossible


def test_the_strong_limit_can_be_set():
    assert temperature_compromise([_needs("a", (10, 12)), _needs("b", (20, 24))], 5.0).status == STATUS_COMPROMISE


def test_hard_limits_that_contradict_are_impossible_and_name_the_crops():
    result = temperature_compromise([_needs("warm", (24, 30), lower=18.0), _needs("cool", (12, 18), upper=15.0)])
    assert result.status == STATUS_IMPOSSIBLE and result.impossible
    assert (result.lower_crop, result.upper_crop, result.lower, result.upper) == ("warm", "cool", 18.0, 15.0)
    assert result.day is None and result.night is None  # nothing is proposed for an impossible combination


def test_the_proposal_is_moved_into_the_hard_limits():
    # the gap midpoint is 15 degC, but the second crop stops growing below 17
    result = temperature_compromise([_needs("a", (8, 12)), _needs("b", (18, 22), lower=17.0)])
    assert result.day.value == 17.0 and result.day.clamped and result.status == STATUS_STRONG


def test_day_and_night_are_separate_channels():
    result = temperature_compromise([_needs("a", (20, 26), (12, 16)), _needs("b", (22, 28), (14, 18))])
    assert (result.day.value, result.night.value) == (24.0, 15.0)


def test_unknown_limits_are_named_and_never_read_as_no_conflict():
    result = temperature_compromise([_needs("a", (20, 24), lower=15.0), _needs("b", (20, 24))])
    assert not result.complete and result.lower_unknown == ("b",) and result.upper_unknown == ("a", "b")
    assert not result.impossible


def test_nothing_stated_is_unknown():
    assert temperature_compromise([_needs("a"), _needs("b")]).status == STATUS_UNKNOWN
    assert temperature_compromise([]).status == STATUS_UNKNOWN


def test_the_strong_limit_is_a_labelled_developer_default_unless_the_user_sets_one():
    glob = Repository(GLOBAL_KINDS)
    assert strong_limit_of(glob) == (STRONG_COMPROMISE_KELVIN, "developer default")
    glob.add(NutrientCompromiseSettings(name="s", temperature_strong_kelvin=5.0))
    assert strong_limit_of(glob) == (5.0, "own")


# ---- in the planting check ----------------------------------------------------------------------------------------------


def _world():
    """One greenhouse with two spots (each one slot); a warm crop (growth minimum 18 degC) and a cold crop (heat limit 15 degC)."""
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    a = entry.add(Spot(name="A", greenhouse_id="gh1"))
    b = entry.add(Spot(name="B", greenhouse_id="gh1"))
    other = entry.add(Spot(name="C", greenhouse_id="gh2"))
    slots = {k: entry.add(Slot(spot_id=s.id)) for k, s in (("a", a), ("b", b), ("other", other))}
    warm = glob.add(Crop(name="Warm", scientific_name="W", total_growth_days=60))
    cold = glob.add(Crop(name="Cold", scientific_name="C", total_growth_days=60))
    glob.add(RegistryValue(crop_id=warm.id, quantity=Quantity.AIR_TEMPERATURE_MIN_GROWTH, minimum=18.0, maximum=18.0))
    glob.add(RegistryValue(crop_id=cold.id, quantity=Quantity.HEAT_STRESS_MAX, minimum=15.0, maximum=15.0))
    module = ALL_MODULES["B"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob, household_repositories=(entry,)))
    return module, entry, glob, slots, warm, cold


def _stand(entry, crop, slot):
    planting = entry.add(Planting(crop_id=crop.id))
    entry.add(Occupancy(slot_id=slot.id, planting_id=planting.id, start=_t(5, 1), end=None))
    return planting


def test_an_impossible_combination_in_one_greenhouse_is_not_allowed():
    module, entry, _, slots, warm, cold = _world()
    _stand(entry, warm, slots["b"])
    result = module.check_planting(cold.id, slots["a"].id, _t(5, 10))
    assert not result.value.planting_allowed
    assert any(w.startswith(f"temperature_impossible:{warm.id}:{cold.id}:18:15") for w in result.value.warnings)


def test_another_greenhouse_or_another_time_shares_no_air():
    module, entry, _, slots, warm, cold = _world()
    planting = _stand(entry, warm, slots["b"])
    assert module.check_planting(cold.id, slots["other"].id, _t(5, 10)).value.planting_allowed
    stored = next(o for o in entry.list(Occupancy) if o.planting_id == planting.id)
    stored.end = _t(5, 5)  # the warm crop is gone before the new one starts
    entry.update(stored)
    assert module.check_planting(cold.id, slots["a"].id, _t(5, 10)).value.planting_allowed


def test_a_crop_without_limits_is_named_as_not_checked_and_never_blocks():
    module, entry, glob, slots, warm, _ = _world()
    plain = glob.add(Crop(name="Plain", scientific_name="P", total_growth_days=60))
    _stand(entry, warm, slots["b"])
    result = module.check_planting(plain.id, slots["a"].id, _t(5, 10))
    assert result.value.planting_allowed
    assert any(w.startswith("temperature_conflict_not_checked:") and plain.id in w for w in result.value.warnings)


def test_a_conflict_the_greenhouse_already_had_is_not_refused_again_and_a_move_inside_it_is_allowed():
    module, entry, _, slots, warm, cold = _world()
    _stand(entry, warm, slots["b"])
    cold_planting = _stand(entry, cold, slots["a"])  # already impossible together (stored before the data existed)
    assert module.check_planting(cold.id, slots["a"].id, _t(6, 1), cold_planting.id).value.planting_allowed  # a move inside it
    free = entry.add(Slot(spot_id=slots["a"].spot_id, index=1))
    assert module.check_planting(cold.id, free.id, _t(6, 1)).value.planting_allowed  # one more of the same: nothing new


def test_a_move_into_the_greenhouse_that_causes_the_conflict_is_refused():
    module, entry, _, slots, warm, cold = _world()
    _stand(entry, warm, slots["b"])
    elsewhere = _stand(entry, cold, slots["other"])
    assert not module.check_planting(cold.id, slots["a"].id, _t(6, 1), elsewhere.id).value.planting_allowed

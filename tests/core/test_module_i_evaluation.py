"""Module I (evaluation): yield comparison and ripening correction on recorded harvests."""

from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.common import EventOrigin
from custom_components.hydroponics_manager.core.model.crops import Crop, CropGroup
from custom_components.hydroponics_manager.core.model.crops import DemandUnit
from custom_components.hydroponics_manager.core.model.household import Demand, Household, HouseholdPeriod
from custom_components.hydroponics_manager.core.model.planting import (
    Harvest,
    Planting,
    PlantingEvent,
    PlantingEventKind,
    PlantingStatus,
    YieldEstimate,
)
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import ResultStatus

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


def _build(**crop_kwargs):
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    crop = glob.add(Crop(name="Basil", scientific_name="Ocimum basilicum", **crop_kwargs))
    module = ALL_MODULES["I"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, crop


def _planting(entry, crop, plants=4, **kwargs):
    return entry.add(Planting(crop_id=crop.id, plant_count=plants, **kwargs))


def _harvest(entry, planting, when, kg=None, pieces=None):
    return entry.add(Harvest(planting_id=planting.id, time=when, weight_kg=kg, piece_count=pieces))


def test_yield_per_plant_against_expected():
    module, entry, crop = _build(expected_yield_per_plant=0.5)
    a, b = _planting(entry, crop, 4), _planting(entry, crop, 6)
    _harvest(entry, a, T0, kg=1.0)
    _harvest(entry, a, T0 + timedelta(days=7), kg=1.0)
    _harvest(entry, b, T0, kg=3.0)
    result = module.yield_comparison(crop.id, None, 2026)
    assert result.status is ResultStatus.VALID
    assert result.value.actual_kg_per_plant == 0.5
    assert (result.value.plant_count, result.value.planting_count) == (10, 2)
    assert result.value.expected_kg_per_plant == 0.5


def test_other_year_variety_and_cancelled_are_not_counted():
    module, entry, crop = _build(expected_yield_per_plant=1.0)
    keep = _planting(entry, crop, 2, variety="genovese")
    other = _planting(entry, crop, 2, variety="thai")
    gone = _planting(entry, crop, 2, variety="genovese", status=PlantingStatus.CANCELLED)
    _harvest(entry, keep, T0, kg=1.0)
    _harvest(entry, keep, datetime(2025, 12, 31, tzinfo=UTC), kg=50.0)
    _harvest(entry, other, T0, kg=9.0)
    _harvest(entry, gone, T0, kg=9.0)
    value = module.yield_comparison(crop.id, "genovese", 2026).value
    assert value.actual_kg_per_plant == 0.5
    assert value.planting_count == 1


def test_unknown_without_expected_yield_or_harvests():
    module, entry, crop = _build()
    _harvest(entry, _planting(entry, crop), T0, kg=1.0)
    assert module.yield_comparison(crop.id, None, 2026).status is ResultStatus.UNKNOWN  # no expected yield
    module, entry, crop = _build(expected_yield_per_plant=1.0)
    _planting(entry, crop)
    assert module.yield_comparison(crop.id, None, 2026).status is ResultStatus.UNKNOWN  # no harvest
    assert module.yield_comparison("nope", None, 2026).status is ResultStatus.UNKNOWN


def test_counted_harvest_is_converted_and_marked_estimated():
    module, entry, crop = _build(expected_yield_per_plant=1.0, piece_weight=0.25)
    planting = _planting(entry, crop, 2)
    _harvest(entry, planting, T0, pieces=4)
    result = module.yield_comparison(crop.id, None, 2026)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.actual_kg_per_plant == 0.5
    assert any("piece weight" in a for a in result.assumptions)


def test_harvest_without_weight_and_planting_without_plants_are_left_out_and_named():
    module, entry, crop = _build(expected_yield_per_plant=1.0)
    good = _planting(entry, crop, 2)
    no_count = entry.add(Planting(crop_id=crop.id))
    _harvest(entry, good, T0, kg=1.0)
    _harvest(entry, good, T0, pieces=3)  # no piece weight on the crop
    _harvest(entry, no_count, T0, kg=5.0)
    result = module.yield_comparison(crop.id, None, 2026)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.actual_kg_per_plant == 0.5
    assert len(result.assumptions) == 2


def test_yield_estimates_are_never_actual():
    module, entry, crop = _build(expected_yield_per_plant=1.0)
    planting = _planting(entry, crop, 2)
    entry.add(YieldEstimate(planting_id=planting.id, estimated_total_yield_kg=99.0))
    assert module.yield_comparison(crop.id, None, 2026).status is ResultStatus.UNKNOWN


def _sow(entry, planting, when, origin=EventOrigin.ACTUAL):
    entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.SOWING, time=when, origin=origin))


def test_ripening_correction_is_mean_deviation_from_target():
    module, entry, crop = _build(first_harvest_day=40.0)
    a, b = _planting(entry, crop), _planting(entry, crop)
    _sow(entry, a, T0)
    _harvest(entry, a, T0 + timedelta(days=46))
    _harvest(entry, a, T0 + timedelta(days=60))  # only the first harvest counts
    _sow(entry, b, T0)
    _harvest(entry, b, T0 + timedelta(days=38))
    result = module.ripening_correction(crop.id, None)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.correction_days == 2.0  # (6 + -2) / 2
    assert result.value.sample_count == 2
    assert result.assumptions


def test_ripening_ignores_planned_sowing_and_missing_target():
    module, entry, crop = _build(first_harvest_day=40.0)
    planting = _planting(entry, crop)
    _sow(entry, planting, T0, origin=EventOrigin.PLANNED)
    _harvest(entry, planting, T0 + timedelta(days=50))
    assert module.ripening_correction(crop.id, None).status is ResultStatus.UNKNOWN
    module, entry, crop = _build()  # no target time
    planting = _planting(entry, crop)
    _sow(entry, planting, T0)
    _harvest(entry, planting, T0 + timedelta(days=50))
    assert module.ripening_correction(crop.id, None).status is ResultStatus.UNKNOWN


JUNE = datetime(2026, 6, 10, 9, 0, tzinfo=UTC)
JUNE_KG = 30 / 7  # one person, 1 kg per person and week, 30 days


def _suff_world(persons=1.0, amount=1.0, unit=DemandUnit.KG, **crop_kwargs):
    module, entry, crop = _build(group=CropGroup.HERB, **crop_kwargs)
    glob = module.context.global_repository
    glob.add(Household(person_count=persons))
    demand = glob.add(Demand(crop_id=crop.id, amount_per_person_per_week=amount, unit=unit, months=(6,)))
    return module, entry, crop, glob, demand


def test_self_sufficiency_covered_and_surplus_are_kept_apart():
    module, entry, crop, _, _ = _suff_world()
    _harvest(entry, _planting(entry, crop), JUNE, kg=JUNE_KG + 1.0)
    result = module.self_sufficiency_actual(2026, 6, None)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.covered_fraction == pytest.approx(1.0)
    assert result.value.surplus_kg == pytest.approx(1.0)
    assert result.value.demand_kg == pytest.approx(JUNE_KG)
    assert result.assumptions


def test_self_sufficiency_partial_and_other_months_ignored():
    module, entry, crop, _, _ = _suff_world()
    planting = _planting(entry, crop)
    _harvest(entry, planting, JUNE, kg=JUNE_KG / 2)
    _harvest(entry, planting, datetime(2026, 7, 1, tzinfo=UTC), kg=100.0)
    value = module.self_sufficiency_actual(2026, 6, None).value
    assert value.covered_fraction == pytest.approx(0.5)
    assert value.surplus_kg == 0.0
    assert module.self_sufficiency_actual(2026, 7, None).status is ResultStatus.UNKNOWN  # demand only in June


def test_self_sufficiency_no_harvest_is_zero_covered_not_unknown():
    module, _, _, _, _ = _suff_world()
    assert module.self_sufficiency_actual(2026, 6, None).value.covered_fraction == 0.0


def test_self_sufficiency_household_period_changes_the_demand():
    module, entry, crop, glob, _ = _suff_world(persons=1.0)
    household = glob.list(Household)[0]
    glob.update(Household(id=household.id, person_count=1.0, periods=(HouseholdPeriod(start=date(2026, 6, 1), end=date(2026, 6, 15), person_count=3.0),)))
    _harvest(entry, _planting(entry, crop), JUNE, kg=1.0)
    expected = (15 * 3 + 15 * 1) / 7
    assert module.self_sufficiency_actual(2026, 6, None).value.demand_kg == pytest.approx(expected)


def test_self_sufficiency_unknown_inputs():
    module, _, _, glob, demand = _suff_world()
    assert module.self_sufficiency_actual(2026, 13, None).status is ResultStatus.UNKNOWN
    glob.update(Demand(id=demand.id, crop_id=demand.crop_id, months=(6,)))  # no amount
    assert module.self_sufficiency_actual(2026, 6, None).status is ResultStatus.UNKNOWN
    module, *_ = _build()  # no household
    assert module.self_sufficiency_actual(2026, 6, None).status is ResultStatus.UNKNOWN


def test_self_sufficiency_unknown_persons():
    module, _, _, glob, _ = _suff_world()
    household = glob.list(Household)[0]
    glob.update(Household(id=household.id))
    assert module.self_sufficiency_actual(2026, 6, None).status is ResultStatus.UNKNOWN


def test_self_sufficiency_piece_demand_uses_the_piece_weight():
    module, entry, crop, _, _ = _suff_world(amount=4.0, unit=DemandUnit.PIECE, piece_weight=0.25)
    _harvest(entry, _planting(entry, crop), JUNE, pieces=4)
    value = module.self_sufficiency_actual(2026, 6, None).value
    assert value.demand_kg == pytest.approx(JUNE_KG)
    assert value.harvested_kg == pytest.approx(1.0)


def test_self_sufficiency_category_filter_and_double_demand():
    module, entry, crop, glob, _ = _suff_world()
    _harvest(entry, _planting(entry, crop), JUNE, kg=1.0)
    assert module.self_sufficiency_actual(2026, 6, "herb").status is ResultStatus.ESTIMATED
    assert module.self_sufficiency_actual(2026, 6, "fruit").status is ResultStatus.UNKNOWN
    glob.add(Demand(category="herb", amount_per_person_per_week=1.0, unit=DemandUnit.KG))
    assert module.self_sufficiency_actual(2026, 6, None).status is ResultStatus.UNKNOWN  # counted twice otherwise


def test_cost_per_kg_is_not_split_by_crop():
    """Stage FIN filled ``cost_per_kg`` (tests in ``test_stage_fin.py``); a single crop stays unknown, never an allocation."""
    module, _, _ = _build()
    assert module.cost_per_kg("x", 2026).status is ResultStatus.UNKNOWN


def test_year_is_netted_month_by_month_not_over_the_whole_year():
    module, entry, crop, glob, demand = _suff_world()
    glob.update(Demand(id=demand.id, crop_id=crop.id, amount_per_person_per_week=1.0, unit=DemandUnit.KG, months=(6, 7)))
    june = 30 / 7
    _harvest(entry, _planting(entry, crop), JUNE, kg=2 * june)  # twice the June demand, nothing in July
    value = module.self_sufficiency_actual(2026, None, None).value
    july = 31 / 7
    assert value.demand_kg == pytest.approx(june + july)
    assert value.surplus_kg == pytest.approx(june)
    assert value.covered_fraction == pytest.approx(june / (june + july))


def test_several_demand_records_of_one_crop_count_the_harvest_once():
    # fresh use and preserving in June, 1 kg each: the June harvest of half the demand covers half, not all
    module, entry, crop, glob, _ = _suff_world()
    glob.add(Demand(crop_id=crop.id, amount_per_person_per_week=1.0, unit=DemandUnit.KG, months=(6,)))
    _harvest(entry, _planting(entry, crop), JUNE, kg=JUNE_KG)
    value = module.self_sufficiency_actual(2026, 6, None).value
    assert value.demand_kg == pytest.approx(2 * JUNE_KG)
    assert value.harvested_kg == pytest.approx(JUNE_KG)
    assert value.covered_fraction == pytest.approx(0.5)


def test_split_demand_records_give_the_same_year_as_one_record():
    def year(*months_per_record):
        module, entry, crop = _build(group=CropGroup.HERB)
        glob = module.context.global_repository
        glob.add(Household(person_count=1.0))
        for months in months_per_record:
            glob.add(Demand(crop_id=crop.id, amount_per_person_per_week=1.0, unit=DemandUnit.KG, months=months))
        _harvest(entry, _planting(entry, crop), JUNE, kg=2 * JUNE_KG)
        return module.self_sufficiency_actual(2026, None, None).value

    one, two = year((6, 7)), year((6,), (7,))
    assert (two.harvested_kg, two.surplus_kg, two.demand_kg) == pytest.approx((one.harvested_kg, one.surplus_kg, one.demand_kg))


def test_harvest_month_and_year_are_local_with_a_time_zone():
    from datetime import timezone

    cest, cet = timezone(timedelta(hours=2)), timezone(timedelta(hours=1))
    module, entry, crop, glob, demand = _suff_world(expected_yield_per_plant=1.0)
    glob.update(Demand(id=demand.id, crop_id=crop.id, amount_per_person_per_week=1.0, unit=DemandUnit.KG, months=(6, 7)))
    planting = _planting(entry, crop, plants=1)
    _harvest(entry, planting, datetime(2026, 7, 1, 0, 30, tzinfo=cest).astimezone(UTC), kg=2.0)  # stored as 30 June UTC
    assert module.self_sufficiency_actual(2026, 7, None, cest).value.harvested_kg == pytest.approx(2.0)
    assert module.self_sufficiency_actual(2026, 6, None, cest).value.harvested_kg == 0.0
    assert module.self_sufficiency_actual(2026, 6, None).value.harvested_kg == pytest.approx(2.0)  # UTC without a zone
    _harvest(entry, planting, datetime(2027, 1, 1, 0, 30, tzinfo=cet).astimezone(UTC), kg=5.0)
    assert module.yield_comparison(crop.id, None, 2026, cet).value.actual_kg_per_plant == pytest.approx(2.0)
    assert module.yield_comparison(crop.id, None, 2027, cet).value.actual_kg_per_plant == pytest.approx(5.0)

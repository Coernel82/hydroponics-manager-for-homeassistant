"""Module B forecast of the self-sufficiency from expected yields (through module I)."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.crops import Crop, CropGroup, DemandUnit
from custom_components.hydroponics_manager.core.model.household import Demand, Household, SupplyTarget
from custom_components.hydroponics_manager.core.model.planting import Planting, PlantingStatus, YieldEstimate
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import ResultStatus

FIRST = datetime(2026, 6, 1, tzinfo=UTC)


def _build(**crop_kwargs):
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    crop = glob.add(Crop(name="Basil", scientific_name="Ocimum basilicum", **crop_kwargs))
    household = glob.add(Household(person_count=1.0))
    glob.add(Demand(crop_id=crop.id, amount_per_person_per_week=7.0, unit=DemandUnit.KG, months=(6,)))  # 1 kg/day in June
    module = ALL_MODULES["B"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, crop, household


def test_forecast_spreads_the_expected_yield_over_the_harvest_duration():
    module, entry, crop, household = _build(expected_yield_per_plant=1.0, harvest_duration_days=10.0)
    entry.add(Planting(crop_id=crop.id, plant_count=15, planned_first_harvest=FIRST))
    result = module.forecast_self_sufficiency(household.id, 2026)
    assert result.status is ResultStatus.ESTIMATED
    # 15 kg over 10 days; June demand 30 kg
    assert result.value.percent == pytest.approx(50.0)
    assert result.value.surplus_percent == 0.0
    assert result.assumptions


def test_forecast_surplus_is_separate_and_estimate_wins_over_plant_yield():
    module, entry, crop, household = _build(expected_yield_per_plant=1.0)
    planting = entry.add(Planting(crop_id=crop.id, plant_count=1, planned_first_harvest=FIRST))
    entry.add(YieldEstimate(planting_id=planting.id, estimated_total_yield_kg=45.0))  # one day: 45 kg vs 30 kg demand in June
    value = module.forecast_self_sufficiency(household.id, 2026).value
    assert value.percent == pytest.approx(100.0)
    assert value.surplus_percent == pytest.approx(100 * 15.0 / 30)


def test_forecast_leaves_out_unusable_plantings_and_is_unknown_without_any():
    module, entry, crop, household = _build(expected_yield_per_plant=1.0)
    entry.add(Planting(crop_id=crop.id, plant_count=5))  # no planned first harvest
    entry.add(Planting(crop_id=crop.id, plant_count=5, planned_first_harvest=FIRST, status=PlantingStatus.ENDED))
    entry.add(Planting(crop_id=crop.id, planned_first_harvest=FIRST))  # no plant count, no estimate
    assert module.forecast_self_sufficiency(household.id, 2026).status is ResultStatus.UNKNOWN
    assert module.forecast_self_sufficiency("nope", 2026).status is ResultStatus.UNKNOWN


def _target(glob, **kwargs):
    return glob.add(SupplyTarget(name="T", amount_per_week=7.0, unit=DemandUnit.KG, surplus_tolerance=0.2, **kwargs))


def test_oversupply_warns_above_amount_plus_tolerance():
    module, entry, crop, _ = _build(expected_yield_per_plant=1.0)
    glob = module.context.global_repository
    _target(glob, crop_id=crop.id, months=(6,))  # 7 kg/week x 30/7 weeks x 1.2 = 36 kg
    planting = entry.add(Planting(crop_id=crop.id, plant_count=1, planned_first_harvest=FIRST))
    entry.add(YieldEstimate(planting_id=planting.id, estimated_total_yield_kg=36.0))
    assert module.oversupply_warnings(2026).value == ()
    estimate = next(e for e in entry.list(YieldEstimate))
    estimate.estimated_total_yield_kg = 40.0
    result = module.oversupply_warnings(2026)
    assert result.status is ResultStatus.ESTIMATED
    assert len(result.value) == 1
    assert result.value[0].expected_kg == pytest.approx(40.0)
    assert result.value[0].limit_kg == pytest.approx(36.0)


def test_oversupply_matches_by_category_and_ignores_other_months():
    module, entry, crop, _ = _build(expected_yield_per_plant=1.0, group=CropGroup.HERB)  # category = crop group (D1, decision 6)
    glob = module.context.global_repository
    _target(glob, category="herb", months=(7,))  # the harvest is in June: outside the window
    entry.add(Planting(crop_id=crop.id, plant_count=100, planned_first_harvest=FIRST))
    assert module.oversupply_warnings(2026).value == ()
    _target(glob, category="herb", months=(6,))
    assert len(module.oversupply_warnings(2026).value) == 1


def test_oversupply_pieces_need_a_piece_weight_and_unchecked_targets_are_named():
    module, entry, crop, _ = _build(expected_yield_per_plant=1.0)
    glob = module.context.global_repository
    entry.add(Planting(crop_id=crop.id, plant_count=100, planned_first_harvest=FIRST))
    glob.add(SupplyTarget(name="rate", crop_id=crop.id, self_sufficiency_rate=0.5, surplus_tolerance=0.2))
    glob.add(SupplyTarget(name="pieces", crop_id=crop.id, amount_per_week=3.0, unit=DemandUnit.PIECE, surplus_tolerance=0.2))
    result = module.oversupply_warnings(2026)
    assert result.status is ResultStatus.UNKNOWN  # nothing can be checked
    crop.piece_weight = 0.01
    glob.update(crop)
    checked = module.oversupply_warnings(2026)
    assert checked.status is ResultStatus.ESTIMATED
    assert any("rate" in note for note in checked.assumptions)
    assert len(checked.value) == 1  # 100 kg against 0.03 kg/week


def test_oversupply_is_unknown_without_plantings_or_targets():
    module, entry, crop, _ = _build(expected_yield_per_plant=1.0)
    assert module.oversupply_warnings(2026).status is ResultStatus.UNKNOWN
    entry.add(Planting(crop_id=crop.id, plant_count=5, planned_first_harvest=FIRST))
    assert module.oversupply_warnings(2026).status is ResultStatus.UNKNOWN  # no target


def test_forecast_days_are_local_with_a_time_zone():
    from datetime import timezone

    cest = timezone(timedelta(hours=2))
    module, entry, crop, household = _build(expected_yield_per_plant=1.0)
    # planned for 1 June 00:30 local, stored as 31 May 22:30 UTC: a June harvest only in local time
    entry.add(Planting(crop_id=crop.id, plant_count=15, planned_first_harvest=datetime(2026, 6, 1, 0, 30, tzinfo=cest).astimezone(UTC)))
    assert module.forecast_self_sufficiency(household.id, 2026, cest).value.percent == pytest.approx(50.0)
    assert module.forecast_self_sufficiency(household.id, 2026).value.percent == 0.0  # UTC without a zone: 31 May

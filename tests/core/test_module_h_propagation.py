"""Module H (propagation and seeds): schedule from crop phases, seed lot advice, remaining seed."""

from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.common import EventOrigin
from custom_components.hydroponics_manager.core.model.crops import Crop, Phase, PhaseArrangement, PhaseKind, TimeReference
from custom_components.hydroponics_manager.core.model.planting import (
    Planting,
    PlantingEvent,
    PlantingEventKind,
    PlantingStatus,
    SeedLot,
    SeedQuantityUnit,
)
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import ResultStatus

START = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def world():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    module = ALL_MODULES["H"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, glob


def _crop(glob, phases):
    return glob.add(Crop(name="basil", scientific_name=f"Ocimum test {len(phases)}{id(phases)}", phases=tuple(phases)))


def _phase(pid, days, ref=TimeReference.SOWING, **kw):
    return Phase(id=pid, name=pid, duration_days=days, time_reference=ref, **kw)


def _planting(entry, crop, **kw):
    return entry.add(Planting(crop_id=crop.id, **kw))


def _sow(entry, planting, when, origin=EventOrigin.ACTUAL):
    entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.SOWING, time=when, origin=origin))


# plan_propagation


def test_schedule_adds_sequential_phases_up_to_transplanting(world):
    module, entry, glob = world
    crop = _crop(glob, [_phase("germ", 4), _phase("seedling", 10), _phase("grow", 30, TimeReference.TRANSPLANTING)])
    planting = _planting(entry, crop)
    result = module.plan_propagation(planting.id, START)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.phase_ids == ("germ", "seedling")
    assert result.value.phase_days == (4, 10)
    assert result.value.ready_at == START + timedelta(days=14)
    assert result.assumptions


def test_germination_phase_starts_at_germination_event(world):
    module, entry, glob = world
    crop = _crop(glob, [_phase("germ", 4), _phase("seedling", 10, TimeReference.GERMINATION), _phase("grow", 30, TimeReference.TRANSPLANTING)])
    planting = _planting(entry, crop)
    assert module.plan_propagation(planting.id, START).status is ResultStatus.UNKNOWN
    germination = START + timedelta(days=6)
    entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.GERMINATION, time=germination, origin=EventOrigin.PLANNED))
    planned = module.plan_propagation(planting.id, START)
    assert planned.value.ready_at == germination + timedelta(days=10)
    assert any("planned" in a for a in planned.assumptions)
    actual = START + timedelta(days=8)
    entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.GERMINATION, time=actual))
    assert module.plan_propagation(planting.id, START).value.ready_at == actual + timedelta(days=10)


def test_no_transplanting_phase_open_duration_or_missing_data_is_unknown(world):
    module, entry, glob = world
    no_boundary = _crop(glob, [_phase("germ", 4)])
    assert module.plan_propagation(_planting(entry, no_boundary).id, START).status is ResultStatus.UNKNOWN
    open_phase = _crop(glob, [_phase("germ", None), _phase("grow", 30, TimeReference.TRANSPLANTING)])
    assert module.plan_propagation(_planting(entry, open_phase).id, START).status is ResultStatus.UNKNOWN
    leading_none = _crop(glob, [_phase("grow", 30, TimeReference.TRANSPLANTING)])
    assert module.plan_propagation(_planting(entry, leading_none).id, START).status is ResultStatus.UNKNOWN
    assert module.plan_propagation("missing", START).status is ResultStatus.UNKNOWN
    ghost = entry.add(Planting(crop_id="missing"))
    assert module.plan_propagation(ghost.id, START).status is ResultStatus.UNKNOWN
    assert module.plan_propagation(_planting(entry, no_boundary).id, datetime(2026, 3, 1)).status is ResultStatus.UNKNOWN


def test_parallel_and_recurring_phases_are_left_out_and_named(world):
    module, entry, glob = world
    crop = _crop(
        glob,
        [
            _phase("germ", 4),
            _phase("misting", 2, arrangement=PhaseArrangement.PARALLEL),
            _phase("feed", 1, kind=PhaseKind.RECURRING),
            _phase("grow", 30, TimeReference.TRANSPLANTING),
        ],
    )
    result = module.plan_propagation(_planting(entry, crop).id, START)
    assert result.value.phase_ids == ("germ",)
    assert result.value.ready_at == START + timedelta(days=4)
    assert any("misting" in a for a in result.assumptions) and any("feed" in a for a in result.assumptions)


# advise_seed_lot


def _lot(glob, **kw):
    return glob.add(SeedLot(crop_id="c", **kw))


def test_advice_without_threshold_is_not_judged(world):
    module, _, glob = world
    lot = _lot(glob, purchased_on=date(2024, 6, 10))
    result = module.advise_seed_lot(lot.id, NOW)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.germination_test_advised is None
    assert result.value.age_years == pytest.approx(2.0, abs=0.01)


def test_advice_against_supplied_threshold_counts_from_last_test(world):
    module, _, glob = world
    old = _lot(glob, purchased_on=date(2023, 6, 10))
    assert module.advise_seed_lot(old.id, NOW, old_after_years=2).value.germination_test_advised is True
    tested = _lot(glob, purchased_on=date(2023, 6, 10), germination_test_on=date(2026, 1, 1))
    assert module.advise_seed_lot(tested.id, NOW, old_after_years=2).value.germination_test_advised is False
    fresh = _lot(glob, purchased_on=date(2026, 5, 1))
    assert module.advise_seed_lot(fresh.id, NOW, old_after_years=2).value.germination_test_advised is False


def test_advice_unknown_and_contradictory_cases(world):
    module, _, glob = world
    assert module.advise_seed_lot("missing", NOW).status is ResultStatus.UNKNOWN
    assert module.advise_seed_lot(_lot(glob).id, NOW).status is ResultStatus.UNKNOWN  # no purchase date
    lot = _lot(glob, purchased_on=date(2024, 1, 1))
    assert module.advise_seed_lot(lot.id, NOW, old_after_years=0).status is ResultStatus.UNKNOWN
    future = _lot(glob, purchased_on=date(2027, 1, 1))
    assert module.advise_seed_lot(future.id, NOW).status is ResultStatus.CONTRADICTORY


# remaining_seed


def test_remaining_seed_subtracts_sown_plants_of_matching_plantings(world):
    module, entry, glob = world
    crop = _crop(glob, [])
    lot = glob.add(SeedLot(crop_id=crop.id, variety="genovese", quantity=50, quantity_unit=SeedQuantityUnit.SEEDS, purchased_on=date(2026, 2, 1)))
    sown = _planting(entry, crop, variety="genovese", plant_count=12)
    _sow(entry, sown, START)
    second = _planting(entry, crop, variety="genovese", plant_count=8)
    _sow(entry, second, START + timedelta(days=30))
    planned_only = _planting(entry, crop, variety="genovese", plant_count=99)
    _sow(entry, planned_only, START, origin=EventOrigin.PLANNED)
    cancelled = _planting(entry, crop, variety="genovese", plant_count=99, status=PlantingStatus.CANCELLED)
    _sow(entry, cancelled, START)
    other_variety = _planting(entry, crop, variety="thai", plant_count=99)
    _sow(entry, other_variety, START)
    before_purchase = _planting(entry, crop, variety="genovese", plant_count=99)
    _sow(entry, before_purchase, datetime(2026, 1, 1, tzinfo=UTC))
    result = module.remaining_seed(lot.id)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value == 30
    assert result.assumptions


def test_remaining_seed_unknown_cases(world):
    module, entry, glob = world
    crop = _crop(glob, [])
    assert module.remaining_seed("missing").status is ResultStatus.UNKNOWN
    assert module.remaining_seed(glob.add(SeedLot(crop_id=crop.id)).id).status is ResultStatus.UNKNOWN  # no quantity
    grams = glob.add(SeedLot(crop_id="g", quantity=5, quantity_unit=SeedQuantityUnit.GRAMS))
    assert module.remaining_seed(grams.id).status is ResultStatus.UNKNOWN
    lot = glob.add(SeedLot(crop_id=crop.id, quantity=20, quantity_unit=SeedQuantityUnit.SEEDS))
    uncounted = _planting(entry, crop)  # plant_count None
    _sow(entry, uncounted, START)
    assert module.remaining_seed(lot.id).status is ResultStatus.UNKNOWN


def test_remaining_seed_ambiguous_with_second_lot_and_overuse_contradictory(world):
    module, entry, glob = world
    crop = _crop(glob, [])
    lot = glob.add(SeedLot(crop_id=crop.id, quantity=10, quantity_unit=SeedQuantityUnit.SEEDS))
    planting = _planting(entry, crop, plant_count=15)
    _sow(entry, planting, START)
    assert module.remaining_seed(lot.id).status is ResultStatus.CONTRADICTORY
    twin = glob.add(SeedLot(crop_id=crop.id, quantity=10, quantity_unit=SeedQuantityUnit.SEEDS))
    assert module.remaining_seed(lot.id).status is ResultStatus.UNKNOWN
    glob.archive(SeedLot, twin.id)
    assert module.remaining_seed(lot.id).status is ResultStatus.CONTRADICTORY

"""Stage P2: planned dates, effective status and activation, yield estimate, supply breakdown and gaps, rotation,
oversupply proposals with the new planting, circuit events and probe calibration (pure core)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.automation import Measured, derive
from custom_components.hydroponics_manager.core.circuit_events import calibrate, new_circuit_event
from custom_components.hydroponics_manager.core.crop_values import effective_crop
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.automation import AutomationKind
from custom_components.hydroponics_manager.core.model.circuit import (
    Circuit,
    CircuitEventKind,
    Fertilizer,
    MeasuredQuantity,
    SensorAssignment,
)
from custom_components.hydroponics_manager.core.model.common import EventOrigin, Layout, OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType, Spot
from custom_components.hydroponics_manager.core.model.crops import Crop, DemandUnit, Phase, TimeReference
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.household import Demand, Household, SupplyTarget
from custom_components.hydroponics_manager.core.model.planting import (
    Harvest,
    Occupancy,
    Planting,
    PlantingEvent,
    PlantingEventKind,
    PlantingStatus,
    YieldEstimate,
)
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.modules.d_nutrient_tank import CALIBRATION_INTERVAL_DEFAULT_DAYS
from custom_components.hydroponics_manager.core.errors import OccupancyOverlap
from custom_components.hydroponics_manager.core.planting_plan import (
    AUTO_START_NOTE,
    awaiting_confirmation,
    cancel_refused,
    confirm_start,
    derive_planned_dates,
    effective_status,
    estimate_total_yield,
    first_start,
    parse_start_kind,
    propagation_days,
    revert_auto_started,
    start_kind,
)
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.slotgen import generate_slots
from custom_components.hydroponics_manager.core.status import ResultStatus

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


def _phased(**kw):
    """A crop with 10 days of propagation (from sowing) and 30 days from transplanting to the first harvest."""
    phases = (
        Phase(id="c#propagation", name="Propagation", duration_days=10, time_reference=TimeReference.SOWING),
        Phase(id="c#to_harvest", name="Growing to first harvest", duration_days=30, time_reference=TimeReference.TRANSPLANTING),
    )
    return Crop(id="c", scientific_name="Lactuca sativa", phases=phases, **kw)


def _eff(crop):
    glob = Repository(GLOBAL_KINDS)
    glob.add(crop)
    return effective_crop(glob, crop)


def test_planned_dates_from_a_sowing():
    dates, notes = derive_planned_dates(_eff(_phased(harvest_begin_day=45, total_growth_days=60)), T0, PlantingEventKind.SOWING)
    assert dates.sowing == T0
    assert dates.transplanting == T0 + timedelta(days=10)
    assert dates.first_harvest == T0 + timedelta(days=45)  # harvest begin wins over the phases
    assert dates.end == T0 + timedelta(days=60)
    assert any("harvest begin" in n for n in notes)


def test_planned_dates_from_a_transplanting_and_missing_data():
    dates, _ = derive_planned_dates(_eff(_phased(harvest_duration_days=14)), T0, PlantingEventKind.TRANSPLANTING)
    assert dates.sowing is None  # it happened elsewhere: never a task of this slot
    assert dates.transplanting == T0
    assert dates.first_harvest == T0 + timedelta(days=30)
    assert dates.end == T0 + timedelta(days=44)  # first harvest + harvest duration
    bare, notes = derive_planned_dates(_eff(Crop(id="b", scientific_name="Mentha")), T0, PlantingEventKind.SOWING)
    assert (bare.transplanting, bare.first_harvest, bare.end) == (None, None, None)  # unknown, never guessed
    assert any("left unknown" in n for n in notes)
    none, notes = derive_planned_dates(_eff(_phased()), T0, None)
    assert none.as_fields() == dict.fromkeys(none.as_fields())
    assert propagation_days(Crop(id="x", scientific_name="X")) is None


def test_own_phases_counted_from_transplanting_give_no_first_harvest():
    """Only the registry phase "to first harvest" says that it ends at the first harvest."""
    own = Crop(
        id="o", scientific_name="O",
        phases=(Phase(name="Seedling", duration_days=7), Phase(name="Grow", duration_days=20, time_reference=TimeReference.TRANSPLANTING)),
    )  # fmt: skip
    dates, _ = derive_planned_dates(_eff(own), T0, PlantingEventKind.TRANSPLANTING)
    assert dates.first_harvest is None
    dates, _ = derive_planned_dates(_eff(own), T0, PlantingEventKind.SOWING)
    assert dates.transplanting == T0 + timedelta(days=7)


def test_planned_dates_of_a_direct_sowing_have_no_transplanting():
    dates, notes = derive_planned_dates(
        _eff(_phased(total_growth_days=60)), T0, PlantingEventKind.SOWING, direct_sowing=True
    )
    assert dates.sowing == T0 and dates.transplanting is None
    assert dates.first_harvest == T0 + timedelta(days=40)  # propagation + growing to the first harvest still pass
    assert dates.end == T0 + timedelta(days=60)
    assert any("direct sowing" in n for n in notes)
    assert parse_start_kind("direct_sowing") == (PlantingEventKind.SOWING, True)
    assert parse_start_kind("transplanting") == (PlantingEventKind.TRANSPLANTING, False)
    assert start_kind(Planting(start_event=PlantingEventKind.SOWING, direct_sowing=True)) == "direct_sowing"
    assert start_kind(Planting(start_event=PlantingEventKind.SOWING)) == "sowing"


def _planned(repo, start, slot="s", **kw):
    planting = repo.add(Planting(crop_id="c", status=PlantingStatus.PLANNED, **kw))
    repo.add_occupancy(Occupancy(slot_id=slot, planting_id=planting.id, start=start))
    return planting


def test_a_passed_planned_start_waits_for_confirmation_and_nothing_flips_it():
    """Owner decision: no automatic flip; the start counts only when confirmed."""
    repo = Repository(ENTRY_KINDS)
    planting = _planned(repo, T0, start_event=PlantingEventKind.SOWING)
    start = first_start(repo, planting.id)
    assert not awaiting_confirmation(planting, start, T0 - timedelta(hours=1))
    assert awaiting_confirmation(planting, start, T0 + timedelta(hours=1))
    assert effective_status(planting, start, T0 + timedelta(days=5)) is PlantingStatus.PLANNED
    assert repo.list(PlantingEvent) == []


def test_confirm_start_with_the_planned_date_and_back_dated():
    """Planned for 1 May, confirmed on 5 May with the default date: started on 1 May."""
    may1, may5 = datetime(2027, 5, 1, 8, tzinfo=UTC), datetime(2027, 5, 5, 18, tzinfo=UTC)
    repo = Repository(ENTRY_KINDS)
    planting = _planned(
        repo, may1, start_event=PlantingEventKind.SOWING, planned_sowing=may1,
        planned_transplanting=may1 + timedelta(days=10), planned_first_harvest=may1 + timedelta(days=45),
    )  # fmt: skip
    done = confirm_start(repo, planting.id, may5)
    assert done.start == may1 and done.shift_days == 0 and done.shifted == ()
    stored = repo.get(Planting, planting.id)
    assert stored.status is PlantingStatus.ACTIVE
    events = repo.list(PlantingEvent)
    assert [(e.kind, e.time, e.origin, e.note) for e in events] == [(PlantingEventKind.SOWING, may1, EventOrigin.ACTUAL, "")]
    with pytest.raises(ValidationFailed) as err:  # only a planned planting is confirmed
        confirm_start(repo, planting.id, may5)
    assert err.value.translation_key == "planting_not_planned"

    later = _planned(
        repo, may1, slot="s2", start_event=PlantingEventKind.TRANSPLANTING, planned_transplanting=may1,
        planned_first_harvest=may1 + timedelta(days=30), planned_end=may1 + timedelta(days=60),
    )  # fmt: skip
    may3 = datetime(2027, 5, 3, 8, tzinfo=UTC)
    moved = confirm_start(repo, later.id, may5, at=may3)
    assert moved.start == may3 and moved.shift_days == 2
    assert set(moved.shifted) == {"planned_first_harvest", "planned_end"}
    again = repo.get(Planting, later.id)
    assert again.planned_transplanting == may1  # the planned start step stays as planned
    assert again.planned_first_harvest == may1 + timedelta(days=32)
    assert first_start(repo, later.id) == may3  # the slot is booked from the real start


def test_confirm_start_refuses_the_future_an_overlap_and_a_legacy_planting_without_start():
    repo = Repository(ENTRY_KINDS)
    earlier = repo.add(Planting(crop_id="c", status=PlantingStatus.ENDED))
    repo.add_occupancy(Occupancy(slot_id="s", planting_id=earlier.id, start=T0 - timedelta(days=20), end=T0))
    planting = _planned(repo, T0, start_event=PlantingEventKind.SOWING)
    for at, key in ((T0 + timedelta(days=2), "event_in_future"),):
        with pytest.raises(ValidationFailed) as err:
            confirm_start(repo, planting.id, T0 + timedelta(days=1), at=at)
        assert err.value.translation_key == key
    with pytest.raises(OccupancyOverlap):  # started earlier than planned, but the slot was still taken then
        confirm_start(repo, planting.id, T0 + timedelta(days=1), at=T0 - timedelta(days=1))
    assert repo.get(Planting, planting.id).status is PlantingStatus.PLANNED and repo.list(PlantingEvent) == []
    legacy = _planned(repo, T0, slot="s3")
    with pytest.raises(ValidationFailed) as err:
        confirm_start(repo, legacy.id, T0 + timedelta(days=1))
    assert err.value.translation_key == "start_event_required"
    confirm_start(repo, legacy.id, T0 + timedelta(days=1), start_event=PlantingEventKind.TRANSPLANTING)
    assert repo.get(Planting, legacy.id).start_event is PlantingEventKind.TRANSPLANTING


def test_migration_reverts_plantings_flipped_by_0_1_34_and_keeps_those_with_history():
    repo = Repository(ENTRY_KINDS)
    flipped = repo.add(Planting(crop_id="c", status=PlantingStatus.ACTIVE, start_event=PlantingEventKind.SOWING))
    repo.add_occupancy(Occupancy(slot_id="s", planting_id=flipped.id, start=T0))
    auto = repo.add(PlantingEvent(planting_id=flipped.id, kind=PlantingEventKind.SOWING, time=T0, note=AUTO_START_NOTE))
    harvested = repo.add(Planting(crop_id="c", status=PlantingStatus.ACTIVE, start_event=PlantingEventKind.SOWING))
    repo.add_occupancy(Occupancy(slot_id="s2", planting_id=harvested.id, start=T0))
    repo.add(PlantingEvent(planting_id=harvested.id, kind=PlantingEventKind.SOWING, time=T0, note=AUTO_START_NOTE))
    repo.add(Harvest(planting_id=harvested.id, time=T0 + timedelta(days=30), weight_kg=0.2))
    grown = repo.add(Planting(crop_id="c", status=PlantingStatus.ACTIVE, start_event=PlantingEventKind.SOWING))
    repo.add_occupancy(Occupancy(slot_id="s3", planting_id=grown.id, start=T0))
    repo.add(PlantingEvent(planting_id=grown.id, kind=PlantingEventKind.SOWING, time=T0, note=AUTO_START_NOTE))
    repo.add(PlantingEvent(planting_id=grown.id, kind=PlantingEventKind.PHASE_CHANGE, time=T0 + timedelta(days=9), phase_id="to_harvest"))
    entered = repo.add(Planting(crop_id="c", status=PlantingStatus.ACTIVE, start_event=PlantingEventKind.SOWING))
    repo.add_occupancy(Occupancy(slot_id="s4", planting_id=entered.id, start=T0))
    repo.add(PlantingEvent(planting_id=entered.id, kind=PlantingEventKind.SOWING, time=T0))  # entered by the user
    assert revert_auto_started(repo) == [flipped.id]
    assert repo.get(Planting, flipped.id).status is PlantingStatus.PLANNED
    assert repo.get(PlantingEvent, auto.id).archived  # archived, never deleted
    assert {p.id for p in repo.list(Planting) if p.status is PlantingStatus.ACTIVE} == {harvested.id, grown.id, entered.id}
    assert revert_auto_started(repo) == []  # idempotent
    assert awaiting_confirmation(repo.get(Planting, flipped.id), first_start(repo, flipped.id), T0 + timedelta(days=1))


def test_cancel_is_refused_only_with_history():
    """Decision 13: a started planting without harvest and without events besides its start can be cancelled."""
    repo = Repository(ENTRY_KINDS)
    started = repo.add(Planting(crop_id="c", status=PlantingStatus.ACTIVE, start_event=PlantingEventKind.SOWING))
    repo.add(PlantingEvent(planting_id=started.id, kind=PlantingEventKind.SOWING, time=T0))
    assert not cancel_refused(repo, started)
    repo.add(PlantingEvent(planting_id=started.id, kind=PlantingEventKind.PHASE_CHANGE, time=T0 + timedelta(days=3), phase_id="x"))
    assert cancel_refused(repo, started)
    harvested = repo.add(Planting(crop_id="c", status=PlantingStatus.ACTIVE, start_event=PlantingEventKind.SOWING))
    repo.add(Harvest(planting_id=harvested.id, time=T0, weight_kg=0.1))
    assert cancel_refused(repo, harvested)
    legacy = repo.add(Planting(crop_id="c", status=PlantingStatus.ACTIVE))
    assert not cancel_refused(repo, legacy)
    repo.add(PlantingEvent(planting_id=legacy.id, kind=PlantingEventKind.TRANSPLANTING, time=T0))
    assert cancel_refused(repo, legacy)  # without a stated start every event is another event
    assert cancel_refused(repo, repo.add(Planting(crop_id="c", status=PlantingStatus.ENDED)))
    planned = repo.add(Planting(crop_id="c", status=PlantingStatus.PLANNED, start_event=PlantingEventKind.SOWING))
    repo.add(PlantingEvent(planting_id=planned.id, kind=PlantingEventKind.SOWING, time=T0, origin=EventOrigin.PLANNED))
    assert not cancel_refused(repo, planned)  # a planned event is a plan, not history


def test_yield_estimate_needs_yield_and_plant_count():
    eff = _eff(_phased(expected_yield_per_plant=0.2))
    assert estimate_total_yield(eff, Planting(plant_count=5))[0] == pytest.approx(1.0)
    assert estimate_total_yield(eff, Planting())[0] is None  # never one plant by default
    assert estimate_total_yield(_eff(_phased()), Planting(plant_count=5))[0] is None


# ---- module B / I -----------------------------------------------------------------------------------


@pytest.fixture
def world():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    house = entry.add(Greenhouse(name="GH"))
    bucket = glob.add(ContainerType(name="Bucket", layout=Layout.SINGLE, orientation_model=OrientationModel.NONE))
    slots = []
    for i in range(3):
        spot = entry.add(Spot(name=f"B{i}", container_type_id=bucket.id, greenhouse_id=house.id))
        slot = generate_slots(bucket, spot, 0.0)[0]
        entry.add(slot)
        slots.append(slot)
    crop = glob.add(_phased(expected_yield_per_plant=0.5, harvest_begin_day=40, harvest_duration_days=7, total_growth_days=50))
    glob.add(Household(name="H", person_count=2))
    module = ALL_MODULES["B"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, glob, house, slots, crop


def _plant(entry, slot, start, crop_id="c", count=4, first=None, end=None, planned_end=None):
    planting = entry.add(Planting(crop_id=crop_id, plant_count=count, status=PlantingStatus.ACTIVE, planned_first_harvest=first, planned_end=planned_end))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=start, end=end))
    return planting


def test_calendar_shows_the_planned_end_as_free_from(world):
    module, entry, _, house, slots, _ = world
    planting = _plant(entry, slots[0], T0, first=T0 + timedelta(days=40), planned_end=T0 + timedelta(days=50))
    result = module.year_calendar(house.id, 2026)
    entry_ = result.value[0]
    assert entry_.free_from == date(2026, 4, 20) and entry_.free_from_planned
    assert entry_.ripe_from == date(2026, 4, 10)
    assert result.status is ResultStatus.ESTIMATED
    occ = next(o for o in entry.list(Occupancy) if o.planting_id == planting.id)
    entry.update(Occupancy(id=occ.id, slot_id=occ.slot_id, planting_id=planting.id, start=T0, end=T0 + timedelta(days=45)))
    recorded = module.year_calendar(house.id, 2026).value[0]
    assert recorded.free_from == date(2026, 4, 15) and not recorded.free_from_planned  # a recorded end wins


def test_breakdown_rows_sum_to_the_balance_and_gaps_get_sowing_dates(world):
    module, entry, glob, _, slots, crop = world
    glob.add(Demand(name="d", crop_id=crop.id, amount_per_person_per_week=0.5, unit=DemandUnit.KG, months=(4, 5)))
    _plant(entry, slots[0], T0, first=datetime(2026, 4, 10, tzinfo=UTC))  # 2 kg spread over 7 days in April
    forecast = module.supply_breakdown(2026, "forecast")
    assert forecast.status is ResultStatus.ESTIMATED
    total = module.forecast_self_sufficiency(glob.list(Household)[0].id, 2026).value
    rows = forecast.value.rows
    covered = sum(r.covered_kg for r in rows)
    demand = sum(r.demand_kg for r in rows)
    assert covered / demand * 100 == pytest.approx(total.percent)
    months = {t.key: t for t in forecast.value.by_month}
    assert set(months) == {"04", "05"}
    assert months["05"].harvested_kg == 0 and months["05"].gap_kg == pytest.approx(months["05"].demand_kg)
    gaps = module.supply_gaps(2026, date(2026, 1, 1))
    may = next(g for g in gaps.value if g.month == 5)
    assert may.proposal.sow_date == date(2026, 5, 1) - timedelta(days=40)  # backward planning: harvest begin 40 days
    assert not may.proposal.past
    assert module.supply_gaps(2026, date(2026, 4, 1)).value[-1].proposal.past
    actual = module.supply_breakdown(2026, "actual")
    assert actual.value.by_target[0].harvested_kg == 0


def test_actual_breakdown_lists_estimates_apart(world):
    module, entry, glob, _, slots, crop = world
    glob.add(Demand(name="d", crop_id=crop.id, amount_per_person_per_week=0.5, unit=DemandUnit.KG))
    planting = _plant(entry, slots[0], T0)
    entry.add(Harvest(planting_id=planting.id, time=datetime(2026, 4, 12, tzinfo=UTC)))  # no amount
    entry.add(Harvest(planting_id=planting.id, time=datetime(2026, 4, 20, tzinfo=UTC), weight_kg=0.3))
    entry.add(YieldEstimate(planting_id=planting.id, estimated_total_yield_kg=2.0))
    value = module.supply_breakdown(2026, "actual").value
    assert sum(t.harvested_kg for t in value.by_month) == pytest.approx(0.3)  # the estimate is never counted
    assert [(e.month, e.estimated_kg) for e in value.estimates] == [(4, 2.0)]


def test_oversupply_counts_the_new_planting_and_proposes_fewer_plants_and_staggering(world):
    module, entry, glob, _, slots, crop = world
    target = glob.add(SupplyTarget(name="t", crop_id=crop.id, amount_per_week=0.5, unit=DemandUnit.KG, surplus_tolerance=0.0, months=(4,)))
    plain = module.check_planting(crop.id, slots[1].id, T0).value.warnings
    assert "oversupply_not_checked" in plain  # nothing stored and the new planting not countable: not checked
    _plant(entry, slots[0], T0, count=1, first=datetime(2026, 4, 1, tzinfo=UTC))  # 0.5 kg in April, within the limit
    plain = module.check_planting(crop.id, slots[1].id, T0).value.warnings
    assert "oversupply_new_planting_not_counted" in plain and f"oversupply:{target.id}" not in plain
    check = module.check_planting(crop.id, slots[1].id, T0, plant_count=10, start_event=PlantingEventKind.SOWING)
    warnings = check.value.warnings
    # 10 plants x 0.5 kg = 5 kg from 10 April over 7 days; April limit = 0.5 kg x 30/7 weeks = 2.14 kg, of which the
    # stored planting takes 0.5 kg: 3 more plants (1.5 kg) stay within the limit, 4 would not
    assert f"oversupply:{target.id}" in warnings
    assert f"oversupply_fewer_plants:{target.id}:3" in warnings
    assert any(w.startswith(f"oversupply_stagger:{target.id}:") and w.endswith(":7") for w in warnings)
    assert check.value.planting_allowed  # proposals never block
    moved = module.check_planting(crop.id, slots[1].id, T0, ignore_planting_id="x")
    assert "oversupply_new_planting_not_counted" not in moved.value.warnings  # a moved planting is counted already


def test_rotation_proposes_demanded_crops_for_freeing_slots(world):
    module, entry, glob, house, slots, crop = world
    other = glob.add(Crop(id="other", scientific_name="Other"))
    glob.add(Demand(name="d", crop_id=crop.id, amount_per_person_per_week=0.5, unit=DemandUnit.KG))
    now = datetime(2026, 4, 1, tzinfo=UTC)
    _plant(entry, slots[0], T0, planned_end=now + timedelta(days=10))  # becomes free by plan
    _plant(entry, slots[1], T0)  # stays occupied (no end)
    _plant(entry, slots[2], T0, crop_id=other.id, end=now + timedelta(days=60))  # beyond the horizon
    result = module.rotation_proposals(house.id, now)
    assert [s.slot_id for s in result.value] == [slots[0].id]
    free = result.value[0]
    assert free.planned and free.free_from == date(2026, 4, 11)
    assert [c.crop_id for c in free.candidates] == [crop.id]  # only the demanded crop
    assert free.candidates[0].gap_kg is not None and free.candidates[0].gap_kg > 0
    assert module.rotation_proposals("nope", now).status is ResultStatus.UNKNOWN


# ---- circuit events, probe calibration ---------------------------------------------------------------


def test_circuit_events_are_validated():
    now = T0
    event = new_circuit_event(CircuitEventKind.DOSING, "c1", now, now, fertilizer_ml={"f": 10.0, "g": 0.0})
    assert event.fertilizer_ml == {"f": 10.0}
    for kwargs, key in (
        ({"kind": CircuitEventKind.DOSING}, "dosing_needs_fertilizer"),
        ({"kind": CircuitEventKind.REFILL}, "refill_needs_water"),
        ({"kind": CircuitEventKind.TANK_CHANGE, "time": now + timedelta(minutes=1)}, "event_in_future"),
        ({"kind": CircuitEventKind.CALIBRATION}, "kind_not_allowed"),
    ):
        with pytest.raises(ValidationFailed) as err:
            new_circuit_event(kwargs["kind"], "c1", kwargs.get("time", now), now)
        assert err.value.translation_key == key


def test_dosing_deducts_the_stock_and_tank_change_feeds_the_advice():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    fert = glob.add(Fertilizer(name="A", stock_ml=500))
    circuit = entry.add(Circuit(name="Main", volume_l=100, tank_change_topup_ratio=0.5))
    module = ALL_MODULES["D"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    assert module.advise_tank_change(circuit.id, T0).status is ResultStatus.UNKNOWN
    entry.add(new_circuit_event(CircuitEventKind.TANK_CHANGE, circuit.id, T0, T0, water_l=100, fertilizer_ml={fert.id: 50}))
    entry.add(new_circuit_event(CircuitEventKind.DOSING, circuit.id, T0 + timedelta(days=1), T0 + timedelta(days=1), fertilizer_ml={fert.id: 20}))
    entry.add(new_circuit_event(CircuitEventKind.REFILL, circuit.id, T0 + timedelta(days=2), T0 + timedelta(days=2), water_l=60))
    assert module.fertilizer_stock(fert.id).value.remaining_ml == 430
    advice = module.advise_tank_change(circuit.id, T0 + timedelta(days=3)).value
    assert advice.advice == "due" and "topup_ratio" in advice.reasons


def test_probe_calibration_states_and_the_reminder():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    house = entry.add(Greenhouse(name="GH"))
    ph = entry.add(SensorAssignment(name="pH", quantity=MeasuredQuantity.PH, entity_id="sensor.ph", scope_kind="circuit", scope_id="c1"))
    entry.add(SensorAssignment(name="EC", quantity=MeasuredQuantity.EC, entity_id="sensor.ec"))
    entry.add(SensorAssignment(name="T", quantity=MeasuredQuantity.AIR_TEMPERATURE, entity_id="sensor.t"))
    module = ALL_MODULES["D"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    states = {r.entity_id: r.state for r in module.probe_calibration(T0).value}
    assert states == {"sensor.ph": "never", "sensor.ec": "never"}  # never "ok" without a calibration
    updated, event = calibrate(ph, T0 - timedelta(days=28), T0)
    entry.update(updated)
    assert event is not None and event.circuit_id == "c1" and event.kind is CircuitEventKind.CALIBRATION
    row = next(r for r in module.probe_calibration(T0).value if r.entity_id == "sensor.ph")
    assert (row.state, row.provenance, row.interval_days) == ("due", "developer default", CALIBRATION_INTERVAL_DEFAULT_DAYS)
    older, _ = calibrate(updated, T0 - timedelta(days=60), T0, interval_days=10)
    assert older.calibrated_at == updated.calibrated_at and older.calibration_interval_days == 10  # the newer date stays
    entry.update(older)
    assert next(r for r in module.probe_calibration(T0).value if r.entity_id == "sensor.ph").state == "overdue"
    with pytest.raises(ValidationFailed):
        calibrate(entry.list(SensorAssignment)[2], T0, T0)
    derived = derive(entry, glob, house.id, T0, UTC, Measured(), "ABCDEFGIJKL")
    probes = [o for o in derived.occurrences if o.kind == AutomationKind.PROBE_CALIBRATION]
    assert [o.data["sensor"] for o in probes] == ["pH"]
    assert probes[0].due == T0 - timedelta(days=18)

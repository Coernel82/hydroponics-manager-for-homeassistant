"""Stage RP: the period report (``core/reports.py``): monthly and annual reports of one greenhouse entry, section by section."""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from custom_components.hydroponics_manager.core.demo import build_demo_world, builtin_global
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.automation import (
    AutomationKind,
    AutomationSettings,
    DeliveryLog,
    DeliveryMarker,
)
from custom_components.hydroponics_manager.core.model.circuit import Circuit, CircuitEvent, CircuitEventKind, Fertilizer
from custom_components.hydroponics_manager.core.model.common import EventOrigin
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import Crop, CropVariety, DemandUnit
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.household import Demand, Household
from custom_components.hydroponics_manager.core.model.planting import (
    Harvest,
    Occupancy,
    Planting,
    PlantingEvent,
    PlantingEventKind,
    PlantingStatus,
)
from custom_components.hydroponics_manager.core.model.reminder import Reminder, ReminderTrigger
from custom_components.hydroponics_manager.core.modules import ModuleContext
from custom_components.hydroponics_manager.core.presets.loader import load_presets
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.reports import SECTIONS, period_report, report_period
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.serde import to_dict
from custom_components.hydroponics_manager.core.status import ResultStatus
from custom_components.hydroponics_manager.core.texts import keyed

ZONE = timezone(timedelta(hours=1))
NOW = datetime(2026, 11, 5, 9, 0, tzinfo=UTC)


def _at(day: date, hour: int = 10) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=ZONE)


class World:
    """A small greenhouse: one crop with two varieties, plantings, harvests, a circuit and a household demand."""

    def __init__(self) -> None:
        self.entry, self.glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
        self.greenhouse = self.entry.add(Greenhouse(name="GH"))
        self.crop = self.glob.add(Crop(name="Lettuce", scientific_name="Lactuca sativa", piece_weight=0.25, expected_yield_per_plant=0.5))
        self.rex = self.glob.add(CropVariety(name="Rex", crop_id=self.crop.id))
        self.red = self.glob.add(CropVariety(name="Red", crop_id=self.crop.id))
        spot = self.entry.add(Spot(name="Tower", greenhouse_id=self.greenhouse.id))
        self.slots = [self.entry.add(Slot(spot_id=spot.id, x=float(i), y=0.0, z=0.0)) for i in range(4)]

    def context(self) -> ModuleContext:
        return ModuleContext(repository=self.entry, interfaces=Interfaces(), global_repository=self.glob)

    def planting(self, variety, slot: int, sown: date, plants: int | None = 2, end: date | None = None) -> Planting:
        status = PlantingStatus.ENDED if end is not None else PlantingStatus.ACTIVE
        planting = Planting(
            name=f"P{slot}", crop_id=self.crop.id, variety=variety.id if variety else None, plant_count=plants, status=status,
            start_event=PlantingEventKind.SOWING,
        )  # fmt: skip
        self.entry.add_occupancy(Occupancy(slot_id=self.slots[slot].id, planting_id=planting.id, start=_at(sown), end=_at(end) if end else None))
        self.entry.add(planting)
        self.entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.SOWING, time=_at(sown), origin=EventOrigin.ACTUAL))
        if end is not None:
            self.entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.END, time=_at(end), origin=EventOrigin.ACTUAL))
        return planting

    def harvest(self, planting: Planting, when: datetime, kg: float | None = None, pieces: int | None = None) -> None:
        self.entry.add(Harvest(planting_id=planting.id, time=when, weight_kg=kg, piece_count=pieces))

    def report(self, year: int, month: int | None = None):
        return period_report(self.context(), self.greenhouse.id, year, month, ZONE, NOW)


def test_the_period_is_a_local_calendar_month_or_year():
    period, start, end = report_period(2026, 2, ZONE, NOW)
    assert (period.first_day, period.last_day, period.complete) == (date(2026, 2, 1), date(2026, 2, 28), True)
    assert start == datetime(2026, 1, 31, 23, 0, tzinfo=UTC) and end == datetime(2026, 2, 28, 23, 0, tzinfo=UTC)
    period, _, _ = report_period(2026, None, ZONE, NOW)
    assert (period.first_day, period.last_day, period.complete) == (date(2026, 1, 1), date(2026, 12, 31), False)
    with pytest.raises(ValueError):
        report_period(2026, 13, ZONE, NOW)


def test_harvests_per_crop_and_variety_with_weighed_kg_and_pieces_apart():
    w = World()
    a = w.planting(w.rex, 0, date(2026, 1, 5))
    b = w.planting(w.red, 1, date(2026, 1, 5))
    w.harvest(a, _at(date(2026, 3, 2)), kg=0.4)
    w.harvest(a, _at(date(2026, 3, 9)), pieces=2)
    w.harvest(b, _at(date(2026, 3, 9)), kg=0.3)
    w.harvest(b, datetime(2026, 2, 28, 23, 30, tzinfo=UTC), kg=9.0)  # 1 March 00:30 local: March
    w.harvest(b, datetime(2026, 2, 28, 22, 30, tzinfo=UTC), kg=50.0)  # 28 February 23:30 local: not March
    section = w.report(2026, 3).sections["harvests"]
    assert section.status is ResultStatus.ESTIMATED  # pieces were converted with the piece weight
    rows = {r.variety_id: r for r in section.value.rows}
    assert (rows[w.rex.id].harvest_count, rows[w.rex.id].weighed_kg, rows[w.rex.id].pieces) == (2, 0.4, 2)
    assert rows[w.rex.id].total_kg == pytest.approx(0.9)
    assert rows[w.red.id].weighed_kg == pytest.approx(9.3)
    assert section.value.harvest_count == 4 and section.value.total_kg == pytest.approx(10.2)
    assert any(a.key == "reports.pieces_converted" for a in section.assumptions)


def test_a_month_without_harvests_is_valid_and_empty():
    w = World()
    w.planting(w.rex, 0, date(2026, 1, 5))
    section = w.report(2026, 4).sections["harvests"]
    assert section.status is ResultStatus.VALID and section.value.rows == () and section.value.total_kg == 0


def test_self_sufficiency_needs_a_household_and_keeps_the_surplus_apart():
    w = World()
    p = w.planting(w.rex, 0, date(2026, 1, 5))
    w.harvest(p, _at(date(2026, 3, 2)), kg=5.0)
    assert w.report(2026, 3).sections["self_sufficiency"].status is ResultStatus.UNKNOWN  # no household
    w.glob.add(Household(name="H", person_count=2))
    w.glob.add(Demand(crop_id=w.crop.id, amount_per_person_per_week=0.35, unit=DemandUnit.KG))
    section = w.report(2026, 3).sections["self_sufficiency"]
    assert section.status is ResultStatus.ESTIMATED
    value = section.value
    assert value.demand_kg == pytest.approx(2 / 7 * 0.35 * 31)
    assert value.covered_percent == pytest.approx(100.0)  # never above 100 %
    assert value.surplus_kg == pytest.approx(5.0 - value.demand_kg)
    assert [(r.target_kind, r.target_id) for r in value.rows] == [("crop", w.crop.id)]
    assert any(a.key == "reports.self_sufficiency_household" for a in section.assumptions)
    year = w.report(2026).sections["self_sufficiency"].value
    assert year.harvested_kg == pytest.approx(5.0) and year.rows[0].percent is not None


def test_plantings_started_ended_and_active_at_the_end_with_the_yield_of_the_year():
    w = World()
    old = w.planting(w.rex, 0, date(2026, 2, 10), end=date(2026, 3, 20))
    new = w.planting(w.red, 1, date(2026, 3, 5))
    w.planting(w.red, 2, date(2026, 4, 2))  # starts after March
    w.harvest(old, _at(date(2026, 3, 15)), kg=1.0)
    section = w.report(2026, 3).sections["plantings"]
    value = section.value
    assert [r.planting_id for r in value.started] == [new.id]
    assert [r.planting_id for r in value.ended] == [old.id]
    assert [r.planting_id for r in value.active_at_end] == [new.id]
    assert [(y.variety_id, y.actual_kg_per_plant, y.status) for y in value.yields] == [(w.rex.id, 0.5, "valid")]
    assert any(a.key == "reports.yield_whole_year" for a in section.assumptions)


def test_nutrient_events_and_fertilizer_used_per_circuit():
    w = World()
    assert w.report(2026, 3).sections["nutrient"].status is ResultStatus.UNKNOWN  # no circuit
    circuit = w.entry.add(Circuit(name="Main", greenhouse_id=w.greenhouse.id))
    fert = w.glob.add(Fertilizer(name="Grow A"))
    for kind, day, water, ml in (
        (CircuitEventKind.TANK_CHANGE, 3, 60.0, {fert.id: 120.0}),
        (CircuitEventKind.REFILL, 10, 15.0, {}),
        (CircuitEventKind.DOSING, 11, None, {fert.id: 30.0}),
        (CircuitEventKind.DOSING, 40, None, {fert.id: 999.0}),  # April
    ):
        w.entry.add(CircuitEvent(circuit_id=circuit.id, kind=kind, time=_at(date(2026, 3, 1) + timedelta(days=day - 1)), water_l=water, fertilizer_ml=ml))
    section = w.report(2026, 3).sections["nutrient"]
    assert section.status is ResultStatus.VALID
    (row,) = section.value.circuits
    assert (row.tank_changes, row.refills, row.dosings, row.water_l) == (1, 1, 1, 75.0)
    assert [(f.name, f.ml) for f in section.value.fertilizers] == [("Grow A", 150.0)]
    assert section.value.event_count == 3


def test_reminders_are_a_lower_bound_and_alarms_need_the_delivery():
    w = World()
    w.entry.add(Reminder(name="Clean filter", trigger=ReminderTrigger(interval_days=7), last_done=_at(date(2026, 3, 4))))
    w.entry.add(Reminder(name="Check pump", trigger=ReminderTrigger(interval_days=7), last_done=_at(date(2026, 4, 4))))
    report = w.report(2026, 3)
    reminders = report.sections["reminders"]
    assert reminders.status is ResultStatus.ESTIMATED and [d.name for d in reminders.value.done] == ["Clean filter"]
    assert reminders.assumptions[0].key == "reports.reminders_last_done_only"
    assert report.sections["alarms"].status is ResultStatus.UNKNOWN  # delivery off: nothing is recorded
    assert report.sections["alarms"].causes[0].key == "reports.alarms_delivery_off"
    w.entry.add(AutomationSettings(enabled=True))
    w.entry.add(DeliveryLog(markers={
        "watchdog:c:s": DeliveryMarker(kind=AutomationKind.IRRIGATION_WATCHDOG, sent_at=_at(date(2026, 3, 8)), level=1),
        "reminder:r:x": DeliveryMarker(kind=AutomationKind.INTERVAL_REMINDER, sent_at=_at(date(2026, 3, 8))),
        "disease_risk": DeliveryMarker(kind=AutomationKind.DISEASE_RISK, sent_at=_at(date(2026, 4, 8))),
    }))  # fmt: skip
    alarms = w.report(2026, 3).sections["alarms"]
    assert alarms.status is ResultStatus.ESTIMATED
    assert [(a.kind, a.level) for a in alarms.value.alarms] == [("irrigation_watchdog", 1)]
    assert alarms.value.by_kind == {"irrigation_watchdog": 1}
    assert alarms.assumptions[0].key == "reports.alarms_open_only"


def test_energy_without_lamps_and_heat_are_unknown_with_their_reason():
    w = World()
    report = w.report(2026, 3)
    assert report.sections["lamp_energy"].status is ResultStatus.UNKNOWN
    heat = report.sections["heat_energy"]
    assert heat.status is ResultStatus.UNKNOWN and heat.causes[0].key == "reports.heat_energy_needs_history"


def test_only_the_annual_report_has_the_season_review_of_the_varieties():
    w = World()
    a = w.planting(w.rex, 0, date(2026, 3, 1), plants=2, end=date(2026, 5, 1))
    b = w.planting(w.red, 1, date(2026, 3, 1), plants=4)
    c = w.planting(w.red, 2, date(2026, 3, 11), plants=None)
    w.harvest(a, _at(date(2026, 4, 10)), kg=1.0)  # 40 days after sowing
    w.harvest(a, _at(date(2026, 4, 20)), kg=0.5)
    w.harvest(b, _at(date(2026, 4, 20)), kg=2.0)  # 50 days
    w.harvest(c, _at(date(2026, 4, 30)), pieces=4)
    assert set(w.report(2026, 4).sections) == set(SECTIONS) - {"season_review"}
    report = w.report(2026)
    assert list(report.sections) == list(SECTIONS)
    review = report.sections["season_review"]
    assert review.status is ResultStatus.ESTIMATED
    (crop,) = review.value.crops
    rows = {v.variety_id: v for v in crop.varieties}
    rex, red = rows[w.rex.id], rows[w.red.id]
    assert (rex.planting_count, rex.plant_count, rex.slot_count, rex.total_kg) == (1, 2, 1, 1.5)
    assert (rex.kg_per_plant, rex.kg_per_slot, rex.days_to_first_harvest) == (0.75, 1.5, pytest.approx(40.0))
    assert (red.planting_count, red.harvested_planting_count, red.slot_count) == (2, 2, 2)
    assert red.plant_count is None and red.kg_per_plant is None  # one planting has no plant count: named
    assert red.total_kg == pytest.approx(3.0) and red.kg_per_slot == pytest.approx(1.5)
    assert red.days_to_first_harvest == pytest.approx(50.0) and red.days_samples == 2  # 50 and 50 days
    assert any(a.key == "reports.plant_count_missing" for a in review.assumptions)


def test_a_running_period_is_marked_and_the_wire_form_carries_keys():
    w = World()
    report = w.report(2026, 11)
    assert not report.period.complete and report.notes[0].key == "reports.period_not_over"
    assert w.report(2027, 1).notes[-1].key == "reports.period_in_future"
    wire = keyed({"notes": list(report.notes), "heat": {"causes": list(report.sections["heat_energy"].causes)}})
    assert wire["notes_keys"][0]["key"] == "reports.period_not_over"
    assert wire["heat"]["causes_keys"][0]["key"] == "reports.heat_energy_needs_history"


def test_the_demo_world_gives_every_section_of_a_year_and_its_harvests():
    now = datetime(2026, 11, 3, 9, 0, tzinfo=UTC)
    data = build_demo_world(builtin_global(load_presets(), load_offline_registry()), "entry_demo", "entry_demo_heat", now, ZONE)
    context = ModuleContext(repository=data.entry, interfaces=Interfaces(), global_repository=data.glob)
    report = period_report(context, data.greenhouse_id, 2026, None, ZONE, now)
    assert list(report.sections) == list(SECTIONS)
    assert report.sections["harvests"].value.harvest_count > 0
    assert report.sections["nutrient"].value.circuits
    assert report.sections["season_review"].value.crops
    assert report.sections["heat_energy"].status is ResultStatus.UNKNOWN
    to_dict(report)  # the whole report is plain data

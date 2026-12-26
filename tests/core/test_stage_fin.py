"""Stage FIN: financial planning (prices carried with the consumer price index, electricity per time slice, expenses,
investments, balance, amortisation, cost per kg, Open Food Facts suggestion, price forecast shapes)."""

import json
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core.archive import ARCHIVE_KINDS
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.finance import (
    carried_price,
    choose_price,
    finance_overview,
    meter_slices,
    price_source,
    slice_costs,
)
from custom_components.hydroponics_manager.core.interfaces import Interfaces, SeriesPoint
from custom_components.hydroponics_manager.core.model.circuit import Circuit, CircuitEvent, CircuitEventKind, MeasuredQuantity, SensorAssignment
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import Crop, CropGroup
from custom_components.hydroponics_manager.core.model.finance import (
    Expense,
    ExpenseCategory,
    FinanceSettings,
    HarvestUse,
    HarvestUseKind,
    Investment,
    PriceIndexValue,
    PriceUnit,
    ReferencePrice,
)
from custom_components.hydroponics_manager.core.model.greenhouse import ElectricityPriceSource, Greenhouse
from custom_components.hydroponics_manager.core.model.lighting import (
    AssignmentKind,
    ControlPlan,
    ControlTargetKind,
    GrowLight,
    LightZone,
    PlanKind,
    TimeWindow,
)
from custom_components.hydroponics_manager.core.model.planting import Harvest, Occupancy, Planting, PlantingStatus
from custom_components.hydroponics_manager.core.modules import ModuleContext
from custom_components.hydroponics_manager.core.modules.i_evaluation_yield import EvaluationYieldModule
from custom_components.hydroponics_manager.core.price_index import index_of, mapping_for, parse_genesis_table
from custom_components.hydroponics_manager.core.price_sources import parse_price_forecast, summarize_off
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, HISTORY_KINDS, Repository
from custom_components.hydroponics_manager.core.status import Result, ResultStatus
from custom_components.hydroponics_manager.core.units import convert

ZONE = timezone(timedelta(hours=1))
NOW = datetime(2026, 11, 5, 9, 0, tzinfo=UTC)
TOMATO = "crop:solanum_lycopersicum"
DATA = Path(__file__).parent / "data"


# ---- GENESIS table (constructed samples in the documented "datencsv" layout; no live answer was seen) -------------------

COLUMNS_SAMPLE = """GENESIS-Tabelle: 61111-0006
Verbraucherpreisindex: Deutschland, Monate, Klassifikation der Verwendungszwecke des Individualkonsums;;
Verbraucherpreisindex (2020=100);;
;;CC13-0117131100 Tomaten;CC13-01171 Gemüse (ohne Kartoffeln), frisch oder gekühlt
2025;Januar;150,2;140,0
;Februar;151,0;.
;März;152,5;141,5
2026;Januar;160,0;150,0
;Februar;...;x
__________
© Statistisches Bundesamt (Destatis), 2026; Datenlizenz Deutschland – Namensnennung – Version 2.0
Stand: 05.11.2026 / 10:00:00
"""

ROWS_SAMPLE = """GENESIS-Tabelle: 61111-0006
Verbraucherpreisindex (2020=100);;;;
;2025;;2026;
;Januar;Februar;Januar;Februar
CC13-0117131100 Tomaten;150,2;151,0;160,0;-
CC13-0117134100 Gurken;120,0;121,0;.;125,5
__________
© Statistisches Bundesamt (Destatis), 2026
"""


def test_the_genesis_table_is_read_in_both_orientations():
    found = parse_genesis_table(COLUMNS_SAMPLE)
    assert found["0117131100"] == {(2025, 1): 150.2, (2025, 2): 151.0, (2025, 3): 152.5, (2026, 1): 160.0}
    assert found["01171"] == {(2025, 1): 140.0, (2025, 3): 141.5, (2026, 1): 150.0}
    rows = parse_genesis_table(ROWS_SAMPLE, wanted={"0117131100", "0117134100"})
    assert rows["0117131100"] == {(2025, 1): 150.2, (2025, 2): 151.0, (2026, 1): 160.0}
    assert rows["0117134100"] == {(2025, 1): 120.0, (2025, 2): 121.0, (2026, 2): 125.5}
    assert parse_genesis_table("nothing;here\n1;2") == {}
    assert parse_genesis_table(COLUMNS_SAMPLE, wanted={"0117134100"}) == {}


def test_the_mapping_names_items_groups_and_herbs_without_index():
    assert mapping_for(Crop(id=TOMATO, scientific_name="Solanum lycopersicum")).code == "0117131100"
    vegetable = mapping_for(Crop(id="crop:own_veg", scientific_name="X y", group=CropGroup.VEGETABLE))
    assert (vegetable.code, vegetable.group) == ("01171", True)
    assert mapping_for(Crop(id="crop:own_fruit", scientific_name="X z", group=CropGroup.FRUIT)).code == "01161"
    assert mapping_for(Crop(id="crop:ocimum_basilicum", scientific_name="Ocimum basilicum", group=CropGroup.HERB)) is None


# ---- prices ------------------------------------------------------------------------------------------------------------


class World:
    """A greenhouse with tomatoes, a spot, one lamp with a schedule, and the stores for prices and records."""

    def __init__(self) -> None:
        self.entry, self.glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
        self.greenhouse = self.entry.add(Greenhouse(name="GH"))
        self.crop = self.glob.add(Crop(id=TOMATO, name="Tomato", scientific_name="Solanum lycopersicum", group=CropGroup.VEGETABLE, piece_weight=0.1))
        spot = self.entry.add(Spot(name="Bucket", greenhouse_id=self.greenhouse.id))
        self.slot = self.entry.add(Slot(spot_id=spot.id, x=0.0, y=0.0, z=0.0))
        self.planting = self.entry.add(Planting(name="T", crop_id=TOMATO, plant_count=2, status=PlantingStatus.ACTIVE))
        self.entry.add_occupancy(Occupancy(slot_id=self.slot.id, planting_id=self.planting.id, start=datetime(2025, 3, 1, tzinfo=UTC)))
        self.ts = FakeSeries()

    def context(self) -> ModuleContext:
        return ModuleContext(repository=self.entry, interfaces=Interfaces(time_series_source=self.ts), global_repository=self.glob)

    def price(self, price: float, on: date, unit: PriceUnit = PriceUnit.KG, variety: str | None = None, grams: float | None = None) -> ReferencePrice:
        return self.glob.add(ReferencePrice(crop_id=TOMATO, price=price, observed_on=on, unit=unit, variety=variety, grams_per_bunch=grams))

    def index(self, code: str, year: int, month: int, value: float) -> None:
        self.glob.add(PriceIndexValue(code=code, year=year, month=month, value=value, fetched_at=NOW, source="61111-0006"))

    def harvest(self, when: datetime, kg: float | None = None, pieces: int | None = None) -> None:
        self.entry.add(Harvest(planting_id=self.planting.id, time=when, weight_kg=kg, piece_count=pieces))

    def lamp(self, power: float = 100.0, standby: float | None = 0.0, start_hour: int = 6, end_hour: int = 22) -> GrowLight:
        zone = self.entry.add(LightZone(name="Z", greenhouse_id=self.greenhouse.id))
        light = self.entry.add(GrowLight(name="L", entity_id="light.l", assignment_kind=AssignmentKind.LIGHT_ZONE, assignment_id=zone.id, power_w=power, standby_w=standby))
        plan = self.entry.add(ControlPlan(name="S", target_kind=ControlTargetKind.LIGHT_ZONE, target_id=zone.id, kind=PlanKind.SCHEDULE,
                                          time_windows=(TimeWindow(start_minute=start_hour * 60, end_minute=end_hour * 60),)))
        self.entry.update(LightZone(id=zone.id, name="Z", greenhouse_id=self.greenhouse.id, grow_light_ids=(light.id,), control_plan_id=plan.id))
        return light

    def fixed_price(self, value: float) -> None:
        self.entry.update(Greenhouse(id=self.greenhouse.id, name="GH", electricity_price=ElectricityPriceSource(fixed_value=value)))

    def overview(self, year: int = 2026, month: int | None = None, forecast=None):
        return finance_overview(self.context(), year, month, ZONE, NOW, forecast)


class FakeSeries:
    """A time-series source with given series per entity (internal units); the carry-in point keeps its time."""

    def __init__(self) -> None:
        self.series: dict[str, list[SeriesPoint]] = {}

    def read(self, entity_id, start, end):
        points = self.series.get(entity_id)
        if points is None:
            return Result.unknown("no history")
        before = [p for p in points if p.time <= start]
        inside = [p for p in points if start < p.time < end]
        carry = [SeriesPoint(start if before[-1].time < start else before[-1].time, before[-1].value)] if before else []
        return Result.valid(tuple(carry + inside))


def test_the_nearest_receipt_is_carried_forward_with_the_index():
    w = World()
    old = w.price(4.0, date(2025, 1, 10))
    w.price(5.0, date(2026, 1, 20))
    assert choose_price(w.glob, TOMATO, None, 2025, 2) is old
    w.index("0117131100", 2025, 1, 150.0)
    w.index("0117131100", 2025, 2, 165.0)
    carried = carried_price(w.glob, old, w.crop, 2025, 2)
    assert carried.carried and carried.value == pytest.approx(4.4)
    assert (carried.index_from, carried.index_to, carried.index_code) == ("2025-01", "2025-02", "0117131100")
    # a month without a published value: the newest earlier one is used and said so
    later = carried_price(w.glob, old, w.crop, 2025, 6)
    assert later.value == pytest.approx(4.4) and any(n.key == "finance.price_index_earlier_month" for n in later.notes)
    # no index value at all for the receipt month: not carried forward, the receipt price stays and the reason is named
    fresh = carried_price(w.glob, w.price(3.0, date(2024, 12, 1)), w.crop, 2025, 2)
    assert not fresh.carried and fresh.value == 3.0 and any(n.key == "finance.price_index_missing" for n in fresh.notes)


def test_a_variety_price_wins_over_the_crop_price():
    w = World()
    w.price(4.0, date(2026, 1, 1))
    own = w.price(9.0, date(2025, 1, 1), variety="v1")
    assert choose_price(w.glob, TOMATO, "v1", 2026, 1) is own
    assert choose_price(w.glob, TOMATO, "v2", 2026, 1).price == 4.0


def test_records_validate_and_are_history():
    with pytest.raises(ValidationFailed):
        ReferencePrice(crop_id=TOMATO, price=0.0, observed_on=date(2026, 1, 1)).validate()
    with pytest.raises(ValidationFailed):
        HarvestUse(crop_id=TOMATO, used_on=date(2026, 1, 1), kind=HarvestUseKind.GIFTED, weight_kg=1.0, revenue=2.0).validate()
    with pytest.raises(ValidationFailed):
        Investment(price=100.0, purchased_on=date(2026, 1, 1), useful_life_years=0).validate()
    assert {"ReferencePrice", "Expense", "Investment", "HarvestUse"} <= HISTORY_KINDS
    assert {"reference_price", "expense", "investment", "harvest_use"} <= set(ARCHIVE_KINDS)
    w = World()
    w.entry.add(Expense(category=ExpenseCategory.SEEDS, spent_on=date(2026, 2, 1), amount=3.5))
    again = Repository.from_document(w.entry.to_document(), ENTRY_KINDS)
    assert again.list(Expense)[0].amount == 3.5


def test_electricity_price_units():
    assert convert(40.0, "ct/kWh", "price_energy") == pytest.approx(0.4)
    assert convert(0.3949, "€/kWh", "price_energy") == 0.3949
    assert convert(400.0, "EUR/MWh", "price_energy") == pytest.approx(0.4)


# ---- electricity -------------------------------------------------------------------------------------------------------


def test_a_slice_is_priced_by_the_steps_in_force_and_a_gap_is_named():
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    points = [(t0 + timedelta(minutes=30), 0.2), (t0 + timedelta(hours=1), 0.4)]
    slices = [(t0, t0 + timedelta(hours=1), 1.0), (t0 + timedelta(hours=1), t0 + timedelta(hours=2), 2.0)]
    known, missing_kwh, missing = slice_costs(slices, points)
    assert known == pytest.approx(0.8) and missing_kwh == 1.0 and missing == [t0]
    split = slice_costs([(t0 + timedelta(minutes=30), t0 + timedelta(minutes=90), 1.0)], points)
    assert split[0] == pytest.approx(0.5 * 0.2 + 0.5 * 0.4)


def test_meter_rises_and_resets():
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    points = (SeriesPoint(t0, 10.0), SeriesPoint(t0 + timedelta(hours=1), 12.0), SeriesPoint(t0 + timedelta(hours=2), 1.0))
    parts, covered = meter_slices(points, t0, t0 + timedelta(hours=3))
    assert [p[2] for p in parts] == [2.0, 1.0] and covered
    assert not meter_slices(points, t0 - timedelta(hours=1), t0 + timedelta(hours=3))[1]


def test_price_source_prefers_the_assignment():
    w = World()
    assert price_source(w.entry).kind == "none"
    w.fixed_price(0.3)
    assert (price_source(w.entry).kind, price_source(w.entry).fixed_value) == ("fixed", 0.3)
    w.entry.add(SensorAssignment(quantity=MeasuredQuantity.ELECTRICITY_PRICE, entity_id="sensor.price", input_unit="EUR/kWh"))
    source = price_source(w.entry)
    assert (source.kind, source.entity_id, source.assigned) == ("sensor", "sensor.price", True)


# ---- the overview -----------------------------------------------------------------------------------------------------


def _month(overview, month):
    return next(r for r in overview.sections["months"].value if r.month == month)


def test_a_month_with_harvest_expenses_water_lamp_and_depreciation():
    w = World()
    w.price(5.0, date(2026, 3, 1))
    w.harvest(datetime(2026, 3, 10, 10, tzinfo=UTC), kg=2.0)
    w.harvest(datetime(2026, 3, 12, 10, tzinfo=UTC), pieces=10)  # 1 kg through the piece weight
    w.entry.add(Expense(category=ExpenseCategory.FERTILIZER, spent_on=date(2026, 3, 2), amount=12.0))
    circuit = w.entry.add(Circuit(name="C", greenhouse_id=w.greenhouse.id))
    w.entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.TANK_CHANGE, time=datetime(2026, 3, 3, tzinfo=UTC), water_l=500.0))
    w.entry.add(FinanceSettings(water_price_per_m3=4.0))
    w.entry.add(Investment(name="Greenhouse", price=1200.0, purchased_on=date(2026, 1, 15), useful_life_years=10))
    w.lamp(power=100.0, standby=0.0)  # 16 h x 0.1 kW = 1.6 kWh a day
    w.fixed_price(0.25)
    march = _month(w.overview(), 3)
    assert march.harvest_kg == pytest.approx(3.0)
    assert march.harvest_value == pytest.approx(15.0)
    assert march.expenses == {"fertilizer": 12.0}
    assert march.water_cost == pytest.approx(2.0)
    assert march.lamp_kwh == pytest.approx(1.6 * 31, rel=0.01)  # one hour less at the change to summer time does not apply in a fixed zone
    assert march.electricity_cost == pytest.approx(1.6 * 31 * 0.25, rel=0.01)
    assert march.depreciation == pytest.approx(10.0)
    assert march.balance == pytest.approx(15.0 - 12.0 - 2.0 - 1.6 * 31 * 0.25 - 10.0, rel=0.01)
    december = _month(w.overview(), 12)
    assert december.state == "future" and december.balance is None and december.plan_lamp_cost == pytest.approx(1.6 * 31 * 0.25, rel=0.01)


def test_unknown_parts_are_named_never_filled():
    w = World()
    w.harvest(datetime(2026, 3, 10, 10, tzinfo=UTC), kg=2.0)  # no price
    circuit = w.entry.add(Circuit(name="C", greenhouse_id=w.greenhouse.id))
    w.entry.add(CircuitEvent(circuit_id=circuit.id, kind=CircuitEventKind.REFILL, time=datetime(2026, 3, 3, tzinfo=UTC), water_l=50.0))
    w.lamp()  # no electricity price
    w.entry.add(Investment(name="Lamp", price=100.0, purchased_on=date(2026, 2, 1)))  # no useful life
    march = _month(w.overview(), 3)
    keys = {c.key for c in march.causes}
    assert march.harvest_value is None and march.water_cost is None and march.electricity_cost is None and march.depreciation is None
    assert {"finance.no_reference_price", "finance.water_price_missing", "finance.price_missing_slices", "finance.useful_life_missing"} <= keys
    assert march.balance is None
    assert w.overview().sections["totals"].status is ResultStatus.UNKNOWN


def test_a_price_sensor_prices_each_hour_and_a_missing_hour_makes_the_month_unknown():
    w = World()
    w.lamp(power=1000.0, standby=0.0, start_hour=0, end_hour=1)  # 1 kWh between 00:00 and 01:00 local time
    w.entry.add(SensorAssignment(quantity=MeasuredQuantity.ELECTRICITY_PRICE, entity_id="sensor.price", input_unit="EUR/kWh"))
    w.ts.series["sensor.price"] = [SeriesPoint(datetime(2026, 2, 10, 23, 0, tzinfo=UTC), 0.3)]  # from 11 Feb 00:00 local
    feb = _month(w.overview(), 2)
    assert feb.lamp_cost is None and feb.unpriced_slices == 10 and feb.electricity_known_part == pytest.approx(18 * 0.3)
    assert any(c.key == "finance.price_missing_slices" for c in feb.causes)
    march = _month(w.overview(), 3)
    assert march.lamp_cost == pytest.approx(31 * 0.3)


def test_sales_replace_their_valued_amount_and_gifts_are_listed():
    w = World()
    w.price(5.0, date(2026, 4, 1))
    w.harvest(datetime(2026, 4, 10, 10, tzinfo=UTC), kg=4.0)
    w.entry.add(HarvestUse(used_on=date(2026, 4, 11), crop_id=TOMATO, kind=HarvestUseKind.SOLD, weight_kg=1.0, revenue=3.0))
    w.entry.add(HarvestUse(used_on=date(2026, 4, 12), crop_id=TOMATO, kind=HarvestUseKind.GIFTED, weight_kg=1.0))
    april = _month(w.overview(), 4)
    assert april.returns == pytest.approx(20.0 - 5.0 + 3.0)
    assert april.gifted_value == pytest.approx(5.0)


def test_amortisation_reached_and_projected():
    w = World()
    w.price(10.0, date(2026, 1, 1))
    w.entry.add(Investment(name="GH", price=30.0, purchased_on=date(2026, 1, 5), useful_life_years=5))
    for month in (1, 2, 3, 4):
        w.harvest(datetime(2026, month, 15, 10, tzinfo=UTC), kg=1.0)
    result = w.overview().sections["amortisation"]
    assert result.value.month == "2026-03" and not result.value.projected
    w2 = World()
    w2.price(10.0, date(2026, 1, 1))
    w2.entry.add(Investment(name="GH", price=1000.0, purchased_on=date(2026, 1, 5), useful_life_years=5))
    for month in range(1, 11):
        w2.harvest(datetime(2026, month, 15, 10, tzinfo=UTC), kg=1.0)
    projected = w2.overview().sections["amortisation"]
    assert projected.value.projected and projected.value.month is not None and projected.status is ResultStatus.ESTIMATED


def test_cost_per_kg_through_module_i():
    w = World()
    w.price(5.0, date(2026, 1, 1))
    w.harvest(datetime(2026, 5, 10, 10, tzinfo=UTC), kg=4.0)
    w.entry.add(Expense(category=ExpenseCategory.SEEDS, spent_on=date(2026, 2, 1), amount=8.0))
    module = EvaluationYieldModule(w.context())
    result = module.cost_per_kg("all", 2026, ZONE, NOW)
    assert result.value.total_per_kg == pytest.approx(2.0) and result.value.seed_per_kg == pytest.approx(2.0)
    assert module.cost_per_kg(TOMATO, 2026, ZONE, NOW).status is ResultStatus.UNKNOWN
    assert EvaluationYieldModule(ModuleContext(repository=None, interfaces=Interfaces())).cost_per_kg("probe", 2026).status is ResultStatus.UNKNOWN


def test_index_lookup_takes_the_newest_value_not_after_the_month():
    w = World()
    w.index("01171", 2026, 1, 100.0)
    w.index("01171", 2026, 3, 110.0)
    assert index_of(w.glob, "01171", 2026, 2).value == 100.0
    assert index_of(w.glob, "01171", 2025, 12) is None


# ---- outside data ------------------------------------------------------------------------------------------------------


def test_open_food_facts_suggestion_prefers_germany_and_says_so():
    answer = json.loads((DATA / "off_prices_tomatoes_sample.json").read_text(encoding="utf-8"))
    summary = summarize_off(answer, "en:tomatoes", "kg", organic=False, today=date(2026, 11, 5))
    assert (summary.country, summary.count, summary.median) == ("DE", 3, 2.49)  # two discounted reports are left out
    organic = summarize_off(answer, "en:tomatoes", "kg", organic=True, today=date(2026, 11, 5))
    assert organic.country == "DE" and not organic.organic_only  # no organic report from Germany: all qualities, said so
    few = summarize_off(answer, "en:tomatoes", "piece", organic=False, today=date(2026, 11, 5))
    assert few.median is None and not few.enough
    assert "ODbL" in summary.attribution


def test_price_forecast_shapes():
    tz = timezone(timedelta(hours=1))
    emhass = {"unit_load_cost_forecasts": [{"date": "2026-11-05 14:00:00+01:00", "unit_load_cost": "0.3949"}, {"date": "2026-11-05 15:00:00+01:00", "unit_load_cost": "0.41"}]}
    points, source = parse_price_forecast(emhass, tz, date(2026, 11, 5))
    assert source == "unit_load_cost_forecasts" and [p.value for p in points] == [0.3949, 0.41]
    nordpool = {"raw_today": [{"start": "2026-11-05T00:00:00+01:00", "end": "2026-11-05T01:00:00+01:00", "value": 0.2}]}
    assert parse_price_forecast(nordpool, tz, date(2026, 11, 5))[0][0].value == 0.2
    day_list = {"today": [0.1] * 24, "tomorrow": [0.2] * 24}
    points, source = parse_price_forecast(day_list, tz, date(2026, 11, 5))
    assert len(points) == 48 and points[24].time == datetime(2026, 11, 6, tzinfo=tz) and source == "today"
    assert parse_price_forecast({"friendly_name": "x"}, tz, date(2026, 11, 5)) == ([], None)


def test_a_forecast_prices_the_plan_of_future_hours():
    w = World()
    w.lamp(power=1000.0, standby=0.0, start_hour=0, end_hour=1)
    w.entry.add(SensorAssignment(quantity=MeasuredQuantity.ELECTRICITY_PRICE, entity_id="sensor.price", input_unit="EUR/kWh"))
    w.ts.series["sensor.price"] = [SeriesPoint(datetime(2025, 1, 1, tzinfo=UTC), 0.3)]
    december = _month(w.overview(), 12)
    assert december.plan_lamp_cost == pytest.approx(31 * 0.3)  # the mean of the last days, labelled
    assert any(n.key == "finance.price_mean_assumed" for n in w.overview().sections["months"].assumptions)

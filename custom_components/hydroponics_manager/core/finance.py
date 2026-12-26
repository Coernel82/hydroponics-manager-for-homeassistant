"""Financial planning (stage FIN): expenses and returns of a greenhouse entry per month and year. Pure, no Home Assistant.

What is computed (owner decisions 2026-11-05; nothing is invented, a missing input leaves its part unknown and named):

- **Harvest value**: each recorded harvest of the greenhouse x the reference price of its crop (the variety's own price
  first) carried forward to the harvest month with the consumer price index (``core/price_index.py``). The receipt nearest
  to the month is used. A price per kg values weighed kg (counted pieces through the piece weight, estimated); a price per
  piece values counted pieces (weighed kg through the piece weight); a price per bunch needs the grams per bunch. Sold
  parts (``HarvestUse``) replace their valued amount by the revenue; gifted parts stay valued and are listed.
- **Electricity**: energy per time slice x the electricity price in force then. Lamps: the planned energy of their
  schedules per hour of each local day (module E ``lamp_hours``; as stored now, full power, not measured; stage C1: the lamp
  time of a day is shortened by the season photoperiod in force that day, the mode from the recorded switches). Other consumers: every electric
  energy meter assigned in the greenhouse (sensor quantity ``energy``), the rises between readings. The price: the
  history of the assigned price sensor (InfluxDB first, the recorder second), a state holding until its next change, or the
  fixed price set in the heat view. A slice without a price in force has an unknown cost and is named; the month's cost is
  then unknown (its known part is shown). For the plan of future slices: the sensor's forecast, else the mean price of the
  last days (developer default, labelled as an assumption).
- **Running expenses**: the purchases entered (fertilizer, seeds, substrate, water, other) on their day; water from the
  recorded tank changes and refills x the water price per m3 (user value).
- **Investments**: straight-line depreciation per month over the useful life from the purchase month (a month counts
  fully); the cash outlay in the purchase month for the amortisation.
- **Balance** = harvest value (with sales) - running expenses - electricity - water - depreciation. **Amortisation**: the
  first month from the first investment in which the cumulative cash flow (returns - running costs - investments) is not
  below zero; unknown when a month on the way is unknown; projected from the mean of the last 12 months when not reached.
- **Plan**: expected harvests (module B, planned and active plantings) x price, planned lamp energy x price.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

from .crop_values import effective_lookup
from .finance_defaults import FORECAST_MEAN_DAYS, PRICE_RECHECK_MONTHS
from .interfaces import SeriesPoint
from .model.circuit import CircuitEvent, CircuitEventKind, MeasuredQuantity, SensorAssignment
from .model.crops import Crop
from .model.finance import (
    Expense,
    ExpenseCategory,
    FinanceSettings,
    HarvestUse,
    HarvestUseKind,
    Investment,
    PriceUnit,
    ReferencePrice,
)
from .model.greenhouse import Greenhouse
from .model.planting import Harvest, Planting, PlantingStatus
from .modules.base import ModuleContext
from .price_index import IndexMapping, index_of, mapping_for, months_between
from .repository import Repository
from .status import Result, ResultStatus
from .texts import note

__all__ = [
    "CarriedPrice",
    "FinanceMonth",
    "FinanceOverview",
    "PriceSource",
    "carried_price",
    "choose_price",
    "finance_overview",
    "price_source",
    "settings_of",
    "slice_costs",
]

_HOUR = timedelta(hours=1)
_LAST_MONTHS = 12  # months whose mean cash flow projects the amortisation (a year: every season once)


# ---- settings and prices ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Settings:
    """The finance settings in force: user values, else the labelled developer defaults."""

    water_price_per_m3: float | None
    price_recheck_months: int
    recheck_is_default: bool
    forecast_mean_days: int
    forecast_is_default: bool


def settings_of(repo: Repository | None) -> Settings:
    """The settings of a greenhouse entry (the first non-archived ``FinanceSettings``), with the defaults filled in."""
    found = next((s for s in repo.list(FinanceSettings) if isinstance(s, FinanceSettings)), None) if repo is not None else None
    recheck = found.price_recheck_months if found is not None else None
    days = found.forecast_mean_days if found is not None else None
    return Settings(
        found.water_price_per_m3 if found is not None else None,
        recheck if recheck is not None else PRICE_RECHECK_MONTHS, recheck is None,
        days if days is not None else FORECAST_MEAN_DAYS, days is None,
    )  # fmt: skip


def _active_prices(glob: Repository | None) -> list[ReferencePrice]:
    if glob is None:
        return []
    return [p for p in glob.list(ReferencePrice) if isinstance(p, ReferencePrice) and p.observed_on is not None and p.price]


def choose_price(glob: Repository | None, crop_id: str, variety: str | None, year: int, month: int) -> ReferencePrice | None:
    """The reference price for a crop (and variety) in a month: the variety's own receipts first, else those of the crop
    without a variety; among them the one nearest to the month (the newer one on a tie)."""
    prices = [p for p in _active_prices(glob) if p.crop_id == crop_id]
    own = [p for p in prices if variety is not None and p.variety == variety]
    pool = own or [p for p in prices if p.variety is None]
    if not pool:
        return None
    target = date(year, month, 1)
    return min(pool, key=lambda p: (abs(months_between(p.observed_on, target)), -p.observed_on.toordinal()))  # type: ignore[arg-type,union-attr]


@dataclass(frozen=True, slots=True)
class CarriedPrice:
    """A reference price carried to a month: the receipt, the index used and the result per unit of the receipt."""

    price_id: str
    crop_id: str
    variety: str | None
    unit: str
    receipt_price: float
    observed_on: str
    year: int
    month: int
    value: float  # euro per unit in the month (the receipt price when not carried forward)
    carried: bool
    factor: float | None
    index_code: str | None
    index_text: str | None
    index_group: bool
    index_from: str | None  # YYYY-MM of the index value of the receipt
    index_to: str | None  # YYYY-MM of the index value of the month (earlier when the month has none yet)
    grams_per_bunch: float | None
    notes: tuple[str, ...] = ()


def carried_price(glob: Repository | None, price: ReferencePrice, crop: Crop | None, year: int, month: int) -> CarriedPrice:
    """The price of a receipt in a month: x index(month) / index(receipt month) when both are cached, else the receipt price
    (``carried`` False, named)."""
    observed: date = price.observed_on  # type: ignore[assignment]
    mapping: IndexMapping | None = mapping_for(crop)
    notes: list[str] = []
    factor = None
    index_from = index_to = None
    if mapping is None:
        notes.append(note("finance.price_no_index", crop_id=price.crop_id))
    else:
        if mapping.group:
            notes.append(note("finance.price_group_index", text=mapping.text, code=mapping.code))
        start = index_of(glob, mapping.code, observed.year, observed.month)
        stop = index_of(glob, mapping.code, year, month)
        if start is None or stop is None:
            notes.append(note("finance.price_index_missing", code=mapping.code, month=f"{(observed.year if start is None else year):04d}-{(observed.month if start is None else month):02d}"))
        else:
            factor = stop.value / start.value
            index_from, index_to = f"{start.year:04d}-{start.month:02d}", f"{stop.year:04d}-{stop.month:02d}"
            if start.earlier or stop.earlier:
                notes.append(note("finance.price_index_earlier_month", used_from=index_from, used_to=index_to))
    value = price.price * factor if factor is not None else price.price  # type: ignore[operator]
    if factor is not None:
        notes.append(note("finance.price_carried", date=observed.isoformat(), factor=round(factor, 4)))
    return CarriedPrice(
        price.id, price.crop_id, price.variety, price.unit.value, price.price, observed.isoformat(), year, month, value,  # type: ignore[arg-type]
        factor is not None, factor, mapping.code if mapping else None, mapping.text if mapping else None, bool(mapping and mapping.group),
        index_from, index_to, price.grams_per_bunch, tuple(notes),
    )  # fmt: skip


def _value(kg: float | None, pieces: int | None, carried: CarriedPrice, piece_weight: float | None) -> tuple[float | None, bool, str | None]:
    """The value of an amount (weighed kg or counted pieces) at a carried price: ``(euro, converted, cause)``."""
    unit = carried.unit
    if unit == PriceUnit.KG.value:
        if kg is not None:
            return kg * carried.value, False, None
        if pieces is not None and piece_weight:
            return pieces * piece_weight * carried.value, True, None
        return None, False, note("finance.value_needs_piece_weight", crop_id=carried.crop_id)
    if unit == PriceUnit.PIECE.value:
        if pieces is not None:
            return pieces * carried.value, False, None
        if kg is not None and piece_weight:
            return kg / piece_weight * carried.value, True, None
        return None, False, note("finance.value_needs_piece_weight", crop_id=carried.crop_id)
    # a bunch: weighed kg through the grams per bunch; counted pieces through the piece weight and the grams per bunch
    grams = carried.grams_per_bunch
    if not grams:
        return None, False, note("finance.value_needs_bunch_weight", crop_id=carried.crop_id)
    if kg is not None:
        return kg * 1000 / grams * carried.value, True, None
    if pieces is not None and piece_weight:
        return pieces * piece_weight * 1000 / grams * carried.value, True, None
    return None, False, note("finance.value_needs_piece_weight", crop_id=carried.crop_id)


# ---- electricity -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PriceSource:
    """Where the electricity price of a greenhouse comes from: ``sensor`` (an entity's history), ``fixed`` or ``none``."""

    kind: str
    entity_id: str | None = None
    fixed_value: float | None = None
    assigned: bool = False  # True: the electricity price sensor assignment; False: the entity set in the heat view


def price_source(repo: Repository | None) -> PriceSource:
    """The assigned electricity price sensor first; else the price set in the heat view (fixed value or entity)."""
    if repo is None:
        return PriceSource("none")
    assigned = [
        a for a in repo.list(SensorAssignment)
        if isinstance(a, SensorAssignment) and a.quantity is MeasuredQuantity.ELECTRICITY_PRICE and a.scope_kind in (None, "greenhouse")
    ]  # fmt: skip
    if assigned:
        return PriceSource("sensor", assigned[-1].entity_id, assigned=True)
    greenhouse = next((g for g in repo.list(Greenhouse) if isinstance(g, Greenhouse)), None)
    if greenhouse is not None:
        if greenhouse.electricity_price.fixed_value is not None:
            return PriceSource("fixed", fixed_value=greenhouse.electricity_price.fixed_value)
        if greenhouse.electricity_price.entity_id:
            return PriceSource("sensor", greenhouse.electricity_price.entity_id)
    return PriceSource("none")


class _Steps:
    """A price that holds from each point until the next one (the sensor's own semantics)."""

    def __init__(self, points: list[tuple[datetime, float]]) -> None:
        points = sorted(points, key=lambda p: p[0])
        self.times = [p[0] for p in points]
        self.values = [p[1] for p in points]

    def cost(self, start: datetime, end: datetime, kwh: float) -> float | None:
        """Cost of ``kwh`` spread evenly over ``[start, end)``; ``None`` when no price is in force at ``start``."""
        i = bisect.bisect_right(self.times, start) - 1
        if i < 0:
            return None
        span = (end - start).total_seconds()
        if span <= 0:
            return 0.0
        total = 0.0
        moment = start
        while moment < end:
            following = self.times[i + 1] if i + 1 < len(self.times) else end
            stop = min(following, end)
            total += kwh * (stop - moment).total_seconds() / span * self.values[i]
            moment = stop
            i += 1
        return total

    def mean(self, start: datetime, end: datetime) -> float | None:
        """Time-weighted mean price over ``[start, end)``; ``None`` without a price in force at ``start``."""
        hours = (end - start).total_seconds() / 3600
        cost = self.cost(start, end, hours) if hours > 0 else None
        return cost / hours if cost is not None else None


def slice_costs(slices: list[tuple[datetime, datetime, float]], points: list[tuple[datetime, float]]) -> tuple[float, float, list[datetime]]:
    """Cost of energy slices ``(start, end, kWh)`` at a step price: ``(known cost, kWh without price, starts without price)``."""
    steps = _Steps(points)
    known = 0.0
    missing_kwh = 0.0
    missing: list[datetime] = []
    for start, end, kwh in slices:
        cost = steps.cost(start, end, kwh)
        if cost is None:
            missing_kwh += kwh
            missing.append(start)
        else:
            known += cost
    return known, missing_kwh, missing


def meter_slices(points: tuple[SeriesPoint, ...], start: datetime, end: datetime) -> tuple[list[tuple[datetime, datetime, float]], bool]:
    """Energy between consecutive readings of a cumulative meter (a drop is a reset: the new reading counts from zero), and
    whether the meter had a reading in force at ``start`` (otherwise the energy before its first reading is unknown)."""
    inside = [p for p in points if p.time < end]
    out = []
    for before, after in zip(inside, inside[1:], strict=False):
        rise = after.value - before.value if after.value >= before.value else after.value
        if rise > 0:
            out.append((before.time, after.time, rise))
    return out, bool(inside) and inside[0].time <= start


# ---- the overview ----------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class FinanceMonth:
    """One month: returns, running costs, depreciation, balance, cash flow and the plan. ``None`` = unknown (see causes)."""

    year: int
    month: int
    state: str  # past, current, future
    harvest_kg: float = 0.0
    harvest_value: float | None = 0.0
    sales_revenue: float = 0.0
    sold_value: float | None = 0.0  # the valued price of the sold amounts (replaced by the revenue)
    gifted_value: float | None = 0.0
    returns: float | None = 0.0
    expenses: dict[str, float] = field(default_factory=dict)
    water_l: float = 0.0
    water_cost: float | None = 0.0
    lamp_kwh: float | None = 0.0
    lamp_cost: float | None = 0.0
    meter_kwh: float | None = 0.0
    meter_cost: float | None = 0.0
    electricity_cost: float | None = 0.0
    electricity_known_part: float = 0.0
    unpriced_kwh: float = 0.0
    unpriced_slices: int = 0
    depreciation: float | None = 0.0
    investments: float = 0.0
    running_cost: float | None = 0.0
    balance: float | None = 0.0
    cash_flow: float | None = 0.0
    plan_harvest_value: float | None = 0.0
    plan_lamp_cost: float | None = 0.0
    causes: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class CropValue:
    """Harvest of a crop and variety in the period and its value."""

    crop_id: str
    variety_id: str | None
    kg: float
    pieces: int
    value: float | None
    price: CarriedPrice | None
    causes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Amortisation:
    """Amortisation of the investments (cash view): the month the cumulative cash flow reaches zero."""

    invested: float
    month: str | None  # YYYY-MM
    projected: bool
    cumulative_now: float | None
    mean_cash_flow: float | None


@dataclass(frozen=True, slots=True)
class CostPerKgValue:
    """Cost per harvested kg of a year (all crops of the greenhouse): the parts and the harvested kg."""

    year: int
    harvest_kg: float
    total_per_kg: float | None
    electricity_per_kg: float | None
    water_per_kg: float | None
    fertilizer_per_kg: float
    seed_per_kg: float
    other_per_kg: float
    depreciation_per_kg: float | None


@dataclass(frozen=True, slots=True)
class FinanceOverview:
    """The period (a year, or one month) and one ``Result`` per section."""

    year: int
    month: int | None
    sections: dict[str, Result]
    notes: tuple[str, ...] = ()


def _month_start(year: int, month: int, tz: tzinfo) -> datetime:
    return datetime(year, month, 1, tzinfo=tz)


def _next(year: int, month: int) -> tuple[int, int]:
    return (year + 1, 1) if month == 12 else (year, month + 1)  # noqa: PLR2004


def _months(first: tuple[int, int], last: tuple[int, int]) -> list[tuple[int, int]]:
    out = []
    cursor = first
    while cursor <= last:
        out.append(cursor)
        cursor = _next(*cursor)
    return out


class _Engine:
    """Computes the months of a range once (one history read per entity)."""

    def __init__(self, context: ModuleContext, tz: tzinfo, now: datetime, forecast: list[tuple[datetime, float]] | None) -> None:
        self.context = context
        self.repo = context.repository
        self.glob = context.global_repository
        self.tz = tz
        self.now = now
        self.forecast = sorted(forecast or [], key=lambda p: p[0])
        self.settings = settings_of(self.repo)
        self.lookup = effective_lookup(self.glob) if self.glob is not None else (lambda _c, _v=None: None)
        self.notes: list[str] = []
        self.source = price_source(self.repo)

    # -- inputs --

    def crop(self, crop_id: str) -> Crop | None:
        effective = self.lookup(crop_id, None)
        return effective.crop if effective is not None else None

    def piece_weight(self, crop_id: str, variety: str | None) -> float | None:
        effective = self.lookup(crop_id, variety)
        return effective.crop.piece_weight if effective is not None else None

    def price(self, crop_id: str, variety: str | None, year: int, month: int) -> CarriedPrice | None:
        chosen = choose_price(self.glob, crop_id, variety, year, month)
        if chosen is None and variety is None:  # the plan has no variety: a variety's receipt is used, said so
            others = [p for p in _active_prices(self.glob) if p.crop_id == crop_id]
            if others:
                target = date(year, month, 1)
                chosen = min(others, key=lambda p: (abs(months_between(p.observed_on, target)), -p.observed_on.toordinal()))  # type: ignore[arg-type,union-attr]
        return carried_price(self.glob, chosen, self.crop(crop_id), year, month) if chosen is not None else None

    # -- the range --

    def run(self, first: tuple[int, int], last: tuple[int, int]) -> dict[tuple[int, int], FinanceMonth]:
        months = _months(first, last)
        start = _month_start(*first, self.tz)
        end = _month_start(*_next(*last), self.tz)
        now_key = (self.now.astimezone(self.tz).year, self.now.astimezone(self.tz).month)
        rows = {
            key: FinanceMonth(key[0], key[1], "past" if key < now_key else "current" if key == now_key else "future") for key in months
        }
        if self.repo is None:
            return rows
        self._harvests(rows)
        self._uses(rows)
        self._expenses(rows)
        self._water(rows)
        self._investments(rows)
        self._electricity(rows, start, end)
        self._plan(rows)
        for row in rows.values():
            self._totals(row)
        return rows

    def _key(self, when: datetime | date) -> tuple[int, int]:
        if isinstance(when, datetime):
            local = when.astimezone(self.tz)
            return local.year, local.month
        return when.year, when.month

    def _harvests(self, rows: dict[tuple[int, int], FinanceMonth]) -> None:
        plantings = {p.id: p for p in self.repo.list(Planting) if isinstance(p, Planting) and p.status is not PlantingStatus.CANCELLED}  # type: ignore[union-attr]
        for harvest in self.repo.list(Harvest):  # type: ignore[union-attr]
            if not isinstance(harvest, Harvest) or harvest.time is None or harvest.planting_id not in plantings:
                continue
            row = rows.get(self._key(harvest.time))
            if row is None or row.state == "future":
                continue
            planting = plantings[harvest.planting_id]
            weight = self.piece_weight(planting.crop_id, planting.variety)
            if harvest.weight_kg is not None:
                row.harvest_kg += harvest.weight_kg
            elif harvest.piece_count is not None and weight:
                row.harvest_kg += harvest.piece_count * weight
            if harvest.weight_kg is None and harvest.piece_count is None:
                continue
            carried = self.price(planting.crop_id, planting.variety, row.year, row.month)
            if carried is None:
                row.harvest_value = None
                row.causes.append(note("finance.no_reference_price", crop_id=planting.crop_id))
                continue
            value, converted, cause = _value(harvest.weight_kg, harvest.piece_count, carried, weight)
            if value is None:
                row.harvest_value = None
                row.causes.append(cause)  # type: ignore[arg-type]
                continue
            if converted:
                self.notes.append(note("finance.value_converted"))
            if row.harvest_value is not None:
                row.harvest_value += value

    def _uses(self, rows: dict[tuple[int, int], FinanceMonth]) -> None:
        for use in self.repo.list(HarvestUse):  # type: ignore[union-attr]
            if not isinstance(use, HarvestUse) or use.used_on is None:
                continue
            row = rows.get(self._key(use.used_on))
            if row is None or row.state == "future":
                continue
            carried = self.price(use.crop_id, use.variety, row.year, row.month)
            value, _converted, cause = (
                _value(use.weight_kg, use.piece_count, carried, self.piece_weight(use.crop_id, use.variety)) if carried else (None, False, note("finance.no_reference_price", crop_id=use.crop_id))
            )  # fmt: skip
            if use.kind is HarvestUseKind.GIFTED:
                if value is None:
                    row.gifted_value = None
                elif row.gifted_value is not None:
                    row.gifted_value += value
                continue
            if use.revenue is None:
                row.causes.append(note("finance.sale_without_revenue", crop_id=use.crop_id, day=use.used_on.isoformat()))
                continue  # the sold amount stays valued at the price
            row.sales_revenue += use.revenue
            if value is None:
                row.sold_value = None
                row.causes.append(cause)  # type: ignore[arg-type]
            elif row.sold_value is not None:
                row.sold_value += value

    def _expenses(self, rows: dict[tuple[int, int], FinanceMonth]) -> None:
        for expense in self.repo.list(Expense):  # type: ignore[union-attr]
            if not isinstance(expense, Expense) or expense.spent_on is None or expense.amount is None:
                continue
            row = rows.get(self._key(expense.spent_on))
            if row is not None:
                row.expenses[expense.category.value] = row.expenses.get(expense.category.value, 0.0) + expense.amount

    def _water(self, rows: dict[tuple[int, int], FinanceMonth]) -> None:
        price = self.settings.water_price_per_m3
        for event in self.repo.list(CircuitEvent):  # type: ignore[union-attr]
            if not isinstance(event, CircuitEvent) or event.time is None or not event.water_l:
                continue
            if event.kind not in (CircuitEventKind.TANK_CHANGE, CircuitEventKind.REFILL):
                continue
            row = rows.get(self._key(event.time))
            if row is not None:
                row.water_l += event.water_l
        for row in rows.values():
            if row.water_l > 0:
                if price is None:
                    row.water_cost = None
                    row.causes.append(note("finance.water_price_missing", litres=round(row.water_l, 1)))
                else:
                    row.water_cost = row.water_l / 1000 * price

    def _investments(self, rows: dict[tuple[int, int], FinanceMonth]) -> None:
        for item in self.repo.list(Investment):  # type: ignore[union-attr]
            if not isinstance(item, Investment) or item.purchased_on is None or item.price is None:
                continue
            bought = (item.purchased_on.year, item.purchased_on.month)
            if bought in rows:
                rows[bought].investments += item.price
            for key, row in rows.items():
                k = months_between(item.purchased_on, date(key[0], key[1], 1))
                if k < 0:
                    continue
                if item.useful_life_years is None:
                    row.depreciation = None
                    row.causes.append(note("finance.useful_life_missing", name=item.name))
                    continue
                span = item.useful_life_years * 12
                share = 1.0 if k < math.floor(span) else (span - math.floor(span) if k == math.floor(span) else 0.0)
                if share > 0 and row.depreciation is not None:
                    row.depreciation += item.price / span * share

    def _price_points(self, start: datetime, end: datetime) -> tuple[list[tuple[datetime, float]] | None, str | None]:
        """The price steps over ``[start, end)`` (EUR/kWh), or ``None`` and the cause."""
        if self.source.kind == "fixed":
            return [(start - _HOUR, float(self.source.fixed_value))], None  # type: ignore[arg-type]
        if self.source.kind == "none":
            return None, note("finance.no_electricity_price")
        series = self.context.interfaces.time_series_source.read(self.source.entity_id or "", start, end)
        if series.value is None:
            causes = series.causes or (note("finance.price_history_unavailable", entity_id=self.source.entity_id),)
            return None, causes[0]
        return [(p.time, p.value) for p in series.value], None

    def _electricity(self, rows: dict[tuple[int, int], FinanceMonth], start: datetime, end: datetime) -> None:
        horizon = min(end, max(start, self.now))
        history, cause = self._price_points(start, horizon) if horizon > start else ([], None)
        if cause is not None:
            self.notes.append(cause)
        # future slices: the forecast, then the mean of the last days (assumption)
        future: list[tuple[datetime, float]] = []
        if end > self.now:
            future = [p for p in self.forecast if p[0] < end]
            if self.forecast:
                self.notes.append(note("finance.price_forecast_used"))
            mean = None
            if self.source.kind == "fixed":
                mean = float(self.source.fixed_value)  # type: ignore[arg-type]
            else:
                days = self.settings.forecast_mean_days
                recent, _ = self._price_points(self.now - timedelta(days=days), self.now) if self.source.kind == "sensor" else (None, None)
                if recent:
                    mean = _Steps(recent).mean(max(self.now - timedelta(days=days), recent[0][0]), self.now)
            after = self.forecast[-1][0] + _HOUR if self.forecast else self.now
            if mean is not None and after < end:
                future.append((max(after, self.now), mean))
                if self.source.kind != "fixed":
                    self.notes.append(note("finance.price_mean_assumed", days=self.settings.forecast_mean_days, price=round(mean, 4)))
        # lamps: planned energy per hour
        from .modules.e_lighting import LightingModule  # noqa: PLC0415 - avoids an import cycle through module I

        # stage C1: per local day, each day with its own lamp time (a season photoperiod in force shortens it)
        local_days: dict[date, None] = {}
        moment = start.astimezone(UTC)
        while moment < end:
            local_days[moment.astimezone(self.tz).date()] = None
            moment += _HOUR
        lamps = LightingModule(self.context).lamp_hours(list(local_days), self.tz, self.now)
        lamp_rows = lamps.value or ()
        lamp_causes = [c for r in lamp_rows if r.by_day is None for c in r.causes]
        if lamp_rows:
            self.notes.extend(lamps.assumptions)
        slices: dict[tuple[int, int], list[tuple[datetime, datetime, float]]] = {}
        moment = start.astimezone(UTC)
        while moment < end:
            local = moment.astimezone(self.tz)
            kwh = sum(r.by_day[local.date()][local.hour] for r in lamp_rows if r.by_day is not None)
            if kwh > 0:
                slices.setdefault((local.year, local.month), []).append((moment, moment + _HOUR, kwh))
            moment += _HOUR
        meters = [
            a for a in self.repo.list(SensorAssignment)  # type: ignore[union-attr]
            if isinstance(a, SensorAssignment) and a.quantity is MeasuredQuantity.ENERGY and a.scope_kind != "heat_system"
        ]  # fmt: skip
        meter_slices_by_month: dict[tuple[int, int], list[tuple[datetime, datetime, float]]] = {}
        meter_causes: list[str] = []
        for meter in meters:
            if horizon <= start:
                break
            series = self.context.interfaces.time_series_source.read(meter.entity_id, start, horizon)
            if series.value is None:
                meter_causes.extend(series.causes or (note("finance.meter_history_unavailable", entity_id=meter.entity_id),))
                continue
            parts, covered = meter_slices(series.value, start, horizon)
            if not covered:
                meter_causes.append(note("finance.meter_not_recorded_at_start", entity_id=meter.entity_id))
            for a, b, kwh in parts:
                key = self._key(a)
                meter_slices_by_month.setdefault(key, []).append((a, b, kwh))
        if meters:
            self.notes.append(note("finance.meters_counted", count=len(meters)))
        history_points = history or []
        for key, row in rows.items():
            lamp = slices.get(key, [])
            past = [s for s in lamp if s[0] < self.now]
            row.lamp_kwh = sum(s[2] for s in past) if not lamp_causes else None
            known, missing_kwh, missing = slice_costs(past, history_points) if history is not None else (0.0, sum(s[2] for s in past), [s[0] for s in past])
            plan_known, plan_missing, _plan_starts = slice_costs([s for s in lamp if s[0] >= self.now], future)
            meter = meter_slices_by_month.get(key, [])
            row.meter_kwh = sum(s[2] for s in meter) if not meter_causes else None
            m_known, m_missing_kwh, m_missing = slice_costs(meter, history_points) if history is not None else (0.0, sum(s[2] for s in meter), [s[0] for s in meter])
            row.unpriced_kwh = missing_kwh + m_missing_kwh
            row.unpriced_slices = len(missing) + len(m_missing)
            row.electricity_known_part = known + m_known
            row.lamp_cost = known if not missing and not lamp_causes else None
            row.meter_cost = m_known if not m_missing and not meter_causes else None
            if row.state == "future":
                row.lamp_kwh = row.meter_kwh = row.lamp_cost = row.meter_cost = None
                row.electricity_cost = None
            else:
                row.electricity_cost = row.lamp_cost + row.meter_cost if row.lamp_cost is not None and row.meter_cost is not None else None
            if row.state != "future":
                if lamp_causes:
                    row.causes.extend(lamp_causes)
                if meter_causes:
                    row.causes.extend(meter_causes)
                if missing or m_missing:
                    starts = sorted(missing + m_missing)
                    row.causes.append(note(
                        "finance.price_missing_slices", count=len(starts), kwh=round(missing_kwh + m_missing_kwh, 3),
                        first=starts[0].astimezone(self.tz).date().isoformat(), last=starts[-1].astimezone(self.tz).date().isoformat(),
                    ))  # fmt: skip
                    if cause is not None and history is None:
                        row.causes.append(cause)
            # the plan of the lamps: past slices at the recorded price, future ones at the forecast or the mean
            row.plan_lamp_cost = known + plan_known if not missing and not plan_missing and not lamp_causes else None

    def _plan(self, rows: dict[tuple[int, int], FinanceMonth]) -> None:
        from .modules.b_planting_planning import PlantingPlanningModule  # noqa: PLC0415 - avoids an import cycle

        if self.glob is None:
            for row in rows.values():
                row.plan_harvest_value = None
            return
        items, _assumptions = PlantingPlanningModule(self.context)._forecast_items(self.repo, self.glob, self.tz)  # noqa: SLF001
        for crop_id, day, kg in items:
            row = rows.get((day.year, day.month))
            if row is None or row.plan_harvest_value is None:
                continue
            carried = self.price(crop_id, None, row.year, row.month)
            if carried is None:
                row.plan_harvest_value = None
                continue
            value, _converted, _cause = _value(kg, None, carried, self.piece_weight(crop_id, None))
            if value is None:
                row.plan_harvest_value = None
            else:
                row.plan_harvest_value += value

    @staticmethod
    def _totals(row: FinanceMonth) -> None:
        if row.state == "future":
            row.harvest_value = row.returns = row.running_cost = row.balance = row.cash_flow = None
            row.water_cost = None
            return
        if row.harvest_value is None or row.sold_value is None:
            row.returns = None
        else:
            row.returns = row.harvest_value - row.sold_value + row.sales_revenue
        spent = sum(row.expenses.values())
        if row.water_cost is None or row.electricity_cost is None:
            row.running_cost = None
        else:
            row.running_cost = spent + row.water_cost + row.electricity_cost
        if row.returns is None or row.running_cost is None or row.depreciation is None:
            row.balance = None
        else:
            row.balance = row.returns - row.running_cost - row.depreciation
        row.cash_flow = row.returns - row.running_cost - row.investments if row.returns is not None and row.running_cost is not None else None
        row.causes = list(dict.fromkeys(row.causes))


def _sum(values: list[float | None]) -> float | None:
    return None if any(v is None for v in values) else sum(v for v in values if v is not None)


def _amortisation(rows: dict[tuple[int, int], FinanceMonth], first: tuple[int, int] | None, now_key: tuple[int, int]) -> Result[Amortisation]:
    if first is None:
        return Result.unknown(note("finance.no_investment"))
    invested = sum(r.investments for k, r in rows.items() if k >= first)
    cumulative = 0.0
    for key in _months(first, now_key):
        row = rows.get(key)
        if row is None:
            continue
        if row.cash_flow is None:
            return Result.unknown(note("finance.amortisation_month_unknown", month=f"{key[0]:04d}-{key[1]:02d}"), *row.causes[:3])
        cumulative += row.cash_flow
        if cumulative >= 0 and invested > 0:
            return Result.estimated(Amortisation(invested, f"{key[0]:04d}-{key[1]:02d}", False, cumulative, None), [note("finance.amortisation_cash_view")])
    recent = [rows[k] for k in _months(first, now_key) if k in rows and k < now_key][-_LAST_MONTHS:]
    flows = [r.cash_flow + r.investments for r in recent if r.cash_flow is not None]
    mean = sum(flows) / len(flows) if flows else None
    if mean is None or mean <= 0:
        return Result(
            Amortisation(invested, None, False, cumulative, mean), ResultStatus.UNKNOWN,
            (note("finance.amortisation_cash_view"),), (note("finance.amortisation_not_reached"),),
        )  # fmt: skip
    months_needed = math.ceil(-cumulative / mean)
    year, month = now_key
    for _ in range(months_needed):
        year, month = _next(year, month)
    return Result.estimated(
        Amortisation(invested, f"{year:04d}-{month:02d}", True, cumulative, mean),
        [note("finance.amortisation_cash_view"), note("finance.amortisation_projected", months=len(flows))],
    )


def finance_overview(
    context: ModuleContext, year: int, month: int | None, tz: tzinfo, now: datetime, forecast: list[tuple[datetime, float]] | None = None
) -> FinanceOverview:
    """The finance of a local calendar year (``month`` None) or month of one greenhouse entry (see the module docstring).

    Sections: ``months`` (one ``Result`` per month), ``totals``, ``harvest_value`` (per crop and variety), ``cost_per_kg``,
    ``amortisation``. ``forecast``: price forecast points (EUR/kWh) for the plan of future slices. Read-only.
    """
    if month is not None and not 1 <= month <= 12:  # noqa: PLR2004
        msg = "month must be 1..12"
        raise ValueError(msg)
    repo = context.repository
    first_period = (year, month or 1)
    last_period = (year, month or 12)
    local_now = now.astimezone(tz)
    now_key = (local_now.year, local_now.month)
    investments = [i for i in repo.list(Investment) if isinstance(i, Investment) and i.purchased_on] if repo is not None else []
    first_investment = min(((i.purchased_on.year, i.purchased_on.month) for i in investments), default=None)  # type: ignore[union-attr]
    first = min(first_period, first_investment) if first_investment else first_period
    last = max(last_period, now_key) if first_investment else last_period
    engine = _Engine(context, tz, now, forecast)
    rows = engine.run(first, last)
    if repo is None:
        unknown = Result.unknown(note("planning.no_repository"))
        return FinanceOverview(year, month, {"months": unknown, "totals": unknown, "harvest_value": unknown, "cost_per_kg": unknown, "amortisation": unknown})
    notes = list(dict.fromkeys(engine.notes))
    period = [rows[k] for k in _months(first_period, last_period)]
    if any(r.state == "future" for r in period):
        notes.append(note("finance.month_in_future"))
    sections: dict[str, Result] = {
        "months": Result.estimated(tuple(period), [note("finance.prices_carried"), *notes]),
        "totals": _totals(period),
        "harvest_value": _crop_values(engine, year, month),
        "cost_per_kg": _cost_per_kg(year, period, month),
        "amortisation": _amortisation(rows, first_investment, now_key),
    }
    overview_notes = [note("finance.prices_carried")]
    if engine.source.kind == "fixed":
        overview_notes.append(note("finance.price_fixed", price=engine.source.fixed_value))
    elif engine.source.kind == "sensor" and not engine.source.assigned:
        overview_notes.append(note("finance.price_from_heat_view", entity_id=engine.source.entity_id))
    return FinanceOverview(year, month, sections, tuple(overview_notes))


@dataclass(frozen=True, slots=True)
class Totals:
    """Sums of the period's months that have started (``None`` when a month's part is unknown)."""

    harvest_kg: float
    harvest_value: float | None
    sales_revenue: float
    returns: float | None
    expenses: dict[str, float]
    water_cost: float | None
    electricity_cost: float | None
    electricity_known_part: float
    depreciation: float | None
    investments: float
    running_cost: float | None
    balance: float | None
    plan_harvest_value: float | None
    plan_lamp_cost: float | None


def _totals(period: list[FinanceMonth]) -> Result[Totals]:
    started = [r for r in period if r.state != "future"]
    expenses: dict[str, float] = {}
    for row in started:
        for key, value in row.expenses.items():
            expenses[key] = expenses.get(key, 0.0) + value
    totals = Totals(
        sum(r.harvest_kg for r in started), _sum([r.harvest_value for r in started]), sum(r.sales_revenue for r in started),
        _sum([r.returns for r in started]), expenses, _sum([r.water_cost for r in started]), _sum([r.electricity_cost for r in started]),
        sum(r.electricity_known_part for r in started), _sum([r.depreciation for r in started]), sum(r.investments for r in started),
        _sum([r.running_cost for r in started]), _sum([r.balance for r in started]),
        _sum([r.plan_harvest_value for r in period]), _sum([r.plan_lamp_cost for r in period]),
    )  # fmt: skip
    if totals.balance is None:
        causes = list(dict.fromkeys(c for r in started for c in r.causes))
        return Result(totals, ResultStatus.UNKNOWN, (), tuple(causes[:6]))
    return Result.estimated(totals, [note("finance.prices_carried")])


def _crop_values(engine: _Engine, year: int, month: int | None) -> Result[tuple[CropValue, ...]]:
    repo = engine.repo
    if repo is None:
        return Result.unknown(note("planning.no_repository"))
    plantings = {p.id: p for p in repo.list(Planting) if isinstance(p, Planting) and p.status is not PlantingStatus.CANCELLED}
    groups: dict[tuple[str, str | None], dict[str, Any]] = {}
    for harvest in repo.list(Harvest):
        if not isinstance(harvest, Harvest) or harvest.time is None or harvest.planting_id not in plantings:
            continue
        key = engine._key(harvest.time)  # noqa: SLF001
        if key[0] != year or (month is not None and key[1] != month) or harvest.time > engine.now:
            continue
        planting = plantings[harvest.planting_id]
        group = groups.setdefault((planting.crop_id, planting.variety), {"kg": 0.0, "pieces": 0, "value": 0.0, "price": None, "causes": []})
        weight = engine.piece_weight(planting.crop_id, planting.variety)
        if harvest.weight_kg is not None:
            group["kg"] += harvest.weight_kg
        elif harvest.piece_count is not None:
            group["pieces"] += harvest.piece_count
        else:
            continue
        carried = engine.price(planting.crop_id, planting.variety, *key)
        if carried is None:
            group["value"] = None
            group["causes"].append(note("finance.no_reference_price", crop_id=planting.crop_id))
            continue
        group["price"] = carried
        value, _converted, cause = _value(harvest.weight_kg, harvest.piece_count, carried, weight)
        if value is None:
            group["value"] = None
            group["causes"].append(cause)
        elif group["value"] is not None:
            group["value"] += value
    rows = tuple(
        CropValue(crop_id, variety, g["kg"], g["pieces"], g["value"], g["price"], tuple(dict.fromkeys(g["causes"])))
        for (crop_id, variety), g in sorted(groups.items(), key=lambda item: (item[0][0], item[0][1] or ""))
    )  # fmt: skip
    return Result.estimated(rows, [note("finance.prices_carried")])


def _cost_per_kg(year: int, period: list[FinanceMonth], month: int | None) -> Result[CostPerKgValue]:
    started = [r for r in period if r.state != "future"]
    kg = sum(r.harvest_kg for r in started)
    if kg <= 0:
        return Result.unknown(note("finance.no_harvest_kg"))
    spent: dict[str, float] = {}
    for row in started:
        for key, value in row.expenses.items():
            spent[key] = spent.get(key, 0.0) + value
    electricity = _sum([r.electricity_cost for r in started])
    water_events = _sum([r.water_cost for r in started])
    water = water_events + spent.get(ExpenseCategory.WATER.value, 0.0) if water_events is not None else None
    depreciation = _sum([r.depreciation for r in started])
    other = spent.get(ExpenseCategory.SUBSTRATE.value, 0.0) + spent.get(ExpenseCategory.OTHER.value, 0.0)
    parts = [electricity, water, depreciation]
    total = None if any(p is None for p in parts) else sum(p for p in parts if p is not None) + other + spent.get("fertilizer", 0.0) + spent.get("seeds", 0.0)
    value = CostPerKgValue(
        year, kg, total / kg if total is not None else None, electricity / kg if electricity is not None else None,
        water / kg if water is not None else None, spent.get("fertilizer", 0.0) / kg, spent.get("seeds", 0.0) / kg, other / kg,
        depreciation / kg if depreciation is not None else None,
    )  # fmt: skip
    assumptions = [note("finance.cost_per_kg_all_crops")]
    if month is not None:
        assumptions.append(note("finance.cost_per_kg_month"))
    if total is None:
        causes = list(dict.fromkeys(c for r in started for c in r.causes))
        return Result(value, ResultStatus.UNKNOWN, tuple(assumptions), tuple(causes[:6]) or (note("finance.cost_part_unknown"),))
    return Result.estimated(value, assumptions)

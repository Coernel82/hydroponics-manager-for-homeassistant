"""Financial planning (stage FIN): reference prices, the price index cache, expenses, investments, harvest uses, settings.

Money is in euro (the price index carries German consumer prices; a reference price is a price paid in a shop in euro).
Every amount is a user value; nothing here has a default amount. ``None`` = not set (never an invented number).
No Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from ..errors import ValidationFailed
from .common import Record

__all__ = [
    "PriceUnit",
    "PriceQuality",
    "PriceOrigin",
    "ReferencePrice",
    "PriceIndexValue",
    "ExpenseCategory",
    "Expense",
    "Investment",
    "HarvestUseKind",
    "HarvestUse",
    "FinanceSettings",
]


class PriceUnit(StrEnum):
    """What a reference price is paid for."""

    KG = "kg"
    PIECE = "piece"
    BUNCH = "bunch"


class PriceQuality(StrEnum):
    """Quality of the produce a reference price was paid for (owner decision 2026-11-05: organic by default)."""

    ORGANIC = "organic"
    CONVENTIONAL = "conventional"


class PriceOrigin(StrEnum):
    """Where a reference price comes from: the user's own receipt, or an Open Food Facts suggestion the user confirmed."""

    RECEIPT = "receipt"
    OPEN_FOOD_FACTS = "open_food_facts"


@dataclass(slots=True, kw_only=True)
class ReferencePrice(Record):
    """The user's own reference price of a crop (optionally of one variety), as paid on ``observed_on`` (global).

    A new receipt is a new record; old ones stay (history) and can be archived. The valuation takes the receipt nearest to
    the valuation month and carries it with the consumer price index (``core/price_index.py``).
    ``grams_per_bunch`` converts a bunch price to kg (``None`` = not given: a bunch price then values counted bunches only).
    """

    crop_id: str = ""
    variety: str | None = None
    price: float | None = None  # euro per unit
    unit: PriceUnit = PriceUnit.KG
    grams_per_bunch: float | None = None
    observed_on: date | None = None
    quality: PriceQuality = PriceQuality.ORGANIC
    shop: str = ""
    origin: PriceOrigin = PriceOrigin.RECEIPT
    #: For a confirmed Open Food Facts suggestion: what it was (median of how many reports, country, dates), as text.
    origin_note: str = ""
    note: str = ""

    def validate(self) -> None:
        """A price and a bunch weight must be above 0; a crop and a date are required."""
        if not self.crop_id:
            raise ValidationFailed("price_crop_missing")
        if self.price is None or not self.price > 0:
            raise ValidationFailed("value_not_positive", field="price", value=self.price)
        if self.grams_per_bunch is not None and not self.grams_per_bunch > 0:
            raise ValidationFailed("value_not_positive", field="grams_per_bunch", value=self.grams_per_bunch)
        if self.observed_on is None:
            raise ValidationFailed("price_date_missing")


@dataclass(slots=True, kw_only=True)
class PriceIndexValue(Record):
    """One cached value of a consumer price index series (global): Destatis statistic 61111, base 2020 = 100.

    ``code`` is the item or group code of the weighting pattern (10 or 5 digits, e.g. ``0117131100`` tomatoes). A value
    fetched again replaces the cached one (a cache, not history). ``source`` names the table it came from.
    """

    code: str = ""
    year: int = 0
    month: int = 0
    value: float | None = None
    fetched_at: datetime | None = None
    source: str = ""

    def validate(self) -> None:
        """Month 1..12, a positive value, an aware fetch time."""
        if not 1 <= self.month <= 12:  # noqa: PLR2004
            raise ValidationFailed("month_out_of_range", month=self.month)
        if self.value is None or not self.value > 0:
            raise ValidationFailed("value_not_positive", field="value", value=self.value)
        if self.fetched_at is not None and self.fetched_at.tzinfo is None:
            raise ValidationFailed("time_not_aware")


class ExpenseCategory(StrEnum):
    """Category of a running expense entered by the user. Electricity is computed (lamps, meters x price), not entered."""

    FERTILIZER = "fertilizer"
    SEEDS = "seeds"
    SUBSTRATE = "substrate"
    WATER = "water"
    OTHER = "other"


@dataclass(slots=True, kw_only=True)
class Expense(Record):
    """A running expense of a greenhouse entry: a purchase on ``spent_on`` for ``amount`` euro.

    ``linked_id`` optionally names what was bought (a fertilizer or a seed lot); ``quantity`` and ``quantity_unit`` what the
    amount bought (e.g. 2 packs). History: archived, never deleted.
    """

    category: ExpenseCategory = ExpenseCategory.OTHER
    spent_on: date | None = None
    amount: float | None = None
    linked_id: str | None = None
    quantity: float | None = None
    quantity_unit: str | None = None
    note: str = ""

    def validate(self) -> None:
        """An amount not below 0 and a date are required."""
        if self.amount is None or self.amount < 0:
            raise ValidationFailed("amount_negative", value=self.amount)
        if self.spent_on is None:
            raise ValidationFailed("expense_date_missing")
        if self.quantity is not None and not self.quantity > 0:
            raise ValidationFailed("value_not_positive", field="quantity", value=self.quantity)


@dataclass(slots=True, kw_only=True)
class Investment(Record):
    """A one-off investment (greenhouse, lamps, technology): price, purchase date and useful life (user values).

    Straight-line depreciation per month over ``useful_life_years``; ``None`` = not set (depreciation unknown).
    ``linked_id`` optionally names a facility record (a grow light, a heat system ...). History: archived, never deleted.
    """

    price: float | None = None
    purchased_on: date | None = None
    useful_life_years: float | None = None
    linked_id: str | None = None
    note: str = ""

    def validate(self) -> None:
        """Price not below 0, a purchase date, a useful life above 0 when given."""
        if self.price is None or self.price < 0:
            raise ValidationFailed("amount_negative", value=self.price)
        if self.purchased_on is None:
            raise ValidationFailed("investment_date_missing")
        if self.useful_life_years is not None and not self.useful_life_years > 0:
            raise ValidationFailed("value_not_positive", field="useful_life_years", value=self.useful_life_years)


class HarvestUseKind(StrEnum):
    """What happened to a part of the harvest that left the household."""

    SOLD = "sold"
    GIFTED = "gifted"


@dataclass(slots=True, kw_only=True)
class HarvestUse(Record):
    """A sold or gifted part of the harvest of a crop on ``used_on`` (optional records, owner decision 2026-11-05).

    Sold: ``revenue`` is the money received; it replaces the valued price of that amount in the returns. Gifted: listed,
    the value stays in the harvest value. Weight or count as the harvest was recorded.
    """

    used_on: date | None = None
    crop_id: str = ""
    variety: str | None = None
    kind: HarvestUseKind = HarvestUseKind.SOLD
    weight_kg: float | None = None
    piece_count: int | None = None
    revenue: float | None = None
    note: str = ""

    def validate(self) -> None:
        """A crop, a date, a weight or a count; nothing negative; revenue only for a sale."""
        if not self.crop_id:
            raise ValidationFailed("price_crop_missing")
        if self.used_on is None:
            raise ValidationFailed("expense_date_missing")
        if self.weight_kg is None and self.piece_count is None:
            raise ValidationFailed("harvest_use_amount_missing")
        for key, value in (("weight_kg", self.weight_kg), ("piece_count", self.piece_count), ("revenue", self.revenue)):
            if value is not None and value < 0:
                raise ValidationFailed("value_negative", field=key, value=value)
        if self.kind is HarvestUseKind.GIFTED and self.revenue is not None:
            raise ValidationFailed("harvest_use_gift_revenue")


@dataclass(slots=True, kw_only=True)
class FinanceSettings(Record):
    """Finance settings of a greenhouse entry (one record). ``None`` = not set: the labelled developer default applies
    (``core/finance_defaults.py``) or, for the water price, the water cost stays unknown."""

    water_price_per_m3: float | None = None  # euro per m3 (user value)
    price_recheck_months: int | None = None
    forecast_mean_days: int | None = None

    def validate(self) -> None:
        """Positive values."""
        if self.water_price_per_m3 is not None and self.water_price_per_m3 < 0:
            raise ValidationFailed("amount_negative", value=self.water_price_per_m3)
        for key, value in (("price_recheck_months", self.price_recheck_months), ("forecast_mean_days", self.forecast_mean_days)):
            if value is not None and not value > 0:
                raise ValidationFailed("value_not_positive", field=key, value=value)

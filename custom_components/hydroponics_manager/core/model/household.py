"""Household, demand, supply target and scenario (global objects).

Amounts per person and week in kg or pieces. ``None`` = unknown (never 0).
No Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from ..errors import ValidationFailed
from .common import EvidenceLevel, Record
from .crops import DemandUnit

__all__ = [
    "DemandPurpose",
    "DemandOrigin",
    "Person",
    "HouseholdPeriod",
    "Household",
    "Demand",
    "SupplyTarget",
    "Scenario",
]


class DemandPurpose(StrEnum):
    """Purpose of a demand."""

    FRESH_USE = "fresh_use"
    PRESERVING = "preserving"
    SHARING = "sharing"  # stage PR: grown to give away; a wanted surplus like preserving


class DemandOrigin(StrEnum):
    """Where a demand value comes from."""

    OWN_ENTRY = "own_entry"
    RULE_OF_THUMB = "rule_of_thumb"


@dataclass(slots=True, kw_only=True)
class Person:
    """Individual person with consumption factor (set by the user)."""

    name: str = ""
    consumption_factor: float = 1.0


@dataclass(slots=True, kw_only=True)
class HouseholdPeriod:
    """Period with a deviating number of persons (holiday, visitors); both days inclusive."""

    start: date | None = None
    end: date | None = None
    person_count: float | None = None
    note: str = ""

    def validate(self) -> None:
        """End must not be before start."""
        if self.start is not None and self.end is not None and self.end < self.start:
            raise ValidationFailed("period_end_before_start")


@dataclass(slots=True, kw_only=True)
class Household(Record):
    """Global, one per installation. Persons as a count or individually (the list wins)."""

    person_count: float | None = None
    persons: tuple[Person, ...] = ()
    periods: tuple[HouseholdPeriod, ...] = ()

    def effective_persons(self) -> float | None:
        """Consumption-weighted number of persons; None if unknown."""
        if self.persons:
            return sum(p.consumption_factor for p in self.persons)
        return self.person_count

    def validate(self) -> None:
        """Counts and factors must not be negative; periods must be ordered."""
        if self.person_count is not None and self.person_count < 0:
            raise ValidationFailed("value_negative", field="person_count", value=self.person_count)
        for person in self.persons:
            if person.consumption_factor < 0:
                raise ValidationFailed("value_negative", field="consumption_factor", value=person.consumption_factor)
        for period in self.periods:
            period.validate()


def _check_target(crop_id: str | None, category: str | None, months: tuple[int, ...]) -> None:
    if crop_id and category:
        raise ValidationFailed("crop_and_category_exclusive")
    for month in months:
        if not 1 <= month <= 12:  # noqa: PLR2004
            raise ValidationFailed("month_out_of_range", month=month)


@dataclass(slots=True, kw_only=True)
class Demand(Record):
    """Demand for a crop or a category (exactly one of both)."""

    crop_id: str | None = None
    category: str | None = None
    amount_per_person_per_week: float | None = None  # None = unknown
    unit: DemandUnit | None = None
    period_start: date | None = None
    period_end: date | None = None
    months: tuple[int, ...] = ()  # alternative to a period
    purpose: DemandPurpose = DemandPurpose.FRESH_USE
    origin: DemandOrigin | None = None
    evidence_level: EvidenceLevel = EvidenceLevel.UNSET  # for rule-of-thumb values

    def validate(self) -> None:
        """Crop/category exclusive, months valid, amount not negative."""
        _check_target(self.crop_id, self.category, self.months)
        if self.amount_per_person_per_week is not None and self.amount_per_person_per_week < 0:
            raise ValidationFailed("value_negative", field="amount_per_person_per_week")
        if self.period_start and self.period_end and self.period_end < self.period_start:
            raise ValidationFailed("period_end_before_start")


@dataclass(slots=True, kw_only=True)
class SupplyTarget(Record):
    """Supply target for a crop or a category. The household demand is computed, not stored."""

    crop_id: str | None = None
    category: str | None = None
    self_sufficiency_rate: float | None = None  # 0..1
    amount_per_week: float | None = None
    unit: DemandUnit | None = None
    period_start: date | None = None
    period_end: date | None = None
    months: tuple[int, ...] = ()
    surplus_tolerance: float | None = None  # fraction above the target, e.g. 0.2

    def validate(self) -> None:
        """Crop/category exclusive; rate within 0..1; values not negative."""
        _check_target(self.crop_id, self.category, self.months)
        rate = self.self_sufficiency_rate
        if rate is not None and not 0 <= rate <= 1:
            raise ValidationFailed("fraction_out_of_range", field="self_sufficiency_rate", value=rate)
        for key in ("amount_per_week", "surplus_tolerance"):
            value = getattr(self, key)
            if value is not None and value < 0:
                raise ValidationFailed("value_negative", field=key, value=value)


@dataclass(slots=True, kw_only=True)
class Scenario(Record):
    """Sandbox plan variant: copy of spots and plantings (ids) plus changes. Comparison values are computed."""

    spot_ids: tuple[str, ...] = ()
    planting_ids: tuple[str, ...] = ()
    planting_overrides: dict[str, dict[str, str]] = field(default_factory=dict)  # planting id -> field -> value

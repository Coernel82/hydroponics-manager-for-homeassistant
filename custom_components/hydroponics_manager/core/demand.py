"""Demand planning helpers (pure, no Home Assistant): per-capita suggestions and the portion calculator.

A suggestion per crop comes from the effective crop values (own value, else registry value with its source):
``demand_per_person_per_week`` (per-capita consumption, kg per person and week), ``portion_size`` (kg) and the
harvest months. Nothing is invented: a crop without a value has no suggestion, and without a person count the household
figures are unknown. The stored demand is always per person and week (module I multiplies by the persons of each day);
the household figure is shown only as a calculation.
"""

from __future__ import annotations

import calendar
from collections.abc import Iterable
from dataclasses import dataclass

from .crop_values import EffectiveCrop, FieldOrigin, effective_crops
from .repository import Repository
from .status import Result
from .texts import note

__all__ = ["DemandSuggestion", "PortionCalculation", "demand_suggestions", "portion_demand"]


@dataclass(frozen=True, slots=True)
class PortionCalculation:
    """Portion size x portions per week, per person; with persons and months the household amounts are added."""

    portion_kg: float
    portions_per_week: float
    kg_per_person_week: float
    persons: float | None
    kg_per_week: float | None  # household, None without persons
    months: tuple[int, ...]  # empty = the whole year
    weeks: float  # weeks of the chosen months in ``year``
    year: int
    kg_in_months: float | None  # household over the chosen months, None without persons


@dataclass(frozen=True, slots=True)
class DemandSuggestion:
    """What the registry (or an own value) suggests for one crop."""

    crop_id: str
    kg_per_person_week: float | None  # per-capita consumption
    per_capita: FieldOrigin | None
    kg_per_week: float | None  # for the household (persons x per-capita), None without persons
    portion_kg: float | None
    portion: FieldOrigin | None
    harvest_months: tuple[int, ...]  # empty = unknown
    harvest_months_origin: FieldOrigin | None


def _weeks(months: Iterable[int], year: int) -> float:
    chosen = sorted(set(months)) or list(range(1, 13))
    return sum(calendar.monthrange(year, m)[1] for m in chosen) / 7


def portion_demand(
    portion_kg: float, portions_per_week: float, persons: float | None, months: Iterable[int], year: int
) -> Result[PortionCalculation]:
    """Compute the demand of a portion habit: portion x portions per week per person, then x persons and x weeks.

    ``months`` empty means the whole year; the weeks are the days of the chosen months of ``year`` / 7.
    """
    chosen = tuple(sorted(set(months)))
    if portion_kg < 0 or portions_per_week < 0 or (persons is not None and persons < 0):
        return Result.unknown(note("misc.portion_frequency_persons_must_not"))
    if any(not 1 <= m <= 12 for m in chosen):  # noqa: PLR2004
        return Result.unknown(note("misc.months_must_1_12"))
    per_person = portion_kg * portions_per_week
    weeks = _weeks(chosen, year)
    per_week = None if persons is None else per_person * persons
    total = None if per_week is None else per_week * weeks
    value = PortionCalculation(portion_kg, portions_per_week, per_person, persons, per_week, chosen, weeks, year, total)
    notes = [note("misc.weeks_days_chosen_months_7")]
    if persons is None:
        return Result.estimated(value, [*notes, note("misc.no_person_count_only_amount")])
    return Result.estimated(value, notes)


def _suggestion(effective: EffectiveCrop, persons: float | None) -> DemandSuggestion:
    crop = effective.crop
    origins = effective.origins
    per_capita = crop.demand_per_person_per_week
    return DemandSuggestion(
        crop_id=crop.id,
        kg_per_person_week=per_capita,
        per_capita=origins.get("demand_per_person_per_week"),
        kg_per_week=None if per_capita is None or persons is None else per_capita * persons,
        portion_kg=crop.portion_size,
        portion=origins.get("portion_size"),
        harvest_months=crop.seasonal.harvest_months,
        harvest_months_origin=origins.get("seasonal.harvest_months"),
    )


def demand_suggestions(
    repo: Repository, persons: float | None, crop_ids: Iterable[str] | None = None
) -> Result[tuple[DemandSuggestion, ...]]:
    """Suggestions for the active crops (or the given ones). Estimated; the household figures need ``persons``."""
    if persons is not None and persons < 0:
        return Result.unknown(note("misc.number_persons_must_not_negative"))
    effective = effective_crops(repo)
    wanted = list(crop_ids) if crop_ids is not None else list(effective)
    missing = [c for c in wanted if c not in effective]
    if missing:
        return Result.unknown(note("assistant.crop_not_found", crop_id=missing[0]))
    items = tuple(_suggestion(effective[c], persons) for c in wanted)
    notes = [
        note("misc.per_capita_values_consumption_not"),
        note("misc.stored_demand_per_person_week"),
    ]
    if persons is None:
        notes.append(note("misc.no_person_count_household_figures"))
    return Result.estimated(items, notes)

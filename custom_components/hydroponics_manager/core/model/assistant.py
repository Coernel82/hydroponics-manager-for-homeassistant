"""Planting assistant records (work package W2): the user's wishes, the accepted plan and the confirmed steps.

All three are global (household-wide, developer decision 20). The quantity of a wish lives in its ``Demand`` record, so
the forecast, the supply gaps, the rotation and the supply breakdown of module B count it like any other demand. The
plan stores only what the user accepted (crop, variety, growing system, propagation, sets with their slot bookings);
its steps are derived from it on every read (``core/assistant/steps.py``). Archived, never deleted.
No Home Assistant imports. ``None`` = not set (unknown, never a silent default).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from ..errors import ValidationFailed
from .common import Record
from .crops import GrowingSystem, PropagationMethod

__all__ = [
    "AssistantPlan",
    "AssistantStepDone",
    "AssistantWish",
    "ClimateCheckSettings",
    "NutrientCompromiseSettings",
    "PlanItem",
    "PlanSet",
    "SlotBooking",
]


@dataclass(slots=True, kw_only=True)
class AssistantWish(Record):
    """What the user wants to eat: a crop, its demand (amount and months in ``demand_id``) and optional own choices.

    Own choices win over what the assistant would choose; ``None`` lets the assistant choose from the registry (and
    report unknown where the registry has nothing): ``variety_id``, ``growing_system``, ``propagation``,
    ``plants_per_slot`` (plants per planting position) and ``plant_count`` (plants per set, for a crop whose yield is
    not known).
    """

    crop_id: str = ""
    demand_id: str = ""
    variety_id: str | None = None
    growing_system: GrowingSystem | None = None
    propagation: PropagationMethod | None = None
    plants_per_slot: float | None = None
    plant_count: int | None = None

    def validate(self) -> None:
        """A wish names its crop and its demand; own counts are positive."""
        if not self.crop_id or not self.demand_id:
            raise ValidationFailed("assistant_wish_incomplete")
        if self.plants_per_slot is not None and self.plants_per_slot <= 0:
            raise ValidationFailed("value_not_positive", field="plants_per_slot", value=self.plants_per_slot)
        if self.plant_count is not None and self.plant_count <= 0:
            raise ValidationFailed("value_not_positive", field="plant_count", value=self.plant_count)


@dataclass(slots=True, kw_only=True)
class SlotBooking:
    """One slot of a set: the greenhouse entry, the slot, the plants in it and the planting once it is created.

    ``planting_id`` ``None``: the slot is still held by an earlier planting; the planting is created when the slot is
    free (``book_pending``) or when the start step is confirmed.
    """

    entry_id: str = ""
    slot_id: str = ""
    plant_count: int | None = None
    planting_id: str | None = None


@dataclass(slots=True, kw_only=True)
class PlanSet:
    """One sowing or planting of a plan item (several sets = succession), with its planned dates.

    ``start`` is the start in the slot (sowing in the slot, or planting a young plant); ``sow`` is a sowing outside
    the plan's slots (raising before planting out), ``None`` if there is none or it is not known.
    """

    index: int = 0
    start: datetime | None = None
    start_event: str | None = None  # "sowing" or "transplanting" (see ``core/planting_plan.START_KINDS``)
    sow: datetime | None = None
    first_harvest: datetime | None = None
    end: datetime | None = None
    plant_count: int | None = None
    bookings: tuple[SlotBooking, ...] = ()


@dataclass(slots=True, kw_only=True)
class PlanItem:
    """The plan for one wish: what the assistant chose (or the user set) and the sets."""

    wish_id: str = ""
    crop_id: str = ""
    variety_id: str | None = None
    growing_system: GrowingSystem | None = None
    propagation: PropagationMethod | None = None
    plants_per_slot: float | None = None
    perennial: bool = False
    support: bool = False
    sets: tuple[PlanSet, ...] = ()


@dataclass(slots=True, kw_only=True)
class AssistantPlan(Record):
    """An accepted plan. One active plan per household; a replaced plan is archived (never deleted)."""

    accepted_at: datetime | None = None
    start: date | None = None  # first day of the plan (local)
    registry_version: str | None = None
    items: tuple[PlanItem, ...] = ()


@dataclass(slots=True, kw_only=True)
class AssistantStepDone(Record):
    """A step of a plan confirmed as done, also back-dated (``done_at``). Recurring steps get one record per round."""

    plan_id: str = ""
    step_key: str = ""
    done_at: datetime | None = None
    recorded_at: datetime | None = None


@dataclass(slots=True, kw_only=True)
class ClimateCheckSettings(Record):
    """The user's own values for the climate check of the assistant (stage W3-F2); ``None`` = the developer default of
    ``core/climate_check.CLIMATE_DEFAULTS`` applies. One record per household (global)."""

    years: int | None = None
    refresh_days: int | None = None
    window_days: int | None = None
    cold_percentile: float | None = None
    young_plant_days: int | None = None
    forecast_days: int | None = None
    germination_days: int | None = None
    # stage W3-F3: the hourly model
    radiation_percentile: float | None = None
    spin_up_days: int | None = None
    vent_default_c: float | None = None
    growth_info_days: int | None = None
    albedo: float | None = None

    def overrides(self) -> dict[str, float | int]:
        """The values that are set."""
        names = (
            "years", "refresh_days", "window_days", "cold_percentile", "young_plant_days", "forecast_days", "germination_days",
            "radiation_percentile", "spin_up_days", "vent_default_c", "growth_info_days", "albedo",
        )  # fmt: skip
        return {n: getattr(self, n) for n in names if getattr(self, n) is not None}


@dataclass(slots=True, kw_only=True)
class NutrientCompromiseSettings(Record):
    """The user's own limit for a strong nutrient compromise (stage NC); ``None`` = the developer default of
    ``core/nutrient_compromise.STRONG_COMPROMISE_PERCENT`` applies. One record per household (global)."""

    strong_percent: float | None = None
    #: The worst deviation above which the plant probably does not tolerate the compromise (stage NC, ``NOT_TOLERATED_PERCENT``).
    not_tolerated_percent: float | None = None
    #: Stage Q (owner decision 2026-11-05): the pH limits in pH units outside a crop's range; ``None`` = the developer defaults
    #: ``PH_STRONG_UNITS`` / ``PH_NOT_TOLERATED_UNITS`` of ``core/nutrient_compromise.py`` apply.
    ph_strong_units: float | None = None
    ph_not_tolerated_units: float | None = None
    #: Stage TC: the worst deviation (K) of a crop from its optimum temperature range above which the temperature compromise of a
    #: greenhouse is strong; ``None`` = the developer default ``STRONG_COMPROMISE_KELVIN`` of ``core/temperature_compromise.py``.
    temperature_strong_kelvin: float | None = None

    def validate(self) -> None:
        """The limits are positive (percentages, pH units)."""
        for field_name in ("strong_percent", "not_tolerated_percent", "ph_strong_units", "ph_not_tolerated_units", "temperature_strong_kelvin"):
            value = getattr(self, field_name)
            if value is not None and value <= 0:
                raise ValidationFailed("value_not_positive", field=field_name, value=value)

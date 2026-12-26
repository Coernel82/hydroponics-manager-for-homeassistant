"""Plantings, events, occupancies, harvests, yield estimates and seed lots.

Mass in kg, times timezone-aware. Current phase and current slot are computed, not stored.
No Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from ..errors import ValidationFailed
from .common import EventOrigin, Record

__all__ = [
    "PlantingStatus",
    "PlantingEventKind",
    "HarvestKind",
    "HarvestRecording",
    "SeedQuantityUnit",
    "Planting",
    "PlantingEvent",
    "Occupancy",
    "Harvest",
    "YieldEstimate",
    "SeedLot",
]


class PlantingStatus(StrEnum):
    """Lifecycle status of a planting (values are an assumption, see report)."""

    PLANNED = "planned"
    ACTIVE = "active"
    ENDED = "ended"
    CANCELLED = "cancelled"


class PlantingEventKind(StrEnum):
    """Kind of planting event."""

    SOWING = "sowing"
    GERMINATION = "germination"
    TRANSPLANTING = "transplanting"
    PHASE_CHANGE = "phase_change"
    END = "end"


class HarvestKind(StrEnum):
    """Partial or final harvest."""

    PARTIAL = "partial"
    FINAL = "final"


class HarvestRecording(StrEnum):
    """How a harvest was recorded (both are measurements)."""

    WEIGHED = "weighed"
    COUNTED = "counted"


class SeedQuantityUnit(StrEnum):
    """Unit of a seed lot quantity."""

    SEEDS = "seeds"
    GRAMS = "g"


@dataclass(slots=True, kw_only=True)
class Planting(Record):
    """Planting. Planned dates are separate from actual events (see PlantingEvent).

    ``start_event`` says what the start in the first slot is: ``SOWING`` (sown there) or ``TRANSPLANTING`` (a young
    plant is planted out there); ``None`` = not stated (plantings of older versions), then no start event is written.
    ``direct_sowing`` (with ``SOWING``): sown in the final slot, so no transplanting is planned (developer decision 16).

    Status ``PLANNED`` with a start that has passed means "waiting for confirmation": the start counts only once the
    user confirms it (owner decision, see ``core/planting_plan.py``); nothing flips it automatically.
    """

    crop_id: str = ""
    variety: str | None = None
    plant_count: int | None = None
    status: PlantingStatus = PlantingStatus.PLANNED
    registry_version: str | None = None  # registry version at creation
    planned_sowing: datetime | None = None
    planned_transplanting: datetime | None = None
    planned_first_harvest: datetime | None = None
    planned_end: datetime | None = None
    start_event: PlantingEventKind | None = None
    direct_sowing: bool = False

    def validate(self) -> None:
        """Plant count must not be negative."""
        if self.plant_count is not None and self.plant_count < 0:
            raise ValidationFailed("value_negative", field="plant_count", value=self.plant_count)


@dataclass(slots=True, kw_only=True)
class PlantingEvent(Record):
    """Event of a planting, planned or actual."""

    planting_id: str = ""
    kind: PlantingEventKind = PlantingEventKind.SOWING
    time: datetime | None = None
    origin: EventOrigin = EventOrigin.ACTUAL
    phase_id: str | None = None  # for phase changes
    note: str = ""


@dataclass(slots=True, kw_only=True)
class Occupancy(Record):
    """Slot occupied by a planting during the half-open interval [start, end); end None = open."""

    slot_id: str = ""
    planting_id: str = ""
    start: datetime | None = None
    end: datetime | None = None

    def validate(self) -> None:
        """End must be after start."""
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ValidationFailed("occupancy_end_not_after_start")

    def contains(self, moment: datetime) -> bool:
        """True if ``moment`` lies in [start, end)."""
        if self.start is None or moment < self.start:
            return False
        return self.end is None or moment < self.end

    def overlaps(self, other: Occupancy) -> bool:
        """True if both intervals overlap (same slot is checked by the caller)."""
        if self.start is None or other.start is None:
            return False
        self_before_other = self.end is not None and self.end <= other.start
        other_before_self = other.end is not None and other.end <= self.start
        return not (self_before_other or other_before_self)


@dataclass(slots=True, kw_only=True)
class Harvest(Record):
    """Harvest event (a measurement)."""

    time: datetime | None = None
    planting_id: str = ""
    kind: HarvestKind = HarvestKind.PARTIAL
    weight_kg: float | None = None
    piece_count: int | None = None
    recording: HarvestRecording | None = None

    def validate(self) -> None:
        """Weight and piece count must not be negative."""
        if self.weight_kg is not None and self.weight_kg < 0:
            raise ValidationFailed("value_negative", field="weight_kg", value=self.weight_kg)
        if self.piece_count is not None and self.piece_count < 0:
            raise ValidationFailed("value_negative", field="piece_count", value=self.piece_count)


@dataclass(slots=True, kw_only=True)
class YieldEstimate(Record):
    """Estimated total yield of a planting. One per planting; never a measurement."""

    planting_id: str = ""
    estimated_total_yield_kg: float | None = None
    registry_version: str | None = None


@dataclass(slots=True, kw_only=True)
class SeedLot(Record):
    """Seed lot."""

    crop_id: str = ""
    variety: str | None = None
    quantity: float | None = None
    quantity_unit: SeedQuantityUnit | None = None
    purchased_on: date | None = None
    origin: str = ""
    price: float | None = None  # in the currency of the HA configuration
    germination_test_on: date | None = None
    germination_rate: float | None = None  # 0..1

    def validate(self) -> None:
        """Germination rate must be within 0..1."""
        if self.germination_rate is not None and not 0 <= self.germination_rate <= 1:
            raise ValidationFailed("fraction_out_of_range", field="germination_rate", value=self.germination_rate)

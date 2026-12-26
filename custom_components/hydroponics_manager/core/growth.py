"""Vertical growth space over time (pure, no Home Assistant imports).

A crop gives a step function of its growth height over the plant age: one segment per sequential phase that has a
``growth_height_m``. Without any phase height the crop-level ``growth_height_m`` is one segment for the whole stay.
The plant age counts in days from the start of the first occupancy of the planting (assumption: the phase clock
starts when the planting enters its first slot). ``None`` height = unknown, never "needs no space".
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from dataclasses import replace

from .model.crops import Crop, CropVariety, PhaseArrangement
from .texts import note

__all__ = ["HeightSegment", "apply_variety", "height_segments", "reached_interval", "segment_slices"]


@dataclass(frozen=True, slots=True)
class HeightSegment:
    """Growth height ``height_m`` (signed, ``None`` = unknown) from plant age ``from_day`` to ``to_day`` (None = open)."""

    from_day: float
    to_day: float | None
    height_m: float | None
    phase_name: str = ""


def apply_variety(crop: Crop, variety: CropVariety | None) -> Crop:
    """Return the crop with the growth values of ``variety``: its phases if any has a height, else its flat height.

    A variety that states neither leaves the crop values in force (the crop is the default for its varieties).
    """
    if variety is None or variety.crop_id != crop.id:
        return crop
    if any(p.growth_height_m is not None for p in variety.phases):
        return replace(crop, phases=variety.phases, growth_height_m=None)
    if variety.growth_height_m is not None:
        return replace(crop, phases=(), growth_height_m=variety.growth_height_m)
    return crop


def height_segments(crop: Crop) -> tuple[tuple[HeightSegment, ...], list[str]]:
    """Return the height segments of a crop and the assumptions made to build them.

    If any sequential phase sets a height, the phases give the segments and the crop-level height is not used. A phase
    without height is an unknown segment. A phase without duration is open-ended and ends the list. The last known
    height is not carried beyond the phases: after the last finite phase the height is unknown again.
    """
    phases = [p for p in crop.phases if p.arrangement is PhaseArrangement.SEQUENTIAL]
    if not any(p.growth_height_m is not None for p in phases):
        return (HeightSegment(0.0, None, crop.growth_height_m),), []
    assumptions = [note("misc.phase_clock_starts_when_planting")]
    if len(phases) != len(crop.phases):
        assumptions.append(note("misc.parallel_phases_not_used_growth"))
    segments: list[HeightSegment] = []
    day = 0.0
    for phase in phases:
        if phase.duration_days is None:
            segments.append(HeightSegment(day, None, phase.growth_height_m, phase.name))
            return tuple(segments), assumptions
        segments.append(HeightSegment(day, day + phase.duration_days, phase.growth_height_m, phase.name))
        day += phase.duration_days
    segments.append(HeightSegment(day, None, None, ""))  # after the last phase: unknown
    return tuple(segments), assumptions


def reached_interval(z: float, height_m: float) -> tuple[float, float]:
    """Return ``(low, high)`` of the heights a plant at slot height ``z`` occupies (down for a negative height)."""
    return (min(z, z + height_m), max(z, z + height_m))


@dataclass(frozen=True, slots=True)
class Slice:
    """A time slice in days from a reference with the height of every planting in it."""

    start: float
    end: float
    heights: tuple[float | None, ...]


def segment_slices(
    stays: Sequence[tuple[Sequence[HeightSegment], datetime, datetime | None, datetime]], reference: datetime
) -> list[Slice]:
    """Cut the common time of several plantings into slices with constant heights.

    Each stay is ``(segments, age_start, stay_end, stay_start)``: the plant age counts from ``age_start``, the planting
    is in the slot from ``stay_start`` to ``stay_end`` (None = open). Times are returned in days from ``reference``;
    only the common window of all stays is cut. A planting outside its segments has an unknown height.
    """

    def day(moment: datetime) -> float:
        return (moment - reference).total_seconds() / 86400

    window_start = max(day(s[3]) for s in stays)
    window_end = min((day(s[2]) if s[2] is not None else math.inf) for s in stays)
    if window_start >= window_end:
        return []
    cuts = {window_start, window_end}
    for segments, age_start, _, _ in stays:
        for seg in segments:
            for edge in (seg.from_day, seg.to_day):
                if edge is not None:
                    point = day(age_start) + edge
                    if window_start < point < window_end:
                        cuts.add(point)
    ordered = sorted(cuts)
    slices = []
    for begin, end in zip(ordered, ordered[1:], strict=False):
        heights: list[float | None] = []
        for segments, age_start, _, _ in stays:
            age = begin - day(age_start)
            heights.append(next((s.height_m for s in segments if s.from_day <= age and (s.to_day is None or age < s.to_day)), None))
        slices.append(Slice(begin, end, tuple(heights)))
    return slices

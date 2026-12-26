"""Pure helpers for the daylight DLI of module E: hourly bins, sensor integration, irradiance to PPFD. No Home Assistant imports.

All times are timezone-aware; bins are consecutive hours counted from the start of the (local) day ``day_start`` and
clipped to the requested window, so a day with a daylight saving change has 23 or 25 bins. PPFD is in umol/m2/s, a bin
integral in umol/m2 (DLI in mol/m2/d = sum of the integrals / 1e6).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from .interfaces import SeriesPoint

__all__ = [
    "SECONDS_PER_HOUR",
    "Bin",
    "estimate_bins",
    "hour_edges",
    "irradiance_to_ppfd",
    "sensor_bins",
    "summarise",
]

SECONDS_PER_HOUR = 3600.0
_UMOL_PER_MOL = 1e6


@dataclass(frozen=True, slots=True)
class Bin:
    """One (partial) hour: mean PPFD over the covered part and the integral; ``covered_s`` < ``seconds`` is a data gap."""

    start: datetime
    end: datetime
    mean_ppfd: float | None  # umol/m2/s over the covered part; None = no data
    integral_umol_m2: float
    covered_s: float

    @property
    def seconds(self) -> float:
        """Length of the bin in seconds."""
        return (self.end - self.start).total_seconds()


def hour_edges(day_start: datetime, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Return the hour bins (counted from ``day_start``) clipped to ``[start, end)``."""
    edges: list[tuple[datetime, datetime]] = []
    if end <= start:
        return edges
    k = max(0, math.floor((start - day_start).total_seconds() / SECONDS_PER_HOUR))
    while True:
        lo = day_start + timedelta(hours=k)
        hi = lo + timedelta(hours=1)
        if lo >= end:
            break
        edges.append((max(lo, start), min(hi, end)))
        k += 1
    return edges


def irradiance_to_ppfd(watt_m2: float, par_fraction: float, umol_per_j: float, transmission: float) -> float:
    """PPFD in umol/m2/s under the glazing from a global (shortwave) irradiance in W/m2."""
    return watt_m2 * par_fraction * umol_per_j * transmission


def sensor_bins(
    points: Iterable[SeriesPoint],
    edges: Sequence[tuple[datetime, datetime]],
    *,
    hold_s: float,
    valid_min: float | None,
    valid_max: float | None,
    scale: float = 1.0,
) -> list[Bin]:
    """Integrate a sample-and-hold sensor series over ``edges``.

    A reading holds until the next reading. A positive reading older than ``hold_s`` is not assumed to still hold (the
    rest is a gap); a zero reading holds without limit because change-only sources stay silent all night. Non-finite or
    implausible readings (outside ``valid_min``..``valid_max``) end the hold and leave a gap. Time before the first
    reading is a gap. Gaps contribute nothing, so the DLI of a gapped series is a lower bound. ``scale`` converts the
    reading to PPFD (1 for PAR, the lux factor for illuminance).
    """
    if not edges:
        return []
    window_start, window_end = edges[0][0], edges[-1][1]
    ordered = sorted(points, key=lambda p: p.time)
    integral = [0.0] * len(edges)
    covered = [0.0] * len(edges)
    for i, point in enumerate(ordered):
        if point.time >= window_end:
            break
        nxt = ordered[i + 1].time if i + 1 < len(ordered) else window_end
        if nxt <= window_start:
            continue
        value = point.value
        if not math.isfinite(value) or (valid_min is not None and value < valid_min) or (valid_max is not None and value > valid_max):
            continue
        seg_start = max(point.time, window_start)
        seg_end = min(nxt, window_end)
        if value > 0:
            seg_end = min(seg_end, point.time + timedelta(seconds=hold_s))
        if seg_end <= seg_start:
            continue
        for k, (lo, hi) in enumerate(edges):
            overlap = (min(hi, seg_end) - max(lo, seg_start)).total_seconds()
            if overlap > 0:
                integral[k] += value * scale * overlap
                covered[k] += overlap
    bins: list[Bin] = []
    for k, (lo, hi) in enumerate(edges):
        mean = integral[k] / covered[k] if covered[k] > 0 else None
        bins.append(Bin(lo, hi, mean, integral[k], min(covered[k], (hi - lo).total_seconds())))
    return bins


def estimate_bins(
    ppfd_by_hour_end: dict[datetime, float],
    day_start: datetime,
    edges: Sequence[tuple[datetime, datetime]],
) -> list[Bin]:
    """Build bins from hourly mean PPFD values keyed by the end time of their hour (as the forecast source delivers).

    A bin takes the value whose hour end lies in ``(hour start, hour end]`` of the bin's hour; a bin without a value
    has no data (gap).
    """
    by_index: dict[int, float] = {}
    for end, value in ppfd_by_hour_end.items():
        by_index[math.ceil((end - day_start).total_seconds() / SECONDS_PER_HOUR) - 1] = value
    bins: list[Bin] = []
    for lo, hi in edges:
        k = math.floor((lo - day_start).total_seconds() / SECONDS_PER_HOUR)
        value = by_index.get(k)
        seconds = (hi - lo).total_seconds()
        if value is None:
            bins.append(Bin(lo, hi, None, 0.0, 0.0))
        else:
            bins.append(Bin(lo, hi, value, value * seconds, seconds))
    return bins


def summarise(bins: Iterable[Bin]) -> tuple[float, float, float]:
    """Return ``(dli_mol_m2, covered_hours, gap_hours)`` of the bins."""
    total = covered = span = 0.0
    for b in bins:
        total += b.integral_umol_m2
        covered += b.covered_s
        span += b.seconds
    return total / _UMOL_PER_MOL, covered / SECONDS_PER_HOUR, (span - covered) / SECONDS_PER_HOUR

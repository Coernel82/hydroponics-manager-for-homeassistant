"""Pure calculation cores of module L (plain Python, no numpy, no Home Assistant).

Adapted from the maintainer's earlier projects (collector characteristic, greenhouse demand balance, storage):
EN ISO 9806 quasi-steady-state efficiency and a simple steady-state heat balance. Every parameter is an
argument; nothing here carries a default for a physical value (no invented numbers).
Units: W, W/m2, m2, degC, K, kWh, l. Time steps are hourly unless a step length is given.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

#: Physical constants of water (textbook values, not installation data).
WATER_SPECIFIC_HEAT_J_PER_KG_K = 4186.0
WATER_DENSITY_KG_PER_L = 1.0
_J_PER_KWH = 3.6e6


def collector_power_per_m2(
    eta0: float, a1: float, a2: float, irradiance_w_m2: float, mean_temp_c: float, ambient_temp_c: float
) -> float:
    """Return useful collector power per aperture m2 (W/m2): ``eta0*G - a1*dT - a2*dT^2``, never negative.

    Without irradiance there is no yield (the loss terms do not produce negative yield here).
    """
    if irradiance_w_m2 <= 0.0:
        return 0.0
    d_t = mean_temp_c - ambient_temp_c
    return max(0.0, eta0 * irradiance_w_m2 - a1 * d_t - a2 * d_t * d_t)


def collector_energy_kwh(
    eta0: float,
    a1: float,
    a2: float,
    area_m2: float,
    irradiance_w_m2: Sequence[float],
    mean_temp_c: float,
    ambient_temp_c: float,
    step_hours: float = 1.0,
) -> float:
    """Return collector heat (kWh) over a series of POA irradiance values with constant temperatures."""
    watts = sum(
        collector_power_per_m2(eta0, a1, a2, g, mean_temp_c, ambient_temp_c) for g in irradiance_w_m2
    )
    return watts * area_m2 * step_hours / 1000.0


def glazing_solar_gain_w(irradiance_w_m2: float, glazed_area_m2: float, transmittance: float) -> float:
    """Return solar gain through glazing (W): irradiance on the surface plane times area times g value."""
    return max(0.0, irradiance_w_m2) * glazed_area_m2 * transmittance


def heat_demand_kwh(
    ua_w_per_k: float,
    setpoint_c: float,
    outdoor_temps_c: Sequence[float],
    solar_gains_w: Sequence[float],
    step_hours: float = 1.0,
) -> float:
    """Return heat demand (kWh): per step ``max(UA*(setpoint-outdoor) - solar gain, 0)``.

    Both series must have the same length (checked by the caller via ``ValueError`` here).
    """
    if len(outdoor_temps_c) != len(solar_gains_w):
        msg = "outdoor temperature and solar gain series differ in length"
        raise ValueError(msg)
    watts = sum(
        max(ua_w_per_k * max(setpoint_c - t_out, 0.0) - gain, 0.0)
        for t_out, gain in zip(outdoor_temps_c, solar_gains_w, strict=True)
    )
    return watts * step_hours / 1000.0


@dataclass(frozen=True, slots=True)
class DemandEntry:
    """One consumer in a priority distribution (lower priority number = served first)."""

    consumer_id: str
    priority: int
    demand_kwh: float


def distribute_by_priority(
    available_kwh: float, entries: Sequence[DemandEntry]
) -> tuple[dict[str, float], dict[str, float]]:
    """Serve consumers in priority order (ties by id); return ``(allocated, uncovered)`` per consumer id."""
    remaining = max(available_kwh, 0.0)
    allocated: dict[str, float] = {}
    uncovered: dict[str, float] = {}
    for entry in sorted(entries, key=lambda e: (e.priority, e.consumer_id)):
        demand = max(entry.demand_kwh, 0.0)
        given = min(remaining, demand)
        remaining -= given
        allocated[entry.consumer_id] = given
        uncovered[entry.consumer_id] = demand - given
    return allocated, uncovered


def storage_heat_content_kwh(volume_l: float, temp_c: float, reference_temp_c: float) -> float:
    """Return usable heat (kWh) of a water storage above a reference temperature (never negative)."""
    d_t = max(temp_c - reference_temp_c, 0.0)
    return volume_l * WATER_DENSITY_KG_PER_L * WATER_SPECIFIC_HEAT_J_PER_KG_K * d_t / _J_PER_KWH


def storage_loss_kwh(loss_coefficient_w_per_k: float, storage_temp_c: float, ambient_temp_c: float, hours: float) -> float:
    """Return standing loss (kWh) of a storage with a lumped loss coefficient (W/K)."""
    return loss_coefficient_w_per_k * (storage_temp_c - ambient_temp_c) * hours / 1000.0


# -- stage HS: incidence angle modifier, shading by the horizon, measured series and meters -------------------------------------


def incidence_angles(
    sun_azimuth_deg: float, sun_elevation_deg: float, array_azimuth_deg: float, array_tilt_deg: float
) -> tuple[float, float, float]:
    """Return ``(cos of the incidence angle, theta_L, theta_T)`` of the direct beam on a tilted plane (angles in deg).

    Compass angles (0 = north, clockwise). The longitudinal plane is the plane of the surface normal and the slope
    direction (up the slope), the transversal plane the one of the normal and the horizontal edge: the collector axis
    is taken along the slope, because the model stores no tube direction (an assumption the yield result names).
    ``theta_L`` / ``theta_T`` are the angles between the normal and the projection of the sun ray into those planes.
    """
    az, el = math.radians(sun_azimuth_deg), math.radians(sun_elevation_deg)
    a, t = math.radians(array_azimuth_deg), math.radians(array_tilt_deg)
    sun = (math.cos(el) * math.sin(az), math.cos(el) * math.cos(az), math.sin(el))  # east, north, up
    normal = (math.sin(t) * math.sin(a), math.sin(t) * math.cos(a), math.cos(t))
    slope = (-math.cos(t) * math.sin(a), -math.cos(t) * math.cos(a), math.sin(t))
    edge = (math.cos(a), -math.sin(a), 0.0)

    def dot(u: tuple[float, float, float], v: tuple[float, float, float]) -> float:
        return u[0] * v[0] + u[1] * v[1] + u[2] * v[2]

    cos_incidence = dot(sun, normal)
    theta_l = abs(math.degrees(math.atan2(dot(sun, slope), cos_incidence)))
    theta_t = abs(math.degrees(math.atan2(dot(sun, edge), cos_incidence)))
    return cos_incidence, theta_l, theta_t


def _bracket(values: Sequence[float], x: float) -> tuple[int, int, float]:
    """Indices around ``x`` (clamped to the range of ``values``, ascending) and the weight of the upper one."""
    if len(values) == 1 or x <= values[0]:
        return 0, 0, 0.0
    if x >= values[-1]:
        return len(values) - 1, len(values) - 1, 0.0
    upper = next(i for i, v in enumerate(values) if v >= x)
    lower = upper - 1
    return lower, upper, (x - values[lower]) / (values[upper] - values[lower])


def biaxial_table_modifier(points: Sequence[tuple[float, float, float]], theta_l: float, theta_t: float) -> float | None:
    """Bilinear interpolation in a complete grid of ``(theta_L, theta_T, factor)`` points; ``None`` if the grid has gaps.

    Outside the table the nearest edge value is used (no extrapolation). The caller says so in its assumptions.
    """
    ls = sorted({p[0] for p in points})
    ts = sorted({p[1] for p in points})
    grid = {(p[0], p[1]): p[2] for p in points}
    if not points or len(grid) != len(ls) * len(ts):
        return None
    i0, i1, wl = _bracket(ls, theta_l)
    j0, j1, wt = _bracket(ts, theta_t)
    low = grid[ls[i0], ts[j0]] * (1 - wt) + grid[ls[i0], ts[j1]] * wt
    high = grid[ls[i1], ts[j0]] * (1 - wt) + grid[ls[i1], ts[j1]] * wt
    return low * (1 - wl) + high * wl


def collector_power_split_per_m2(
    eta0: float, a1: float, a2: float, beam_w_m2: float, diffuse_w_m2: float, beam_modifier: float, diffuse_modifier: float,
    mean_temp_c: float, ambient_temp_c: float,
) -> float:
    """Useful power per aperture m2 (W/m2): ``eta0*(Kb*Gb + Kd*Gd) - a1*dT - a2*dT^2``, never negative.

    The loss terms use the temperature difference only, as in EN ISO 9806; without irradiance there is no yield.
    """
    if beam_w_m2 + diffuse_w_m2 <= 0.0:
        return 0.0
    d_t = mean_temp_c - ambient_temp_c
    return max(0.0, eta0 * (beam_modifier * beam_w_m2 + diffuse_modifier * diffuse_w_m2) - a1 * d_t - a2 * d_t * d_t)


def window_mean(points: Sequence[tuple[datetime, float]], start: datetime, end: datetime) -> float | None:
    """Time-weighted mean of a step series (each value holds until the next point) over ``[start, end]``.

    ``None`` when no value is in force at ``start`` (nothing carried in): a part of the window without a value is never
    filled. ``points`` must be sorted by time.
    """
    if end <= start:
        return None
    value: float | None = None
    for stamp, v in points:
        if stamp <= start:
            value = v
    if value is None:
        return None
    total = 0.0
    cursor = start
    for stamp, v in points:
        if stamp <= start or stamp >= end:
            continue
        total += value * (stamp - cursor).total_seconds()
        cursor, value = stamp, v
    total += value * (end - cursor).total_seconds()
    return total / (end - start).total_seconds()


def meter_energy_kwh(values: Sequence[float]) -> tuple[float, int]:
    """Energy (kWh) that a cumulative meter counted over its readings, and the number of resets met.

    The sum of the rises between readings; a reading below the one before is a reset of the meter (the new reading is
    counted from zero), as for Home Assistant's ``total_increasing`` sensors.
    """
    total = 0.0
    resets = 0
    for before, after in zip(values, values[1:], strict=False):
        if after >= before:
            total += after - before
        else:
            resets += 1
            total += after
    return total, resets

"""Night-cooling calibration of the greenhouse envelope (stage W3-D). Pure Python, no Home Assistant.

Physics (single-node model): with the heating off and no sun, the inside air cools towards the outside temperature,
``C dT_in/dt = -H (T_in - T_out)``. A night therefore gives the decay rate ``k = H / C`` (1/h), not H itself:

1. every night (sun below -6 deg) the measured ``dT_in/dt`` is regressed on ``T_in - T_out`` through the origin -> k;
2. over many nights ``k = a + b * v`` (v = mean wind speed of the night) by least squares, with standard errors and R2;
3. only with the effective heat capacity C (Wh/K, set by the user) this becomes ``H(v) = C (a + b v)``, and with the
   envelope's H_T and volume V: ``n0 = (C a - H_T) / (0.34 V)`` and ``c = C b / (0.34 V)``.

Without C the result names it as missing (never a guessed capacity). Nights whose heating state is unknown (no heating
sensor assigned) are excluded unless the caller includes them; they are always flagged. Thresholds below are developer
defaults (BACKLOG decision 146).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

from .envelope_catalogue import AIR_HEAT_CAPACITY
from .interfaces import SeriesPoint
from .status import Result, ResultStatus
from .texts import note

__all__ = ["CALIBRATION_DEFAULTS", "Calibration", "CalibrationFit", "NightRow", "calibrate"]

#: Developer defaults (behaviour, not facts).
CALIBRATION_DEFAULTS = {
    "step_minutes": 15,  # grid of the night series
    "max_hold_minutes": 60,  # a value older than this is a gap
    "min_night_hours": 3.0,  # usable cooling time per night
    "min_delta_t_k": 3.0,  # mean inside-outside difference of a night
    "min_nights": 3,  # nights for any result
    "min_nights_wind": 4,  # nights for the wind fit
    "min_wind_spread_m_s": 0.5,  # standard deviation of the nightly wind for the wind fit
    "dark_below_deg": -6.0,  # sun elevation of the night (civil twilight)
}


@dataclass(frozen=True, slots=True)
class NightRow:
    night: str  # date of the evening (local)
    hours: float
    mean_delta_t_k: float | None
    mean_wind_m_s: float | None
    heating: str  # off | on | unknown
    decay_per_h: float | None  # k = H / C
    r2: float | None
    used: bool
    reason: str | None  # too_short | small_difference | heating_on | heating_unknown | not_cooling | None


@dataclass(frozen=True, slots=True)
class CalibrationFit:
    a_per_h: float
    a_se: float | None
    b_per_h_per_m_s: float | None
    b_se: float | None
    r2: float | None
    wind_used: bool


@dataclass(frozen=True, slots=True)
class Calibration:
    nights: tuple[NightRow, ...]
    nights_used: int
    fit: CalibrationFit | None
    mean_wind_m_s: float | None
    heat_capacity_wh_per_k: float | None
    h_eff_w_per_k: float | None  # at v = 0 (= C a)
    h_eff_se: float | None
    h_eff_mean_wind_w_per_k: float | None
    n0_per_h: float | None
    n0_se: float | None
    wind_coefficient: float | None  # c, 1/h per m/s
    wind_coefficient_se: float | None
    h_t_w_per_k: float | None
    volume_m3: float | None
    heating_state_known: bool


def _grid(points: Sequence[SeriesPoint], times: list[datetime], hold: timedelta) -> list[float | None]:
    """Step-hold value of ``points`` at each grid time; ``None`` when the last value is older than ``hold``."""
    out: list[float | None] = []
    ordered = sorted(points, key=lambda p: p.time)
    i = -1
    for t in times:
        while i + 1 < len(ordered) and ordered[i + 1].time <= t:
            i += 1
        out.append(ordered[i].value if i >= 0 and t - ordered[i].time <= hold else None)
    return out


def _ols(xs: list[float], ys: list[float]) -> tuple[float, float, float | None, float | None, float | None]:
    """a, b, se_a, se_b, r2 of y = a + b x."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    b = sxy / sxx
    a = my - b * mx
    ss_res = sum((y - a - b * x) ** 2 for x, y in zip(xs, ys, strict=True))
    ss_tot = sum((y - my) ** 2 for y in ys)
    s2 = ss_res / (n - 2) if n > 2 else None  # noqa: PLR2004
    se_b = math.sqrt(s2 / sxx) if s2 is not None else None
    se_a = math.sqrt(s2 * (1 / n + mx * mx / sxx)) if s2 is not None else None
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else None
    return a, b, se_a, se_b, r2


def _night(rows: list[tuple[float, float, float | None, float | None]], step_h: float, heating_known: bool) -> tuple[float | None, float | None, str, float | None, float | None]:
    """k, r2, heating state, mean delta T and mean wind of one night from consecutive grid rows."""
    xs, ys = [], []
    for (tin0, tout0, *_), (tin1, tout1, *_) in zip(rows, rows[1:], strict=False):
        xs.append(((tin0 - tout0) + (tin1 - tout1)) / 2)
        ys.append((tin1 - tin0) / step_h)
    heat = [h for *_, h in rows]
    if not heating_known or any(h is None for h in heat):
        heating = "unknown"
    else:
        heating = "on" if any(h >= 0.5 for h in heat) else "off"  # type: ignore[operator]  # noqa: PLR2004
    winds = [r[2] for r in rows if r[2] is not None]
    wind = sum(winds) / len(winds) if winds and len(winds) * 2 >= len(rows) else None
    delta = sum(r[0] - r[1] for r in rows) / len(rows) if rows else None
    sxx = sum(x * x for x in xs)
    if not xs or sxx <= 0:
        return None, None, heating, delta, wind
    k = -sum(x * y for x, y in zip(xs, ys, strict=True)) / sxx
    my = sum(ys) / len(ys)
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y + k * x) ** 2 for x, y in zip(xs, ys, strict=True))
    return k, (1 - ss_res / ss_tot if ss_tot > 0 else None), heating, delta, wind


def calibrate(  # noqa: C901, PLR0912, PLR0913, PLR0915
    inside: Sequence[SeriesPoint],
    outside: Sequence[SeriesPoint],
    start: datetime,
    end: datetime,
    *,
    is_dark: Callable[[datetime], bool],
    zone: tzinfo,
    wind: Sequence[SeriesPoint] | None = None,
    heating: Sequence[SeriesPoint] | None = None,
    h_t: float | None = None,
    volume_m3: float | None = None,
    heat_capacity_wh_per_k: float | None = None,
    include_unknown_heating: bool = False,
) -> Result[Calibration]:
    """Fit the nightly decay rates and, with a heat capacity, H, n0 and c. See the module docstring."""
    d = CALIBRATION_DEFAULTS
    step = timedelta(minutes=d["step_minutes"])
    hold = timedelta(minutes=d["max_hold_minutes"])
    step_h = step.total_seconds() / 3600
    times: list[datetime] = []
    t = start
    while t < end:
        times.append(t)
        t += step
    tin = _grid(inside, times, hold)
    tout = _grid(outside, times, hold)
    vw = _grid(wind, times, hold) if wind else [None] * len(times)
    hs = _grid(heating, times, hold) if heating is not None else [None] * len(times)
    heating_known = heating is not None
    # group consecutive dark grid points with inside and outside values by the evening's local date
    runs: dict[str, list[list[tuple[float, float, float | None, float | None]]]] = {}
    previous: tuple[str, int] | None = None
    for i, moment in enumerate(times):
        if tin[i] is None or tout[i] is None or not is_dark(moment):
            previous = None
            continue
        key = (moment.astimezone(zone) - timedelta(hours=12)).date().isoformat()
        row = (tin[i], tout[i], vw[i], hs[i])
        if previous is not None and previous[0] == key and previous[1] == i - 1:
            runs[key][-1].append(row)  # type: ignore[arg-type]
        else:
            runs.setdefault(key, []).append([row])  # type: ignore[list-item]
        previous = (key, i)
    nights: list[NightRow] = []
    for key in sorted(runs):
        rows = max(runs[key], key=len)  # the longest unbroken stretch of the night
        hours = (len(rows) - 1) * step_h
        k, r2, heat, delta, mean_wind = _night(rows, step_h, heating_known)
        reason = None
        if hours < d["min_night_hours"]:
            reason = "too_short"
        elif delta is None or delta < d["min_delta_t_k"]:
            reason = "small_difference"
        elif heat == "on":
            reason = "heating_on"
        elif heat == "unknown" and not include_unknown_heating:
            reason = "heating_unknown"
        elif k is None or k <= 0:
            reason = "not_cooling"
        nights.append(NightRow(key, hours, delta, mean_wind, heat, k, r2, reason is None, reason))
    used = [n for n in nights if n.used]
    assumptions = [
        note("envelope.single_node_model_c_dt"),
        note("envelope.nights_with_sun_below_6"),
        note("envelope.developer_defaults_at_least_3"),
    ]
    if not heating_known:
        assumptions.append(note("envelope.no_heating_sensor_assigned_heating"))
    if include_unknown_heating and any(n.heating == "unknown" and n.used for n in nights):
        assumptions.append(note("envelope.nights_with_unknown_heating_state"))
    fit = None
    mean_wind = None
    causes: list[str] = []
    if len(used) >= d["min_nights"]:
        ks = [n.decay_per_h for n in used]
        ws = [n.mean_wind_m_s for n in used]
        known_w = [w for w in ws if w is not None]
        mean_wind = sum(known_w) / len(known_w) if known_w else None
        spread = None
        if len(known_w) == len(ws) and len(ws) >= 2:  # noqa: PLR2004
            mw = sum(ws) / len(ws)  # type: ignore[arg-type]
            spread = math.sqrt(sum((w - mw) ** 2 for w in ws) / (len(ws) - 1))  # type: ignore[operator]
        if spread is not None and len(used) >= d["min_nights_wind"] and spread >= d["min_wind_spread_m_s"]:
            a, b, se_a, se_b, r2 = _ols(ws, ks)  # type: ignore[arg-type]
            fit = CalibrationFit(a, se_a, b, se_b, r2, True)
        else:
            n = len(ks)
            a = sum(ks) / n  # type: ignore[arg-type]
            sd = math.sqrt(sum((x - a) ** 2 for x in ks) / (n - 1))  # type: ignore[operator]
            fit = CalibrationFit(a, sd / math.sqrt(n), None, None, None, False)
            assumptions.append(note("envelope.no_wind_fit_no_wind"))
    else:
        causes.append(note("envelope.only_usable_nights_at_least", count=len(used), d=d['min_nights']))
    h0 = h0_se = h_mean = n0 = n0_se = c = c_se = None
    capacity = heat_capacity_wh_per_k
    if fit is not None:
        if capacity is None:
            causes.append(note("envelope.effective_heat_capacity_c_wh"))
        else:
            h0 = capacity * fit.a_per_h
            h0_se = capacity * fit.a_se if fit.a_se is not None else None
            h_mean = capacity * (fit.a_per_h + (fit.b_per_h_per_m_s or 0.0) * (mean_wind or 0.0)) if not fit.wind_used or mean_wind is not None else None
            air = AIR_HEAT_CAPACITY.value * volume_m3 if volume_m3 else None  # type: ignore[operator]
            if air is None:
                causes.append(note("envelope.volume_unknown_n0_c_cannot"))
            else:
                if fit.wind_used:
                    c = capacity * fit.b_per_h_per_m_s / air  # type: ignore[operator]
                    c_se = capacity * fit.b_se / air if fit.b_se is not None else None
                if h_t is None:
                    causes.append(note("envelope.h_t_envelope_unknown_n0"))
                else:
                    n0 = (h0 - h_t) / air
                    n0_se = h0_se / air if h0_se is not None else None
                    assumptions.append(note("envelope.n0_c_h_t_0"))
    value = Calibration(
        nights=tuple(nights), nights_used=len(used), fit=fit, mean_wind_m_s=mean_wind, heat_capacity_wh_per_k=capacity,
        h_eff_w_per_k=h0, h_eff_se=h0_se, h_eff_mean_wind_w_per_k=h_mean, n0_per_h=n0, n0_se=n0_se,
        wind_coefficient=c, wind_coefficient_se=c_se, h_t_w_per_k=h_t, volume_m3=volume_m3, heating_state_known=heating_known,
    )  # fmt: skip
    if fit is None or capacity is None:
        return Result(value, ResultStatus.UNKNOWN, tuple(assumptions), tuple(causes))
    return Result(value, ResultStatus.ESTIMATED, tuple(assumptions + causes), ())

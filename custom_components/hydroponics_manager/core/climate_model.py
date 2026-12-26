"""Hourly climate and the greenhouse's thermal response (stage W3-F3, pure, no Home Assistant imports).

**Outside, per hour (no invented climate):** the Open-Meteo hourly values (UTC hours) of the 2 m air temperature and the
radiation ``shortwave_radiation`` (global horizontal, G_h), ``direct_normal_irradiance`` (DNI) and ``diffuse_radiation``
(diffuse horizontal, DHI); radiation is the mean of the preceding hour, the temperature the value at the hour.

- ``HourlyClimatology``: per calendar day (``day_key``) and UTC hour, over +-``window_days`` days and all archive years,
  two scenario days: *typical* = median temperature per hour with the mean radiation, *cold* = the ``cold_percentile``
  temperature per hour with the ``radiation_percentile`` radiation (a cold, dull day). Only these statistics are kept
  (``to_compact``: integers, 0.1 degC and 1 W/m2), never the raw series and never a site.
- ``HourlyForecast``: the forecast hours as consecutive days.

**Sun and solar gain:** ``SunTable`` holds the sun position (NOAA, ``core/sun.py``) at the middle of each hour of every
calendar day of a reference year; the Home Assistant layer builds it from the site and hands it in, so no coordinates
enter the core. The plane-of-array irradiance of a face with tilt beta and incidence angle theta is

    POA = DNI cos(theta) (only when the sun is up and in front of the face) + DHI (1 + cos beta)/2 + albedo G_h (1 - cos beta)/2

(isotropic sky, the transposition Open-Meteo uses with albedo 0.2), and the transmitted gain is Q = sum g_i A_i POA_i.
The transmitted energy counts as absorbed inside (an upper bound: light leaving through the opposite faces is not
subtracted). Neighbours and the horizon do not shade in this model.

**Thermal model:** one node for the air and the mass that follows it, C dT/dt = H (T_out - T) + Q + P_heat, with
piecewise constant forcing over each hour solved exactly (T <- T_eq + (T - T_eq) exp(-H dt / C), T_eq = T_out + (Q + P)/H;
unconditionally stable). Ventilation: the node is capped at max(T_vent, T_out). Heating: a thermostat with a power limit
that holds the set temperature at the end of each hour where it can. A scenario day is run ``spin_up_days`` times
before the recorded day (its periodic state). Without C: the hourly steady state (C = 0, the cold end: no stored heat).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .status import Result
from .texts import note

__all__ = [
    "SCENARIOS",
    "DayResult",
    "HourlyClimatology",
    "HourlyDay",
    "HourlyForecast",
    "HourlySeries",
    "SolarFace",
    "SunTable",
    "beam_factors",
    "build_hourly_climatology",
    "day_index",
    "day_key",
    "percentile",
    "simulate_day",
    "simulate_sequence",
]

TYPICAL = "typical"
COLD = "cold"
SCENARIOS = (TYPICAL, COLD)

_REFERENCE_YEAR = 2001  # a year without 29 February: 365 calendar keys in order


def day_key(day: date) -> tuple[int, int]:
    """The calendar day of a date; 29 February counts as 28 February (as ``add_years`` does)."""
    return (2, 28) if (day.month, day.day) == (2, 29) else (day.month, day.day)


KEYS = [day_key(date(_REFERENCE_YEAR, 1, 1) + timedelta(days=i)) for i in range(365)]
_KEY_INDEX = {key: i for i, key in enumerate(KEYS)}


def day_index(day: date) -> int:
    """Index 0..364 of the calendar day of ``day``."""
    return _KEY_INDEX[day_key(day)]


def percentile(values: Sequence[float], pct: float) -> float:
    """The ``pct`` percentile with linear interpolation between the sorted values (the common definition)."""
    ordered = sorted(values)
    if not ordered:
        msg = "percentile of no values"
        raise ValueError(msg)
    rank = (len(ordered) - 1) * pct / 100.0
    low = math.floor(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


# ---- outside data ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HourlyDay:
    """One day of 24 UTC hours: temperature at the hour (degC), DNI, DHI and G_h as the mean of the preceding hour (W/m2)."""

    temp: tuple[float, ...]
    dni: tuple[float, ...]
    dhi: tuple[float, ...]
    ghi: tuple[float, ...]

    @property
    def min_temp(self) -> float:
        """The lowest hourly temperature."""
        return min(self.temp)

    @property
    def mean_temp(self) -> float:
        """The mean of the hourly temperatures."""
        return sum(self.temp) / len(self.temp)


_VARIABLES = ("temperature_2m", "direct_normal_irradiance", "diffuse_radiation", "shortwave_radiation")


@dataclass(frozen=True, slots=True)
class HourlySeries:
    """Hourly values from ``first`` (a UTC hour) on; ``None`` = no value. Field order as ``HourlyDay``."""

    first: datetime
    temp: tuple[float | None, ...]
    dni: tuple[float | None, ...]
    dhi: tuple[float | None, ...]
    ghi: tuple[float | None, ...]

    @classmethod
    def from_hourly(cls, hourly: Mapping[str, Any]) -> HourlySeries:
        """From an Open-Meteo ``hourly`` block with ``timezone=GMT`` (``time`` and the four variables)."""
        times = list(hourly["time"])
        if not times:
            msg = "no hours"
            raise ValueError(msg)
        first = datetime.fromisoformat(times[0]).replace(tzinfo=UTC)
        count = int((datetime.fromisoformat(times[-1]).replace(tzinfo=UTC) - first).total_seconds() // 3600) + 1
        columns: list[list[float | None]] = [[None] * count for _ in _VARIABLES]
        rows = zip(times, *(hourly[v] for v in _VARIABLES), strict=False)
        for stamp, *values in rows:
            index = int((datetime.fromisoformat(stamp).replace(tzinfo=UTC) - first).total_seconds() // 3600)
            if 0 <= index < count:
                for column, value in zip(columns, values, strict=True):
                    column[index] = float(value) if value is not None else None
        return cls(first, *(tuple(c) for c in columns))

    def __len__(self) -> int:
        return len(self.temp)


@dataclass(frozen=True, slots=True)
class HourlyClimatology:
    """Per calendar day (index 0..364) the typical and the cold scenario day, with the settings they were built with."""

    typical: tuple[HourlyDay | None, ...]
    cold: tuple[HourlyDay | None, ...]
    period_start: date
    period_end: date
    window_days: int
    cold_percentile: float
    radiation_percentile: float
    samples: int  # the fewest values behind one hour of one calendar day

    def day(self, day: date, scenario: str) -> HourlyDay | None:
        """The scenario day of the calendar day of ``day``."""
        return (self.typical if scenario == TYPICAL else self.cold)[day_index(day)]

    def to_compact(self) -> dict[str, Any]:
        """The statistics as integer arrays (0.1 degC, 1 W/m2; ``None`` where a day is unknown): what is stored."""

        def pack(days: tuple[HourlyDay | None, ...]) -> dict[str, list[int | None]]:
            out: dict[str, list[int | None]] = {"temp": [], "dni": [], "dhi": [], "ghi": []}
            for found in days:
                for name in out:
                    values = getattr(found, name) if found is not None else (None,) * 24
                    scale = 10.0 if name == "temp" else 1.0
                    out[name].extend(None if v is None else round(v * scale) for v in values)
            return out

        return {
            "format": "hourly_climatology_v1",
            "period_start": self.period_start.isoformat(), "period_end": self.period_end.isoformat(),
            "window_days": self.window_days, "cold_percentile": self.cold_percentile,
            "radiation_percentile": self.radiation_percentile, "samples": self.samples,
            "typical": pack(self.typical), "cold": pack(self.cold),
        }  # fmt: skip

    @classmethod
    def from_compact(cls, data: Mapping[str, Any]) -> HourlyClimatology:
        """Back from ``to_compact``."""

        def unpack(block: Mapping[str, Sequence[int | None]]) -> tuple[HourlyDay | None, ...]:
            days: list[HourlyDay | None] = []
            for i in range(365):
                parts = []
                for name in ("temp", "dni", "dhi", "ghi"):
                    raw = block[name][i * 24 : (i + 1) * 24]
                    scale = 10.0 if name == "temp" else 1.0
                    parts.append(None if any(v is None for v in raw) else tuple(v / scale for v in raw))  # type: ignore[operator]
                days.append(None if any(p is None for p in parts) else HourlyDay(*parts))  # type: ignore[arg-type]
            return tuple(days)

        return cls(
            unpack(data["typical"]), unpack(data["cold"]), date.fromisoformat(data["period_start"]),
            date.fromisoformat(data["period_end"]), int(data["window_days"]), float(data["cold_percentile"]),
            float(data["radiation_percentile"]), int(data["samples"]),
        )  # fmt: skip


def build_hourly_climatology(
    series: HourlySeries, window_days: int, cold_percentile: float, radiation_percentile: float
) -> Result[HourlyClimatology]:
    """The day-of-year x hour statistics of an hourly series (see the module docstring).

    An hour of a calendar day needs at least one full window of values (2 x ``window_days`` + 1); a day with an hour
    short of that stays unknown. The window wraps over the turn of the year; 29 February counts as 28 February.
    """
    count = len(series)
    buckets: list[list[list[tuple[float, float, float, float]]]] = [[[] for _ in range(24)] for _ in range(365)]
    for i in range(count):
        values = (series.temp[i], series.dni[i], series.dhi[i], series.ghi[i])
        if any(v is None for v in values):
            continue
        moment = series.first + timedelta(hours=i)
        buckets[day_index(moment.date())][moment.hour].append(values)  # type: ignore[arg-type]
    k = int(window_days)
    need = 2 * k + 1
    typical: list[HourlyDay | None] = []
    cold: list[HourlyDay | None] = []
    fewest = None
    for index in range(365):
        hours_typ: list[tuple[float, float, float, float]] = []
        hours_cold: list[tuple[float, float, float, float]] = []
        ok = True
        for hour in range(24):
            pool = [v for step in range(-k, k + 1) for v in buckets[(index + step) % 365][hour]]
            if len(pool) < need:
                ok = False
                break
            fewest = len(pool) if fewest is None else min(fewest, len(pool))
            columns = list(zip(*pool, strict=True))
            hours_typ.append((
                percentile(columns[0], 50.0), *(sum(c) / len(c) for c in columns[1:])
            ))  # fmt: skip
            hours_cold.append((
                percentile(columns[0], cold_percentile), *(percentile(c, radiation_percentile) for c in columns[1:])
            ))  # fmt: skip
        if not ok:
            typical.append(None)
            cold.append(None)
            continue
        typical.append(HourlyDay(*(tuple(h[j] for h in hours_typ) for j in range(4))))
        cold.append(HourlyDay(*(tuple(h[j] for h in hours_cold) for j in range(4))))
    if all(d is None for d in typical):
        return Result.unknown(note("climate.archive_series_has_too_few"))
    last = (series.first + timedelta(hours=count - 1)).date()
    clim = HourlyClimatology(
        tuple(typical), tuple(cold), series.first.date(), last, k, float(cold_percentile), float(radiation_percentile),
        fewest or 0,
    )  # fmt: skip
    return Result.estimated(clim, [
        note(
            "climate.hourly_climatology_era5_reanalysis_open",
            isoformat=series.first.date().isoformat(),
            isoformat2=last.isoformat(),
            k=k,
        ),
        note(
            "climate.typical_day_median_temperature_per",
            cold_percentile=cold_percentile,
            radiation_percentile=radiation_percentile,
        ),
    ])  # fmt: skip


@dataclass(frozen=True, slots=True)
class HourlyForecast:
    """Forecast days in a row from ``first_day`` (UTC dates); a day with a missing hour is ``None``."""

    first_day: date
    days: tuple[HourlyDay | None, ...]

    @classmethod
    def from_series(cls, series: HourlySeries) -> HourlyForecast:
        """Whole UTC days of a series (a series that starts within a day begins with the next whole day)."""
        offset = (24 - series.first.hour) % 24
        first = (series.first + timedelta(hours=offset)).date()
        days: list[HourlyDay | None] = []
        start = offset
        while start + 24 <= len(series):
            parts = [getattr(series, name)[start : start + 24] for name in ("temp", "dni", "dhi", "ghi")]
            days.append(None if any(v is None for p in parts for v in p) else HourlyDay(*(tuple(p) for p in parts)))  # type: ignore[arg-type]
            start += 24
        return cls(first, tuple(days))

    def day(self, day: date) -> HourlyDay | None:
        """The forecast of ``day`` (``None`` outside the forecast or with a gap)."""
        index = (day - self.first_day).days
        return self.days[index] if 0 <= index < len(self.days) else None

    @property
    def dates(self) -> list[date]:
        """The forecast dates."""
        return [self.first_day + timedelta(days=i) for i in range(len(self.days))]


# ---- sun and solar gain ------------------------------------------------------------------------------------------------


class SunTable:
    """Sun azimuth (compass) and elevation (deg) at the middle of each UTC hour (h - 0.5) of every calendar day.

    Built by the caller from the site (``build``); kept in memory only. Not a dataclass on purpose: it never goes through
    ``to_dict`` into a response or a store.
    """

    __slots__ = ("_positions",)

    def __init__(self, positions: Sequence[Sequence[tuple[float, float]]]) -> None:
        """``positions[day index][hour]`` = (azimuth, elevation)."""
        self._positions = positions

    @classmethod
    def build(cls, latitude: float, longitude: float) -> SunTable:
        """The table of a site (reference year 2001; the sun repeats closely enough from year to year)."""
        from .sun import NoaaSunPosition  # noqa: PLC0415 - pure, only needed here

        source = NoaaSunPosition()
        rows = []
        for index in range(365):
            base = datetime(_REFERENCE_YEAR, 1, 1, tzinfo=UTC) + timedelta(days=index)
            row = []
            for hour in range(24):
                found = source.position(base + timedelta(hours=hour - 0.5), latitude, longitude, 0.0).value
                row.append((found.azimuth, found.elevation) if found is not None else (0.0, -90.0))
            rows.append(tuple(row))
        return cls(tuple(rows))

    def at(self, index: int, hour: int) -> tuple[float, float]:
        """(azimuth, elevation) of the calendar day ``index`` in the hour ending at ``hour``."""
        return self._positions[index][hour]


@dataclass(frozen=True, slots=True)
class SolarFace:
    """A glazed face for the solar gain: g x A (m2), tilt (deg, 90 = vertical) and compass azimuth of its outward normal."""

    key: str
    g_area: float
    tilt_deg: float
    azimuth_deg: float


def _sky_factors(faces: Sequence[SolarFace], albedo: float) -> tuple[float, float]:
    """(sum g A (1 + cos beta)/2, albedo sum g A (1 - cos beta)/2): the diffuse and ground-reflected factors."""
    diffuse = ground = 0.0
    for face in faces:
        cos_tilt = math.cos(math.radians(face.tilt_deg))
        diffuse += face.g_area * (1 + cos_tilt) / 2
        ground += albedo * face.g_area * (1 - cos_tilt) / 2
    return diffuse, ground


def beam_factors(faces: Sequence[SolarFace], sun: SunTable, index: int) -> tuple[float, ...]:
    """Per hour of the calendar day ``index``: sum g A cos(theta) over the faces the sun shines on (0 at night)."""
    out = []
    for hour in range(24):
        azimuth, elevation = sun.at(index, hour)
        if elevation <= 0:
            out.append(0.0)
            continue
        el, az = math.radians(elevation), math.radians(azimuth)
        s = (math.cos(el) * math.sin(az), math.cos(el) * math.cos(az), math.sin(el))
        total = 0.0
        for face in faces:
            t, a = math.radians(face.tilt_deg), math.radians(face.azimuth_deg)
            cos_inc = math.sin(t) * math.sin(a) * s[0] + math.sin(t) * math.cos(a) * s[1] + math.cos(t) * s[2]
            if cos_inc > 0:
                total += face.g_area * cos_inc
        out.append(total)
    return tuple(out)


# ---- thermal simulation ------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DayResult:
    """The inside temperatures of a day (end of each hour, degC) and the heat the heating gave (Wh)."""

    temps: tuple[float, ...]
    heat_wh: float = 0.0

    @property
    def minimum(self) -> float:
        """The lowest hourly inside temperature."""
        return min(self.temps)

    @property
    def mean(self) -> float:
        """The mean hourly inside temperature."""
        return sum(self.temps) / len(self.temps)

    @property
    def maximum(self) -> float:
        """The highest hourly inside temperature."""
        return max(self.temps)


@dataclass(frozen=True, slots=True)
class HouseModel:
    """What the simulation needs of a greenhouse: H (W/K), C (Wh/K; ``None`` = steady state), solar faces, albedo."""

    h: float
    c: float | None
    faces: tuple[SolarFace, ...] = ()
    albedo: float = 0.2
    sky: tuple[float, float] = field(default=(0.0, 0.0))

    @classmethod
    def of(cls, h: float, c: float | None, faces: Sequence[SolarFace], albedo: float) -> HouseModel:
        """The model with its sky factors computed."""
        return cls(h, c if c is not None and c > 0 else None, tuple(faces), albedo, _sky_factors(faces, albedo))


def _hour(  # noqa: PLR0913
    t: float, t_out: float, t_out_end: float, q: float, house: HouseModel, vent: float | None, setpoint: float | None,
    power: float,
) -> tuple[float, float]:  # fmt: skip
    """One hour: the inside temperature at its end and the heat given (Wh)."""
    h = house.h
    t_eq = t_out + q / h
    decay = 0.0 if house.c is None else math.exp(-h / house.c)
    t1 = t_eq + (t - t_eq) * decay
    heat = 0.0
    if setpoint is not None and power > 0 and t1 < setpoint:
        gain = (1 - decay) / h  # K per W held over the hour
        heat = min(power, (setpoint - t1) / gain)
        t1 += heat * gain
    if vent is not None:
        t1 = min(t1, max(vent, t_out_end))
    return t1, heat


def _run_day(  # noqa: PLR0913
    day: HourlyDay, beam: Sequence[float], house: HouseModel, vent: float | None, setpoint: float | None, power: float,
    t: float, previous_last: float,
) -> tuple[list[float], float, float]:  # fmt: skip
    temps = []
    heat = 0.0
    diffuse, ground = house.sky
    for hour in range(24):
        before = day.temp[hour - 1] if hour > 0 else previous_last
        t_out = (before + day.temp[hour]) / 2
        q = day.dni[hour] * beam[hour] + day.dhi[hour] * diffuse + day.ghi[hour] * ground
        t, given = _hour(t, t_out, day.temp[hour], q, house, vent, setpoint, power)
        temps.append(t)
        heat += given
    return temps, heat, t


def simulate_day(  # noqa: PLR0913
    day: HourlyDay, beam: Sequence[float], house: HouseModel, vent: float | None, setpoint: float | None, power: float,
    spin_up_days: int,
) -> DayResult:  # fmt: skip
    """The periodic state of a scenario day: the day run ``spin_up_days`` times from the mean outside temperature,
    then recorded (see the module docstring)."""
    t = day.mean_temp
    for _ in range(max(0, spin_up_days)):
        _temps, _heat, t = _run_day(day, beam, house, vent, setpoint, power, t, day.temp[-1])
    temps, heat, _t = _run_day(day, beam, house, vent, setpoint, power, t, day.temp[-1])
    return DayResult(tuple(temps), heat)


def simulate_sequence(  # noqa: PLR0913
    days: Sequence[HourlyDay], beams: Sequence[Sequence[float]], house: HouseModel, vent: float | None,
    setpoint: float | None, power: float, spin_up_days: int,
) -> list[DayResult]:  # fmt: skip
    """Consecutive days (the forecast) as one run, started from the periodic state of the first day."""
    if not days:
        return []
    first = simulate_day(days[0], beams[0], house, vent, setpoint, power, spin_up_days)
    out = [first]
    t = first.temps[-1]
    last = days[0].temp[-1]
    for day, beam in zip(days[1:], beams[1:], strict=True):
        temps, heat, t = _run_day(day, beam, house, vent, setpoint, power, t, last)
        out.append(DayResult(tuple(temps), heat))
        last = day.temp[-1]
    return out

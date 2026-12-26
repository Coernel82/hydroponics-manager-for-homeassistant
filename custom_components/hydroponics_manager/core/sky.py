"""Sky for the isometric view (stage W3-A): sky phase from the sun elevation, today's sun path, weather categories.

Pure Python, no Home Assistant. The sun position comes from a ``SunPositionSource`` (``core.sun.NoaaSunPosition``, the
source module K uses); the Home Assistant layer may use ``sun.sun`` for the current position instead and says so.

Sky phase thresholds (elevation of the centre of the Sun, geometric, degrees):

* Twilight (civil 0 to -6, nautical -6 to -12, astronomical -12 to -18, night below -18): U.S. Naval Observatory,
  "Rise, Set, and Twilight Definitions", https://aa.usno.navy.mil/faq/RST_defs, and Meeus, "Astronomical Algorithms"
  (2nd ed.) ch. 15. These are definitions, not measurements.
* Golden hour (-4 to +6) and blue hour (-6 to -4): photographic conventions without an official definition; the bands
  follow timeanddate.com, "What Is the Golden Hour?" (https://www.timeanddate.com/astronomy/golden-hour.html) and
  "What Is the Blue Hour?" (https://www.timeanddate.com/astronomy/blue-hour.html). They overlap the civil twilight,
  so the phase for the sky colour takes them first (developer decision 109) and the twilight class is given separately.
* "Day" means the centre of the Sun above the geometric horizon (0 deg, no refraction); official sunrise and sunset use
  -0.833 deg (refraction and the Sun's radius, same USNO page). The sun path uses the same 0 deg line.

Weather categories map the conditions of Home Assistant weather entities ("Recommended values for state and condition",
https://developers.home-assistant.io/docs/core/entity/weather/) to the small set the view draws (developer decision 110).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo

from .astronomy import moon_state
from .interfaces import SunPositionSource
from .status import Result
from .texts import note

__all__ = [
    "BLUE_HOUR_LOW_DEG",
    "GOLDEN_HOUR_HIGH_DEG",
    "GOLDEN_HOUR_LOW_DEG",
    "MOON_PATH_HOURS",
    "MOON_PATH_STEP_MINUTES",
    "SUN_PATH_STEP_MINUTES",
    "TWILIGHT_ASTRONOMICAL_DEG",
    "TWILIGHT_CIVIL_DEG",
    "TWILIGHT_NAUTICAL_DEG",
    "WEATHER_CATEGORIES",
    "SkyPhase",
    "MoonPath",
    "SunPath",
    "SunPathPoint",
    "finite_number",
    "moon_path",
    "sky_phase",
    "sun_path",
    "weather_category",
]

#: USNO twilight definitions (see the module docstring): lower bounds of civil, nautical and astronomical twilight.
TWILIGHT_CIVIL_DEG = -6.0
TWILIGHT_NAUTICAL_DEG = -12.0
TWILIGHT_ASTRONOMICAL_DEG = -18.0
#: Photographic convention (timeanddate.com, see the module docstring): golden hour -4..+6, blue hour -6..-4.
GOLDEN_HOUR_HIGH_DEG = 6.0
GOLDEN_HOUR_LOW_DEG = -4.0
BLUE_HOUR_LOW_DEG = -6.0
#: Developer default: the sun path is sampled every 15 minutes, the step module K uses for its daily curve.
SUN_PATH_STEP_MINUTES = 15
#: Developer default (stage W3-D4): the moon path covers the next 24 hours, sampled every 15 minutes like the sun path.
MOON_PATH_HOURS = 24
MOON_PATH_STEP_MINUTES = 15

#: Home Assistant weather condition -> category of the view (developer decision 110). Anything else is ``unknown``.
WEATHER_CATEGORIES: dict[str, str] = {
    "sunny": "clear",
    "clear-night": "clear",
    "partlycloudy": "partly_cloudy",
    "cloudy": "cloudy",
    "rainy": "rain",
    "pouring": "rain",
    "hail": "rain",
    "snowy": "snow",
    "snowy-rainy": "snow",
    "fog": "fog",
    "lightning": "thunder",
    "lightning-rainy": "thunder",
    "windy": "wind",
    "windy-variant": "wind",
}


@dataclass(frozen=True, slots=True)
class SkyPhase:
    """``phase``: one disjoint band for the sky colour; ``twilight``: the USNO class; the two photographic flags."""

    phase: str  # day, golden_hour, blue_hour, nautical_twilight, astronomical_twilight, night
    twilight: str  # day, civil, nautical, astronomical, night
    golden_hour: bool
    blue_hour: bool


def sky_phase(elevation: float) -> SkyPhase:
    """Classify the geometric sun elevation (degrees)."""
    if elevation >= 0:
        twilight = "day"
    elif elevation >= TWILIGHT_CIVIL_DEG:
        twilight = "civil"
    elif elevation >= TWILIGHT_NAUTICAL_DEG:
        twilight = "nautical"
    elif elevation >= TWILIGHT_ASTRONOMICAL_DEG:
        twilight = "astronomical"
    else:
        twilight = "night"
    golden = GOLDEN_HOUR_LOW_DEG <= elevation < GOLDEN_HOUR_HIGH_DEG
    blue = BLUE_HOUR_LOW_DEG <= elevation < GOLDEN_HOUR_LOW_DEG
    if elevation >= GOLDEN_HOUR_HIGH_DEG:
        phase = "day"
    elif golden:
        phase = "golden_hour"
    elif blue:
        phase = "blue_hour"
    else:
        phase = {"nautical": "nautical_twilight", "astronomical": "astronomical_twilight"}.get(twilight, "night")
    return SkyPhase(phase=phase, twilight=twilight, golden_hour=golden, blue_hour=blue)


@dataclass(frozen=True, slots=True)
class SunPathPoint:
    """One point of the sun path (local time, compass azimuth, geometric elevation)."""

    time: datetime
    azimuth: float
    elevation: float


@dataclass(frozen=True, slots=True)
class SunPath:
    """Today's arc of the Sun above the horizon.

    ``points`` run from sunrise to sunset: the 15-minute samples above the horizon plus the two crossings of the
    horizon (time and azimuth interpolated linearly between the samples around them). ``polar``: ``day`` (the Sun does
    not set), ``night`` (it does not rise; no points), ``None`` otherwise.
    """

    day: date
    points: tuple[SunPathPoint, ...]
    sunrise: datetime | None
    sunset: datetime | None
    polar: str | None


def _interpolate(a: SunPathPoint, b: SunPathPoint) -> SunPathPoint:
    """The horizon crossing between two samples on either side of 0 deg (linear in time and azimuth)."""
    share = (0.0 - a.elevation) / (b.elevation - a.elevation)
    turn = (b.azimuth - a.azimuth + 180.0) % 360.0 - 180.0  # the short way round
    return SunPathPoint(
        time=a.time + (b.time - a.time) * share, azimuth=(a.azimuth + turn * share) % 360.0, elevation=0.0
    )


def sun_path(  # noqa: PLR0913
    source: SunPositionSource, day: date, latitude: float, longitude: float, elevation_m: float, zone: tzinfo
) -> Result[SunPath]:
    """Sample the local ``day`` every 15 minutes (stepping in UTC, so days of 23 or 25 hours work) and keep the arc."""
    start = datetime(day.year, day.month, day.day, tzinfo=zone).astimezone(UTC)
    end = (datetime(day.year, day.month, day.day, tzinfo=zone) + timedelta(days=1)).astimezone(UTC)
    samples: list[SunPathPoint] = []
    assumptions: list[str] = []
    moment = start
    while moment <= end:
        result = source.position(moment, latitude, longitude, elevation_m)
        if result.value is None:
            return Result(value=None, status=result.status, assumptions=result.assumptions, causes=result.causes)
        assumptions = list(result.assumptions)
        samples.append(SunPathPoint(moment.astimezone(zone), result.value.azimuth, result.value.elevation))
        moment += timedelta(minutes=SUN_PATH_STEP_MINUTES)
    points: list[SunPathPoint] = []
    sunrise = sunset = None
    for before, after in zip(samples, samples[1:], strict=False):
        if before.elevation > 0:
            points.append(before)
        if before.elevation <= 0 < after.elevation:
            crossing = _interpolate(before, after)
            sunrise = sunrise or crossing.time
            points.append(crossing)
        elif before.elevation > 0 >= after.elevation:
            crossing = _interpolate(before, after)
            sunset = crossing.time
            points.append(crossing)
    if samples and samples[-1].elevation > 0:
        points.append(samples[-1])
    above = [s for s in samples if s.elevation > 0]
    polar = "night" if not above else ("day" if len(above) == len(samples) else None)
    assumptions += [note("shading.sun_path_sampled_every", minutes=SUN_PATH_STEP_MINUTES)]
    return Result.estimated(SunPath(day=day, points=tuple(points), sunrise=sunrise, sunset=sunset, polar=polar), assumptions)


@dataclass(frozen=True, slots=True)
class MoonPath:
    """The Moon's track over the 24 hours from ``start``: only the parts above the horizon.

    ``segments`` are runs of points above the horizon (a run starts and ends at an interpolated horizon crossing, unless it
    reaches the edge of the window); there are none when the Moon stays below the horizon the whole time, and two when it
    rises, sets and rises again within the window.
    """

    start: datetime
    end: datetime
    segments: tuple[tuple[SunPathPoint, ...], ...]


def moon_path(start: datetime, latitude: float, longitude: float) -> Result[MoonPath]:
    """Sample the Moon every 15 minutes from ``start`` for 24 hours and keep the parts above the geometric horizon."""
    if start.tzinfo is None or start.utcoffset() is None:
        return Result.unknown(note("shading.time_must_time_zone_aware"))
    steps = MOON_PATH_HOURS * 60 // MOON_PATH_STEP_MINUTES
    samples: list[SunPathPoint] = []
    assumptions: list[str] = []
    for i in range(steps + 1):
        moment = start + timedelta(minutes=i * MOON_PATH_STEP_MINUTES)
        result = moon_state(moment, latitude, longitude)
        if result.value is None:
            return Result(value=None, status=result.status, assumptions=result.assumptions, causes=result.causes)
        assumptions = list(result.assumptions)
        samples.append(SunPathPoint(moment, result.value.azimuth, result.value.elevation))
    segments: list[list[SunPathPoint]] = []
    run: list[SunPathPoint] = []
    for before, after in zip(samples, samples[1:], strict=False):
        if before.elevation > 0:
            run.append(before)
        if before.elevation <= 0 < after.elevation:
            run = [_interpolate(before, after)]
        elif before.elevation > 0 >= after.elevation:
            run.append(_interpolate(before, after))
            segments.append(run)
            run = []
    if samples[-1].elevation > 0:
        run.append(samples[-1])
    if run:
        segments.append(run)
    assumptions.append(
        note(
            "shading.sampled_every_minutes_hours_parts",
            moon_path_step_minutes=MOON_PATH_STEP_MINUTES,
            moon_path_hours=MOON_PATH_HOURS,
        )
    )
    end = start + timedelta(hours=MOON_PATH_HOURS)
    return Result.estimated(MoonPath(start=start, end=end, segments=tuple(tuple(s) for s in segments)), assumptions)


def weather_category(condition: str | None) -> str:
    """The view's weather category of a Home Assistant weather condition; ``unknown`` for anything not mapped."""
    if not condition:
        return "unknown"
    return WEATHER_CATEGORIES.get(condition, "unknown")


def finite_number(value: object) -> float | None:
    """A finite float of an entity attribute, else ``None`` (attributes are not trusted to be numbers)."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None

"""Sun position from the NOAA / Meeus low-precision algorithm (pure Python, stdlib only).

Implements ``SunPositionSource``. Azimuth is a compass angle (0 = north, clockwise), elevation is the
geometric elevation above the mathematical horizon (no atmospheric refraction).

``julian_day`` and ``solar_coordinates`` are the shared first half of the calculation (stage W3-A): the moon
(``core/astronomy.py``) needs the Sun's right ascension, declination and distance for its phase (Meeus,
"Astronomical Algorithms", 2nd ed., ch. 25 "Solar coordinates", low accuracy, and ch. 48). ``position`` gives the
same numbers as before the split.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

from .interfaces import SunPosition
from .status import Result
from .texts import note

__all__ = ["ALGORITHM", "NoaaSunPosition", "SolarCoordinates", "julian_day", "solar_coordinates"]

ALGORITHM = note("shading.noaa_meeus_solar_position")
_ASSUMPTIONS = (
    ALGORITHM,
    note("shading.no_atmospheric_refraction_correction_geo"),
    note("shading.site_elevation_not_used_effect"),
)
#: Julian day of the epoch J2000.0 and days per Julian century (Meeus ch. 7 and 12).
J2000 = 2451545.0
JULIAN_CENTURY = 36525.0


def julian_day(when: datetime) -> float:
    """Julian day of an aware time (Gregorian calendar, Meeus ch. 7), counted in UTC."""
    utc = when.astimezone(UTC)
    y, m = utc.year, utc.month
    if m <= 2:
        y, m = y - 1, m + 12
    a = y // 100
    b = 2 - a + a // 4
    day_fraction = (utc.hour + (utc.minute + (utc.second + utc.microsecond / 1e6) / 60.0) / 60.0) / 24.0
    return math.floor(365.25 * (y + 4716)) + math.floor(30.6001 * (m + 1)) + utc.day + b - 1524.5 + day_fraction


@dataclass(frozen=True, slots=True)
class SolarCoordinates:
    """Geocentric apparent position of the Sun (degrees) and its distance (astronomical units)."""

    apparent_longitude: float
    declination: float
    right_ascension: float  # 0..360
    obliquity: float  # true obliquity of the ecliptic, corrected like the apparent longitude
    distance_au: float
    equation_of_time_min: float


def solar_coordinates(jd: float) -> SolarCoordinates:
    """Sun at Julian day ``jd`` (Meeus ch. 25, low accuracy, the equations of the NOAA solar calculator).

    Distance: Meeus eq. 25.5, ``R = 1.000001018 (1 - e^2) / (1 + e cos v)`` with the true anomaly ``v = M + C``.
    """
    app_long, decl, eps, lam, obliq, ecc, ma, centre, eq_time = _solar(jd)
    right_ascension = math.degrees(math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))) % 360.0
    distance = 1.000001018 * (1 - ecc * ecc) / (1 + ecc * math.cos(ma + math.radians(centre)))
    return SolarCoordinates(
        apparent_longitude=app_long % 360.0, declination=math.degrees(decl), right_ascension=right_ascension,
        obliquity=obliq, distance_au=distance, equation_of_time_min=eq_time,
    )  # fmt: skip


def _solar(jd: float) -> tuple[float, float, float, float, float, float, float, float, float]:
    """The raw solar quantities (declination, obliquity and longitude in radians where ``position`` uses them so)."""
    t = (jd - J2000) / JULIAN_CENTURY
    mean_long = (280.46646 + t * (36000.76983 + 0.0003032 * t)) % 360.0
    mean_anom = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    ecc = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    ma = math.radians(mean_anom)
    centre = (
        math.sin(ma) * (1.914602 - t * (0.004817 + 0.000014 * t))
        + math.sin(2 * ma) * (0.019993 - 0.000101 * t)
        + math.sin(3 * ma) * 0.000289
    )
    true_long = mean_long + centre
    omega = 125.04 - 1934.136 * t
    app_long = true_long - 0.00569 - 0.00478 * math.sin(math.radians(omega))
    obliq_mean = 23.0 + (26.0 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60.0) / 60.0
    obliq = obliq_mean + 0.00256 * math.cos(math.radians(omega))
    eps, lam = math.radians(obliq), math.radians(app_long)
    decl = math.asin(math.sin(eps) * math.sin(lam))

    # Equation of time in minutes.
    yy = math.tan(eps / 2.0) ** 2
    l0 = math.radians(mean_long)
    eq_time = 4.0 * math.degrees(
        yy * math.sin(2 * l0)
        - 2 * ecc * math.sin(ma)
        + 4 * ecc * yy * math.sin(ma) * math.cos(2 * l0)
        - 0.5 * yy * yy * math.sin(4 * l0)
        - 1.25 * ecc * ecc * math.sin(2 * ma)
    )
    return app_long, decl, eps, lam, obliq, ecc, ma, centre, eq_time


class NoaaSunPosition:
    """Sun position source using the NOAA solar calculator equations."""

    def position(self, when: datetime, latitude: float, longitude: float, elevation_m: float) -> Result[SunPosition]:
        if when.tzinfo is None or when.utcoffset() is None:
            return Result.unknown(note("shading.time_must_time_zone_aware"))
        for name, value, limit in (("latitude", latitude, 90.0), ("longitude", longitude, 180.0)):
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                return Result.unknown(note("shading.not_finite_number", name=name))
            if abs(value) > limit:
                return Result.unknown(note(
                    "shading.out_range_deg",
                    name=name,
                    value=value,
                    limit=limit,
                ))

        utc = when.astimezone(UTC)
        day_fraction = (utc.hour + (utc.minute + (utc.second + utc.microsecond / 1e6) / 60.0) / 60.0) / 24.0
        _long, decl, _eps, _lam, _obliq, _ecc, _ma, _centre, eq_time = _solar(julian_day(utc))

        minutes_utc = day_fraction * 1440.0
        true_solar_time = (minutes_utc + eq_time + 4.0 * longitude) % 1440.0
        hour_angle = math.radians(true_solar_time / 4.0 - 180.0)

        lat = math.radians(latitude)
        cos_zenith = math.sin(lat) * math.sin(decl) + math.cos(lat) * math.cos(decl) * math.cos(hour_angle)
        cos_zenith = max(-1.0, min(1.0, cos_zenith))
        zenith = math.acos(cos_zenith)
        elevation = 90.0 - math.degrees(zenith)

        # Compass azimuth from the east/north components of the sun direction (stable at the poles/zenith).
        east = -math.cos(decl) * math.sin(hour_angle)
        north = math.sin(decl) * math.cos(lat) - math.cos(decl) * math.cos(hour_angle) * math.sin(lat)
        azimuth = math.degrees(math.atan2(east, north)) % 360.0

        return Result.estimated(SunPosition(azimuth=azimuth, elevation=elevation), _ASSUMPTIONS)

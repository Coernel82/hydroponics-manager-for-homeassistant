"""Moon position and phase (pure Python, stdlib only, no Home Assistant), stage W3-A.

Source of every formula and coefficient: Jean Meeus, "Astronomical Algorithms", 2nd edition, Willmann-Bell 1998:

* ch. 7 Julian day (``core.sun.julian_day``), ch. 12 sidereal time (eq. 12.4), ch. 13 transformation of coordinates
  (eq. 13.3, 13.4, 13.5 and 13.6, here with the azimuth from north like ``core.sun``), ch. 14 parallactic angle
  (eq. 14.1), ch. 22 nutation (the low-accuracy terms, "accurate to 0.5 seconds of arc") and the mean obliquity
  (eq. 22.2), ch. 25 the Sun (``core.sun.solar_coordinates``, low accuracy),
* ch. 47 "Position of the Moon": the mean arguments (eq. 47.1-47.6), the periodic terms of tables 47.A and 47.B and the
  additive terms A1, A2, A3 (accuracy stated by Meeus: about 10 arc seconds in longitude, 4 in latitude),
* ch. 48 "Illuminated fraction of the Moon's disk": the geocentric elongation (eq. 48.2), the phase angle (eq. 48.3),
  the illuminated fraction (eq. 48.1) and the position angle of the Moon's bright limb (eq. 48.5).

Assumptions (named in every result): dynamical time is taken equal to universal time (Delta T is about one minute,
the Moon moves about 0.01 deg in that time); the topocentric elevation corrects the geocentric one by the parallax in
altitude for a spherical Earth, ``arcsin(sin(pi) cos(h))`` (Meeus ch. 40 gives the rigorous form; the change in
azimuth is below 0.01 deg and ignored); no atmospheric refraction (like the Sun in ``core.sun``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from .status import Result
from .sun import J2000, JULIAN_CENTURY, julian_day, solar_coordinates
from .texts import note

__all__ = [
    "MOON_ASSUMPTIONS",
    "MoonEcliptic",
    "MoonIllumination",
    "MoonState",
    "equatorial_to_horizontal",
    "moon_ecliptic",
    "moon_illumination",
    "moon_state",
    "nutation",
    "parallactic_angle",
    "sidereal_time",
]

MOON_ASSUMPTIONS = (
    note("shading.meeus_astronomical_algorithms_2nd_ed"),
    note("shading.dynamical_time_taken_equal_universal"),
    note("shading.topocentric_elevation_by_parallax_altitu"),
)

#: Mean radius of the Earth's equator in km (Meeus ch. 47, used for the equatorial horizontal parallax: sin pi = 6378.14 / Delta).
EARTH_EQUATORIAL_RADIUS_KM = 6378.14
#: Astronomical unit in km (IAU 2012 resolution B2: 149 597 870 700 m).
ASTRONOMICAL_UNIT_KM = 149_597_870.7

# Table 47.A: arguments (D, M, M', F) and coefficients of sum l (1e-6 deg) and sum r (1e-3 km).
_TABLE_47A: tuple[tuple[int, int, int, int, int, int], ...] = (
    (0, 0, 1, 0, 6288774, -20905355), (2, 0, -1, 0, 1274027, -3699111), (2, 0, 0, 0, 658314, -2955968),
    (0, 0, 2, 0, 213618, -569925), (0, 1, 0, 0, -185116, 48888), (0, 0, 0, 2, -114332, -3149),
    (2, 0, -2, 0, 58793, 246158), (2, -1, -1, 0, 57066, -152138), (2, 0, 1, 0, 53322, -170733),
    (2, -1, 0, 0, 45758, -204586), (0, 1, -1, 0, -40923, -129620), (1, 0, 0, 0, -34720, 108743),
    (0, 1, 1, 0, -30383, 104755), (2, 0, 0, -2, 15327, 10321), (0, 0, 1, 2, -12528, 0),
    (0, 0, 1, -2, 10980, 79661), (4, 0, -1, 0, 10675, -34782), (0, 0, 3, 0, 10034, -23210),
    (4, 0, -2, 0, 8548, -21636), (2, 1, -1, 0, -7888, 24208), (2, 1, 0, 0, -6766, 30824),
    (1, 0, -1, 0, -5163, -8379), (1, 1, 0, 0, 4987, -16675), (2, -1, 1, 0, 4036, -12831),
    (2, 0, 2, 0, 3994, -10445), (4, 0, 0, 0, 3861, -11650), (2, 0, -3, 0, 3665, 14403),
    (0, 1, -2, 0, -2689, -7003), (2, 0, -1, 2, -2602, 0), (2, -1, -2, 0, 2390, 10056),
    (1, 0, 1, 0, -2348, 6322), (2, -2, 0, 0, 2236, -9884), (0, 1, 2, 0, -2120, 5751),
    (0, 2, 0, 0, -2069, 0), (2, -2, -1, 0, 2048, -4950), (2, 0, 1, -2, -1773, 4130),
    (2, 0, 0, 2, -1595, 0), (4, -1, -1, 0, 1215, -3958), (0, 0, 2, 2, -1110, 0),
    (3, 0, -1, 0, -892, 3258), (2, 1, 1, 0, -810, 2616), (4, -1, -2, 0, 759, -1897),
    (0, 2, -1, 0, -713, -2117), (2, 2, -1, 0, -700, 2354), (2, 1, -2, 0, 691, 0),
    (2, -1, 0, -2, 596, 0), (4, 0, 1, 0, 549, -1423), (0, 0, 4, 0, 537, -1117),
    (4, -1, 0, 0, 520, -1571), (1, 0, -2, 0, -487, -1739), (2, 1, 0, -2, -399, 0),
    (0, 0, 2, -2, -381, -4421), (1, 1, 1, 0, 351, 0), (3, 0, -2, 0, -340, 0),
    (4, 0, -3, 0, 330, 0), (2, -1, 2, 0, 327, 0), (0, 2, 1, 0, -323, 1165),
    (1, 1, -1, 0, 299, 0), (2, 0, 3, 0, 294, 0), (2, 0, -1, -2, 0, 8752),
)  # fmt: skip

# Table 47.B: arguments (D, M, M', F) and coefficients of sum b (1e-6 deg).
_TABLE_47B: tuple[tuple[int, int, int, int, int], ...] = (
    (0, 0, 0, 1, 5128122), (0, 0, 1, 1, 280602), (0, 0, 1, -1, 277693), (2, 0, 0, -1, 173237),
    (2, 0, -1, 1, 55413), (2, 0, -1, -1, 46271), (2, 0, 0, 1, 32573), (0, 0, 2, 1, 17198),
    (2, 0, 1, -1, 9266), (0, 0, 2, -1, 8822), (2, -1, 0, -1, 8216), (2, 0, -2, -1, 4324),
    (2, 0, 1, 1, 4200), (2, 1, 0, -1, -3359), (2, -1, -1, 1, 2463), (2, -1, 0, 1, 2211),
    (2, -1, -1, -1, 2065), (0, 1, -1, -1, -1870), (4, 0, -1, -1, 1828), (0, 1, 0, 1, -1794),
    (0, 0, 0, 3, -1749), (0, 1, -1, 1, -1565), (1, 0, 0, 1, -1491), (0, 1, 1, 1, -1475),
    (0, 1, 1, -1, -1410), (0, 1, 0, -1, -1344), (1, 0, 0, -1, -1335), (0, 0, 3, 1, 1107),
    (4, 0, 0, -1, 1021), (4, 0, -1, 1, 833), (0, 0, 1, -3, 777), (4, 0, -2, 1, 671),
    (2, 0, 0, -3, 607), (2, 0, 2, -1, 596), (2, -1, 1, -1, 491), (2, 0, -2, 1, -451),
    (0, 0, 3, -1, 439), (2, 0, 2, 1, 422), (2, 0, -3, -1, 421), (2, 1, -1, 1, -366),
    (2, 1, 0, 1, -351), (4, 0, 0, 1, 331), (2, -1, 1, 1, 315), (2, -2, 0, -1, 302),
    (0, 0, 1, 3, -283), (2, 1, 1, -1, -229), (1, 1, 0, -1, 223), (1, 1, 0, 1, 223),
    (0, 1, -2, -1, -220), (2, 1, -1, -1, -220), (1, 0, 1, 1, -185), (2, -1, -2, -1, 181),
    (0, 1, 2, 1, -177), (4, 0, -2, -1, 176), (4, -1, -1, -1, 166), (1, 0, 1, -1, -164),
    (4, 0, 1, -1, 132), (1, 0, -1, -1, -119), (4, -1, 0, -1, 115), (2, -2, 0, 1, 107),
)  # fmt: skip


def _norm(angle: float) -> float:
    return angle % 360.0


def _sin(deg: float) -> float:
    return math.sin(math.radians(deg))


def _cos(deg: float) -> float:
    return math.cos(math.radians(deg))


@dataclass(frozen=True, slots=True)
class MoonEcliptic:
    """Geocentric ecliptic position of the Moon (Meeus ch. 47), referred to the mean equinox of the date.

    ``sum_l``, ``sum_b`` (1e-6 deg) and ``sum_r`` (1e-3 km) are the sums of the periodic terms, kept for the reference
    test against Meeus example 47.a.
    """

    longitude: float  # deg, without nutation
    latitude: float  # deg
    distance_km: float
    parallax: float  # deg, equatorial horizontal parallax
    sum_l: float
    sum_b: float
    sum_r: float


def moon_ecliptic(jde: float) -> MoonEcliptic:
    """Geocentric longitude, latitude and distance of the Moon at the Julian ephemeris day ``jde`` (Meeus ch. 47)."""
    t = (jde - J2000) / JULIAN_CENTURY
    t2, t3, t4 = t * t, t**3, t**4
    lp = _norm(218.3164477 + 481267.88123421 * t - 0.0015786 * t2 + t3 / 538841 - t4 / 65194000)  # eq. 47.1
    d = _norm(297.8501921 + 445267.1114034 * t - 0.0018819 * t2 + t3 / 545868 - t4 / 113065000)  # eq. 47.2
    m = _norm(357.5291092 + 35999.0502909 * t - 0.0001536 * t2 + t3 / 24490000)  # eq. 47.3
    mp = _norm(134.9633964 + 477198.8675055 * t + 0.0087414 * t2 + t3 / 69699 - t4 / 14712000)  # eq. 47.4
    f = _norm(93.2720950 + 483202.0175233 * t - 0.0036539 * t2 - t3 / 3526000 + t4 / 863310000)  # eq. 47.5
    a1 = _norm(119.75 + 131.849 * t)
    a2 = _norm(53.09 + 479264.290 * t)
    a3 = _norm(313.45 + 481266.484 * t)
    e = 1 - 0.002516 * t - 0.0000074 * t2  # eq. 47.6: terms with M are multiplied by E, with 2M by E^2
    sum_l = sum_r = sum_b = 0.0
    for cd, cm, cmp, cf, coef_l, coef_r in _TABLE_47A:
        arg = cd * d + cm * m + cmp * mp + cf * f
        factor = e ** abs(cm)
        sum_l += coef_l * factor * _sin(arg)
        sum_r += coef_r * factor * _cos(arg)
    for cd, cm, cmp, cf, coef_b in _TABLE_47B:
        sum_b += coef_b * e ** abs(cm) * _sin(cd * d + cm * m + cmp * mp + cf * f)
    sum_l += 3958 * _sin(a1) + 1962 * _sin(lp - f) + 318 * _sin(a2)
    sum_b += -2235 * _sin(lp) + 382 * _sin(a3) + 175 * _sin(a1 - f) + 175 * _sin(a1 + f) + 127 * _sin(lp - mp) - 115 * _sin(lp + mp)
    distance = 385000.56 + sum_r / 1000
    return MoonEcliptic(
        longitude=_norm(lp + sum_l / 1e6), latitude=sum_b / 1e6, distance_km=distance,
        parallax=math.degrees(math.asin(EARTH_EQUATORIAL_RADIUS_KM / distance)), sum_l=sum_l, sum_b=sum_b, sum_r=sum_r,
    )  # fmt: skip


def nutation(jde: float) -> tuple[float, float, float]:
    """Nutation in longitude and obliquity and the true obliquity, all in degrees (Meeus ch. 22, low accuracy)."""
    t = (jde - J2000) / JULIAN_CENTURY
    omega = 125.04452 - 1934.136261 * t
    l_sun = 280.4665 + 36000.7698 * t
    l_moon = 218.3165 + 481267.8813 * t
    dpsi = (-17.20 * _sin(omega) - 1.32 * _sin(2 * l_sun) - 0.23 * _sin(2 * l_moon) + 0.21 * _sin(2 * omega)) / 3600
    deps = (9.20 * _cos(omega) + 0.57 * _cos(2 * l_sun) + 0.10 * _cos(2 * l_moon) - 0.09 * _cos(2 * omega)) / 3600
    eps0 = 23.0 + 26.0 / 60 + (21.448 - 46.8150 * t - 0.00059 * t * t + 0.001813 * t**3) / 3600  # eq. 22.2
    return dpsi, deps, eps0 + deps


def sidereal_time(jd: float) -> float:
    """Apparent sidereal time at Greenwich in degrees (Meeus eq. 12.4 plus the nutation in right ascension)."""
    t = (jd - J2000) / JULIAN_CENTURY
    mean = 280.46061837 + 360.98564736629 * (jd - J2000) + 0.000387933 * t * t - t**3 / 38710000
    dpsi, _deps, eps = nutation(jd)
    return _norm(mean + dpsi * _cos(eps))


def _ecliptic_to_equatorial(longitude: float, latitude: float, obliquity: float) -> tuple[float, float]:
    """Right ascension and declination in degrees (Meeus eq. 13.3 and 13.4)."""
    lam, beta, eps = math.radians(longitude), math.radians(latitude), math.radians(obliquity)
    alpha = math.atan2(math.sin(lam) * math.cos(eps) - math.tan(beta) * math.sin(eps), math.cos(lam))
    delta = math.asin(math.sin(beta) * math.cos(eps) + math.cos(beta) * math.sin(eps) * math.sin(lam))
    return _norm(math.degrees(alpha)), math.degrees(delta)


def equatorial_to_horizontal(
    right_ascension: float, declination: float, latitude: float, longitude: float, sidereal: float
) -> tuple[float, float, float]:
    """Compass azimuth (0 = north, clockwise), elevation and local hour angle in degrees (Meeus ch. 13).

    ``longitude`` is east-positive (Meeus counts it west-positive, so the hour angle is ``theta + L_east - alpha``).
    """
    hour = _norm(sidereal + longitude - right_ascension)
    h, phi, dec = math.radians(hour), math.radians(latitude), math.radians(declination)
    elevation = math.degrees(math.asin(math.sin(phi) * math.sin(dec) + math.cos(phi) * math.cos(dec) * math.cos(h)))
    east = -math.cos(dec) * math.sin(h)
    north = math.sin(dec) * math.cos(phi) - math.cos(dec) * math.cos(h) * math.sin(phi)
    return _norm(math.degrees(math.atan2(east, north))), elevation, hour


def parallactic_angle(hour_angle: float, latitude: float, declination: float) -> float:
    """Parallactic angle q in degrees (Meeus eq. 14.1): the angle at the body between the north pole and the zenith."""
    h, phi, dec = math.radians(hour_angle), math.radians(latitude), math.radians(declination)
    return math.degrees(math.atan2(math.sin(h), math.tan(phi) * math.cos(dec) - math.sin(dec) * math.cos(h)))


@dataclass(frozen=True, slots=True)
class MoonIllumination:
    """Phase of the Moon (Meeus ch. 48)."""

    elongation: float  # deg, geocentric elongation from the Sun (psi, 0..180)
    phase_angle: float  # deg, i (0 = full, 180 = new)
    illuminated_fraction: float  # k, 0..1
    bright_limb_angle: float  # deg, chi: position angle of the midpoint of the bright limb, from north through east


def moon_illumination(  # noqa: PLR0913
    moon_ra: float, moon_dec: float, moon_distance_km: float, sun_ra: float, sun_dec: float, sun_distance_km: float
) -> MoonIllumination:
    """Illuminated fraction and bright limb from the geocentric positions of Moon and Sun (Meeus ch. 48)."""
    a, d, a0, d0 = (math.radians(v) for v in (moon_ra, moon_dec, sun_ra, sun_dec))
    cos_psi = math.sin(d0) * math.sin(d) + math.cos(d0) * math.cos(d) * math.cos(a0 - a)  # eq. 48.2
    psi = math.acos(max(-1.0, min(1.0, cos_psi)))
    i = math.atan2(sun_distance_km * math.sin(psi), moon_distance_km - sun_distance_km * math.cos(psi))  # eq. 48.3
    chi = math.atan2(
        math.cos(d0) * math.sin(a0 - a), math.sin(d0) * math.cos(d) - math.cos(d0) * math.sin(d) * math.cos(a0 - a)
    )  # eq. 48.5
    return MoonIllumination(
        elongation=math.degrees(psi), phase_angle=math.degrees(i), illuminated_fraction=(1 + math.cos(i)) / 2,
        bright_limb_angle=_norm(math.degrees(chi)),
    )  # fmt: skip


@dataclass(frozen=True, slots=True)
class MoonState:
    """The Moon for an observer: where it stands and how it looks (angles in degrees)."""

    azimuth: float  # compass, 0 = north, clockwise
    elevation: float  # topocentric, no refraction
    geocentric_elevation: float
    distance_km: float
    illuminated_fraction: float  # 0..1
    phase_angle: float  # 0 = full, 180 = new
    elongation: float  # 0..180 from the Sun
    waxing: bool  # True from new to full Moon (the Moon east of the Sun)
    #: Position angle of the midpoint of the bright limb, from the celestial north through east (Meeus chi).
    bright_limb_angle: float
    #: Parallactic angle q (Meeus eq. 14.1).
    parallactic_angle: float
    #: chi - q: the bright limb's position angle measured from the observer's zenith (Meeus ch. 48: the angle that shows
    #: the tilt of the lit side as seen in the sky), 0..360, counter-clockwise on the sky as seen by the observer.
    bright_limb_zenith_angle: float


def moon_state(when: datetime, latitude: float, longitude: float) -> Result[MoonState]:
    """The Moon at ``when`` for an observer at ``latitude``/``longitude`` (degrees, east-positive). Estimated."""
    if when.tzinfo is None or when.utcoffset() is None:
        return Result.unknown(note("shading.time_must_time_zone_aware"))
    for name, value, limit in (("latitude", latitude, 90.0), ("longitude", longitude, 180.0)):
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            return Result.unknown(note("shading.not_finite_number", name=name))
        if abs(value) > limit:
            return Result.unknown(note("shading.out_range_deg", name=name, value=value, limit=limit))
    jd = julian_day(when)  # dynamical time taken equal to universal time (see MOON_ASSUMPTIONS)
    moon = moon_ecliptic(jd)
    dpsi, _deps, eps = nutation(jd)
    apparent_longitude = _norm(moon.longitude + dpsi)
    ra, dec = _ecliptic_to_equatorial(apparent_longitude, moon.latitude, eps)
    azimuth, geo_elevation, hour = equatorial_to_horizontal(ra, dec, latitude, longitude, sidereal_time(jd))
    # Parallax in altitude for a spherical Earth: the observer sees the Moon lower than the Earth's centre does.
    elevation = geo_elevation - math.degrees(math.asin(_sin(moon.parallax) * _cos(geo_elevation)))
    sun = solar_coordinates(jd)
    phase = moon_illumination(ra, dec, moon.distance_km, sun.right_ascension, sun.declination, sun.distance_au * ASTRONOMICAL_UNIT_KM)
    q = parallactic_angle(hour, latitude, dec)
    state = MoonState(
        azimuth=azimuth, elevation=elevation, geocentric_elevation=geo_elevation, distance_km=moon.distance_km,
        illuminated_fraction=phase.illuminated_fraction, phase_angle=phase.phase_angle, elongation=phase.elongation,
        waxing=_sin(apparent_longitude - sun.apparent_longitude) > 0, bright_limb_angle=phase.bright_limb_angle,
        parallactic_angle=q, bright_limb_zenith_angle=_norm(phase.bright_limb_angle - q),
    )  # fmt: skip
    return Result.estimated(state, MOON_ASSUMPTIONS)

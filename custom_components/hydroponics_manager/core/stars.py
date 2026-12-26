"""Bright stars for the night sky of the realistic view (stage 3D; pure Python, stdlib only, no Home Assistant).

The catalogue is a data file (``core/data/bright_stars.json``) with its source, licence statement, access date and selection rule
stored in the same file: the stars of the HYG Database 4.1 that have a Yale Bright Star number and a visual magnitude of 3.95 or
brighter (CC BY-SA 4.0, see the file header). Positions are mean J2000.0 equatorial coordinates.

Where a star stands for an observer is computed like the Sun and the Moon (``core.astronomy``): Julian day of an aware time
(``core.sun.julian_day``), apparent sidereal time at Greenwich (Meeus ch. 12) and the transformation to the horizon system
(Meeus ch. 13), with the azimuth from north, clockwise. New is the precession from J2000.0 to the date: the rigorous method of
Meeus ch. 21 (eq. 21.2 and 21.4 with the initial epoch J2000.0, so ``T = 0`` in the series for zeta, z and theta).

Left out and named in the result's assumptions: nutation and annual aberration (each below 0.01 degree), proper motion (at most
about 3.7 arc seconds per year in this catalogue, 0.03 degree since J2000.0) and atmospheric refraction (geometric elevation). A star
below the geometric horizon is not listed.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any

from .astronomy import equatorial_to_horizontal, sidereal_time
from .status import Result
from .sun import J2000, JULIAN_CENTURY, julian_day
from .texts import note

__all__ = [
    "CATALOGUE_FILE",
    "CatalogueStar",
    "StarField",
    "StarPosition",
    "catalogue_info",
    "catalogue_stars",
    "precess_from_j2000",
    "star_positions",
]

CATALOGUE_FILE = Path(__file__).parent / "data" / "bright_stars.json"
_ARCSEC = 1.0 / 3600.0
_DECIMALS = 4  # 0.0001 degree = 0.36 arc seconds, far below what is drawn


@dataclass(frozen=True, slots=True)
class CatalogueStar:
    """One catalogue row: mean J2000.0 place, visual magnitude V and colour index B-V (``None`` where the catalogue has none)."""

    hr: int  # number in the Yale Bright Star Catalogue
    name: str | None  # proper name, if the catalogue has one
    right_ascension: float  # deg
    declination: float  # deg
    magnitude: float
    bv: float | None


@dataclass(frozen=True, slots=True)
class StarPosition:
    """A star in the sky of an observer (degrees; azimuth is the compass bearing, 0 = north, clockwise)."""

    id: str  # "HR" plus the Yale Bright Star number
    name: str | None
    azimuth: float
    elevation: float
    magnitude: float
    bv: float | None


@dataclass(frozen=True, slots=True)
class StarField:
    """The stars above the horizon, brightest first; ``count`` is their number."""

    stars: tuple[StarPosition, ...]
    count: int


@cache
def _load() -> tuple[dict[str, Any], tuple[CatalogueStar, ...]]:
    document = json.loads(CATALOGUE_FILE.read_text(encoding="utf-8"))
    stars = tuple(CatalogueStar(hr, name, ra, dec, mag, bv) for hr, name, ra, dec, mag, bv in document.pop("stars"))
    return document, stars


def catalogue_info() -> dict[str, Any]:
    """The header of the data file: catalogue, edition, source, licence (verbatim), access date, selection rule, epoch."""
    return dict(_load()[0])


def catalogue_stars() -> tuple[CatalogueStar, ...]:
    """Every star of the data file, sorted by magnitude (brightest first)."""
    return _load()[1]


def precess_from_j2000(right_ascension: float, declination: float, jd: float) -> tuple[float, float]:
    """Right ascension and declination (degrees) of a J2000.0 position at the Julian day ``jd`` (Meeus ch. 21, rigorous).

    Mean equator and equinox of the date, without proper motion, nutation and aberration.
    """
    t = (jd - J2000) / JULIAN_CENTURY
    zeta = math.radians((2306.2181 * t + 0.30188 * t * t + 0.017998 * t**3) * _ARCSEC)
    z = math.radians((2306.2181 * t + 1.09468 * t * t + 0.018203 * t**3) * _ARCSEC)
    theta = math.radians((2004.3109 * t - 0.42665 * t * t - 0.041833 * t**3) * _ARCSEC)
    alpha, delta = math.radians(right_ascension), math.radians(declination)
    a = math.cos(delta) * math.sin(alpha + zeta)
    b = math.cos(theta) * math.cos(delta) * math.cos(alpha + zeta) - math.sin(theta) * math.sin(delta)
    c = math.sin(theta) * math.cos(delta) * math.cos(alpha + zeta) + math.cos(theta) * math.sin(delta)
    ra = math.degrees(math.atan2(a, b) + z) % 360.0
    return ra, math.degrees(math.asin(max(-1.0, min(1.0, c))))


def _assumptions(limit_magnitude: float | None) -> tuple[str, ...]:
    info, stars = _load()
    limit = max(s.magnitude for s in stars) if limit_magnitude is None else min(limit_magnitude, max(s.magnitude for s in stars))
    count = sum(1 for s in stars if s.magnitude <= limit)
    return (
        note("stars.catalogue_subset", count=count, limit_magnitude=limit),
        note("stars.precession_meeus_rigorous"),
        note("stars.nutation_aberration_left_out"),
        note("stars.proper_motion_left_out", arcsec_per_year=round(info["max_proper_motion_mas_per_year"] / 1000.0, 1)),
        note("shading.no_atmospheric_refraction_correction_geo"),
        note("stars.below_horizon_not_listed"),
    )


def star_positions(
    when: datetime, latitude: float | None, longitude: float | None, limit_magnitude: float | None = None
) -> Result[StarField]:
    """The catalogue stars above the geometric horizon at ``when`` for an observer at ``latitude``/``longitude`` (degrees, east-positive).

    Estimated. Stars below the horizon are dropped, the others are listed brightest first. ``limit_magnitude`` keeps only stars with
    V up to that value (``None``: the whole catalogue). A missing site (``None``) gives status ``unknown``: nothing is assumed for it.
    """
    if latitude is None or longitude is None:
        return Result.unknown(note("stars.site_not_set"))
    if when.tzinfo is None or when.utcoffset() is None:
        return Result.unknown(note("shading.time_must_time_zone_aware"))
    for name, value, limit in (("latitude", latitude, 90.0), ("longitude", longitude, 180.0)):
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            return Result.unknown(note("shading.not_finite_number", name=name))
        if abs(value) > limit:
            return Result.unknown(note("shading.out_range_deg", name=name, value=value, limit=limit))
    if limit_magnitude is not None and (
        not isinstance(limit_magnitude, (int, float)) or isinstance(limit_magnitude, bool) or not math.isfinite(limit_magnitude)
    ):
        return Result.unknown(note("shading.not_finite_number", name="limit_magnitude"))
    jd = julian_day(when)
    sidereal = sidereal_time(jd)
    listed: list[StarPosition] = []
    for star in catalogue_stars():
        if limit_magnitude is not None and star.magnitude > limit_magnitude:
            continue
        ra, dec = precess_from_j2000(star.right_ascension, star.declination, jd)
        azimuth, elevation, _hour = equatorial_to_horizontal(ra, dec, latitude, longitude, sidereal)
        if elevation <= 0.0:
            continue
        listed.append(
            StarPosition(
                id=f"HR{star.hr}", name=star.name, azimuth=round(azimuth, _DECIMALS), elevation=round(elevation, _DECIMALS),
                magnitude=star.magnitude, bv=star.bv,
            )
        )  # fmt: skip
    return Result.estimated(StarField(stars=tuple(listed), count=len(listed)), _assumptions(limit_magnitude))

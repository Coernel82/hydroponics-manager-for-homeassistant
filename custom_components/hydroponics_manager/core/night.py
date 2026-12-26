"""Night test from the sun position (pure Python, no Home Assistant imports).

``is_night`` is true when the geometric sun elevation (NOAA/Meeus, ``core/sun.py``) is below 0 degrees. Assumption: no
atmospheric refraction and no disc radius, so "night" begins a few minutes before the visible sunset and ends a few
minutes after the visible sunrise; twilight is not distinguished and counts as night.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from .sun import NoaaSunPosition
from .texts import note

__all__ = ["ASSUMPTION", "is_night", "night_hours_for"]

ASSUMPTION = note("misc.night_means_sun_elevation_below")
_SUN = NoaaSunPosition()


def is_night(when: datetime, latitude: float, longitude: float) -> bool:
    """Return True when the sun is below the mathematical horizon at the site; raise ``ValueError`` on bad input."""
    result = _SUN.position(when, latitude, longitude, 0.0)
    if result.value is None:
        raise ValueError("; ".join(result.causes) or "sun position not computable")
    return result.value.elevation < 0.0


def night_hours_for(latitude: float, longitude: float) -> Callable[[datetime], bool]:
    """Return a ``night_hours`` callable for a site; the coordinates are checked once, here."""
    is_night(datetime(2000, 1, 1, 12, 0).astimezone(), latitude, longitude)  # raises ValueError if unusable
    return lambda when: is_night(when, latitude, longitude)

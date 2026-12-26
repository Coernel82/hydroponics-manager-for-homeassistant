"""Compass directions of headings (pure, no Home Assistant imports).

A spot's heading is a plan angle, clockwise from the greenhouse x-axis. The greenhouse's ``compass_angle`` is the compass
direction of that x-axis, so the compass bearing of a heading is ``(compass_angle + heading) mod 360`` (the same rule
``core/slotgen.py`` uses for slot azimuths). Stage P4R.
"""

from __future__ import annotations

__all__ = ["COMPASS_POINTS", "bearing_of_heading", "compass_point", "heading_of_bearing"]

#: The eight compass points in the order of the bearings 0, 45, ... 315 degrees (keys, not texts).
COMPASS_POINTS: tuple[str, ...] = ("n", "ne", "e", "se", "s", "sw", "w", "nw")
_FULL_CIRCLE = 360.0
_STEP = 45.0


def bearing_of_heading(compass_angle: float, heading: float) -> float:
    """Compass bearing (0 = north, clockwise, in 0..360) of a plan heading."""
    return (compass_angle + heading) % _FULL_CIRCLE


def heading_of_bearing(compass_angle: float, bearing: float) -> float:
    """Plan heading (clockwise from the x-axis, in 0..360) that points to a compass bearing."""
    return (bearing - compass_angle) % _FULL_CIRCLE


def compass_point(bearing: float) -> str:
    """Key of the nearest of the eight compass points; the borders (22.5, 67.5, ...) go to the point clockwise of them."""
    return COMPASS_POINTS[int(((bearing % _FULL_CIRCLE) + _STEP / 2) // _STEP) % len(COMPASS_POINTS)]

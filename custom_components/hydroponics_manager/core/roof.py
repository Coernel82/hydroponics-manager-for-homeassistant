"""The simple gable roof the growth check (module B) and the scene of the isometric view (stage W3-A) assume.

Assumption: the floor plan is an axis-aligned rectangle, the ridge runs along its longer side and the eaves are the
long sides, so the roof rises linearly from the eave height at a long side to the ridge height in the middle. A square
plan puts the ridge along x. Nothing else about the roof is stored (no roof shape field exists).
"""

from __future__ import annotations

from dataclasses import dataclass

from .model.greenhouse import Greenhouse
from .texts import note

__all__ = ["GABLE_ASSUMPTION", "GableRoof", "gable_roof", "roof_height_at"]

GABLE_ASSUMPTION = (
    note("misc.roof_height_at_slot_assumes")
)
_AREA_TOLERANCE = 1e-6


@dataclass(frozen=True, slots=True)
class GableRoof:
    """The rectangle of the floor plan and the axis the ridge runs along (``x`` or ``y``)."""

    min_x: float
    min_y: float
    max_x: float
    max_y: float
    width: float  # along x
    depth: float  # along y
    ridge_axis: str


def gable_roof(greenhouse: Greenhouse) -> GableRoof | None:
    """The assumed gable of an axis-aligned rectangular floor plan; ``None`` for any other plan (heights not needed)."""
    plan = greenhouse.floor_plan
    if len(plan) < 3:  # noqa: PLR2004
        return None
    xs, ys = [p[0] for p in plan], [p[1] for p in plan]
    width, depth = max(xs) - min(xs), max(ys) - min(ys)
    area = abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(plan, (*plan[1:], plan[0]), strict=True))) / 2
    if width <= 0 or depth <= 0 or abs(area - width * depth) > _AREA_TOLERANCE * width * depth:
        return None
    return GableRoof(
        min_x=min(xs), min_y=min(ys), max_x=max(xs), max_y=max(ys), width=width, depth=depth,
        ridge_axis="x" if width >= depth else "y",
    )  # fmt: skip


def roof_height_at(greenhouse: Greenhouse, x: float, y: float) -> float | None:
    """Roof height above the point (x, y) under the assumed gable; ``None`` without heights, gable or outside the plan."""
    if greenhouse.eave_height is None or greenhouse.ridge_height is None:
        return None
    roof = gable_roof(greenhouse)
    if roof is None:
        return None
    if not (roof.min_x <= x <= roof.max_x and roof.min_y <= y <= roof.max_y):
        return None
    across, low, size = (y, roof.min_y, roof.depth) if roof.ridge_axis == "x" else (x, roof.min_x, roof.width)
    offset = abs(across - (low + size / 2)) / (size / 2)  # 0 at the ridge, 1 at an eave
    return greenhouse.ridge_height - (greenhouse.ridge_height - greenhouse.eave_height) * offset

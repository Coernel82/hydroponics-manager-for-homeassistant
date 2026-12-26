"""Slot generation: computes the slots of a spot from its container type (pure geometry, stores nothing).

Frame (spec "Koordinaten und Ausrichtung"): right-handed, z up, x along a wall, y = x rotated 90 deg
counter-clockwise seen from above. A heading ``h`` is measured CLOCKWISE seen from above against the
x-axis, so the plan direction of angle ``theta`` is ``(cos theta, -sin theta)``; heading 90 deg points to -y.
A compass azimuth is ``compass_angle + clockwise plan angle`` modulo 360.

Reference point of a spot is the centre of its base; slot height is
``spot.z + first_slot_height + level * level_spacing`` (``first_slot_height`` None counts as 0 because the
slot cannot be placed otherwise; spacings and the ring radius must be set when they matter).

Planar reading (grid + planar, e.g. a plant wall):
- The front faces the heading ``f = (cos h, -sin h)``; front azimuth = ``(compass + h) mod 360``.
- Row 0 is the lowest row (``row * row_spacing`` above the first slot height).
- Column 0 is the LEFT-most column for a viewer standing in front of the face, looking against the facing
  direction. Columns increase along ``u = (sin h, cos h)`` (heading 0: column 0 is at the -y end).
  Columns are centred on the reference point.
- Back side (only if ``container.sides == 2``): azimuth + 180 and columns are numbered as seen from the back,
  i.e. the position along ``u`` is mirrored. The plane passes through the base centre (no depth offset).
- Grid + no orientation (horizontal table): rows run along ``f`` (depth), columns along ``u``, both centred,
  all slots on one height; azimuth None.
"""

from __future__ import annotations

import dataclasses
import math

from .errors import ValidationFailed
from .ids import new_id
from .model.common import CountDirection, Layout, OrientationModel
from .model.container import ContainerType, Slot, SlotSide, Spot

__all__ = ["generate_slots", "refresh_slots"]

_FULL_CIRCLE = 360.0
_MAX_SIDES = 2


def refresh_slots(container: ContainerType, spot: Spot, compass_angle: float, stored: list[Slot]) -> list[Slot]:
    """Recompute the cached geometry (x, y, z, azimuth) of the stored slots of ``spot``, keeping their ids.

    Occupancies reference the slot ids, so slots are matched by (level, index, side), never replaced. A stored slot
    without a match in the fresh layout is returned unchanged. Raises like ``generate_slots``.
    """
    fresh = {(s.level, s.index, s.side): s for s in generate_slots(container, spot, compass_angle)}
    refreshed = []
    for slot in stored:
        match = fresh.get((slot.level, slot.index, slot.side))
        if match is None:
            refreshed.append(slot)
            continue
        refreshed.append(dataclasses.replace(slot, x=match.x, y=match.y, z=match.z, azimuth=match.azimuth))
    return refreshed


def generate_slots(container: ContainerType, spot: Spot, compass_angle: float) -> list[Slot]:
    """Return fresh slots for ``spot``. Raises ValidationFailed for invalid or unsupported containers."""
    container.validate()
    layout, model = container.layout, container.orientation_model
    if (model is OrientationModel.RADIAL and layout is not Layout.RING) or (
        model is OrientationModel.PLANAR and layout not in (Layout.GRID, Layout.SINGLE)
    ):
        raise ValidationFailed("unsupported_layout_combination", layout=layout.value, orientation_model=model.value)
    if layout is Layout.RING:
        return _ring(container, spot, compass_angle)
    if layout is Layout.GRID:
        return _grid(container, spot, compass_angle)
    return [_slot(spot, 0, 0, None, spot.x, spot.y, _base_z(container, spot), _single_azimuth(model, spot, compass_angle))]


def _single_azimuth(model: OrientationModel, spot: Spot, compass_angle: float) -> float | None:
    return _norm(compass_angle + spot.heading) if model is OrientationModel.PLANAR else None


def _norm(angle: float) -> float:
    return angle % _FULL_CIRCLE


def _base_z(container: ContainerType, spot: Spot) -> float:
    return spot.z + (container.first_slot_height or 0.0)


def _need(container: ContainerType, field: str, needed: bool = True) -> float:  # noqa: FBT001, FBT002
    value = getattr(container, field)
    if value is None:
        if needed:
            raise ValidationFailed("missing_geometry_value", field=field)
        return 0.0
    return float(value)


def _slot(  # noqa: PLR0913
    spot: Spot, level: int, index: int, side: SlotSide | None, x: float, y: float, z: float, azimuth: float | None
) -> Slot:
    return Slot(id=new_id("slot"), spot_id=spot.id, level=level, index=index, side=side, x=x, y=y, z=z, azimuth=azimuth)


def _ring(container: ContainerType, spot: Spot, compass_angle: float) -> list[Slot]:
    levels = container.levels or 1
    count = container.slots_per_level or 1
    radius = _need(container, "ring_radius")
    spacing = _need(container, "level_spacing", levels > 1)
    offset = container.level_offset or 0.0
    direction = 1.0 if container.count_direction is CountDirection.CLOCKWISE else -1.0
    base_z = _base_z(container, spot)
    radial = container.orientation_model is OrientationModel.RADIAL
    slots: list[Slot] = []
    for level in range(levels):
        for index in range(count):
            plan = spot.heading + direction * (index * _FULL_CIRCLE / count + level * offset)
            rad = math.radians(plan)
            azimuth = _norm(compass_angle + plan) if radial else None
            slots.append(
                _slot(
                    spot, level, index, None,
                    spot.x + radius * math.cos(rad), spot.y - radius * math.sin(rad),
                    base_z + level * spacing, azimuth,
                )
            )  # fmt: skip
    return slots


def _grid(container: ContainerType, spot: Spot, compass_angle: float) -> list[Slot]:
    rows, cols = container.rows or 1, container.columns or 1
    row_sp = _need(container, "row_spacing", rows > 1)
    col_sp = _need(container, "column_spacing", cols > 1)
    sides = container.sides or 1
    if sides > _MAX_SIDES:
        raise ValidationFailed("unsupported_sides", sides=sides)
    h = math.radians(spot.heading)
    fx, fy = math.cos(h), -math.sin(h)  # facing direction
    ux, uy = math.sin(h), math.cos(h)  # column direction
    base_z = _base_z(container, spot)
    slots: list[Slot] = []
    if container.orientation_model is OrientationModel.NONE:
        for row in range(rows):
            depth = (row - (rows - 1) / 2) * row_sp
            for col in range(cols):
                lateral = (col - (cols - 1) / 2) * col_sp
                slots.append(_slot(spot, row, col, None, spot.x + depth * fx + lateral * ux,
                                   spot.y + depth * fy + lateral * uy, base_z, None))  # fmt: skip
        return slots
    front_azimuth = _norm(compass_angle + spot.heading)
    for row in range(rows):
        for side in (SlotSide.FRONT, SlotSide.BACK)[:sides]:
            sign = 1.0 if side is SlotSide.FRONT else -1.0
            azimuth = front_azimuth if side is SlotSide.FRONT else _norm(front_azimuth + 180.0)
            for col in range(cols):
                lateral = sign * (col - (cols - 1) / 2) * col_sp
                slots.append(_slot(spot, row, col, side, spot.x + lateral * ux, spot.y + lateral * uy,
                                   base_z + row * row_sp, azimuth))  # fmt: skip
    return slots

"""Container type, spot (concrete container) and slot.

Units: m, l, deg. Heading is clockwise from the greenhouse x-axis; slot azimuth is a compass angle
(0 = north, clockwise, None = not applicable). No Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ..errors import ValidationFailed
from .common import BodyShape, CountDirection, Layout, OrientationModel, Record
from .crops import GrowingSystem

__all__ = ["ContainerType", "Slot", "SlotSide", "Spot"]


class SlotSide(StrEnum):
    """Side of a wall-type container."""

    FRONT = "front"
    BACK = "back"


@dataclass(slots=True, kw_only=True)
class ContainerType(Record):
    """Container template. Grid uses rows/columns, ring uses levels/slots per level, single has one slot."""

    layout: Layout = Layout.SINGLE
    orientation_model: OrientationModel = OrientationModel.NONE
    count_direction: CountDirection = CountDirection.CLOCKWISE
    # grid parameters
    rows: int | None = None
    columns: int | None = None
    row_spacing: float | None = None  # m
    column_spacing: float | None = None  # m
    # ring / tower parameters
    levels: int | None = None
    slots_per_level: int | None = None
    level_spacing: float | None = None  # m
    ring_radius: float | None = None  # m
    level_offset: float | None = None  # deg, rotation of each level against the one below
    sides: int | None = None  # e.g. 2 for a double-sided wall
    first_slot_height: float | None = None  # m, lowest slots above the base
    # body for the geometry
    body_shape: BodyShape = BodyShape.CYLINDER
    #: Where the body shape comes from when the user has not stated it: ``developer_default`` = a shipped template's
    #: labelled default shape (tower = cylinder, wall and bucket = box; the sizes stay ``None``); ``None`` = the user's
    #: own value or the model default. Setting the shape by hand clears it.
    body_shape_origin: str | None = None
    body_diameter: float | None = None  # m, cylinder
    #: A box lies with its length along the spot's heading; a planar container (a plant wall) faces its heading, so its
    #: length runs along the face (the columns) and its width is the thickness (the length axis is the heading + 90 deg).
    body_length: float | None = None  # m, box
    body_width: float | None = None  # m, box
    body_height: float | None = None  # m
    volume: float | None = None  # l
    material: str = ""
    #: What kind of growing system the container is in the vocabulary of the registry traits (tower, bucket, ...), so the
    #: planting assistant can match a crop's rated systems to the user's containers; ``None`` = not stated (the
    #: assistant then cannot use the container). A completed shipped template keeps the system of its template.
    growing_system: GrowingSystem | None = None

    def validate(self) -> None:
        """Counts and spacings must be positive when set; a grid needs rows and columns, a ring levels and slots."""
        for key in ("rows", "columns", "levels", "slots_per_level", "sides"):
            value = getattr(self, key)
            if value is not None and value < 1:
                raise ValidationFailed("must_be_positive", field=key, value=value)
        if self.layout is Layout.GRID and (self.rows is None or self.columns is None):
            raise ValidationFailed("grid_needs_rows_columns")
        if self.layout is Layout.RING and (self.levels is None or self.slots_per_level is None):
            raise ValidationFailed("ring_needs_levels_slots")


@dataclass(slots=True, kw_only=True)
class Spot(Record):
    """A concrete container in a greenhouse."""

    container_type_id: str = ""
    greenhouse_id: str = ""
    x: float = 0.0  # m, reference point = centre of base
    y: float = 0.0  # m
    z: float = 0.0  # m, base height (0 = floor)
    heading: float = 0.0  # deg, clockwise from the greenhouse x-axis
    circuit_id: str | None = None
    light_zone_id: str | None = None


@dataclass(slots=True, kw_only=True)
class Slot(Record):
    """One planting position of a spot. Computed fields are caches, recomputable at any time."""

    spot_id: str = ""
    level: int = 0  # level (tower) or row (grid), 0 = lowest
    index: int = 0  # slot index (tower) or column (grid)
    side: SlotSide | None = None
    # computed
    x: float | None = None  # m
    y: float | None = None  # m
    z: float | None = None  # m
    azimuth: float | None = None  # deg compass, None = not applicable
    light_factor: float | None = None  # relative, from the shading model

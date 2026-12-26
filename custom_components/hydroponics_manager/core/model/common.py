"""Shared base class and enums of the data model. No Home Assistant imports.

Conventions for every model module:
- ``@dataclass(slots=True, kw_only=True)``; English names from the term table (spec section 3).
- Internal units are fixed (see ``core/units.py``); optional technical values are ``None`` = "not set" (never an invented default).
- Objects with history are archived (``archived=True``), not deleted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from ..ids import new_id


@dataclass(slots=True, kw_only=True)
class Record:
    """Base of all stored objects: stable random ID, changeable name, archive flag."""

    id: str = field(default_factory=new_id)
    name: str = ""
    archived: bool = False
    demo: bool = False  # part of the switchable demo data (see ``core/demo.py``)


class Layout(StrEnum):
    """Container geometry kind."""

    GRID = "grid"
    RING = "ring"
    SINGLE = "single"


class OrientationModel(StrEnum):
    """How slots of a container are oriented (fixed property of the installation)."""

    RADIAL = "radial"
    PLANAR = "planar"
    NONE = "none"


class CountDirection(StrEnum):
    """Direction in which slots are numbered, seen from above."""

    CLOCKWISE = "clockwise"
    COUNTERCLOCKWISE = "counterclockwise"


class BodyShape(StrEnum):
    """Simple body used for the geometry."""

    CYLINDER = "cylinder"
    BOX = "box"


class EvidenceLevel(StrEnum):
    """What kind of source stands behind a value (separate from the validation marks)."""

    UNIVERSITY_EXTENSION = "university_extension"
    TEXTBOOK = "textbook"
    STUDY = "study"  # a published trial or experiment (operating values, not necessarily a recommendation)
    OFFICIAL_STATISTICS = "official_statistics"  # national statistics or an official recommendation body
    DATABASE = "database"  # a curated database (botanical names, food composition)
    VENDOR = "vendor"
    RULE_OF_THUMB = "rule_of_thumb"
    EXPERIENCE = "experience"
    COMMUNITY_EXPERIENCE = "community_experience"
    UNSET = "unset"


class ValidationMark(StrEnum):
    """Independent validation marks (a set, not a ranking)."""

    TAKEN_OVER = "taken_over"
    SOURCE_CHECKED = "source_checked"
    COMPUTATIONALLY_CONSISTENT = "computationally_consistent"
    EXPERT_VALIDATED = "expert_validated"
    DEVIATING = "deviating"
    NOT_CONCLUSIVELY_CHECKABLE = "not_conclusively_checkable"
    CONTRADICTORY = "contradictory"


class EventOrigin(StrEnum):
    """Planned versus actual."""

    PLANNED = "planned"
    ACTUAL = "actual"


@dataclass(slots=True, kw_only=True)
class ModelStateInfo:
    """Provenance of a learned model parameter (model state, never a measurement)."""

    origin: str = ""
    valid_from: datetime | None = None
    valid_until: datetime | None = None

"""Domain errors. They carry a translation key so the HA layer can raise a translated error."""

from __future__ import annotations


class DomainError(Exception):
    """Base class: ``translation_key`` and ``placeholders`` are mapped to a translated message in the HA layer."""

    translation_key = "domain_error"

    def __init__(self, translation_key: str | None = None, **placeholders: str | float) -> None:
        """Create the error."""
        self.translation_key = translation_key or type(self).translation_key
        self.placeholders = {k: str(v) for k, v in placeholders.items()}
        super().__init__(f"{self.translation_key} {self.placeholders}")


class ValidationFailed(DomainError):
    """Input violates a model rule."""

    translation_key = "validation_failed"


class NotFound(DomainError):
    """A referenced object does not exist."""

    translation_key = "not_found"


class Archived(DomainError):
    """The object is archived and cannot be changed this way."""

    translation_key = "archived"


class OccupancyOverlap(DomainError):
    """A slot would have two occupancies at the same time."""

    translation_key = "occupancy_overlap"


class UnitError(DomainError):
    """Unit missing, unknown or ambiguous (e.g. ppm without scale)."""

    translation_key = "unit_error"

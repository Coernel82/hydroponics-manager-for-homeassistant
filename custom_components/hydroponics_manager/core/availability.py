"""Availability of heat sources (stage AV, owner decision 2026-11-04).

A collector array, auxiliary heater, heat storage or the greenhouse's own heating power can be marked as not available (for
example "not mounted yet"). The mark is information only: it never switches anything. Every calculation leaves such a source
out and says so with a keyed note; the answer is never a silent zero. A stored record without the field is available.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .texts import Note, note

__all__ = ["KINDS", "excluded_note", "excluded_notes", "is_available", "reason_suffix"]

#: The kinds of ``set_heat_source_available`` and their text key.
KINDS: dict[str, str] = {
    "collector_array": "availability.collector_array_excluded",
    "auxiliary_heater": "availability.auxiliary_heater_excluded",
    "heat_storage": "availability.heat_storage_excluded",
    "greenhouse_heating": "availability.greenhouse_heating_excluded",
}


def is_available(record: Any) -> bool:
    """False only when the record is explicitly marked as not available."""
    return getattr(record, "available", True) is not False


def reason_suffix(text: str | None) -> str:
    """The user's note as `` (text)`` for a sentence, or nothing."""
    text = (text or "").strip()
    return f" ({text})" if text else ""


def excluded_note(kind: str, name: str, reason: str | None = None) -> Note:
    """The keyed note that a source of ``kind`` named ``name`` was left out of a calculation."""
    return note(KINDS[kind], name=name, reason=reason_suffix(reason))


def excluded_notes(kind: str, records: Iterable[Any]) -> tuple[Note, ...]:
    """The notes of the records of ``kind`` that are marked as not available."""
    return tuple(excluded_note(kind, r.name, r.available_note) for r in records if not is_available(r))

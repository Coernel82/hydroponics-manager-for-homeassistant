"""Schema version of the stored data and its migration chain (pure, no Home Assistant).

Besides the version chain, ``NORMALIZERS`` run on every load: idempotent fix-ups of data written by older versions that
need no new schema version (so an older version can still read the data). Each one must map its own output to itself.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .operating_hours import normalize_document as _operating_hours
from .model.scene import normalize_document as _scene_choices
from .phases import normalize_document as _phase_keys

SCHEMA_VERSION = 1

#: ``MIGRATIONS[n]`` upgrades a document from schema version n to n + 1.
MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}

#: Idempotent fix-ups applied after the version chain on every load, in order (they never change their own output).
NORMALIZERS: tuple[Callable[[dict[str, Any]], dict[str, Any]], ...] = (
    _phase_keys,  # stable phase keys instead of phase names (developer decision 8, stage D1)
    _operating_hours,  # operating hours 0.0 that was never counted is None (stage LR)
    _scene_choices,  # a choice option that the old load turned into True is dropped (0.1.71)
)


def stamp(document: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``document`` carrying the current schema version."""
    return {**document, "schema_version": SCHEMA_VERSION}


def migrate(document: dict[str, Any]) -> dict[str, Any]:
    """Upgrade a stored document to the current schema version and normalize it; a missing version counts as 1."""
    version = int(document.get("schema_version", 1))
    if version > SCHEMA_VERSION:
        msg = f"Stored schema version {version} is newer than supported {SCHEMA_VERSION}"
        raise ValueError(msg)
    while version < SCHEMA_VERSION:
        document = MIGRATIONS[version](document)
        version += 1
    for normalize in NORMALIZERS:
        document = normalize(document)
    return {**document, "schema_version": SCHEMA_VERSION}

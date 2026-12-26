"""Load a registry document into model objects (pure, stdlib only).

``load_offline_registry`` reads the offline copy shipped with the software (``offline/registry.json``).
``load_registry_document`` does the same for any already-parsed document (for example a downloaded
release whose signature was verified elsewhere; see ``signature.py``). Both validate the structure
first and raise ``ValidationFailed`` if there are problems.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..errors import ValidationFailed
from ..interfaces import RegistrySnapshot
from ..model.crops import Crop, CropVariety, RegistryValue, Source, SourceValue
from ..schema import SCHEMA_VERSION
from ..serde import from_dict, to_dict
from .schema import COLLECTIONS, validate_registry_document

__all__ = [
    "OFFLINE_REGISTRY_PATH",
    "RegistryData",
    "dump_registry",
    "load_offline_registry",
    "load_registry_document",
]

OFFLINE_REGISTRY_PATH = Path(__file__).parent / "offline" / "registry.json"


@dataclass(slots=True, kw_only=True)
class RegistryData:
    """A registry release as model objects."""

    version: str
    crops: tuple[Crop, ...] = ()
    varieties: tuple[CropVariety, ...] = ()
    sources: tuple[Source, ...] = ()
    source_values: tuple[SourceValue, ...] = ()
    registry_values: tuple[RegistryValue, ...] = ()
    schema_version: int = SCHEMA_VERSION

    def to_snapshot(self) -> RegistrySnapshot:
        """Return the pinned-release view used by the ``RegistrySource`` interface (crops by id)."""
        return RegistrySnapshot(version=self.version, crops={c.id: c for c in self.crops})


def load_registry_document(document: Any) -> RegistryData:
    """Validate ``document`` and build the model objects; raises ``ValidationFailed`` on problems."""
    problems = validate_registry_document(document)
    if problems:
        raise ValidationFailed("registry_invalid", count=len(problems), first=str(problems[0]))
    built: dict[str, tuple[Any, ...]] = {
        name: tuple(from_dict(cls, item) for item in document.get(name, [])) for name, cls in COLLECTIONS.items()
    }
    return RegistryData(
        version=document["version"],
        schema_version=int(document.get("schema_version", SCHEMA_VERSION)),
        **built,
    )


def load_offline_registry(path: Path | None = None) -> RegistryData:
    """Read the offline registry (``path`` only for tests) into model objects."""
    text = (path or OFFLINE_REGISTRY_PATH).read_text(encoding="utf-8")
    return load_registry_document(json.loads(text))


def dump_registry(data: RegistryData) -> dict[str, Any]:
    """Return the JSON-compatible document of ``data`` (inverse of ``load_registry_document``)."""
    document: dict[str, Any] = {"schema_version": data.schema_version, "version": data.version}
    for name in COLLECTIONS:
        document[name] = [to_dict(item) for item in getattr(data, name)]
    for value in document["source_values"]:
        value["validation_marks"] = sorted(value["validation_marks"])  # frozenset -> stable order
    return document

"""Built-in presets (container types, grow light types, collector types, glazing, season modes).

Presets are data files next to this module, kept separate from user data. Every preset has a stable key
as its id (``preset:tower``). A user entry with the same key overrides the preset; because user entries
live in the user's own storage and the merge happens at read time on freshly loaded presets, overrides
survive updates of the shipped presets. Technical values in the shipped presets stay unset (None) unless a source states them: the generic
presets have none, the two AKOTEC collector presets (stage R4) carry the values of their Solar Keymark certificates and name the source.
Nothing is invented. Pure, stdlib only, no Home Assistant.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..errors import ValidationFailed
from ..model.container import ContainerType
from ..model.greenhouse import GlazingPreset, SeasonMode
from ..model.heat import CollectorType
from ..model.lighting import GrowLightType
from ..serde import from_dict

__all__ = ["CERTIFICATES_FILE", "PRESET_FILES", "PRESETS_DIR", "load_collector_certificates", "load_presets", "merge_presets"]

PRESETS_DIR = Path(__file__).parent

#: Category -> (file name, model class).
PRESET_FILES: dict[str, tuple[str, type]] = {
    "container_types": ("container_types.json", ContainerType),
    "grow_light_types": ("grow_light_types.json", GrowLightType),
    "collector_types": ("collector_types.json", CollectorType),
    "glazing_presets": ("glazing_presets.json", GlazingPreset),
    "season_modes": ("season_modes.json", SeasonMode),
}


#: The verified collector certificate datasets of stage R4 (tables included; the collector type model holds only the scalar values).
CERTIFICATES_FILE = "collector_certificates.json"


def load_collector_certificates() -> list[dict[str, Any]]:
    """The sourced collector datasets (Solar Keymark certificates) with their IAM tables, as read; empty without the file.

    Each dataset has ``id``, ``certificate``, ``reference_area_m2`` (kind ``reference_area_kind``, gross), ``aperture_area_m2``, ``eta0``,
    ``a1``, ``a2``, ``heat_capacity_kj_per_m2k``, ``iam_transversal`` / ``iam_longitudinal`` (``angle_deg``, ``value``), ``iam_diffuse``,
    the ``source`` and the ``verification`` (note and date). The collector type presets with the same values name it in their ``source``.
    """
    path = PRESETS_DIR / CERTIFICATES_FILE
    if not path.exists():
        return []
    datasets = json.loads(path.read_text(encoding="utf-8")).get("datasets")
    if not isinstance(datasets, list):
        raise ValidationFailed("preset_file_invalid", file=CERTIFICATES_FILE)
    return datasets


def load_presets() -> dict[str, list[Any]]:
    """Load all built-in presets as model objects, by category; raises ``ValidationFailed`` on bad data."""
    result: dict[str, list[Any]] = {}
    for category, (filename, cls) in PRESET_FILES.items():
        document = json.loads((PRESETS_DIR / filename).read_text(encoding="utf-8"))
        items = document.get("presets")
        if not isinstance(items, list):
            raise ValidationFailed("preset_file_invalid", file=filename)
        built: list[Any] = []
        seen: set[str] = set()
        for item in items:
            preset = from_dict(cls, item)
            if not preset.id.startswith("preset:") or preset.id in seen:
                raise ValidationFailed("preset_key_invalid", file=filename, key=preset.id)
            seen.add(preset.id)
            built.append(preset)
        result[category] = built
    return result


def merge_presets(
    builtin: Mapping[str, Sequence[Any]], user: Mapping[str, Sequence[Any]]
) -> dict[str, list[Any]]:
    """Merge user entries into the built-in presets per category.

    A user entry whose id equals a preset key replaces that preset at its position; other user entries
    follow after the presets. Neither input is modified. A user entry may carry ``archived=True`` to hide
    a preset (callers filter archived entries).
    """
    merged: dict[str, list[Any]] = {}
    for category in [*builtin, *(c for c in user if c not in builtin)]:
        overrides = {item.id: item for item in user.get(category, ())}
        entries: list[Any] = [overrides.pop(item.id, item) for item in builtin.get(category, ())]
        entries.extend(overrides.values())
        merged[category] = entries
    return merged

"""Registry-owned fields of shipped crops and varieties (pure, stdlib only).

When the user changes a shipped crop or variety (a growth height, an own value), the whole record is stored and wins over
the shipped one on the next load. Without care, a stored record would then freeze the names, notes and traits of the
release it was changed in. ``refresh_registry_fields`` copies the fields that only the registry maintains from the
current release into the stored record; everything the user can set stays as stored.
"""

from __future__ import annotations

from typing import Any

__all__ = ["REGISTRY_OWNED", "refresh_registry_fields"]

#: Record kind -> fields that only the registry release sets (the user has no service for them).
REGISTRY_OWNED: dict[str, tuple[str, ...]] = {
    "Crop": (
        "scientific_name", "former_scientific_names", "common_names_de", "common_names_en", "registry_note",
        "from_registry", "removed_from_registry",
        "traits",  # stage R-int: propagation, growing systems, support, life cycle, ... with their sources
    ),
    "CropVariety": (
        "flowering_type", "growth_form", "hydroponic_suitability", "trait_conflicts", "provenance", "registry_note",
        "from_registry", "removed_from_registry",
    ),
}  # fmt: skip


def refresh_registry_fields(kind: str, stored: dict[str, Any], shipped: dict[str, Any]) -> dict[str, Any]:
    """Return ``stored`` with the registry-owned fields of ``shipped`` (same id); other kinds are returned unchanged.

    Care rules of a crop: the registry rules (with a source) come from the release, own rules (without one) are kept.
    """
    fields = REGISTRY_OWNED.get(kind)
    if not fields or stored.get("id") != shipped.get("id"):
        return stored
    merged = {**stored, **{key: shipped[key] for key in fields if key in shipped}}
    if kind == "Crop":
        own = [rule for rule in stored.get("care_rules", []) if not rule.get("source_id")]
        merged["care_rules"] = [*shipped.get("care_rules", []), *own]
    return merged

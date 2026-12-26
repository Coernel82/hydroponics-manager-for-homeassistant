"""The names of an own crop: rename and synonyms (stage B2, pure, no Home Assistant).

Spec (data rule "stable ids"): names, also botanical ones, are changeable properties; a taxonomic rename changes the name, the old
names stay synonyms and references stay valid. ``rename_crop`` applies a new scientific name and new name lists to a crop record:
the old scientific name goes into ``former_scientific_names`` (where the crop is still found by it, ``_crop_names`` of the HA
layer), a name given again in another spelling is no rename, and the current scientific name is never also a former one.
Registry crops are refused (``crop_names_registry_owned``): the registry owns their names and the next load would put its names
back (``core/registry/merge.py``).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping

from .errors import ValidationFailed
from .model.crops import Crop

__all__ = ["NAME_LISTS", "clean_names", "rename_crop"]

#: The name lists of a crop the user edits as a whole (main name first, then the synonyms).
NAME_LISTS: tuple[str, ...] = ("common_names_de", "common_names_en", "former_scientific_names")


def clean_names(values: Iterable[str]) -> tuple[str, ...]:
    """Stripped, non-empty, without case-insensitive repeats, in the given order."""
    seen: dict[str, str] = {}
    for value in values:
        text = value.strip()
        if text and text.casefold() not in seen:
            seen[text.casefold()] = text
    return tuple(seen.values())


def rename_crop(
    crop: Crop, scientific_name: str | None = None, lists: Mapping[str, Iterable[str]] | None = None, cleared: Iterable[str] = ()
) -> Crop:
    """Return ``crop`` with the new scientific name and name lists (``lists``: list name -> names; ``cleared``: lists to empty).

    Raises ``ValidationFailed("crop_names_registry_owned")`` for a registry crop and the usual validation errors.
    """
    if crop.from_registry:
        raise ValidationFailed("crop_names_registry_owned", crop=crop.name)
    given = dict(lists or {})
    gone = set(cleared)
    new_lists = {
        key: clean_names(given[key]) if key in given else () if key in gone else getattr(crop, key) for key in NAME_LISTS
    }  # fmt: skip
    scientific = scientific_name.strip() if scientific_name is not None else crop.scientific_name
    if scientific.casefold() != crop.scientific_name.strip().casefold():  # a rename; another spelling of the same name is none
        new_lists["former_scientific_names"] = clean_names([*new_lists["former_scientific_names"], crop.scientific_name])
    new_lists["former_scientific_names"] = tuple(n for n in new_lists["former_scientific_names"] if n.casefold() != scientific.casefold())
    updated = dataclasses.replace(crop, scientific_name=scientific, **new_lists)
    updated.validate()
    return updated

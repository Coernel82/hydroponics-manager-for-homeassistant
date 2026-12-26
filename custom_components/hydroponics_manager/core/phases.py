"""Stable phase keys (pure, no Home Assistant; developer decision 8).

A phase is referred to by its key, never by its changeable name: phase changes (``PlantingEvent.phase_id``), phase
reminders (``ReminderTrigger.phase_id``) and recipes (``Recipe.phase_id``) hold the key of the phase. The key is derived
once from the name (``phase_key``) and then stays when the phase is renamed (``assign_phase_keys``).

Data of older versions referred to phases by their name. ``normalize_document`` turns those names into keys when a
stored document is loaded. Because the key of a name is a pure function of the name, an entry store (phase changes,
reminders) and the global store (phase lists, recipes) are converted the same way without seeing each other, and the
conversion is idempotent (a key maps to itself), so it runs on every load and needs no schema version. One limit: two
phases of one list whose names give the same key (e.g. "Seedling" and "seedling") get ``seedling`` and ``seedling_2``,
and an old reference by the second name points at the first phase.
"""

from __future__ import annotations

import copy
import re
import unicodedata
from collections.abc import Iterable, Sequence
from typing import Any

from .errors import ValidationFailed

__all__ = [
    "PHASE_NAMES",
    "assign_phase_keys",
    "find_phase",
    "normalize_document",
    "phase_key",
    "unique_key",
]

#: Keys and names of the phases the library builds from registry durations (``core/crop_values.py``).
PHASE_NAMES = {"propagation": "Propagation", "to_harvest": "Growing to first harvest"}
_BUILT_BY_NAME = {name.casefold(): key for key, name in PHASE_NAMES.items()}
_FALLBACK = "phase"


def phase_key(name: str) -> str:
    """The key of a phase name: lower case, accents removed, every run of other characters one ``_``.

    The names of the built phases map to their keys (``Growing to first harvest`` -> ``to_harvest``). A key maps to
    itself, so the function can be applied to a stored reference that is already a key.
    """
    text = " ".join(name.split()).casefold()
    if text in _BUILT_BY_NAME:
        return _BUILT_BY_NAME[text]
    decomposed = "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))
    slug = re.sub(r"[\W_]+", "_", decomposed).strip("_")
    return slug or _FALLBACK


def unique_key(base: str, taken: set[str]) -> str:
    """``base``, or ``base_2``, ``base_3`` ... when it is taken."""
    if base not in taken:
        return base
    number = 2
    while f"{base}_{number}" in taken:
        number += 1
    return f"{base}_{number}"


def assign_phase_keys(stored: Sequence[Any], items: Sequence[tuple[str, str | None]]) -> list[str]:
    """Keys for a new phase list ``items`` (name, given key or ``None``) that replaces the ``stored`` phases.

    A given key is used as it is (normalised like a name). Without one, the stored phase of the same name keeps its key
    (a phase renamed earlier keeps the key it has), else the key comes from the name. Raises
    ``ValidationFailed("phase_key_duplicate")`` when two phases of the list end up with the same given key; keys made
    from names are made unique with a number.
    """
    by_name = {str(p.name).casefold(): p.key for p in stored if getattr(p, "key", "")}
    given = [phase_key(key) if key else None for _, key in items]
    seen: set[str] = set()
    for key in given:
        if key is None:
            continue
        if key in seen:
            raise ValidationFailed("phase_key_duplicate", phase=key)  # not "key": that is the name of the error key itself
        seen.add(key)
    taken = set(seen)
    keys: list[str] = []
    for (name, _), key in zip(items, given, strict=True):
        if key is None:
            key = by_name.get(name.strip().casefold())
            if key is None or key in taken:
                key = unique_key(phase_key(name), taken)
            taken.add(key)
        keys.append(key)
    return keys


def find_phase(phases: Iterable[Any], reference: str) -> Any | None:
    """The phase with the key ``reference``, else the one whose name is ``reference`` (case-insensitive), else ``None``."""
    items = list(phases)
    wanted = reference.strip()
    for phase in items:
        if phase.key and phase.key == wanted:
            return phase
    folded = wanted.casefold()
    named = [p for p in items if str(p.name).strip().casefold() == folded]
    if named:
        return named[0]
    as_key = phase_key(wanted)
    return next((p for p in items if p.key == as_key), None)


def _keyed_phases(phases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    taken: set[str] = {p["key"] for p in phases if isinstance(p, dict) and p.get("key")}
    result = []
    for phase in phases:
        if isinstance(phase, dict) and not phase.get("key"):
            phase = {**phase, "key": unique_key(phase_key(str(phase.get("name") or "")), taken)}
            taken.add(phase["key"])
        result.append(phase)
    return result


def normalize_document(document: dict[str, Any]) -> dict[str, Any]:
    """Return ``document`` with phase keys filled in and phase references as keys (idempotent; the input is not changed).

    Phase lists of crops and varieties get a key per phase that has none (from the name, unique in the list); the phase
    of recipes, phase reminders and phase-change events is turned from a name into its key.
    """
    records = document.get("records")
    if not isinstance(records, dict):
        return document
    changed: dict[str, list[Any]] = {}
    for kind in ("Crop", "CropVariety"):
        items = records.get(kind)
        if not items:
            continue
        new_items = []
        for item in items:
            phases = item.get("phases") if isinstance(item, dict) else None
            if phases and any(isinstance(p, dict) and not p.get("key") for p in phases):
                item = {**item, "phases": _keyed_phases(list(phases))}
            new_items.append(item)
        changed[kind] = new_items
    for kind, path in (("Recipe", ("phase_id",)), ("Reminder", ("trigger", "phase_id")), ("PlantingEvent", ("phase_id",))):
        items = records.get(kind)
        if not items:
            continue
        new_items = []
        for item in items:
            if not isinstance(item, dict) or (kind == "PlantingEvent" and item.get("kind") != "phase_change"):
                new_items.append(item)
                continue
            holder = item.get(path[0]) if len(path) == 2 else item  # noqa: PLR2004
            reference = holder.get(path[-1]) if isinstance(holder, dict) else None
            if isinstance(reference, str) and reference and phase_key(reference) != reference:
                item = copy.deepcopy(item)
                target = item[path[0]] if len(path) == 2 else item  # noqa: PLR2004
                target[path[-1]] = phase_key(reference)
            new_items.append(item)
        changed[kind] = new_items
    if not changed:
        return document
    return {**document, "records": {**records, **changed}}

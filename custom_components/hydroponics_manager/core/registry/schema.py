"""Dependency-free structural validation of a registry document (stdlib only, no Home Assistant).

A registry document is a plain dict (usually parsed JSON)::

    {
      "schema_version": 1,
      "version": "<registry release version>",
      "crops": [Crop, ...],
      "sources": [Source, ...],
      "source_values": [SourceValue, ...],
      "registry_values": [RegistryValue, ...]
    }

The element types are the dataclasses of ``core/model/crops.py``. ``validate_registry_document``
checks field names, value types, enum values, id uniqueness, references between the collections
and numeric ranges. It never raises for bad data; it returns the list of problems (empty = valid).
Structural validity says nothing about whether the numbers are right (spec: calculation check,
source check and control approval are three different things).
"""

from __future__ import annotations

import dataclasses
import math
import types
import typing
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any

from ..model.crops import (
    NUTRIENT_QUANTITIES,
    TRAIT_VALUES,
    Crop,
    CropTraitKind,
    CropVariety,
    GrowingSystem,
    Quantity,
    RegistryValue,
    Source,
    SourceValue,
)
from ..schema import SCHEMA_VERSION

__all__ = ["COLLECTIONS", "OUTDOOR_HARVEST_WINDOW", "Problem", "validate_registry_document"]

#: ``growing_method`` of a harvest month window for field (outdoor) cultivation; the protected window is "protected" (stage R2).
OUTDOOR_HARVEST_WINDOW = "outdoor"

#: Collection name in the document -> model class of its elements.
COLLECTIONS: dict[str, type] = {
    "crops": Crop,
    "varieties": CropVariety,
    "sources": Source,
    "source_values": SourceValue,
    "registry_values": RegistryValue,
}


@dataclass(frozen=True, slots=True)
class Problem:
    """One problem: ``path`` locates it (``crops[0].phases[1].duration_days``), ``code`` names it."""

    path: str
    code: str

    def __str__(self) -> str:
        return f"{self.path}: {self.code}"


def validate_registry_document(document: Any) -> list[Problem]:
    """Return all structural problems of ``document`` (empty list = structurally valid)."""
    problems: list[Problem] = []
    if not isinstance(document, dict):
        return [Problem("$", "document_not_an_object")]

    version = document.get("schema_version", SCHEMA_VERSION)
    if not _is_int(version) or version < 1:
        problems.append(Problem("schema_version", "invalid_schema_version"))
    elif version > SCHEMA_VERSION:
        problems.append(Problem("schema_version", "schema_version_newer_than_supported"))
    release = document.get("version")
    if not isinstance(release, str) or not release.strip():
        problems.append(Problem("version", "registry_version_required"))
    for key in document:
        if key not in COLLECTIONS and key not in ("schema_version", "version"):
            problems.append(Problem(key, "unknown_field"))

    for name, cls in COLLECTIONS.items():
        items = document.get(name, [])
        if not isinstance(items, list):
            problems.append(Problem(name, "expected_list"))
            continue
        for index, item in enumerate(items):
            _check_type(cls, item, f"{name}[{index}]", problems)
    if problems:
        return problems  # cross checks need a structurally sound document

    _check_semantics(document, problems)
    return problems


# --- generic type check against the dataclass annotations -------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _allows_none(tp: Any) -> bool:
    origin = typing.get_origin(tp)
    if origin in (typing.Union, types.UnionType):
        return type(None) in typing.get_args(tp)
    return tp is Any


def _check_type(tp: Any, value: Any, path: str, problems: list[Problem]) -> None:  # noqa: PLR0911, PLR0912
    if value is None:
        if not _allows_none(tp):
            problems.append(Problem(path, "null_not_allowed"))
        return
    origin = typing.get_origin(tp)
    args = typing.get_args(tp)
    if origin in (typing.Union, types.UnionType):
        options = [a for a in args if a is not type(None)]
        for option in options:
            trial: list[Problem] = []
            _check_type(option, value, path, trial)
            if not trial:
                return
        if len(options) == 1:
            _check_type(options[0], value, path, problems)
        else:
            problems.append(Problem(path, "wrong_type"))
        return
    if origin in (list, set, frozenset, tuple):
        if not isinstance(value, list):
            problems.append(Problem(path, "expected_list"))
            return
        for index, element in enumerate(value):
            element_type = args[0] if args else Any
            _check_type(element_type, element, f"{path}[{index}]", problems)
        return
    if origin is dict:
        if not isinstance(value, dict):
            problems.append(Problem(path, "expected_object"))
            return
        for key, element in value.items():
            if not isinstance(key, str):
                problems.append(Problem(path, "non_string_key"))
            if len(args) == 2:  # noqa: PLR2004
                _check_type(args[1], element, f"{path}.{key}", problems)
        return
    if isinstance(tp, type):
        _check_scalar_or_object(tp, value, path, problems)


def _check_scalar_or_object(tp: type, value: Any, path: str, problems: list[Problem]) -> None:  # noqa: PLR0912
    if dataclasses.is_dataclass(tp):
        if not isinstance(value, dict):
            problems.append(Problem(path, "expected_object"))
            return
        hints = typing.get_type_hints(tp)
        names = {f.name for f in dataclasses.fields(tp)}
        for key, element in value.items():
            if key not in names:
                problems.append(Problem(f"{path}.{key}", "unknown_field"))
            else:
                _check_type(hints[key], element, f"{path}.{key}", problems)
        return
    if issubclass(tp, Enum):
        try:
            tp(value)
        except ValueError:
            problems.append(Problem(path, "invalid_enum_value"))
        return
    if tp in (datetime, date):
        try:
            if not isinstance(value, str):
                raise TypeError  # noqa: TRY301
            tp.fromisoformat(value)
        except (TypeError, ValueError):
            problems.append(Problem(path, "invalid_date"))
        return
    if tp is bool:
        if not isinstance(value, bool):
            problems.append(Problem(path, "expected_bool"))
    elif tp is int:
        if not _is_int(value):
            problems.append(Problem(path, "expected_integer"))
    elif tp is float:
        if not _is_number(value) or not math.isfinite(value):
            problems.append(Problem(path, "expected_number"))
    elif tp is str and not isinstance(value, str):
        problems.append(Problem(path, "expected_string"))


# --- cross checks -----------------------------------------------------------------------------


def _ids(items: list[dict[str, Any]], name: str, problems: list[Problem]) -> set[str]:
    seen: set[str] = set()
    for index, item in enumerate(items):
        item_id = item.get("id")
        path = f"{name}[{index}].id"
        if not isinstance(item_id, str) or not item_id.strip():
            problems.append(Problem(path, "id_required"))
        elif item_id in seen:
            problems.append(Problem(path, "duplicate_id"))
        else:
            seen.add(item_id)
    return seen


def _range_problem(item: dict[str, Any], path: str, problems: list[Problem]) -> None:
    low, high = item.get("minimum"), item.get("maximum")
    if low is not None and high is not None and low > high:
        problems.append(Problem(path, "range_min_greater_than_max"))


def _crop_value_problems(value: dict[str, Any], path: str, problems: list[Problem]) -> None:
    """Range rules of the quantities that fill crop fields (months 1..12, dark period up to 24 h, no negative values)."""
    quantity = value.get("quantity")
    low, high = value.get("minimum"), value.get("maximum")
    bounds = [v for v in (low, high) if v is not None]
    if quantity == Quantity.HARVEST_MONTHS.value:
        if low is None or high is None:
            problems.append(Problem(path, "month_window_needs_both_bounds"))
        elif any(v != int(v) or not 1 <= v <= 12 for v in bounds):  # noqa: PLR2004
            problems.append(Problem(path, "month_out_of_range"))
    elif quantity == Quantity.DARK_PERIOD.value and any(not 0 <= v <= 24 for v in bounds):  # noqa: PLR2004
        problems.append(Problem(path, "value_out_of_range"))
    elif quantity in _CROP_VALUE_QUANTITIES and any(v < 0 for v in bounds):
        problems.append(Problem(path, "value_negative"))


_CROP_VALUE_QUANTITIES = frozenset(
    q.value
    for q in (
        Quantity.YIELD_PER_PLANT, Quantity.PIECE_WEIGHT, Quantity.HARVEST_BEGIN_DAY, Quantity.HARVEST_DURATION,
        Quantity.TOTAL_GROWTH_DAYS, Quantity.PROPAGATION_DURATION, Quantity.TRANSPLANT_TO_HARVEST,
        Quantity.PER_CAPITA_CONSUMPTION, Quantity.PORTION_SIZE,
        # stage R-int
        Quantity.PRODUCTIVE_YEARS, Quantity.REGROWTH_INTERVAL, Quantity.SUCCESSION_INTERVAL, Quantity.PLANT_SPACING,
        Quantity.PLANTS_PER_SLOT, Quantity.CARE_INTERVAL, Quantity.YIELD_PER_AREA, Quantity.PLANT_HEIGHT,
        Quantity.GERMINATION_DAYS, Quantity.SEEDS_PER_CELL,
        # stage R2
        Quantity.PLANTS_PER_M2, Quantity.VPD, Quantity.HUMIDITY, *NUTRIENT_QUANTITIES,
    )
)  # fmt: skip


def _care_rule_problems(value: dict[str, Any], path: str, rules_of: dict[str, set[str]], problems: list[Problem]) -> None:
    """A care interval names a care rule of its crop; no other quantity names one (stage R-int)."""
    key = value.get("care_rule", "")
    if value.get("quantity") == Quantity.CARE_INTERVAL.value:
        if not key:
            problems.append(Problem(f"{path}.care_rule", "care_rule_required"))
        elif key not in rules_of.get(str(value.get("crop_id")), set()):
            problems.append(Problem(f"{path}.care_rule", "unknown_reference"))
    elif key:
        problems.append(Problem(f"{path}.care_rule", "care_rule_not_allowed"))


def _trait_problems(crop: dict[str, Any], path: str, ctx: tuple[set[str], set[str]], problems: list[Problem]) -> None:
    """Trait value of its kind, a rating only for growing systems, known source and variety (stage R-int)."""
    source_ids, variety_names = ctx
    for index, trait in enumerate(crop.get("traits", [])):
        where = f"{path}.traits[{index}]"
        kind = CropTraitKind(trait.get("kind", CropTraitKind.PROPAGATION.value))
        if trait.get("value") not in {item.value for item in TRAIT_VALUES[kind]}:
            problems.append(Problem(f"{where}.value", "invalid_trait_value"))
        if trait.get("rating") is not None and kind is not CropTraitKind.GROWING_SYSTEM:
            problems.append(Problem(f"{where}.rating", "rating_not_allowed"))
        if kind is CropTraitKind.GROWING_SYSTEM and trait.get("rating") is None:
            problems.append(Problem(f"{where}.rating", "rating_required"))
        ref = trait.get("source_id")
        if ref is None or ref not in source_ids:
            problems.append(Problem(f"{where}.source_id", "unknown_reference"))
        variety = trait.get("variety")
        if variety is not None and variety not in variety_names:
            problems.append(Problem(f"{where}.variety", "unknown_reference"))


def _check_semantics(document: dict[str, Any], problems: list[Problem]) -> None:  # noqa: PLR0912, PLR0915
    crops: list[dict[str, Any]] = document.get("crops", [])
    sources: list[dict[str, Any]] = document.get("sources", [])
    source_values: list[dict[str, Any]] = document.get("source_values", [])
    registry_values: list[dict[str, Any]] = document.get("registry_values", [])

    crop_ids = _ids(crops, "crops", problems)
    source_ids = _ids(sources, "sources", problems)
    source_value_ids = _ids(source_values, "source_values", problems)
    registry_value_ids = _ids(registry_values, "registry_values", problems)

    seen_names: set[str] = set()
    phases_of: dict[str, set[str]] = {}
    rules_of: dict[str, set[str]] = {str(c.get("id")): {str(r.get("key", "")) for r in c.get("care_rules", [])} for c in crops}
    variety_names_of: dict[str, set[str]] = {}
    for variety in document.get("varieties", []):
        variety_names_of.setdefault(str(variety.get("crop_id")), set()).add(str(variety.get("name", "")))
    for index, crop in enumerate(crops):
        path = f"crops[{index}]"
        _trait_problems(crop, path, (source_ids, variety_names_of.get(str(crop.get("id")), set())), problems)
        name = str(crop.get("scientific_name", "")).strip()
        if not name:
            problems.append(Problem(f"{path}.scientific_name", "scientific_name_required"))
        elif name.casefold() in seen_names:
            problems.append(Problem(f"{path}.scientific_name", "duplicate_scientific_name"))
        else:
            seen_names.add(name.casefold())
        phase_ids = _ids(crop.get("phases", []), f"{path}.phases", problems)
        phases_of[str(crop.get("id"))] = phase_ids
        for p_index, phase in enumerate(crop.get("phases", [])):
            for key in ("target_ph_ref", "target_ec_ref", "dli_ref", "temperature_min_ref", "temperature_max_ref"):
                ref = phase.get(key)
                if ref is not None and ref not in registry_value_ids:
                    problems.append(Problem(f"{path}.phases[{p_index}].{key}", "unknown_reference"))
        for c_index, rule in enumerate(crop.get("companion_rules", [])):
            if rule.get("other_crop_id") not in crop_ids:
                problems.append(Problem(f"{path}.companion_rules[{c_index}].other_crop_id", "unknown_reference"))
        for field_name, prov in crop.get("provenance", {}).items():
            ref = prov.get("source_id")
            if ref is not None and ref not in source_ids:
                problems.append(Problem(f"{path}.provenance.{field_name}.source_id", "unknown_reference"))
        for r_index, rule in enumerate(crop.get("care_rules", [])):
            ref = rule.get("source_id")
            if ref is not None and ref not in source_ids:
                problems.append(Problem(f"{path}.care_rules[{r_index}].source_id", "unknown_reference"))
        for key in ("total_growth_days", "expected_yield_per_plant", "piece_weight"):
            value = crop.get(key)
            if value is not None and value < 0:
                problems.append(Problem(f"{path}.{key}", "value_negative"))

    parents = {s["id"]: s.get("origin_source_id") for s in sources}
    for index, source in enumerate(sources):
        origin = source.get("origin_source_id")
        if origin is None:
            continue
        path = f"sources[{index}].origin_source_id"
        if origin not in source_ids:
            problems.append(Problem(path, "unknown_reference"))
            continue
        walker: str | None = source["id"]
        for _ in range(len(parents) + 1):
            walker = parents.get(walker) if walker is not None else None
            if walker is None:
                break
            if walker == source["id"]:
                problems.append(Problem(path, "origin_cycle"))
                break

    for index, variety in enumerate(document.get("varieties", [])):
        if variety.get("crop_id") not in crop_ids:
            problems.append(Problem(f"varieties[{index}].crop_id", "unknown_reference"))
        for field_name, prov in variety.get("provenance", {}).items():
            ref = prov.get("source_id")
            if ref is not None and ref not in source_ids:
                problems.append(Problem(f"varieties[{index}].provenance.{field_name}.source_id", "unknown_reference"))
    _ids(document.get("varieties", []), "varieties", problems)
    for name, items in (("source_values", source_values), ("registry_values", registry_values)):
        for index, value in enumerate(items):
            _crop_value_problems(value, f"{name}[{index}]", problems)
            _care_rule_problems(value, f"{name}[{index}]", rules_of, problems)
    systems = {s.value for s in GrowingSystem}
    for index, value in enumerate(registry_values):  # read by system (``core/crop_values.py``): the system must be named
        if value.get("quantity") == Quantity.PLANTS_PER_SLOT.value and value.get("growing_method") not in systems:
            problems.append(Problem(f"registry_values[{index}].growing_method", "growing_system_required"))
        # the crop field ``seasonal.harvest_months`` means protected cultivation: a field (outdoor) window stays a source value
        if value.get("quantity") == Quantity.HARVEST_MONTHS.value and value.get("growing_method") == OUTDOOR_HARVEST_WINDOW:
            problems.append(Problem(f"registry_values[{index}].growing_method", "outdoor_window_not_a_registry_value"))

    for index, value in enumerate(source_values):
        path = f"source_values[{index}]"
        if value.get("crop_id") not in crop_ids:
            problems.append(Problem(f"{path}.crop_id", "unknown_reference"))
        phase_id = value.get("phase_id")
        if phase_id is not None and phase_id not in phases_of.get(str(value.get("crop_id")), set()):
            problems.append(Problem(f"{path}.phase_id", "unknown_reference"))
        ref = value.get("source_id")
        if ref is not None and ref not in source_ids:
            problems.append(Problem(f"{path}.source_id", "unknown_reference"))
        _range_problem(value, path, problems)

    varieties_of: dict[str, set[str]] = {}
    for variety in document.get("varieties", []):
        varieties_of.setdefault(str(variety.get("crop_id")), set()).add(str(variety.get("id")))
    for index, value in enumerate(registry_values):
        path = f"registry_values[{index}]"
        if value.get("crop_id") not in crop_ids:
            problems.append(Problem(f"{path}.crop_id", "unknown_reference"))
        phase_id = value.get("phase_id")
        if phase_id is not None and phase_id not in phases_of.get(str(value.get("crop_id")), set()):
            problems.append(Problem(f"{path}.phase_id", "unknown_reference"))
        variety_id = value.get("variety_id")  # a variety of the same crop (developer decision 36)
        if variety_id is not None and variety_id not in varieties_of.get(str(value.get("crop_id")), set()):
            problems.append(Problem(f"{path}.variety_id", "unknown_reference"))
        if variety_id is not None and value.get("flowering_types"):  # a variety value already names its one variety
            problems.append(Problem(f"{path}.flowering_types", "variety_value_with_flowering_types"))
        for s_index, ref in enumerate(value.get("source_value_ids", [])):
            if ref not in source_value_ids:
                problems.append(Problem(f"{path}.source_value_ids[{s_index}]", "unknown_reference"))
        _range_problem(value, path, problems)

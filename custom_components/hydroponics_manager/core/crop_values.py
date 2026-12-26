"""Effective crop values: the user's own values first, then the registry values of the crop (pure, no Home Assistant).

A crop field the user has set (not ``None``, not empty) wins. A field that is ``None`` is filled from the active registry
values of the crop whose quantity describes it (``QUANTITY_FIELDS``); every filled field keeps its origin (registry value,
rationale, sources), so a module that uses it can name it and report its result as estimated. Rules:

- A range is used by its midpoint (stated in the assumption); the range itself stays visible in the origin.
- Harvest months are windows ``minimum..maximum`` (1..12); several windows add up.
- Phases: a crop without own phases gets "Propagation" (from sowing) and "Growing to first harvest" (from transplanting)
  from the propagation and transplant-to-harvest durations, when the registry has them. Own phases are never mixed.
- Varieties (developer decision 36): for a planting of a variety, a registry value of that variety
  (``RegistryValue.variety_id``) replaces the crop-wide registry value of the same quantity. A crop-wide value limited to
  flowering types (``RegistryValue.flowering_types``) holds only for a variety of one of these types; without a variety
  of known type it does not apply (the field stays unknown, ``EffectiveCrop.restricted`` says why). The user's own
  crop value still wins over every registry value (own values first).

Nothing is invented: without an own value and without a registry value the field stays ``None`` (unknown).

Values for the planting assistant (stage R-int): productive years, regrowth interval, succession interval and plant
spacing are crop fields like the ones above (own value first). Values that depend on something else are read by key:
plants per slot by growing system (``system_values``: the registry value's ``growing_method`` is the system) and sourced
care intervals by care rule (``care_intervals``). Categorical facts (propagation, growing systems, support, life cycle,
harvest mode, pollination, variety recommendations) are the crop's traits with their sources (``traits_for``).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field as dataclass_field
from typing import Any

from .errors import DomainError
from .model.common import EvidenceLevel
from .model.crops import (
    NUTRIENT_QUANTITIES,
    Crop,
    CropTrait,
    CropTraitKind,
    CropVariety,
    DemandUnit,
    FrostSensitivity,
    Phase,
    Quantity,
    RegistryValue,
    Source,
    SourceValue,
    TimeReference,
)
from .phases import PHASE_NAMES
from .repository import Repository
from .texts import note

__all__ = [
    "CLIMATE_QUANTITIES",
    "PHASE_NAMES",
    "QUANTITY_FIELDS",
    "EffectiveCrop",
    "FieldOrigin",
    "NutrientRecipe",
    "SourceRef",
    "care_intervals",
    "climate_values",
    "crop_category",
    "effective_crop",
    "effective_crops",
    "effective_lookup",
    "nutrient_recipes",
    "registry_values_of",
    "source_ref",
    "system_values",
    "traits_for",
]

#: Registry quantity -> crop field it fills (``seasonal.harvest_months`` is a nested field).
QUANTITY_FIELDS: dict[Quantity, str] = {
    Quantity.YIELD_PER_PLANT: "expected_yield_per_plant",
    Quantity.PIECE_WEIGHT: "piece_weight",
    Quantity.PORTION_SIZE: "portion_size",
    Quantity.HARVEST_BEGIN_DAY: "harvest_begin_day",
    Quantity.HARVEST_DURATION: "harvest_duration_days",
    Quantity.TOTAL_GROWTH_DAYS: "total_growth_days",
    Quantity.DARK_PERIOD: "dark_phase_hours",
    Quantity.PER_CAPITA_CONSUMPTION: "demand_per_person_per_week",
    Quantity.HARVEST_MONTHS: "seasonal.harvest_months",
    # stage R-int: values for the planting assistant
    Quantity.PRODUCTIVE_YEARS: "productive_years",
    Quantity.REGROWTH_INTERVAL: "regrowth_interval_days",
    Quantity.SUCCESSION_INTERVAL: "succession_interval_days",
    Quantity.PLANT_SPACING: "plant_spacing_m",
    # stage W3-F1: cardinal minimum air temperature (a nested field of ``Crop.climate``)
    Quantity.AIR_TEMPERATURE_MIN_GROWTH: "climate.air_temperature_min",
}
#: Registry temperatures that fill no crop field; read by ``climate_values`` (range values keep their minimum and maximum).
CLIMATE_QUANTITIES: tuple[Quantity, ...] = (
    Quantity.AIR_TEMPERATURE_OPTIMUM,
    Quantity.DAY_TEMPERATURE_OPTIMUM,
    Quantity.NIGHT_TEMPERATURE_MIN,
    Quantity.GERMINATION_TEMPERATURE_MIN,
    # stage W3-F3a: planting-out thresholds (``growing_method`` "planting_out"); the frost rule is a trait, not a number
    Quantity.PLANT_OUT_NIGHT_MIN,
    Quantity.PLANT_OUT_SOIL_MIN,
    # stage R2: further sourced temperatures (``growing_method`` names the stage, "" = the whole crop)
    Quantity.GERMINATION_TEMPERATURE_OPTIMUM,
    Quantity.NIGHT_TEMPERATURE_OPTIMUM,
    Quantity.HEAT_STRESS_MAX,
    Quantity.ROOT_ZONE_TEMPERATURE_MIN,
    Quantity.ROOT_ZONE_TEMPERATURE_OPTIMUM,
    Quantity.ROOT_ZONE_TEMPERATURE_MAX,
    # stage R3: sourced numeric frost limit (the frost gate reads it); the kill temperature is information and stays a source value
    Quantity.FROST_TOLERANCE_MIN,
)
_PHASE_QUANTITIES = (Quantity.PROPAGATION_DURATION, Quantity.TRANSPLANT_TO_HARVEST)


def crop_category(crop: Crop) -> str:
    """The category of a crop for demands and supply targets: its crop group (developer decision 6); ``""`` = none."""
    return crop.group.value if crop.group is not None else ""


@dataclass(frozen=True, slots=True)
class SourceRef:
    """One source value behind a registry value, with what the library shows of its source."""

    source_value_id: str
    source_id: str | None
    name: str
    url: str
    license_status: str
    license_note: str
    evidence_level: str
    marks: tuple[str, ...]
    minimum: float | None
    maximum: float | None
    unit: str
    original_minimum: float | None
    original_maximum: float | None
    original_unit: str
    variety: str | None
    growing_method: str
    note: str
    #: Stage R2: what kind of statement the source value is where it is not a recommendation (``ValueContext`` values).
    context: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FieldOrigin:
    """Where the effective value of one crop field comes from: ``own`` (set by the user) or ``registry``."""

    field: str
    origin: str
    value: Any
    registry_value_ids: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    unit: str = ""
    rationale: str = ""
    sources: tuple[SourceRef, ...] = ()
    #: The registry value is the one of this variety (it replaced the crop-wide value); ``None`` = crop-wide.
    variety_id: str | None = None
    #: The crop-wide registry value holds only for these flowering types (empty = for every variety).
    flowering_types: tuple[str, ...] = ()

    def assumption(self) -> str:
        """One sentence for the assumptions of a result that used this value."""
        names = "; ".join(dict.fromkeys(s.name for s in self.sources)) or note("crop_values.no_source_named")
        ids = ", ".join(self.registry_value_ids)
        scope = note("crop_values.for_variety", variety_id=self.variety_id) if self.variety_id else ""
        types = note("crop_values.holds_for_flowering_types", types=", ".join(self.flowering_types)) if self.flowering_types else ""
        span = ""
        if self.minimum is not None and self.maximum is not None and self.minimum != self.maximum and self.field != "seasonal.harvest_months":
            span = note("crop_values.midpoint_of_range", minimum=f"{self.minimum:g}", maximum=f"{self.maximum:g}", unit=self.unit)
        return note("crop_values.from_registry", field=self.field, scope=scope, ids=ids, sources=names, types=types, span=span)


@dataclass(frozen=True, slots=True)
class EffectiveCrop:
    """The crop with its unset fields filled from the registry, and the origin of every field that has a value.

    ``variety_id`` is the variety the values were chosen for (``None`` = crop-wide). ``restricted`` names the fields a
    registry value would fill but does not, because it holds only for other flowering types: field -> those types.
    """

    crop: Crop
    origins: dict[str, FieldOrigin]
    variety_id: str | None = None
    restricted: dict[str, tuple[str, ...]] = dataclass_field(default_factory=dict)

    def from_registry(self, *fields: str) -> list[FieldOrigin]:
        """The origins of ``fields`` that came from the registry (none for own or unknown values)."""
        return [self.origins[f] for f in fields if f in self.origins and self.origins[f].origin == "registry"]

    def assumptions(self, *fields: str) -> list[str]:
        """Assumption sentences for the ``fields`` a result used that came from the registry (or left unknown by a limit)."""
        notes = [o.assumption() for o in self.from_registry(*fields)]
        for name in fields:
            if name in self.restricted and name not in self.origins:
                types = ", ".join(self.restricted[name])
                notes.append(
                    note(
                        "crop_values.restricted_variety" if self.variety_id else "crop_values.restricted_no_variety",
                        field=name,
                        types=types,
                    )
                )
        return notes


def registry_values_of(repo: Repository, crop_id: str) -> list[RegistryValue]:
    """The active registry values of a crop, in registry order."""
    return [v for v in repo.list(RegistryValue) if isinstance(v, RegistryValue) and v.crop_id == crop_id]


def _source_refs(repo: Repository, value: RegistryValue) -> tuple[SourceRef, ...]:
    refs: list[SourceRef] = []
    for sv_id in value.source_value_ids:
        try:
            sv = repo.get(SourceValue, sv_id)
        except DomainError:
            continue
        if not isinstance(sv, SourceValue):
            continue
        source = None
        if sv.source_id:
            try:
                source = repo.get(Source, sv.source_id)
            except DomainError:
                source = None
        refs.append(source_ref(sv, source))  # type: ignore[arg-type]
    return tuple(refs)


def source_ref(sv: SourceValue, source: Source | None) -> SourceRef:
    """The library view of one source value and its source."""
    return SourceRef(
        source_value_id=sv.id,
        source_id=sv.source_id,
        name=source.name if source else (sv.source_id or ""),
        url=source.url if source else "",
        license_status=source.license_status.value if source else "",
        license_note=source.license_note if source else "",
        evidence_level=sv.evidence_level.value,
        marks=tuple(sorted(m.value for m in sv.validation_marks)),
        minimum=sv.minimum,
        maximum=sv.maximum,
        unit=sv.unit,
        original_minimum=sv.original_minimum,
        original_maximum=sv.original_maximum,
        original_unit=sv.original_unit,
        variety=sv.variety,
        growing_method=sv.growing_method,
        note=sv.note,
        context=tuple(str(c) for c in sv.context),
    )


def _scalar(value: RegistryValue) -> float | None:
    low, high = value.minimum, value.maximum
    if low is None and high is None:
        return None
    if low is None or high is None:
        return low if high is None else high
    return (low + high) / 2


def _months(values: Iterable[RegistryValue]) -> tuple[int, ...]:
    months: set[int] = set()
    for value in values:
        if value.minimum is None or value.maximum is None:
            continue
        months.update(range(int(value.minimum), int(value.maximum) + 1))
    return tuple(sorted(m for m in months if 1 <= m <= 12))  # noqa: PLR2004


def _origin(repo: Repository, field: str, values: list[RegistryValue], value: Any) -> FieldOrigin:
    first = values[0]
    lows = [v.minimum for v in values if v.minimum is not None]
    highs = [v.maximum for v in values if v.maximum is not None]
    return FieldOrigin(
        field=field,
        origin="registry",
        value=value,
        registry_value_ids=tuple(v.id for v in values),
        minimum=min(lows) if lows else None,
        maximum=max(highs) if highs else None,
        unit=first.unit,
        rationale=" ".join(dict.fromkeys(v.rationale for v in values if v.rationale)),
        sources=tuple(ref for v in values for ref in _source_refs(repo, v)),
        variety_id=first.variety_id,
        flowering_types=tuple(dict.fromkeys(str(t) for v in values for t in v.flowering_types)),
    )


def _variety(repo: Repository, crop: Crop, variety: CropVariety | str | None) -> CropVariety | None:
    """The variety record of ``crop`` (an archived one too: a planting keeps its variety), or ``None``."""
    if variety is None or isinstance(variety, CropVariety):
        return variety if variety is None or variety.crop_id == crop.id else None
    try:
        found = repo.get(CropVariety, variety)
    except DomainError:
        return None
    return found if isinstance(found, CropVariety) and found.crop_id == crop.id else None


def _values_by_quantity(
    repo: Repository, crop: Crop, variety: CropVariety | None
) -> tuple[dict[Quantity, list[RegistryValue]], dict[Quantity, tuple[str, ...]]]:
    """The registry values that apply per quantity (variety values first), and the quantities left out by a type limit."""
    crop_wide: dict[Quantity, list[RegistryValue]] = {}
    own_variety: dict[Quantity, list[RegistryValue]] = {}
    limited: dict[Quantity, tuple[str, ...]] = {}
    kind = variety.flowering_type if variety is not None else None
    for value in registry_values_of(repo, crop.id):
        if value.phase_id is not None:
            continue  # phase-specific values describe one phase, not the crop field
        if value.variety_id is not None:
            if variety is not None and value.variety_id == variety.id:
                own_variety.setdefault(value.quantity, []).append(value)
            continue
        if value.flowering_types and kind not in value.flowering_types:
            limited[value.quantity] = tuple(str(t) for t in value.flowering_types)
            continue
        crop_wide.setdefault(value.quantity, []).append(value)
    merged = {**crop_wide, **own_variety}  # a value of the variety replaces the crop-wide value of its quantity
    return merged, {q: types for q, types in limited.items() if q not in merged}


def effective_crop(repo: Repository, crop: Crop, variety: CropVariety | str | None = None) -> EffectiveCrop:
    """Fill the unset fields of ``crop`` from its registry values (the stored record is not changed).

    ``variety`` (record or id) chooses the registry values of that variety where the registry has them, and decides
    whether a value limited to flowering types holds (see the module docstring).
    """
    chosen = _variety(repo, crop, variety)
    by_quantity, limited = _values_by_quantity(repo, crop, chosen)
    restricted = {QUANTITY_FIELDS[q]: types for q, types in limited.items() if q in QUANTITY_FIELDS}
    changes: dict[str, Any] = {}
    seasonal_changes: dict[str, Any] = {}
    climate_changes: dict[str, Any] = {}
    origins: dict[str, FieldOrigin] = {}
    for quantity, field in QUANTITY_FIELDS.items():
        if field == "seasonal.harvest_months":
            own = crop.seasonal.harvest_months
            if own:
                origins[field] = FieldOrigin(field, "own", own)
            elif quantity in by_quantity and (months := _months(by_quantity[quantity])):
                seasonal_changes["harvest_months"] = months
                origins[field] = _origin(repo, field, by_quantity[quantity], months)
            continue
        group, _, name = field.rpartition(".")  # "climate.air_temperature_min" -> the nested record "climate"
        own = getattr(getattr(crop, group), name) if group else getattr(crop, field)
        if own is not None:
            origins[field] = FieldOrigin(field, "own", own)
            continue
        values = by_quantity.get(quantity, [])
        if len(values) != 1:  # none, or two values for one scalar field: nothing is chosen silently
            continue
        number = _scalar(values[0])
        if number is None:
            continue
        if group == "climate":
            climate_changes[name] = number
        else:
            changes[field] = number
        origins[field] = _origin(repo, field, values, number)
        if field == "demand_per_person_per_week" and crop.demand_unit is None:
            changes["demand_unit"] = DemandUnit.KG
            levels = {s.evidence_level for s in origins[field].sources}  # the evidence of the picked source values
            changes["demand_evidence_level"] = EvidenceLevel(levels.pop()) if len(levels) == 1 else EvidenceLevel.UNSET
    if crop.phases:
        origins["phases"] = FieldOrigin("phases", "own", len(crop.phases))
    else:
        built: list[Phase] = []
        used: list[RegistryValue] = []
        for quantity, key, reference in (
            (Quantity.PROPAGATION_DURATION, "propagation", TimeReference.SOWING),
            (Quantity.TRANSPLANT_TO_HARVEST, "to_harvest", TimeReference.TRANSPLANTING),
        ):
            values = by_quantity.get(quantity, [])
            if len(values) == 1 and (days := _scalar(values[0])) is not None:
                built.append(
                    Phase(id=f"{crop.id}#{key}", key=key, name=PHASE_NAMES[key], duration_days=days, time_reference=reference)
                )
                used.append(values[0])
        if crop.user_propagation_days is not None:
            # Stage PR: the user's own propagation phase replaces the registry one (or stands alone where the registry has none);
            # the registry phase "Growing to first harvest" stays beside it. The registry value is not changed.
            own = Phase(
                id=f"{crop.id}#propagation", key="propagation", name=PHASE_NAMES["propagation"],
                duration_days=crop.user_propagation_days,
                time_reference=crop.user_propagation_reference or TimeReference.SOWING,
            )
            built = [own, *(p for p in built if p.key != "propagation")]
            origins["user_propagation"] = FieldOrigin("user_propagation", "own", crop.user_propagation_days)
        if built:
            changes["phases"] = tuple(built)
            if "user_propagation" not in origins or used:
                origins["phases"] = _origin(repo, "phases", used, len(built))
            else:
                origins["phases"] = FieldOrigin("phases", "own", len(built))
    if seasonal_changes:
        changes["seasonal"] = dataclasses.replace(crop.seasonal, **seasonal_changes)
    _fill_frost(repo, crop, chosen, climate_changes, origins)
    if climate_changes:
        changes["climate"] = dataclasses.replace(crop.climate, **climate_changes)
    restricted = {name: types for name, types in restricted.items() if name not in origins}
    return EffectiveCrop(
        dataclasses.replace(crop, **changes) if changes else crop, origins, chosen.id if chosen is not None else None, restricted
    )


def _fill_frost(
    repo: Repository, crop: Crop, variety: CropVariety | None, climate_changes: dict[str, Any], origins: dict[str, FieldOrigin]
) -> None:
    """``climate.frost_sensitivity`` from the crop-wide frost traits: only when every source states the same class."""
    field = "climate.frost_sensitivity"
    if crop.climate.frost_sensitivity is not None:
        origins[field] = FieldOrigin(field, "own", crop.climate.frost_sensitivity)
        return
    traits = [t for t in traits_for(crop, variety, CropTraitKind.FROST_SENSITIVITY) if t.variety is None]
    classes = {t.value for t in traits}
    if len(classes) != 1:  # none, or sources that disagree: stays unknown
        return
    value = FrostSensitivity(classes.pop())
    climate_changes["frost_sensitivity"] = value
    refs: list[SourceRef] = []
    for trait in traits:
        source = None
        if trait.source_id:
            try:
                found = repo.get(Source, trait.source_id)
                source = found if isinstance(found, Source) else None
            except DomainError:
                source = None
        refs.append(
            SourceRef(
                source_value_id="", source_id=trait.source_id, name=source.name if source else (trait.source_id or ""),
                url=source.url if source else "", license_status=source.license_status.value if source else "",
                license_note=source.license_note if source else "", evidence_level=trait.evidence_level.value, marks=(),
                minimum=None, maximum=None, unit="", original_minimum=None, original_maximum=None, original_unit="",
                variety=None, growing_method="", note=trait.note,
            )
        )
    origins[field] = FieldOrigin(
        field, "registry", value, rationale=" ".join(dict.fromkeys(t.note for t in traits if t.note)), sources=tuple(refs)
    )


def climate_values(repo: Repository, crop: Crop, variety: CropVariety | str | None = None) -> dict[Quantity, list[FieldOrigin]]:
    """Registry temperatures that fill no crop field, by quantity (``CLIMATE_QUANTITIES``), as a list of origins.

    A quantity can have several values for different stages (``growing_method``, e.g. ``transplant_production``); each
    origin keeps its stage in ``FieldOrigin.field`` (``<quantity>.<stage>``), its range in ``minimum`` and ``maximum`` and
    its sources. ``value`` is the ``(minimum, maximum)`` pair. A variety's own value replaces the crop-wide one of the same
    quantity and stage; nothing is averaged or invented.
    """
    chosen = _variety(repo, crop, variety)
    crop_wide: dict[tuple[Quantity, str], RegistryValue] = {}
    own: dict[tuple[Quantity, str], RegistryValue] = {}
    kind = chosen.flowering_type if chosen is not None else None
    for value in registry_values_of(repo, crop.id):
        if value.quantity not in CLIMATE_QUANTITIES or value.phase_id is not None:
            continue
        key = (value.quantity, value.growing_method)
        if value.variety_id is not None:
            if chosen is not None and value.variety_id == chosen.id:
                own[key] = value
            continue
        if value.flowering_types and kind not in value.flowering_types:
            continue
        crop_wide[key] = value
    result: dict[Quantity, list[FieldOrigin]] = {}
    for (quantity, stage), value in {**crop_wide, **own}.items():
        origin = _origin(repo, f"{quantity.value}.{stage}" if stage else quantity.value, [value], (value.minimum, value.maximum))
        result.setdefault(quantity, []).append(origin)
    return result


def effective_crops(repo: Repository) -> dict[str, EffectiveCrop]:
    """Effective crop-wide values (no variety) of all active crops by id."""
    return {c.id: effective_crop(repo, c) for c in repo.list(Crop) if isinstance(c, Crop)}


def effective_lookup(repo: Repository) -> Callable[[str, str | None], EffectiveCrop | None]:
    """A cached lookup ``(crop id, variety id or None) -> EffectiveCrop`` of the active crops (``None`` = unknown crop).

    For callers that go through plantings: each planting is valued with the values of its own variety.
    """
    crops = {c.id: c for c in repo.list(Crop) if isinstance(c, Crop)}
    cache: dict[tuple[str, str | None], EffectiveCrop | None] = {}

    def lookup(crop_id: str, variety_id: str | None = None) -> EffectiveCrop | None:
        key = (crop_id, variety_id or None)
        if key not in cache:
            crop = crops.get(crop_id)
            cache[key] = None if crop is None else effective_crop(repo, crop, variety_id or None)
        return cache[key]

    return lookup


def _keyed(
    repo: Repository, crop: Crop, variety: CropVariety | str | None, quantity: Quantity, key_of: Callable[[RegistryValue], str]
) -> dict[str, FieldOrigin]:
    """Registry values of one quantity by key (system, care rule), the variety's own value replacing the crop-wide one.

    The same rules as for the crop fields: phase values are left out, a value limited to flowering types holds only for
    a variety of such a type, and two crop-wide values for one key choose nothing (the key is left out).
    """
    chosen = _variety(repo, crop, variety)
    kind = chosen.flowering_type if chosen is not None else None
    crop_wide: dict[str, list[RegistryValue]] = {}
    own: dict[str, list[RegistryValue]] = {}
    for value in registry_values_of(repo, crop.id):
        if value.quantity is not quantity or value.phase_id is not None or not key_of(value):
            continue
        if value.variety_id is not None:
            if chosen is not None and value.variety_id == chosen.id:
                own.setdefault(key_of(value), []).append(value)
            continue
        if value.flowering_types and kind not in value.flowering_types:
            continue
        crop_wide.setdefault(key_of(value), []).append(value)
    result: dict[str, FieldOrigin] = {}
    for key, values in {**crop_wide, **own}.items():
        if len(values) != 1 or (number := _scalar(values[0])) is None:
            continue
        result[key] = _origin(repo, f"{quantity.value}.{key}", values, number)  # e.g. "plants_per_slot.tower"
    return result


def system_values(
    repo: Repository, crop: Crop, variety: CropVariety | str | None = None, quantity: Quantity = Quantity.PLANTS_PER_SLOT
) -> dict[str, FieldOrigin]:
    """Registry values that depend on the growing system (plants per slot), by system (``GrowingSystem`` value).

    A range is used by its midpoint, like a crop field; the origin keeps the range and the sources. A system without a
    registry value is missing from the result (unknown, never assumed from another system).
    """
    return _keyed(repo, crop, variety, quantity, lambda value: value.growing_method)


def care_intervals(repo: Repository, crop: Crop, variety: CropVariety | str | None = None) -> dict[str, FieldOrigin]:
    """Sourced care intervals in days by care rule key (registry values of the quantity ``care_interval``).

    Passed to ``care_defaults.care_interval`` as ``sourced``: an own rule interval still wins, a rule without a sourced
    interval falls back to the labelled developer default.
    """
    return _keyed(repo, crop, variety, Quantity.CARE_INTERVAL, lambda value: value.care_rule)


def traits_for(crop: Crop, variety: CropVariety | None = None, kind: CropTraitKind | None = None) -> list[CropTrait]:
    """The traits of ``crop`` (of one kind), for one variety: the crop-wide traits whose growth-form limit fits it and the
    traits the sources state for exactly this variety. Without a variety: every crop-wide trait (also those limited to
    growth forms, which say so) and none of a single variety. Sources that disagree stay side by side.
    """
    form = variety.growth_form if variety is not None else None
    result: list[CropTrait] = []
    for trait in crop.traits:
        if kind is not None and trait.kind is not kind:
            continue
        if trait.variety is not None:
            if variety is not None and trait.variety == variety.name:
                result.append(trait)
            continue
        if variety is not None and trait.growth_forms and form not in trait.growth_forms:
            continue
        result.append(trait)
    return result


@dataclass(frozen=True, slots=True)
class NutrientRecipe:
    """One nutrient recipe of one source for one crop (stage R2): the element targets in mg/L the source states together.

    ``elements`` maps a nutrient quantity value (``nutrient_n`` ...) to its ``(minimum, maximum)``. ``stage`` and ``system``
    are those of the source ("" = not stated); ``context`` is not empty when the recipe is an experiment setting or holds
    for microgreens only (then it is no recommendation). Elements the source does not name are missing (unknown).
    """

    group_id: str
    name: str
    crop_id: str
    source_id: str | None
    stage: str
    system: str
    variety: str | None
    context: tuple[str, ...]
    elements: dict[str, tuple[float | None, float | None]]
    source_value_ids: tuple[str, ...]


def nutrient_recipes(repo: Repository, crop_id: str) -> list[NutrientRecipe]:
    """The nutrient recipes of a crop from its source values, grouped by their parameter group, in registry order."""
    groups: dict[str, list[SourceValue]] = {}
    for value in repo.list(SourceValue):
        if (
            isinstance(value, SourceValue) and value.crop_id == crop_id and value.quantity in NUTRIENT_QUANTITIES
            and value.parameter_group is not None and value.parameter_group.group_id
        ):  # fmt: skip
            groups.setdefault(value.parameter_group.group_id, []).append(value)
    recipes: list[NutrientRecipe] = []
    for group_id, values in groups.items():
        first = values[0]
        recipes.append(
            NutrientRecipe(
                group_id=group_id,
                name=first.parameter_group.context if first.parameter_group else "",
                crop_id=crop_id,
                source_id=first.source_id,
                stage=first.stage,
                system=first.system,
                variety=first.variety,
                context=tuple(dict.fromkeys(str(c) for v in values for c in v.context)),
                elements={v.quantity.value: (v.minimum, v.maximum) for v in values},
                source_value_ids=tuple(v.id for v in values),
            )
        )
    return recipes

"""What the planting assistant chooses for a crop (pure): months, growing system, variety, propagation, plants per slot.

Every choice says where it comes from: ``own`` (the user's wish), ``registry`` (a trait or value with its source),
``developer default`` (labelled, ``defaults.py``) or nothing (``None``, unknown with a reason code). Nothing is
invented; a choice the registry cannot support stays unknown and is named.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..crop_values import EffectiveCrop, effective_crop, system_values, traits_for
from ..model.container import ContainerType
from ..model.crops import (
    Crop,
    CropTrait,
    CropTraitKind,
    CropVariety,
    FloweringType,
    GrowingSystem,
    HydroponicSuitability,
    LifeCycle,
    PropagationMethod,
    SystemRating,
)
from ..model.common import Layout
from ..repository import Repository
from .defaults import DEVELOPER_DEFAULT, OWN_STOCK_METHODS, PLANTS_PER_SLOT_DEFAULTS, PROPAGATION_ORDER, USABLE_RATINGS

__all__ = [
    "MONTHS_HARVEST",
    "MONTHS_HEATED",
    "MONTHS_UNKNOWN",
    "Choice",
    "MonthChoice",
    "VarietyChoice",
    "choose_propagation",
    "choose_system",
    "choose_variety",
    "container_slot_count",
    "container_system",
    "is_perennial",
    "plants_per_slot",
    "pollination_of",
    "selectable_months",
    "support_of",
]

#: Bases of the selectable months (the same rules as the demand form of the panel, stage P1 and decision 34).
MONTHS_HEATED = "heated"  # a heated greenhouse: every month
MONTHS_HARVEST = "harvest_months"  # the crop's harvest months (own value or registry value)
MONTHS_UNKNOWN = "unknown"  # no harvest months known: every month, with "harvest time unknown"

_RATING_RANK = {rating: i for i, rating in enumerate(USABLE_RATINGS)}
_REPEAT_FLOWERING = (FloweringType.DAY_NEUTRAL, FloweringType.EVERBEARING)
_SUITABILITY_RANK = {HydroponicSuitability.RECOMMENDED: 0, HydroponicSuitability.TESTED: 1, None: 2}


@dataclass(frozen=True, slots=True)
class MonthChoice:
    """The months a wish may name for a crop and why (``basis``); ``origin`` names the registry value if any."""

    months: tuple[int, ...]
    basis: str
    registry_value_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Choice:
    """One choice: the value (``None`` = unknown), where it comes from, the source ids and reason codes."""

    value: str | float | None
    origin: str | None  # "own", "registry", DEVELOPER_DEFAULT or None
    source_ids: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VarietyChoice:
    """The chosen variety (``None`` = none chosen), its origin, the reason codes and the next-best varieties."""

    variety_id: str | None
    origin: str | None
    reasons: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()


def selectable_months(effective: EffectiveCrop, heated: bool) -> MonthChoice:  # noqa: FBT001
    """Months a wish may name: every month in a heated greenhouse (decision 34), else the harvest months of protected
    cultivation (own value or registry value), else every month with the basis "unknown" (harvest time unknown).
    """
    if heated:
        return MonthChoice(tuple(range(1, 13)), MONTHS_HEATED)
    months = effective.crop.seasonal.harvest_months
    if months:
        origin = effective.origins.get("seasonal.harvest_months")
        ids = origin.registry_value_ids if origin is not None else ()
        return MonthChoice(tuple(months), MONTHS_HARVEST, ids)
    return MonthChoice(tuple(range(1, 13)), MONTHS_UNKNOWN)


def container_system(container: ContainerType, shipped: dict[str, ContainerType] | None = None) -> GrowingSystem | None:
    """The growing system of a container type: its own field, else (a completed shipped template stored before the
    field existed) the system of the shipped template with the same id; ``None`` = not stated."""
    if container.growing_system is not None:
        return container.growing_system
    template = (shipped or {}).get(container.id)
    return template.growing_system if template is not None else None


def container_slot_count(container: ContainerType) -> int | None:
    """Slots of one container of this type (single 1, ring levels x slots per level, grid rows x columns, times the
    sides); ``None`` while a count is not set (a shipped template that is not completed)."""
    sides = container.sides or 1
    if container.layout is Layout.SINGLE:
        return sides
    if container.layout is Layout.RING:
        if container.levels is None or container.slots_per_level is None:
            return None
        return container.levels * container.slots_per_level * sides
    if container.rows is None or container.columns is None:
        return None
    return container.rows * container.columns * sides


def _system_traits(crop: Crop, variety: CropVariety | None) -> list[CropTrait]:
    return [t for t in traits_for(crop, variety, CropTraitKind.GROWING_SYSTEM) if t.rating in _RATING_RANK]


def _trait_rank(trait: CropTrait) -> tuple[int, int, int]:
    """Better first: rating, a statement without a type scope (a scope like "cherry tomatoes" names a type the program
    cannot check for a variety), a statement for every variety before one limited to growth forms."""
    return (_RATING_RANK[trait.rating], 1 if trait.scope else 0, 1 if trait.growth_forms else 0)  # type: ignore[index]


def choose_system(crop: Crop, own: GrowingSystem | None) -> Choice:
    """The growing system for a crop: the user's own choice, else the best-rated system the registry names for the crop
    as a whole (developer decision 97). Ranking: rating (recommended, suited, tested), a statement without a type scope
    before a scoped one, a statement for every variety before one limited to growth forms, then the system name.
    ``problematic`` and ``not_suited`` are never chosen. Without any usable statement the system is unknown.
    """
    if own is not None:
        rated = [t for t in crop.traits if t.kind is CropTraitKind.GROWING_SYSTEM and t.value == own.value]
        reasons = tuple(f"rated:{t.rating}" for t in rated if t.rating is not None) or ("not_rated",)
        return Choice(own.value, "own", tuple(t.source_id for t in rated if t.source_id), reasons)
    traits = sorted(_system_traits(crop, None), key=lambda t: (*_trait_rank(t), t.value))
    if not traits:
        return Choice(None, None, reasons=("growing_system_unknown",))
    best = traits[0]
    same = [t for t in traits if t.value == best.value]
    reasons = [f"rating:{best.rating}"]
    if best.scope:
        reasons.append(f"scope:{best.scope}")
    if best.growth_forms:
        reasons.append("growth_forms:" + ",".join(str(f) for f in best.growth_forms))
    alternatives = tuple(dict.fromkeys(t.value for t in traits if t.value != best.value))
    return Choice(best.value, "registry", tuple(dict.fromkeys(t.source_id for t in same if t.source_id)), tuple(reasons), alternatives)


def _fit(crop: Crop, variety: CropVariety, system: str | None) -> int:
    """How well a variety fits the chosen system: the best rating among the statements that hold for it (0 best);
    ``len(USABLE_RATINGS)`` when none holds; 0 for every variety when no system is chosen (no preference)."""
    if system is None:
        return 0
    ranks = [_RATING_RANK[t.rating] for t in _system_traits(crop, variety) if t.value == system]  # type: ignore[index]
    return min(ranks, default=len(USABLE_RATINGS))


def choose_variety(repo: Repository, crop: Crop, system: str | None, own: str | None) -> VarietyChoice:
    """The variety for a wish: the user's own choice, else the best active variety of the crop (developer decision 96).

    Order (each criterion only decides between varieties equal in the ones before): the variety fits the chosen growing
    system (the best rating of a statement that holds for it, e.g. "bucket, recommended for indeterminate tomatoes");
    repeat flowering (day-neutral or everbearing, for a harvest over several months) before an unknown flowering type
    before short-day; the registry knows a yield per plant for it (so the plant count can be computed); soilless
    suitability (recommended, tested, not stated); the number of variety-list recommendations; the name. A variety a
    source advises against for soilless culture is never chosen.
    """
    if own is not None:
        return VarietyChoice(own, "own")
    varieties = [
        v for v in repo.list(CropVariety)
        if isinstance(v, CropVariety) and v.crop_id == crop.id and v.hydroponic_suitability is not HydroponicSuitability.NOT_RECOMMENDED
    ]  # fmt: skip
    if not varieties:
        return VarietyChoice(None, None, ("no_variety",))
    flowering = any(v.flowering_type is not None for v in varieties)

    def key(variety: CropVariety) -> tuple:
        recs = sum(1 for t in traits_for(crop, variety, CropTraitKind.RECOMMENDATION) if t.variety == variety.name)
        repeat = 0 if variety.flowering_type in _REPEAT_FLOWERING else (1 if variety.flowering_type is None else 2)
        known = effective_crop(repo, crop, variety).crop.expected_yield_per_plant is not None
        return (
            _fit(crop, variety, system), repeat, 0 if known else 1, _SUITABILITY_RANK.get(variety.hydroponic_suitability, 2),
            -recs, variety.name.casefold(),
        )  # fmt: skip

    ranked = sorted(varieties, key=key)
    best = ranked[0]
    fit, repeat, unknown_yield, suitability, recs, _ = key(best)
    reasons: list[str] = []
    if system is not None:
        reasons.append(f"fits:{system}:{USABLE_RATINGS[fit]}" if fit < len(USABLE_RATINGS) else f"fits_not:{system}")
    if flowering and best.flowering_type is not None:
        reasons.append(f"flowering_type:{best.flowering_type}")
    reasons.append("yield_known" if not unknown_yield else "yield_unknown")
    if best.hydroponic_suitability is not None:
        reasons.append(f"hydroponic_suitability:{best.hydroponic_suitability}")
    if recs:
        reasons.append(f"recommendations:{-recs}")
    if best.growth_form is not None:
        reasons.append(f"growth_form:{best.growth_form}")
    return VarietyChoice(best.id, "registry", tuple(reasons), tuple(v.id for v in ranked[1:4]))


def choose_propagation(crop: Crop, variety: CropVariety | None, own: PropagationMethod | None) -> Choice:
    """How to start the crop: the user's own choice, else the first method of ``PROPAGATION_ORDER`` the registry names
    for the crop or the variety (developer decision 94). Methods that need own mother plants are never chosen. Without
    any named method the value is ``None`` with the reason ``propagation_unknown``.
    """
    if own is not None:
        return Choice(own.value, "own")
    traits = traits_for(crop, variety, CropTraitKind.PROPAGATION)
    named = {t.value for t in traits}
    for method in PROPAGATION_ORDER:
        if method.value in named:
            sources = tuple(dict.fromkeys(t.source_id for t in traits if t.value == method.value and t.source_id))
            others = tuple(m for m in sorted(named) if m != method.value)
            return Choice(method.value, "registry", sources, (f"order:{DEVELOPER_DEFAULT}",), others)
    if named & {m.value for m in OWN_STOCK_METHODS}:
        return Choice(None, None, reasons=("propagation_own_stock_only",), alternatives=tuple(sorted(named)))
    return Choice(None, None, reasons=("propagation_unknown",))


def plants_per_slot(repo: Repository, crop: Crop, variety: CropVariety | None, system: str | None, own: float | None) -> Choice:
    """Plants per planting position: own value, else the registry value of the system (a variety value first), else the
    labelled developer default of the system (tower: 1, developer decision 93), else unknown."""
    if own is not None:
        return Choice(own, "own")
    if system is None:
        return Choice(None, None, reasons=("growing_system_unknown",))
    values = system_values(repo, crop, variety)
    if system in values:
        origin = values[system]
        return Choice(origin.value, "registry", tuple(s.source_id for s in origin.sources if s.source_id), (origin.assumption(),))
    default = PLANTS_PER_SLOT_DEFAULTS.get(GrowingSystem(system))
    if default is not None:
        return Choice(default, DEVELOPER_DEFAULT, reasons=(f"plants_per_slot_default:{system}",))
    return Choice(None, None, reasons=(f"plants_per_slot_unknown:{system}",))


def support_of(crop: Crop, variety: CropVariety | None) -> tuple[CropTrait, ...]:
    """The support statements that hold for the variety (e.g. a trellis for indeterminate tomatoes and for cucumbers)."""
    return tuple(traits_for(crop, variety, CropTraitKind.SUPPORT))


def pollination_of(crop: Crop, variety: CropVariety | None) -> tuple[str, ...]:
    """The pollination needs the sources state for the variety (``insects``, ``assisted``, ``avoid``, ``not_needed``)."""
    return tuple(dict.fromkeys(t.value for t in traits_for(crop, variety, CropTraitKind.POLLINATION)))


def is_perennial(crop: Crop, variety: CropVariety | None) -> bool:
    """True when the sources state the crop as perennial and no statement for the variety says otherwise (a variety
    grown as an annual, e.g. strawberry 'Delizz', has only the crop-wide statement and stays perennial here)."""
    cycles = {t.value for t in traits_for(crop, variety, CropTraitKind.LIFE_CYCLE)}
    return LifeCycle.PERENNIAL.value in cycles and LifeCycle.ANNUAL.value not in cycles


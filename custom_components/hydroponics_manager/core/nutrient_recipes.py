"""Nutrient recipes of the registry: the view, the choice for a crop and phase, and the proposal for a circuit (stage NR).

Pure, no Home Assistant. The recipes come from ``crop_values.nutrient_recipes`` (the complete element targets of one source
for one crop, stage and system, in mg/L). Nothing is invented and nothing is averaged:

- Every recipe is classified by its context (``kind``): ``recommendation`` (no context), ``trial`` (experiment setting or
  result, observed condition), ``microgreens``, ``soil`` (soil culture or a soil system) and ``contradictory`` (the source
  contradicts itself). Microgreens, soil and contradictory recipes are shown and never proposed. A trial recipe is proposed
  only when no recommendation fits, and then says so.
- The planting phase is mapped to a registry stage by a table (``PHASE_STAGE``, developer default); a phase the table does not
  know is not guessed: stage-neutral recipes (stage "" or ``whole_crop``) apply, else the crop's only non-seedling stage, else
  the stage is ambiguous and the caller must name it. The growing system of the circuit is mapped from its containers
  (``SYSTEM_OF_CONTAINER``, developer default); an unknown system filters nothing.
- Among the fitting recipes one is chosen by a fixed ranking (recommendation before trial, recipe of the stage before a
  stage-neutral one, recipe of the system before a system-neutral one, recipe of the variety before a general one, then the
  evidence level, then registry order). The others stay listed as alternatives.
- Several crops on one circuit (stage NC): their chosen recipes are compared element by element and the conflict is shown. The
  proposal is the compromise (``core/nutrient_compromise``: per element the value with the smallest largest relative deviation,
  with the deviation per crop and a status); the old conservative pick of one crop's whole recipe stays available as
  ``alternative_single_recipe``. One circuit carries one solution, so the number of solutions is the number of circuits.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from .crop_values import NutrientRecipe, SourceRef, effective_crop, nutrient_recipes, source_ref
from .errors import DomainError
from .model.circuit import Circuit, Fertilizer, Recipe
from .model.common import EvidenceLevel
from .model.container import ContainerType, Slot, Spot
from .model.crops import NUTRIENT_QUANTITIES, Crop, CropVariety, GrowingSystem, Source, SourceValue
from .model.planting import Occupancy, Planting, PlantingEvent, PlantingEventKind, PlantingStatus
from .model.common import EventOrigin
from .nutrient_compromise import (
    NOT_TOLERATED_PERCENT,
    PH_NOT_TOLERATED_UNITS,
    PH_STRONG_UNITS,
    STRONG_COMPROMISE_PERCENT,
    Compromise,
    CompromiseCrop,
    compromise,
    make_crop,
    ph_note,
)
from .repository import Repository
from .texts import Note, note

__all__ = [
    "ELEMENTS",
    "KIND_COMPROMISE",
    "KIND_CONTRADICTORY",
    "KIND_MICROGREENS",
    "KIND_RECOMMENDATION",
    "KIND_SOIL",
    "KIND_TRIAL",
    "PHASE_STAGE",
    "SYSTEM_OF_CONTAINER",
    "AlternativeRecipe",
    "CircuitCrop",
    "CircuitProposal",
    "CropProposal",
    "CurrentRecipe",
    "Deviation",
    "ElementConflict",
    "ElementTarget",
    "RecipeEntry",
    "choose_for_crop",
    "circuit_crops",
    "compromise_crop",
    "compromise_entry",
    "crop_key",
    "circuit_system",
    "classify",
    "current_recipe",
    "deviations",
    "effective_composition",
    "find_entry",
    "propose_for_circuit",
    "recipe_entries",
    "recipe_element_values",
]

#: The element keys (nutrient quantity values) in the order of a recipe table.
ELEMENTS: tuple[str, ...] = tuple(q.value for q in NUTRIENT_QUANTITIES)

KIND_RECOMMENDATION = "recommendation"
KIND_TRIAL = "trial"
KIND_MICROGREENS = "microgreens"
KIND_SOIL = "soil"
KIND_CONTRADICTORY = "contradictory"
#: The kind of the synthetic recipe made by the compromise of several crops (stage NC); it is not a registry recipe.
KIND_COMPROMISE = "compromise"
#: Kinds a proposal may use, best first. The other kinds are shown only.
PROPOSABLE_KINDS: tuple[str, ...] = (KIND_RECOMMENDATION, KIND_TRIAL)

#: Stages without a restriction to one growth stage.
STAGE_NEUTRAL: tuple[str, ...] = ("", "whole_crop")
#: Developer default (NOT a sourced value): the registry stage a planting phase key stands for. A phase that is not listed
#: (for example ``to_harvest`` or a phase the user made) maps to no stage and is not guessed.
PHASE_STAGE: dict[str, str] = {
    "propagation": "seedling",
    "seedling": "seedling",
    "vegetative": "vegetative",
    "flowering": "flowering_fruiting",
    "fruiting": "flowering_fruiting",
    "flowering_fruiting": "flowering_fruiting",
}
#: Developer default (NOT a sourced value): the recipe system (``dwc``, ``nft``, ``substrate``) of a growing system. Systems
#: that are not listed (tower, table, hydroponic) stand for no single recipe system.
SYSTEM_OF_CONTAINER: dict[GrowingSystem, str] = {
    GrowingSystem.RAFT: "dwc",
    GrowingSystem.GUTTER: "nft",
    GrowingSystem.SLAB: "substrate",
    GrowingSystem.BUCKET: "substrate",
    GrowingSystem.POT: "substrate",
}

_EVIDENCE_ORDER = {level.value: index for index, level in enumerate(EvidenceLevel)}
_TRIAL_CONTEXTS = frozenset({"experiment_setting", "experiment_result", "observed_condition"})


def classify(context: Iterable[str], system: str = "") -> str:
    """The kind of a recipe from its contexts and system (the most restrictive statement wins)."""
    contexts = {str(c) for c in context}
    if "source_inconsistent" in contexts:
        return KIND_CONTRADICTORY
    if "soil_culture" in contexts or system == "soil":
        return KIND_SOIL
    if "microgreens" in contexts:
        return KIND_MICROGREENS
    if contexts & _TRIAL_CONTEXTS:
        return KIND_TRIAL
    return KIND_RECOMMENDATION


@dataclass(frozen=True, slots=True)
class ElementTarget:
    """One element of a recipe in mg/L: the range the source states (``minimum`` = ``maximum`` for a single value)."""

    element: str
    minimum: float | None
    maximum: float | None

    @property
    def mid(self) -> float | None:
        """The value a range is compared by: its midpoint (a single bound stands for itself)."""
        if self.minimum is None and self.maximum is None:
            return None
        if self.minimum is None or self.maximum is None:
            return self.maximum if self.minimum is None else self.minimum
        return (self.minimum + self.maximum) / 2


@dataclass(frozen=True, slots=True)
class RecipeEntry:
    """One registry recipe with its marks: stage, system, kind, context, targets and sources."""

    group_id: str
    name: str
    crop_id: str
    stage: str
    system: str
    variety: str | None
    kind: str
    context: tuple[str, ...]
    #: ``True`` when a proposal may use it (a recommendation or a trial setting); other kinds are shown only.
    proposable: bool
    elements: tuple[ElementTarget, ...]
    sources: tuple[SourceRef, ...]
    #: The best evidence level of its sources (``unset`` without any).
    evidence: str
    order: int = 0

    def target(self, element: str) -> ElementTarget | None:
        """The target of one element, or ``None`` when the source does not name it."""
        return next((t for t in self.elements if t.element == element), None)


@dataclass(frozen=True, slots=True)
class Deviation:
    """One element of a recipe against a value: the value, the target range, the deviation in percent of the midpoint.

    ``value`` and ``percent`` are ``None`` when the value is unknown (never 0). ``inside`` is ``None`` when the value is unknown.
    """

    element: str
    minimum: float | None
    maximum: float | None
    mid: float | None
    value: float | None
    percent: float | None
    inside: bool | None


def _get(repo: Repository | None, cls: type, record_id: str | None) -> object | None:
    if repo is None or not record_id:
        return None
    try:
        found = repo.get(cls, record_id)
    except DomainError:
        return None
    return None if getattr(found, "archived", False) else found


def _refs(glob: Repository, recipe: NutrientRecipe) -> tuple[SourceRef, ...]:
    refs: dict[str, SourceRef] = {}
    for sv_id in recipe.source_value_ids:
        sv = _get(glob, SourceValue, sv_id)
        if not isinstance(sv, SourceValue):
            continue
        source = _get(glob, Source, sv.source_id)
        ref = source_ref(sv, source if isinstance(source, Source) else None)
        refs.setdefault(ref.source_id or ref.source_value_id, ref)
    return tuple(refs.values())


def recipe_entries(glob: Repository, crop_id: str) -> list[RecipeEntry]:
    """Every registry recipe of a crop with its kind, element targets (in recipe-table order) and sources, in registry order."""
    entries: list[RecipeEntry] = []
    for index, recipe in enumerate(nutrient_recipes(glob, crop_id)):
        kind = classify(recipe.context, recipe.system)
        refs = _refs(glob, recipe)
        levels = [r.evidence_level for r in refs] or ["unset"]
        evidence = min(levels, key=lambda lv: _EVIDENCE_ORDER.get(lv, len(_EVIDENCE_ORDER)))
        targets = tuple(
            ElementTarget(element, *recipe.elements[element]) for element in ELEMENTS if element in recipe.elements
        )
        entries.append(
            RecipeEntry(
                group_id=recipe.group_id, name=recipe.name, crop_id=crop_id, stage=recipe.stage, system=recipe.system,
                variety=recipe.variety, kind=kind, context=recipe.context, proposable=kind in PROPOSABLE_KINDS,
                elements=targets, sources=refs, evidence=evidence, order=index,
            )
        )  # fmt: skip
    return entries


def find_entry(glob: Repository, group_id: str) -> RecipeEntry | None:
    """The registry recipe with this group id (any crop, any kind), or ``None``."""
    for value in glob.list(SourceValue):
        if (
            isinstance(value, SourceValue) and value.quantity in NUTRIENT_QUANTITIES and value.parameter_group is not None
            and value.parameter_group.group_id == group_id
        ):  # fmt: skip
            return next((e for e in recipe_entries(glob, value.crop_id) if e.group_id == group_id), None)
    return None


def deviations(values: dict[str, float | None] | None, entry: RecipeEntry) -> list[Deviation]:
    """The elements of ``entry`` against ``values`` (mg/L per element; ``None`` = unknown). Percent is of the target midpoint."""
    out: list[Deviation] = []
    for target in entry.elements:
        value = (values or {}).get(target.element)
        mid = target.mid
        percent = (value - mid) / mid * 100.0 if value is not None and mid else None
        inside = None
        if value is not None and (target.minimum is not None or target.maximum is not None):
            low = target.minimum if target.minimum is not None else target.maximum
            high = target.maximum if target.maximum is not None else target.minimum
            inside = bool(low - 1e-9 <= value <= high + 1e-9)  # type: ignore[operator]
        out.append(Deviation(target.element, target.minimum, target.maximum, mid, value, percent, inside))
    return out


# ---------------------------------------------------------------------------------------------------------------------
# Choice for one crop


@dataclass(frozen=True, slots=True)
class CropProposal:
    """The recipe chosen for one crop in one phase, the alternatives, and why nothing was chosen where that is so.

    ``stage`` is the registry stage looked for (``None`` = the phase maps to none), ``stage_note`` says where it comes from.
    ``excluded`` are the recipes of the crop that were left out with the reason code (``kind:<kind>``, ``stage``, ``system``,
    ``variety``): shown, never proposed.
    """

    crop_id: str
    variety_id: str | None
    phase_key: str | None
    stage: str | None
    system: str | None
    chosen: RecipeEntry | None
    alternatives: tuple[RecipeEntry, ...]
    excluded: tuple[tuple[str, str], ...]  # (group id, reason code)
    reasons: tuple[Note, ...]
    causes: tuple[Note, ...]
    entries: tuple[RecipeEntry, ...] = ()


def _stage_for(phase_key: str | None, stage: str | None) -> tuple[str | None, Note | None]:
    if stage:
        return stage, note("nutrient_recipes.stage_given", stage=stage)
    if phase_key and phase_key in PHASE_STAGE:
        return PHASE_STAGE[phase_key], note("nutrient_recipes.stage_from_phase", stage=PHASE_STAGE[phase_key], phase=phase_key)
    return None, None


def choose_for_crop(  # noqa: C901, PLR0912, PLR0913
    glob: Repository,
    crop_id: str,
    *,
    variety_id: str | None = None,
    phase_key: str | None = None,
    stage: str | None = None,
    system: str | None = None,
) -> CropProposal:
    """Choose the recipe for a crop in a phase (see the module docstring); never raises, a failure is a cause."""
    entries = recipe_entries(glob, crop_id)
    variety = _get(glob, CropVariety, variety_id) if variety_id else None
    variety_name = variety.name.casefold() if isinstance(variety, CropVariety) else None
    wanted, stage_note = _stage_for(phase_key, stage)
    reasons: list[Note] = [stage_note] if stage_note is not None else []
    causes: list[Note] = []
    excluded: list[tuple[str, str]] = []
    remaining: list[RecipeEntry] = []
    for entry in entries:
        if not entry.proposable:
            excluded.append((entry.group_id, f"kind:{entry.kind}"))
        elif entry.variety and entry.variety.casefold() != variety_name:
            excluded.append((entry.group_id, "variety"))
        elif system and entry.system and entry.system != system:
            excluded.append((entry.group_id, "system"))
        elif wanted is not None and entry.stage not in (wanted, *STAGE_NEUTRAL):
            excluded.append((entry.group_id, "stage"))
        else:
            remaining.append(entry)
    if wanted is None and remaining:
        # The phase maps to no stage: neutral recipes apply; else the crop's only non-seedling stage; else ambiguous.
        neutral = [e for e in remaining if e.stage in STAGE_NEUTRAL]
        specific = {e.stage for e in remaining if e.stage not in STAGE_NEUTRAL and e.stage != "seedling"}
        if neutral:
            keep = neutral
            reasons.append(note("nutrient_recipes.stage_unmapped_neutral", phase=phase_key or "-"))
        elif len(specific) == 1:
            only = next(iter(specific))
            keep = [e for e in remaining if e.stage == only]
            reasons.append(note("nutrient_recipes.stage_single", phase=phase_key or "-", stage=only))
        else:
            keep = []
            if specific:
                causes.append(note("nutrient_recipes.cause_stage_ambiguous", phase=phase_key or "-", stages=sorted(specific)))
        excluded.extend((e.group_id, "stage") for e in remaining if e not in keep)
        remaining = keep
    if not entries:
        causes.append(note("nutrient_recipes.cause_no_recipe", crop_id=crop_id))
    elif not remaining and not causes:
        if not any(e.proposable for e in entries):
            causes.append(note("nutrient_recipes.cause_no_usable_recipe", crop_id=crop_id, kinds=sorted({e.kind for e in entries})))
        else:
            causes.append(note("nutrient_recipes.cause_no_match", crop_id=crop_id, stage=wanted or "-", system=system or "-", variety=variety_name or "-"))

    def rank(e: RecipeEntry) -> tuple[int, int, int, int, int, int]:
        return (
            PROPOSABLE_KINDS.index(e.kind),
            0 if wanted is not None and e.stage == wanted else 1,
            0 if system and e.system == system else 1,
            0 if e.variety else 1,
            _EVIDENCE_ORDER.get(e.evidence, len(_EVIDENCE_ORDER)),
            e.order,
        )

    ranked = sorted(remaining, key=rank)
    chosen = ranked[0] if ranked else None
    if chosen is not None:
        reasons.append(
            note(
                "nutrient_recipes.reason_ranking", kind=chosen.kind, stage=chosen.stage or "-", system=chosen.system or "-",
                evidence=chosen.evidence, sources=[r.name for r in chosen.sources],
            )  # fmt: skip
        )
        if chosen.kind == KIND_TRIAL:
            reasons.append(note("nutrient_recipes.trial_fallback"))
    return CropProposal(
        crop_id, variety_id, phase_key, wanted, system, chosen, tuple(ranked[1:]), tuple(excluded), tuple(reasons), tuple(causes),
        tuple(entries),
    )  # fmt: skip


# ---------------------------------------------------------------------------------------------------------------------
# The crops of a circuit


@dataclass(frozen=True, slots=True)
class CircuitCrop:
    """A crop (and variety) standing on a circuit now, with the phase its plantings are in."""

    crop_id: str
    variety_id: str | None
    phase_key: str | None
    planting_ids: tuple[str, ...]


def _phase_of(repos: Iterable[Repository], glob: Repository, planting: Planting, when: datetime) -> str | None:
    """The key of the phase of a planting at ``when``: its last recorded phase change, else the first phase of its crop."""
    changes = [
        e
        for repo in repos
        for e in repo.list(PlantingEvent)
        if isinstance(e, PlantingEvent) and e.planting_id == planting.id and e.kind is PlantingEventKind.PHASE_CHANGE
        and e.origin is EventOrigin.ACTUAL and e.time is not None and e.time <= when and e.phase_id
    ]  # fmt: skip
    if changes:
        return max(changes, key=lambda e: e.time).phase_id  # type: ignore[arg-type, return-value]
    crop = _get(glob, Crop, planting.crop_id)
    if not isinstance(crop, Crop):
        return None
    variety = _get(glob, CropVariety, planting.variety) if planting.variety else None
    if isinstance(variety, CropVariety) and variety.phases:
        return variety.phases[0].key or None
    phases = effective_crop(glob, crop, planting.variety).crop.phases
    return (phases[0].key or None) if phases else None


def circuit_crops(  # noqa: PLR0913
    entry_repo: Repository,
    glob: Repository,
    household: Sequence[Repository],
    circuit_id: str,
    when: datetime,
    *,
    until: datetime | None = None,
    include_planned: bool = False,
    exclude_planting_ids: Iterable[str] = (),
) -> list[CircuitCrop]:
    """The crops of the active plantings that stand on the circuit at ``when`` (their slot's spot is on the circuit).

    Stage NC: with ``until`` the plantings that stand there at any time in ``[when, until)`` (``until`` ``None`` with
    ``include_planned`` = to the open end); ``include_planned`` adds planned plantings; ``exclude_planting_ids`` leaves some out.
    """
    spots = {s.id for s in entry_repo.list(Spot) if isinstance(s, Spot) and not s.archived and s.circuit_id == circuit_id}
    slots = {s.id for s in entry_repo.list(Slot) if isinstance(s, Slot) and s.spot_id in spots}
    states = (PlantingStatus.ACTIVE, PlantingStatus.PLANNED) if include_planned else (PlantingStatus.ACTIVE,)
    skip = set(exclude_planting_ids)
    plantings = {
        p.id: p for p in entry_repo.list(Planting)
        if isinstance(p, Planting) and not p.archived and p.status in states and p.id not in skip
    }  # fmt: skip
    repos = list(household) or [entry_repo]
    window = until is not None or include_planned
    groups: dict[tuple[str, str | None, str | None], list[str]] = {}
    for occ in entry_repo.list(Occupancy):
        if not isinstance(occ, Occupancy) or occ.archived or occ.slot_id not in slots or occ.planting_id not in plantings:
            continue
        planting = plantings[occ.planting_id]
        if window:
            end = occ.end or planting.planned_end
            if occ.start is None or (until is not None and occ.start >= until) or (end is not None and end <= when):
                continue
        elif not occ.contains(when):
            continue
        key = (planting.crop_id, planting.variety, _phase_of(repos, glob, planting, max(when, occ.start) if window and occ.start else when))
        ids = groups.setdefault(key, [])
        if planting.id not in ids:
            ids.append(planting.id)
    return [CircuitCrop(c, v, p, tuple(ids)) for (c, v, p), ids in sorted(groups.items(), key=lambda kv: tuple(str(x) for x in kv[0]))]


def circuit_system(entry_repo: Repository, glob: Repository, circuit_id: str) -> str | None:
    """The recipe system of the circuit from its containers; ``None`` when they give none or more than one."""
    systems: set[str | None] = set()
    for spot in entry_repo.list(Spot):
        if not isinstance(spot, Spot) or spot.archived or spot.circuit_id != circuit_id:
            continue
        container = _get(glob, ContainerType, spot.container_type_id) or _get(entry_repo, ContainerType, spot.container_type_id)
        growing = getattr(container, "growing_system", None)
        systems.add(SYSTEM_OF_CONTAINER.get(growing) if growing is not None else None)
    return next(iter(systems)) if len(systems) == 1 else None


# ---------------------------------------------------------------------------------------------------------------------
# Proposal for a circuit


@dataclass(frozen=True, slots=True)
class ElementConflict:
    """An element whose targets of the compared crops do not overlap: ``values`` is ``(crop id, minimum, maximum)`` each."""

    element: str
    values: tuple[tuple[str, float | None, float | None], ...]


@dataclass(frozen=True, slots=True)
class AlternativeRecipe:
    """The old conservative pick (stage NR): one crop's whole recipe, the lowest total of the shared element targets (developer
    default), with the loss for the other crops. Offered next to the compromise, labelled."""

    crop_id: str
    recipe: RecipeEntry
    against_others: tuple[tuple[str, tuple[Deviation, ...]], ...]
    reasons: tuple[Note, ...]


@dataclass(frozen=True, slots=True)
class CircuitProposal:
    """The proposal for a circuit: the recipe of each crop, whether they conflict, and the one recipe proposed.

    With one distinct recipe ``chosen`` is that registry recipe and ``chosen_crop_id`` its crop. With several (stage NC)
    ``chosen`` is the compromise recipe (kind ``compromise``, group id ``compromise:<circuit>``, no sources, element values in
    mg/L; pH and EC are in ``compromise`` only) and ``chosen_crop_id`` is ``None``. ``against_others`` is the deviation of the
    proposed recipe from the recipe of each crop (crop id -> deviations), so the loss for them is visible. ``conflict`` is
    ``True`` when the crops' recipes differ; ``element_conflicts`` lists the elements whose targets do not even overlap.
    ``compromise`` holds the values, the deviation per crop and element, the worst deviation and the status;
    ``alternative_single_recipe`` the conservative pick of one crop's whole recipe.
    """

    circuit_id: str
    system: str | None
    crops: tuple[CropProposal, ...]
    chosen: RecipeEntry | None
    chosen_crop_id: str | None
    conflict: bool
    element_conflicts: tuple[ElementConflict, ...]
    against_others: tuple[tuple[str, tuple[Deviation, ...]], ...]
    reasons: tuple[Note, ...]
    causes: tuple[Note, ...]
    compromise: Compromise | None = None
    alternative_single_recipe: AlternativeRecipe | None = None


def _overlaps(a: ElementTarget, b: ElementTarget) -> bool:
    lows = [x for x in (a.minimum, a.maximum) if x is not None]
    highs = [x for x in (b.minimum, b.maximum) if x is not None]
    if not lows or not highs:
        return True
    return min(lows) <= max(highs) and min(highs) <= max(lows)


def crop_key(crop: CropProposal) -> str:
    """The key of a crop (with variety and phase) in a compromise."""
    return f"{crop.crop_id}|{crop.variety_id or ''}|{crop.phase_key or ''}"


def compromise_crop(
    crop: CropProposal,
    extra: Mapping[str, tuple[float, float]] | None = None,
    count: int = 1,
    limits: Mapping[str, tuple[float | None, float | None]] | None = None,
) -> CompromiseCrop:
    """The compromise input of a crop: the element targets of its chosen recipe plus ``extra`` ranges (pH, EC); no recipe = unknown."""
    if crop.chosen is None:
        return make_crop(crop_key(crop), crop.crop_id, None, count)
    ranges: dict[str, tuple[float | None, float | None]] = {t.element: (t.minimum, t.maximum) for t in crop.chosen.elements}
    ranges.update(extra or {})
    return make_crop(crop_key(crop), crop.crop_id, ranges, count, limits)


def compromise_entry(circuit_id: str, system: str | None, result: Compromise) -> RecipeEntry:
    """The compromise as a recipe: the element values in mg/L (pH and EC are not fertilizer elements and stay in ``result``)."""
    values = result.values
    targets = tuple(ElementTarget(e, values[e], values[e]) for e in ELEMENTS if e in values)
    return RecipeEntry(
        group_id=f"compromise:{circuit_id}", name="compromise", crop_id="", stage="", system=system or "", variety=None,
        kind=KIND_COMPROMISE, context=(), proposable=True, elements=targets, sources=(), evidence="unset", order=0,
    )  # fmt: skip


def _conservative(candidates: list[CropProposal]) -> AlternativeRecipe | None:
    """The old pick of stage NR (see ``AlternativeRecipe``); ``None`` when the recipes share no element."""
    shared = [e for e in ELEMENTS if all(c.chosen.target(e) is not None and c.chosen.target(e).mid is not None for c in candidates)]  # type: ignore[union-attr]
    if not shared:
        return None

    def total(c: CropProposal) -> float:
        return sum(c.chosen.target(e).mid for e in shared)  # type: ignore[union-attr, misc]

    winner = min(candidates, key=lambda c: (total(c), c.crop_id))
    values = {t.element: t.mid for t in winner.chosen.elements}  # type: ignore[union-attr]
    against = tuple(
        (c.crop_id, tuple(deviations(values, c.chosen)))  # type: ignore[arg-type]
        for c in candidates
        if c is not winner
    )
    return AlternativeRecipe(
        winner.crop_id, winner.chosen, against,  # type: ignore[arg-type]
        (note("nutrient_recipes.rule_conservative", elements=shared), note("nutrient_recipes.chosen_crop", crop_id=winner.crop_id)),
    )  # fmt: skip


def propose_for_circuit(  # noqa: PLR0913
    circuit_id: str,
    system: str | None,
    crops: Sequence[CropProposal],
    extra_ranges: Callable[[CropProposal], Mapping[str, tuple[float, float]] | None] | None = None,
    strong_percent: float = STRONG_COMPROMISE_PERCENT,
    counts: Mapping[str, int] | None = None,
    not_tolerated_percent: float = NOT_TOLERATED_PERCENT,
    limits: Callable[[CropProposal], Mapping[str, tuple[float | None, float | None]] | None] | None = None,
    ph_limits: tuple[float, float] | None = None,
) -> CircuitProposal:
    """Combine the per-crop choices into one proposal (see the module docstring); the crops without a recipe are named.

    ``extra_ranges`` gives the pH and EC ranges of a crop (registry) that take part in the compromise next to its recipe
    elements; ``counts`` the plantings per crop key (weights; default 1).
    """
    reasons: list[Note] = []
    causes: list[Note] = []
    if not crops:
        causes.append(note("nutrient_recipes.no_crops", circuit_id=circuit_id))
        return CircuitProposal(circuit_id, system, (), None, None, False, (), (), (), tuple(causes))
    with_recipe = [c for c in crops if c.chosen is not None]
    for crop in crops:
        if crop.chosen is None:
            causes.append(note("nutrient_recipes.crop_without_recipe", crop_id=crop.crop_id, causes=list(crop.causes)))
    if not with_recipe:
        return CircuitProposal(circuit_id, system, tuple(crops), None, None, False, (), (), (), tuple(causes))
    inputs = [
        compromise_crop(
            c, extra_ranges(c) if extra_ranges is not None else None, (counts or {}).get(crop_key(c), 1),
            limits(c) if limits is not None else None,
        )
        for c in crops
    ]
    ph_strong, ph_bad = ph_limits if ph_limits is not None else (PH_STRONG_UNITS, PH_NOT_TOLERATED_UNITS)
    result = compromise(inputs, strong_percent, not_tolerated_percent, ph_strong=ph_strong, ph_not_tolerated=ph_bad)
    unique: dict[str, CropProposal] = {}
    for crop in with_recipe:
        unique.setdefault(crop.chosen.group_id, crop)  # type: ignore[union-attr]
    if len(unique) == 1:
        only = next(iter(unique.values()))
        reasons.append(note("nutrient_recipes.chosen_crop", crop_id=only.crop_id))
        return CircuitProposal(
            circuit_id, system, tuple(crops), only.chosen, only.crop_id, False, (), (), tuple(reasons), tuple(causes), result
        )  # fmt: skip
    candidates = list(unique.values())
    conflicts: list[ElementConflict] = []
    for element in ELEMENTS:
        rows = [(c.crop_id, c.chosen.target(element)) for c in candidates if c.chosen is not None]  # type: ignore[union-attr]
        stated = [(cid, t) for cid, t in rows if t is not None]
        if len(stated) < 2:  # noqa: PLR2004
            continue
        if any(not _overlaps(a[1], b[1]) for i, a in enumerate(stated) for b in stated[i + 1 :]):
            conflicts.append(ElementConflict(element, tuple((cid, t.minimum, t.maximum) for cid, t in stated)))
    reasons.append(note("nutrient_recipes.conflict_crops", count=len(candidates), crops=[c.crop_id for c in candidates]))
    reasons.append(note("nutrient_compromise.chosen_compromise", status=result.status, percent=result.worst_percent))
    reasons.extend(ph_note(result))
    entry = compromise_entry(circuit_id, system, result)
    values = {t.element: t.mid for t in entry.elements}
    against = tuple((c.crop_id, tuple(deviations(values, c.chosen))) for c in candidates)  # type: ignore[arg-type]
    alternative = _conservative(candidates)
    if alternative is None:
        causes.append(note("nutrient_recipes.cause_no_common_elements"))
    return CircuitProposal(
        circuit_id, system, tuple(crops), entry, None, True, tuple(conflicts), against, tuple(reasons), tuple(causes), result, alternative
    )  # fmt: skip


# ---------------------------------------------------------------------------------------------------------------------
# The current recipe of a circuit


@dataclass(frozen=True, slots=True)
class CurrentRecipe:
    """A recipe of the user's circuit as element values in mg/L, where every fertilizer line has a composition.

    ``elements`` is empty and ``causes`` says why when the values are unknown (never partial or 0).
    """

    recipe_id: str
    name: str
    phase_id: str | None
    crop_id: str | None
    items: tuple[tuple[str, float | None], ...]  # (fertilizer id, ml per litre)
    elements: dict[str, float] = field(default_factory=dict)
    causes: tuple[Note, ...] = ()


def effective_composition(fertilizer: Fertilizer) -> dict[str, float]:
    """The stored composition (mg per unit of the basis); total N is the sum of nitrate and ammonium N where only these are stated."""
    comp = {k: float(v) for k, v in fertilizer.composition.items()}
    if "nutrient_n" not in comp and ("nutrient_no3_n" in comp or "nutrient_nh4_n" in comp):
        comp["nutrient_n"] = comp.get("nutrient_no3_n", 0.0) + comp.get("nutrient_nh4_n", 0.0)
    return comp


def recipe_element_values(recipe: Recipe, fertilizers: dict[str, Fertilizer]) -> tuple[dict[str, float], list[Note]]:
    """Element mg/L of a stored recipe (sum of ml per litre times composition per ml); causes when it cannot be computed."""
    causes: list[Note] = []
    if not recipe.items:
        causes.append(note("nutrient_recipes.current_no_lines", recipe_id=recipe.id))
    totals: dict[str, float] = {}
    for line in recipe.items:
        fertilizer = fertilizers.get(line.fertilizer_id)
        label = fertilizer.name if fertilizer is not None else line.fertilizer_id
        if line.ml_per_l is None:
            causes.append(note("nutrient_recipes.current_line_no_amount", fertilizer=label))
        elif fertilizer is None or not fertilizer.composition:
            causes.append(note("nutrient_recipes.current_fertilizer_no_composition", fertilizer=label))
        elif fertilizer.composition_basis != "ml":
            causes.append(note("nutrient_recipes.current_fertilizer_basis_g", fertilizer=label))
        else:
            for element, per_ml in effective_composition(fertilizer).items():
                totals[element] = totals.get(element, 0.0) + per_ml * line.ml_per_l
    return ({} if causes else totals), causes


def current_recipe(
    glob: Repository, circuit_id: str, crop_ids: Sequence[str], phase_keys: Sequence[str | None]
) -> tuple[CurrentRecipe | None, list[Note]]:
    """The stored recipe of the circuit that applies to its crops and phases, as module D picks it (the recipe for exactly the
    phase before one for all phases); ``(None, causes)`` when none or several equally specific ones exist.
    """
    keys = {k for k in phase_keys if k}
    stored = [
        r for r in glob.list(Recipe)
        if isinstance(r, Recipe) and not r.archived and r.circuit_id == circuit_id and (r.crop_id is None or r.crop_id in crop_ids)
        and (r.phase_id is None or r.phase_id in keys)
    ]  # fmt: skip
    if not stored:
        return None, [note("nutrient_recipes.current_none", circuit_id=circuit_id)]
    best = min((2 - (r.phase_id is not None) - (r.crop_id is not None) for r in stored))
    top = [r for r in stored if 2 - (r.phase_id is not None) - (r.crop_id is not None) == best]
    if len(top) > 1:
        return None, [note("nutrient_recipes.current_ambiguous", circuit_id=circuit_id, count=len(top))]
    recipe = top[0]
    fertilizers = {f.id: f for f in glob.list(Fertilizer) if isinstance(f, Fertilizer)}
    values, causes = recipe_element_values(recipe, fertilizers)
    items = tuple((line.fertilizer_id, line.ml_per_l) for line in recipe.items)
    return CurrentRecipe(recipe.id, recipe.name, recipe.phase_id, recipe.crop_id, items, values, tuple(causes)), causes

"""Registry values per growth stage (stage B2, pure, no Home Assistant).

The research of stages R2 to R4 tags a source value with the growth stage it holds for (``SourceValue.stage``: ``seedling``,
``vegetative``, ``flowering_fruiting``, ``planting_out``, ``whole_crop``). The registry formed stage-keyed registry values for
temperatures, light, air and nutrients (``RegistryValue.growing_method`` names the stage: ``transplant_production``,
``vegetative``, ``flowering_fruiting``); pH and EC registry values are crop-wide only. This module answers, for one crop, one
growth stage and one quantity, which value holds and where it comes from. Nothing is stored and nothing is invented.

Order (the first that exists wins):

1. ``registry_stage``: the registry value of this stage (the maintainer's choice, ``growing_method`` = the stage key).
2. ``sources_stage``: built from the source values tagged with this stage that no registry value uses yet and that may form a
   registry value by the rule of the importer (``tools/import_research.py``, rule 2): no context (no experiment setting or
   result, observed condition, microgreens, soil culture or inconsistent source), both bounds stated, no variety other than
   the chosen one, not measured in soil. The range spans these source values; it is never an average. A source value that a
   registry value already uses is represented by that registry value (for leaf, herb and root crops the importer folded the
   vegetative stage into the crop-wide value on purpose). For pH and EC the built value must have the same basis as the
   crop-wide registry value it replaces (an EC "addition to source water" is no total EC); a different or unknown basis on either
   side builds nothing, and the crop-wide value says why (``registry.stage_value_basis_mismatch``).
3. ``crop_wide``: the crop-wide registry value, and the note says so: either it already includes the source values of this
   stage, or there is no value of this stage and the crop-wide value is used instead.
4. ``unknown``: neither.

A planting phase is mapped to a stage by ``PHASE_STAGE`` of stage NR (developer default; ``propagation`` -> ``seedling``,
``vegetative`` -> ``vegetative``, ``flowering`` / ``fruiting`` -> ``flowering_fruiting``). A phase the table does not know
(``to_harvest``, a phase the user named) has no stage: the crop-wide value holds, nothing is guessed.

Derived stage values (``sources_stage``) are never control approval targets: an approval names registry value ids
(``core/approval.py``), and these values have none. They inform the library and feed the pH/EC selection of the tank check
(``registry_ranges`` of module B).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .errors import DomainError
from .model.crops import Crop, CropVariety, Quantity, RegistryValue, SourceValue, ValueBasis
from .nutrient_recipes import PHASE_STAGE
from .repository import Repository
from .texts import Note, note

__all__ = [
    "ORIGIN_CROP_WIDE",
    "ORIGIN_REGISTRY_STAGE",
    "ORIGIN_SOURCES_STAGE",
    "ORIGIN_UNKNOWN",
    "REGISTRY_STAGE_KEY",
    "STAGES",
    "STAGE_ID_PREFIX",
    "STAGE_QUANTITIES",
    "StageValue",
    "stage_of_phase",
    "stage_specific",
    "stage_table",
    "stage_value",
]

#: The growth stages a planting phase can map to (``PHASE_STAGE``), in growth order.
STAGES: tuple[str, ...] = ("seedling", "vegetative", "flowering_fruiting")
#: Source value stage -> ``growing_method`` of a registry value of that stage (the importer's ``STAGE_KEYS``).
REGISTRY_STAGE_KEY: dict[str, str] = {
    "seedling": "transplant_production",
    "vegetative": "vegetative",
    "flowering_fruiting": "flowering_fruiting",
}
#: ``growing_method`` values that are not crop-wide: stages, planting out and other cultures.
_NOT_CROP_WIDE = frozenset({*REGISTRY_STAGE_KEY.values(), "planting_out", "soil", "outdoor", "field"})
#: The quantities that get stage values: pH, EC, light, air and the temperatures that describe a growing stage.
#: Germination, planting-out and frost values have their own gates (``core/climate_check.py``); nutrients are the recipes of
#: stage NR (``core/nutrient_recipes.py``), which choose by stage already.
STAGE_QUANTITIES: tuple[Quantity, ...] = (
    Quantity.PH, Quantity.EC, Quantity.DLI, Quantity.PPFD, Quantity.PHOTOPERIOD, Quantity.DARK_PERIOD, Quantity.HUMIDITY,
    Quantity.AIR_TEMPERATURE_OPTIMUM, Quantity.DAY_TEMPERATURE_OPTIMUM, Quantity.NIGHT_TEMPERATURE_OPTIMUM,
    Quantity.NIGHT_TEMPERATURE_MIN, Quantity.HEAT_STRESS_MAX, Quantity.ROOT_ZONE_TEMPERATURE_MIN,
    Quantity.ROOT_ZONE_TEMPERATURE_OPTIMUM, Quantity.ROOT_ZONE_TEMPERATURE_MAX,
)  # fmt: skip
_SOLUTION = (Quantity.PH, Quantity.EC)
_SOIL_BASES = frozenset({ValueBasis.PH_SOIL, ValueBasis.EC_SOIL_EXTRACT, ValueBasis.EC_DRAINAGE})

ORIGIN_REGISTRY_STAGE = "registry_stage"
ORIGIN_SOURCES_STAGE = "sources_stage"
ORIGIN_CROP_WIDE = "crop_wide"
ORIGIN_UNKNOWN = "unknown"
#: Id prefix of a value built from source values (it is not a registry value and has no registry value id).
STAGE_ID_PREFIX = "stage:"


@dataclass(frozen=True, slots=True)
class StageValue:
    """The value of one quantity for one growth stage of a crop and where it comes from (``origin``, ``note``).

    ``id`` is the registry value id (``registry_stage``, or the single crop-wide value), a ``stage:`` id for a value built from
    source values, ``""`` when several crop-wide values span the range or nothing is known.
    """

    quantity: str
    stage: str
    origin: str
    note: Note
    id: str = ""
    minimum: float | None = None
    maximum: float | None = None
    unit: str = ""
    basis: str | None = None
    registry_value_ids: tuple[str, ...] = ()
    source_value_ids: tuple[str, ...] = ()

    @property
    def stage_specific(self) -> bool:
        """True when the value holds for this stage (a registry value of the stage or one built from its source values)."""
        return self.origin in (ORIGIN_REGISTRY_STAGE, ORIGIN_SOURCES_STAGE)

    def as_registry_value(self, crop_id: str) -> RegistryValue:
        """A transient ``RegistryValue`` of a built value, for callers that read registry values (never stored, never approved)."""
        return RegistryValue(
            id=self.id, name=self.id, crop_id=crop_id, quantity=Quantity(self.quantity), minimum=self.minimum, maximum=self.maximum,
            unit=self.unit, basis=ValueBasis(self.basis) if self.basis else None, source_value_ids=self.source_value_ids,
            growing_method=REGISTRY_STAGE_KEY.get(self.stage, ""), rationale=str(self.note),
        )  # fmt: skip

    def as_dict(self) -> dict[str, Any]:
        """The wire form (the note travels as a ``Note`` and is keyed by the caller)."""
        return {
            "quantity": self.quantity, "stage": self.stage, "origin": self.origin, "id": self.id or None, "minimum": self.minimum,
            "maximum": self.maximum, "unit": self.unit, "basis": self.basis, "registry_value_ids": list(self.registry_value_ids),
            "source_value_ids": list(self.source_value_ids), "note": self.note,
        }  # fmt: skip


def stage_of_phase(phase_key: str | None) -> str | None:
    """The growth stage a planting phase key stands for (``PHASE_STAGE``, developer default); ``None`` = not mapped."""
    return PHASE_STAGE.get(phase_key or "")


def _variety(repo: Repository, variety: CropVariety | str | None) -> CropVariety | None:
    if variety is None or isinstance(variety, CropVariety):
        return variety
    try:
        found = repo.get(CropVariety, variety)
    except DomainError:  # an unknown variety id means: no variety
        return None
    return found if isinstance(found, CropVariety) else None


def _registry_pool(repo: Repository, crop_id: str, quantity: Quantity, variety: CropVariety | None) -> list[RegistryValue]:
    """The registry values of the quantity that apply to the variety: its own values if there are any, else the crop-wide ones."""
    values = [
        v for v in repo.list(RegistryValue)
        if isinstance(v, RegistryValue) and v.crop_id == crop_id and v.quantity is quantity and v.phase_id is None
        and (v.minimum is not None or v.maximum is not None)
    ]  # fmt: skip
    kind = variety.flowering_type if variety is not None else None
    own = [v for v in values if variety is not None and v.variety_id == variety.id]
    return own or [v for v in values if v.variety_id is None and (not v.flowering_types or kind in v.flowering_types)]


def _eligible(value: SourceValue, variety: CropVariety | None) -> bool:
    """A stage source value that may form a value (the importer's rule 2): no context, both bounds, no other variety, no soil."""
    if value.context or value.minimum is None or value.maximum is None:
        return False
    if value.variety and (variety is None or value.variety.casefold() != variety.name.casefold()):
        return False
    if value.quantity in _SOLUTION and (
        value.basis in _SOIL_BASES or value.growing_method == "soil" or value.system in ("soil", "field")
    ):
        return False
    return not (value.system in ("soil", "field") or value.growing_method == "soil")


def _span(values: Iterable[RegistryValue | SourceValue]) -> tuple[float | None, float | None]:
    items = list(values)
    lows = [v.minimum if v.minimum is not None else v.maximum for v in items]
    highs = [v.maximum if v.maximum is not None else v.minimum for v in items]
    return min(x for x in lows if x is not None), max(x for x in highs if x is not None)


def _basis(values: Iterable[RegistryValue | SourceValue], quantity: Quantity) -> str | None:
    bases = {v.basis for v in values}
    if len(bases) == 1:
        only = bases.pop()
        return only.value if only is not None else None
    return ValueBasis.EC_UNKNOWN.value if quantity is Quantity.EC else None


def stage_specific(
    repo: Repository, crop_id: str, quantity: Quantity, stage: str, variety: CropVariety | str | None = None
) -> StageValue | None:
    """The value that holds for exactly this stage (steps 1 and 2 of the module docstring), or ``None``."""
    chosen = _variety(repo, variety)
    key = REGISTRY_STAGE_KEY.get(stage)
    if key is None:
        return None
    pool = _registry_pool(repo, crop_id, quantity, chosen)
    of_stage = [v for v in pool if v.growing_method == key]
    if of_stage:
        low, high = _span(of_stage)
        ids = tuple(v.id for v in of_stage)
        return StageValue(
            quantity.value, stage, ORIGIN_REGISTRY_STAGE,
            note("registry.stage_value_registry", quantity=quantity.value, stage=stage, ids=", ".join(ids)),
            id=ids[0] if len(ids) == 1 else "", minimum=low, maximum=high, unit=of_stage[0].unit, basis=_basis(of_stage, quantity),
            registry_value_ids=ids, source_value_ids=tuple(s for v in of_stage for s in v.source_value_ids),
        )  # fmt: skip
    return _from_sources(repo, crop_id, quantity, stage, chosen)[0]


def _known_basis(basis: str | None) -> bool:
    return basis is not None and basis != ValueBasis.EC_UNKNOWN.value


def _from_sources(
    repo: Repository, crop_id: str, quantity: Quantity, stage: str, chosen: CropVariety | None
) -> tuple[StageValue | None, tuple[str, str, tuple[str, ...]] | None]:
    """Step 2: the value built from the unused stage source values, or ``None``; and, for pH and EC, the basis mismatch that
    kept it from being built: ``(basis of the stage sources, basis of the crop-wide value, the stage source value ids)``.

    pH and EC (coordinator rule, stage B2): a built value must have the same basis as the crop-wide registry value it replaces
    (an EC "addition to source water" is no total EC). If the basis differs, or is unknown on either side (also when there is no
    crop-wide value to compare with), nothing is built.
    """
    used = {s for v in repo.list(RegistryValue) if isinstance(v, RegistryValue) and v.crop_id == crop_id for s in v.source_value_ids}
    tagged = [
        v for v in repo.list(SourceValue)
        if isinstance(v, SourceValue) and v.crop_id == crop_id and v.quantity is quantity and v.stage == stage
        and v.id not in used and _eligible(v, chosen)
    ]  # fmt: skip
    units = {v.unit for v in tagged}
    if not tagged or len(units) != 1:  # none, or units that do not compare: no value is built
        return None, None
    ids = tuple(v.id for v in tagged)
    basis = _basis(tagged, quantity)
    if quantity in _SOLUTION:
        wide = _crop_wide(repo, crop_id, quantity, chosen)
        wide_basis = _basis(wide, quantity) if wide else None
        if not (_known_basis(basis) and _known_basis(wide_basis) and basis == wide_basis):
            return None, (basis or "unknown", wide_basis or "unknown", ids)
    low, high = _span(tagged)
    return StageValue(
        quantity.value, stage, ORIGIN_SOURCES_STAGE,
        note("registry.stage_value_sources", quantity=quantity.value, stage=stage, count=len(ids), ids=", ".join(ids)),
        id=f"{STAGE_ID_PREFIX}{crop_id}:{quantity.value}:{stage}" + (f":{chosen.id}" if chosen is not None and any(v.variety for v in tagged) else ""),
        minimum=low, maximum=high, unit=units.pop(), basis=basis, source_value_ids=ids,
    ), None  # fmt: skip


def _crop_wide(repo: Repository, crop_id: str, quantity: Quantity, variety: CropVariety | None) -> list[RegistryValue]:
    """The crop-wide registry values of the quantity (pH and EC: the selection of the tank check, ``registry_ranges``)."""
    if quantity in _SOLUTION:
        from .modules.b_planting_planning import registry_ranges  # noqa: PLC0415  (lazy: module B imports this module)

        kind = variety.flowering_type if variety is not None else None
        found = registry_ranges(repo, crop_id, variety.id if variety is not None else None, None, kind)
        return list(found[quantity][2]) if quantity in found else []
    return [v for v in _registry_pool(repo, crop_id, quantity, variety) if v.growing_method not in _NOT_CROP_WIDE]


def stage_value(
    repo: Repository, crop_id: str, quantity: Quantity, stage: str, variety: CropVariety | str | None = None
) -> StageValue:
    """The value of ``quantity`` for ``stage`` with its origin (the order of the module docstring); never invented."""
    chosen = _variety(repo, variety)
    found = stage_specific(repo, crop_id, quantity, stage, chosen)
    if found is not None:
        return found
    wide = _crop_wide(repo, crop_id, quantity, chosen)
    if not wide:
        return StageValue(quantity.value, stage, ORIGIN_UNKNOWN, note("registry.stage_value_unknown", quantity=quantity.value, stage=stage))
    low, high = _span(wide)
    ids = tuple(v.id for v in wide)
    sources = {v.id: v for v in repo.list(SourceValue) if isinstance(v, SourceValue) and v.crop_id == crop_id}
    covers = any(sources[s].stage == stage for v in wide for s in v.source_value_ids if s in sources)
    key = "registry.stage_value_crop_wide_covers" if covers else "registry.stage_value_crop_wide"
    text = note(key, quantity=quantity.value, stage=stage, ids=", ".join(ids))
    mismatch = _from_sources(repo, crop_id, quantity, stage, chosen)[1] if quantity in _SOLUTION else None
    if mismatch is not None:  # stage sources exist, but on another (or an unknown) basis than the crop-wide value
        text = note(
            "registry.stage_value_basis_mismatch", quantity=quantity.value, stage=stage, source_ids=", ".join(mismatch[2]),
            stage_basis=mismatch[0], crop_basis=mismatch[1], ids=", ".join(ids),
        )
    return StageValue(
        quantity.value, stage, ORIGIN_CROP_WIDE, text,
        id=ids[0] if len(ids) == 1 else "", minimum=low, maximum=high, unit=wide[0].unit, basis=_basis(wide, quantity),
        registry_value_ids=ids, source_value_ids=tuple(s for v in wide for s in v.source_value_ids),
    )  # fmt: skip


def stage_table(repo: Repository, crop: Crop, variety: CropVariety | str | None = None) -> list[StageValue]:
    """Every stage x quantity of ``STAGE_QUANTITIES`` for which a stage value exists, or a crop-wide value stands in for one.

    A quantity with neither a stage value nor a crop-wide value is left out (it is unknown for every stage). A quantity with
    only a crop-wide value is listed only when some stage has its own value or stage source values were left out for their
    basis, so the table shows what differs by stage and what falls back; quantities without either are the crop values shown
    elsewhere.
    """
    chosen = _variety(repo, variety)
    rows: list[StageValue] = []
    for quantity in STAGE_QUANTITIES:
        values = [stage_value(repo, crop.id, quantity, stage, chosen) for stage in STAGES]
        # a stage value, or stage source values left out for their basis (the table says why the crop-wide value holds)
        if any(v.stage_specific or v.note.key == "registry.stage_value_basis_mismatch" for v in values):
            rows.extend(values)  # a stage without any value says so (unknown)
    return rows

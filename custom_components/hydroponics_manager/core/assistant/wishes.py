"""Wishes of the planting assistant (pure): what a crop offers for a wish, saving and archiving a wish.

A wish stores its quantity as a ``Demand`` of its crop (amount per person and week, unit, months, origin and evidence),
so every household evaluation of module B and I counts it (developer decision 92). The months must be selectable for
the crop (``choose.selectable_months``: heated greenhouse, harvest months, or every month when they are unknown).
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

from ..crop_values import effective_crop
from ..demand import DemandSuggestion, demand_suggestions
from ..errors import NotFound, ValidationFailed
from ..model.assistant import AssistantWish
from ..model.common import EvidenceLevel
from ..model.crops import Crop, CropVariety, DemandUnit, GrowingSystem, PropagationMethod
from ..model.greenhouse import Greenhouse
from ..model.household import Demand, DemandOrigin
from ..repository import Repository
from ..status import Result
from .choose import Choice, MonthChoice, VarietyChoice, choose_system, choose_variety, selectable_months
from ..texts import note

__all__ = ["WishOptions", "active_wishes", "archive_wish", "household_heated", "save_wish", "wish_options"]


@dataclass(frozen=True, slots=True)
class WishOptions:
    """What the assistant offers for a crop before the user wishes it: months, the demand suggestion, its choices."""

    crop_id: str
    months: MonthChoice
    suggestion: DemandSuggestion | None
    system: Choice
    variety: VarietyChoice


def household_heated(entries: dict[str, Repository]) -> bool:
    """True when a greenhouse of the household is heated: every month is selectable then (developer decision 34/45)."""
    return any(
        isinstance(g, Greenhouse) and g.heated for repo in entries.values() for g in repo.list(Greenhouse)
    )


def _crop(glob: Repository, crop_id: str) -> Crop:
    crop = glob.get(Crop, crop_id)
    if crop.archived:
        raise NotFound("not_found", kind="Crop", id=crop_id)
    return crop  # type: ignore[return-value]


def wish_options(glob: Repository, crop_id: str, persons: float | None, heated: bool) -> Result[WishOptions]:  # noqa: FBT001
    """The selectable months, the per-capita and portion suggestion (``core/demand.py``) and the assistant's choices of
    growing system and variety for a crop. Estimated (registry values); unknown for an unknown crop."""
    try:
        crop = _crop(glob, crop_id)
    except NotFound:
        return Result.unknown(note("assistant.crop_not_found", crop_id=crop_id))
    months = selectable_months(effective_crop(glob, crop), heated)
    suggestions = demand_suggestions(glob, persons, [crop.id])
    system = choose_system(crop, None)
    variety = choose_variety(glob, crop, system.value, None)  # type: ignore[arg-type]
    suggestion = suggestions.value[0] if suggestions.value else None
    notes = [*suggestions.assumptions, note("assistant.selectable_months", basis=months.basis)]
    return Result.estimated(WishOptions(crop.id, months, suggestion, system, variety), notes)


def active_wishes(glob: Repository) -> list[AssistantWish]:
    """The active wishes in the order they were made."""
    return [w for w in glob.list(AssistantWish) if isinstance(w, AssistantWish)]


def save_wish(  # noqa: PLR0913
    glob: Repository,
    crop_id: str,
    months: tuple[int, ...],
    amount_per_person_per_week: float,
    *,
    heated: bool,
    unit: DemandUnit = DemandUnit.KG,
    origin: DemandOrigin | None = None,
    evidence_level: EvidenceLevel = EvidenceLevel.UNSET,
    variety_id: str | None = None,
    growing_system: GrowingSystem | None = None,
    propagation: PropagationMethod | None = None,
    plants_per_slot: float | None = None,
    plant_count: int | None = None,
) -> AssistantWish:
    """Create or replace the wish of a crop (one active wish per crop) together with its demand.

    The months must be selectable for the crop (``assistant_month_not_selectable``) and at least one is needed
    (``assistant_months_required``). The demand of the wish is the household demand of the crop for these months: an
    active demand of the crop with the same months is taken over (its amount is replaced; no second demand that would
    count twice), else a new one is made. The wish's own choices are checked (the variety must be of the crop). Raises
    a ``DomainError`` with a translation key; nothing changes then.
    """
    crop = _crop(glob, crop_id)
    chosen = tuple(sorted(set(months)))
    if not chosen:
        raise ValidationFailed("assistant_months_required", crop=crop.name)
    allowed = selectable_months(effective_crop(glob, crop), heated)
    for month in chosen:
        if not 1 <= month <= 12:  # noqa: PLR2004
            raise ValidationFailed("month_out_of_range", month=month)
        if month not in allowed.months:
            raise ValidationFailed("assistant_month_not_selectable", month=month, crop=crop.name)
    if variety_id is not None:
        variety = glob.get(CropVariety, variety_id)
        if not isinstance(variety, CropVariety) or variety.crop_id != crop.id:
            raise ValidationFailed("variety_of_other_crop", variety=variety.name or variety_id, crop=crop.name)
    previous = next((w for w in active_wishes(glob) if w.crop_id == crop.id), None)
    demand = Demand(
        name=crop.name, crop_id=crop.id, amount_per_person_per_week=amount_per_person_per_week, unit=unit, months=chosen,
        origin=origin, evidence_level=evidence_level,
    )  # fmt: skip
    demand.validate()
    same = next(
        (
            d for d in glob.list(Demand)
            if isinstance(d, Demand) and d.crop_id == crop.id and not d.category and tuple(sorted(set(d.months))) == chosen
        ),
        None,
    )  # fmt: skip
    if previous is not None and same is None:
        same = next((d for d in glob.list(Demand) if d.id == previous.demand_id), None)  # its own demand, new months
    wish = AssistantWish(
        name=crop.name, crop_id=crop.id, demand_id=same.id if same is not None else demand.id, variety_id=variety_id,
        growing_system=growing_system, propagation=propagation, plants_per_slot=plants_per_slot, plant_count=plant_count,
    )  # fmt: skip
    if previous is not None:
        wish = dataclasses.replace(wish, id=previous.id)
    wish.validate()
    if same is not None:
        glob.update(dataclasses.replace(demand, id=same.id, name=same.name or demand.name))
    else:
        glob.add(demand)
    if previous is not None:
        glob.update(wish)
        if previous.demand_id != wish.demand_id:  # the wish moved to another demand: its old one is archived
            glob.archive(Demand, previous.demand_id)
    else:
        glob.add(wish)
    return wish


def archive_wish(glob: Repository, wish_id: str) -> AssistantWish:
    """Archive a wish and its demand (the wish was the user's statement of that demand). Never deleted."""
    wish = glob.get(AssistantWish, wish_id)
    if not isinstance(wish, AssistantWish):
        raise NotFound("not_found", kind="AssistantWish", id=wish_id)
    glob.archive(AssistantWish, wish.id)
    try:
        glob.archive(Demand, wish.demand_id)
    except NotFound:
        pass
    return wish

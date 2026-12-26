"""The nutrient compromise on circuits, plans and wishes (stage NC, pure, no Home Assistant).

Glue between the registry recipes (``nutrient_recipes``), the pure compromise and grouping (``nutrient_compromise``) and the
user's data: the compromise a circuit would have with a crop added (planner and ``check_planting``), the crops that ask for a
nutrient solution (current plantings, the accepted plan, the wishes) and the suggested grouping of them onto the available tanks
against the current spot-to-circuit assignment. One circuit carries one nutrient solution; the number of tanks to put crops on is
the number of circuits of the greenhouse (or a number the caller plans with). Nothing is stored and nothing blocks.
"""

from __future__ import annotations

from collections.abc import Sequence
import re
from dataclasses import dataclass
from datetime import datetime

from .crop_values import effective_crop
from .errors import DomainError
from .model.assistant import AssistantPlan, AssistantWish
from .model.circuit import Circuit
from .model.common import ValidationMark
from .model.container import Slot, Spot
from .model.crops import Crop, CropVariety, Quantity, RegistryValue, SourceValue, ValueBasis
from .model.planting import Occupancy, Planting, PlantingStatus
from .nutrient_compromise import (
    STATUS_NOT_TOLERATED,
    STATUS_STRONG,
    Compromise,
    CompromiseCrop,
    Grouping,
    compromise,
    group_crops,
    intolerance_notes,
    ph_note,
    ph_settings_of,
    settings_of,
    tolerance_of,
)
from .nutrient_recipes import (
    CircuitCrop,
    CropProposal,
    _phase_of,
    choose_for_crop,
    circuit_crops,
    circuit_system,
    compromise_crop,
    crop_key,
)
from .repository import Repository
from .texts import Note, note

__all__ = [
    "CircuitStatus",
    "GroupingCrop",
    "NutrientGrouping",
    "collect_crops",
    "compromise_with_new",
    "first_phase",
    "nutrient_grouping",
    "SaltTolerance",
    "ph_ec_ranges",
    "salt_tolerance_info",
    "salt_tolerance_notes",
    "tolerance_limits",
]

_QUANTITIES = (Quantity.PH, Quantity.EC)


def _get(repo: Repository | None, cls: type, record_id: str | None) -> object | None:
    if repo is None or not record_id:
        return None
    try:
        found = repo.get(cls, record_id)
    except DomainError:
        return None
    return None if getattr(found, "archived", False) else found


def ph_ec_ranges(glob: Repository, crop_id: str, variety_id: str | None, phase_key: str | None) -> dict[str, tuple[float, float]]:
    """The registry pH and EC range of a crop in a phase (the same selection as the tank check of module B); empty where none."""
    from .modules.b_planting_planning import registry_ranges  # noqa: PLC0415  (lazy: the modules import this package's neighbours)

    variety = _get(glob, CropVariety, variety_id)
    kind = variety.flowering_type if isinstance(variety, CropVariety) else None
    found = registry_ranges(glob, crop_id, variety_id, phase_key, kind)
    return {q.value: (found[q][0], found[q][1]) for q in _QUANTITIES if q in found}


#: Tolerance quantity -> (compromise element, index of the bound: 0 = lower limit, 1 = upper limit). ``ec_threshold`` and ``ec_slope`` are the onset
#: and the steepness of a yield loss, not a point of "not tolerated"; sodium, chloride and the ammonium share are no element of the compromise.
_LIMIT_ELEMENT: dict[Quantity, tuple[str, int]] = {
    Quantity.PH_TOLERANCE_MIN: ("ph", 0), Quantity.PH_TOLERANCE_MAX: ("ph", 1), Quantity.EC_DAMAGE: ("ec", 1),
    Quantity.NUTRIENT_B_MAX: (Quantity.NUTRIENT_B.value, 1), Quantity.NUTRIENT_MN_MAX: (Quantity.NUTRIENT_MN.value, 1),
    Quantity.NUTRIENT_ZN_MAX: (Quantity.NUTRIENT_ZN.value, 1), Quantity.NUTRIENT_CU_MAX: (Quantity.NUTRIENT_CU.value, 1),
}  # fmt: skip
#: The bases that may decide "not tolerated": a limit measured in the nutrient solution as fed. The soil saturation extract (ECe) and the drainage never do.
_DECIDING_BASIS = {
    Quantity.EC_DAMAGE: {ValueBasis.EC_TOTAL}, Quantity.PH_TOLERANCE_MIN: {ValueBasis.PH_NUTRIENT_SOLUTION},
    Quantity.PH_TOLERANCE_MAX: {ValueBasis.PH_NUTRIENT_SOLUTION},
}  # fmt: skip


def _decides(glob: Repository, value: RegistryValue) -> bool:
    """A registry tolerance value may decide only when it was measured in the nutrient solution and none of its sources is an experiment
    setting or result, an observed condition, soil culture, microgreens or contradictory (the importer never forms such a value; this
    is the second line)."""
    allowed = _DECIDING_BASIS.get(value.quantity)
    if allowed is not None and value.basis not in allowed:
        return False
    if value.growing_method.strip().casefold() == "soil":
        return False
    for source_value_id in value.source_value_ids:
        source = _get(glob, SourceValue, source_value_id)
        if isinstance(source, SourceValue) and (
            source.context or ValidationMark.CONTRADICTORY in source.validation_marks
            or source.basis in (ValueBasis.EC_SOIL_EXTRACT, ValueBasis.EC_DRAINAGE)
        ):
            return False
    return True


def tolerance_limits(glob: Repository, crop_id: str, variety_id: str | None) -> dict[str, tuple[float | None, float | None]]:
    """The registry's explicit tolerance or damage limits of a crop per element (pH, EC, nutrients): ``{element: (minimum, maximum)}``.

    Read from the registry values of the tolerance quantities (stage R4; the values of the variety if there are any, else the crop-wide
    ones for all phases): ``ph_tolerance_min`` / ``ph_tolerance_max`` (element ``ph``), ``ec_damage`` (element ``ec``, upper limit) and
    ``nutrient_b_max`` ... ``nutrient_cu_max`` (the element's upper limit). Only a value measured in the nutrient solution counts
    (``_decides``): FAO values for the soil saturation extract (ECe) and experiment results never do, so on the shipped registry this finds
    none and the developer-default threshold decides. Where the sources differ a registry value is a span; the more lenient end is used
    (a lower limit takes the lowest, an upper limit the highest value), because "not tolerated" is a strong claim.
    """
    found: dict[str, list[float]] = {}
    for value in glob.list(RegistryValue):
        if not (isinstance(value, RegistryValue) and not value.archived and value.crop_id == crop_id and value.quantity in _LIMIT_ELEMENT):
            continue
        if value.phase_id is not None or value.flowering_types or not _decides(glob, value):
            continue
        if value.variety_id is not None and value.variety_id != variety_id:
            continue
        element, bound = _LIMIT_ELEMENT[value.quantity]
        number = value.minimum if bound == 0 else value.maximum
        if number is None:
            number = value.maximum if bound == 0 else value.minimum
        if number is None:
            continue
        found.setdefault(f"{element}|{bound}|{'own' if value.variety_id else 'crop'}", []).append(float(number))
    limits: dict[str, tuple[float | None, float | None]] = {}
    for element in {key.split("|")[0] for key in found}:
        bounds: list[float | None] = []
        for bound in (0, 1):
            numbers = found.get(f"{element}|{bound}|own") or found.get(f"{element}|{bound}|crop") or []
            bounds.append((min(numbers) if bound == 0 else max(numbers)) if numbers else None)
        limits[element] = (bounds[0], bounds[1])
    return limits


@dataclass(frozen=True, slots=True)
class SaltTolerance:
    """The FAO salt tolerance of a crop as a threshold and slope for the soil saturation extract (ECe): information, never a limit.

    ``scope`` is the qualifier of the FAO row where it is narrower than the registry crop (red beet is not chard, scallop squash is not
    zucchini); ``""`` when the row is the crop.
    """

    crop_id: str
    scope: str
    threshold: float
    slope: float
    source_id: str | None


_SCOPE = re.compile(r"\[scope: ([^\]]*)\]")


def salt_tolerance_info(glob: Repository, crop_id: str) -> list[SaltTolerance]:
    """The FAO soil-extract threshold and slope pairs of a crop (source values with the basis ``ec_soil_extract``), one per source row."""
    rows: dict[tuple[str | None, str], dict[Quantity, float]] = {}
    for value in glob.list(SourceValue):
        if not (
            isinstance(value, SourceValue) and not value.archived and value.crop_id == crop_id and value.basis is ValueBasis.EC_SOIL_EXTRACT
            and value.quantity in (Quantity.EC_THRESHOLD, Quantity.EC_SLOPE) and value.minimum is not None
        ):
            continue
        match = _SCOPE.search(value.note)
        rows.setdefault((value.source_id, match.group(1) if match else ""), {})[value.quantity] = value.minimum
    return [
        SaltTolerance(crop_id, scope, pair[Quantity.EC_THRESHOLD], pair[Quantity.EC_SLOPE], source_id)
        for (source_id, scope), pair in sorted(rows.items(), key=lambda kv: (kv[0][1], kv[0][0] or ""))
        if Quantity.EC_THRESHOLD in pair and Quantity.EC_SLOPE in pair
    ]


def salt_tolerance_notes(glob: Repository, result: Compromise | None) -> list[Note]:
    """Information next to a compromise warning: the FAO salt tolerance (soil extract) of each crop whose EC the compromise misses.

    Shown only where the compromise has a deviation on EC (``ec`` is an element of the compromise only where the crops have registry
    EC ranges). ECe is not the EC of a nutrient solution, so this decides nothing and the note says it.
    """
    if result is None or result.status in ("ok", "unknown"):
        return []
    notes: list[Note] = []
    seen: set[str] = set()
    for fit in result.crops:
        if fit.crop_id in seen or not any(element == "ec" and abs(percent) > 1e-9 for element, percent in fit.deviations):
            continue
        seen.add(fit.crop_id)
        notes.extend(
            note("nutrient_compromise.salt_tolerance_fao", crop_id=info.crop_id, scope=f" [{info.scope}]" if info.scope else "",
                 threshold=info.threshold, slope=info.slope)
            for info in salt_tolerance_info(glob, fit.crop_id)
        )  # fmt: skip
    return notes


def first_phase(glob: Repository, crop_id: str, variety_id: str | None) -> str | None:
    """The key of the first phase of a crop (a new planting starts in it); ``None`` when it has none."""
    crop = _get(glob, Crop, crop_id)
    if not isinstance(crop, Crop):
        return None
    phases = effective_crop(glob, crop, variety_id).crop.phases
    return (phases[0].key or None) if phases else None


class _Choices:
    """A small cache of ``choose_for_crop`` and the pH/EC ranges for one calculation."""

    def __init__(self, glob: Repository, system: str | None = None) -> None:
        self.glob = glob
        self.system = system
        self._proposals: dict[tuple, CropProposal] = {}
        self._ranges: dict[tuple, dict[str, tuple[float, float]]] = {}

    def proposal(self, crop_id: str, variety_id: str | None, phase_key: str | None) -> CropProposal:
        key = (crop_id, variety_id, phase_key, self.system)
        if key not in self._proposals:
            self._proposals[key] = choose_for_crop(self.glob, crop_id, variety_id=variety_id, phase_key=phase_key, system=self.system)
        return self._proposals[key]

    def crop(self, crop_id: str, variety_id: str | None, phase_key: str | None, count: int = 1) -> CompromiseCrop:
        proposal = self.proposal(crop_id, variety_id, phase_key)
        rkey = (crop_id, variety_id, phase_key)
        if rkey not in self._ranges:
            self._ranges[rkey] = ph_ec_ranges(self.glob, crop_id, variety_id, phase_key)
        return compromise_crop(proposal, self._ranges[rkey], count, tolerance_limits(self.glob, crop_id, variety_id))


def compromise_with_new(  # noqa: PLR0913
    entry_repo: Repository,
    glob: Repository,
    household: Sequence[Repository],
    circuit_id: str,
    start: datetime,
    end: datetime | None,
    crop_id: str,
    variety_id: str | None,
    strong_percent: float | None = None,
    exclude_planting_ids: Sequence[str] = (),
    phase_key: str | None = None,
    choices: _Choices | None = None,
) -> tuple[Compromise | None, Compromise | None]:
    """``(before, after)``: the compromise of the circuit with the crops that stand there during ``[start, end)`` (active and
    planned plantings), and with the new crop added (in its first phase unless ``phase_key``). ``before`` is ``None`` without
    another crop. Both are ``None`` when the circuit does not exist."""
    if not isinstance(_get(entry_repo, Circuit, circuit_id), Circuit):
        return None, None
    strong = strong_percent if strong_percent is not None else settings_of(glob)[0]
    intolerable = tolerance_of(glob)[0]
    ph_strong, _, ph_bad, _ = ph_settings_of(glob)
    pick = choices or _Choices(glob, circuit_system(entry_repo, glob, circuit_id))
    others = circuit_crops(
        entry_repo, glob, household, circuit_id, start, until=end, include_planned=True, exclude_planting_ids=exclude_planting_ids
    )  # fmt: skip
    base = [pick.crop(c.crop_id, c.variety_id, c.phase_key, len(c.planting_ids) or 1) for c in others]
    new = pick.crop(crop_id, variety_id, phase_key or first_phase(glob, crop_id, variety_id))
    if any(c.key == new.key for c in base):  # the same crop in the same phase: it adds a planting, not a new demand
        merged = [CompromiseCrop(c.key, c.crop_id, c.ranges, c.count + 1, c.limits) if c.key == new.key else c for c in base]
        return (
            compromise(base, strong, intolerable, ph_strong=ph_strong, ph_not_tolerated=ph_bad),
            compromise(merged, strong, intolerable, ph_strong=ph_strong, ph_not_tolerated=ph_bad),
        )
    before = compromise(base, strong, intolerable, ph_strong=ph_strong, ph_not_tolerated=ph_bad) if base else None
    return before, compromise([*base, new], strong, intolerable, ph_strong=ph_strong, ph_not_tolerated=ph_bad)


# ---------------------------------------------------------------------------------------------------------------------
# The crops that ask for a solution and the grouping onto the tanks


@dataclass(frozen=True, slots=True)
class GroupingCrop:
    """A crop (variety, phase) that needs a nutrient solution: where it comes from, how many plantings, where it stands now.

    ``sources`` are ``planting`` (an active planting), ``plan`` (the accepted assistant plan), ``wish`` (an active wish) or ``given``
    (named by the caller); ``circuits`` the circuits its current plantings stand on (``""`` = a spot without a circuit).
    ``recipe`` is the group id of the recipe chosen for it (``None`` = no recipe: unknown).
    """

    key: str
    crop_id: str
    variety_id: str | None
    phase_key: str | None
    count: int
    sources: tuple[str, ...]
    planting_ids: tuple[str, ...]
    circuits: tuple[str, ...]
    recipe: str | None = None


@dataclass(frozen=True, slots=True)
class CircuitStatus:
    """The compromise of one circuit as it is now: its crops and the plantings that stand on it."""

    circuit_id: str
    name: str
    keys: tuple[str, ...]
    planting_ids: tuple[str, ...]
    compromise: Compromise | None


@dataclass(frozen=True, slots=True)
class NutrientGrouping:
    """The suggested grouping of the crops onto the tanks against the current assignment.

    ``tanks_from`` is ``circuits`` or ``given``; ``assignment`` maps a crop key to ``(suggested group index, current circuit ids)``;
    ``strong_plantings`` are the plantings that stand on a circuit with a strong or not tolerated compromise now;
    ``not_tolerated_plantings`` those of crops that probably do not tolerate their circuit's solution; ``warnings`` the keyed
    warnings of every crop that probably does not tolerate the suggested tank or its circuit as it is now (warning only).
    """

    tanks: int
    tanks_from: str
    circuits: int
    strong_percent: float
    strong_origin: str
    crops: tuple[GroupingCrop, ...]
    suggested: Grouping
    assignment: tuple[tuple[str, int | None, tuple[str, ...]], ...]
    current: tuple[CircuitStatus, ...]
    strong_plantings: tuple[tuple[str, str, str], ...]  # (planting id, crop id, circuit id)
    notes: tuple[Note, ...]
    not_tolerated_percent: float = 40.0
    not_tolerated_origin: str = "developer default"
    not_tolerated_plantings: tuple[tuple[str, str, str], ...] = ()
    warnings: tuple[Note, ...] = ()
    #: Stage Q: the pH limits in pH units and where they come from (``own`` or ``developer default``).
    ph_strong_units: float = 0.3
    ph_strong_origin: str = "developer default"
    ph_not_tolerated_units: float = 0.6
    ph_not_tolerated_origin: str = "developer default"


def collect_crops(
    entry_repo: Repository, glob: Repository, household: Sequence[Repository], when: datetime
) -> list[GroupingCrop]:
    """The crops of the active plantings standing at ``when`` (all spots of the entry), of the accepted plan and of the wishes.

    Plan and wishes use the first phase of the crop (their phase at the time is not known). Merged by crop, variety and phase.
    """
    spots = {s.id: s for s in entry_repo.list(Spot) if isinstance(s, Spot) and not s.archived}
    slots = {s.id: s for s in entry_repo.list(Slot) if isinstance(s, Slot) and s.spot_id in spots}
    plantings = {
        p.id: p for p in entry_repo.list(Planting) if isinstance(p, Planting) and not p.archived and p.status is PlantingStatus.ACTIVE
    }  # fmt: skip
    repos = list(household) or [entry_repo]
    found: dict[str, dict] = {}

    def add(crop_id: str, variety_id: str | None, phase_key: str | None, source: str, planting_id: str | None, circuit: str | None) -> None:
        key = f"{crop_id}|{variety_id or ''}|{phase_key or ''}"
        row = found.setdefault(key, {"crop": crop_id, "variety": variety_id, "phase": phase_key, "sources": [], "ids": [], "circuits": []})
        if source not in row["sources"]:
            row["sources"].append(source)
        if planting_id and planting_id not in row["ids"]:
            row["ids"].append(planting_id)
        if circuit is not None and circuit not in row["circuits"]:
            row["circuits"].append(circuit)

    for occ in entry_repo.list(Occupancy):
        if not isinstance(occ, Occupancy) or occ.archived or occ.planting_id not in plantings or not occ.contains(when):
            continue
        slot = slots.get(occ.slot_id)
        if slot is None:
            continue
        planting = plantings[occ.planting_id]
        add(planting.crop_id, planting.variety, _phase_of(repos, glob, planting, when), "planting", planting.id, spots[slot.spot_id].circuit_id or "")
    plan = next((p for p in glob.list(AssistantPlan) if isinstance(p, AssistantPlan) and not p.archived), None)
    planned_wishes: set[str] = set()
    for item in plan.items if plan is not None else ():
        planned_wishes.add(item.wish_id)
        add(item.crop_id, item.variety_id, first_phase(glob, item.crop_id, item.variety_id), "plan", None, None)
    for wish in glob.list(AssistantWish):
        if isinstance(wish, AssistantWish) and not wish.archived and wish.id not in planned_wishes:
            add(wish.crop_id, wish.variety_id, first_phase(glob, wish.crop_id, wish.variety_id), "wish", None, None)
    return [
        GroupingCrop(k, r["crop"], r["variety"], r["phase"], max(len(r["ids"]), 1), tuple(r["sources"]), tuple(r["ids"]), tuple(r["circuits"]))
        for k, r in sorted(found.items())
    ]  # fmt: skip


def nutrient_grouping(  # noqa: PLR0913
    entry_repo: Repository,
    glob: Repository,
    household: Sequence[Repository],
    when: datetime,
    tanks: int | None = None,
    crops: Sequence[str] | None = None,
    strong_percent: float | None = None,
) -> NutrientGrouping:
    """Group the crops onto the tanks and compare with the circuits as they are (see the module docstring).

    ``crops`` are crop ids named by the caller (first phase, no plantings); without them the crops come from
    ``collect_crops``. ``tanks`` defaults to the number of circuits of the entry.
    """
    limit, origin = settings_of(glob)
    if strong_percent is not None:
        limit, origin = strong_percent, "own"
    intolerable, intolerable_origin = tolerance_of(glob)
    ph_strong, ph_strong_origin, ph_bad, ph_bad_origin = ph_settings_of(glob)
    circuits = [c for c in entry_repo.list(Circuit) if isinstance(c, Circuit) and not c.archived]
    notes: list[Note] = [note("nutrient_compromise.system_unfiltered")]
    if tanks is None:
        tanks_from, count = "circuits", len(circuits)
        notes.append(note("nutrient_compromise.tanks_from_circuits", tanks=count))
    else:
        tanks_from, count = "given", tanks
        notes.append(note("nutrient_compromise.tanks_given", tanks=count))
    if crops is not None:
        notes.append(note("nutrient_compromise.crops_given"))
        wanted = [GroupingCrop(f"{c}||{first_phase(glob, c, None) or ''}", c, None, first_phase(glob, c, None), 1, ("given",), (), ()) for c in crops]
    else:
        wanted = collect_crops(entry_repo, glob, household, when)
    if not wanted:
        notes.append(note("nutrient_compromise.no_crops"))
    pick = _Choices(glob)
    inputs = [pick.crop(c.crop_id, c.variety_id, c.phase_key, c.count) for c in wanted]
    # the keys of the compromise inputs follow ``crop_key`` of the proposal (crop, variety, phase)
    grouping = group_crops(inputs, count, limit, intolerable, ph_strong=ph_strong, ph_not_tolerated=ph_bad)
    notes.extend(grouping.notes)
    for group in grouping.groups:
        notes.extend(salt_tolerance_notes(glob, group.compromise))
    warnings: list[Note] = [n for n in grouping.notes if n.key == "nutrient_compromise.not_tolerated"]
    group_of = {key: index for index, group in enumerate(grouping.groups) for key in group.keys}
    rows = tuple(
        GroupingCrop(
            c.key, c.crop_id, c.variety_id, c.phase_key, c.count, c.sources, c.planting_ids, c.circuits,
            pick.proposal(c.crop_id, c.variety_id, c.phase_key).chosen.group_id if pick.proposal(c.crop_id, c.variety_id, c.phase_key).chosen else None,
        )
        for c in wanted
    )  # fmt: skip
    assignment = tuple((c.key, group_of.get(c.key), c.circuits) for c in wanted)
    current: list[CircuitStatus] = []
    strong_plantings: list[tuple[str, str, str]] = []
    bad_plantings: list[tuple[str, str, str]] = []
    for circuit in sorted(circuits, key=lambda c: (c.name.casefold(), c.id)):
        stay = circuit_crops(entry_repo, glob, household, circuit.id, when)
        choices = _Choices(glob, circuit_system(entry_repo, glob, circuit.id))
        members = [choices.crop(c.crop_id, c.variety_id, c.phase_key, len(c.planting_ids) or 1) for c in stay]
        result = compromise(members, limit, intolerable, ph_strong=ph_strong, ph_not_tolerated=ph_bad) if members else None
        ids = tuple(pid for c in stay for pid in c.planting_ids)
        current.append(CircuitStatus(circuit.id, circuit.name, tuple(crop_key(choices.proposal(c.crop_id, c.variety_id, c.phase_key)) for c in stay), ids, result))
        if result is not None:
            notes.append(note("nutrient_compromise.circuit_status", circuit=circuit.name or circuit.id, status=result.status, percent=result.worst_percent))
            notes.extend(ph_note(result))
            if result.status in (STATUS_STRONG, STATUS_NOT_TOLERATED):
                strong_plantings.extend((pid, c.crop_id, circuit.id) for c in stay for pid in c.planting_ids)
            bad_keys = {i.key for i in result.intolerances}
            bad_plantings.extend(
                (pid, c.crop_id, circuit.id) for c in stay for pid in c.planting_ids
                if crop_key(choices.proposal(c.crop_id, c.variety_id, c.phase_key)) in bad_keys
            )  # fmt: skip
            warnings.extend(intolerance_notes(result.intolerances, circuit.name or circuit.id))
            notes.extend(salt_tolerance_notes(glob, result))
    if strong_plantings:
        names = sorted({circuit for _, _, circuit in strong_plantings})
        notes.append(note("nutrient_compromise.plantings_on_strong", count=len(strong_plantings), circuits=names))
    return NutrientGrouping(
        count, tanks_from, len(circuits), limit, origin, rows, grouping, assignment, tuple(current), tuple(strong_plantings),
        tuple(dict.fromkeys([*notes, *warnings])), intolerable, intolerable_origin, tuple(bad_plantings), tuple(dict.fromkeys(warnings)),
        ph_strong, ph_strong_origin, ph_bad, ph_bad_origin,
    )  # fmt: skip


"""Nutrient compromise per tank (stage NC, pure, no Home Assistant, no numpy).

In this model one circuit carries one nutrient solution, so the number of solutions is the number of circuits. When crops with
different recipes (and pH/EC ranges) share one solution, the solution is a compromise, and when there are fewer solutions than
distinct recipes, the crops are grouped onto the available ones. Nothing here blocks anything: a strong compromise is a warning.

**The compromise of one group.** Per element every crop that states it has a target range ``[lo, hi]`` (a single value is
``lo = hi``). The relative deviation of a value ``x`` from a crop is ``(lo - x) / lo`` below the range, ``(x - hi) / hi`` above it and
0 inside. The compromise value of the element is the ``x`` with the smallest *largest* deviation over the crops (minimax). If the
ranges overlap that is the midpoint of their intersection (deviation 0). Otherwise the maximum of the convex piecewise linear
deviations is smallest where a rising branch of one crop meets a falling branch of another, ``x = 2 / (1/hi_i + 1/lo_j)`` (the
harmonic mean of the two bounds), or at a range bound; the candidates are evaluated and the best taken. An element a crop does not
state does not constrain that crop (named per element). A crop with a bound of 0 or less has no defined relative deviation for that
element and is left out of it (named). pH and EC are treated like elements where the crops have registry ranges. Crops without a
recipe are *unknown*: listed, never guessed.

**pH in pH units (stage Q, owner decision 2026-11-05, question 5).** pH is a logarithmic scale, so a percent of the bound means
little. Its deviation is measured in pH units outside the crop's range (``lo - x`` below, ``x - hi`` above), the compromise value is
the minimax of these absolute deviations (the midpoint of the intersection, or of the gap between the highest lower bound and the
lowest upper bound), and its levels have their own limits: strong *from* ``PH_STRONG_UNITS``, not tolerated *from*
``PH_NOT_TOLERATED_UNITS`` (both developer defaults, changeable next to the percent limits; "from" includes the limit, while the
percent limits count only above them, as the owner worded both). The percent fields (``worst_percent``, ``max_percent``,
``deviations``) hold the other elements only; the pH deviation is kept apart (``worst_ph``, ``max_ph``, ``ph_deviation``). Where one
order over both is needed (grouping, planner), the deviations are compared as a share of their strong limit (``severity``): for
percent-only crops that is the percent order scaled by a constant, so the grouping is the same as before.

**The status.** ``ok`` = every deviation is 0; ``compromise`` = the worst deviation of any crop is at most the strong limit;
``strong_compromise`` = above it; ``not_tolerated`` (a separate, higher level) = the compromise value lies where the plant takes
damage. It is decided per crop and element in this order: (1) the registry's explicit tolerance limits of the crop for the element
(``CompromiseCrop.limits``; a value outside them is not tolerated; the adapter ``nutrient_circuit.tolerance_limits`` reads the registry
values measured in the nutrient solution, stage R4; the shipped registry has none: the FAO values are for the soil extract and the one ``ec_damage``
is an experiment result), (2) otherwise a deviation above ``NOT_TOLERATED_PERCENT``, a labelled
developer default clearly above the strong limit, changeable like it. Not tolerated is a warning only, never a block. The strong limit is a developer default (``STRONG_COMPROMISE_PERCENT``), changeable by the user
(record ``NutrientCompromiseSettings``).

**The grouping.** ``group_crops`` partitions the crops onto at most ``k`` groups (tanks), minimising first the largest worst-crop
deviation and then the sum of the worst-crop deviations (weighted by the number of plantings of a crop). Crops with identical
targets are one class and never split. With at most ``EXACT_MAX_CLASSES`` classes the search is exact (set partitions in
restricted-growth order with pruning on the largest deviation, which only grows when a crop is added to a group); above that a
greedy agglomerative clustering merges the pair of groups whose merge costs least until ``k`` groups remain. The method used is
named in the result. With ``k`` at least the number of classes every crop class has its own group and every deviation is 0.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from .model.assistant import NutrientCompromiseSettings
from .repository import Repository
from .texts import Note, note

__all__ = [
    "DEVELOPER_DEFAULT",
    "EXACT_MAX_CLASSES",
    "NOT_TOLERATED_PERCENT",
    "PH_ELEMENT",
    "PH_NOT_TOLERATED_UNITS",
    "PH_STRONG_UNITS",
    "STATUS_COMPROMISE",
    "STATUS_NOT_TOLERATED",
    "STATUS_OK",
    "STATUS_STRONG",
    "STATUS_UNKNOWN",
    "STRONG_COMPROMISE_PERCENT",
    "Compromise",
    "Intolerance",
    "CompromiseCrop",
    "CropFit",
    "ElementCompromise",
    "GroupResult",
    "Grouping",
    "compromise",
    "group_crops",
    "make_crop",
    "minimax_value",
    "intolerance_notes",
    "minimax_absolute",
    "ph_limits_of",
    "ph_note",
    "ph_settings_of",
    "settings_of",
    "tolerance_of",
]

DEVELOPER_DEFAULT = "developer default"
STATUS_OK = "ok"
STATUS_COMPROMISE = "compromise"
STATUS_STRONG = "strong_compromise"
STATUS_NOT_TOLERATED = "not_tolerated"
STATUS_UNKNOWN = "unknown"

#: Developer default (NOT a sourced value): the worst relative deviation (percent, of the bound of the crop's own range) above which a
#: compromise is "strong". Reason: a fifth off the range is where a source recipe and a grower would no longer call it "about the
#: same"; the user changes it with ``set_nutrient_compromise_settings``.
STRONG_COMPROMISE_PERCENT = 20.0
#: Developer default: up to this many classes of crops (distinct targets) the grouping is searched exactly (Bell(10) = 115975
#: partitions at most); above it the greedy clustering is used.
EXACT_MAX_CLASSES = 10
#: Developer default (NOT a sourced value): the worst relative deviation (percent) above which, where the registry has no explicit
#: tolerance limit for the crop, the compromise is taken as outside what the plant tolerates. Reason: twice the strong limit; a
#: fifth off the range is a compromise, two fifths off is where a source recipe no longer describes the plant's diet. The user
#: changes it with ``set_nutrient_compromise_settings``.
NOT_TOLERATED_PERCENT = 40.0
#: The element measured in pH units instead of percent (stage Q).
PH_ELEMENT = "ph"
#: Developer default (NOT a sourced value; owner decision 2026-11-05, question 5): from this many pH units outside a crop's range
#: the compromise is strong. The user changes it with ``set_nutrient_compromise_settings`` (``ph_strong_units``).
PH_STRONG_UNITS = 0.3
#: Developer default (NOT a sourced value; owner decision 2026-11-05, question 5): from this many pH units outside a crop's range
#: (where the registry has no tolerance limit of its own) the plant probably does not tolerate the compromise. Changeable like the
#: strong limit (``ph_not_tolerated_units``).
PH_NOT_TOLERATED_UNITS = 0.6
_EPS = 1e-9


def ph_settings_of(glob: Repository | None) -> tuple[float, str, float, str]:
    """The pH limits in pH units and where they come from: ``(strong, origin, not tolerated, origin)``; origin ``own`` or
    ``developer default``."""
    strong, strong_origin = PH_STRONG_UNITS, DEVELOPER_DEFAULT
    bad, bad_origin = PH_NOT_TOLERATED_UNITS, DEVELOPER_DEFAULT
    if glob is not None:
        for record in glob.list(NutrientCompromiseSettings):
            if not isinstance(record, NutrientCompromiseSettings) or record.archived:
                continue
            if record.ph_strong_units is not None:
                strong, strong_origin = record.ph_strong_units, "own"
            if record.ph_not_tolerated_units is not None:
                bad, bad_origin = record.ph_not_tolerated_units, "own"
            break
    return strong, strong_origin, bad, bad_origin


def ph_limits_of(glob: Repository | None) -> tuple[float, float]:
    """``(strong, not tolerated)`` in pH units (own values or the developer defaults)."""
    strong, _, bad, _ = ph_settings_of(glob)
    return strong, bad


def settings_of(glob: Repository | None) -> tuple[float, str]:
    """The strong limit in percent and where it comes from (``own`` or ``developer default``)."""
    if glob is not None:
        for record in glob.list(NutrientCompromiseSettings):
            if isinstance(record, NutrientCompromiseSettings) and not record.archived and record.strong_percent is not None:
                return record.strong_percent, "own"
    return STRONG_COMPROMISE_PERCENT, DEVELOPER_DEFAULT


def tolerance_of(glob: Repository | None) -> tuple[float, str]:
    """The not-tolerated limit in percent and where it comes from (``own`` or ``developer default``)."""
    if glob is not None:
        for record in glob.list(NutrientCompromiseSettings):
            if isinstance(record, NutrientCompromiseSettings) and not record.archived and record.not_tolerated_percent is not None:
                return record.not_tolerated_percent, "own"
    return NOT_TOLERATED_PERCENT, DEVELOPER_DEFAULT


@dataclass(frozen=True, slots=True)
class CompromiseCrop:
    """A crop (with variety and phase) that takes part: its target ranges per element, or ``None`` = no recipe (unknown).

    ``ranges`` is ``((element, lo, hi), ...)`` sorted by element; ``count`` the number of plantings it stands for (the weight in
    the sum of the grouping).
    """

    key: str
    crop_id: str
    ranges: tuple[tuple[str, float, float], ...] | None
    count: int = 1
    #: Registry tolerance limits ``((element, minimum, maximum), ...)`` (a bound may be ``None``); empty = the registry has none.
    limits: tuple[tuple[str, float | None, float | None], ...] = ()

    def limit_of(self, element: str) -> tuple[float | None, float | None] | None:
        for name, lo, hi in self.limits:
            if name == element:
                return lo, hi
        return None

    @property
    def known(self) -> bool:
        return bool(self.ranges)

    def range_of(self, element: str) -> tuple[float, float] | None:
        for name, lo, hi in self.ranges or ():
            if name == element:
                return lo, hi
        return None


def make_crop(
    key: str,
    crop_id: str,
    ranges: Mapping[str, tuple[float | None, float | None]] | None,
    count: int = 1,
    limits: Mapping[str, tuple[float | None, float | None]] | None = None,
) -> CompromiseCrop:
    """A crop from ``{element: (minimum, maximum)}``; a single bound stands for a single value; no bound at all is not stated."""
    if not ranges:
        return CompromiseCrop(key, crop_id, None, count)
    lim = tuple((e, v[0], v[1]) for e, v in sorted((limits or {}).items()) if v[0] is not None or v[1] is not None)
    rows: list[tuple[str, float, float]] = []
    for element in sorted(ranges):
        low, high = ranges[element]
        if low is None and high is None:
            continue
        low = high if low is None else low
        high = low if high is None else high
        rows.append((element, float(min(low, high)), float(max(low, high))))  # type: ignore[type-var,arg-type]
    return CompromiseCrop(key, crop_id, tuple(rows) or None, count, lim)


@dataclass(frozen=True, slots=True)
class ElementCompromise:
    """One element of the compromise: the value, whether the ranges overlap, the largest deviation, who states it and who does not."""

    element: str
    value: float
    overlapping: bool
    max_percent: float
    stated_by: tuple[str, ...]
    unstated_by: tuple[str, ...]
    zero_target_by: tuple[str, ...] = ()
    #: ``percent`` (``max_percent`` holds the deviation) or ``ph`` (stage Q: ``max_ph`` holds it in pH units, ``max_percent`` is 0).
    unit: str = "percent"
    max_ph: float | None = None


@dataclass(frozen=True, slots=True)
class Intolerance:
    """A crop that probably does not tolerate the compromise: the element, the value, the crop's range and the deviation in percent.

    ``basis`` is ``registry`` (outside the registry's tolerance limit) or ``developer default`` (deviation above the limit).
    For pH (stage Q) ``ph`` is the deviation in pH units and ``percent`` is 0.
    """

    key: str
    crop_id: str
    element: str
    value: float
    minimum: float
    maximum: float
    percent: float
    basis: str
    ph: float | None = None


@dataclass(frozen=True, slots=True)
class CropFit:
    """One crop against the compromise: signed deviation in percent per stated element (negative = the compromise is below its
    range), the worst (absolute) deviation and its element, and the elements it does not state. pH is not among the percent
    deviations (stage Q): ``ph_deviation`` is its signed deviation in pH units (``None`` = the crop states no pH)."""

    key: str
    crop_id: str
    deviations: tuple[tuple[str, float], ...]
    worst_percent: float
    worst_element: str | None
    unstated: tuple[str, ...]
    count: int = 1
    not_tolerated: bool = False
    ph_deviation: float | None = None


@dataclass(frozen=True, slots=True)
class Compromise:
    """The compromise of a group: per element, per crop, the worst deviation, the status and the unknown crops."""

    status: str
    strong_percent: float
    worst_percent: float
    elements: tuple[ElementCompromise, ...]
    crops: tuple[CropFit, ...]
    unknown_keys: tuple[str, ...]
    notes: tuple[Note, ...] = ()
    intolerances: tuple[Intolerance, ...] = ()
    not_tolerated_percent: float = NOT_TOLERATED_PERCENT
    #: Stage Q: the largest pH deviation of any crop in pH units (0 = none or no pH) and the two pH limits used.
    worst_ph: float = 0.0
    ph_strong: float = PH_STRONG_UNITS
    ph_not_tolerated: float = PH_NOT_TOLERATED_UNITS

    @property
    def values(self) -> dict[str, float]:
        return {e.element: e.value for e in self.elements}

    def crop_severity(self, fit: CropFit) -> float:
        """The worst deviation of a crop as a share of its strong limit (percent and pH on one scale; stage Q)."""
        percent = fit.worst_percent / self.strong_percent if self.strong_percent > 0 else fit.worst_percent
        ph = abs(fit.ph_deviation or 0.0)
        return max(percent, ph / self.ph_strong if self.ph_strong > 0 else ph)

    @property
    def severity(self) -> float:
        """The largest crop severity (0 = no deviation; 1 = at the strong limit)."""
        return max((self.crop_severity(c) for c in self.crops), default=0.0)

    @property
    def weighted_severity(self) -> float:
        """The sum of the crop severities weighted by their plantings."""
        return sum(self.crop_severity(c) * c.count for c in self.crops)

    @property
    def not_tolerated_weight(self) -> int:
        return sum(c.count for c in self.crops if c.not_tolerated)

    @property
    def weighted_sum(self) -> float:
        return sum(c.worst_percent * c.count for c in self.crops)


def _dev(x: float, lo: float, hi: float) -> float:
    if x < lo:
        return (lo - x) / lo
    if x > hi:
        return (x - hi) / hi
    return 0.0


def minimax_value(ranges: Sequence[tuple[float, float]]) -> tuple[float, float, bool]:
    """``(x, largest relative deviation as a fraction, ranges overlap)`` for positive ranges (see the module docstring)."""
    low = max(lo for lo, _ in ranges)
    high = min(hi for _, hi in ranges)
    if low <= high + _EPS:
        return (low + high) / 2, 0.0, True
    candidates = {x for r in ranges for x in r}
    candidates.update(2.0 / (1.0 / hi + 1.0 / lo) for _, hi in ranges for lo, _ in ranges if hi < lo)
    best_x, best = math.inf, math.inf
    for x in sorted(candidates):
        worst = max(_dev(x, lo, hi) for lo, hi in ranges)
        if worst < best - 1e-12:
            best_x, best = x, worst
    return best_x, best, False


def minimax_absolute(ranges: Sequence[tuple[float, float]]) -> tuple[float, float, bool]:
    """``(x, largest absolute deviation, ranges overlap)``: the minimax in the units of the value (pH, stage Q). It is the midpoint
    of the intersection (deviation 0), or else of the gap between the highest lower bound and the lowest upper bound."""
    low = max(lo for lo, _ in ranges)
    high = min(hi for _, hi in ranges)
    if low <= high + _EPS:
        return (low + high) / 2, 0.0, True
    return (low + high) / 2, (low - high) / 2, False


def _ph_element(
    stated: Sequence[tuple[CompromiseCrop, tuple[float, float]]], unstated: Sequence[str], ph_strong: float, ph_not_tolerated: float
) -> tuple[ElementCompromise, dict[str, float], list[Intolerance], list[tuple[CompromiseCrop, float, float]]]:
    """Stage Q: the pH element in pH units: the element row, the signed deviation per crop key, the intolerances and the crops at
    or above the strong limit ``(crop, value, deviation)``."""
    x, worst, overlap = minimax_absolute([r for _, r in stated])
    row = ElementCompromise(PH_ELEMENT, x, overlap, 0.0, tuple(c.key for c, _ in stated), tuple(unstated), (), "ph", worst)
    devs: dict[str, float] = {}
    intolerances: list[Intolerance] = []
    strong: list[tuple[CompromiseCrop, float, float]] = []
    for crop, (lo, hi) in stated:
        signed = x - lo if x < lo else (x - hi if x > hi else 0.0)
        devs[crop.key] = signed
        limit = crop.limit_of(PH_ELEMENT)
        if limit is not None:  # the registry's explicit tolerance limits decide first
            low, high = limit
            outside = (low is not None and x < low - _EPS) or (high is not None and x > high + _EPS)
            basis = "registry"
        else:
            outside = abs(signed) >= ph_not_tolerated - _EPS
            basis = DEVELOPER_DEFAULT
        if outside:
            intolerances.append(Intolerance(crop.key, crop.crop_id, PH_ELEMENT, x, lo, hi, 0.0, basis, abs(signed)))
        if abs(signed) >= ph_strong - _EPS:
            strong.append((crop, x, abs(signed)))
    return row, devs, intolerances, strong


def compromise(  # noqa: C901, PLR0912, PLR0915
    crops: Iterable[CompromiseCrop],
    strong_percent: float = STRONG_COMPROMISE_PERCENT,
    not_tolerated_percent: float = NOT_TOLERATED_PERCENT,
    *,
    ph_strong: float = PH_STRONG_UNITS,
    ph_not_tolerated: float = PH_NOT_TOLERATED_UNITS,
) -> Compromise:
    """The compromise for the crops of one group (see the module docstring). Pure; crops without ranges are listed as unknown."""
    members = list(crops)
    known = [c for c in members if c.known]
    unknown = tuple(c.key for c in members if not c.known)
    notes: list[Note] = [
        note("nutrient_compromise.rule_minimax"),
        note("nutrient_compromise.strong_limit", percent=strong_percent),
        note("nutrient_compromise.not_tolerated_limit", percent=not_tolerated_percent),
    ]
    notes.extend(note("nutrient_compromise.unknown_crop", crop_id=c.crop_id) for c in members if not c.known)
    if not known:
        return Compromise(
            STATUS_UNKNOWN, strong_percent, 0.0, (), (), unknown, tuple(notes), (), not_tolerated_percent, 0.0, ph_strong, ph_not_tolerated
        )  # fmt: skip
    elements = sorted({name for c in known for name, _, _ in c.ranges or ()})
    if PH_ELEMENT in elements:
        notes.append(note("nutrient_compromise.ph_rule", strong=ph_strong, not_tolerated=ph_not_tolerated))
    results: list[ElementCompromise] = []
    deviations: dict[str, list[tuple[str, float]]] = {c.key: [] for c in known}
    ph_devs: dict[str, float] = {}
    strong_ph: list[tuple[CompromiseCrop, float, float]] = []
    intolerances: list[Intolerance] = []
    for element in elements:
        stated, zero, unstated = [], [], []
        for crop in known:
            rng = crop.range_of(element)
            if rng is None:
                unstated.append(crop.key)
            elif element != PH_ELEMENT and (rng[0] <= 0 or rng[1] <= 0):
                zero.append(crop.key)
            else:
                stated.append((crop, rng))
        if element == PH_ELEMENT:  # stage Q: in pH units, never in percent (a crop stating pH always is in ``stated``)
            row, ph_devs, ph_bad, strong_ph = _ph_element(stated, unstated, ph_strong, ph_not_tolerated)
            results.append(row)
            intolerances.extend(ph_bad)
            if unstated:
                notes.append(note("nutrient_compromise.unstated", element=element, crops=unstated))
            continue
        if not stated:
            # only crops with a non-positive bound state it: no relative deviation exists; the midpoint of the first is shown
            first = next(c for c in known if c.range_of(element) is not None)
            lo, hi = first.range_of(element)  # type: ignore[misc]
            results.append(ElementCompromise(element, (lo + hi) / 2, True, 0.0, (), tuple(unstated), tuple(zero)))
            notes.append(note("nutrient_compromise.zero_target", element=element, crops=zero))
            continue
        x, worst, overlap = minimax_value([r for _, r in stated])
        results.append(
            ElementCompromise(element, x, overlap, worst * 100.0, tuple(c.key for c, _ in stated), tuple(unstated), tuple(zero))
        )  # fmt: skip
        for crop, (lo, hi) in stated:
            if x < lo:
                signed = -(lo - x) / lo * 100.0
            elif x > hi:
                signed = (x - hi) / hi * 100.0
            else:
                signed = 0.0
            deviations[crop.key].append((element, signed))
            limit = crop.limit_of(element)
            if limit is not None:  # the registry's explicit tolerance limits decide first
                low, high = limit
                outside = (low is not None and x < low - _EPS) or (high is not None and x > high + _EPS)
                basis = "registry"
            else:
                outside = abs(signed) > not_tolerated_percent + _EPS
                basis = DEVELOPER_DEFAULT
            if outside:
                intolerances.append(Intolerance(crop.key, crop.crop_id, element, x, lo, hi, abs(signed), basis))
        if unstated:
            notes.append(note("nutrient_compromise.unstated", element=element, crops=unstated))
        if zero:
            notes.append(note("nutrient_compromise.zero_target", element=element, crops=zero))
    fits: list[CropFit] = []
    bad = {i.key for i in intolerances}
    for crop in known:
        devs = tuple(deviations[crop.key])
        worst_element, worst_percent = max(devs, key=lambda d: abs(d[1]), default=(None, 0.0))
        stated_here = {name for name, _, _ in crop.ranges or ()}
        fits.append(
            CropFit(
                crop.key, crop.crop_id, devs, abs(worst_percent), worst_element, tuple(e for e in elements if e not in stated_here),
                crop.count, crop.key in bad, ph_devs.get(crop.key),
            )
        )  # fmt: skip
    worst_all = max((f.worst_percent for f in fits), default=0.0)
    worst_ph = max((abs(v) for v in ph_devs.values()), default=0.0)
    if intolerances:
        status = STATUS_NOT_TOLERATED
    elif worst_all <= _EPS and worst_ph <= _EPS:
        status = STATUS_OK
    elif worst_all > strong_percent + _EPS or strong_ph:
        status = STATUS_STRONG
    else:
        status = STATUS_COMPROMISE
    if status in (STATUS_STRONG, STATUS_NOT_TOLERATED) and worst_all > strong_percent + _EPS:
        worst_fit = max(fits, key=lambda f: f.worst_percent)
        notes.append(
            note("nutrient_compromise.status_strong", crop_id=worst_fit.crop_id, element=worst_fit.worst_element or "-", percent=worst_all, limit=strong_percent)
        )  # fmt: skip
    if strong_ph:
        crop, value, dev = max(strong_ph, key=lambda r: r[2])
        notes.append(note("nutrient_compromise.status_strong_ph", crop_id=crop.crop_id, value=value, ph=dev, limit=ph_strong))
    return Compromise(
        status, strong_percent, worst_all, tuple(results), tuple(fits), unknown, tuple(notes), tuple(intolerances), not_tolerated_percent,
        worst_ph, ph_strong, ph_not_tolerated,
    )  # fmt: skip


def intolerance_notes(items: Iterable[Intolerance], where: str) -> list[Note]:
    """The keyed warnings "the crop probably does not tolerate the solution of ``where``" (a circuit name or a tank label)."""
    return [
        note(
            "nutrient_compromise.not_tolerated_ph", crop_id=i.crop_id, circuit=where, value=i.value, ph=i.ph,
            range=f"{i.minimum:g}-{i.maximum:g}", basis=i.basis,
        )  # fmt: skip
        if i.ph is not None
        else note(
            "nutrient_compromise.not_tolerated", crop_id=i.crop_id, circuit=where, element=i.element, value=i.value,
            percent=i.percent, range=f"{i.minimum:g}-{i.maximum:g}", basis=i.basis,
        )  # fmt: skip
        for i in items
    ]


def ph_note(result: Compromise | Grouping | None) -> list[Note]:
    """Stage Q: the pH part next to a percent figure (empty when no crop's pH range is missed); the percent figures leave pH out."""
    if result is None or result.worst_ph <= _EPS:
        return []
    return [note("nutrient_compromise.ph_deviation", ph=result.worst_ph, strong=result.ph_strong, not_tolerated=result.ph_not_tolerated)]


# ---------------------------------------------------------------------------------------------------------------------
# Grouping onto the available tanks


@dataclass(frozen=True, slots=True)
class GroupResult:
    """One group (tank): the keys of its crops and their compromise."""

    keys: tuple[str, ...]
    compromise: Compromise


@dataclass(frozen=True, slots=True)
class Grouping:
    """The suggested grouping of crops onto at most ``tanks`` solutions.

    ``method`` is ``exact``, ``greedy``, ``singletons`` (every class has its own tank: nothing to search) or ``none`` (nothing to
    group). ``worst_percent`` is the largest worst-crop deviation over the groups, ``sum_percent`` the weighted sum of the worst-crop
    deviations. ``not_enough_tanks`` is set when a strong compromise remains.
    """

    method: str
    tanks: int
    classes: int
    groups: tuple[GroupResult, ...]
    unknown_keys: tuple[str, ...]
    worst_percent: float
    sum_percent: float
    status: str
    not_enough_tanks: bool
    notes: tuple[Note, ...] = ()
    #: Stage Q: the largest pH deviation over the groups in pH units and the pH limits used (pH is not in ``worst_percent``).
    worst_ph: float = 0.0
    ph_strong: float = PH_STRONG_UNITS
    ph_not_tolerated: float = PH_NOT_TOLERATED_UNITS


def _signature(crop: CompromiseCrop) -> tuple:
    return (crop.ranges or (), crop.limits)


def _lex(bad: float, worst: float, total: float) -> tuple[float, float, float]:
    return bad, round(worst, 9), round(total, 9)


def group_crops(  # noqa: C901, PLR0912, PLR0913, PLR0915
    crops: Iterable[CompromiseCrop],
    tanks: int,
    strong_percent: float = STRONG_COMPROMISE_PERCENT,
    not_tolerated_percent: float = NOT_TOLERATED_PERCENT,
    *,
    ph_strong: float = PH_STRONG_UNITS,
    ph_not_tolerated: float = PH_NOT_TOLERATED_UNITS,
) -> Grouping:
    """Partition the crops onto at most ``tanks`` groups (see the module docstring); never raises."""
    members = list(crops)
    unknown = tuple(c.key for c in members if not c.known)
    known = [c for c in members if c.known]
    notes: list[Note] = [note("nutrient_compromise.grouping_objective")]
    if tanks < 1:
        return Grouping(
            "none", tanks, 0, (), unknown, 0.0, 0.0, STATUS_UNKNOWN, False, (note("nutrient_compromise.no_tanks"),), 0.0, ph_strong, ph_not_tolerated
        )  # fmt: skip
    if not known:
        return Grouping(
            "none", tanks, 0, (), unknown, 0.0, 0.0, STATUS_UNKNOWN, False, (*notes, note("nutrient_compromise.no_known_crops")), 0.0,
            ph_strong, ph_not_tolerated,
        )  # fmt: skip
    classes: dict[tuple, list[CompromiseCrop]] = {}
    for crop in sorted(known, key=lambda c: (c.key)):
        classes.setdefault(_signature(crop), []).append(crop)
    class_list = sorted(classes.values(), key=lambda cs: (_signature(cs[0]), cs[0].key))
    reps = [
        CompromiseCrop(cs[0].key, cs[0].crop_id, cs[0].ranges, sum(c.count for c in cs), cs[0].limits) for cs in class_list
    ]  # one representative per class, weighted by its plantings
    n = len(reps)
    cache: dict[tuple[int, ...], tuple[float, float, float]] = {}

    def stats(idx: tuple[int, ...]) -> tuple[float, float, float]:
        """(plantings of crops that are not tolerated, largest deviation, weighted sum) of a group of classes; the deviations as a
        share of their strong limit (stage Q: percent and pH on one scale)."""
        if idx not in cache:
            result = compromise([reps[i] for i in idx], strong_percent, not_tolerated_percent, ph_strong=ph_strong, ph_not_tolerated=ph_not_tolerated)
            cache[idx] = (result.not_tolerated_weight, result.severity, result.weighted_severity)
        return cache[idx]

    if tanks >= n:
        method = "singletons"
        parts: list[tuple[int, ...]] = [(i,) for i in range(n)]
    elif n <= EXACT_MAX_CLASSES:
        method = "exact"
        parts = _exact(n, tanks, stats)
    else:
        method = "greedy"
        parts = _greedy(n, tanks, stats)
    groups: list[GroupResult] = []
    for part in parts:
        keys = tuple(c.key for i in part for c in class_list[i])
        result = compromise(
            [c for i in part for c in class_list[i]], strong_percent, not_tolerated_percent, ph_strong=ph_strong, ph_not_tolerated=ph_not_tolerated
        )  # fmt: skip
        groups.append(GroupResult(keys, result))
    worst = max((g.compromise.worst_percent for g in groups), default=0.0)
    worst_ph = max((g.compromise.worst_ph for g in groups), default=0.0)
    total = sum(g.compromise.weighted_sum for g in groups)
    rank = {STATUS_OK: 0, STATUS_COMPROMISE: 1, STATUS_STRONG: 2, STATUS_NOT_TOLERATED: 3}
    status = max((g.compromise.status for g in groups if g.compromise.status in rank), key=rank.__getitem__, default=STATUS_OK)
    if method == "exact":
        notes.append(note("nutrient_compromise.grouping_exact", classes=n, tanks=tanks))
    elif method == "greedy":
        notes.append(note("nutrient_compromise.grouping_greedy", classes=n, tanks=tanks))
    else:
        notes.append(note("nutrient_compromise.grouping_singletons", classes=n, tanks=tanks))
    if method == "greedy":
        notes.append(note("nutrient_compromise.greedy_not_optimal"))
    if status in (STATUS_STRONG, STATUS_NOT_TOLERATED):
        notes.append(note("nutrient_compromise.not_enough_tanks", tanks=tanks, percent=worst, limit=strong_percent))
        if worst_ph > _EPS:
            notes.append(note("nutrient_compromise.ph_deviation", ph=worst_ph, strong=ph_strong, not_tolerated=ph_not_tolerated))
    for index, group in enumerate(groups):
        notes.extend(intolerance_notes(group.compromise.intolerances, f"#{index + 1}"))
    notes.extend(note("nutrient_compromise.unknown_crop", crop_id=c.crop_id) for c in members if not c.known)
    return Grouping(
        method, tanks, n, tuple(groups), unknown, worst, total, status, status in (STATUS_STRONG, STATUS_NOT_TOLERATED), tuple(notes),
        worst_ph, ph_strong, ph_not_tolerated,
    )  # fmt: skip


def _exact(n: int, k: int, stats) -> list[tuple[int, ...]]:  # noqa: ANN001
    """The best partition of ``n`` classes into at most ``k`` groups: fewest plantings that do not tolerate the solution, then the
    smallest largest deviation, then the smallest sum. Any not tolerated crop is worse than any number of strong compromises.

    The count of not tolerated crops is not monotone when a crop joins a group (the value moves), so only the largest deviation is
    used for pruning, and only when it cannot matter: never before a partition without a not tolerated crop is known.
    """
    best: dict[str, object] = {"score": (math.inf, math.inf, math.inf), "parts": None}
    assign: list[list[int]] = []

    def recurse(i: int) -> None:
        if i == n:
            rows = [stats(tuple(g)) for g in assign]
            score = _lex(sum(r[0] for r in rows), max(r[1] for r in rows), sum(r[2] for r in rows))
            if score < best["score"]:  # type: ignore[operator]
                best["score"], best["parts"] = score, [tuple(g) for g in assign]
            return
        for g in range(min(len(assign) + 1, k)):
            new = g == len(assign)
            if new:
                assign.append([i])
            else:
                assign[g].append(i)
            recurse(i + 1)
            if new:
                assign.pop()
            else:
                assign[g].pop()

    recurse(0)
    return best["parts"]  # type: ignore[return-value]


def _greedy(n: int, k: int, stats) -> list[tuple[int, ...]]:  # noqa: ANN001
    """Agglomerative clustering: merge the pair of groups whose merge costs least (not tolerated, largest deviation, sum) until ``k`` remain."""
    parts: list[tuple[int, ...]] = [(i,) for i in range(n)]
    while len(parts) > k:
        best: tuple[tuple[float, float, float], int, int] | None = None
        for a in range(len(parts)):
            for b in range(a + 1, len(parts)):
                merged = tuple(sorted(parts[a] + parts[b]))
                others = [stats(p) for j, p in enumerate(parts) if j not in (a, b)]
                m = stats(merged)
                score = _lex(m[0] + sum(o[0] for o in others), max([m[1], *(o[1] for o in others)]), m[2] + sum(o[2] for o in others))
                if best is None or score < best[0]:
                    best = (score, a, b)
        assert best is not None  # noqa: S101  (len(parts) > k >= 1 means at least two groups)
        _, a, b = best
        merged = tuple(sorted(parts[a] + parts[b]))
        parts = [p for j, p in enumerate(parts) if j not in (a, b)] + [merged]
    return sorted(parts)

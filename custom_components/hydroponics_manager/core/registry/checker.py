"""Registry checker: the automatic check rules of spec section 4 (stage RC). Pure: stdlib only, no HA.

``RegistryChecker.check`` checks source values and returns a ``CheckReport``: per value the computed marks, keyed notes and
computed intervals (``ValueFinding``), the confirmations with their independent origins (``Confirmation``) and the findings
(``CheckIssue``: severity, keyed note, path into the document). ``check_registry_data`` runs the checker on a whole register
release (source values, registry values, crop phases). The service ``check_registry`` shows the result in the panel library.
The module is pure, so the same code can run in the register repository (pull requests, before releases).

Checking is not approval: ``VALID`` only means "the check ran". A computationally consistent value is never released for
control by this module (spec data rule 9); that is the local control approval (``core/approval.py``).
Marks are the independent ``ValidationMark`` values.

Rules (spec lines 413-421):

1. DLI = PPFD x hours x ``DLI_FACTOR`` (0.0036), valid only for constant PPFD. Checked only inside a
   *parameter group*, i.e. values whose ``parameter_group`` (same ``group_id``) the source states as one
   programme. The interval is [ppfd_min x hours_min, ppfd_max x hours_max] x 0.0036. No programme is ever
   constructed from the limits of independently published ranges.
   - group present, stated DLI range not fully inside the computed interval: note
     ``NOTE_COMBINATIONS_RESTRICTED`` (shows impossible combinations, not wrong single values);
   - group present, no overlap: mark ``CONTRADICTORY``;
   - group present, stated DLI fully inside: mark ``COMPUTATIONALLY_CONSISTENT``;
   - no group, group lighting not ``CONSTANT``, or assignment unclear: ``NOT_CONCLUSIVELY_CHECKABLE``.
   The note is attached to every value of the group; the computed interval is reported on the DLI value.
2. Duration sum: phase durations against the total growth time only for explicitly sequential phases
   with the same time reference (sowing, germination, transplanting; see ``ParameterGroupContext``).
   Parallel, recurring or open phases and unclear time reference: not conclusively checkable. A duration value (unit
   ``d``) whose time reference is not stated is ``NOT_CONCLUSIVELY_CHECKABLE`` and not compared with others.
3. Value ranges: minimum <= maximum (``NOTE_RANGE_INVERTED``), unit known (``NOTE_UNIT_UNKNOWN``), the value inside the
   physical domain (pH 0..14, EC >= 0, DLI and PPFD >= 0, photoperiod 0..24 h, durations > 0). The "plausible" limits of pH
   and EC are a configurable rule set (``PLAUSIBLE_RANGES``): no sourced rule of thumb exists, so the shipped limits are
   ``None``, the rule is inactive and the report says "not checked" (``CheckReport.not_checked``).
4. Source comparison: compare the context first (variety, phase, growing method, medium, EC/pH basis,
   time reference). Differing values with differing or unknown context: both values get ``DEVIATING``
   (never an error). ``CONTRADICTORY`` only when the context is comparable *and* the statements are
   incompatible (for example disjoint ranges). Overlapping ranges are neither equal nor contradictory.
5. Independence: a confirmation counts only for different origin sources. The origin of a source is its
   ``origin_source_id`` (followed to the end of the chain), else the source itself.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

from ..model.common import ValidationMark
from ..model.crops import (
    NUTRIENT_QUANTITIES,
    LightingMode,
    PhaseArrangement,
    PhaseKind,
    Quantity,
    RegistryValue,
    Source,
    SourceValue,
    TimeReference,
)
from ..status import Result
from ..texts import Note, note

if TYPE_CHECKING:
    from .loader import RegistryData

__all__ = [
    "DLI_FACTOR",
    "NOTE_COMBINATIONS_RESTRICTED",
    "NOTE_RANGE_INVERTED",
    "NOTE_UNIT_UNKNOWN",
    "PHYSICAL_DOMAIN",
    "PLAUSIBLE_RANGES",
    "CheckIssue",
    "CheckReport",
    "Confirmation",
    "ParameterGroupContext",
    "RegistryChecker",
    "Severity",
    "ValueFinding",
    "check_registry_data",
    "check_source_values",
    "domain_problems",
    "contradictory_value_ids",
]

#: mol/m2/d per (umol/m2/s x h): 3600 s / 1e6.
DLI_FACTOR = 0.0036

NOTE_COMBINATIONS_RESTRICTED = note("misc.combinations_restricted")
NOTE_RANGE_INVERTED = note("misc.range_min_greater_than_max")
NOTE_UNIT_UNKNOWN = note("misc.unit_unknown")

#: Plausible (minimum, maximum) per quantity in the internal unit. Rule-of-thumb data of the checker, configurable
#: (``RegistryChecker(plausible_ranges=...)``). The shipped values are deliberately ``None`` (rule inactive, reported as "not
#: checked"): there is no sourced rule of thumb in the repository, and nothing is invented here.
PLAUSIBLE_RANGES: dict[Quantity, tuple[float | None, float | None]] = {
    Quantity.PH: (None, None),
    Quantity.EC: (None, None),
}

#: Physical domain per quantity (minimum, maximum; None = unbounded). pH 0..14 is the definition of the scale, a day has 24 h;
#: the rest are non-negative physical quantities. This is physics, not a plausibility judgement.
PHYSICAL_DOMAIN: dict[Quantity, tuple[float | None, float | None]] = {
    Quantity.PH: (0.0, 14.0),
    Quantity.EC: (0.0, None),
    Quantity.DLI: (0.0, None),
    Quantity.PPFD: (0.0, None),
    Quantity.PHOTOPERIOD: (0.0, 24.0),
    Quantity.DARK_PERIOD: (0.0, 24.0),
    Quantity.EC_THRESHOLD: (0.0, None),
    Quantity.EC_DAMAGE: (0.0, None),
    Quantity.PH_TOLERANCE_MIN: (0.0, 14.0),
    Quantity.PH_TOLERANCE_MAX: (0.0, 14.0),
    Quantity.EC_SLOPE: (0.0, 100.0),  # a yield loss in percent per mS/cm
    Quantity.NH4_SHARE_MAX: (0.0, 100.0),  # a share of the total nitrogen
}

#: Quantities whose value is a duration that must be greater than 0.
_POSITIVE_DURATIONS = frozenset({
    Quantity.TOTAL_GROWTH_DAYS, Quantity.PROPAGATION_DURATION, Quantity.HARVEST_DURATION, Quantity.GERMINATION_DAYS,
    Quantity.TRANSPLANT_TO_HARVEST, Quantity.REGROWTH_INTERVAL, Quantity.SUCCESSION_INTERVAL, Quantity.CARE_INTERVAL,
})  # fmt: skip

#: Duration quantities that count from an event, and the event their definition names (used by ``check_registry_data``).
_IMPLICIT_TIME_REFERENCE: dict[Quantity, TimeReference] = {
    Quantity.TOTAL_GROWTH_DAYS: TimeReference.SOWING,
    Quantity.HARVEST_BEGIN_DAY: TimeReference.SOWING,
    Quantity.PROPAGATION_DURATION: TimeReference.SOWING,
    Quantity.GERMINATION_DAYS: TimeReference.SOWING,
    Quantity.TRANSPLANT_TO_HARVEST: TimeReference.TRANSPLANTING,
}

#: Quantities of a value in days that need a stated time reference (``OTHER`` covers a duration without a named quantity).
_REFERENCED_DURATIONS = frozenset({Quantity.OTHER, *_IMPLICIT_TIME_REFERENCE})

_LIGHT_QUANTITIES = (Quantity.PPFD, Quantity.PHOTOPERIOD, Quantity.DLI)
_EPS = 1e-9


class Severity(StrEnum):
    """How serious a finding is: an error blocks release, a warning needs a look, an info is a remark."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True, slots=True)
class ParameterGroupContext:
    """Context the values alone do not carry.

    ``sources``: all sources by id (for origin and independence). ``time_references``: the time
    reference of a duration value, by source value id (missing = unclear).
    Group membership itself is stated on the value (``SourceValue.parameter_group``).
    """

    sources: Mapping[str, Source] = field(default_factory=dict)
    time_references: Mapping[str, TimeReference] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ValueFinding:
    """Result for one source value: marks, notes (keys, translated in the UI) and computed intervals."""

    value_id: str
    marks: frozenset[ValidationMark] = frozenset()
    notes: tuple[str, ...] = ()
    computed: Mapping[str, tuple[float, float]] = field(default_factory=dict)  # e.g. {"dli": (min, max)}


@dataclass(frozen=True, slots=True)
class Confirmation:
    """Values of one crop/phase/quantity that confirm each other, and how many origins stand behind them."""

    crop_id: str
    quantity: Quantity
    source_value_ids: tuple[str, ...]
    origin_source_ids: tuple[str, ...]
    independent_count: int


@dataclass(frozen=True, slots=True)
class CheckIssue:
    """One finding of a check: severity, a keyed note and the path into the document (``source_values/<id>``)."""

    severity: Severity
    note: Note
    path: str
    value_id: str | None = None

    def as_dict(self) -> dict[str, object]:
        """The wire form (the note carries its key and parameters for the panel)."""
        return {"severity": self.severity.value, "path": self.path, "value_id": self.value_id, "note": self.note.as_dict()}


@dataclass(frozen=True, slots=True)
class CheckReport:
    """Complete check result. Carries no approval of any kind."""

    findings: tuple[ValueFinding, ...] = ()
    confirmations: tuple[Confirmation, ...] = ()
    issues: tuple[CheckIssue, ...] = ()
    #: Rules that could not run because their data is not set (for example the plausible pH/EC limits).
    not_checked: tuple[Note, ...] = ()

    def finding(self, value_id: str) -> ValueFinding | None:
        """Return the finding of one value, if any."""
        return next((f for f in self.findings if f.value_id == value_id), None)

    def count(self, severity: Severity) -> int:
        """The number of issues of one severity."""
        return sum(1 for i in self.issues if i.severity is severity)


def _origin(source_id: str | None, sources: Mapping[str, Source], fallback: str) -> str:
    """The end of the origin chain of a source (a cycle ends at its smallest member); a value without a source is its own origin."""
    if source_id is None:
        return f"value:{fallback}"
    path: list[str] = []
    current = source_id
    while current not in path:
        path.append(current)
        source = sources.get(current)
        parent = source.origin_source_id if source is not None else None
        if not parent:
            return current
        current = parent
    return min(path[path.index(current) :])  # a cycle: its smallest member stands for it, the same from every entry point


def _same(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is b
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=_EPS)


def _has_range(v: SourceValue) -> bool:
    if v.minimum is None and v.maximum is None:
        return False
    return not (v.minimum is not None and v.maximum is not None and v.minimum > v.maximum)


def _disjoint(a: SourceValue, b: SourceValue) -> bool:
    """Whether two ranges (a missing bound is open) have no point in common."""
    if a.maximum is not None and b.minimum is not None and a.maximum < b.minimum - _EPS:
        return True
    return b.maximum is not None and a.minimum is not None and b.maximum < a.minimum - _EPS


def _needs_reference(v: SourceValue) -> bool:
    return v.unit == "d" and v.quantity in _REFERENCED_DURATIONS


def _group_id(v: SourceValue) -> str | None:
    return v.parameter_group.group_id if v.parameter_group is not None and v.parameter_group.group_id else None


class _Acc:
    """Collects marks, notes and computed intervals per value id."""

    def __init__(self, ids_: Iterable[str]) -> None:
        ids = list(ids_)
        self.marks: dict[str, set[ValidationMark]] = {i: set() for i in ids}
        self.notes: dict[str, list[Note]] = {i: [] for i in ids}
        self.computed: dict[str, dict[str, tuple[float, float]]] = {i: {} for i in ids}

    def mark(self, value_id: str, mark: ValidationMark) -> None:
        self.marks[value_id].add(mark)

    def add_note(self, value_id: str, item: Note) -> None:
        if all(item.key != n.key for n in self.notes[value_id]):
            self.notes[value_id].append(item)


class RegistryChecker:
    """Automatic checks of source values (rules in the module docstring)."""

    def __init__(self, plausible_ranges: Mapping[Quantity, tuple[float | None, float | None]] | None = None) -> None:
        """``plausible_ranges``: the configurable pH/EC rule set; omitted, the shipped ``PLAUSIBLE_RANGES`` (all unset)."""
        self.plausible_ranges = dict(PLAUSIBLE_RANGES if plausible_ranges is None else plausible_ranges)

    # --- public -------------------------------------------------------------------------------------

    def check(
        self,
        source_values: Iterable[SourceValue],
        parameter_group_context: ParameterGroupContext | None = None,
    ) -> Result[CheckReport]:
        """Check ``source_values`` against the rules in the module docstring.

        ``parameter_group_context`` is None when nothing beyond the values is known; then nothing
        that needs a group, source or time reference can be concluded ("not conclusively checkable").
        Returns ``Result.valid(CheckReport)``: the check ran; the report is no approval.
        """
        values = list(source_values)
        context = parameter_group_context or ParameterGroupContext()
        acc = _Acc(v.id for v in values)
        issues: list[CheckIssue] = []
        self._ranges(values, acc, issues)
        excluded = self._durations(values, context, acc)
        self._light_programmes(values, acc, issues)
        confirmations = self._compare(values, context, acc, excluded, issues)
        findings = tuple(
            ValueFinding(v.id, frozenset(acc.marks[v.id]), tuple(acc.notes[v.id]), dict(acc.computed[v.id])) for v in values
        )
        issues.extend(self._issues_of(findings))
        issues.extend(self._confirmation_issues(confirmations))
        not_checked = self._not_checked()
        return Result.valid(CheckReport(findings, tuple(confirmations), tuple(issues), not_checked))

    # --- rule 3: ranges, units, domain, plausible limits ---------------------------------------------

    def _not_checked(self) -> tuple[Note, ...]:
        unset = [q.value for q in (Quantity.PH, Quantity.EC) if self.plausible_ranges.get(q, (None, None)) == (None, None)]
        return (note("registry.plausible_limits_not_set", quantities=", ".join(unset)),) if unset else ()

    def _ranges(self, values: Sequence[SourceValue], acc: _Acc, issues: list[CheckIssue]) -> None:
        for v in values:
            if v.minimum is not None and v.maximum is not None and v.minimum > v.maximum:
                acc.add_note(v.id, NOTE_RANGE_INVERTED)
            if not v.unit:
                acc.add_note(v.id, NOTE_UNIT_UNKNOWN)
            for item in domain_problems(v.quantity, v.minimum, v.maximum, v.unit):
                acc.add_note(v.id, item)
            limit = self.plausible_ranges.get(v.quantity)
            if limit is not None and limit != (None, None) and _outside(v.minimum, v.maximum, limit):
                acc.add_note(v.id, note(
                    "registry.outside_plausible_range", quantity=v.quantity.value, minimum=v.minimum, maximum=v.maximum,
                    unit=v.unit, limit_minimum=limit[0], limit_maximum=limit[1],
                ))  # fmt: skip

    # --- rule 2 (value part): durations need a stated time reference --------------------------------

    def _durations(self, values: Sequence[SourceValue], context: ParameterGroupContext, acc: _Acc) -> set[str]:
        excluded: set[str] = set()
        for v in values:
            if _needs_reference(v) and v.id not in context.time_references:
                acc.mark(v.id, ValidationMark.NOT_CONCLUSIVELY_CHECKABLE)
                excluded.add(v.id)
        return excluded

    # --- rule 1: DLI = PPFD x hours inside a stated parameter group ---------------------------------

    def _light_programmes(self, values: Sequence[SourceValue], acc: _Acc, issues: list[CheckIssue]) -> None:
        groups: dict[str, list[SourceValue]] = {}
        for v in values:
            if v.quantity not in _LIGHT_QUANTITIES:
                continue
            gid = _group_id(v)
            if gid is None:
                acc.mark(v.id, ValidationMark.NOT_CONCLUSIVELY_CHECKABLE)
            else:
                groups.setdefault(gid, []).append(v)
        for gid, members in groups.items():
            self._one_programme(gid, members, acc, issues)

    def _one_programme(self, gid: str, members: list[SourceValue], acc: _Acc, issues: list[CheckIssue]) -> None:
        if len({(m.crop_id, m.source_id) for m in members}) > 1:
            issues.append(CheckIssue(Severity.WARNING, note("registry.group_spans_sources", group_id=gid), f"source_values/{members[0].id}"))
        lighting = members[0].parameter_group.lighting if members[0].parameter_group else None
        by_quantity = {q: [m for m in members if m.quantity is q] for q in _LIGHT_QUANTITIES}
        single = {q: ms[0] for q, ms in by_quantity.items() if len(ms) == 1}
        complete = len(single) == len(_LIGHT_QUANTITIES) and all(
            s.minimum is not None and s.maximum is not None and s.minimum <= s.maximum for s in single.values()
        )
        if lighting is not LightingMode.CONSTANT or not complete:
            for m in members:
                acc.mark(m.id, ValidationMark.NOT_CONCLUSIVELY_CHECKABLE)
            return
        ppfd, hours, dli = single[Quantity.PPFD], single[Quantity.PHOTOPERIOD], single[Quantity.DLI]
        low = ppfd.minimum * hours.minimum * DLI_FACTOR  # type: ignore[operator]
        high = ppfd.maximum * hours.maximum * DLI_FACTOR  # type: ignore[operator]
        acc.computed[dli.id]["dli"] = (low, high)
        assert dli.minimum is not None and dli.maximum is not None  # noqa: S101 - checked in ``complete``
        if dli.minimum > high + _EPS or dli.maximum < low - _EPS:
            for m in members:
                acc.mark(m.id, ValidationMark.CONTRADICTORY)
        elif dli.minimum >= low - _EPS and dli.maximum <= high + _EPS:
            for m in members:
                acc.mark(m.id, ValidationMark.COMPUTATIONALLY_CONSISTENT)
        else:
            for m in members:
                acc.add_note(m.id, NOTE_COMBINATIONS_RESTRICTED)

    # --- rules 4 and 5: comparison and independence --------------------------------------------------

    def _context_key(self, v: SourceValue, context: ParameterGroupContext) -> tuple[object, ...]:
        recipe = _group_id(v) if v.quantity in NUTRIENT_QUANTITIES else None
        return (
            v.variety, v.phase_id, v.growing_method, v.medium, v.basis, context.time_references.get(v.id),
            v.stage, v.system, v.care_rule, recipe,
        )  # fmt: skip

    @staticmethod
    def _comparable(a: SourceValue, b: SourceValue, key_a: tuple[object, ...], key_b: tuple[object, ...]) -> bool:
        """The context is stated on both sides and equal (the method and the medium must be named)."""
        if key_a != key_b or not (a.growing_method and a.medium):
            return False
        return not (a.quantity in (Quantity.PH, Quantity.EC) and a.basis is None)

    def _compare(
        self,
        values: Sequence[SourceValue],
        context: ParameterGroupContext,
        acc: _Acc,
        excluded: set[str],
        issues: list[CheckIssue],
    ) -> list[Confirmation]:
        buckets: dict[tuple[str, Quantity, str], list[SourceValue]] = {}
        for v in values:
            if v.id in excluded or v.context or not _has_range(v):
                continue
            buckets.setdefault((v.crop_id, v.quantity, v.unit), []).append(v)
        confirmations: list[Confirmation] = []
        for (crop_id, quantity, _unit), members in buckets.items():
            if len(members) < 2:
                continue
            keys = {m.id: self._context_key(m, context) for m in members}
            for i, a in enumerate(members):
                for b in members[i + 1 :]:
                    if _same(a.minimum, b.minimum) and _same(a.maximum, b.maximum):
                        continue
                    if self._comparable(a, b, keys[a.id], keys[b.id]) and _disjoint(a, b):
                        acc.mark(a.id, ValidationMark.CONTRADICTORY)
                        acc.mark(b.id, ValidationMark.CONTRADICTORY)
                    else:
                        acc.mark(a.id, ValidationMark.DEVIATING)
                        acc.mark(b.id, ValidationMark.DEVIATING)
            by_value: dict[tuple[object, ...], list[SourceValue]] = {}
            for m in members:
                by_value.setdefault((m.minimum, m.maximum, keys[m.id]), []).append(m)
            for same in by_value.values():
                if len(same) < 2:
                    continue
                origins = tuple(dict.fromkeys(_origin(m.source_id, context.sources, m.id) for m in same))
                confirmations.append(Confirmation(crop_id, quantity, tuple(m.id for m in same), origins, len(origins)))
        return confirmations

    # --- findings -------------------------------------------------------------------------------------

    @staticmethod
    def _issues_of(findings: Sequence[ValueFinding]) -> list[CheckIssue]:
        issues: list[CheckIssue] = []
        for f in findings:
            path = f"source_values/{f.value_id}"
            for item in f.notes:
                issues.append(CheckIssue(_note_severity(item), item, path, f.value_id))  # type: ignore[arg-type]
            if ValidationMark.CONTRADICTORY in f.marks:
                issues.append(CheckIssue(Severity.ERROR, note("registry.value_contradictory"), path, f.value_id))
            if ValidationMark.DEVIATING in f.marks:
                issues.append(CheckIssue(Severity.INFO, note("registry.value_deviating"), path, f.value_id))
            if ValidationMark.NOT_CONCLUSIVELY_CHECKABLE in f.marks:
                issues.append(CheckIssue(Severity.INFO, note("registry.value_not_checkable"), path, f.value_id))
            interval = f.computed.get("dli")
            if interval is not None and any(n.key == NOTE_COMBINATIONS_RESTRICTED.key for n in f.notes):  # type: ignore[attr-defined]
                issues.append(CheckIssue(
                    Severity.WARNING,
                    note("registry.value_combinations_restricted", computed_minimum=round(interval[0], 3), computed_maximum=round(interval[1], 3)),
                    path, f.value_id,
                ))  # fmt: skip
        return issues

    @staticmethod
    def _confirmation_issues(confirmations: Sequence[Confirmation]) -> list[CheckIssue]:
        issues = []
        for c in confirmations:
            path = f"source_values/{c.source_value_ids[0]}"
            if c.independent_count < len(c.source_value_ids):
                issues.append(CheckIssue(
                    Severity.WARNING, note("registry.shared_origin", count=len(c.source_value_ids), independent=c.independent_count), path,
                ))  # fmt: skip
            else:
                issues.append(CheckIssue(
                    Severity.INFO, note("registry.confirmed_independently", count=len(c.source_value_ids), independent=c.independent_count), path,
                ))  # fmt: skip
        return issues


def _outside(minimum: float | None, maximum: float | None, limit: tuple[float | None, float | None]) -> bool:
    low, high = limit
    if low is not None and ((minimum is not None and minimum < low) or (maximum is not None and maximum < low)):
        return True
    return high is not None and ((maximum is not None and maximum > high) or (minimum is not None and minimum > high))


def domain_problems(quantity: Quantity, minimum: float | None, maximum: float | None, unit: str) -> list[Note]:
    notes: list[Note] = []
    domain = PHYSICAL_DOMAIN.get(quantity)
    if domain is not None and _outside(minimum, maximum, domain):
        low, high = domain
        text = f"{'-inf' if low is None else low}..{'inf' if high is None else high}"
        notes.append(note(
            "registry.value_outside_domain", quantity=quantity.value, minimum=minimum, maximum=maximum, unit=unit, domain=text,
        ))  # fmt: skip
    if quantity in _POSITIVE_DURATIONS and minimum is not None and minimum <= 0:
        notes.append(note("registry.duration_not_positive", minimum=minimum, unit=unit))
    return notes


def _note_severity(item: Note) -> Severity:
    if item.key in (NOTE_COMBINATIONS_RESTRICTED.key, "registry.outside_plausible_range"):
        return Severity.WARNING
    return Severity.ERROR  # inverted range, unit missing, outside the physical domain, duration not positive


# --- whole register release ------------------------------------------------------------------------


def contradictory_value_ids(report: CheckReport) -> frozenset[str]:
    """The ids of the source values the check found contradictory."""
    return frozenset(f.value_id for f in report.findings if ValidationMark.CONTRADICTORY in f.marks)


def _phase_issues(data: RegistryData) -> list[CheckIssue]:
    """Rule 2 for crops: sequential phases with one time reference against the total growth time."""
    issues: list[CheckIssue] = []
    holders = [(f"crops/{c.id}", c.phases, c.total_growth_days) for c in data.crops]
    holders += [(f"varieties/{v.id}", v.phases, next((c.total_growth_days for c in data.crops if c.id == v.crop_id), None)) for v in data.varieties]
    for path, phases, total in holders:
        if not phases:
            continue
        reason: str | None = None
        if any(p.duration_days is None for p in phases):
            reason = "registry.phase_reason_open"
        elif any(p.arrangement is not PhaseArrangement.SEQUENTIAL or p.kind is not PhaseKind.SINGLE for p in phases):
            reason = "registry.phase_reason_arrangement"
        elif len({p.time_reference for p in phases}) > 1:
            reason = "registry.phase_reason_reference"
        elif phases[0].time_reference is not TimeReference.SOWING:
            reason = "registry.phase_reason_not_sowing"
        elif total is None:
            reason = "registry.phase_reason_no_total"
        if reason is not None:
            issues.append(CheckIssue(Severity.INFO, note("registry.phase_sum_not_checkable", reason=note(reason)), f"{path}/phases"))
            continue
        total_days = sum(p.duration_days for p in phases if p.duration_days is not None)
        if total is not None and total_days > total + _EPS:
            issues.append(CheckIssue(
                Severity.ERROR, note("registry.phase_durations_exceed_total", sum=round(total_days, 3), total=total), f"{path}/phases",
            ))  # fmt: skip
    return issues


def _registry_value_issues(registry_values: Sequence[RegistryValue], bad: frozenset[str]) -> list[CheckIssue]:
    issues: list[CheckIssue] = []
    for rv in registry_values:
        path = f"registry_values/{rv.id}"
        if rv.minimum is not None and rv.maximum is not None and rv.minimum > rv.maximum:
            issues.append(CheckIssue(Severity.ERROR, NOTE_RANGE_INVERTED, path, rv.id))
        if not rv.unit:
            issues.append(CheckIssue(Severity.ERROR, NOTE_UNIT_UNKNOWN, path, rv.id))
        for item in domain_problems(rv.quantity, rv.minimum, rv.maximum, rv.unit):
            issues.append(CheckIssue(Severity.ERROR, item, path, rv.id))
        issues.extend(
            CheckIssue(Severity.ERROR, note("registry.registry_value_unreliable_source", source_value_id=sid), path, rv.id)
            for sid in rv.source_value_ids
            if sid in bad
        )
    return issues


def check_source_values(
    source_values: Sequence[SourceValue], sources: Iterable[Source], checker: RegistryChecker | None = None
) -> Result[CheckReport]:
    """Check source values in the context of their sources (origin chains) and the implicit time reference of each duration.

    The time reference of a duration is the one its quantity names (``total_growth_days`` counts from sowing, and so on).
    """
    references = {
        v.id: _IMPLICIT_TIME_REFERENCE[v.quantity] for v in source_values if v.unit == "d" and v.quantity in _IMPLICIT_TIME_REFERENCE
    }
    context = ParameterGroupContext(sources={s.id: s for s in sources}, time_references=references)
    return (checker or RegistryChecker()).check(source_values, context)


def check_registry_data(data: RegistryData, checker: RegistryChecker | None = None) -> Result[CheckReport]:
    """Run the checker on a whole register release.

    The source values are checked in the context of their sources (origin chains) and the time reference of each duration:
    the one its quantity names (``total_growth_days`` counts from sowing ...). Added: the phase durations of crops and
    varieties against the total growth time, and the registry values (range, unit, domain, contradictory source values).
    """
    result = check_source_values(data.source_values, data.sources, checker)
    report = result.value
    assert report is not None  # noqa: S101 - the checker always returns a report
    extra = _phase_issues(data) + _registry_value_issues(data.registry_values, contradictory_value_ids(report))
    order = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}
    issues = tuple(sorted([*report.issues, *extra], key=lambda i: order[i.severity]))
    return Result.valid(CheckReport(report.findings, report.confirmations, issues, report.not_checked))

"""Season mode recommendation logic (module C): conditions, hysteresis, priorities. Pure, no Home Assistant imports.

The module gathers the signal data (forecast, sensor, crops); this file only evaluates configurable conditions on it.
Nothing here is automatic: the outcome is a recommendation with the evaluated conditions, their thresholds and their
provenance (``developer default`` or ``user``). A condition whose input is missing is undecided (``passed is None``).
"""

from __future__ import annotations

import operator
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .model.greenhouse import SeasonCondition, SeasonMode
from .season_defaults import DEFAULT_MIN_DWELL_DAYS, DEVELOPER_DEFAULT, USER, default_rules
from .texts import note

__all__ = [
    "ConditionEvaluation",
    "Decision",
    "EffectiveRules",
    "SignalData",
    "decide",
    "effective_rules",
    "evaluate_condition",
]

_COMPARATORS: dict[str, Callable[[float, float], bool]] = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}
_AGGREGATES = ("min", "max", "mean", "days_matching")


@dataclass(frozen=True, slots=True)
class SignalData:
    """Daily values of one signal for a window, or the reason why they are missing.

    ``scalar`` signals (one value for the whole window) are always complete. Otherwise ``values`` should hold
    ``window_days`` entries; ``min_values`` is the least number of days accepted for an aggregate (default: all).
    """

    values: tuple[float, ...] = ()
    scalar: bool = False
    min_values: int | None = None
    missing: str | None = None  # name of the missing input; set when ``values`` cannot be given at all
    note: str = ""


@dataclass(frozen=True, slots=True)
class ConditionEvaluation:
    """One evaluated condition with its value, threshold and provenance (``passed`` None = undecided)."""

    mode_id: str
    role: str  # "enter" or "exit"
    signal: str
    aggregate: str
    window_days: int
    comparator: str
    threshold: float | None
    min_days: int | None
    value: float | None
    passed: bool | None
    provenance: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class EffectiveRules:
    """Rules of one mode after merging the stored user rules over the developer defaults."""

    mode_id: str
    name: str
    priority: int
    fallback: bool
    enter_conditions: tuple[SeasonCondition, ...]
    enter_combine: str
    enter_provenance: str
    exit_conditions: tuple[SeasonCondition, ...]
    exit_combine: str
    exit_provenance: str
    enter_from_mode_ids: tuple[str, ...]
    min_dwell_days: float
    dwell_provenance: str
    required_margin_k: float | None
    margin_provenance: str


def effective_rules(mode: SeasonMode) -> EffectiveRules:
    """Merge ``mode.rules`` (user) over the developer defaults of the preset; every part keeps its provenance."""
    user, base = mode.rules, default_rules(mode.id)

    def pick(attr: str, empty: object) -> tuple[object, str]:
        if user is not None and getattr(user, attr) not in (None, empty):
            return getattr(user, attr), USER
        if base is not None and getattr(base, attr) not in (None, empty):
            return getattr(base, attr), DEVELOPER_DEFAULT
        return empty, DEVELOPER_DEFAULT

    enter, enter_prov = pick("enter_conditions", ())
    exit_, exit_prov = pick("exit_conditions", ())
    enter_combine, _ = pick("enter_combine", None)
    exit_combine, _ = pick("exit_combine", None)
    priority, _ = pick("priority", None)
    fallback, _ = pick("fallback", None)
    from_ids, _ = pick("enter_from_mode_ids", ())
    dwell, dwell_prov = pick("min_dwell_days", None)
    margin, margin_prov = pick("required_margin_k", None)
    return EffectiveRules(
        mode_id=mode.id,
        name=mode.name,
        priority=int(priority) if priority is not None else 0,  # type: ignore[call-overload]
        fallback=bool(fallback),
        enter_conditions=enter,  # type: ignore[arg-type]
        enter_combine=str(enter_combine or "any"),
        enter_provenance=enter_prov,
        exit_conditions=exit_,  # type: ignore[arg-type]
        exit_combine=str(exit_combine or "all"),
        exit_provenance=exit_prov,
        enter_from_mode_ids=from_ids,  # type: ignore[arg-type]
        min_dwell_days=float(dwell) if dwell is not None else DEFAULT_MIN_DWELL_DAYS,  # type: ignore[arg-type]
        dwell_provenance=dwell_prov if dwell is not None else DEVELOPER_DEFAULT,
        required_margin_k=float(margin) if margin is not None else None,  # type: ignore[arg-type]
        margin_provenance=margin_prov,
    )


def evaluate_condition(
    cond: SeasonCondition,
    data: SignalData,
    *,
    mode_id: str,
    role: str,
    provenance: str,
) -> ConditionEvaluation:
    """Evaluate one condition on the signal data; anything missing or malformed gives ``passed=None`` and a detail."""

    def result(value: float | None, passed: bool | None, detail: str) -> ConditionEvaluation:
        return ConditionEvaluation(
            mode_id,
            role,
            cond.signal,
            cond.aggregate,
            cond.window_days,
            cond.comparator,
            cond.threshold,
            cond.min_days,
            value,
            passed,
            provenance,
            detail,
        )

    compare = _COMPARATORS.get(cond.comparator)
    if compare is None:
        return result(None, None, note("season.unknown_comparator", comparator=cond.comparator))
    if cond.aggregate not in _AGGREGATES:
        return result(None, None, note("season.unknown_aggregate", aggregate=cond.aggregate))
    if cond.threshold is None:
        return result(None, None, note("season.threshold_not_set"))
    if data.missing is not None:
        return result(None, None, note("season.missing_input", missing=data.missing))
    values = data.values if data.scalar else data.values[: cond.window_days]
    if not values:
        return result(None, None, note("season.no_values_in_window"))
    complete = data.scalar or len(values) >= (data.min_values or cond.window_days)
    detail = note("season.days", count=len(values), window_days=cond.window_days)
    if data.note:
        detail = note("season.detail_with_note", detail=detail, extra=data.note)
    if cond.aggregate == "days_matching":
        if cond.min_days is None:
            return result(None, None, note("season.min_days_not_set"))
        count = sum(1 for v in values if compare(v, cond.threshold))
        if count >= cond.min_days:  # more data can only add matching days, so this holds for the full window too
            return result(float(count), True, detail)
        return result(float(count), False if complete else None, detail if complete else note("season.window_incomplete", detail=detail))
    if not complete:
        return result(None, None, note("season.window_incomplete", detail=detail))
    if cond.aggregate == "min":
        value = min(values)
    elif cond.aggregate == "max":
        value = max(values)
    else:
        value = sum(values) / len(values)
    return result(value, compare(value, cond.threshold), detail)


def _combined(evals: Sequence[ConditionEvaluation], how: str) -> bool | None:
    """Combine evaluations with ``any``/``all``; undecided parts only matter when they could change the outcome."""
    if not evals:
        return None
    states = [e.passed for e in evals]
    if how == "all":
        if False in states:
            return False
        return True if all(s is True for s in states) else None
    if True in states:
        return True
    return False if all(s is False for s in states) else None


@dataclass(frozen=True, slots=True)
class Decision:
    """Outcome of ``decide``: the target mode id and everything that led to it."""

    target_id: str | None
    evaluations: tuple[ConditionEvaluation, ...]
    reasons: tuple[str, ...]
    undecided: tuple[str, ...]  # conditions that could have changed the outcome, with their cause
    assumptions: tuple[str, ...]


_VERDICT_TEXTS = {"met": "season.verdict_met", "not met": "season.verdict_not_met", "undecided": "season.verdict_undecided"}


def _describe(e: ConditionEvaluation) -> str:
    verdict = {True: "met", False: "not met", None: "undecided"}[e.passed]
    shown = note("season.n_a") if e.value is None else f"{e.value:g}"
    threshold = note("season.unset") if e.threshold is None else f"{e.threshold:g}"
    need = note("season.needs_days", min_days=e.min_days) if e.aggregate == "days_matching" else ""
    return note(
        "season.condition_line_detail" if e.detail else "season.condition_line",
        mode_id=e.mode_id, role=e.role, signal=e.signal, aggregate=e.aggregate, window_days=e.window_days, shown=shown,
        comparator=e.comparator, threshold=threshold, need=need, verdict=note(_VERDICT_TEXTS[verdict]),
        provenance=e.provenance, detail=e.detail,
    )


def decide(
    current_id: str | None,
    modes: Sequence[EffectiveRules],
    provider: Callable[[SeasonCondition], SignalData],
) -> Decision:
    """Decide the recommended mode from the current mode and the configurable conditions.

    * Escalation: a mode of higher priority than the current one whose enter conditions hold wins (highest first).
    * Otherwise the current mode is left only when its exit conditions hold (different thresholds = hysteresis); then the
      highest lower-priority mode whose enter conditions hold is chosen, else the fallback mode.
    * A mode without exit conditions is left only by escalation. Without a known current mode, the highest-priority
      mode whose enter conditions hold (and that has no ``enter_from`` restriction) wins, else the fallback.
    """
    by_id = {m.mode_id: m for m in modes}
    current = by_id.get(current_id) if current_id else None
    evaluations: list[ConditionEvaluation] = []
    assumptions: list[str] = []
    undecided: list[str] = []
    reasons: list[str] = []

    def run(rules: EffectiveRules, role: str) -> bool | None:
        enter = role == "enter"
        conds = rules.enter_conditions if enter else rules.exit_conditions
        prov = rules.enter_provenance if enter else rules.exit_provenance
        how = rules.enter_combine if enter else rules.exit_combine
        done = [evaluate_condition(c, provider(c), mode_id=rules.mode_id, role=role, provenance=prov) for c in conds]
        evaluations.extend(done)
        state = _combined(done, how)
        label = note("season.verdict_met" if state else "season.verdict_not_met" if state is False else "season.verdict_undecided")
        reasons.append(note("season.reason_line", mode_id=rules.mode_id, role=role, how=how, label=label))
        reasons.extend(_describe(e) for e in done)
        if state is None:
            undecided.extend(
                note("season.undecided_line", mode_id=e.mode_id, role=e.role, signal=e.signal, detail=e.detail)
                for e in done
                if e.passed is None
            )
        return state

    enterable = [
        m
        for m in modes
        if m.mode_id != current_id
        and m.enter_conditions
        and (not m.enter_from_mode_ids or (current is not None and current.mode_id in m.enter_from_mode_ids))
    ]
    if current is None:
        assumptions.append(
            note("season.no_known_active_season_mode")
            if current_id is None
            else note("season.active_season_mode_not_found", current_id=current_id)
        )
    ordered = sorted(enterable, key=lambda m: m.priority, reverse=True)
    fallback = next((m for m in sorted(modes, key=lambda m: m.priority) if m.fallback), None)
    target: EffectiveRules | None = None
    for mode in (m for m in ordered if current is None or m.priority > current.priority):
        if run(mode, "enter") is True:
            target = mode
            break
    if target is None and current is not None:
        target = current
        if current.exit_conditions and run(current, "exit") is True:
            target = fallback if fallback is not None else current
            for mode in (m for m in ordered if m.priority < current.priority):
                if run(mode, "enter") is True:
                    target = mode
                    break
    elif target is None:
        target = fallback
        if target is None:
            assumptions.append(note("season.no_fallback_season_mode_defined"))
    return Decision(
        target.mode_id if target is not None else None,
        tuple(evaluations),
        tuple(reasons),
        tuple(dict.fromkeys(undecided)),
        tuple(assumptions),
    )

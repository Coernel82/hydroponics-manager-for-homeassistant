"""Disease risk from generic sensors (module G, operation ``disease_risk``).

Reads air temperature, air humidity and solution temperature of the last 24 h through the time series source (the
entities come from the sensor assignments; nothing is hardcoded), derives air VPD and the leaf-to-dew-point margin and
evaluates a table of rules (``core/disease_defaults.py``). Thresholds, dwell hours and severities are defaults that
a greenhouse can override (``Greenhouse.disease_thresholds``). The overall level is an estimate by rules of thumb,
not a diagnosis. A rule without its sensor, or without enough data to decide, is reported as unknown and never as
"no risk". Nothing is switched or notified.

A reading is held only for ``max_hold_minutes`` (default 90, changeable); beyond that the value counts as missing and the
result names the sensor and the hours lost. Rules flagged ``night_only`` count only night hours when the caller passes a
``night_hours`` predicate (see ``core/night.py``); without it all hours count.

A rule fires on a continuous run of hits that reaches into the 24 h window; the readings are fetched from further back
by the longest dwell time, so a run that began before the window counts in full. "Not fired" needs proof: enough data
in the window and no possible run, where time without a usable reading could be a hit. Otherwise the rule is unknown
with its cause, also when a night-only rule needs more hours than the night has at the site and date.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass, field
from collections.abc import Callable
from datetime import datetime, timedelta

from ..disease_defaults import DEFAULTS, RULES, SEVERITY_HIGH, SEVERITY_WATCH, RuleSpec
from ..errors import DomainError
from ..model.circuit import Circuit, MeasuredQuantity, SensorAssignment
from ..model.greenhouse import Greenhouse
from ..sensors import find_assignment
from ..status import Result, ResultStatus
from ..night import ASSUMPTION as NIGHT_ASSUMPTION
from ..vpd import dew_point_c, saturation_vapour_pressure_kpa, vpd_kpa
from ..texts import note

WINDOW = timedelta(hours=24)
LABEL = "rule of thumb"
_SEVERITY_NAMES = {SEVERITY_WATCH: "watch", SEVERITY_HIGH: "high"}
_RANK = {"none": 0, "watch": 1, "high": 2}

Step = tuple[datetime, datetime, float]  # [from, to) with the value in force


@dataclass(frozen=True, slots=True)
class RuleFinding:
    """Outcome of one rule at one scope (``fired``, ``not_fired`` or ``unknown``)."""

    rule: str
    scope: str
    state: str
    description: str
    category: str
    severity: str
    value: float | None  # most extreme value in the window (max for "above", min for "below")
    threshold: float
    unit: str
    comparison: str
    hours_required: float
    hours_longest: float  # longest run of hits reaching into the window (it may have begun before the window)
    hours_total: float
    hours_covered: float
    provenance: tuple[tuple[str, str, str, str | None, str], ...]  # (field, kind, evidence, source_url, note)
    missing: str = ""
    night_only_applied: bool = False


@dataclass(frozen=True, slots=True)
class DiseaseRisk:
    """Disease risk of a greenhouse: level ``none`` / ``watch`` / ``high`` over the evaluated rules (rule of thumb)."""

    greenhouse_id: str
    level: str
    findings: tuple[RuleFinding, ...]
    fired: tuple[str, ...]
    unknown: tuple[str, ...]
    snapshot: dict[str, float] = field(default_factory=dict)
    window_start: datetime | None = None
    window_end: datetime | None = None
    basis: str = LABEL
    stale: tuple[str, ...] = ()  # sensors whose readings were older than the maximum hold, with the hours lost

    @property
    def reasons(self) -> tuple[str, ...]:
        """Short texts of the fired rules."""
        return self.fired


# ---------------------------------------------------------------------------------------------------------------------
# Step series helpers


def _steps(points, start: datetime, end: datetime, a: SensorAssignment, hold: timedelta):  # noqa: ANN001, ANN202
    """Turn sample points into held-value steps inside ``[start, end)``.

    A value holds until the next sample but at most ``hold``; the time beyond is a gap. Returns (steps, gap seconds).
    """
    clean = sorted(
        (
            p
            for p in points
            if p.time < end
            and math.isfinite(p.value)
            and (a.valid_min is None or p.value >= a.valid_min)
            and (a.valid_max is None or p.value <= a.valid_max)
        ),
        key=lambda p: p.time,
    )
    steps: list[Step] = []
    gap = 0.0
    for i, p in enumerate(clean):
        t0 = max(p.time, start)
        nxt = min(clean[i + 1].time if i + 1 < len(clean) else end, end)
        t1 = min(nxt, p.time + hold)
        if t1 > t0:
            steps.append((t0, t1, p.value))
        if nxt > max(t1, t0):
            gap += (nxt - max(t1, t0)).total_seconds()
    return steps, gap


def _night_only(steps: list[Step], is_night: Callable[[datetime], bool]) -> list[Step]:
    """Keep the parts of the steps that lie in night hours; the test is made per 5 min slot at its midpoint."""
    slot = 300.0
    cache: dict[int, bool] = {}
    out: list[Step] = []
    for t0, t1, v in steps:
        tz = t0.tzinfo
        k = int(t0.timestamp() // slot)
        while True:
            lo = max(t0, datetime.fromtimestamp(k * slot, tz=tz))
            hi = min(t1, datetime.fromtimestamp((k + 1) * slot, tz=tz))
            if lo >= t1:
                break
            if k not in cache:
                cache[k] = bool(is_night(datetime.fromtimestamp((k + 0.5) * slot, tz=tz)))
            if cache[k] and hi > lo:
                if out and out[-1][1] == lo and out[-1][2] == v:
                    out[-1] = (out[-1][0], hi, v)
                else:
                    out.append((lo, hi, v))
            k += 1
    return out


def _combine(a: list[Step], b: list[Step], fn) -> list[Step]:  # noqa: ANN001
    """Combine two step series where both have a value; ``fn`` may return ``None`` to drop a segment."""
    if not a or not b:
        return []
    cuts = sorted({t for s in (*a, *b) for t in (s[0], s[1])})
    starts_a, starts_b = [s[0] for s in a], [s[0] for s in b]
    out: list[Step] = []
    for x, y in zip(cuts, cuts[1:]):
        ia, ib = bisect_right(starts_a, x) - 1, bisect_right(starts_b, x) - 1
        if ia < 0 or ib < 0 or a[ia][1] < y or b[ib][1] < y:
            continue
        value = fn(a[ia][2], b[ib][2])
        if value is not None:
            out.append((x, y, value))
    return out


def _hours(seconds: float) -> float:
    return seconds / 3600.0


def _gaps(steps: list[Step], lo: datetime, hi: datetime) -> list[Step]:
    """The parts of ``[lo, hi)`` that no step covers (time without a usable reading), as steps with value 0."""
    out: list[Step] = []
    at = lo
    for t0, t1, _v in steps:
        if t0 > at:
            out.append((at, min(t0, hi), 0.0))
        at = max(at, t1)
    if at < hi:
        out.append((at, hi, 0.0))
    return [s for s in out if s[1] > s[0]]


def _clip(steps: list[Step], lo: datetime, hi: datetime) -> list[Step]:
    return [(max(t0, lo), min(t1, hi), v) for t0, t1, v in steps if t1 > lo and t0 < hi]


def _longest_run(segments: list[tuple[datetime, datetime]], after: datetime) -> float:
    """Longest run (h) of back-to-back segments that ends after ``after`` (a run may begin before it)."""
    longest = 0.0
    run: list[datetime] | None = None
    for t0, t1 in sorted(segments):
        if run is not None and t0 <= run[1]:
            run[1] = max(run[1], t1)
            continue
        if run is not None and run[1] > after:
            longest = max(longest, (run[1] - run[0]).total_seconds())
        run = [t0, t1]
    if run is not None and run[1] > after:
        longest = max(longest, (run[1] - run[0]).total_seconds())
    return _hours(longest)


def _runs(steps: list[Step], hit) -> tuple[float, float, float]:  # noqa: ANN001
    """Return (covered h, longest continuous h of hits, total h of hits)."""
    covered = sum((s[1] - s[0]).total_seconds() for s in steps)
    longest = total = current = 0.0
    prev_end: datetime | None = None
    for t0, t1, v in steps:
        if hit(v):
            length = (t1 - t0).total_seconds()
            current = current + length if prev_end == t0 else length
            prev_end = t1
            total += length
            longest = max(longest, current)
        else:
            current, prev_end = 0.0, None
    return _hours(covered), _hours(longest), _hours(total)


# ---------------------------------------------------------------------------------------------------------------------
# Threshold resolution


class _Settings:
    """Defaults merged with the overrides of a greenhouse; remembers what it ignored."""

    def __init__(self, overrides: dict[str, float]) -> None:
        self.overrides: dict[str, float] = {}
        self.notes: list[str] = []
        for key, value in (overrides or {}).items():
            if key not in DEFAULTS:
                self.notes.append(note("safety.override_unknown_ignored", key=key))
            elif isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                self.notes.append(note("safety.override_not_finite_number_ignored", key=key))
            elif key.endswith(".severity") and value not in _SEVERITY_NAMES:
                self.notes.append(note("safety.override_must_1_watch_or", key=key))
            elif key == "max_hold_minutes" and value <= 0:
                self.notes.append(note("safety.override_must_positive_ignored", key=key))
            elif key.endswith(".night_only") and value not in (0.0, 1.0):
                self.notes.append(note("safety.override_must_1_night_only", key=key))
            elif key.endswith(".hours") and value < 0:
                self.notes.append(note("safety.override_must_not_negative_ignored", key=key))
            else:
                self.overrides[key] = float(value)

    def value(self, key: str) -> float:
        return self.overrides.get(key, float(DEFAULTS[key].value))

    def provenance(self, key: str) -> tuple[str, str, str, str | None, str]:
        d = DEFAULTS[key]
        if key in self.overrides:
            return (key, "user_override", "not_applicable", None, f"default was {d.value:g} {d.unit}")
        return (key, d.provenance_kind, d.evidence, d.source_url, d.note)


# ---------------------------------------------------------------------------------------------------------------------
# Assessment


def assess(  # noqa: ANN202
    context, greenhouse_id: str, when: datetime, night_hours: Callable[[datetime], bool] | None = None
) -> Result[DiseaseRisk]:  # noqa: ANN001, C901, PLR0912, PLR0915
    """Evaluate the disease rules of one greenhouse for the 24 h before ``when``.

    ``night_hours`` tells whether a moment is night (``core/night.py``); rules flagged ``night_only`` count only those
    moments. ``None`` means all hours count, which is stated in the assumptions.
    """
    repo = context.repository
    if repo is None:
        return Result.unknown(note("planning.no_repository"))
    try:
        greenhouse = repo.get(Greenhouse, greenhouse_id)
    except DomainError:
        return Result.unknown(note("facility.greenhouse_not_found", greenhouse_id=greenhouse_id))
    start, end = when - WINDOW, when
    settings = _Settings(getattr(greenhouse, "disease_thresholds", None) or {})
    # The readings are fetched from further back by the longest dwell time, so that a run which began before the window
    # start is seen in full and the window start never cuts a run short.
    read_start = start - timedelta(hours=max(settings.value(f"{spec.key}.hours") for spec in RULES))
    hold_minutes = settings.value("max_hold_minutes")
    hold_prov = settings.provenance("max_hold_minutes")
    hold = timedelta(minutes=hold_minutes)
    stale: dict[str, str] = {}  # entity id -> note
    assumptions: list[str] = [
        note("safety.level_estimate_by_rules_thumb", label=LABEL),
        note("safety.reading_held_until_next_reading", hold_minutes=hold_minutes, hold_prov=hold_prov[1]),
        note("safety.readings_outside_sensor_s_valid"),
        (
            note("safety.all_rules_count_every_hour")
            if night_hours is None
            else note("safety.night_only_rules_count_night_hours", night_assumption=NIGHT_ASSUMPTION)
        ),
        *settings.notes,
    ]
    missing_causes: list[str] = []

    def read(quantity: MeasuredQuantity, scope_kind: str, scope_id: str) -> tuple[list[Step] | None, str | None, str]:
        """Return (steps from ``read_start``, entity id, cause). ``steps`` is ``None`` when the quantity cannot be read."""
        a = find_assignment(repo, quantity, scope_kind, scope_id)
        if a is None or a.archived or not a.entity_id:
            return None, None, note("safety.no_sensor_assigned_for", quantity=quantity.value)
        series = context.interfaces.time_series_source.read(a.entity_id, read_start, end)
        if series.status not in (ResultStatus.VALID, ResultStatus.ESTIMATED):
            return None, a.entity_id, note(
                "safety.quantity_not_readable", quantity=quantity.value, entity_id=a.entity_id,
                causes=series.causes or (series.status.value,),
            )
        if series.assumptions:
            assumptions.extend(note("safety.entity_assumption", entity_id=a.entity_id, text=x) for x in series.assumptions)
        steps, _gap = _steps(series.value or (), read_start, end, a, hold)
        _window_steps, gap = _steps(series.value or (), start, end, a, hold)
        if gap > 0:
            stale[a.entity_id] = note(
                "safety.no_fresh_reading", entity_id=a.entity_id, hold_minutes=hold_minutes, hours=_hours(gap)
            )
        if quantity is MeasuredQuantity.AIR_HUMIDITY:
            steps = [s for s in steps if 0.0 < s[2] <= 100.0]  # noqa: PLR2004
        if not _clip(steps, start, end):
            return None, a.entity_id, (
                note("safety.quantity_no_usable_reading_stale", quantity=quantity.value, entity_id=a.entity_id, stale=stale[a.entity_id])
                if a.entity_id in stale
                else note("safety.quantity_no_usable_reading", quantity=quantity.value, entity_id=a.entity_id)
            )
        return steps, a.entity_id, ""

    t_steps, t_entity, t_cause = read(MeasuredQuantity.AIR_TEMPERATURE, "greenhouse", greenhouse_id)
    rh_steps, rh_entity, rh_cause = read(MeasuredQuantity.AIR_HUMIDITY, "greenhouse", greenhouse_id)

    offset = settings.value("leaf_air_offset_k")
    offset_prov = settings.provenance("leaf_air_offset_k")
    assumptions.append(
        note("safety.leaf_temperature_taken_as_air", offset=offset, offset_prov=offset_prov[1])
    )

    derived: dict[str, list[Step] | None] = {"rh": rh_steps}
    derived["vpd"] = _combine(t_steps, rh_steps, lambda t, rh: vpd_kpa(t, rh)) if t_steps and rh_steps else None
    derived["dew_margin"] = (
        _combine(t_steps, rh_steps, lambda t, rh: (t - offset) - dew_point_c(t, rh)) if t_steps and rh_steps else None
    )
    if derived["vpd"] == []:
        derived["vpd"] = None
        missing_causes.append(note("safety.air_temperature_humidity_readings_do"))
    if derived["dew_margin"] == []:
        derived["dew_margin"] = None
    needs = {
        "rh": rh_cause,
        "vpd": t_cause or rh_cause or "air temperature and humidity readings do not overlap in time",
        "dew_margin": t_cause or rh_cause or "air temperature and humidity readings do not overlap in time",
    }

    # Solution temperature, per circuit when assigned there (deduplicated by entity).
    sol: dict[str, tuple[list[Step], list[str]]] = {}
    sol_missing = ""
    circuits = [
        c
        for c in repo.list(Circuit)
        if isinstance(c, Circuit) and not c.archived and c.greenhouse_id == greenhouse_id
    ]
    probes = [("circuit", c.id, c.id) for c in circuits] or [("greenhouse", greenhouse_id, "greenhouse")]
    seen: dict[str, str] = {}
    sol_failed: list[tuple[str, str]] = []  # (label, cause) of the probes without data
    for kind, sid, label in probes:
        steps, entity, cause = read(MeasuredQuantity.SOLUTION_TEMPERATURE, kind, sid)
        if steps is None or entity is None:
            sol_missing = sol_missing or cause
            sol_failed.append((label + (f" ({entity})" if entity else ""), cause))
            continue
        if entity in seen:
            sol[seen[entity]][1].append(label)
            continue
        seen[entity] = entity
        sol[entity] = (steps, [label])
    if not sol:
        sol_missing = sol_missing or "no sensor assigned for solution_temperature"

    findings: list[RuleFinding] = []
    snapshot: dict[str, float] = {}
    units = {"rh": "% RH", "vpd": "kPa", "dew_margin": "K", "solution_temp": "degC"}

    def evaluate(
        spec: RuleSpec, scope: str, steps: list[Step] | None, cause: str, entities: tuple[str | None, ...] = ()
    ) -> RuleFinding:
        thr = settings.value(f"{spec.key}.threshold")
        hrs = settings.value(f"{spec.key}.hours")
        sev = _SEVERITY_NAMES[int(settings.value(f"{spec.key}.severity"))]
        prov = tuple(settings.provenance(f"{spec.key}.{f}") for f in ("threshold", "hours", "severity"))
        if spec.quantity == "dew_margin":
            prov = (*prov, offset_prov)
        night_key = f"{spec.key}.night_only"
        night_flag = night_key in DEFAULTS and settings.value(night_key) >= 0.5  # noqa: PLR2004
        if night_key in DEFAULTS:
            prov = (*prov, settings.provenance(night_key))
        stale_note = [stale[e] for e in dict.fromkeys(entities) if e in stale]

        def with_stale(text: str) -> str:
            return note("safety.text_with_stale", text=text, stale=stale_note) if stale_note else text

        common = {
            "rule": spec.key, "scope": scope, "description": spec.description, "category": spec.category,
            "severity": sev, "threshold": thr, "unit": units[spec.quantity], "comparison": spec.comparison,
            "hours_required": hrs, "provenance": prov,
        }
        applied = False
        # Time without a usable reading (hold gaps, missing data, the time before the first reading) may hide a run.
        unread = _gaps(steps, read_start, end) if steps is not None else []
        night_longest: float | None = None
        if steps is not None and night_flag:
            if night_hours is None:
                assumptions.append(note("safety.set_night_only_but_no", key=spec.key))
            else:
                try:
                    steps = _night_only(steps, night_hours)
                    unread = _night_only(unread, night_hours)
                    night_longest = _longest_run([(s[0], s[1]) for s in _night_only([(read_start, end, 0.0)], night_hours)], start)
                except Exception as err:  # noqa: BLE001 - a failing callback must not become "no risk"
                    return RuleFinding(state="unknown", value=None, hours_longest=0.0, hours_total=0.0, hours_covered=0.0,
                                       missing=note("safety.night_definition_failed", error=str(err)), **common)
                applied = True
                if not _clip(steps, start, end):
                    return RuleFinding(state="unknown", value=None, hours_longest=0.0, hours_total=0.0, hours_covered=0.0,
                                       missing=with_stale(note("safety.no_night_hours_with_data")),
                                       night_only_applied=True, **common)
        if steps is None or not _clip(steps, start, end):
            return RuleFinding(state="unknown", value=None, hours_longest=0.0, hours_total=0.0, hours_covered=0.0,
                               missing=cause or note("safety.no_usable_reading_last_24h"), **common)
        hit = (lambda v: v >= thr) if spec.comparison == "above" else (lambda v: v <= thr)
        in_window = _clip(steps, start, end)
        covered, _longest_inside, total = _runs(in_window, hit)
        hits = [(t0, t1) for t0, t1, v in steps if hit(v)]
        longest = _longest_run(hits, start)  # a run that began before the window counts in full
        possible = _longest_run(hits + [(t0, t1) for t0, t1, _v in unread], start)  # the gaps could all be hits
        values = [s[2] for s in in_window]
        extreme = max(values) if spec.comparison == "above" else min(values)
        if longest >= hrs and longest > 0:
            state, why = "fired", ""
        elif night_longest is not None and night_longest < hrs:
            state, why = "unknown", note("safety.night_too_short", night_longest=night_longest, hours=hrs, key=spec.key)
        elif covered >= hrs and (hrs <= 0 or possible < hrs):
            state, why = "not_fired", ""
        elif covered >= hrs:
            state, why = "unknown", with_stale(note("safety.run_cannot_be_ruled_out", hours=hrs, longest=longest, possible=possible))
        else:
            state, why = "unknown", with_stale(
                note("safety.only_hours_of_night_data" if applied else "safety.only_hours_of_data", covered=covered, hours=hrs)
            )
        return RuleFinding(state=state, value=extreme, hours_longest=longest, hours_total=total,
                           hours_covered=covered, missing=why, night_only_applied=applied, **common)

    for spec in RULES:
        if spec.quantity == "solution_temp":
            if not sol:
                findings.append(evaluate(spec, "greenhouse", None, sol_missing))
            for entity, (steps, labels) in sol.items():
                findings.append(evaluate(spec, "+".join(labels) + f" ({entity})", steps, "", (entity,)))
            if sol:  # a circuit without data while others have it is unknown, never left out
                findings.extend(evaluate(spec, label, None, cause) for label, cause in sol_failed)
        else:
            ents = (rh_entity,) if spec.quantity == "rh" else (t_entity, rh_entity)
            findings.append(evaluate(spec, "greenhouse", derived[spec.quantity], needs[spec.quantity], ents))

    # Latest values as context (air and leaf VPD, dew point, last readings).
    if t_steps and rh_steps and t_steps[-1][1] >= end and rh_steps[-1][1] >= end:
        t_last, rh_last = t_steps[-1][2], rh_steps[-1][2]
        if 0.0 < rh_last <= 100.0:  # noqa: PLR2004
            snapshot.update(
                air_temperature_c=t_last, air_humidity_percent=rh_last,
                saturation_vapour_pressure_kpa=saturation_vapour_pressure_kpa(t_last),
                air_vpd_kpa=vpd_kpa(t_last, rh_last), leaf_vpd_kpa=vpd_kpa(t_last, rh_last, offset),
                dew_point_c=dew_point_c(t_last, rh_last), leaf_air_offset_k=offset,
            )
    for _entity, (steps, _labels) in list(sol.items())[:1]:
        if steps[-1][1] >= end:
            snapshot["solution_temperature_c"] = steps[-1][2]

    fired = [f for f in findings if f.state == "fired"]
    unknown_rules = [note("safety.unknown_rule_line", rule=f.rule, scope=f.scope, missing=f.missing) for f in findings if f.state == "unknown"]
    if all(f.state == "unknown" for f in findings):
        causes = list(dict.fromkeys(f.missing for f in findings if f.missing)) + missing_causes
        return Result.unknown(note("safety.disease_risk_not_computable", causes=causes))
    level = max((f.severity for f in fired), key=_RANK.__getitem__, default="none")
    assumptions.extend(stale.values())
    if unknown_rules:
        assumptions.append(note("safety.rule_s_could_not_evaluated", count=len(unknown_rules)))
    result = DiseaseRisk(
        greenhouse_id=greenhouse_id,
        level=level,
        findings=tuple(findings),
        fired=tuple(f"{f.rule} [{f.scope}]: {f.value:.2f} {f.unit} vs {f.threshold:g}, {f.hours_longest:.1f} h" for f in fired),
        unknown=tuple(unknown_rules),
        snapshot=snapshot,
        stale=tuple(stale.values()),
        window_start=start,
        window_end=end,
    )
    return Result.estimated(result, list(dict.fromkeys(assumptions)))

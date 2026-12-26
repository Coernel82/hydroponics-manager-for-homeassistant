"""EMHASS (stage E1): the grow lights of a light zone offered as a deferrable load, the plan read back, and the prompt.

Owner decisions of 2026-11-05: electricity price optimisation happens only through EMHASS (no optimizer of our own). The
integration never calls EMHASS and never edits its configuration. It publishes, per light zone, the load it offers (hours,
nominal power, the allowed window), shows a prompt that an AI can read to build the user's EMHASS automation, and, when the
user switches on the follow mode of a zone, lets the light control follow the published EMHASS plan inside the zone's lit
window. Pure: no Home Assistant import (the HA layer hands plain data in).

Plant side (research of 2026-11-05, BACKLOG): the lit window (the position of the dark phase) stays fixed from day to day; EMHASS
only chooses which hours inside it the lamps run; splitting inside the window is allowed; the DLI target is per day (no carry
over). The integration clips whatever the plan says to the window, so EMHASS is advisory for the lights.

EMHASS facts (docs v0.18.8, names valid since v0.11.0; see ``docs/Datenquellen.md``): the plan of deferrable load N is published
as ``sensor.p_deferrable<N>`` (W) with the attribute ``deferrables_schedule``: a list of ``{"date": ISO time, "<object id>":
"<W as a string>"}`` rows, one per optimisation step; ``sensor.optim_status`` holds ``Optimal`` (or ``Optimal_Inaccurate``,
``Optimal (Incumbent)``, ``Optimal (Relaxed)``) or ``Infeasible``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo

from .light_control import FollowPlan, lit_day_window
from .texts import Note, note

__all__ = [
    "EMHASS_DOCS_VERSION",
    "EMHASS_NAMES_SINCE",
    "OFFER_MAX_AGE",
    "OFFER_REFRESH_MINUTES",
    "OPTIMAL_PREFIX",
    "PLAN_MAX_AGE",
    "DayLoad",
    "EntitySnapshot",
    "FollowPlan",
    "LitWindow",
    "PlanStep",
    "PromptSection",
    "PromptZone",
    "ZoneLoad",
    "build_prompt",
    "day_window",
    "follow_plan",
    "lights_prompt_sections",
    "offered_hours",
    "on_hours",
    "parameter_rows",
    "parse_plan",
    "plan_entity_suggestion",
    "step_at",
]

#: The EMHASS documentation the prompt is written against (``main`` on 2026-11-01) and the release since which the runtime
#: parameter names it uses are valid. Facts, not defaults.
EMHASS_DOCS_VERSION = "0.18.8"
EMHASS_NAMES_SINCE = "0.11.0"
#: EMHASS reports a solution it found with a status that starts with this text (``Optimal``, ``Optimal_Inaccurate``,
#: ``Optimal (Incumbent)``, ``Optimal (Relaxed)``); anything else (``Infeasible`` ...) is no plan to follow.
OPTIMAL_PREFIX = "Optimal"
#: Developer default (not a sourced value): a plan sensor whose state was last written longer ago than this is stale and the
#: light control falls back to the stored schedule. An MPC run is usually every 5 to 30 minutes.
PLAN_MAX_AGE = timedelta(minutes=60)
#: Developer default: how often the integration computes the load it offers (the hours already run change while the lamps run).
OFFER_REFRESH_MINUTES = 5
#: Developer default: the follow mode needs the integration's own offer for the zone to be at most this old (a restart or a failed
#: computation must not let the lamps follow a plan made from no offer).
OFFER_MAX_AGE = timedelta(minutes=30)

_MINUTES_PER_DAY = 1440
_UNAVAILABLE = ("unavailable", "unknown")


def parameter_rows() -> list[dict[str, object]]:
    """The developer defaults of the EMHASS part with their unit and provenance (shown in the panel)."""
    return [
        {"key": "emhass_plan_max_age", "value": PLAN_MAX_AGE.total_seconds() / 60, "unit": "min", "source": "developer default"},
        {"key": "emhass_offer_refresh", "value": OFFER_REFRESH_MINUTES, "unit": "min", "source": "developer default"},
        {"key": "emhass_offer_max_age", "value": OFFER_MAX_AGE.total_seconds() / 60, "unit": "min", "source": "developer default"},
    ]


def plan_entity_suggestion(load_index: int) -> str:
    """The entity EMHASS publishes the plan of load ``load_index`` to by default; only a suggestion (custom ids exist)."""
    return f"sensor.p_deferrable{load_index}"


# ---- the lit window of a day ------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LitWindow:
    """The allowed window of the lamps on one day: from the first lit minute after the dark phase to the start of the next dark
    phase (local, time-zone aware). A window over midnight ends on the next day."""

    start: datetime
    end: datetime

    @property
    def hours(self) -> float:
        """The length in hours (elapsed time)."""
        return (self.end - self.start).total_seconds() / 3600

    def contains(self, moment: datetime) -> bool:
        """``start <= moment < end``."""
        return self.start <= moment < self.end


def day_window(lit: Sequence[bool] | None, day: date, tz: tzinfo) -> LitWindow | None:
    """The lit window of ``day`` from the lamp minutes of that day (``lit``, already shortened by a season photoperiod).

    The dark phase is the longest uninterrupted unlit run of the daily cycle (the reading of the zone's dark phase); the window is
    the rest of the day, beginning with the first lit minute after it. A short gap between two lamp periods lies inside the
    window. ``None`` when the lamps are never on that day. Always lit gives the whole day from midnight.
    """
    if lit is None:
        return None
    found = lit_day_window(lit)
    if found is None:
        return None
    start_minute, length = found
    midnight = datetime.combine(day, time(0), tzinfo=tz)
    start = midnight + timedelta(minutes=start_minute)  # wall-clock arithmetic in the zone of the schedule
    end = midnight + timedelta(minutes=start_minute + length)
    return LitWindow(start, end)


# ---- the load offered for one day --------------------------------------------------------------------------------------------


def on_hours(points: Sequence[tuple[datetime, float]], start: datetime, end: datetime) -> float | None:
    """Hours a lamp was on in ``[start, end)`` from its recorded states (value above 0 = on), each held until the next one.

    The first point must lie at or before ``start`` (the state in force then); otherwise the time before it is not known and the
    answer is ``None``. An empty window gives 0.
    """
    if end <= start:
        return 0.0
    rows = sorted(points, key=lambda p: p[0])
    if not rows or rows[0][0] > start:
        return None
    total = 0.0
    for i, (at, value) in enumerate(rows):
        until = rows[i + 1][0] if i + 1 < len(rows) else end
        lo, hi = max(at, start), min(until, end)
        if value > 0 and hi > lo:
            total += (hi - lo).total_seconds()
    return total / 3600


def offered_hours(needed: float, delivered: float, hours_left: float) -> tuple[int, bool]:
    """Whole hours to offer (EMHASS ``operating_hours_of_each_deferrable_load``): the hours still needed rounded up, at most
    the whole hours left in the window (more would make the optimisation infeasible). Returns the hours and whether they were
    cut to the window."""
    want = max(0, math.ceil(max(0.0, needed - delivered) - 1e-9))
    room = max(0, math.floor(hours_left + 1e-9))
    return min(want, room), want > room


@dataclass(frozen=True, slots=True)
class DayLoad:
    """The load a zone offers for the lit window of one day.

    ``hours_needed``: the lamp hours at full power of the day's DLI fill (the deficit of the daylight against the zone's DLI
    target). ``hours_delivered``: lamp hours already run inside this window (0 before the window starts). ``hours``: the whole
    hours offered for the rest of the window (``None`` = not known, ``notes`` say why). ``capped``: cut to the window.
    """

    day: date
    window: LitWindow | None
    hours_needed: float | None
    hours_delivered: float | None
    hours: int | None
    hours_left: float | None
    capped: bool
    notes: tuple[Note, ...] = ()

    def as_dict(self) -> dict[str, object]:
        """Plain data for a service answer and the sensor attributes."""
        return {
            "day": self.day.isoformat(),
            "window_start": self.window.start.isoformat() if self.window else None,
            "window_end": self.window.end.isoformat() if self.window else None,
            "hours_needed": round(self.hours_needed, 2) if self.hours_needed is not None else None,
            "hours_delivered": round(self.hours_delivered, 2) if self.hours_delivered is not None else None,
            "hours": self.hours,
            "hours_left": round(self.hours_left, 2) if self.hours_left is not None else None,
            "capped": self.capped,
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True)
class ZoneLoad:
    """What a light zone offers to EMHASS now: the nominal power (sum of its lamps) and the load of today, tomorrow and the window
    that is running or comes next (``current``; a window from yesterday that runs over midnight counts)."""

    zone_id: str
    name: str
    computed_at: datetime
    nominal_power_w: float | None
    today: DayLoad
    tomorrow: DayLoad
    current: DayLoad | None
    notes: tuple[Note, ...] = ()

    @property
    def usable(self) -> bool:
        """True when the running or next window has a known number of hours and the power is known."""
        return self.nominal_power_w is not None and self.current is not None and self.current.hours is not None

    def reason(self) -> Note | None:
        """Why the zone offers no usable load now (``None`` = usable): the power first, then the window, then its hours."""
        if self.nominal_power_w is None:
            return next(iter(self.notes), None) or note("emhass.power_unknown", names="-")
        if self.current is None:
            return note("emhass.no_window_ahead")
        if self.current.hours is None:
            return next(iter(self.current.notes), None) or note("emhass.hours_unknown")
        return None

    def as_dict(self) -> dict[str, object]:
        """Plain data for a service answer and the sensor attributes."""
        current = self.current
        reason = self.reason()
        return {
            "zone_id": self.zone_id,
            "name": self.name,
            "computed_at": self.computed_at.isoformat(),
            "nominal_power_w": self.nominal_power_w,
            "hours": current.hours if current is not None else None,
            "window_start": current.window.start.isoformat() if current is not None and current.window else None,
            "window_end": current.window.end.isoformat() if current is not None and current.window else None,
            "status": "ok" if reason is None else reason.key.rpartition(".")[2],
            "reason": reason,
            "today": self.today.as_dict(),
            "tomorrow": self.tomorrow.as_dict(),
            "notes": list(self.notes),
        }


# ---- the EMHASS plan ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EntitySnapshot:
    """The state of an entity as Home Assistant has it now: ``state`` None = no such entity."""

    entity_id: str
    state: str | None
    attributes: Mapping[str, object] = field(default_factory=dict)
    last_updated: datetime | None = None


@dataclass(frozen=True, slots=True)
class PlanStep:
    """One optimisation step of an EMHASS plan: ``[start, end)`` at ``power_w``."""

    start: datetime
    end: datetime
    power_w: float


def _parse_time(text: object) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def parse_plan(attributes: Mapping[str, object], object_id: str) -> tuple[tuple[PlanStep, ...] | None, Note | None]:
    """The steps of the attribute ``deferrables_schedule`` of an EMHASS plan sensor, or ``None`` with the reason.

    A row is ``{"date": ISO time with offset, "<key>": power}``; the key is the sensor's object id (EMHASS writes the values as
    strings). When no row has that key (a renamed sensor), the only other key of the rows is taken. The step length comes from the
    distance of consecutive rows (never assumed); the last step is as long as the one before it, so one row alone is no plan.
    """
    rows = attributes.get("deferrables_schedule")
    if not isinstance(rows, list | tuple) or not rows:
        return None, note("emhass.plan_no_schedule")
    keys = {k for row in rows if isinstance(row, Mapping) for k in row if k != "date"}
    key = object_id if object_id in keys else (next(iter(keys)) if len(keys) == 1 else None)
    if key is None:
        return None, note("emhass.plan_key_unknown", key=object_id)
    points: list[tuple[datetime, float]] = []
    for row in rows:
        at = _parse_time(row.get("date")) if isinstance(row, Mapping) else None
        value = _number(row.get(key)) if isinstance(row, Mapping) else None
        if at is None or value is None:
            return None, note("emhass.plan_row_unreadable", row=str(row)[:80])
        points.append((at, value))
    points.sort(key=lambda p: p[0])
    if len(points) < 2:  # noqa: PLR2004
        return None, note("emhass.plan_too_short")
    gaps = [b[0] - a[0] for a, b in zip(points, points[1:], strict=False)]
    if any(g <= timedelta(0) for g in gaps):
        return None, note("emhass.plan_times_not_ascending")
    steps = [PlanStep(at, points[i + 1][0], value) for i, (at, value) in enumerate(points[:-1])]
    last_at, last_value = points[-1]
    steps.append(PlanStep(last_at, last_at + gaps[-1], last_value))
    return tuple(steps), None


def step_at(steps: Sequence[PlanStep], moment: datetime) -> PlanStep | None:
    """The step that contains ``moment`` (``None`` = the plan does not cover it)."""
    return next((s for s in steps if s.start <= moment < s.end), None)


def follow_plan(
    now: datetime,
    plan: EntitySnapshot | None,
    status: EntitySnapshot | None = None,
    *,
    offer_known: bool = True,
    max_age: timedelta = PLAN_MAX_AGE,
) -> FollowPlan:
    """Decide whether the EMHASS plan of a zone can be followed now (pure; the HA layer passes the entity snapshots).

    Stale, in this order: no plan sensor assigned; the entity is missing or unavailable; its ``last_updated`` is older than
    ``max_age`` (developer default); the assigned status sensor (optional) is missing or not ``Optimal*``; the attribute
    ``deferrables_schedule`` is missing or unreadable; the plan does not cover now; the integration's own offer for the zone is
    not known (``offer_known``). Otherwise the power of the step that contains now.
    """
    if plan is None:
        return FollowPlan(False, note("emhass.plan_not_assigned"))
    if plan.state is None or plan.state in _UNAVAILABLE:
        return FollowPlan(False, note("emhass.plan_entity_unavailable", entity=plan.entity_id, state=plan.state or "-"))
    if plan.last_updated is not None and now - plan.last_updated > max_age:
        age = (now - plan.last_updated).total_seconds() / 60
        return FollowPlan(False, note("emhass.plan_too_old", entity=plan.entity_id, minutes=round(age), limit=round(max_age.total_seconds() / 60)))
    if status is not None and (status.state is None or not status.state.startswith(OPTIMAL_PREFIX)):
        return FollowPlan(False, note("emhass.status_not_optimal", entity=status.entity_id, state=status.state or "-"))
    steps, problem = parse_plan(plan.attributes, plan.entity_id.partition(".")[2])
    if steps is None:
        return FollowPlan(False, note("emhass.plan_unreadable", entity=plan.entity_id, cause=problem or "-"))
    step = step_at(steps, now)
    if step is None:
        return FollowPlan(False, note("emhass.plan_does_not_cover_now", entity=plan.entity_id))
    if not offer_known:
        return FollowPlan(False, note("emhass.offer_unknown"))
    on = step.power_w > 0
    following = next((s.start for s in steps if s.start > step.start and (s.power_w > 0) != on), None)
    return FollowPlan(True, note("emhass.plan_followed", power=round(step.power_w, 1), start=step.start.strftime("%H:%M"), end=step.end.strftime("%H:%M")), step.power_w, following)


# ---- the prompt --------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PromptZone:
    """One light zone as the prompt shows it (plain data; the HA layer fills in the entity ids it knows)."""

    name: str
    load_index: int | None
    follow: bool
    single_constant: bool
    startup_penalty: float | None
    load_entity_id: str | None  # the integration's load sensor of the zone (None = not created yet)
    plan_entity_id: str | None  # the assigned EMHASS plan sensor (None = not assigned)
    status_entity_id: str | None  # the assigned optim_status sensor (None = not assigned)
    light_entity_ids: tuple[str, ...]
    nominal_power_w: float | None
    reason: str | None = None  # why the zone offers no usable load (English), None = usable


@dataclass(frozen=True, slots=True)
class PromptSection:
    """One section of the prompt. Step 2 of the EMHASS work (the electric floor heater as a thermal load) adds its own."""

    title: str
    lines: tuple[str, ...]


def _fmt_w(value: float | None) -> str:
    return "not known" if value is None else f"{value:g} W"


def _intro_section() -> PromptSection:
    return PromptSection("Task", (
        "You are helping me extend my EMHASS (Energy Management for Home Assistant) setup. Build or extend the Home Assistant",
        "automation that calls EMHASS (the MPC call `naive-mpc-optim`, or `dayahead-optim`, with runtime parameters) so that the",
        "loads described below are added as deferrable loads. Do not change anything else.",
        "",
        f"This prompt is written against the EMHASS documentation v{EMHASS_DOCS_VERSION}; every runtime parameter name used here is",
        f"valid since EMHASS v{EMHASS_NAMES_SINCE}. First ask me for (or look up) my EMHASS version and adapt if it is older than",
        f"v{EMHASS_NAMES_SINCE} (the names were different then). Do NOT use `def_availability`: it exists only after v{EMHASS_DOCS_VERSION}",
        "and is not in a release this prompt knows.",
        "",
        "Rules for your changes:",
        "- Never change my other deferrable loads, their order or their indices. Only add or extend the per-load arrays at the",
        "  index given below. If the arrays are shorter than that index, ask me what the missing loads are; never invent them.",
        "- `number_of_deferrable_loads` must cover every load (the highest index + 1 when the indices start at 0).",
        "- Never use `operating_timesteps_of_each_deferrable_load`: it overrides the operating hours of ALL loads and would break",
        "  my other loads. Use `operating_hours_of_each_deferrable_load` only.",
        "- Read all values from the entities named below with templates at the time of the call; do not copy numbers into the",
        "  automation.",
    ))  # fmt: skip


def _window_section() -> PromptSection:
    return PromptSection("How to turn the allowed window into timesteps", (
        "EMHASS counts the start and end of a deferrable load in optimisation steps relative to the first step of the call:",
        "step i begins at first_step + i x optimization_time_step (elapsed time). Use MY `optimization_time_step` and MY",
        "`method_ts_round` (first, last or nearest), which decide the first step of a call; read them from my configuration.",
        "- start_timesteps_of_each_deferrable_load = the number of whole steps from the first step to the window start",
        "  (0 when the window has already started).",
        "- end_timesteps_of_each_deferrable_load = the number of whole steps from the first step to the window end (the step",
        "  BEFORE which the load must have run). Round it down, so the load never runs after the window.",
        "- An end of 0 means 'no limit' in EMHASS. A positive start together with an end of 0 makes EMHASS ignore the start:",
        "  always compute an explicit positive end. If the window ends beyond the prediction horizon, use the horizon's last step.",
        "- If the operating hours do not fit between start and end (in steps), reduce them to fit; otherwise the optimisation",
        "  becomes infeasible.",
        "- If the window has already ended or the load sensor says 0 hours, pass 0 operating hours for that load (keep its index).",
    ))  # fmt: skip


def _results_section() -> PromptSection:
    return PromptSection("How the integration reads the result", (
        "EMHASS publishes the plan of deferrable load N as `sensor.p_deferrableN` (unless `custom_deferrable_forecast_id` renames",
        "it) with the attribute `deferrables_schedule` (one row per step: {\"date\": ..., \"p_deferrableN\": watts}), and",
        "`sensor.optim_status` (Optimal ... or Infeasible). Keep `publish_horizon_attributes` on (the default) and call",
        "`publish-data` after each optimisation, so the plan sensor is fresh. The integration follows the plan only when follow",
        f"mode is on for the zone, the plan covers now, the status (if assigned) starts with '{OPTIMAL_PREFIX}' and the plan sensor was",
        f"updated within {round(PLAN_MAX_AGE.total_seconds() / 60)} minutes; otherwise it falls back to its stored light schedule.",
    ))  # fmt: skip


def lights_prompt_sections(zones: Sequence[PromptZone]) -> list[PromptSection]:
    """The sections of step 1 (stage E1): the grow lights of each light zone as a deferrable load."""
    usable = [z for z in zones if z.reason is None and z.load_index is not None]
    unusable = [z for z in zones if z not in usable]
    general = PromptSection("Grow lights (Hydroponics Manager integration)", (
        "Each light zone below is one deferrable load. The integration publishes, per zone, a load sensor whose STATE is the",
        "whole operating hours to offer now (hours still needed today to reach the zone's daily light integral, already",
        "rounded up and cut to the window) and whose attributes are:",
        "- `nominal_power_w`: the nominal power of the zone's lamps (W) -> nominal_power_of_deferrable_loads.",
        "- `window_start` / `window_end`: the allowed window that is running now or comes next (ISO time with offset). It",
        "  is the lit window of the zone's stored light schedule (shortened by a season mode); a window over midnight ends",
        "  the next day. The same values for each day are in `today` and `tomorrow`.",
        "- `hours`: the same as the state; `status`: `ok` or the reason why there is no load.",
        "EMHASS has one window per load per call, so always use `window_start`, `window_end` and the state: they switch from",
        "today's window to tomorrow's when today's ends. The prediction horizon may cross midnight; that is fine.",
        "",
        "Per zone, at its index N, set:",
        "- operating_hours_of_each_deferrable_load[N] = the load sensor's state (an integer; whole hours).",
        "- nominal_power_of_deferrable_loads[N] = attribute `nominal_power_w`.",
        "- start_timesteps_of_each_deferrable_load[N] / end_timesteps_of_each_deferrable_load[N] from `window_start` /",
        "  `window_end` as described below.",
        "- treat_deferrable_load_as_semi_cont[N] = true (the lamps are either off or on at nominal power).",
        "- set_deferrable_load_single_constant[N] and set_deferrable_startup_penalty[N] as given per zone below.",
        "- def_current_state[N] = whether the zone's lamps are on now (any of the listed light entities is 'on').",
        "If the load sensor is 'unknown' or 'unavailable', pass 0 operating hours for that load; the integration then keeps",
        "its stored schedule (it follows EMHASS only while its own offer is known).",
        "",
        "Plant protection is done by the integration itself: whatever the plan says, the lamps are switched only inside the",
        "allowed window and never in the dark phase (a lamp in the dark phase would be a night break for day-length sensitive",
        "crops). EMHASS is advisory for the lights: it chooses which hours inside the window are used.",
        "",
        "Split or one block: splitting the hours inside the window is allowed for the plants (DynaLight, Clausen et al. 2015;",
        "Maekinen et al. 2025: the same daily light integral split into periods did not change growth). The user chose per zone:",
        "'split allowed' -> set_deferrable_load_single_constant[N] = false (and use the startup penalty, if given, to limit",
        "the number of starts); 'one block' -> set_deferrable_load_single_constant[N] = true. Without a given startup penalty",
        "leave set_deferrable_startup_penalty[N] at 0 or ask me; never invent a value.",
    ))  # fmt: skip
    rows: list[str] = []
    for zone in usable:
        rows += [
            f"Zone '{zone.name}': deferrable load index N = {zone.load_index}",
            f"- load sensor of the integration: {zone.load_entity_id or 'not created yet (reload the integration after saving the setting)'}",
            f"- nominal power now: {_fmt_w(zone.nominal_power_w)} (read it from the sensor, it can change)",
            f"- EMHASS plan sensor the integration reads: {zone.plan_entity_id or 'not assigned yet'}"
            + (f"; status sensor: {zone.status_entity_id}" if zone.status_entity_id else "; status sensor: not assigned (optional)"),
            f"- light entities (for def_current_state): {', '.join(zone.light_entity_ids) or 'none'}",
            f"- split or one block: {'one block (single constant)' if zone.single_constant else 'split allowed'}",
            "- startup penalty: " + (f"{zone.startup_penalty:g}" if zone.startup_penalty is not None else "not set by the user"),
            f"- follow mode in the integration: {'on' if zone.follow else 'off (the plan is shown but not followed yet)'}",
            "",
        ]
    if not usable:
        rows.append("No light zone offers a usable load yet.")
    sections = [general, PromptSection("Light zones with a load", tuple(rows))]
    if unusable:
        sections.append(PromptSection("Light zones without a usable load (do not add them)", tuple(
            f"- '{z.name}': {z.reason or 'no deferrable load index chosen'}" for z in unusable
        )))  # fmt: skip
    return sections


def build_prompt(sections: Iterable[PromptSection]) -> str:
    """The prompt: the task and rules, the given load sections (step 1: the lights; step 2 adds the heater), the timestep rules
    and how the integration reads the result. English on purpose (owner decision of stage E1: an AI reads it)."""
    parts = [_intro_section(), *sections, _window_section(), _results_section()]
    out: list[str] = []
    for section in parts:
        out.append(f"## {section.title}")
        out.extend(section.lines)
        out.append("")
    return "\n".join(out).rstrip() + "\n"


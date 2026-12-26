"""Light control (stage LC, package 8, module E): what the executor of the grow lights may do, decided without Home Assistant.

This module only DECIDES. It takes plain data (the plan of module E, the states of the entities, the release switch, the
approvals) and returns the calls the executor would send; the one module that sends them is ``ha/light_control.py``. Nothing here
switches anything, so every rule can be tested on any machine.

The executor may act only when ALL of these hold (each missing one is a keyed block reason, never an exception):

1. the release switch of the greenhouse is on (option, default off);
2. granted control approvals (``ControlApproval.is_granted``) of the light zone cover every active planting of the zone in its
   current phase (crop and phase, stage LC2: ``approval_blocks``); a zone without an active planting is never covered;
3. the world is the real world (not the demo world, and the simulation mode is off);
4. no maintenance lock of a circuit the light zone stands on blocks (``lock_blocks``; every lock whose relation to the zone is not
   known blocks, as before);
5. the entity exists and is available;

and, in addition: module E is switched on, and the plan of module E is decided (valid or estimated, never unknown or contradictory).

Stage E1: while the follow mode of the light's zone is on and the EMHASS plan is fresh (``core/emhass.follow_plan``), the light is
on in a step whose planned power is above 0 and that lies inside the lit window of the day; otherwise off. The window is the day
minus its dark phase (the stored schedule, shortened by a season photoperiod), so whatever the plan says, the lamps never run in
the dark phase. A stale plan leaves the stored schedule in force (``LightDecision.emhass`` says why).

It switches only when the desired state differs from the current one, and not within ``MIN_SWITCH_INTERVAL`` of the last switch of
the same entity (flapping guard). Dimming is sent only for dimmable lights and only to a ``light`` entity. The dimming profile of the
light zone (sunrise and sunset ramp, stage LC2: ``ramp_level``) sets the level of a dimmable light near the edges of the on-period;
a step of the ramp is one more call, so it follows the same minimum interval.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .approval import covers_crop_phase
from .model.lighting import ControlPlan, ControlTargetKind, DimmingKind, DimmingProfile, LightSwitchEvent, LightZone, PlanKind
from .texts import Note, note

__all__ = [
    "BRIGHTNESS_MAX",
    "DIM_TOLERANCE_PCT",
    "LOG_ARCHIVE_BATCH",
    "LOG_KEEP_NEWEST",
    "MIN_SWITCH_INTERVAL",
    "RECONCILE_MINUTES",
    "Action",
    "ApprovalGrant",
    "Environment",
    "EntityReading",
    "FollowPlan",
    "LightDecision",
    "LightInput",
    "LitDayCap",
    "PlanReading",
    "Ramp",
    "ZonePlanting",
    "approval_blocks",
    "cap_lit_day",
    "decide_light",
    "environment_blocks",
    "failure_note",
    "lit_day_window",
    "lit_minutes",
    "lit_run",
    "lit_windows",
    "lock_blocks",
    "log_to_archive",
    "longest_dark_minutes",
    "next_change",
    "parameter_rows",
    "ramp_level",
    "window_text",
    "zone_circuit_ids",
    "zone_lit_minutes",
]

#: Developer default (not a sourced value): the least time between two switches of one entity, so that a lamp never flaps.
MIN_SWITCH_INTERVAL = timedelta(minutes=5)
#: Developer default: how often the executor compares the plan with the entities even without a schedule boundary.
RECONCILE_MINUTES = 5
#: Developer default: a dim level this close (percentage points) to the wanted one counts as reached (brightness is 0..255).
DIM_TOLERANCE_PCT = 2.0
BRIGHTNESS_MAX = 255
#: Developer default: the switch log of a greenhouse keeps this many newest lines in the entry store; older lines are moved to the
#: log archive of the entry (a separate store, never deleted). About 1 to 2 months of a few lamps with ramps.
LOG_KEEP_NEWEST = 2000
#: Developer default: lines are moved only when this many more than ``LOG_KEEP_NEWEST`` have gathered, so that the archive store is
#: written now and then and not after every call.
LOG_ARCHIVE_BATCH = 200

_MINUTES_PER_DAY = 1440
_UNAVAILABLE = ("unavailable", "unknown")
_SWITCHABLE_DOMAINS = ("light", "switch")


def parameter_rows() -> list[dict[str, object]]:
    """The developer defaults of the executor with their unit and provenance (shown in the panel; every one is a default)."""
    return [
        {"key": "min_switch_interval", "value": MIN_SWITCH_INTERVAL.total_seconds() / 60, "unit": "min", "source": "developer default"},
        {"key": "reconcile_interval", "value": RECONCILE_MINUTES, "unit": "min", "source": "developer default"},
        {"key": "dim_tolerance", "value": DIM_TOLERANCE_PCT, "unit": "%", "source": "developer default"},
        {"key": "log_keep_newest", "value": LOG_KEEP_NEWEST, "unit": "", "source": "developer default"},
    ]


# ---- schedule helpers (shared with module B, which must not import module E) ---------------------------------------------------


def lit_minutes(windows: Iterable[tuple[int, int]]) -> list[bool]:
    """The minutes of a day (0..1439) that lie inside one of the windows ``(start, end)``; ``end < start`` crosses midnight."""
    lit = [False] * _MINUTES_PER_DAY
    for start, end in windows:
        minute = start
        while minute != end:
            lit[minute] = True
            minute = (minute + 1) % _MINUTES_PER_DAY
    return lit


def longest_dark_minutes(lit: Sequence[bool]) -> int:
    """The longest run of unlit minutes in a daily cycle (the run may wrap around midnight)."""
    if all(lit):
        return 0
    start = lit.index(True) if True in lit else 0
    best = run = 0
    for i in range(_MINUTES_PER_DAY):
        if lit[(start + i) % _MINUTES_PER_DAY]:
            run = 0
        else:
            run += 1
            best = max(best, run)
    return best


def next_change(lit: Sequence[bool], when: datetime) -> datetime | None:
    """The next time (in the zone of ``when``, whole minutes) at which the planned state differs from the one at ``when``.

    ``None`` when the plan never changes (always lit or never lit).
    """
    here = when.hour * 60 + when.minute
    state = lit[here]
    for step in range(1, _MINUTES_PER_DAY + 1):
        if lit[(here + step) % _MINUTES_PER_DAY] != state:
            return when.replace(second=0, microsecond=0) + timedelta(minutes=step)
    return None


def lit_run(lit: Sequence[bool], when: datetime) -> tuple[float, float] | None:
    """Where ``when`` lies in its on-period: ``(minutes since it began, minutes until it ends)``, over midnight too.

    ``None`` when the plan is off at ``when`` or never changes (always lit: there is no edge to ramp at). Seconds count, so the
    first value is 0 exactly at the start minute and the second reaches 0 at the end of the last lit minute.
    """
    here = when.hour * 60 + when.minute
    if not lit[here] or all(lit):
        return None
    back = 0
    while lit[(here - back - 1) % _MINUTES_PER_DAY]:
        back += 1
    ahead = 1
    while lit[(here + ahead) % _MINUTES_PER_DAY]:
        ahead += 1
    part = when.second / 60 + when.microsecond / 60_000_000
    return back + part, ahead - part


def lit_windows(lit: Sequence[bool]) -> list[tuple[int, int]]:
    """The on-periods of a daily cycle as ``(start, end)`` minutes, in the order of their start; a period over midnight has
    ``end < start``. Always lit gives ``[(0, 1440)]``; never lit gives ``[]``."""
    if all(lit):
        return [(0, _MINUTES_PER_DAY)]
    if not any(lit):
        return []
    first_dark = lit.index(False)
    found: list[tuple[int, int]] = []
    start: int | None = None
    for i in range(1, _MINUTES_PER_DAY + 1):
        minute = (first_dark + i) % _MINUTES_PER_DAY
        if lit[minute] and start is None:
            start = minute
        elif not lit[minute] and start is not None:
            found.append((start, minute))
            start = None
    return sorted(found)


def window_text(start: int, end: int) -> str:
    """``HH:MM-HH:MM`` of one on-period (minutes of the day; 1440 is written 24:00)."""
    return f"{start // 60:02d}:{start % 60:02d}-{end // 60:02d}:{end % 60:02d}"


def _lit_day_start(lit: Sequence[bool]) -> int:
    """The first lit minute after the longest dark run (the first such run when there are several of equal length)."""
    first = lit.index(True)
    best_end, best_len, run = first, -1, 0
    for i in range(1, _MINUTES_PER_DAY + 1):
        minute = (first + i) % _MINUTES_PER_DAY
        if lit[minute]:
            if run > best_len:
                best_len, best_end = run, minute
            run = 0
        else:
            run += 1
    return best_end


def lit_day_window(lit: Sequence[bool]) -> tuple[int, int] | None:
    """The lit window of a daily cycle as ``(start minute, length in minutes)`` (stage E1): from the first lit minute after the
    longest dark run (the dark phase) to the start of the next dark phase; gaps shorter than the dark phase lie inside it.
    Always lit gives ``(0, 1440)``; never lit gives ``None``."""
    if not any(lit):
        return None
    if all(lit):
        return 0, _MINUTES_PER_DAY
    return _lit_day_start(lit), _MINUTES_PER_DAY - longest_dark_minutes(lit)


@dataclass(frozen=True, slots=True)
class LitDayCap:
    """The lamp minutes of a day after a maximum light duration was applied (stage Q2, ``cap_lit_day``).

    ``changed``: lamp minutes were taken away. ``daylight_minutes``: the span of the natural daylight (``None`` = not known).
    ``daylight_too_long``: the daylight alone is longer than the maximum, so the lamps stay off that day. ``start_moved_to``: the
    minute at which a lamp period now starts because the daylight ends too late for its stored start (``None`` = no start moved).
    """

    lit: list[bool]
    changed: bool
    daylight_minutes: int | None
    daylight_too_long: bool = False
    start_moved_to: int | None = None


def cap_lit_day(lamps: Sequence[bool], daylight: Sequence[bool] | None, max_minutes: int) -> LitDayCap:
    """Shorten the lamp minutes of a day so that the lit day (lamps or daylight) lasts at most ``max_minutes`` (stage Q2).

    The lit day is the day minus its longest uninterrupted dark run, the reading the light zone's dark phase already uses; it
    begins with the first lit minute after that run. Owner decision 2026-11-05: the lamps keep their stored start and switch
    off earlier, so lamp minutes outside the window of ``max_minutes`` from the start of the lit day are taken away. When the
    daylight would then end after that window (lamps that start long before sunrise), the window ends with the daylight
    instead and a lamp period that began earlier starts later (``start_moved_to``): switching off earlier cannot shorten a day
    that the daylight ends. When the daylight alone is longer than ``max_minutes``, the lamps stay off. The cap is a maximum: a
    lit day that is already short enough is returned unchanged and nothing is ever lengthened. ``daylight`` None = not known:
    only the lamp minutes count.
    """
    lit = list(lamps)
    sun = list(daylight) if daylight is not None else [False] * _MINUTES_PER_DAY
    sun_span = _MINUTES_PER_DAY - longest_dark_minutes(sun) if any(sun) else 0
    known = sun_span if daylight is not None else None
    if max_minutes >= _MINUTES_PER_DAY:
        return LitDayCap(lit, False, known)
    if sun_span > max_minutes:
        return LitDayCap([False] * _MINUTES_PER_DAY, any(lit), known, daylight_too_long=True)
    union = [a or b for a, b in zip(lit, sun, strict=True)]
    if not any(union) or _MINUTES_PER_DAY - longest_dark_minutes(union) <= max_minutes:
        return LitDayCap(lit, False, known)
    if all(union):  # no dark minute at all: the day starts at sunrise, else at midnight
        start = next((m for m in range(_MINUTES_PER_DAY) if sun[m] and not sun[m - 1]), 0)
    else:
        start = _lit_day_start(union)
    if any(sun):
        sun_end = max(i for i in range(_MINUTES_PER_DAY) if sun[(start + i) % _MINUTES_PER_DAY]) + 1
        start = (start + max(0, sun_end - max_minutes)) % _MINUTES_PER_DAY
    keep = [False] * _MINUTES_PER_DAY
    for i in range(max_minutes):
        keep[(start + i) % _MINUTES_PER_DAY] = True
    capped = [a and b for a, b in zip(lit, keep, strict=True)]
    moved = start if capped[start] and lit[start - 1] else None
    return LitDayCap(capped, capped != lit, known, start_moved_to=moved)


def zone_lit_minutes(plans: Iterable[ControlPlan], zone: LightZone) -> list[bool] | None:
    """The lit minutes of the schedule plan of a light zone, or ``None`` when the zone has no single usable schedule.

    The plan is the one the zone names, else the only active plan that targets the zone. A plan that is not a schedule, has no
    window or has a window with equal start and end is not usable (nothing is guessed).
    """
    active = [p for p in plans if not p.archived]
    candidates = [p for p in active if p.id == zone.control_plan_id] if zone.control_plan_id else [
        p for p in active if p.target_kind is ControlTargetKind.LIGHT_ZONE and p.target_id == zone.id
    ]
    if len(candidates) != 1 or candidates[0].kind is not PlanKind.SCHEDULE:
        return None
    windows = candidates[0].time_windows
    if not windows or any(w.start_minute == w.end_minute for w in windows):
        return None
    return lit_minutes((w.start_minute, w.end_minute) for w in windows)


# ---- inputs ----------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EntityReading:
    """What Home Assistant says about one entity: ``state`` None = no such entity."""

    entity_id: str
    state: str | None
    brightness_pct: float | None = None  # 0..100; None = not reported


@dataclass(frozen=True, slots=True)
class PlanReading:
    """The answer of module E for one light at one time: ``allows_control`` is the Result rule (valid or estimated)."""

    allows_control: bool
    on: bool | None = None
    dim_percent: float | None = None
    causes: tuple[str, ...] = ()
    next_change: datetime | None = None
    #: Stage LC2: where the moment lies in the on-period (``lit_run``); ``None`` = off, or always on.
    since_on_minutes: float | None = None
    until_off_minutes: float | None = None
    #: Stage LC2: the dimming profile of the light zone (``None`` = none set, or the light is in no zone).
    dimming: DimmingProfile | None = None
    #: Stage E1: whether the moment lies inside the lit window of the day (the day minus its dark phase, ``lit_day_window``;
    #: ``None`` = no usable schedule) and the level of the plan when on (``None`` = not known: a dimmable light without a level).
    in_window: bool | None = None
    on_dim_percent: float | None = None


@dataclass(frozen=True, slots=True)
class FollowPlan:
    """Stage E1: what the EMHASS plan of the light's zone says now (``core/emhass.follow_plan``). ``fresh`` False = do not follow
    (``note`` says why; the stored schedule applies); ``power_w`` the planned power of the step that contains now; ``next_change``
    the start of the next step whose on/off differs (``None`` = not within the plan)."""

    fresh: bool
    note: Note
    power_w: float | None = None
    next_change: datetime | None = None


@dataclass(frozen=True, slots=True)
class ZonePlanting:
    """A planting that stands in a slot of the light zone now, with the key of its current phase (``None`` = not known)."""

    planting_id: str
    crop_id: str
    phase_id: str | None


@dataclass(frozen=True, slots=True)
class ApprovalGrant:
    """A granted, not revoked control approval of a light zone: crop and phase (``None`` = every phase of the crop)."""

    zone_id: str
    crop_id: str
    phase_id: str | None


@dataclass(frozen=True, slots=True)
class LightInput:
    """One grow light with everything the decision needs; ``zone_id`` None = in no light zone."""

    light_id: str
    name: str
    entity_id: str
    zone_id: str | None
    dimmable: bool
    plan: PlanReading
    main: EntityReading | None
    dim_entity_id: str | None = None
    dim: EntityReading | None = None
    last_switch_at: datetime | None = None  # last call to one of its entities (from the log)
    min_dim_percent: float | None = None  # lowest level the device dims to (stage D3); the ramp starts and ends there
    #: Stage E1: the EMHASS plan of the light's zone while the zone's follow mode is on (``None`` = follow mode off).
    emhass: FollowPlan | None = None


@dataclass(frozen=True, slots=True)
class Environment:
    """What is the same for all lights of a greenhouse at one moment.

    Stage LC2: ``lock_circuits`` maps a lock entity to the circuits it is configured on, ``zone_circuits`` a light zone to the
    circuits of its spots (only zones whose relation is known, see ``zone_circuit_ids``). ``approvals`` are the granted approvals
    of the light zones, ``zone_plantings`` the plantings standing in each zone now with their phase.
    """

    now: datetime
    release_on: bool
    demo_world: bool
    simulation_mode: bool
    module_enabled: bool
    locks: tuple[EntityReading, ...] = ()  # every maintenance lock entity of the greenhouse
    approvals: tuple[ApprovalGrant, ...] = ()
    zone_plantings: Mapping[str, tuple[ZonePlanting, ...]] = field(default_factory=dict)
    lock_circuits: Mapping[str, frozenset[str]] = field(default_factory=dict)
    zone_circuits: Mapping[str, frozenset[str]] = field(default_factory=dict)
    min_interval: timedelta = MIN_SWITCH_INTERVAL


# ---- decision --------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Action:
    """One call the executor would send: ``light.turn_on`` / ``switch.turn_off`` ... on one entity."""

    domain: str
    service: str  # turn_on | turn_off
    entity_id: str
    brightness_pct: float | None = None
    from_state: str | None = None
    reason: Note = field(default_factory=lambda: note("light_control.reason_plan_on"))

    @property
    def to_state(self) -> str:
        """``on`` or ``off``."""
        return "on" if self.service == "turn_on" else "off"


@dataclass(frozen=True, slots=True)
class LightDecision:
    """The decision for one light: the calls to send now (empty = nothing), why not, and the state of things."""

    light_id: str
    name: str
    entity_id: str
    zone_id: str | None
    actions: tuple[Action, ...]
    block_codes: tuple[str, ...]
    blocks: tuple[Note, ...]
    desired_on: bool | None
    desired_dim_percent: float | None
    current_on: bool | None
    current_dim_percent: float | None
    in_sync: bool
    deferred_until: datetime | None  # a change is due but the minimum interval holds it back
    next_change: datetime | None
    status: Note | None = None  # "in the planned state" or "held back by the minimum interval"; None while blocked or acting
    ramp: Note | None = None  # stage LC2: the ramp of the dimming profile now, or why it is not carried out; None = no profile
    emhass: Note | None = None  # stage E1: the EMHASS plan is followed, or why the stored schedule applies; None = follow mode off


def environment_blocks(env: Environment) -> list[tuple[str, Note]]:
    """The reasons that block every light of the greenhouse: release, world, simulation, module.

    The maintenance locks are per light zone since stage LC2 (``lock_blocks``), so they are not listed here.
    """
    found: list[tuple[str, Note]] = []
    if not env.release_on:
        found.append(("release_off", note("light_control.blocked_release_off")))
    if env.demo_world:
        found.append(("demo_world", note("light_control.blocked_demo_world")))
    if env.simulation_mode:
        found.append(("simulation_mode", note("light_control.blocked_simulation_mode")))
    if not env.module_enabled:
        found.append(("module_disabled", note("light_control.blocked_module_disabled")))
    return found


# ---- stage LC2: maintenance lock per light zone ------------------------------------------------------------------------------


def zone_circuit_ids(spots: Iterable[tuple[str | None, str | None]], zone_id: str) -> frozenset[str] | None:
    """The circuits a light zone stands on, from its spots given as ``(light zone id, circuit id)`` (active spots only).

    ``None`` = not known: the zone has no spot, or a spot of the zone is on no circuit (it may be a circuit that was not entered
    yet). Then every lock of the greenhouse applies to the zone (conservative, as before stage LC2).
    """
    circuits = [circuit for zone, circuit in spots if zone == zone_id]
    if not circuits or any(not c for c in circuits):
        return None
    return frozenset(c for c in circuits if c)


def lock_blocks(env: Environment, zone_id: str | None) -> list[tuple[str, Note]]:
    """The maintenance locks that block the lights of a zone: a lock that is on, unavailable or missing.

    A lock applies to the zone when one of its circuits is a circuit of the zone. It applies to every zone when the circuits of the
    lock are not known (``lock_circuits`` has no entry), when the circuits of the zone are not known (``zone_circuits`` has no
    entry) or when the light is in no zone. Without a relation nothing is assumed: the lock blocks.
    """
    zone_circuits = env.zone_circuits.get(zone_id) if zone_id is not None else None
    found: list[tuple[str, Note]] = []
    for lock in env.locks:
        circuits = env.lock_circuits.get(lock.entity_id)
        if zone_circuits is not None and circuits is not None and not (circuits & zone_circuits):
            continue
        if lock.state is None or lock.state in _UNAVAILABLE:
            found.append(("maintenance_lock_unknown", note("light_control.blocked_maintenance_lock_unknown", entity=lock.entity_id)))
        elif lock.state != "off":
            found.append(("maintenance_lock", note("light_control.blocked_maintenance_lock", entity=lock.entity_id)))
    return found


# ---- stage LC2: approval per crop and phase ----------------------------------------------------------------------------------


def _covers(grant: ApprovalGrant, planting: ZonePlanting) -> bool:
    # An approval without a phase is for the whole crop (like a register value without a phase, ``core/approval._applies``).
    # Stage A1: the one rule shared with the proposal labels (``core/approval.covers_crop_phase``).
    return covers_crop_phase(grant.crop_id, grant.phase_id, planting.crop_id, planting.phase_id)


def approval_blocks(zone_id: str, plantings: Sequence[ZonePlanting], grants: Iterable[ApprovalGrant]) -> list[tuple[str, Note]]:
    """Why the granted approvals of a zone do not allow switching it; empty = every planting of the zone is covered.

    An approval covers a planting when it names the planting's crop and its current phase, or the crop without a phase (every
    phase). A planting whose phase is not known is covered only by an approval without a phase. A zone without any granted
    approval gives ``no_approval``. A zone without an active planting gives ``no_active_planting``: the approval is a decision for
    a crop and a phase, and with no crop in the zone nothing could be matched, so nothing is switched (conservative reading; the
    lamps of an empty zone stay as they are). One reason per crop and phase that no approval covers.
    """
    mine = [g for g in grants if g.zone_id == zone_id]
    if not mine:
        return [("no_approval", note("light_control.blocked_no_approval", zone=zone_id))]
    if not plantings:
        return [("no_active_planting", note("light_control.blocked_no_active_planting", zone=zone_id))]
    found: list[tuple[str, Note]] = []
    seen: set[tuple[str, str | None]] = set()
    for planting in plantings:
        key = (planting.crop_id, planting.phase_id)
        if key in seen or any(_covers(g, planting) for g in mine):
            continue
        seen.add(key)
        if planting.phase_id is None:
            found.append(("approval_not_matching", note("light_control.blocked_approval_phase_unknown", zone=zone_id, crop=planting.crop_id)))
        else:
            found.append((
                "approval_not_matching",
                note("light_control.blocked_approval_not_matching", zone=zone_id, crop=planting.crop_id, phase=planting.phase_id),
            ))  # fmt: skip
    return found


# ---- stage LC2: sunrise and sunset ramp ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ramp:
    """The level the dimming profile sets now (``level`` None = the profile does not change the level) and a note on it."""

    level: float | None
    note: Note | None
    reason: Note | None = None  # the reason of a call that sets this level


def _custom_level(points: Sequence[tuple[float, float]], since: float) -> float:
    if since <= points[0][0]:
        return points[0][1]
    for (m0, l0), (m1, l1) in zip(points, points[1:], strict=False):
        if since <= m1:
            return l0 if m1 == m0 else l0 + (l1 - l0) * (since - m0) / (m1 - m0)
    return points[-1][1]


def ramp_level(
    profile: DimmingProfile | None, since: float | None, until: float | None, target: float | None, minimum: float | None
) -> Ramp:
    """The level of a dimmable light under the dimming profile of its zone, ``since``/``until`` minutes into/before the end of
    the on-period (``lit_run``), ``target`` the level of the schedule and ``minimum`` the light's minimum dim level.

    Literal reading of ``DimmingProfile`` (the model gives no more):

    - ``SUNRISE_SIMULATION`` with ``ramp_minutes`` R: the level rises in a straight line from the minimum to the schedule's level
      in the first R minutes of the on-period (sunrise) and falls the same way to the minimum in the last R minutes (sunset);
      where both overlap (an on-period shorter than 2 R) the lower one counts. The light is switched off at the end of the
      period as before. Without R (None or not above 0), without a minimum, or with a minimum not below the schedule's level
      there is no ramp: the note says why and the light switches at the edges as before (never an invented minimum).
    - ``CUSTOM``: the points are levels (percent) at minutes after the start of the on-period; between two points the level
      runs in a straight line, before the first point the first level holds and after the last point the last level holds to
      the end of the period (the model has no sunset part for it). A point outside the minimum to 100 percent gives no ramp.
    - ``NONE`` or no profile: nothing (``Ramp(None, None)``).
    """
    if profile is None or profile.kind is DimmingKind.NONE or target is None or since is None or until is None:
        return Ramp(None, None)
    if profile.kind is DimmingKind.CUSTOM:
        points = sorted((float(p.minute), float(p.level_percent)) for p in profile.points)
        if not points:
            return Ramp(None, note("light_control.ramp_profile_incomplete"))
        low = minimum if minimum is not None else 0.0
        if any(not low <= level <= 100 for _, level in points):  # noqa: PLR2004
            return Ramp(None, note("light_control.ramp_point_outside", minimum=low))
        level = round(_custom_level(points, since), 1)
        return Ramp(level, note("light_control.ramp_custom", dim=level), note("light_control.reason_ramp_custom", dim=level))
    minutes = profile.ramp_minutes
    if minutes is None or minutes <= 0:
        return Ramp(None, note("light_control.ramp_profile_incomplete"))
    if minimum is None:
        return Ramp(None, note("light_control.ramp_needs_minimum"))
    if minimum >= target:
        return Ramp(None, note("light_control.ramp_minimum_not_below", minimum=minimum, dim=target))
    rise, fall = since / minutes, until / minutes
    share = min(1.0, rise, fall)
    if share >= 1.0:
        return Ramp(None, note("light_control.ramp_outside", minutes=minutes))
    level = round(minimum + (target - minimum) * max(0.0, share), 1)
    if rise <= fall:
        return Ramp(level, note("light_control.ramp_sunrise", dim=level, minutes=minutes), note("light_control.reason_ramp_sunrise", dim=level))
    return Ramp(level, note("light_control.ramp_sunset", dim=level, minutes=minutes), note("light_control.reason_ramp_sunset", dim=level))


# ---- stage LC2: the size of the switch log -----------------------------------------------------------------------------------


def log_to_archive(
    events: Iterable[LightSwitchEvent], keep_newest: int = LOG_KEEP_NEWEST, batch: int = LOG_ARCHIVE_BATCH,
    key: Callable[[LightSwitchEvent], str] | None = None,
) -> list[LightSwitchEvent]:
    """The lines of the switch log to move from the entry store into the log archive (oldest first); empty = nothing to move.

    Nothing moves until the log holds more than ``keep_newest + batch`` lines; then all but the newest ``keep_newest`` move. The
    newest line of every grow light always stays, so the minimum interval (``last_switches`` reads the entry store) never loses
    its reference. Lines are ordered by time, lines without a time count as the oldest; equal times keep the order of the log.
    ``key`` names the device of a line (default: the grow light; stage E2 passes the heater key of a ``HeaterSwitchEvent``).
    """
    device = key or (lambda event: event.grow_light_id)
    lines = list(events)
    if len(lines) <= keep_newest + batch:
        return []
    order = sorted(range(len(lines)), key=lambda i: (lines[i].at is not None, lines[i].at or datetime.min, i))
    newest: dict[str, int] = {}
    for i in order:
        newest[device(lines[i])] = i  # the last one in time order wins
    keep = set(order[-keep_newest:]) if keep_newest > 0 else set()
    keep |= set(newest.values())
    return [lines[i] for i in order if i not in keep]


def failure_note(error: object) -> Note:
    """The log line of a call that Home Assistant refused."""
    return note("light_control.call_failed", error=str(error))


def _domain(entity_id: str) -> str:
    return entity_id.partition(".")[0]


def _entity_blocks(reading: EntityReading | None, entity_id: str) -> list[tuple[str, Note]]:
    if not entity_id:
        return [("entity_not_assigned", note("light_control.blocked_entity_not_assigned"))]
    if _domain(entity_id) not in _SWITCHABLE_DOMAINS:
        return [("entity_domain", note("light_control.blocked_entity_domain", entity=entity_id))]
    if reading is None or reading.state is None:
        return [("entity_missing", note("light_control.blocked_entity_missing", entity=entity_id))]
    if reading.state in _UNAVAILABLE:
        return [("entity_unavailable", note("light_control.blocked_entity_unavailable", entity=entity_id, state=reading.state))]
    return []


def decide_light(env: Environment, light: LightInput) -> LightDecision:
    """Decide what the executor does for one light now. Pure; the result carries the block reasons in the order of the rules."""
    found = environment_blocks(env)
    found += lock_blocks(env, light.zone_id)
    if light.zone_id is None:
        found.append(("no_light_zone", note("light_control.blocked_no_light_zone")))
    else:
        found += approval_blocks(light.zone_id, env.zone_plantings.get(light.zone_id, ()), env.approvals)
    found += _entity_blocks(light.main, light.entity_id)
    separate_dim = bool(light.dim_entity_id) and light.dim_entity_id != light.entity_id
    if separate_dim and light.dimmable:
        found += _entity_blocks(light.dim, light.dim_entity_id or "")
    plan = light.plan
    if not plan.allows_control or plan.on is None:
        cause = list(plan.causes) or "-"  # the causes stay notes, so that the panel translates them
        found.append(("plan_not_decided", note("light_control.blocked_plan_not_decided", cause=cause)))

    desired_on = plan.on if plan.allows_control else None
    dim_target = plan.dim_percent if (desired_on and light.dimmable and plan.allows_control) else None
    # Stage E1: the follow mode of the zone. Order of precedence: plant protection (the lit window of the day, never the dark
    # phase), then the maintenance lock, then the release and the approvals (all block reasons above, they stop every call), then
    # the EMHASS plan, then the stored schedule. A plan that cannot be followed leaves the stored schedule in force, with a note.
    following, emhass_note = _follow(light, plan)
    next_at = plan.next_change
    if following and light.emhass is not None and light.emhass.power_w is not None:
        desired_on = bool(plan.in_window) and light.emhass.power_w > 0
        dim_target = plan.on_dim_percent if (desired_on and light.dimmable) else None
        if light.emhass.next_change is not None and (next_at is None or light.emhass.next_change < next_at):
            next_at = light.emhass.next_change
    # Dimming goes through a light entity only: the entity itself, or a separate light entity named as the dim entity.
    dim_entity = (light.dim_entity_id if separate_dim else light.entity_id) if light.dimmable else None
    can_dim = dim_entity is not None and _domain(dim_entity) == "light"
    if dim_target is not None and not can_dim and dim_target < 100:  # noqa: PLR2004
        found.append(("dim_entity_not_a_light", note("light_control.blocked_dim_entity", dim=dim_target, entity=dim_entity or light.entity_id)))
    # Stage LC2: the ramp of the zone's dimming profile, for a light that can be dimmed through a light entity only. A light that is
    # not dimmable ignores it (it switches at the edges as before); a dimmable light whose dim entity is not a light keeps its old
    # behaviour too (the check above stays on the schedule's level, so the ramp never makes it flip between blocked and free).
    ramp = Ramp(None, None)
    if following:
        pass  # stage E1: no sunrise or sunset ramp while the zone follows EMHASS (the plan's steps are the edges)
    elif light.dimmable and plan.dimming is not None and plan.dimming.kind is not DimmingKind.NONE:
        if not can_dim:
            ramp = Ramp(None, note("light_control.ramp_needs_light_entity"))
        elif dim_target is not None:
            ramp = ramp_level(plan.dimming, plan.since_on_minutes, plan.until_off_minutes, dim_target, light.min_dim_percent)
    if ramp.level is not None:
        dim_target = ramp.level

    current_on = None if light.main is None or light.main.state in (None, *_UNAVAILABLE) else light.main.state == "on"
    dim_reading = light.dim if separate_dim and light.dimmable else light.main
    current_dim = dim_reading.brightness_pct if dim_reading is not None else None
    codes = tuple(code for code, _ in found)
    blocks = tuple(n for _, n in found)

    reasons = _emhass_reasons(light) if following else (None, None)
    wanted = _wanted_calls(
        light, desired_on, dim_target, can_dim, separate_dim, dim_entity, current_on, current_dim, ramp.reason, *reasons
    ) if not codes else []  # fmt: skip
    in_sync = not codes and not wanted
    deferred_until = None
    actions: tuple[Action, ...] = ()
    if wanted:
        if light.last_switch_at is not None and env.now - light.last_switch_at < env.min_interval:
            deferred_until = light.last_switch_at + env.min_interval
        else:
            actions = tuple(wanted)
    status = (
        note("light_control.in_sync") if in_sync
        else note("light_control.deferred_min_interval", until=deferred_until) if deferred_until is not None
        else None
    )
    return LightDecision(
        light_id=light.light_id, name=light.name, entity_id=light.entity_id, zone_id=light.zone_id, actions=actions,
        block_codes=codes, blocks=blocks, desired_on=desired_on, desired_dim_percent=dim_target, current_on=current_on,
        current_dim_percent=current_dim, in_sync=in_sync, deferred_until=deferred_until, next_change=next_at, status=status,
        ramp=ramp.note, emhass=emhass_note,
    )  # fmt: skip


def _follow(light: LightInput, plan: PlanReading) -> tuple[bool, Note | None]:
    """Stage E1: whether the light follows the EMHASS plan of its zone now, and the note on it (``None`` = follow mode off)."""
    follow = light.emhass
    if follow is None:
        return False, None
    if not plan.allows_control or plan.on is None:
        return False, None  # the plan gives no decision: blocked anyway (plan_not_decided)
    if not follow.fresh:
        return False, note("light_control.emhass_schedule_applies", cause=follow.note)
    if plan.in_window is None or follow.power_w is None:
        return False, note("light_control.emhass_schedule_applies", cause=note("light_control.emhass_no_window"))
    if plan.in_window and follow.power_w > 0 and light.dimmable and plan.on_dim_percent is None:
        return False, note("light_control.emhass_schedule_applies", cause=note("light_control.emhass_no_level"))
    if not plan.in_window:
        return True, note("light_control.emhass_outside_window", power=round(follow.power_w, 1))
    return True, follow.note


def _emhass_reasons(light: LightInput) -> tuple[Note | None, Note | None]:
    power = round(light.emhass.power_w or 0.0, 1) if light.emhass is not None else 0.0
    return note("light_control.reason_emhass_on", power=power), note("light_control.reason_emhass_off")


def _wanted_calls(
    light: LightInput, desired_on: bool | None, dim_target: float | None, can_dim: bool, separate_dim: bool,
    dim_entity: str | None, current_on: bool | None, current_dim: float | None, ramp_reason: Note | None = None,
    on_reason: Note | None = None, off_reason: Note | None = None,
) -> list[Action]:  # fmt: skip
    """The calls that bring the entities to the planned state (empty when they are there already). ``on_reason`` and
    ``off_reason`` replace the schedule's reasons (stage E1: the EMHASS plan)."""
    if desired_on is None or current_on is None:
        return []
    main_domain = _domain(light.entity_id)
    if not desired_on:
        if not current_on:
            return []
        return [Action(main_domain, "turn_off", light.entity_id, None, "on", off_reason or note("light_control.reason_plan_off"))]
    calls: list[Action] = []
    level = dim_target if (dim_target is not None and can_dim) else None
    dim_reason = (ramp_reason or on_reason or note("light_control.reason_plan_dim", dim=level)) if level is not None else None
    # a level the entity does not report cannot be compared: it is set when the light is switched on, not corrected afterwards
    level_off = level is not None and current_dim is not None and abs(current_dim - level) > DIM_TOLERANCE_PCT
    if separate_dim and level is not None and dim_entity:
        if not current_on:
            calls.append(Action(main_domain, "turn_on", light.entity_id, None, "off", on_reason or note("light_control.reason_plan_on")))
        if not current_on or level_off:
            calls.append(Action("light", "turn_on", dim_entity, level, "on" if current_on else "off", dim_reason))  # type: ignore[arg-type]
        return calls
    if not current_on:
        reason = dim_reason if dim_reason is not None else (on_reason or note("light_control.reason_plan_on"))
        return [Action(main_domain, "turn_on", light.entity_id, level, "off", reason)]
    if level_off:
        return [Action(main_domain, "turn_on", light.entity_id, level, "on", dim_reason)]  # type: ignore[arg-type]
    return []

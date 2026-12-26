"""Heater control (stage E2): what the executor of an electric heater may do, decided without Home Assistant.

This module only DECIDES; the one module that sends the calls is ``ha/heater_control.py``. Nothing here switches anything.

The executor may act only when ALL of these hold (each missing one is a keyed block reason, never an exception):

1. the release switch of the heater control of the greenhouse is on (option ``heater_control_release``, default off; separate from
   the release of the light control, so releasing the lamps never releases a heater);
2. granted control approvals of the heater (target kind ``heater``, target id = the heater key) cover every planting standing in the
   greenhouse in its current phase; a greenhouse without a planting is never covered (conservative, like an empty light zone);
3. the world is the real one (not the demo world, the simulation mode is off) and module L is switched on;
4. no maintenance lock of the greenhouse is on or unknown (a heater has no relation to a circuit, so every lock applies);
5. the heat source is marked as available (stage AV switch);
6. the control entity is chosen, is a ``switch`` or a ``climate`` entity, exists and is available;
7. the temperature (the heater's start temperature sensor) and the minimum of the band are known.

Then, in this order: frost protection is hard and first (below the frost limit plus ``FROST_MARGIN_K`` the heater is on whatever the
plan says, also within the minimum interval); above the maximum it is off; with the follow mode on and a fresh EMHASS plan it is on in a
step whose planned power is above 0, else off; otherwise the fallback rule: on below the minimum, off from the minimum plus
``FALLBACK_HYSTERESIS_K`` (never above the maximum), the state kept in between. A ``switch`` is switched with ``turn_on`` /
``turn_off``; a ``climate`` entity gets ``set_hvac_mode`` ``heat`` / ``off`` (its own set temperature still applies inside the device:
the integration only allows or stops heating). It switches only when the desired state differs from the current one and not within
``MIN_SWITCH_INTERVAL`` of the last switch of the same heater (except the frost rule).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .approval import covers_crop_phase
from .emhass_heater import FALLBACK_HYSTERESIS_K
from .light_control import MIN_SWITCH_INTERVAL, ApprovalGrant, EntityReading, FollowPlan, ZonePlanting
from .texts import Note, note

__all__ = [
    "CONTROL_DOMAINS",
    "HeaterAction",
    "HeaterDecision",
    "HeaterEnvironment",
    "HeaterInput",
    "approval_blocks",
    "current_on",
    "decide_heater",
    "failure_note",
]

#: The domains a heater control entity may have.
CONTROL_DOMAINS = ("switch", "climate")
_UNAVAILABLE = ("unavailable", "unknown")


@dataclass(frozen=True, slots=True)
class HeaterEnvironment:
    """What is the same for all heaters of a greenhouse at one moment (``approvals``: grants with the heater key as ``zone_id``)."""

    now: datetime
    release_on: bool
    demo_world: bool
    simulation_mode: bool
    module_enabled: bool
    locks: tuple[EntityReading, ...] = ()
    approvals: tuple[ApprovalGrant, ...] = ()
    plantings: tuple[ZonePlanting, ...] = ()
    min_interval: timedelta = MIN_SWITCH_INTERVAL


@dataclass(frozen=True, slots=True)
class HeaterInput:
    """One heater with everything the decision needs. Temperatures in degC; ``None`` = not known."""

    key: str
    name: str
    control_entity_id: str | None
    control: EntityReading | None
    available: bool
    temperature: float | None
    frost_floor: float | None  # the frost limit plus the margin; None = no frost limit known
    minimum: float | None
    maximum: float | None
    emhass: FollowPlan | None = None  # None = follow mode off
    last_switch_at: datetime | None = None
    available_note: Note | None = None
    hysteresis: float = FALLBACK_HYSTERESIS_K


@dataclass(frozen=True, slots=True)
class HeaterAction:
    """One call the executor would send: ``switch.turn_on`` / ``switch.turn_off`` or ``climate.set_hvac_mode`` with ``hvac_mode``."""

    domain: str
    service: str
    entity_id: str
    to_state: str  # on | off
    from_state: str | None = None
    hvac_mode: str | None = None
    reason: Note = field(default_factory=lambda: note("heater_control.reason_plan_off"))

    def payload(self) -> dict[str, str]:
        """The service data of the call."""
        data = {"entity_id": self.entity_id}
        if self.hvac_mode is not None:
            data["hvac_mode"] = self.hvac_mode
        return data


@dataclass(frozen=True, slots=True)
class HeaterDecision:
    """The decision for one heater: the calls to send now (empty = nothing), why not, and the state of things.

    ``rule``: ``frost``, ``maximum``, ``plan`` or ``fallback`` (``None`` while blocked).
    """

    key: str
    name: str
    entity_id: str | None
    actions: tuple[HeaterAction, ...]
    block_codes: tuple[str, ...]
    blocks: tuple[Note, ...]
    desired_on: bool | None
    current_on: bool | None
    in_sync: bool
    deferred_until: datetime | None
    rule: str | None
    status: Note | None = None
    emhass: Note | None = None  # the plan is followed, or why not; None = follow mode off
    next_change: datetime | None = None


def failure_note(error: object) -> Note:
    """The log line of a call that Home Assistant refused."""
    return note("heater_control.call_failed", error=str(error))


def current_on(entity_id: str | None, reading: EntityReading | None) -> bool | None:
    """Whether the heater is on now: a switch ``on``; a climate entity in any hvac mode other than ``off`` (it may heat). ``None`` =
    not known."""
    if not entity_id or reading is None or reading.state is None or reading.state in _UNAVAILABLE:
        return None
    if entity_id.startswith("climate."):
        return reading.state != "off"
    if reading.state in ("on", "off"):
        return reading.state == "on"
    return None


def approval_blocks(
    key: str, plantings: Sequence[ZonePlanting], grants: Iterable[ApprovalGrant], name: str | None = None
) -> list[tuple[str, Note]]:
    """Why the granted approvals of a heater do not allow switching it; empty = every planting of the greenhouse is covered."""
    mine = [g for g in grants if g.zone_id == key]
    if not mine:
        return [("no_approval", note("heater_control.blocked_no_approval", heater=name or key))]
    if not plantings:
        return [("no_active_planting", note("heater_control.blocked_no_active_planting"))]
    found: list[tuple[str, Note]] = []
    seen: set[tuple[str, str | None]] = set()
    for planting in plantings:
        pair = (planting.crop_id, planting.phase_id)
        if pair in seen or any(covers_crop_phase(g.crop_id, g.phase_id, planting.crop_id, planting.phase_id) for g in mine):
            continue
        seen.add(pair)
        found.append(("approval_not_matching", note("heater_control.blocked_approval_not_matching", crop=planting.crop_id, phase=planting.phase_id or "-")))
    return found


def _blocks(env: HeaterEnvironment, item: HeaterInput) -> list[tuple[str, Note]]:
    found: list[tuple[str, Note]] = []
    if not env.release_on:
        found.append(("release_off", note("heater_control.blocked_release_off")))
    if env.demo_world:
        found.append(("demo_world", note("light_control.blocked_demo_world")))
    if env.simulation_mode:
        found.append(("simulation_mode", note("light_control.blocked_simulation_mode")))
    if not env.module_enabled:
        found.append(("module_disabled", note("heater_control.blocked_module_disabled")))
    for lock in env.locks:
        if lock.state is None or lock.state in _UNAVAILABLE:
            found.append(("maintenance_lock_unknown", note("light_control.blocked_maintenance_lock_unknown", entity=lock.entity_id)))
        elif lock.state != "off":
            found.append(("maintenance_lock", note("light_control.blocked_maintenance_lock", entity=lock.entity_id)))
    found += approval_blocks(item.key, env.plantings, env.approvals, item.name)
    if not item.available:
        found.append(("not_available", item.available_note or note("heater_control.blocked_not_available")))
    entity = item.control_entity_id
    if not entity:
        found.append(("entity_not_assigned", note("heater_control.blocked_entity_not_assigned")))
    elif entity.partition(".")[0] not in CONTROL_DOMAINS:
        found.append(("entity_domain", note("heater_control.blocked_entity_domain", entity=entity)))
    elif item.control is None or item.control.state is None:
        found.append(("entity_missing", note("light_control.blocked_entity_missing", entity=entity)))
    elif item.control.state in _UNAVAILABLE:
        found.append(("entity_unavailable", note("light_control.blocked_entity_unavailable", entity=entity, state=item.control.state)))
    if item.temperature is None:
        found.append(("temperature_unknown", note("heater_control.blocked_temperature_unknown")))
    if item.minimum is None:
        found.append(("limits_unknown", note("heater_control.blocked_limits_unknown")))
    return found


def _desired(item: HeaterInput, now_on: bool | None) -> tuple[bool | None, str | None, Note | None, Note | None]:
    """The wanted state, the rule, the reason of a call and the note on the plan (``None`` = follow mode off)."""
    temp = item.temperature
    plan = item.emhass
    plan_note: Note | None = None
    if plan is not None:
        plan_note = plan.note if plan.fresh else note("heater_control.emhass_fallback_applies", cause=plan.note)
    if temp is None or item.minimum is None:
        return None, None, None, plan_note
    if item.frost_floor is not None and temp < item.frost_floor:
        return True, "frost", note("heater_control.reason_frost", temperature=round(temp, 2), floor=round(item.frost_floor, 2)), plan_note
    if item.maximum is not None and temp > item.maximum:
        return False, "maximum", note("heater_control.reason_maximum", temperature=round(temp, 2), maximum=round(item.maximum, 2)), plan_note
    if plan is not None and plan.fresh and plan.power_w is not None:
        if plan.power_w > 0:
            return True, "plan", note("heater_control.reason_plan_on", power=round(plan.power_w, 1)), plan_note
        return False, "plan", note("heater_control.reason_plan_off"), plan_note
    off_at = item.minimum + item.hysteresis
    if item.maximum is not None:
        off_at = min(off_at, item.maximum)
    if temp < item.minimum:
        return True, "fallback", note("heater_control.reason_fallback_on", temperature=round(temp, 2), minimum=round(item.minimum, 2)), plan_note
    if temp >= off_at:
        return False, "fallback", note("heater_control.reason_fallback_off", temperature=round(temp, 2), off_at=round(off_at, 2)), plan_note
    return now_on, "fallback", None, plan_note  # inside the hysteresis: the state is kept


def _action(item: HeaterInput, on: bool, now_on: bool, reason: Note) -> HeaterAction | None:
    entity = item.control_entity_id or ""
    state = item.control.state if item.control is not None else None
    if entity.startswith("climate."):
        wanted = "heat" if on else "off"
        if state == wanted:
            return None
        return HeaterAction("climate", "set_hvac_mode", entity, "on" if on else "off", "on" if now_on else "off", wanted, reason)
    if on == now_on:
        return None
    return HeaterAction("switch", "turn_on" if on else "turn_off", entity, "on" if on else "off", "on" if now_on else "off", None, reason)


def decide_heater(env: HeaterEnvironment, item: HeaterInput) -> HeaterDecision:
    """Decide what the executor does for one heater now. Pure; the result carries the block reasons in the order of the rules."""
    found = _blocks(env, item)
    codes = tuple(code for code, _ in found)
    blocks = tuple(n for _, n in found)
    now_on = current_on(item.control_entity_id, item.control)
    desired, rule, reason, plan_note = _desired(item, now_on)
    next_at = item.emhass.next_change if item.emhass is not None and item.emhass.fresh and rule == "plan" else None
    action = None
    if not codes and desired is not None and now_on is not None and reason is not None:
        action = _action(item, desired, now_on, reason)
    in_sync = not codes and action is None
    deferred_until = None
    actions: tuple[HeaterAction, ...] = ()
    if action is not None:
        frost = rule == "frost" and desired
        if not frost and item.last_switch_at is not None and env.now - item.last_switch_at < env.min_interval:
            deferred_until = item.last_switch_at + env.min_interval
        else:
            actions = (action,)
    status = (
        note("heater_control.in_sync") if in_sync
        else note("light_control.deferred_min_interval", until=deferred_until) if deferred_until is not None
        else None
    )
    return HeaterDecision(
        key=item.key, name=item.name, entity_id=item.control_entity_id, actions=actions, block_codes=codes, blocks=blocks,
        desired_on=desired, current_on=now_on, in_sync=in_sync, deferred_until=deferred_until,
        rule=rule, status=status, emhass=plan_note, next_change=next_at,
    )  # fmt: skip

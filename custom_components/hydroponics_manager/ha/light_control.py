"""The light control executor (stage LC, package 8, module E): the one place that switches grow lights.

This is the ONLY module of the integration that may call ``light.turn_on``, ``light.turn_off``, ``switch.turn_on`` or
``switch.turn_off`` (a static test enforces it). What it may do is decided by the pure ``core/light_control.py``; here the world
is read (states, options, approvals), the calls are sent and every call is written to the append-only log
(``LightSwitchEvent``).

It acts only when the release switch (option ``light_control_release``, default off, read again at every run) is on, granted
control approvals of the light zone cover every planting standing in it in its current phase (stage LC2), the world is the real
one (never the demo world, never in simulation mode), no maintenance lock of a circuit of the zone is on (a lock whose relation is
not known counts for every zone), and the entity exists and is available. Otherwise it does nothing and the decision says why. It
runs on the schedule boundaries of the light plans (stage E1: and of the EMHASS plan steps of a zone in follow mode) and every
``RECONCILE_MINUTES``; it switches only when the desired state
differs from the current one and not within the minimum interval after the last switch of the same entity. A step of a sunrise or
sunset ramp is sent at these runs too, so a ramp never sends more often than the minimum interval allows.

The log keeps the newest ``LOG_KEEP_NEWEST`` lines in the entry store; older lines move into the log archive of the entry (its
own store, ``log_archive_key``), never deleted; the export written when the entry is removed includes it (stage LC2).

The release switch is never changed by this module or by any service: only the options flow changes it, by the owner's own act.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_time, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import CONF_DEMO_MODE, CONF_LIGHT_CONTROL_RELEASE, CONF_SIMULATION_MODE, DOMAIN, LOGGER, STORE_KEY_ENTRY_PREFIX, module_enabled
from ..core.interfaces import Interfaces
from ..core.light_control import (
    BRIGHTNESS_MAX,
    RECONCILE_MINUTES,
    Action,
    EntityReading,
    Environment,
    LightDecision,
    LightInput,
    PlanReading,
    decide_light,
    failure_note,
    log_to_archive,
)
from ..core.model.circuit import Circuit
from ..core.model.lighting import GrowLight, LightSwitchEvent
from ..core.modules import ALL_MODULES, ModuleContext
from ..core.serde import to_dict
from .climate import home_site
from .data import HydroponicsConfigEntry
from .emhass import follow_plans

__all__ = [
    "LightController", "async_archive_log", "async_setup_light_control", "create_log_archive_store", "evaluate", "log_archive_key",
    "release_is_on",
]  # fmt: skip

#: Developer default: the boundary timer fires this long after the boundary, so the plan has surely changed.
_BOUNDARY_DELAY = timedelta(seconds=2)
#: File format of the log archive store (stage LC2): ``{"events": [LightSwitchEvent as a dict, ...]}``, oldest first.
LOG_ARCHIVE_VERSION = 1


def release_is_on(entry: HydroponicsConfigEntry) -> bool:
    """The release switch of the entry: only an explicit ``True`` in the options counts (missing = off)."""
    return entry.options.get(CONF_LIGHT_CONTROL_RELEASE, False) is True


def is_demo_world(entry: HydroponicsConfigEntry) -> bool:
    """True for an entry of the demo world and for a greenhouse whose demo is switched on (nothing is switched then)."""
    data = entry.runtime_data
    return bool(data.is_demo or data.demo is not None or entry.data.get(CONF_DEMO_MODE))


def _reading(hass: HomeAssistant, entity_id: str | None) -> EntityReading | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None:
        return EntityReading(entity_id, None)
    brightness = state.attributes.get("brightness")
    pct = round(float(brightness) / BRIGHTNESS_MAX * 100, 1) if isinstance(brightness, int | float) and state.state == "on" else None
    return EntityReading(entity_id, state.state, pct)


def log_archive_key(entry_id: str) -> str:
    """The store key of the log archive of an entry (next to the entry's own store)."""
    return f"{STORE_KEY_ENTRY_PREFIX}{entry_id}.light_log"


def create_log_archive_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """The store that keeps the older lines of the switch log of an entry (stage LC2)."""
    return Store(hass, LOG_ARCHIVE_VERSION, log_archive_key(entry_id))


async def async_archive_log(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> int:
    """Move the older lines of the switch log into the log archive store; returns how many moved (0 = nothing due).

    The lines are written to the archive first (merged by id, so a repeat after an interrupted run adds no copy) and only then
    taken out of the entry store, so a line is never lost. A failure leaves the entry store as it is and is raised to the caller.
    """
    repo = entry.runtime_data.repository
    events = [e for e in repo.list(LightSwitchEvent, include_archived=True) if isinstance(e, LightSwitchEvent)]
    moving = log_to_archive(events)
    if not moving:
        return 0
    store = create_log_archive_store(hass, entry.entry_id)
    stored = await store.async_load() or {}
    lines: dict[str, Any] = {row["id"]: row for row in stored.get("events", []) if isinstance(row, dict) and row.get("id")}
    for event in moving:
        lines[event.id] = to_dict(event)
    await store.async_save({"events": list(lines.values())})
    repo.move_to_archive_store(LightSwitchEvent, [e.id for e in moving])
    entry.runtime_data.async_schedule_save()
    LOGGER.info("Light control: %d older log lines of %s moved to the log archive", len(moving), entry.title)
    return len(moving)


def last_switches(entry: HydroponicsConfigEntry) -> dict[str, datetime]:
    """Light id -> time of the newest call to one of its entities (from the log, so it survives a restart)."""
    last: dict[str, datetime] = {}
    for event in entry.runtime_data.repository.list(LightSwitchEvent, include_archived=True):
        if isinstance(event, LightSwitchEvent) and event.at is not None and (event.grow_light_id not in last or event.at > last[event.grow_light_id]):
            last[event.grow_light_id] = event.at
    return last


def evaluate(
    hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime, *, only: str | None = None, global_repository: Any = None
) -> tuple[Environment, list[LightDecision]]:
    """Read the world and decide for every active grow light (or only ``only``). Read only: nothing is sent.

    ``global_repository`` is the register and library of the world of the call (the demo's during a call in the demo world).
    """
    data = entry.runtime_data
    repo = data.repository
    lock_circuits: dict[str, set[str]] = {}
    for circuit in repo.list(Circuit):
        if isinstance(circuit, Circuit) and circuit.maintenance_lock_entity_id:
            lock_circuits.setdefault(circuit.maintenance_lock_entity_id, set()).add(circuit.id)
    locks = tuple(_reading(hass, entity_id) for entity_id in lock_circuits)
    module = ALL_MODULES["E"](
        ModuleContext(
            repository=repo, interfaces=Interfaces(), global_repository=global_repository or hass.data[DOMAIN].repository,
            site=home_site(hass),  # stage Q2: the daylight counted by a season photoperiod
        )
    )  # fmt: skip
    # Stage LC2: the approvals per crop and phase, the plantings of each zone with their phase, the circuits of each zone.
    approvals, zone_plantings, zone_circuits = module.light_control_world(now)  # type: ignore[attr-defined]
    env = Environment(
        now=now,
        release_on=release_is_on(entry),
        demo_world=is_demo_world(entry),
        simulation_mode=bool(entry.options.get(CONF_SIMULATION_MODE, False)),
        module_enabled=module_enabled(entry.options, "E"),
        locks=tuple(r for r in locks if r is not None),
        approvals=approvals,
        zone_plantings=zone_plantings,
        lock_circuits={entity_id: frozenset(ids) for entity_id, ids in lock_circuits.items()},
        zone_circuits=zone_circuits,
    )  # fmt: skip
    last = last_switches(entry)
    follow = follow_plans(hass, entry, now)  # stage E1: the EMHASS plan of every zone whose follow mode is on
    decisions: list[LightDecision] = []
    for light in repo.list(GrowLight):
        if not isinstance(light, GrowLight) or (only is not None and light.id != only):
            continue
        plan, zone_id = module.plan_reading(light.id, now)  # type: ignore[attr-defined]
        separate_dim = bool(light.dim_entity_id) and light.dim_entity_id != light.entity_id
        item = LightInput(
            light_id=light.id, name=light.name, entity_id=light.entity_id, zone_id=zone_id, dimmable=light.dimmable, plan=plan,
            main=_reading(hass, light.entity_id), dim_entity_id=light.dim_entity_id if light.dimmable else None,
            dim=_reading(hass, light.dim_entity_id) if separate_dim and light.dimmable else None,
            last_switch_at=last.get(light.id), min_dim_percent=light.min_dim_percent if light.dimmable else None,
            emhass=follow.get(zone_id) if zone_id is not None else None,
        )  # fmt: skip
        decisions.append(decide_light(env, item))
    return env, decisions


class LightController:
    """Runs the decisions of ``core/light_control.py`` for one greenhouse entry: sends the calls and keeps the log."""

    def __init__(self, hass: HomeAssistant, entry: HydroponicsConfigEntry) -> None:
        """Keep Home Assistant and the entry; nothing runs until ``start``."""
        self._hass = hass
        self._entry = entry
        self._lock = asyncio.Lock()
        self._boundary: Callable[[], None] | None = None
        self.last_run: datetime | None = None
        self.last_error: str | None = None

    @callback
    def start(self) -> None:
        """Arm the periodic check and the next boundary; both are cancelled when the entry unloads."""
        entry = self._entry
        entry.async_on_unload(
            async_track_time_interval(
                self._hass, self._on_tick, timedelta(minutes=RECONCILE_MINUTES),
                name=f"{DOMAIN} light control {entry.entry_id}", cancel_on_shutdown=True,
            )
        )
        entry.async_on_unload(self.stop)
        self._arm(self._hass_now())

    @callback
    def stop(self) -> None:
        """Cancel the boundary timer."""
        if self._boundary is not None:
            self._boundary()
            self._boundary = None

    def _hass_now(self) -> datetime:
        return dt_util.now()

    async def _on_tick(self, _now: datetime) -> None:
        await self.reconcile("periodic")

    async def _on_boundary(self, _now: datetime) -> None:
        self._boundary = None
        await self.reconcile("boundary")

    def _arm(self, now: datetime) -> None:
        """Set the timer to the next schedule boundary of any light (read only; nothing is decided here)."""
        self.stop()
        try:
            _env, decisions = evaluate(self._hass, self._entry, now)
        except Exception:  # noqa: BLE001 - arming must never break the entry
            LOGGER.exception("The next light schedule boundary of %s could not be found", self._entry.title)
            return
        times = [d.next_change for d in decisions if d.next_change is not None]
        if times:
            self._boundary = async_track_point_in_time(
                self._hass, self._on_boundary, min(times) + _BOUNDARY_DELAY
            )

    async def reconcile(self, trigger: str) -> list[LightSwitchEvent]:
        """Compare the plan with the entities and send the calls that are due and allowed. Never raises.

        Every light is decided again directly before its calls, so a release switched off or an entity that vanished while an
        earlier call was running stops the rest. Returns the log lines written by this run.
        """
        written: list[LightSwitchEvent] = []
        async with self._lock:
            try:
                now = self._hass_now()
                self.last_run = now
                _env, decisions = evaluate(self._hass, self._entry, now)
                for first in decisions:
                    if not first.actions:
                        continue
                    fresh = evaluate(self._hass, self._entry, self._hass_now(), only=first.light_id)[1]
                    if not fresh or fresh[0].block_codes:
                        continue
                    for action in fresh[0].actions:
                        written.append(await self._send(first.light_id, action, trigger))
            except Exception:  # noqa: BLE001 - the executor must never break Home Assistant
                LOGGER.exception("The light control of %s failed", self._entry.title)
            finally:
                self._arm(self._hass_now())
            try:
                if written:  # the log grows only by calls, so only a run that wrote lines can make it due
                    await async_archive_log(self._hass, self._entry)
            except Exception:  # noqa: BLE001 - the log stays complete in the entry store; tried again after the next call
                LOGGER.exception("The light switch log of %s could not be moved to its archive", self._entry.title)
        return written

    async def _send(self, light_id: str, action: Action, trigger: str) -> LightSwitchEvent:
        """Send one call (the only service call of the light control) and log it, also when Home Assistant refuses it."""
        payload: dict[str, Any] = {"entity_id": action.entity_id}
        if action.brightness_pct is not None:
            payload["brightness_pct"] = max(1, min(100, round(action.brightness_pct)))
        outcome, error = "done", ""
        try:
            await self._hass.services.async_call(action.domain, action.service, payload, blocking=True)
        except Exception as err:  # noqa: BLE001 - Home Assistant errors, a service that does not exist, invalid data: all logged as failed
            outcome, error = "failed", str(err)
            if self.last_error != error:
                LOGGER.warning("The light control could not switch %s: %s", action.entity_id, error)
            self.last_error = error
        else:
            self.last_error = None
        at = self._hass_now()
        reason = action.reason if outcome == "done" else failure_note(error)
        event = LightSwitchEvent(
            name=str(reason), grow_light_id=light_id, entity_id=action.entity_id, at=at, from_state=action.from_state,
            to_state=action.to_state, brightness_pct=payload.get("brightness_pct"), trigger=trigger, reason_key=reason.key,
            params={k: str(v) for k, v in reason.params.items()}, outcome=outcome, error=error,
        )  # fmt: skip
        self._entry.runtime_data.repository.add(event)
        self._entry.runtime_data.async_schedule_save()
        LOGGER.info("Light control: %s %s (%s)", action.service, action.entity_id, outcome)
        return event


@callback
def async_setup_light_control(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> None:
    """Create the executor of a greenhouse entry. It does nothing while the release switch is off (the default)."""
    data = entry.runtime_data
    if data.is_demo:
        return  # the demo world never gets an executor
    controller = LightController(hass, entry)
    data.light_control = controller
    controller.start()

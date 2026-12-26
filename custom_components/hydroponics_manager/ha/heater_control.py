"""The heater control executor (stage E2, module L): the one place that switches an electric heater of a greenhouse.

This is the ONLY module of the integration that may call ``switch.turn_on``, ``switch.turn_off`` or ``climate.set_hvac_mode`` for a
heater (a static test enforces it, next to the light control's ``ha/light_control.py``). What it may do is decided by the pure
``core/heater_control.py``; here the world is read (states, options, approvals, the crops in the greenhouse), the calls are sent
and every call is written to the append-only log (``HeaterSwitchEvent``).

It acts only for a heater with an EMHASS setting (``Greenhouse.emhass_heaters``, whose control entity the user chose) and only when
the release switch of the heater control (option ``heater_control_release``, default off, read again at every run; separate from the
light control's release) is on, granted control approvals of the heater cover every planting of the greenhouse, the world is the real
one, module L is on, no maintenance lock of the greenhouse is on, the heat source is marked as available and the entity exists. It
runs every ``RECONCILE_MINUTES`` and at the next EMHASS plan step of a heater that follows its plan.

The log keeps the newest ``LOG_KEEP_NEWEST`` lines in the entry store; older lines move into the heater log archive of the entry
(its own store, ``heater_log_archive_key``), never deleted; the export written when the entry is removed includes it.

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

from ..const import CONF_HEATER_CONTROL_RELEASE, CONF_SIMULATION_MODE, DOMAIN, LOGGER, STORE_KEY_ENTRY_PREFIX, module_enabled
from ..core.emhass_heater import heater_sources
from ..core.heater_control import HeaterAction, HeaterDecision, HeaterEnvironment, HeaterInput, decide_heater, failure_note
from ..core.light_control import RECONCILE_MINUTES, ApprovalGrant, EntityReading, log_to_archive
from ..core.model.circuit import Circuit
from ..core.model.crops import ApprovalTargetKind, ControlApproval
from ..core.model.heat import HeaterSwitchEvent
from ..core.serde import to_dict
from .data import HydroponicsConfigEntry
from .emhass import emhass_heaters, greenhouse_of, heat_repositories, heater_band, heater_follow, heater_start_temperature
from .light_control import is_demo_world

__all__ = [
    "HeaterController", "async_archive_heater_log", "async_setup_heater_control", "create_heater_log_archive_store", "evaluate_heaters",
    "heater_log_archive_key", "heater_release_is_on",
]  # fmt: skip

#: Developer default: the step timer fires this long after an EMHASS plan step begins, so the plan has surely changed.
_BOUNDARY_DELAY = timedelta(seconds=2)
#: File format of the heater log archive store: ``{"events": [HeaterSwitchEvent as a dict, ...]}``, oldest first.
LOG_ARCHIVE_VERSION = 1


def heater_release_is_on(entry: HydroponicsConfigEntry) -> bool:
    """The release switch of the heater control of the entry: only an explicit ``True`` in the options counts (missing = off)."""
    return entry.options.get(CONF_HEATER_CONTROL_RELEASE, False) is True


def heater_log_archive_key(entry_id: str) -> str:
    """The store key of the heater log archive of an entry (next to the entry's own store)."""
    return f"{STORE_KEY_ENTRY_PREFIX}{entry_id}.heater_log"


def create_heater_log_archive_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """The store that keeps the older lines of the heater switch log of an entry."""
    return Store(hass, LOG_ARCHIVE_VERSION, heater_log_archive_key(entry_id))


async def async_archive_heater_log(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> int:
    """Move the older lines of the heater switch log into its archive store (written first, then taken out of the entry store, so a
    line is never lost); returns how many moved (0 = nothing due)."""
    repo = entry.runtime_data.repository
    events = [e for e in repo.list(HeaterSwitchEvent, include_archived=True) if isinstance(e, HeaterSwitchEvent)]
    moving = log_to_archive(events, key=lambda e: e.heater_key)  # type: ignore[arg-type, attr-defined]
    if not moving:
        return 0
    store = create_heater_log_archive_store(hass, entry.entry_id)
    stored = await store.async_load() or {}
    lines: dict[str, Any] = {row["id"]: row for row in stored.get("events", []) if isinstance(row, dict) and row.get("id")}
    for event in moving:
        lines[event.id] = to_dict(event)
    await store.async_save({"events": list(lines.values())})
    repo.move_to_archive_store(HeaterSwitchEvent, [e.id for e in moving])
    entry.runtime_data.async_schedule_save()
    LOGGER.info("Heater control: %d older log lines of %s moved to the log archive", len(moving), entry.title)
    return len(moving)


def _reading(hass: HomeAssistant, entity_id: str | None) -> EntityReading | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    return EntityReading(entity_id, state.state if state is not None else None)


def last_heater_switches(entry: HydroponicsConfigEntry) -> dict[str, datetime]:
    """Heater key -> time of the newest call (from the log, so it survives a restart)."""
    last: dict[str, datetime] = {}
    for event in entry.runtime_data.repository.list(HeaterSwitchEvent, include_archived=True):
        if isinstance(event, HeaterSwitchEvent) and event.at is not None and (event.heater_key not in last or event.at > last[event.heater_key]):
            last[event.heater_key] = event.at
    return last


def evaluate_heaters(
    hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime, *, only: str | None = None, global_repository: Any = None,
    entries: Any = None,
) -> tuple[HeaterEnvironment, list[HeaterDecision]]:
    """Read the world and decide for every heater with an EMHASS setting (or only ``only``). Read only: nothing is sent.

    ``global_repository`` and ``entries`` are the world of a service call (default: the real data).
    """
    from ..core.emhass_heater import greenhouse_plantings  # noqa: PLC0415 - kept beside its only use

    data = entry.runtime_data
    repo = data.repository
    glob = global_repository or hass.data[DOMAIN].repository
    heat = heat_repositories(hass, entries)
    locks = tuple(
        r for r in (_reading(hass, entity) for entity in sorted({
            c.maintenance_lock_entity_id for c in repo.list(Circuit) if isinstance(c, Circuit) and c.maintenance_lock_entity_id
        })) if r is not None
    )  # fmt: skip
    grants = tuple(
        ApprovalGrant(a.target_id, a.crop_id, a.phase_id)
        for a in repo.list(ControlApproval)
        if isinstance(a, ControlApproval) and a.is_granted and a.target_kind is ApprovalTargetKind.HEATER
    )
    env = HeaterEnvironment(
        now=now, release_on=heater_release_is_on(entry), demo_world=is_demo_world(entry),
        simulation_mode=bool(entry.options.get(CONF_SIMULATION_MODE, False)), module_enabled=module_enabled(entry.options, "L"),
        locks=locks, approvals=grants, plantings=greenhouse_plantings(repo, glob, now),
    )  # fmt: skip
    settings = emhass_heaters(entry)
    sources = {h.key: h for h in heater_sources(entry.entry_id, greenhouse_of(entry), heat)[0]}
    band = heater_band(entry, glob, heat, now) if settings else None
    last = last_heater_switches(entry)
    decisions: list[HeaterDecision] = []
    for key, setting in settings.items():
        if only is not None and key != only:
            continue
        source = sources.get(key)
        temperature = heater_start_temperature(hass, repo, key)[0]
        item = HeaterInput(
            key=key, name=source.name if source is not None else key, control_entity_id=setting.control_entity_id,
            control=_reading(hass, setting.control_entity_id), available=source is not None and source.available,
            available_note=source.excluded() if source is not None and not source.available else None, temperature=temperature,
            frost_floor=band.frost_floor if band else None, minimum=band.minimum if band else None, maximum=band.maximum if band else None,
            emhass=heater_follow(hass, entry, key, now), last_switch_at=last.get(key),
        )  # fmt: skip
        decisions.append(decide_heater(env, item))
    return env, decisions


class HeaterController:
    """Runs the decisions of ``core/heater_control.py`` for one greenhouse entry: sends the calls and keeps the log."""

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
        """Arm the periodic check and the next plan step; both are cancelled when the entry unloads."""
        entry = self._entry
        entry.async_on_unload(
            async_track_time_interval(
                self._hass, self._on_tick, timedelta(minutes=RECONCILE_MINUTES),
                name=f"{DOMAIN} heater control {entry.entry_id}", cancel_on_shutdown=True,
            )
        )  # fmt: skip
        entry.async_on_unload(self.stop)
        self._arm(dt_util.now())

    @callback
    def stop(self) -> None:
        """Cancel the step timer."""
        if self._boundary is not None:
            self._boundary()
            self._boundary = None

    async def _on_tick(self, _now: datetime) -> None:
        await self.reconcile("periodic")

    async def _on_boundary(self, _now: datetime) -> None:
        self._boundary = None
        await self.reconcile("boundary")

    def _arm(self, now: datetime) -> None:
        """Set the timer to the next EMHASS plan step of a heater that follows its plan (read only)."""
        self.stop()
        if not emhass_heaters(self._entry):
            return
        try:
            _env, decisions = evaluate_heaters(self._hass, self._entry, now)
        except Exception:  # noqa: BLE001 - arming must never break the entry
            LOGGER.exception("The next heater plan step of %s could not be found", self._entry.title)
            return
        times = [d.next_change for d in decisions if d.next_change is not None]
        if times:
            self._boundary = async_track_point_in_time(self._hass, self._on_boundary, min(times) + _BOUNDARY_DELAY)

    async def reconcile(self, trigger: str) -> list[HeaterSwitchEvent]:
        """Compare the wanted state with the entities and send the calls that are due and allowed. Never raises.

        Every heater is decided again directly before its call, so a release switched off meanwhile stops the rest.
        """
        written: list[HeaterSwitchEvent] = []
        async with self._lock:
            try:
                if emhass_heaters(self._entry):
                    self.last_run = dt_util.now()
                    _env, decisions = evaluate_heaters(self._hass, self._entry, self.last_run)
                    for first in decisions:
                        if not first.actions:
                            continue
                        fresh = evaluate_heaters(self._hass, self._entry, dt_util.now(), only=first.key)[1]
                        if not fresh or fresh[0].block_codes:
                            continue
                        for action in fresh[0].actions:
                            written.append(await self._send(first.key, action, trigger))
            except Exception:  # noqa: BLE001 - the executor must never break Home Assistant
                LOGGER.exception("The heater control of %s failed", self._entry.title)
            finally:
                self._arm(dt_util.now())
            try:
                if written:
                    await async_archive_heater_log(self._hass, self._entry)
            except Exception:  # noqa: BLE001 - the log stays complete in the entry store; tried again after the next call
                LOGGER.exception("The heater switch log of %s could not be moved to its archive", self._entry.title)
        return written

    async def _send(self, key: str, action: HeaterAction, trigger: str) -> HeaterSwitchEvent:
        """Send one call (the only service call of the heater control) and log it, also when Home Assistant refuses it."""
        outcome, error = "done", ""
        try:
            await self._hass.services.async_call(action.domain, action.service, action.payload(), blocking=True)
        except Exception as err:  # noqa: BLE001 - Home Assistant errors, a service that does not exist, invalid data: all logged as failed
            outcome, error = "failed", str(err)
            if self.last_error != error:
                LOGGER.warning("The heater control could not switch %s: %s", action.entity_id, error)
            self.last_error = error
        else:
            self.last_error = None
        reason = action.reason if outcome == "done" else failure_note(error)
        event = HeaterSwitchEvent(
            name=str(reason), heater_key=key, entity_id=action.entity_id, service=f"{action.domain}.{action.service}", at=dt_util.now(),
            from_state=action.from_state, to_state=action.to_state, trigger=trigger, reason_key=reason.key,
            params={k: str(v) for k, v in reason.params.items()}, outcome=outcome, error=error,
        )  # fmt: skip
        self._entry.runtime_data.repository.add(event)
        self._entry.runtime_data.async_schedule_save()
        LOGGER.info("Heater control: %s.%s %s (%s)", action.domain, action.service, action.entity_id, outcome)
        return event


@callback
def async_setup_heater_control(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> None:
    """Create the heater executor of a greenhouse entry. It does nothing while the release switch is off (the default)."""
    data = entry.runtime_data
    if data.is_demo:
        return  # the demo world never gets an executor
    controller = HeaterController(hass, entry)
    data.heater_control = controller
    controller.start()

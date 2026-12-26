"""Automatic reminders on Home Assistant: the scheduler, its readings, the preview, the automatic season switch, the own
to-do list and the mark-done action.

Opt-in. A run reads and sends nothing until the user switches automatic delivery on for the greenhouse entry
(``AutomationSettings.enabled``, off by default); then every ``CHECK_INTERVAL_MIN`` minutes (developer default) it
derives the occurrences from the stock (``core/automation.py``), sends the due ones through the ``HassNotifier`` and
records a marker for each, so nothing is sent twice. No channel = no message; demo records never produce one; a kind
waits in its quiet hours unless it breaks through them (developer decision 29). Nothing is switched (no light, heater or
lock). The automatic season switch (developer decision 31) is its own opt-in on the greenhouse (off by default): only
with it on does a run read the season recommendation while delivery is off; it sets the mode, nothing on a device.
The irrigation watchdog readings (``async_watchdog``) also feed the watchdog binary sensors, which read the recorder
on their own while module G is on (developer decision 39); that is read-only and independent of delivery.
Every run also completes the accepted plan of the planting assistant (``async_book_pending``, stage W2-B): a booked
slot whose earlier planting has ended gets its planned planting. That is the user's accepted plan, not a delivery, so it
happens while delivery is off too; nothing is sent by it. The plan's dated steps are tasks of the own to-do list and
occurrences of the kind ``assistant_step`` (delivered only under the same opt-in as every other kind).
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from ..const import DOMAIN, ENTRY_TYPE_GREENHOUSE, LOGGER, module_enabled, simulation_mode_on
from ..core import automation as auto
from ..core import todo_sync
from ..core.assistant import active_plan, book_pending, confirm_step
from ..core import task_list as tasks
from ..core.automation_defaults import (
    BREAK_QUIET,
    CHECK_INTERVAL_MIN,
    DEVELOPER_DEFAULT,
    DISEASE_CHECK_MIN,
    LEAD_DAYS,
    MAX_MESSAGES_PER_RUN,
    MARKER_RETENTION_DAYS,
    QUIET_END,
    QUIET_START,
    SEASON_CHECK_MIN,
    SEASON_FORECAST_DAYS,
    TANK_FORECAST_WINDOW_DAYS,
    WATCHDOG_SCAN_MIN,
)
from ..core.errors import DomainError
from ..core.interfaces import Interfaces
from ..core.model.automation import AutomationKind, AutomationSettings, DeliveryLog, ExternalTodoItem, KindSetting, TaskListState
from ..core.model.circuit import Circuit, PumpValve, Tank
from ..core.model.greenhouse import Greenhouse, SeasonMode
from ..core.model.reminder import Reminder
from ..core.texts import localized
from ..core.modules import ALL_MODULES, ModuleContext
from ..core.modules.c_season_climate import last_mode_change
from ..core.modules.f_reminders import RemindersModule
from ..core.planting_plan import confirm_start
from ..core.season_rules import effective_rules
from ..core.season_switch import automatic_target, switch_season_mode
from ..core.serde import to_dict
from ..core.status import Result
from .data import HydroponicsConfigEntry
from .influx_write import async_write_influx
from .notifier import HassNotifier, async_load_message_templates
from .todo_sync import async_sync, supports_description
from .services import (
    _commit,
    _commit_household,
    _global,
    _household_entries,
    _recorder_module,
    _site,
    async_disease_result,
    async_season_result,
)
from ..core.texts import note

#: Prefix of the notification action that marks an interval reminder done (mobile app action button).
ACTION_PREFIX = "HYDROPONICS_DONE"
#: Event the Home Assistant companion app fires when an action button of a notification is pressed.
EVENT_NOTIFICATION_ACTION = "mobile_app_notification_action"
#: State attribute that marks the own to-do list "Hydroponics tasks" of a greenhouse entry (``ha/todo.py``).
TASK_LIST_ATTRIBUTE = "hydroponics_task_list"


@dataclass(slots=True)
class AutomationRuntime:
    """In-memory state of one entry: the last run and the cached readings (never stored)."""

    last_run: datetime | None = None
    last_status: str | None = None
    last_sent: int = 0
    watchdog: tuple[datetime, dict[tuple[str, str], Any]] | None = None
    disease: tuple[datetime, Any] | None = None
    season: tuple[datetime, Any] | None = None
    failures_logged: set[str] = field(default_factory=set)
    busy: bool = False
    #: Stage C2: the last sync-back from external to-do lists (time, reminders marked done, ambiguous notes, lists not read).
    todo_sync_at: datetime | None = None
    todo_sync_done: int = 0
    todo_sync_ambiguous: list[Any] = field(default_factory=list)
    todo_sync_unread: list[str] = field(default_factory=list)


def runtime(entry: HydroponicsConfigEntry) -> AutomationRuntime:
    """The automation state of an entry (created on first use)."""
    data = entry.runtime_data
    if data.automation is None:
        data.automation = AutomationRuntime()
    return data.automation  # type: ignore[no-any-return]


def settings_of(repo: Any) -> AutomationSettings | None:
    """The stored automation settings of an entry repository, ``None`` while never saved (= off)."""
    found = [s for s in repo.list(AutomationSettings) if isinstance(s, AutomationSettings)]
    return found[0] if found else None


def log_of(repo: Any) -> DeliveryLog | None:
    """The delivery log of an entry repository, ``None`` before the first delivery."""
    found = [s for s in repo.list(DeliveryLog) if isinstance(s, DeliveryLog)]
    return found[0] if found else None


def task_state_of(repo: Any) -> TaskListState | None:
    """The state of the own to-do list of an entry repository, ``None`` before the first tick or message."""
    found = [s for s in repo.list(TaskListState) if isinstance(s, TaskListState)]
    return found[0] if found else None


def _store_task_state(repo: Any, state: TaskListState | None, **changes: Any) -> None:
    if state is None:
        repo.add(TaskListState(name="tasks", **changes))
    else:
        repo.update(dataclasses.replace(state, **changes))


def _greenhouse(entry: HydroponicsConfigEntry) -> Greenhouse | None:
    data = entry.runtime_data
    try:
        record = data.repository.get(Greenhouse, data.greenhouse_id or "")
    except DomainError:
        return None
    return record if isinstance(record, Greenhouse) and not record.archived else None


def _modules(entry: HydroponicsConfigEntry) -> set[str]:
    return {code for code in ALL_MODULES if module_enabled(entry.options, code)}


def _kind_on(settings: AutomationSettings | None, kind: str) -> bool:
    return auto.kind_setting(settings, kind).enabled


def task_list_of(hass: HomeAssistant, target: str) -> str | None:
    """The entry id of the own to-do list ``target`` (a ``todo.*`` entity of this integration), else ``None``."""
    if not target.startswith("todo."):
        return None
    state = hass.states.get(target)
    attributes = getattr(state, "attributes", None) or {}
    return str(attributes.get("entry_id")) if attributes.get(TASK_LIST_ATTRIBUTE) is True else None


# ---- readings -------------------------------------------------------------------------------------


async def async_watchdog(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime) -> dict[tuple[str, str], Any] | None:
    """Irrigation check of every spot of every non-demo valve with a flow check: ``(circuit, spot) -> Result``.

    ``None`` without recorder or with module G switched off. Cached for half the watchdog interval, so the binary
    sensors and the scheduler share one reading.
    """
    if not module_enabled(entry.options, "G"):
        return None
    state = runtime(entry)
    if state.watchdog is not None and now - state.watchdog[0] < timedelta(minutes=WATCHDOG_SCAN_MIN / 2):
        return state.watchdog[1]
    built = _recorder_module(hass, entry, "G")
    if built is None:
        return None
    module, source = built
    repo = entry.runtime_data.repository
    circuits = {c.id for c in repo.list(Circuit) if isinstance(c, Circuit) and not c.demo}
    pairs = list(
        dict.fromkeys(
            (valve.circuit_id, spot_id)
            for valve in repo.list(PumpValve)
            if isinstance(valve, PumpValve) and not valve.demo and valve.flow_check is not None and valve.circuit_id in circuits
            for spot_id in valve.spot_ids
        )
    )

    def check() -> dict[tuple[str, str], Any]:
        return {(circuit_id, spot_id): module.check_irrigation_flow(circuit_id, spot_id, now) for circuit_id, spot_id in pairs}

    findings = await source.async_run(check) if pairs else {}
    state.watchdog = (now, findings)
    return findings


async def _tank_forecasts(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime) -> dict[str, Any] | None:
    built = _recorder_module(hass, entry, "D")
    if built is None:
        return None
    module, source = built
    repo = entry.runtime_data.repository
    tanks = [t for t in repo.list(Tank) if isinstance(t, Tank)]
    circuits = [
        c.id
        for c in repo.list(Circuit)
        if isinstance(c, Circuit) and not c.demo
        and (c.level_source_entity or any(t.circuit_id == c.id and t.level_source_entity for t in tanks))
    ]  # fmt: skip

    def forecast() -> dict[str, Any]:
        return {circuit_id: module.tank_forecasts(circuit_id, now, TANK_FORECAST_WINDOW_DAYS) for circuit_id in circuits}

    return await source.async_run(forecast) if circuits else {}


async def _season_cached(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime) -> Any:
    """The season recommendation (``Result``), refreshed every ``SEASON_CHECK_MIN`` minutes (developer default).

    A cached recommendation made for another active mode (the mode was switched since, by hand or automatically) is
    renewed at once: it compared the recommendation with a mode that is no longer active.
    """
    state = runtime(entry)
    greenhouse = _greenhouse(entry)
    active = greenhouse.season_mode_id if greenhouse is not None else None
    cached = state.season
    stale = cached is None or now - cached[0] >= timedelta(minutes=SEASON_CHECK_MIN)
    if not stale and cached is not None:
        value = getattr(cached[1], "value", None)
        stale = value is not None and value.current_mode_id != active
    if stale:
        out = await async_season_result(hass, entry, SEASON_FORECAST_DAYS)
        state.season = (now, out[0]) if out is not None else None
    return state.season[1] if state.season is not None else None


async def async_measure(
    hass: HomeAssistant,
    entry: HydroponicsConfigEntry,
    settings: AutomationSettings | None,
    now: datetime,
    kinds: set[str] | None = None,
) -> auto.Measured:
    """Read what the derivation needs from the recorder (and the forecast for the season), only for kinds that are on.

    ``kinds`` limits the reading to kinds that may be delivered now (in the quiet hours only those that break through);
    ``None`` reads every switched-on kind (the preview). Disease risk and season recommendation are cached
    (``DISEASE_CHECK_MIN``, ``SEASON_CHECK_MIN``, developer defaults).
    """
    on = _modules(entry)
    state = runtime(entry)
    tank = watchdog = disease = season = None

    def wanted(kind: str) -> bool:
        return _kind_on(settings, kind) and (kinds is None or kind in kinds)

    if "D" in on and wanted(AutomationKind.TANK_EMPTY):
        tank = await _tank_forecasts(hass, entry, now)
    if "G" in on and wanted(AutomationKind.IRRIGATION_WATCHDOG):
        watchdog = await async_watchdog(hass, entry, now)
    if "G" in on and wanted(AutomationKind.DISEASE_RISK):
        if state.disease is None or now - state.disease[0] >= timedelta(minutes=DISEASE_CHECK_MIN):
            result = await async_disease_result(hass, entry, now)
            state.disease = (now, result) if result is not None else None
        disease = state.disease[1] if state.disease is not None else None
    if "C" in on and wanted(AutomationKind.SEASON_MODE):
        season = await _season_cached(hass, entry, now)
    return auto.Measured(tank_forecasts=tank, watchdog=watchdog, disease=disease, season=season)


async def _plan(
    hass: HomeAssistant, entry: HydroponicsConfigEntry, settings: AutomationSettings | None, now: datetime, kinds: set[str] | None = None
) -> tuple[auto.Plan, Any]:
    data = entry.runtime_data
    tz = (await _site(hass, entry))[3]
    measured = await async_measure(hass, entry, settings, now, kinds)
    derived = _derive(hass, entry, now, tz, measured)
    log = log_of(data.repository)
    return auto.plan(derived, settings, log.markers if log is not None else {}, now, tz), tz


def _derive(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime, tz: Any, measured: auto.Measured) -> auto.Derived:
    """The occurrences of a greenhouse entry, with the household's entries for the steps of the assistant's plan."""
    data = entry.runtime_data
    household, _missing = _household_entries(hass)
    household.setdefault(entry.entry_id, data.repository)  # this entry, also while it is still being set up
    return auto.derive(
        data.repository, _global(hass).repository, data.greenhouse_id or "", now, tz, measured, _modules(entry),
        entry_id=entry.entry_id, household=household, lang=localized.language_of(hass.config.language),
    )  # fmt: skip


# ---- planting assistant ---------------------------------------------------------------------------


def async_book_pending(hass: HomeAssistant, now: datetime) -> list[str]:
    """Create the plantings of the active plan's pending bookings whose slot is free now (``core.assistant``).

    Idempotent (a slot still held stays pending), so every scheduler run of every greenhouse may call it; saves and
    refreshes only when a planting was created. ``now`` is unused by the core (a planting starts at its planned start, or
    when the slot became free); it is kept for the log.
    """
    glob = _global(hass).repository
    plan = active_plan(glob)
    if plan is None or not any(b.planting_id is None for i in plan.items for s in i.sets for b in s.bookings):
        return []
    entries, _missing = _household_entries(hass)
    created = book_pending(glob, entries, plan.id)
    if created:
        _commit_household(hass, entries)
        LOGGER.info("Planting assistant: %d planned plantings created in slots that became free (%s)", len(created), now.date())
    return created


# ---- automatic season switch ----------------------------------------------------------------------


async def async_auto_season(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime) -> dict[str, Any] | None:
    """Switch the season mode by itself when the greenhouse allows it (developer decision 31; off by default).

    Reads nothing unless ``Greenhouse.season_auto_switch`` is on and module C is on. The recommendation (cached for
    ``SEASON_CHECK_MIN``) must name another mode and the minimum dwell must be known to have passed
    (``core/season_switch.automatic_target``). The switch is stored as an automatic ``SeasonModeChange`` and begins
    new checklist rounds; the cached recommendation is dropped, it was made for the previous mode.
    """
    greenhouse = _greenhouse(entry)
    if greenhouse is None or not greenhouse.season_auto_switch or not module_enabled(entry.options, "C"):
        return None
    result = await _season_cached(hass, entry, now)
    recommendation = result.value if result is not None else None
    # The recommendation may just have been fetched: judge the greenhouse as it is after that wait, so a mode set by hand
    # (or the option switched off) meanwhile is never overridden by a recommendation made for the mode before it.
    greenhouse = _greenhouse(entry)
    if greenhouse is None or not greenhouse.season_auto_switch:
        return None
    repo = entry.runtime_data.repository
    dwell = None
    if greenhouse.season_mode_id is not None:
        try:
            active = _global(hass).repository.get(SeasonMode, greenhouse.season_mode_id)
        except DomainError:  # the active mode is gone: its dwell is unknown, so nothing is switched
            active = None
        dwell = effective_rules(active).min_dwell_days if isinstance(active, SeasonMode) else None
    target = automatic_target(greenhouse, recommendation, last_mode_change(repo, greenhouse), now, dwell)
    if target is None:
        return None
    switched = switch_season_mode(repo, greenhouse.id, target, now, automatic=True)
    if switched is None:
        return None
    runtime(entry).season = None
    _commit(hass, entry)
    LOGGER.info("Season mode of %s switched automatically to %s", entry.title, target)
    return {"to_mode_id": target, "from_mode_id": switched.change.from_mode_id, "change_id": switched.change.id,
            "archived_rounds": list(switched.archived_rounds)}  # fmt: skip


# ---- run ------------------------------------------------------------------------------------------


def _with_action(entry: HydroponicsConfigEntry, delivery: auto.PlannedDelivery) -> dict[str, Any]:
    """Message data; an interval reminder carries the id of its mark-done action (shown by the companion app only)."""
    data = dict(delivery.data)
    if delivery.reminder_id is not None:
        reminder = _reminder(entry, delivery.reminder_id)
        due = RemindersModule.due_time(reminder) if reminder is not None else None
        if due is not None:
            data["done_action"] = f"{ACTION_PREFIX}:{entry.entry_id}:{delivery.reminder_id}:{int(due.timestamp())}"
    return data


def _reminder(entry: HydroponicsConfigEntry, reminder_id: str) -> Reminder | None:
    try:
        reminder = entry.runtime_data.repository.get(Reminder, reminder_id)
    except DomainError:  # not found: no action
        return None
    return reminder if isinstance(reminder, Reminder) and not reminder.archived else None


async def async_run(
    hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime | None = None, *, notifier: Any = None
) -> dict[str, Any]:
    """One scheduler run of a greenhouse entry. Sends only when automatic delivery is switched on.

    First the automatic season switch (its own opt-in), then the delivery: nothing is read while delivery is off, while
    module F is off, or while every switched-on kind is in its quiet hours.
    """
    now = now or dt_util.utcnow()
    data = entry.runtime_data
    state = runtime(entry)
    switched: dict[str, Any] | None = None

    def finish(status: str, sent: int = 0) -> dict[str, Any]:
        state.last_run, state.last_status, state.last_sent = now, status, sent
        return {"status": status, "sent": sent, **({"season_switched": switched} if switched else {})}

    if data.entry_type != ENTRY_TYPE_GREENHOUSE:
        return finish("disabled")
    if state.busy:
        return {"status": "busy", "sent": 0}
    state.busy = True
    try:
        switched = await async_auto_season(hass, entry, now)
        async_book_pending(hass, now)  # the accepted plan, not a delivery: also while delivery is off
        settings = settings_of(data.repository)
        if settings is None or not settings.enabled:
            return finish("disabled")
        if not module_enabled(entry.options, "F"):
            return finish("module_off")
        await async_sync_back(hass, entry, now)  # stage C2: reading sends nothing, so it also runs in quiet hours
        tz = (await _site(hass, entry))[3]
        kinds_now = auto.deliverable_kinds(settings, now.astimezone(tz), _modules(entry))
        if not kinds_now:
            return finish("quiet_hours")  # nothing is read either; what is due goes out after the quiet hours
        plan, _tz = await _plan(hass, entry, settings, now, kinds_now)
        if plan.deliveries and notifier is None:
            notifier = HassNotifier(hass, await async_load_message_templates(hass))
        sent: dict[str, tuple[str, ...]] = {}
        listed: dict[str, auto.PlannedDelivery] = {}
        tracked: dict[str, ExternalTodoItem] = {}
        simulation = simulation_mode_on(entry.options)
        for delivery in plan.deliveries:
            message = _with_action(entry, delivery)
            accepted = []
            for target in delivery.targets:
                owner = task_list_of(hass, target)
                if owner == entry.entry_id:
                    # The own to-do list shows the tasks by itself; an alarm from a reading becomes a message item.
                    accepted.append(target)
                    if delivery.measured:
                        listed[delivery.key] = delivery
                    continue
                if owner is not None:
                    if f"{delivery.key}|{target}" not in state.failures_logged:
                        state.failures_logged.add(f"{delivery.key}|{target}")
                        LOGGER.warning("Automatic reminder %s was not delivered to %s: it is the task list of another greenhouse", delivery.key, target)
                    continue
                if simulation:  # stage C2: nothing leaves the integration; it goes out after the simulation mode is switched off
                    if f"{delivery.key}|{target}|simulation" not in state.failures_logged:
                        state.failures_logged.add(f"{delivery.key}|{target}|simulation")
                        LOGGER.info("Automatic reminder %s was not delivered to %s: the simulation mode of the greenhouse is on", delivery.key, target)
                    continue
                item = _todo_record(hass, entry, notifier, target, delivery, message, now)
                # per target: the marker goes only to this list (another target of the delivery may take no description)
                payload = {**message, "todo_marker": item.marker} if item is not None and item.marker else message
                result = await hass.async_add_executor_job(notifier.notify, target, delivery.message_key, payload)
                if result.value is True:
                    accepted.append(target)
                    state.failures_logged.discard(f"{delivery.key}|{target}")
                    if item is not None:
                        tracked[todo_sync.record_key(target, item.reminder_id, item.due_stamp)] = item
                elif f"{delivery.key}|{target}" not in state.failures_logged:
                    state.failures_logged.add(f"{delivery.key}|{target}")  # logged once; tried again in the next run
                    LOGGER.warning("Automatic reminder %s was not delivered to %s: %s", delivery.key, target, "; ".join(result.causes))
            if accepted:
                sent[delivery.key] = tuple(accepted)
        # Read the log and the list state again and write them without an await in between: a service call cannot interleave.
        changed = False
        log = log_of(data.repository)
        before = log.markers if log is not None else {}
        after = auto.apply_sent(before, plan, sent, now)
        if after != before:
            if log is None:
                data.repository.add(DeliveryLog(name="automation", markers=after))
            else:
                data.repository.update(dataclasses.replace(log, markers=after))
            changed = True
        task_state = task_state_of(data.repository)
        old_messages = dict(task_state.messages) if task_state is not None else {}
        messages = dict(old_messages)
        for key, delivery in listed.items():
            messages = tasks.store_message(messages, key, delivery.kind, delivery.message_key, delivery.data, delivery.level, now)
        messages = tasks.sync_messages(messages, plan.rows, plan.clear_keys, now)
        if tracked:  # stage C2: the reminders now in external to-do lists, for the sync-back
            external = {**(task_state.external if task_state is not None else {}), **tracked}
            _store_task_state(data.repository, task_state, external=external)
            task_state = task_state_of(data.repository)
            changed = True
        if messages != old_messages:
            _store_task_state(data.repository, task_state, messages=messages)
            _commit(hass, entry)  # saves, and the own to-do list shows the changed messages
        elif changed:
            data.async_schedule_save()
        return finish("sent" if sent else "nothing_sent", len(sent))
    finally:
        state.busy = False


def _todo_record(
    hass: HomeAssistant, entry: HydroponicsConfigEntry, notifier: Any, target: str, delivery: auto.PlannedDelivery,
    message: dict[str, Any], now: datetime,
) -> ExternalTodoItem | None:
    """Stage C2: the record of an interval reminder sent to an external to-do list (``None`` for anything else). Only a list
    that takes descriptions gets the marker; the summary is the text the notifier renders."""
    if not target.startswith("todo.") or delivery.reminder_id is None:
        return None
    reminder = _reminder(entry, delivery.reminder_id)
    due = RemindersModule.due_time(reminder) if reminder is not None else None
    render = getattr(notifier, "render", None)
    summary = render(delivery.message_key, message) if callable(render) else None
    if due is None or not summary:
        return None
    stamp = int(due.timestamp())
    mark = todo_sync.marker(entry.entry_id, delivery.reminder_id, stamp) if supports_description(hass, target) else ""
    return ExternalTodoItem(target=target, summary=summary, marker=mark, reminder_id=delivery.reminder_id, due_stamp=stamp, sent_at=now)


async def async_sync_back(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime) -> int:
    """Stage C2: mark a reminder done when its item was ticked in an external to-do list the delivery wrote to. Returns how many
    reminders were marked done.

    Only while the due time it was sent for is still the current one (otherwise the occurrence is over: the record is dropped).
    An ambiguous item is never marked: it is logged once and kept in the status. Records of a list that cannot be read are kept.
    """
    data = entry.runtime_data
    state = runtime(entry)
    task_state = task_state_of(data.repository)
    records = todo_sync.prune(task_state.external, now) if task_state is not None else {}
    if task_state is None or not task_state.external:
        return 0
    matches, drop, ambiguous, unread = await async_sync(hass, records, now)
    done = 0
    for match in matches:
        reminder = _reminder(entry, match.reminder_id)
        due = RemindersModule.due_time(reminder) if reminder is not None else None
        if due is not None and int(due.timestamp()) == match.due_stamp:
            result = mark_reminder_done(hass, entry, match.reminder_id, now)
            done += 1 if result.value is not None else 0
    for note_ in ambiguous:
        key = f"todo_sync|{note_}"
        if key not in state.failures_logged:
            state.failures_logged.add(key)
            LOGGER.warning("To-do sync-back: %s", note_)
    state.todo_sync_at, state.todo_sync_done = now, state.todo_sync_done + done
    state.todo_sync_ambiguous, state.todo_sync_unread = list(ambiguous), sorted(unread)
    kept = {k: r for k, r in records.items() if k not in drop}
    task_state = task_state_of(data.repository)  # mark_reminder_done may have saved in between
    if task_state is not None and kept != task_state.external:
        _store_task_state(data.repository, task_state, external=kept)
        data.async_schedule_save()
    return done


@callback
def async_setup_scheduler(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> None:
    """Run the automatic reminders of a greenhouse entry every ``CHECK_INTERVAL_MIN`` minutes (cancelled on unload)."""

    async def tick(_now: datetime) -> None:
        if entry.state is not ConfigEntryState.LOADED:
            return
        try:
            await async_run(hass, entry)
        except Exception:  # noqa: BLE001 - one failed run must not stop the schedule
            LOGGER.exception("The automatic reminders of %s failed in this run", entry.title)
        try:  # stage IW: independent of the reminders; does nothing unless the InfluxDB write switch is on
            await async_write_influx(hass, entry)
        except Exception:  # noqa: BLE001 - one failed write step must not stop the schedule
            LOGGER.exception("The InfluxDB write step of %s failed unexpectedly", entry.title)

    entry.async_on_unload(
        async_track_time_interval(
            hass, tick, timedelta(minutes=CHECK_INTERVAL_MIN), name=f"{DOMAIN} reminders {entry.entry_id}", cancel_on_shutdown=True
        )
    )


# ---- services -------------------------------------------------------------------------------------


def _kind_row(entry: HydroponicsConfigEntry, settings: AutomationSettings | None, kind: AutomationKind) -> dict[str, Any]:
    stored = settings.kinds.get(kind) if settings is not None else None
    setting = stored or KindSetting()
    default = LEAD_DAYS.get(kind)
    code = auto.KIND_MODULES[kind]
    breaks, break_provenance = auto.break_quiet(settings, kind)
    window = auto.kind_quiet_window(settings, kind)
    return {
        "kind": kind.value,
        "enabled": setting.enabled,
        "lead_days": setting.lead_days,
        "lead_days_effective": auto.lead_days(settings, kind),
        "lead_days_default": default,
        "lead_provenance": None if default is None else "user" if setting.lead_days is not None else DEVELOPER_DEFAULT,
        "channels": list(setting.channels),
        "module": code,
        "module_enabled": module_enabled(entry.options, code),
        # Quiet hours of the kind (developer decision 29): "global", "own" or "break" (delivered in any quiet hours).
        "quiet_mode": auto.quiet_mode(settings, kind),
        "quiet_start": setting.quiet_start,
        "quiet_end": setting.quiet_end,
        "quiet_effective": list(window) if window is not None else None,
        "break_quiet": setting.break_quiet,
        "break_quiet_effective": breaks,
        "break_quiet_default": BREAK_QUIET.get(kind, False),
        "break_provenance": break_provenance,
    }


def settings_response(entry: HydroponicsConfigEntry) -> dict[str, Any]:
    """The stored settings with the effective values and where each comes from (user or developer default)."""
    data = entry.runtime_data
    settings = settings_of(data.repository)
    state = runtime(entry)
    start, end = auto.quiet_window(settings)
    log = log_of(data.repository)
    user_quiet = settings is not None and (settings.quiet_start is not None or settings.quiet_end is not None)
    return {
        "enabled": bool(settings and settings.enabled),
        "default_channels": list(settings.default_channels) if settings is not None else [],
        "quiet_start": start,
        "quiet_end": end,
        "quiet_provenance": "user" if user_quiet else DEVELOPER_DEFAULT,
        "quiet_default": [QUIET_START, QUIET_END],
        "kinds": [_kind_row(entry, settings, kind) for kind in AutomationKind],
        "check_interval_min": CHECK_INTERVAL_MIN,
        "max_messages_per_run": MAX_MESSAGES_PER_RUN,
        "marker_retention_days": MARKER_RETENTION_DAYS,
        "provenance": DEVELOPER_DEFAULT,
        "module_f_enabled": module_enabled(entry.options, "F"),
        "markers": len(log.markers) if log is not None else 0,
        "last_run": state.last_run.isoformat() if state.last_run else None,
        "last_status": state.last_status,
        "last_sent": state.last_sent,
        # stage C2: the sync-back from external to-do lists
        "todo_sync": _todo_sync_status(entry, state),
        "simulation_mode": simulation_mode_on(entry.options),
    }


def _todo_sync_status(entry: HydroponicsConfigEntry, state: AutomationRuntime) -> dict[str, Any]:
    task_state = task_state_of(entry.runtime_data.repository)
    tracked = task_state.external if task_state is not None else {}
    return {
        "tracked": len(tracked),
        "with_marker": sum(1 for r in tracked.values() if r.marker),
        "lists": sorted({r.target for r in tracked.values()}),
        "last_sync": state.todo_sync_at.isoformat() if state.todo_sync_at else None,
        "marked_done": state.todo_sync_done,
        "ambiguous": list(state.todo_sync_ambiguous),
        "unread": list(state.todo_sync_unread),
    }


def set_settings(entry: HydroponicsConfigEntry, values: dict[str, Any]) -> AutomationSettings:
    """Replace the settings of an entry (validated); missing values mean the defaults. Never sends anything."""
    repo = entry.runtime_data.repository
    kinds = {
        key: KindSetting(
            enabled=item["enabled"],
            lead_days=item.get("lead_days"),
            channels=tuple(dict.fromkeys(item["channels"])),
            quiet_start=item.get("quiet_start"),
            quiet_end=item.get("quiet_end"),
            break_quiet=item.get("break_quiet"),
        )
        for key, item in values["kinds"].items()
    }
    fields = {
        "enabled": values["enabled"],
        "default_channels": tuple(dict.fromkeys(values["default_channels"])),
        "kinds": kinds,
        "quiet_start": values.get("quiet_start"),
        "quiet_end": values.get("quiet_end"),
    }
    existing = settings_of(repo)
    settings = dataclasses.replace(existing, **fields) if existing is not None else AutomationSettings(name="automation", **fields)
    settings.validate()
    if existing is None:
        repo.add(settings)
    else:
        repo.update(settings)
    return settings


async def async_preview(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> dict[str, Any]:
    """Dry run: what a run would send now and why the rest waits. Sends nothing and writes no marker."""
    now = dt_util.utcnow()
    settings = settings_of(entry.runtime_data.repository)
    plan, _tz = await _plan(hass, entry, settings, now)
    state = runtime(entry)
    return {
        "enabled": bool(settings and settings.enabled),
        "quiet": plan.quiet,
        "would_send": len(plan.deliveries),
        "rows": [
            {
                "key": row.key,
                "kind": str(row.kind),
                "status": row.status,
                "message_key": row.message_key,
                "subject": row.data.get("subject"),
                "data": to_dict(row.data),
                "due": row.due.isoformat() if row.due else None,
                "level": row.level,
                "targets": list(row.targets),
            }
            for row in plan.rows
        ],
        "notes": list(plan.notes),
        "last_run": state.last_run.isoformat() if state.last_run else None,
        "last_status": state.last_status,
    }


async def async_send_test(hass: HomeAssistant, entry: HydroponicsConfigEntry, target: str, notifier: Any = None) -> dict[str, Any]:
    """Send one test message to ``target`` (``notify.<service>`` or ``todo.<entity>``). Called only on a user's click.

    The own to-do list of the greenhouse gets no test item: it lists the tasks by itself; the answer says so.
    """
    AutomationSettings(default_channels=(target,)).validate()  # refuses anything but a notify or to-do target
    owner = task_list_of(hass, target)
    if owner is not None:
        result = (
            Result.estimated(True, [note("misc.own_task_list_shows_tasks")])
            if owner == entry.entry_id
            else Result.unknown(note("misc.this_task_list_another_greenhouse"))
        )
    else:
        if notifier is None:
            notifier = HassNotifier(hass, await async_load_message_templates(hass))
        data = entry.runtime_data
        try:
            house = data.repository.get(Greenhouse, data.greenhouse_id or "").name
        except DomainError:  # the name is only part of the text
            house = ""
        result = await hass.async_add_executor_job(notifier.notify, target, "test_message", {"greenhouse": house, "subject": house})
    return {
        "status": result.status.value,
        "value": result.value,
        "assumptions": list(result.assumptions),
        "causes": list(result.causes),
        "target": target,
    }


# ---- the own to-do list and marking done -------------------------------------------------------------


def mark_reminder_done(hass: HomeAssistant, entry: HydroponicsConfigEntry, reminder_id: str, when: datetime) -> Result:
    """Mark a reminder done like the service ``mark_reminder_done`` (module F), and store the change."""
    context = ModuleContext(repository=entry.runtime_data.repository, interfaces=Interfaces(), global_repository=_global(hass).repository)
    result = ALL_MODULES["F"](context).mark_done(reminder_id, when)
    if result.value is not None:
        _commit(hass, entry)
    return result


async def async_task_items(hass: HomeAssistant, entry: HydroponicsConfigEntry, now: datetime) -> tuple[tasks.TaskItem, ...]:
    """The open items of the own to-do list of a greenhouse entry at ``now`` (``core/task_list.py``).

    Tasks are derived from the stored data only (no reading); alarms from readings are the messages the delivery put
    into the list. Acknowledgements whose occurrence is over are dropped and stored (no dispatcher signal: a refresh).
    """
    data = entry.runtime_data
    repo = data.repository
    tz = (await _site(hass, entry))[3]
    derived = _derive(hass, entry, now, tz, auto.Measured())
    state = task_state_of(repo)
    if state is not None and state.dismissed:
        kept = tasks.prune_dismissed(state.dismissed, derived)
        if kept != state.dismissed:
            _store_task_state(repo, state, dismissed=kept)
            data.async_schedule_save()
            state = task_state_of(repo)
    return tasks.open_tasks(derived, settings_of(repo), now, state)


async def async_tick_task(hass: HomeAssistant, entry: HydroponicsConfigEntry, item: tasks.TaskItem, now: datetime) -> None:
    """Tick ``item`` of the own to-do list: mark it done, confirm the planned start, confirm a step of the planting
    assistant's plan, or acknowledge it (see the core).

    Raises a ``DomainError`` (translated by the caller) when the planting of a start confirmation needs its start kind,
    or when a plan step cannot be confirmed (its slot is still held, an earlier start meets the previous planting).
    """
    repo = entry.runtime_data.repository
    if item.action == tasks.TICK_MARK_DONE and item.subject_id:
        mark_reminder_done(hass, entry, item.subject_id, now)
        return
    if item.action == tasks.TICK_CONFIRM_START and item.subject_id:
        confirm_start(repo, item.subject_id, now)  # at the planned start, the owner's default
        _commit(hass, entry)
        return
    if item.action == tasks.TICK_CONFIRM_STEP and item.subject_id:
        # Like the service confirm_assistant_step without a time: the start at the planned start, another step at its
        # due day. A tick records no amount (a harvest step is no harvest record).
        entries, _missing = _household_entries(hass)
        entries.setdefault(entry.entry_id, repo)
        tz = (await _site(hass, entry))[3]
        confirm_step(_global(hass).repository, entries, str(item.data.get("plan_id", "")), item.subject_id, now, None, tz)
        _commit_household(hass, entries)
        return
    state = task_state_of(repo)
    if item.message:
        messages = {k: v for k, v in (state.messages if state is not None else {}).items() if k != item.uid}
        _store_task_state(repo, state, messages=messages)
    else:
        _store_task_state(repo, state, dismissed=tasks.acknowledge(state.dismissed if state is not None else {}, item, now))
    _commit(hass, entry)


@callback
def async_setup_actions(hass: HomeAssistant) -> None:
    """Listen for the companion app's action button "done" on a reminder notification (once, not per entry).

    The action names the entry, the reminder and its due time; it marks the reminder done only while that due time
    is still the current one (a late second tap does nothing).
    """

    async def handle(event: Event) -> None:
        parts = str(event.data.get("action", "")).split(":")
        if len(parts) != 4 or parts[0] != ACTION_PREFIX:  # noqa: PLR2004
            return
        _prefix, entry_id, reminder_id, stamp = parts
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            return
        if entry.runtime_data.entry_type != ENTRY_TYPE_GREENHOUSE or not module_enabled(entry.options, "F"):
            return
        reminder = _reminder(entry, reminder_id)
        due = RemindersModule.due_time(reminder) if reminder is not None else None
        if due is None or str(int(due.timestamp())) != stamp:
            return
        mark_reminder_done(hass, entry, reminder_id, dt_util.utcnow())

    hass.bus.async_listen(EVENT_NOTIFICATION_ACTION, handle)

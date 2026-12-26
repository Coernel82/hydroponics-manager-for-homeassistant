"""Automatic reminders: derive the occurrences from the stock and plan their delivery (pure, no Home Assistant).

Two steps. ``derive`` turns the stored data of one greenhouse entry (plus the readings the caller measured: tank
forecasts, irrigation watchdog, disease risk, season recommendation) into occurrences. ``plan`` decides for each
occurrence whether it is sent now: kind switched on, lead time reached, not sent before (delivery log), a channel
exists, outside the quiet hours of its kind, below the per-run cap. Nothing is sent here; the caller sends the planned
deliveries through the ``Notifier`` and records a marker for each that was accepted. The own to-do list of a greenhouse
lists the same occurrences (``core/task_list.py``).

Occurrence keys (one marker each in ``DeliveryLog.markers``):

- time-bound, the key carries the due time: ``reminder:<id>:<due>``, ``planned_sowing|planned_transplanting|
  first_harvest:<planting>:<date>``, ``tank_change:<circuit>:<date of the last change>``, ``phase_care:<planting>:
  <rule>:<due>``, ``probe_calibration:<sensor assignment>:<date of the last calibration>``,
  ``season_switched:<switch>`` (an automatic season switch), ``assistant_step:<plan>:<step key>:<date>`` (a step of
  the planting assistant's plan; a recurring step that is done gets a new date, so a new occurrence). A new due time is a new occurrence; old markers are pruned
  after the retention time.
- conditions (episodes): ``tank_empty:<circuit>:<tank>``, ``fertilizer_empty:<id>``, ``watchdog:<circuit>:<spot>``,
  ``disease_risk``, ``season:<from>:<to>``. Sent once per episode; the marker is cleared when the condition is
  decided to be over, so the next episode is sent again. A higher level (escalation, more missed cycles, risk ``high``
  after ``watch``) is sent again.

Plan steps of the planting assistant (stage W2-B, developer decision 104) replace the planned steps and the phase care
tasks of the plantings its active plan created: those plantings give no ``planned_step`` and no ``phase_care``
occurrence, so nothing is listed or sent twice.

Quiet hours per kind (developer decision 29): a kind waits in the quiet hours of the greenhouse, in its own quiet hours,
or breaks through them (``KindSetting``; developer default: only the irrigation watchdog breaks through).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo
from typing import Any

from .automation_defaults import (
    BREAK_QUIET,
    DEVELOPER_DEFAULT,
    LEAD_DAYS,
    MARKER_RETENTION_DAYS,
    MAX_MESSAGES_PER_RUN,
    QUIET_END,
    QUIET_START,
)
from .assistant.steps import STEP_DUE, STEP_OPEN, plan_steps
from .assistant.store import active_plan
from .errors import DomainError
from .interfaces import Interfaces
from .model.assistant import AssistantPlan
from .model.automation import AutomationKind, AutomationSettings, DeliveryMarker, KindSetting
from .model.circuit import Circuit, CircuitEvent, Fertilizer, Recipe, SensorAssignment, Tank
from .model.container import Slot, Spot
from .model.crops import Crop
from .model.greenhouse import Greenhouse, SeasonMode
from .model.planting import Occupancy, Planting, PlantingStatus
from .model.reminder import Reminder, TriggerKind
from .modules import ALL_MODULES, ModuleContext
from .modules.c_season_climate import active_mode_change
from .modules.f_reminders import RemindersModule
from .planting_plan import effective_status, first_start
from .repository import Repository
from .status import Result
from .texts import localized, note

#: Module whose data a kind comes from; a kind is skipped while its module is switched off.
KIND_MODULES: dict[str, str] = {
    AutomationKind.INTERVAL_REMINDER: "F",
    AutomationKind.PHASE_CARE: "F",
    AutomationKind.PLANNED_STEP: "B",
    AutomationKind.TANK_CHANGE: "D",
    AutomationKind.TANK_EMPTY: "D",
    AutomationKind.FERTILIZER_EMPTY: "D",
    AutomationKind.IRRIGATION_WATCHDOG: "G",
    AutomationKind.DISEASE_RISK: "G",
    AutomationKind.SEASON_MODE: "C",
    AutomationKind.PROBE_CALIBRATION: "D",
    AutomationKind.ASSISTANT_STEP: "B",
}

#: Statuses of a planned occurrence (preview rows), in the order they are checked.
STATUSES = ("ok", "not_due", "kind_off", "sent", "no_channel", "quiet_hours", "deferred", "send")

_PLANNED_MESSAGES = {
    "planned_sowing": "auto_planned_sowing",
    "planned_transplanting": "auto_planned_transplanting",
    "first_harvest": "auto_first_harvest",
    # A planned planting whose start has passed: ask the user to confirm the start (owner decision 2026-10-26).
    "confirm_start": "auto_confirm_start",
}

#: Message of a plan step of the planting assistant by step kind (a start step is ``plant`` or ``sow`` in the slot; a
#: buy step names what is bought). The step kinds never reach the user as text.
_ASSISTANT_MESSAGES = {
    "buy:frigo_plant": "auto_assistant_buy_frigo_plant",
    "buy:young_plant": "auto_assistant_buy_young_plant",
    "buy:seed": "auto_assistant_buy_seed",
    "sow": "auto_assistant_sow_raising",
    "start:plant": "auto_assistant_plant",
    "start:sow": "auto_assistant_sow_slot",
    "support": "auto_assistant_support",
    "care": "auto_assistant_care",
    "harvest": "auto_assistant_harvest",
    "renew": "auto_assistant_renew",
    # stage W2-D: prepare the nutrient solution of a circuit before its first planting, or check the running one
    "nutrient:prepare": "auto_assistant_nutrient_prepare",
    "nutrient:check": "auto_assistant_nutrient_check",
}


@dataclass(frozen=True, slots=True)
class Occurrence:
    """One thing to remind of. ``due`` ``None`` = now; ``active`` ``False`` = a condition that is decided to be over.

    ``subject_id`` is the record it is about (reminder, planting, circuit, sensor assignment, fertilizer, spot, season
    switch); ``measured`` marks an occurrence that exists only with a reading of the caller (it is missing from a
    derivation without that reading, which does not mean it is over).
    """

    key: str
    kind: str
    message_key: str
    data: dict[str, Any]
    due: datetime | None = None
    level: int = 0
    own_targets: tuple[str, ...] = ()  # targets stored on the reminder itself (notify, to-do, escalation recipients)
    reminder_id: str | None = None
    episodic: bool = False
    active: bool = True
    subject_id: str | None = None
    measured: bool = False


@dataclass(frozen=True, slots=True)
class Derived:
    """Occurrences of one run, key prefixes of conditions decided in this run, and inputs that were unknown."""

    occurrences: tuple[Occurrence, ...]
    resolved_prefixes: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Measured:
    """Readings the caller measured (recorder, forecast). ``None`` = not read in this run: markers stay as they are."""

    tank_forecasts: Mapping[str, Result] | None = None  # circuit id -> Result[tuple[TankForecast, ...]]
    watchdog: Mapping[tuple[str, str], Result] | None = None  # (circuit id, spot id) -> Result[WatchdogFinding]
    disease: Result | None = None  # Result[DiseaseRisk]
    season: Result | None = None  # Result[SeasonRecommendation]


@dataclass(frozen=True, slots=True)
class PlannedDelivery:
    """A message to send now (``measured``: an alarm from a sensor reading, see ``Occurrence``)."""

    key: str
    kind: str
    message_key: str
    data: dict[str, Any]
    targets: tuple[str, ...]
    level: int = 0
    reminder_id: str | None = None
    measured: bool = False


@dataclass(frozen=True, slots=True)
class PlanRow:
    """What happens with one occurrence in this run (for the preview)."""

    key: str
    kind: str
    status: str
    message_key: str
    data: dict[str, Any]
    due: datetime | None
    level: int
    targets: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Plan:
    """Deliveries of this run, the preview rows, markers to clear and markers whose level changes without a message."""

    deliveries: tuple[PlannedDelivery, ...]
    rows: tuple[PlanRow, ...]
    clear_keys: tuple[str, ...] = ()
    level_updates: dict[str, int] = field(default_factory=dict)
    silent_targets: dict[str, tuple[str, ...]] = field(default_factory=dict)
    quiet: bool = False
    notes: tuple[str, ...] = ()


# ---- settings -------------------------------------------------------------------------------------


def kind_setting(settings: AutomationSettings | None, kind: str) -> KindSetting:
    """The stored setting of a kind, or the default (on, developer-default lead time, the default channels)."""
    if settings is not None and kind in settings.kinds:
        return settings.kinds[kind]
    return KindSetting()


def lead_days(settings: AutomationSettings | None, kind: str) -> float | None:
    """Lead time of a kind in days: the user's value, else the developer default; ``None`` for condition kinds."""
    stored = kind_setting(settings, kind).lead_days
    return stored if stored is not None else LEAD_DAYS.get(kind)


def quiet_window(settings: AutomationSettings | None) -> tuple[str, str]:
    """Quiet hours ``(start, end)`` as ``HH:MM``: the user's values, else the developer defaults."""
    start = settings.quiet_start if settings is not None and settings.quiet_start is not None else QUIET_START
    end = settings.quiet_end if settings is not None and settings.quiet_end is not None else QUIET_END
    return start, end


def _in_window(window: tuple[str, str] | None, local_now: datetime) -> bool:
    if window is None:
        return False
    start, end = window
    if start == end:
        return False
    clock = local_now.strftime("%H:%M")
    if start < end:
        return start <= clock < end
    return clock >= start or clock < end


def in_quiet_hours(settings: AutomationSettings | None, local_now: datetime) -> bool:
    """True when ``local_now`` (local time) lies in the quiet hours of the greenhouse; equal start and end = none."""
    return _in_window(quiet_window(settings), local_now)


def break_quiet(settings: AutomationSettings | None, kind: str) -> tuple[bool, str]:
    """Whether a kind is delivered in any quiet hours, and where that comes from (``user`` or developer default).

    Own quiet hours of a kind mean it waits in them (also a kind that breaks through by default).
    """
    setting = kind_setting(settings, kind)
    if setting.break_quiet is not None:
        return setting.break_quiet, "user"
    if setting.quiet_start is not None and setting.quiet_end is not None:
        return False, "user"
    return BREAK_QUIET.get(kind, False), DEVELOPER_DEFAULT


def quiet_mode(settings: AutomationSettings | None, kind: str) -> str:
    """How the quiet hours apply to a kind: ``break`` (delivered in any), ``own`` (its own window) or ``global``."""
    if break_quiet(settings, kind)[0]:
        return "break"
    setting = kind_setting(settings, kind)
    return "own" if setting.quiet_start is not None and setting.quiet_end is not None else "global"


def kind_quiet_window(settings: AutomationSettings | None, kind: str) -> tuple[str, str] | None:
    """The quiet hours ``(start, end)`` that apply to a kind; ``None`` when it breaks through every quiet hour."""
    mode = quiet_mode(settings, kind)
    if mode == "break":
        return None
    if mode == "own":
        setting = kind_setting(settings, kind)
        return setting.quiet_start, setting.quiet_end  # type: ignore[return-value]
    return quiet_window(settings)


def kind_in_quiet_hours(settings: AutomationSettings | None, kind: str, local_now: datetime) -> bool:
    """True when a kind must wait at ``local_now`` (local time) because of its quiet hours."""
    return _in_window(kind_quiet_window(settings, kind), local_now)


def deliverable_kinds(settings: AutomationSettings | None, local_now: datetime, modules: Iterable[str]) -> set[str]:
    """The switched-on kinds of switched-on modules that may be delivered at ``local_now`` (outside their quiet hours)."""
    on = set(modules)
    return {
        kind.value
        for kind in AutomationKind
        if KIND_MODULES[kind] in on and kind_setting(settings, kind).enabled and not kind_in_quiet_hours(settings, kind, local_now)
    }


# ---- derive ---------------------------------------------------------------------------------------


def _get(repo: Repository | None, cls: type, record_id: str | None) -> Any:
    if repo is None or not record_id:
        return None
    try:
        return repo.get(cls, record_id)
    except DomainError:
        return None


def _local_day(when: datetime, tz: tzinfo) -> str:
    return when.astimezone(tz).date().isoformat()


def _crop_label(crop: Crop | None, crop_id: str, lang: str) -> str:
    """The name of a crop in the language of Home Assistant (the German common name in German, as the panel shows it)."""
    return localized.crop_label(crop.name, crop.common_names_de, lang) if crop is not None else crop_id


def _planting_label(planting: Planting, glob: Repository | None, lang: str = "en") -> str:
    """The name of a planting; without one the name of its crop (localized)."""
    return planting.name or _crop_label(_get(glob, Crop, planting.crop_id), planting.crop_id, lang)


def _plan_plantings(plan: AssistantPlan | None) -> set[str]:
    """The ids of the plantings an assistant plan created (its booked slots)."""
    if plan is None:
        return set()
    return {b.planting_id for i in plan.items for s in i.sets for b in s.bookings if b.planting_id}


def _care_task(text: str | None, rule: str | None, lang: str) -> str:
    """The task text of a care step: the care rule's text (a registry text localized), else the label of its key."""
    if text:
        return localized.care_text(text, lang)
    return localized.care_key_label(rule, lang) if rule else ""


def _assistant_message(kind: str, key: str, detail: str) -> str | None:
    if key.endswith("/start"):
        return _ASSISTANT_MESSAGES.get(f"start:{kind}")
    if kind in ("buy", "nutrient"):
        return _ASSISTANT_MESSAGES.get(f"{kind}:{detail}")
    return _ASSISTANT_MESSAGES.get(kind)


def _assistant_steps(  # noqa: PLR0913
    plan: AssistantPlan,
    glob: Repository,
    household: Mapping[str, Repository],
    entry_id: str,
    house: str,
    now: datetime,
    tz: tzinfo,
    lang: str = "en",
) -> tuple[list[Occurrence], list[str]]:
    """The dated, open steps of the active plan whose set has a slot booked in the entry ``entry_id``.

    Steps without a date (unknown in the crop data), done, waiting (slot still held), finished and cancelled steps give
    no occurrence; a set without any booking belongs to no greenhouse and is shown by the panel only.
    """
    found = plan_steps(glob, household, plan.id, now, tz)
    if found.value is None:
        return [], [f"steps of the planting assistant's plan unknown: {'; '.join(found.causes)}"]
    sets = {(i.wish_id, s.index): {b.entry_id for b in s.bookings} for i in plan.items for s in i.sets}
    out: list[Occurrence] = []
    for step in found.value:
        if step.due is None or step.status not in (STEP_DUE, STEP_OPEN):
            continue
        if step.entry_id is not None:  # a nutrient step belongs to the entry of its circuit
            if step.entry_id != entry_id:
                continue
        elif entry_id not in sets.get((step.wish_id, step.set_index), set()):
            continue
        message = _assistant_message(step.kind, step.key, step.detail)
        if message is None:
            continue
        crop = _get(glob, Crop, step.crop_id)
        label = _crop_label(crop, step.crop_id, lang)
        if step.kind == "nutrient":
            circuit = _get(household.get(entry_id), Circuit, step.circuit_id) if step.circuit_id else None
            label = circuit.name if circuit is not None else house
        due = datetime.combine(step.due, datetime.min.time(), tzinfo=tz)  # the local day of the step
        out.append(
            Occurrence(
                key=f"assistant_step:{plan.id}:{step.key}:{step.due.isoformat()}",
                kind=AutomationKind.ASSISTANT_STEP,
                message_key=message,
                data={"greenhouse": house, "subject": label, "crop": label, "date": step.due.isoformat(),
                      "task": _care_task(step.text, step.rule, lang), "plan_id": plan.id},
                due=due,
                subject_id=step.key,
            )
        )
    return out, []


def derive(  # noqa: C901, PLR0912, PLR0913, PLR0915
    entry: Repository,
    glob: Repository | None,
    greenhouse_id: str,
    now: datetime,
    tz: tzinfo,
    measured: Measured,
    modules: Iterable[str],
    *,
    entry_id: str | None = None,
    household: Mapping[str, Repository] | None = None,
    lang: str = "en",
) -> Derived:
    """Occurrences of a greenhouse entry at ``now`` (UTC-aware). Demo records never produce an occurrence.

    ``modules`` are the codes of the switched-on modules; kinds of other modules are skipped (named in the notes).
    Inputs that are unknown in this run are named in the notes and leave their markers as they are. The steps of the
    planting assistant's plan need ``entry_id`` (this entry) and ``household`` (every loaded greenhouse entry by id,
    this one included): the steps of a set follow its plantings across the household.
    """
    on = set(modules)
    context = ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob)
    greenhouse = _get(entry, Greenhouse, greenhouse_id)
    house = greenhouse.name if greenhouse is not None else ""
    out: list[Occurrence] = []
    resolved: list[str] = []
    notes: list[str] = []
    skipped = sorted({kind for kind, code in KIND_MODULES.items() if code not in on})
    if skipped:
        notes.append(note("misc.module_switched_off_kinds_not", skipped=', '.join(skipped)))

    def wanted(kind: str) -> bool:
        return KIND_MODULES[kind] in on

    circuits = [c for c in entry.list(Circuit) if isinstance(c, Circuit) and not c.demo]
    plan = active_plan(glob) if glob is not None else None
    # Developer decision 104: the plan's steps replace the planned steps and phase care tasks of its own plantings.
    by_plan = _plan_plantings(plan)

    # Interval reminders (F): due time from next_due / last_done; escalation level after the due time.
    if wanted(AutomationKind.INTERVAL_REMINDER):
        for reminder in entry.list(Reminder):
            if not isinstance(reminder, Reminder) or reminder.demo or not reminder.enabled:
                continue
            if reminder.trigger.kind is TriggerKind.OPERATING_HOURS:
                # Stage LR: due as soon as the lamp ran the hours; the key changes with each "done", so it is sent once per round.
                if RemindersModule(context).hours_due(reminder):
                    targets = [reminder.notify_target, reminder.todo_entity_id]
                    out.append(
                        Occurrence(
                            key=f"reminder:{reminder.id}:hours:{reminder.hours_at_done or 0.0:g}",
                            kind=AutomationKind.INTERVAL_REMINDER,
                            message_key="reminder_due",
                            data={"greenhouse": house, "subject": reminder.name, "name": reminder.name, "level": 0,
                                  "date": _local_day(now, tz)},
                            due=now,
                            level=0,
                            own_targets=tuple(dict.fromkeys(t for t in targets if t)),
                            reminder_id=reminder.id,
                            subject_id=reminder.id,
                        )
                    )
                continue
            if reminder.trigger.kind is not TriggerKind.INTERVAL:
                continue
            due = RemindersModule.due_time(reminder)
            if due is None:
                continue
            overdue_h = (now - due).total_seconds() / 3600
            level = sum(1 for step in reminder.escalation if step.after_hours <= overdue_h) if due <= now else 0
            targets = [reminder.notify_target, reminder.todo_entity_id, *(s.recipient for s in reminder.escalation[:level])]
            out.append(
                Occurrence(
                    key=f"reminder:{reminder.id}:{due.isoformat()}",
                    kind=AutomationKind.INTERVAL_REMINDER,
                    message_key="reminder_escalated" if level else "reminder_due",
                    data={"greenhouse": house, "subject": reminder.name, "name": reminder.name, "level": level,
                          "date": _local_day(due, tz)},
                    due=due,
                    level=level,
                    own_targets=tuple(dict.fromkeys(t for t in targets if t)),
                    reminder_id=reminder.id,
                    subject_id=reminder.id,
                )
            )

    # Planted dates of plantings (planned sowing, transplanting, first harvest) and the confirmation of a start that has
    # passed, from the task list of module J.
    if wanted(AutomationKind.PLANNED_STEP):
        tasks = ALL_MODULES["J"](context).upcoming_tasks(greenhouse_id, 10**6, now)
        for task in tasks.value or ():
            if task.title_key not in _PLANNED_MESSAGES:
                continue
            planting = _get(entry, Planting, task.subject_id)
            if planting is None or planting.demo or planting.id in by_plan:
                continue
            # Developer decision 14: the request to confirm a passed start is repeated until the start is confirmed: its
            # level is the number of local days since the planned start, so a new day sends it once more (a to-do list
            # keeps its one item). Planned steps keep level 0: sent once.
            level = 0
            if task.title_key == "confirm_start" and task.due <= now:
                level = (now.astimezone(tz).date() - task.due.astimezone(tz).date()).days
            out.append(
                Occurrence(
                    key=f"{task.title_key}:{planting.id}:{_local_day(task.due, tz)}",
                    kind=AutomationKind.PLANNED_STEP,
                    message_key=_PLANNED_MESSAGES[task.title_key],
                    data={"greenhouse": house, "subject": _planting_label(planting, glob, lang),
                          "planting": _planting_label(planting, glob, lang), "date": _local_day(task.due, tz)},
                    due=task.due,
                    level=level,
                    subject_id=planting.id,
                )
            )

    nutrient = ALL_MODULES["D"](context)
    # Tank change advice (D): due when the interval since the last recorded change ends, or now when the top-up fired.
    if wanted(AutomationKind.TANK_CHANGE):
        for circuit in circuits:
            advice = nutrient.advise_tank_change(circuit.id, now)
            if advice.value is None:
                continue  # no recorded tank change yet: nothing to count from (normal, not a note per run)
            value = advice.value
            last = now - timedelta(days=value.days_since_change)
            due = now if value.trigger == "topup_ratio" or value.days_remaining < 0 else now + timedelta(days=value.days_remaining)
            out.append(
                Occurrence(
                    key=f"tank_change:{circuit.id}:{_local_day(last, tz)}",
                    kind=AutomationKind.TANK_CHANGE,
                    message_key="auto_tank_change",
                    data={"greenhouse": house, "subject": circuit.name, "circuit": circuit.name, "date": _local_day(due, tz)},
                    due=due,
                    subject_id=circuit.id,
                )
            )

    # Probe calibration (D): due when the interval since the last recorded calibration ends. A probe that was never
    # calibrated has nothing to count from and gives no message (like the tank change).
    if wanted(AutomationKind.PROBE_CALIBRATION):
        for probe in nutrient.probe_calibration(now).value or ():
            assignment = _get(entry, SensorAssignment, probe.assignment_id)
            if probe.calibrated_at is None or assignment is None or assignment.demo:
                continue
            due = probe.calibrated_at + timedelta(days=probe.interval_days)
            label = assignment.name or probe.entity_id
            out.append(
                Occurrence(
                    key=f"probe_calibration:{probe.assignment_id}:{_local_day(probe.calibrated_at, tz)}",
                    kind=AutomationKind.PROBE_CALIBRATION,
                    message_key="auto_probe_calibration",
                    data={"greenhouse": house, "subject": label, "sensor": label, "date": _local_day(due, tz)},
                    due=due,
                    subject_id=probe.assignment_id,
                )
            )

    # Tank empty in X days (D, level forecast measured by the caller): an episode per tank.
    if wanted(AutomationKind.TANK_EMPTY) and measured.tank_forecasts is not None:
        names = {c.id: c.name for c in circuits}
        for circuit_id, result in measured.tank_forecasts.items():
            if circuit_id not in names:
                continue
            if result.value is None:
                notes.append(note(
                    "misc.tank_forecast_unknown",
                    names=names[circuit_id],
                    causes=result.causes,
                ))
                continue
            for forecast in result.value:
                tank = _get(entry, Tank, forecast.tank_id)
                if tank is not None and tank.demo:
                    continue
                tank_name = forecast.tank_name or (tank.name if tank is not None else names[circuit_id])
                days = forecast.days_until_empty
                out.append(
                    Occurrence(
                        key=f"tank_empty:{circuit_id}:{forecast.tank_id or 'circuit'}",
                        kind=AutomationKind.TANK_EMPTY,
                        message_key="auto_tank_empty",
                        data={"greenhouse": house, "subject": tank_name, "tank": tank_name, "circuit": names[circuit_id],
                              "days": round(days, 1)},
                        due=now + timedelta(days=max(days, 0.0)),
                        episodic=True,
                        subject_id=circuit_id,
                        measured=True,
                    )
                )

    # Fertilizer to reorder (D; kind key "fertilizer_empty" kept for the stored settings and markers): the remaining
    # stock is at or below the reorder threshold (own value or developer default, decision 32). Fertilizers of the
    # recipes of this entry's circuits or dosed in this entry.
    if wanted(AutomationKind.FERTILIZER_EMPTY) and glob is not None:
        own = {c.id for c in circuits}
        used = {f for r in glob.list(Recipe) if isinstance(r, Recipe) and r.circuit_id in own for f in (i.fertilizer_id for i in r.items)}
        used |= {f for e in entry.list(CircuitEvent) if isinstance(e, CircuitEvent) for f in e.fertilizer_ml}
        for fertilizer in glob.list(Fertilizer):
            if not isinstance(fertilizer, Fertilizer) or fertilizer.demo or fertilizer.id not in used or fertilizer.stock_ml is None:
                continue
            stock = nutrient.fertilizer_stock(fertilizer.id)
            if stock.value is None:
                notes.append(note(
                    "misc.stock_unknown",
                    fertilizer_name=fertilizer.name,
                    causes=stock.causes,
                ))
                continue
            value = stock.value
            out.append(
                Occurrence(
                    key=f"fertilizer_empty:{fertilizer.id}",
                    kind=AutomationKind.FERTILIZER_EMPTY,
                    message_key="auto_fertilizer_empty",
                    data={"greenhouse": house, "subject": fertilizer.name, "fertilizer": fertilizer.name,
                          "remaining": round(value.remaining_ml), "threshold": round(value.reorder_threshold_ml or 0.0)},
                    episodic=True,
                    active=value.reorder_warning is True,
                    subject_id=fertilizer.id,
                )
            )

    # Irrigation watchdog (G, measured): an episode per spot; more missed cycles = a higher level, sent again.
    if wanted(AutomationKind.IRRIGATION_WATCHDOG) and measured.watchdog is not None:
        names = {c.id: c.name for c in circuits}
        for (circuit_id, spot_id), result in measured.watchdog.items():
            spot = _get(entry, Spot, spot_id)
            if circuit_id not in names or spot is None or spot.demo:
                continue
            if result.value is None:
                notes.append(note(
                    "misc.irrigation_check_unknown",
                    spot_name=spot.name,
                    causes=result.causes,
                ))
                continue
            finding = result.value
            out.append(
                Occurrence(
                    key=f"watchdog:{circuit_id}:{spot_id}",
                    kind=AutomationKind.IRRIGATION_WATCHDOG,
                    message_key="auto_watchdog",
                    data={"greenhouse": house, "subject": spot.name, "spot": spot.name, "circuit": names[circuit_id],
                          "level": finding.escalation_level},
                    level=finding.escalation_level,
                    episodic=True,
                    active=not finding.flow_ok,
                    subject_id=spot_id,
                    measured=True,
                )
            )

    # Disease risk (G, measured): one episode; "high" after "watch" is sent again.
    if wanted(AutomationKind.DISEASE_RISK) and measured.disease is not None:
        risk = measured.disease.value
        if risk is None:
            notes.append(note("misc.disease_risk_unknown", causes=measured.disease.causes))
        else:
            level = {"watch": 1, "high": 2}.get(risk.level, 0)
            out.append(
                Occurrence(
                    key="disease_risk",
                    kind=AutomationKind.DISEASE_RISK,
                    message_key="auto_disease_high" if level == 2 else "auto_disease_watch",  # noqa: PLR2004
                    data={"greenhouse": house, "subject": house, "rules": ", ".join(localized.rule_label(r, lang) for r in risk.fired) or "-"},
                    level=level,
                    episodic=True,
                    active=level > 0,
                    subject_id=greenhouse_id,
                    measured=True,
                )
            )

    # Season mode recommendation (C, measured): sent when the recommended mode differs from the active one.
    if wanted(AutomationKind.SEASON_MODE) and measured.season is not None:
        rec = measured.season.value
        if rec is None:
            notes.append(note(
                "misc.season_recommendation_unknown",
                causes=measured.season.causes,
            ))
        elif greenhouse is not None and rec.current_mode_id != greenhouse.season_mode_id:
            notes.append(note("misc.season_recommendation_was_made_another"))
        else:
            resolved.append("season:")
            if rec.changed:
                mode = rec.season_mode_name or rec.season_mode_id
                out.append(
                    Occurrence(
                        key=f"season:{rec.current_mode_id or '-'}:{rec.season_mode_id}",
                        kind=AutomationKind.SEASON_MODE,
                        message_key="auto_season_mode",
                        data={"greenhouse": house, "subject": mode, "mode": mode, "mode_id": rec.season_mode_id},
                        episodic=True,
                        subject_id=rec.season_mode_id,
                        measured=True,
                    )
                )

    # The active season mode was set by the automatic season switch (developer decision 31): told once per switch.
    switched = active_mode_change(entry, greenhouse) if greenhouse is not None and wanted(AutomationKind.SEASON_MODE) else None
    if switched is not None and switched.automatic and switched.at is not None:
        mode_record = _get(glob, SeasonMode, switched.to_mode_id)
        mode = mode_record.name if mode_record is not None else switched.to_mode_id
        out.append(
            Occurrence(
                key=f"season_switched:{switched.id}",
                kind=AutomationKind.SEASON_MODE,
                message_key="auto_season_switched",
                data={"greenhouse": house, "subject": mode, "mode": mode, "mode_id": switched.to_mode_id,
                      "date": _local_day(switched.at, tz)},
                due=switched.at,
                subject_id=switched.id,
            )
        )

    # Care tasks of phase reminders (F): only with care rules of the crop (none in the register yet).
    if wanted(AutomationKind.PHASE_CARE):
        reminders = ALL_MODULES["F"](context)
        spot_ids = {s.id for s in entry.list(Spot) if isinstance(s, Spot) and s.greenhouse_id == greenhouse_id}
        slot_ids = {s.id for s in entry.list(Slot) if isinstance(s, Slot) and s.spot_id in spot_ids}
        here = {o.planting_id for o in entry.list(Occupancy) if isinstance(o, Occupancy) and o.slot_id in slot_ids and o.end is None}
        for planting in entry.list(Planting):
            if not isinstance(planting, Planting) or planting.demo or planting.id not in here or planting.id in by_plan:
                continue
            if effective_status(planting, first_start(entry, planting.id), now) is not PlantingStatus.ACTIVE:
                continue
            for task in reminders.derive_phase_tasks(planting.id, now).value or ():
                label = _planting_label(planting, glob, lang)
                out.append(
                    Occurrence(
                        key=f"phase_care:{planting.id}:{task.care_rule}:{task.due.isoformat()}",
                        kind=AutomationKind.PHASE_CARE,
                        message_key="auto_phase_care",
                        data={"greenhouse": house, "subject": label, "planting": label, "task": localized.care_key_label(task.care_rule, lang)},
                        due=task.due,
                        reminder_id=None,  # the done button of the companion app is for interval reminders
                        subject_id=task.reminder_id or None,
                    )
                )

    # Steps of the planting assistant's plan (B, stage W2-B): dated, open steps of the sets booked in this entry.
    if wanted(AutomationKind.ASSISTANT_STEP) and plan is not None and glob is not None:
        if entry_id is None or household is None:
            notes.append(note("misc.household_entries_not_given_steps"))
        else:
            steps, step_notes = _assistant_steps(plan, glob, household, entry_id, house, now, tz, lang)
            out.extend(steps)
            notes.extend(step_notes)

    return Derived(tuple(out), tuple(resolved), tuple(notes))


# ---- plan -----------------------------------------------------------------------------------------


def plan(  # noqa: C901, PLR0912
    derived: Derived,
    settings: AutomationSettings | None,
    markers: Mapping[str, DeliveryMarker],
    now: datetime,
    tz: tzinfo,
) -> Plan:
    """Decide what is sent now. Pure: nothing is sent and the markers are not changed here.

    Channel order: the reminder's own targets, else the kind's channels, else the default channels; without any the
    occurrence waits (status ``no_channel``). When an occurrence is sent again at a higher level, to-do lists that
    already got it are left out (one item per occurrence); if only those remain, the level is raised without a message.
    Each kind waits in its own quiet hours (``kind_quiet_window``); kinds that break through come first, so the per-run
    cap never holds an alarm back behind ordinary reminders. ``Plan.quiet`` is the quiet hours of the greenhouse.
    """
    local = now.astimezone(tz)
    quiet = in_quiet_hours(settings, local)
    defaults = settings.default_channels if settings is not None else ()
    rows: list[PlanRow] = []
    deliveries: list[PlannedDelivery] = []
    clear: list[str] = []
    levels: dict[str, int] = {}
    silent: dict[str, tuple[str, ...]] = {}
    active_keys: set[str] = set()

    def row(occ: Occurrence, status: str, targets: tuple[str, ...] = ()) -> None:
        rows.append(PlanRow(occ.key, occ.kind, status, occ.message_key, occ.data, occ.due, occ.level, targets))

    def order(occ: Occurrence) -> tuple[int, datetime, str]:
        return (0 if break_quiet(settings, occ.kind)[0] else 1, occ.due or now, occ.key)

    for occ in sorted(derived.occurrences, key=order):
        setting = kind_setting(settings, occ.kind)
        lead = lead_days(settings, occ.kind) or 0.0
        marker = markers.get(occ.key)
        if not occ.active or (occ.due is not None and now < occ.due - timedelta(days=lead)):
            if occ.episodic and marker is not None:
                clear.append(occ.key)  # the condition is over (or not near any more): the next episode is sent again
            row(occ, "not_due" if occ.active else "ok")
            continue
        active_keys.add(occ.key)
        if not setting.enabled:
            row(occ, "kind_off")
            continue
        if marker is not None and marker.level >= occ.level:
            if marker.level > occ.level:
                levels[occ.key] = occ.level  # fell back: a rise again is sent again
            row(occ, "sent", marker.targets)
            continue
        targets = occ.own_targets or setting.channels or defaults
        if not targets:
            row(occ, "no_channel")
            continue
        if marker is not None:
            targets = tuple(t for t in targets if not (t.startswith("todo.") and t in marker.targets))
            if not targets:
                levels[occ.key] = occ.level
                silent[occ.key] = marker.targets
                row(occ, "sent", marker.targets)
                continue
        if kind_in_quiet_hours(settings, occ.kind, local):
            row(occ, "quiet_hours", targets)
            continue
        if len(deliveries) >= MAX_MESSAGES_PER_RUN:
            row(occ, "deferred", targets)
            continue
        deliveries.append(
            PlannedDelivery(occ.key, occ.kind, occ.message_key, occ.data, targets, occ.level, occ.reminder_id, occ.measured)
        )
        row(occ, "send", targets)

    present = {o.key for o in derived.occurrences}
    for key, marker in markers.items():
        if key in clear or key in active_keys:
            continue
        if any(key.startswith(prefix) for prefix in derived.resolved_prefixes):
            clear.append(key)  # e.g. another season mode is recommended now, or none differs from the active one
        elif key not in present and marker.sent_at is not None and now - marker.sent_at > timedelta(days=MARKER_RETENTION_DAYS):
            clear.append(key)  # the occurrence is gone (done, ended, archived): keep the log bounded
    return Plan(tuple(deliveries), tuple(rows), tuple(clear), levels, silent, quiet, derived.notes)


def apply_sent(
    markers: Mapping[str, DeliveryMarker], plan_: Plan, sent: Mapping[str, tuple[str, ...]], now: datetime
) -> dict[str, DeliveryMarker]:
    """New marker map after a run: cleared keys removed, level changes applied, sent deliveries recorded.

    ``sent`` maps the key of every delivery that at least one target accepted to the accepted targets. A delivery no
    target accepted gets no marker and is tried again in the next run.
    """
    result = {k: v for k, v in markers.items() if k not in plan_.clear_keys}
    for key, level in plan_.level_updates.items():
        if key in result:
            old = result[key]
            result[key] = DeliveryMarker(kind=old.kind, sent_at=old.sent_at, level=level, targets=old.targets, reminder_id=old.reminder_id)
    by_key = {d.key: d for d in plan_.deliveries}
    for key, targets in sent.items():
        delivery = by_key.get(key)
        if delivery is None or not targets:
            continue
        before = result.get(key)
        merged = tuple(dict.fromkeys((*(before.targets if before else ()), *targets)))
        result[key] = DeliveryMarker(kind=delivery.kind, sent_at=now, level=delivery.level, targets=merged, reminder_id=delivery.reminder_id)
    return result

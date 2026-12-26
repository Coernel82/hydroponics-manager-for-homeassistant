"""Module F "Erinnerungen und Aufgaben" (spec section 5 F): recurring and phase-based reminders.

Stage: V1. Partly filled (session 8): ``list_due`` and ``mark_done`` work for interval reminders, and
``derive_phase_tasks`` lists the care rules a phase reminder links to the current phase of a planting.
``deliver`` sends one reminder through the ``Notifier`` interface (notify target, to-do list and the recipients of the
passed escalation steps); with the dummy notifier nothing is sent and the result is unknown. Nothing remembers that a
reminder was delivered, so every call sends again; the caller decides when to call.
State reminders (watched entity above/below a value) are not evaluated: they need sensor readings.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ..care_defaults import DEVELOPER_DEFAULT, care_interval
from ..crop_values import care_intervals
from ..errors import DomainError, ValidationFailed
from ..model.crops import Crop
from ..model.lighting import GrowLight
from ..model.planting import Planting, PlantingEvent, PlantingEventKind
from ..model.reminder import EscalationStep, Reminder, TriggerKind
from ..status import Result, combine
from .base import FunctionModule, ModuleInfo, Stage
from ..texts import note


@dataclass(frozen=True, slots=True)
class DueReminder:
    """A reminder that is due now."""

    reminder_id: str
    due_since: datetime
    escalation_level: int


@dataclass(frozen=True, slots=True)
class PhaseTask:
    """A care task derived from a registry care rule for a planting phase (``reminder_id``: the phase reminder)."""

    planting_id: str
    care_rule: str
    due: datetime
    reminder_id: str = ""


#: Fields of ``edited_reminder`` that belong to one kind of trigger only.
_KIND_FIELDS = {
    "interval_days": TriggerKind.INTERVAL,
    "hours_threshold": TriggerKind.OPERATING_HOURS,
    "phase_id": TriggerKind.PHASE,
    "care_rule": TriggerKind.PHASE,
}


def edited_reminder(  # noqa: PLR0913
    reminder: Reminder,
    *,
    name: str | None = None,
    interval_days: float | None = None,
    hours_threshold: float | None = None,
    phase_id: str | None = None,
    care_rule: str | None = None,
    next_due: datetime | None = None,
    notify_target: str | None = None,
    todo_entity_id: str | None = None,
    escalation: list[tuple[float, str]] | None = None,
    clear: tuple[str, ...] = (),
) -> Reminder:
    """The reminder with the given fields changed (stage PR, ``update_reminder``); a field left out stays as it is.

    ``escalation`` is the complete new list of steps ``(after_days, recipient)`` (an empty list removes them); the steps
    must be ascending in time (``escalation_not_ascending``) and have a recipient. ``clear`` names fields to remove:
    ``notify_target``, ``todo_entity_id``, ``next_due``, ``escalation``. A trigger field of another kind than the
    reminder's is refused (``reminder_field_not_for_kind``). When the interval of a reminder that was done changes and
    its due time was the one derived from the old interval, the due time follows the new interval. Validates; raises
    ``ValidationFailed``. The stored unit of an escalation delay stays hours.
    """
    given = {"interval_days": interval_days, "hours_threshold": hours_threshold, "phase_id": phase_id, "care_rule": care_rule}
    kind = reminder.trigger.kind
    for field_name, value in given.items():
        if value is not None and _KIND_FIELDS[field_name] is not kind:
            raise ValidationFailed("reminder_field_not_for_kind", field=field_name, kind=kind.value)
    for field_name in clear:
        if field_name not in ("notify_target", "todo_entity_id", "next_due", "escalation"):
            raise ValidationFailed("reminder_field_not_clearable", field=field_name)
    trigger = dataclasses.replace(
        reminder.trigger,
        **{k: v for k, v in given.items() if v is not None},
    )
    changes: dict[str, object] = {"trigger": trigger}
    if name is not None:
        if not name.strip():
            raise ValidationFailed("name_required")
        changes["name"] = name.strip()
    if notify_target is not None:
        changes["notify_target"] = notify_target or None
    if todo_entity_id is not None:
        changes["todo_entity_id"] = todo_entity_id or None
    for field_name in clear:
        changes[field_name if field_name != "escalation" else "escalation"] = () if field_name == "escalation" else None
    if escalation is not None:
        changes["escalation"] = tuple(EscalationStep.from_days(days, recipient) for days, recipient in escalation)
    if next_due is not None:
        changes["next_due"] = next_due
    elif (
        interval_days is not None and "next_due" not in clear and reminder.last_done is not None
        and reminder.trigger.interval_days is not None
        and reminder.next_due == reminder.last_done + timedelta(days=reminder.trigger.interval_days)
    ):
        changes["next_due"] = reminder.last_done + timedelta(days=interval_days)
    edited = dataclasses.replace(reminder, **changes)  # type: ignore[arg-type]
    edited.validate()
    return edited


class RemindersModule(FunctionModule):
    """Reminders: due calculation, phase-based care tasks, marking done and delivery."""

    info = ModuleInfo(
        code="F",
        key="reminders",
        stage=Stage.V1,
        operations=("list_due", "derive_phase_tasks", "deliver", "mark_done"),
    )

    def _reminders(self) -> list[Reminder]:
        repo = self.context.repository
        return [r for r in repo.list(Reminder) if isinstance(r, Reminder)] if repo is not None else []

    @staticmethod
    def _due_since(reminder: Reminder) -> datetime | None:
        """Due time of an interval reminder: ``next_due``, else ``last_done`` plus the interval, else unknown."""
        if reminder.next_due is not None:
            return reminder.next_due
        if reminder.last_done is not None and reminder.trigger.interval_days is not None:
            return reminder.last_done + timedelta(days=reminder.trigger.interval_days)
        return None

    @staticmethod
    def due_time(reminder: Reminder) -> datetime | None:
        """Public due time of a reminder (``next_due``, else ``last_done`` plus the interval), unknown as ``None``."""
        return RemindersModule._due_since(reminder)

    def hours_due(self, reminder: Reminder) -> bool | None:
        """Whether an operating-hours reminder is due: the lamp ran ``hours_threshold`` hours since the last "done".

        ``None`` = not known (the lamp is missing or archived, or its hours are not counted yet).
        """
        repo = self.context.repository
        if repo is None or not reminder.subject_id or reminder.trigger.hours_threshold is None:
            return None
        try:
            light = repo.get(GrowLight, reminder.subject_id)
        except DomainError:
            return None
        hours = light.operating_hours  # type: ignore[attr-defined]
        if light.archived or hours is None:  # type: ignore[attr-defined]
            return None
        return hours - (reminder.hours_at_done or 0.0) >= reminder.trigger.hours_threshold

    @staticmethod
    def _escalation_level(reminder: Reminder, since: datetime, now: datetime) -> int:
        """Number of escalation steps whose delay has passed since the reminder became due."""
        overdue_hours = (now - since).total_seconds() / 3600
        return sum(1 for step in reminder.escalation if step.after_hours <= overdue_hours)

    def list_due(self, now: datetime) -> Result[tuple[DueReminder, ...]]:
        """Return the enabled interval reminders that are due at ``now``, most overdue first.

        The escalation level is the number of escalation steps whose delay has passed since the reminder became
        due. Interval reminders with neither ``next_due`` nor ``last_done`` have no start point and are skipped;
        phase and state reminders are not evaluated here. Both are named in the assumptions.
        """
        if self.context.repository is None:
            return Result.unknown(note("planning.no_repository"))
        due: list[DueReminder] = []
        skipped: list[str] = []
        hours_used = False
        for reminder in self._reminders():
            if reminder.archived or not reminder.enabled:
                continue
            if reminder.trigger.kind is TriggerKind.OPERATING_HOURS:
                hours_due = self.hours_due(reminder)
                if hours_due is None:
                    skipped.append(note("reminders.lamp_hours_unknown", name=reminder.name or reminder.id))
                elif hours_due:
                    due.append(DueReminder(reminder.id, now, 0))
                    hours_used = True
                continue
            if reminder.trigger.kind is not TriggerKind.INTERVAL:
                skipped.append(note("reminders.trigger_not_evaluated", name=reminder.name or reminder.id, kind=reminder.trigger.kind.value))
                continue
            since = self._due_since(reminder)
            if since is None:
                skipped.append(note("reminders.no_start_point", name=reminder.name or reminder.id))
                continue
            if since > now:
                continue
            due.append(DueReminder(reminder.id, since, self._escalation_level(reminder, since, now)))
        due.sort(key=lambda d: d.due_since)
        if hours_used:
            skipped.append(note("reminders.hours_reminder_due_now"))
        if skipped:
            return Result.estimated(tuple(due), skipped)
        return Result.valid(tuple(due))

    def derive_phase_tasks(self, planting_id: str, now: datetime) -> Result[tuple[PhaseTask, ...]]:
        """Return the care tasks that phase reminders link to the current phase of a planting.

        A phase reminder names a crop, a phase (by its key) and a care rule key of that crop. The current phase is the
        last ``phase_change`` event of the planting up to ``now``; a planting without one has no known phase, hence
        unknown. The task is due when the phase was entered, or, if the care rule has an interval and the reminder was
        done before, that interval after ``last_done``. A care rule without any interval is a task once per phase: done
        in the current phase (``last_done`` at or after the phase was entered), it is not listed again. A registry rule
        without an interval uses the developer default of ``core/care_defaults.py`` (named in the assumptions; an own
        rule with the same key and an interval wins). ``last_done`` belongs to the reminder, so marking it done counts
        for every planting of that crop in that phase.
        """
        repo, glob = self.context.repository, self.context.global_repository
        if repo is None or glob is None:
            return Result.unknown(note("planning.no_repository"))
        try:
            planting = repo.get(Planting, planting_id)
        except DomainError:
            return Result.unknown(note("reminders.planting_not_found", planting_id=planting_id))
        changes = [
            e
            for e in repo.list(PlantingEvent)
            if isinstance(e, PlantingEvent)
            and e.planting_id == planting.id
            and e.kind is PlantingEventKind.PHASE_CHANGE
            and e.time is not None
            and e.time <= now
            and e.phase_id
        ]
        if not changes:
            return Result.unknown(note(
                "reminders.planting_has_no_recorded_phase",
                planting_id=planting_id,
            ))
        current = max(changes, key=lambda e: e.time)  # type: ignore[arg-type, return-value]
        try:
            crop = glob.get(Crop, planting.crop_id)
        except DomainError:
            return Result.unknown(note("assistant.crop_not_found", crop_id=planting.crop_id))
        rules = {rule.key: rule for rule in crop.care_rules}  # type: ignore[attr-defined]
        # sourced intervals of the registry rules (stage R-int), for the variety of the planting
        sourced = care_intervals(glob, crop, planting.variety)  # type: ignore[arg-type]
        tasks: list[PhaseTask] = []
        defaults: list[str] = []
        for reminder in self._reminders():
            trigger = reminder.trigger
            if reminder.archived or not reminder.enabled or trigger.kind is not TriggerKind.PHASE:
                continue
            if trigger.crop_id != planting.crop_id or trigger.phase_id != current.phase_id:
                continue
            rule = rules.get(trigger.care_rule or "")
            if rule is None:
                continue
            registry = sourced.get(rule.key)
            interval, origin = care_interval(crop.id, rule, registry.value if registry is not None else None)
            if origin == DEVELOPER_DEFAULT and interval is not None:
                defaults.append(note("reminders.care_rule_interval_developer_default", key=rule.key, interval=interval))
            elif registry is not None and origin == "registry" and rule.interval_days is None:
                defaults.append(note("reminders.care_rule_registry", key=rule.key, text=registry.assumption()))
            due = current.time
            if interval is None and reminder.last_done is not None and reminder.last_done >= current.time:  # type: ignore[operator]
                continue  # a task once per phase, already done in this phase
            if reminder.last_done is not None and interval is not None:
                due = max(due, reminder.last_done + timedelta(days=interval))  # type: ignore[type-var]
            tasks.append(PhaseTask(planting.id, rule.key, due, reminder.id))  # type: ignore[arg-type]
        tasks.sort(key=lambda t: t.due)
        return Result.estimated(
            tuple(tasks),
            [
                note("reminders.current_phase_last_recorded_phase"),
                note("reminders.only_phase_reminders_that_name"),
                *dict.fromkeys(defaults),
            ],
        )

    def deliver(self, reminder_id: str, now: datetime) -> Result[bool]:
        """Send a reminder through the notifier and return whether every target accepted it.

        Targets are the notify target and the to-do list of the reminder plus the recipient of every escalation
        step that has passed at ``now`` (interval reminders only; for phase and state reminders there is no due time,
        so the level is 0, named in the assumptions). Without any target nothing is sent and the result is unknown.
        The message is a key plus plain data; the notifier renders the text. The reminder is not changed, so a
        second call sends again.
        """
        repo = self.context.repository
        if repo is None:
            return Result.unknown(note("planning.no_repository"))
        try:
            reminder = repo.get(Reminder, reminder_id)
        except DomainError:
            return Result.unknown(note("reminders.reminder_not_found", reminder_id=reminder_id))
        if reminder.archived or not reminder.enabled:  # type: ignore[attr-defined]
            return Result.unknown(note(
                "reminders.reminder_archived_or_disabled",
                reminder_id=reminder_id,
            ))
        since = self._due_since(reminder)  # type: ignore[arg-type]
        interval = reminder.trigger.kind is TriggerKind.INTERVAL  # type: ignore[attr-defined]
        level = self._escalation_level(reminder, since, now) if interval and since is not None and since <= now else 0  # type: ignore[arg-type]
        targets = [reminder.notify_target, reminder.todo_entity_id]  # type: ignore[attr-defined]
        targets += [step.recipient for step in reminder.escalation[:level]]  # type: ignore[attr-defined]
        targets = list(dict.fromkeys(t for t in targets if t))
        if not targets:
            return Result.unknown(note(
                "reminders.reminder_has_no_notify_target",
                reminder_id=reminder_id,
            ))
        data = {
            "reminder_id": reminder.id,  # type: ignore[attr-defined]
            "name": reminder.name,  # type: ignore[attr-defined]
            "subject_id": reminder.subject_id,  # type: ignore[attr-defined]
            "trigger": reminder.trigger.kind.value,  # type: ignore[attr-defined]
            "due_since": since.isoformat() if since is not None else None,
            "level": level,
        }
        key = "reminder_escalated" if level > 0 else "reminder_due"
        results: list[Result] = []
        for target in targets:
            sent = self.context.interfaces.notifier.notify(target, key, data)
            if sent.value is False:
                sent = Result.unknown(note("reminders.target_did_not_accept_reminder", target=target))
            results.append(sent)
        if not interval:
            results.append(Result.estimated(True, [note(
                "reminders.escalation_evaluated_interval_reminders_",
            )]))
        return combine(True, results)

    def mark_done(self, reminder_id: str, when: datetime) -> Result[datetime]:
        """Mark a reminder as done at ``when``.

        An interval reminder returns its next due time (``when`` plus the interval). A phase reminder (stage D2) stores
        ``when`` as its ``last_done`` and returns it: its care task comes again after the care interval in the same
        phase (or, without an interval, not again in this phase; see ``derive_phase_tasks``). A state reminder has no
        due time, so it is not changed and the result is unknown.
        """
        repo = self.context.repository
        if repo is None:
            return Result.unknown(note("planning.no_repository"))
        try:
            reminder = repo.get(Reminder, reminder_id)
        except DomainError:
            return Result.unknown(note("reminders.reminder_not_found", reminder_id=reminder_id))
        if reminder.archived:  # type: ignore[attr-defined]
            return Result.unknown(note("reminders.reminder_archived", reminder_id=reminder_id))
        trigger = reminder.trigger  # type: ignore[attr-defined]
        if trigger.kind is TriggerKind.PHASE:
            repo.update(dataclasses.replace(reminder, last_done=when))  # type: ignore[type-var]
            return Result.estimated(
                when,
                [note("reminders.phase_reminder_has_no_fixed")],
            )  # fmt: skip
        if trigger.kind is TriggerKind.OPERATING_HOURS:
            light = repo.get(GrowLight, reminder.subject_id) if reminder.subject_id else None  # type: ignore[attr-defined]
            if light is None or light.archived or light.operating_hours is None:  # type: ignore[attr-defined]
                return Result.unknown(note("reminders.lamp_hours_unknown", name=reminder.name or reminder_id))  # type: ignore[attr-defined]
            repo.update(dataclasses.replace(reminder, last_done=when, hours_at_done=light.operating_hours))  # type: ignore[type-var,attr-defined]
            return Result.estimated(when, [note("reminders.hours_reminder_has_no_due_time")])
        if trigger.kind is not TriggerKind.INTERVAL or trigger.interval_days is None:
            return Result.unknown(note(
                "reminders.reminder_not_interval_reminder",
                reminder_id=reminder_id,
            ))
        next_due = when + timedelta(days=trigger.interval_days)
        repo.update(dataclasses.replace(reminder, last_done=when, next_due=next_due))  # type: ignore[type-var]
        return Result.valid(next_due)

    def probe(self) -> dict[str, Result]:
        """Call every operation with minimal neutral input."""
        now = datetime(2026, 1, 1, tzinfo=UTC)
        return {
            "list_due": self.list_due(now),
            "derive_phase_tasks": self.derive_phase_tasks("probe", now),
            "deliver": self.deliver("probe", now),
            "mark_done": self.mark_done("probe", now),
        }

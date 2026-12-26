"""Reminders (interval, phase or state triggered) with recipient and escalation. No Home Assistant imports."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from ..errors import ValidationFailed
from .common import Record

__all__ = ["EscalationStep", "Reminder", "ReminderTrigger", "TriggerKind"]


class TriggerKind(StrEnum):
    """What triggers a reminder."""

    INTERVAL = "interval"
    PHASE = "phase"
    STATE = "state"
    OPERATING_HOURS = "operating_hours"  # stage LR: hours the grow light of ``subject_id`` has run since the last "done"


@dataclass(slots=True, kw_only=True)
class ReminderTrigger:
    """Trigger parameters; only the fields of the chosen ``kind`` are used."""

    kind: TriggerKind = TriggerKind.INTERVAL
    interval_days: float | None = None  # INTERVAL
    crop_id: str | None = None  # PHASE: crop and phase (e.g. care rule from the registry)
    phase_id: str | None = None
    care_rule: str | None = None  # PHASE: key of the care rule (e.g. "pollination_help")
    state_entity_id: str | None = None  # STATE: HA entity watched
    state_above: float | None = None
    state_below: float | None = None
    hours_threshold: float | None = None  # OPERATING_HOURS: due when the lamp ran this many hours since the last "done"


@dataclass(slots=True, kw_only=True)
class EscalationStep:
    """Escalate to ``recipient`` if not done ``after_hours`` after the reminder became due."""

    after_hours: float = 0.0
    recipient: str = ""

    @classmethod
    def from_days(cls, after_days: float, recipient: str) -> EscalationStep:
        """A step entered in days (stage PR); the stored unit stays hours. A step needs a positive delay and a recipient."""
        if after_days <= 0:
            raise ValidationFailed("escalation_step_invalid", field="after_days", value=after_days)
        if not recipient.strip():
            raise ValidationFailed("escalation_step_invalid", field="recipient", value=recipient)
        return cls(after_hours=after_days * 24, recipient=recipient.strip())

    @property
    def after_days(self) -> float:
        """The delay in days."""
        return self.after_hours / 24


@dataclass(slots=True, kw_only=True)
class Reminder(Record):
    """Reminder. Delivered via HA notifications (``notify_target``) and/or a to-do list entity."""

    trigger: ReminderTrigger = field(default_factory=ReminderTrigger)
    subject_id: str | None = None  # object concerned (circuit, planting, ...)
    notify_target: str | None = None  # recipient: HA notify service/target
    todo_entity_id: str | None = None  # recipient: HA to-do list
    escalation: tuple[EscalationStep, ...] = ()
    last_done: datetime | None = None  # timezone-aware
    hours_at_done: float | None = None  # OPERATING_HOURS: operating hours of the lamp when marked done (None = from 0)
    next_due: datetime | None = None
    enabled: bool = True

    def validate(self) -> None:
        """Interval must be positive; state thresholds ordered; escalation delays ascending."""
        t = self.trigger
        if t.kind is TriggerKind.INTERVAL and (t.interval_days is None or t.interval_days <= 0):
            raise ValidationFailed("interval_not_positive", value=t.interval_days or 0)
        if t.kind is TriggerKind.OPERATING_HOURS:
            if t.hours_threshold is None or t.hours_threshold <= 0:
                raise ValidationFailed("value_not_positive", field="hours_threshold", value=t.hours_threshold or 0)
            if not self.subject_id:
                raise ValidationFailed("hours_reminder_needs_lamp")
        if t.state_above is not None and t.state_below is not None and t.state_below < t.state_above:
            raise ValidationFailed("range_min_above_max", min=t.state_above, max=t.state_below)
        delays = [s.after_hours for s in self.escalation]
        if delays != sorted(delays):
            raise ValidationFailed("escalation_not_ascending")

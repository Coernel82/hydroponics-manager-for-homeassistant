"""Automatic reminders: delivery settings, the log of sent occurrences and the state of the own task list (one record
each per greenhouse entry).

No Home Assistant imports. All are new record kinds, so stored records of the older kinds keep their format: an older
version of the integration passes these records through unchanged (``Repository`` keeps unknown kinds).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from ..errors import ValidationFailed
from .common import Record

__all__ = [
    "AutomationKind", "AutomationSettings", "DeliveryLog", "DeliveryMarker", "KindSetting", "TaskDismissal", "TaskListState",
    "TaskMessage",
]  # fmt: skip

_CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_CHANNEL = re.compile(r"^(notify|todo)\.[a-z0-9_]+$")


class AutomationKind(StrEnum):
    """What an automatic reminder is about (one setting per kind)."""

    INTERVAL_REMINDER = "interval_reminder"  # a stored interval reminder is due (module F)
    PLANNED_STEP = "planned_step"  # planned sowing, transplanting or first harvest of a planting (B/J)
    TANK_CHANGE = "tank_change"  # tank change advice (module D)
    TANK_EMPTY = "tank_empty"  # tank empty in X days, from the level forecast (module D)
    FERTILIZER_EMPTY = "fertilizer_empty"  # fertilizer stock used up (module D)
    IRRIGATION_WATCHDOG = "irrigation_watchdog"  # no water flow in valve cycles (module G)
    DISEASE_RISK = "disease_risk"  # disease risk level watch or high (module G)
    SEASON_MODE = "season_mode"  # the recommended season mode differs from the active one (module C)
    PHASE_CARE = "phase_care"  # care task of a phase reminder (module F, needs care rules)
    PROBE_CALIBRATION = "probe_calibration"  # a pH or EC probe is due for calibration (module D, needs a calibration)
    ASSISTANT_STEP = "assistant_step"  # a dated step of the accepted plan of the planting assistant (B, stage W2-B)


@dataclass(slots=True, kw_only=True)
class KindSetting:
    """Setting of one kind. ``lead_days`` ``None`` = developer default; ``channels`` empty = the default channels.

    Quiet hours per kind (developer decision 29): ``quiet_start``/``quiet_end`` are the kind's own quiet hours (local
    ``HH:MM``, both or neither; equal = none for this kind), ``None`` = the quiet hours of the greenhouse. ``break_quiet``
    ``True`` = the kind is delivered in any quiet hours, ``False`` = it waits, ``None`` = it waits in its own quiet hours
    if it has some, else the developer default of ``core/automation_defaults.py`` applies (the irrigation watchdog
    breaks through, every other kind waits).
    """

    enabled: bool = True
    lead_days: float | None = None
    channels: tuple[str, ...] = ()
    quiet_start: str | None = None
    quiet_end: str | None = None
    break_quiet: bool | None = None


@dataclass(slots=True, kw_only=True)
class AutomationSettings(Record):
    """Automatic delivery of one greenhouse entry. Off until the user switches it on (``enabled``).

    ``default_channels`` are ``notify.<service>`` or ``todo.<entity>`` targets used by every kind without its own
    channels (the default across kinds, not across greenhouses). Quiet hours are local times ``HH:MM``; ``None`` = the
    developer default, equal start and end = no quiet hours.
    """

    enabled: bool = False
    default_channels: tuple[str, ...] = ()
    kinds: dict[str, KindSetting] = field(default_factory=dict)
    quiet_start: str | None = None
    quiet_end: str | None = None

    def validate(self) -> None:
        """Channels must be notify or to-do targets, kinds known, lead times not negative, quiet hours HH:MM.

        A kind's own quiet hours need both times; a kind that breaks through the quiet hours has no own quiet hours.
        """
        for channel in (*self.default_channels, *(c for s in self.kinds.values() for c in s.channels)):
            if not _CHANNEL.match(channel):
                raise ValidationFailed("channel_invalid", value=channel)
        known = {k.value for k in AutomationKind}
        for key, setting in self.kinds.items():
            if key not in known:
                raise ValidationFailed("automation_kind_unknown", value=key)
            if setting.lead_days is not None and not 0 <= setting.lead_days <= 365:  # noqa: PLR2004
                raise ValidationFailed("lead_days_invalid", value=setting.lead_days)
            for clock in (setting.quiet_start, setting.quiet_end):
                if clock is not None and not _CLOCK.match(clock):
                    raise ValidationFailed("clock_invalid", value=clock)
            if (setting.quiet_start is None) != (setting.quiet_end is None):
                raise ValidationFailed("kind_quiet_incomplete", kind=key)
            if setting.break_quiet and setting.quiet_start is not None:
                raise ValidationFailed("kind_quiet_conflict", kind=key)
        for clock in (self.quiet_start, self.quiet_end):
            if clock is not None and not _CLOCK.match(clock):
                raise ValidationFailed("clock_invalid", value=clock)


@dataclass(slots=True, kw_only=True)
class DeliveryMarker:
    """One occurrence that was delivered: when, at which level and to which targets."""

    kind: str = ""
    sent_at: datetime | None = None
    level: int = 0
    targets: tuple[str, ...] = ()
    reminder_id: str | None = None  # interval reminder the occurrence belongs to (mark done from a notification)


@dataclass(slots=True, kw_only=True)
class DeliveryLog(Record):
    """Markers of the delivered occurrences (key -> marker), so that nothing is sent twice."""

    markers: dict[str, DeliveryMarker] = field(default_factory=dict)


@dataclass(slots=True, kw_only=True)
class TaskDismissal:
    """A task of the own to-do list that was ticked without a data action (acknowledged) at ``level``."""

    kind: str = ""
    level: int = 0
    at: datetime | None = None


@dataclass(slots=True, kw_only=True)
class TaskMessage:
    """An alarm the automatic delivery put into the own to-do list (its channel): text key, placeholders, level, time."""

    kind: str = ""
    message_key: str = ""
    data: dict[str, Any] = field(default_factory=dict)  # plain JSON values (texts and numbers of the message)
    level: int = 0
    at: datetime | None = None


@dataclass(slots=True, kw_only=True)
class ExternalTodoItem:
    """Stage C2: an interval reminder the automatic delivery put into an external to-do list (``core/todo_sync.py``).

    ``summary`` is the text sent, ``marker`` the marker written into the item's description ("" when the list takes no
    description), ``due_stamp`` the due time of the reminder (unix seconds) when it was sent.
    """

    target: str = ""
    summary: str = ""
    marker: str = ""
    reminder_id: str = ""
    due_stamp: int = 0
    sent_at: datetime | None = None


@dataclass(slots=True, kw_only=True)
class TaskListState(Record):
    """State of the own to-do list "Hydroponics tasks" of a greenhouse entry (developer decision 30).

    ``dismissed`` maps the key of an acknowledged task (an occurrence of the automatic reminders) to its dismissal: the
    task stays hidden until it comes back at a higher level or as a new occurrence (new due time, new episode).
    ``messages`` holds the alarms from sensor readings (tank empty soon, irrigation watchdog, disease risk, season
    recommendation) that the automatic delivery sent to this list as a channel, by occurrence key; one leaves the list
    when it is ticked or when its condition is over.
    """

    dismissed: dict[str, TaskDismissal] = field(default_factory=dict)
    messages: dict[str, TaskMessage] = field(default_factory=dict)
    #: Stage C2: the reminders delivered to external to-do lists, tracked for the sync-back (key: ``todo_sync.record_key``).
    external: dict[str, ExternalTodoItem] = field(default_factory=dict)

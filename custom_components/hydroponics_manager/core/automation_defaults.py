"""Developer defaults of the automatic reminders (behaviour, not plant facts). Every value is changeable by the user
where a setting exists, and each is labelled ``developer default`` wherever it is shown.
"""

from __future__ import annotations

from .model.automation import AutomationKind

DEVELOPER_DEFAULT = "developer default"

#: How often the scheduler checks every greenhouse entry (minutes). The owner named "about every 15 minutes" as an
#: example in docs/BACKLOG.md; it is still a developer default.
CHECK_INTERVAL_MIN = 15.0

#: Quiet hours (local time): nothing is delivered between start and end; what is due is sent after the end.
QUIET_START = "22:00"
QUIET_END = "07:00"

#: Kinds that are delivered in the quiet hours unless the user says otherwise (developer decision 29 on the owner's
#: request "irrigation failure alarm configurable"). The irrigation watchdog breaks through: without water, plants in a
#: hydroponic system take damage within hours, so the alarm must not wait for the morning. Every other kind waits.
BREAK_QUIET: dict[str, bool] = {
    AutomationKind.IRRIGATION_WATCHDOG: True,
}

#: Lead time per kind (days before the due time). Kinds that are conditions (alarm now, stock used up) have none.
LEAD_DAYS: dict[str, float] = {
    AutomationKind.INTERVAL_REMINDER: 0.0,
    AutomationKind.PLANNED_STEP: 1.0,
    AutomationKind.TANK_CHANGE: 1.0,
    AutomationKind.TANK_EMPTY: 3.0,  # "tank empty in 3 days or fewer"
    AutomationKind.PHASE_CARE: 0.0,
    AutomationKind.PROBE_CALIBRATION: 1.0,
    # A step of the planting assistant's plan is due on its own day (stage W2-B): its date already says "by then" (the
    # buy step, developer decision 99), and ticking the start step confirms the start at its planned day, which must
    # not lie in the future.
    AutomationKind.ASSISTANT_STEP: 0.0,
}

#: At most this many messages per run; the rest follows in the next runs (switching on with many overdue items must
#: not flood the phone).
MAX_MESSAGES_PER_RUN = 5

#: A marker of a time-bound occurrence that no longer exists (reminder done, planting ended) is kept this many days.
MARKER_RETENTION_DAYS = 60.0

#: How often the costlier inputs are refreshed by the scheduler (they are cached in between).
DISEASE_CHECK_MIN = 60.0
SEASON_CHECK_MIN = 24 * 60.0  # the recommendation reads an Open-Meteo forecast: once a day is enough
#: Forecast days of the season recommendation in a scheduler run (the panel's default for the same service).
SEASON_FORECAST_DAYS = 7

#: Level forecast window for "tank empty in X days" (days of level history the consumption is taken from).
TANK_FORECAST_WINDOW_DAYS = 3.0

#: How often the irrigation watchdog sensors check their circuit (minutes).
WATCHDOG_SCAN_MIN = 15.0

#: How often the own to-do list "Hydroponics tasks" refreshes its items by itself (minutes; a change of the data
#: refreshes it at once). Items become due with the passing time, so the list needs its own clock.
TASK_LIST_REFRESH_MIN = 15.0

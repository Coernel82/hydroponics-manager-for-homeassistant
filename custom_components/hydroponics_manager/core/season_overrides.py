"""What the active season mode of a greenhouse overrides (stage Q, pure, no Home Assistant).

Owner decision 2026-11-05 (question 7): a season mode may override exactly two things, the heating set temperature and the light
duration (photoperiod, hours of light per day); no modes of one's own beyond that in V1. The overrides are stored per greenhouse
and per mode (``Greenhouse.season_overrides``, keyed by the season mode id); ``None`` means no override, and the normal value (the
heating zone's target temperature, the light zone's dark phase) applies. Nothing is invented: a mode without a stored override
changes nothing. While a mode is active, the heat calculation uses its set temperature and the light plan its photoperiod, and the
results say that the value comes from the season mode.

Stage Q2 (owner decision 2026-11-05): the photoperiod is a maximum of the lit day (natural daylight plus lamp time). The integration
switches the lamps itself, so module E shortens the lamps' on-time of the day to it (``core/light_control.cap_lit_day``): the lamps
keep their stored start and switch off earlier, so the dark phase becomes ``24 - photoperiod`` hours; daylight alone longer than
the photoperiod keeps the lamps off that day. Nothing is blocked or contradictory, and the stored schedule is not changed. While
the mode is active this replaces the light zone's own ``dark_phase_hours`` rule; the DLI fill plan protects ``24 - photoperiod``
hours of darkness.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from .model.greenhouse import Greenhouse, SeasonModeChange, SeasonOverride

__all__ = [
    "HOURS_PER_DAY", "ActiveOverride", "ModeAt", "active_override", "dark_hours_of", "heating_setpoint", "mode_at", "override_of",
    "photoperiod",
]

HOURS_PER_DAY = 24.0

#: The two values a season mode may override (field names of ``SeasonOverride``).
HEATING = "heating_set_temperature_c"
PHOTOPERIOD = "photoperiod_h"


@dataclass(frozen=True, slots=True)
class ActiveOverride:
    """One override in force: the value, the field and the id of the season mode it comes from."""

    field: str
    value: float
    mode_id: str


def active_override(greenhouse: Greenhouse | None, field: str) -> ActiveOverride | None:
    """The override of ``field`` by the active season mode of the greenhouse, or ``None`` (no greenhouse, no active mode, no
    override stored for that mode, or the override is ``None``)."""
    if greenhouse is None:
        return None
    return override_of(greenhouse, greenhouse.season_mode_id, field)


def override_of(greenhouse: Greenhouse | None, mode_id: str | None, field: str) -> ActiveOverride | None:
    """The override of ``field`` stored for the season mode ``mode_id`` of the greenhouse (as stored now: the values have no
    history), or ``None``."""
    if greenhouse is None or not mode_id:
        return None
    entry = (greenhouse.season_overrides or {}).get(mode_id)
    if not isinstance(entry, SeasonOverride):
        return None
    value = getattr(entry, field, None)
    if value is None:
        return None
    return ActiveOverride(field, float(value), mode_id)


@dataclass(frozen=True, slots=True)
class ModeAt:
    """The season mode of a greenhouse at a moment (stage C1). ``recorded`` False: no stored switch tells the mode of that
    moment, so the current mode is assumed (a greenhouse whose mode was set without a recorded switch, e.g. the demo, or a
    moment without a time zone)."""

    mode_id: str | None
    recorded: bool


def mode_at(changes: Iterable[SeasonModeChange], greenhouse: Greenhouse, moment: datetime) -> ModeAt:
    """The season mode active at ``moment`` from the stored history of switches (``SeasonModeChange``, never deleted).

    From the latest switch on (and for every later moment, the future included) it is the current mode of the greenhouse;
    between two switches the mode the earlier one set; before the first switch the mode that switch left. Without any
    recorded switch the current mode is assumed (``recorded`` False), unless no mode is set at all.
    """
    own = sorted(
        (c for c in changes if isinstance(c, SeasonModeChange) and c.greenhouse_id == greenhouse.id and c.at is not None),
        key=lambda c: c.at,  # type: ignore[arg-type, return-value]
    )
    current = greenhouse.season_mode_id or None
    if not own or moment.tzinfo is None:
        return ModeAt(current, current is None and not own)
    if moment >= own[-1].at:  # type: ignore[operator]
        return ModeAt(current, own[-1].to_mode_id == current)
    before = [c for c in own if c.at <= moment]  # type: ignore[operator]
    if before:
        return ModeAt(before[-1].to_mode_id or None, True)
    return ModeAt(own[0].from_mode_id or None, True)


def heating_setpoint(greenhouse: Greenhouse | None) -> ActiveOverride | None:
    """The heating set temperature (degC) of the active season mode, if it overrides one."""
    return active_override(greenhouse, HEATING)


def photoperiod(greenhouse: Greenhouse | None) -> ActiveOverride | None:
    """The photoperiod (h of light per day) of the active season mode, if it overrides one."""
    return active_override(greenhouse, PHOTOPERIOD)


def dark_hours_of(photoperiod_h: float) -> float:
    """The uninterrupted dark phase a photoperiod leaves: ``24 - photoperiod`` hours (never below 0)."""
    return max(0.0, HOURS_PER_DAY - photoperiod_h)

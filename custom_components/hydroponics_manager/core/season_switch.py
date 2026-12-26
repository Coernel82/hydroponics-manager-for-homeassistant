"""Switching the active season mode of a greenhouse, by hand or automatically (pure, no Home Assistant).

Developer decision 31: the recommendation may switch the mode by itself after the minimum dwell, as an option of the
greenhouse (off by default), and every switch begins a new winter-in/winter-out checklist: the open checklist rounds of
both directions are archived (kept as history), so the next tick starts a fresh round. Only the mode is set; its
setpoints are not applied and nothing is switched on a device.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import datetime, timedelta

from .model.greenhouse import Greenhouse, SeasonChecklistRound, SeasonModeChange
from .modules.c_season_climate import SeasonRecommendation, checklist_keys, open_checklist_round
from .repository import Repository

__all__ = ["CHECKLIST_DIRECTIONS", "SeasonSwitch", "automatic_target", "switch_season_mode"]

#: Directions of the winter-in / winter-out checklists that a switch begins anew.
CHECKLIST_DIRECTIONS = ("in", "out")


@dataclass(frozen=True, slots=True)
class SeasonSwitch:
    """A stored switch and the checklist rounds it archived."""

    change: SeasonModeChange
    archived_rounds: tuple[str, ...]


def switch_season_mode(
    repo: Repository, greenhouse_id: str, mode_id: str, now: datetime, *, automatic: bool = False
) -> SeasonSwitch | None:
    """Set the active season mode, keep the switch as history and begin new checklist rounds.

    Returns ``None`` (and changes nothing) when the mode is already active. Otherwise a ``SeasonModeChange`` is stored
    (``automatic`` marks a switch by the automatic season switch), the greenhouse gets the mode and the open checklist
    round of each direction is archived (never deleted).
    """
    greenhouse: Greenhouse = repo.get(Greenhouse, greenhouse_id)  # type: ignore[assignment]
    if greenhouse.season_mode_id == mode_id:
        return None
    change = SeasonModeChange(
        greenhouse_id=greenhouse.id, from_mode_id=greenhouse.season_mode_id, to_mode_id=mode_id, at=now, automatic=automatic
    )
    repo.add(change)
    repo.update(dataclasses.replace(greenhouse, season_mode_id=mode_id))
    archived = []
    for direction in CHECKLIST_DIRECTIONS:
        if checklist_keys(direction) is None:
            continue
        current = open_checklist_round(repo, greenhouse.id, direction)
        if isinstance(current, SeasonChecklistRound):
            repo.update(dataclasses.replace(current, archived=True))
            archived.append(current.id)
    return SeasonSwitch(change, tuple(archived))


def automatic_target(
    greenhouse: Greenhouse,
    recommendation: SeasonRecommendation | None,
    changed_at: datetime | None,
    now: datetime,
    min_dwell_days: float | None,
) -> str | None:
    """The mode the automatic switch sets now, or ``None``.

    Only with ``Greenhouse.season_auto_switch`` on and a recommendation that was made for the active mode and names
    another one. The minimum dwell of the active mode (``min_dwell_days``) must be known to have passed: the
    recommendation held nothing back for the dwell, the time the active mode was set is recorded, and that time lies at
    least the dwell before ``now`` (a greenhouse without an active mode has no dwell). An unknown time or dwell never
    switches.
    """
    if not greenhouse.season_auto_switch or recommendation is None or not recommendation.changed:
        return None
    if recommendation.current_mode_id != greenhouse.season_mode_id:
        return None  # made for a mode that is no longer active (switched since): wait for a new recommendation
    if recommendation.pending_mode_id is not None or recommendation.season_mode_id == greenhouse.season_mode_id:
        return None
    if greenhouse.season_mode_id is not None:
        if changed_at is None or min_dwell_days is None or now - changed_at < timedelta(days=min_dwell_days):
            return None
    return recommendation.season_mode_id

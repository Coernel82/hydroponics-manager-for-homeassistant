"""Operating hours of the grow lights, counted from the state of their entities (stage LR).

Read-only: the counter only reads states and never switches or dims anything. The hours are kept on the grow light record
(``GrowLight.operating_hours``) and saved with the entry, so they survive restarts. The rules are in
``core/operating_hours.py`` (pure): time while Home Assistant was not running and time the entity was unavailable or unknown
is not counted; an open on-period is credited on every state change, on every tick (so a crash loses at most one tick), and
when the entry is unloaded.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from homeassistant.const import EVENT_STATE_CHANGED, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from ..const import DOMAIN, LOGGER
from ..core.model.lighting import GrowLight
from ..core.operating_hours import advance, restart
from .data import HydroponicsConfigEntry

#: Developer default: how often the open on-period is credited and saved even without a state change.
TICK_MINUTES = 5


@callback
def async_setup_operating_hours(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> None:
    """Start counting the operating hours of the grow lights of a greenhouse entry (cancelled on unload)."""
    data = entry.runtime_data
    if data.is_demo:
        return
    def lights() -> list[GrowLight]:
        return [g for g in data.repository.list(GrowLight) if isinstance(g, GrowLight)]

    def read(entity_id: str) -> bool | None:
        """True/False for on/off, None when the state is not known (missing, unavailable or unknown)."""
        state = hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        return state.state == STATE_ON

    def apply(now: datetime, *, only: str | None = None, at_start: bool = False) -> None:
        changed = False
        for light in lights():
            if not light.entity_id or (only is not None and light.entity_id != only):
                continue
            step = restart if at_start else advance
            updated = step(light, now, read(light.entity_id))
            if updated is not light:
                data.repository.update(updated)
                changed = True
        if changed:
            data.async_schedule_save()

    @callback
    def is_watched(event_data: Mapping[str, Any]) -> bool:
        entity_id = event_data.get("entity_id")  # a lamp added later is watched at once
        return any(g.entity_id == entity_id for g in lights())

    @callback
    def on_state(event: Event) -> None:
        try:
            apply(dt_util.utcnow(), only=event.data["entity_id"])
        except Exception:  # noqa: BLE001 - counting must never break the state machine
            LOGGER.exception("The operating hours of %s could not be updated", entry.title)

    @callback
    def on_tick(_now: datetime) -> None:
        try:
            apply(dt_util.utcnow())
        except Exception:  # noqa: BLE001
            LOGGER.exception("The operating hours of %s could not be updated", entry.title)

    @callback
    def flush() -> None:
        """Credit the open period before the data is saved and the entry reloads (called by ``async_unload_entry``)."""
        try:
            apply(dt_util.utcnow())
        except Exception:  # noqa: BLE001
            LOGGER.exception("The operating hours of %s could not be saved", entry.title)

    data.flush_operating_hours = flush
    apply(dt_util.utcnow(), at_start=True)
    entry.async_on_unload(
        hass.bus.async_listen(EVENT_STATE_CHANGED, on_state, event_filter=is_watched)
    )
    entry.async_on_unload(
        async_track_time_interval(
            hass, on_tick, timedelta(minutes=TICK_MINUTES), name=f"{DOMAIN} operating hours {entry.entry_id}", cancel_on_shutdown=True
        )
    )

"""Operating hours of a grow light (stage LR): the pure part. No Home Assistant imports.

The HA layer reads the state of the lamp's entity and calls ``advance`` with it; nothing here switches anything.

Rules (no silent defaults): ``operating_hours`` is ``None`` until a state of the light has been seen. A counted light that
has never been on has 0.0 and a start of counting. Time while Home Assistant was not running, and time the entity was
unavailable or unknown, is not counted (the count is a lower bound then). The on-period in progress is kept in
``on_since`` and credited by the periodic tick, so a crash loses at most one tick.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime
from typing import Any

from .model.lighting import GrowLight

__all__ = ["advance", "normalize_document", "reset", "restart"]

_SECONDS_PER_HOUR = 3600.0


def advance(light: GrowLight, now: datetime, is_on: bool | None) -> GrowLight:
    """The light after a reading at ``now``: ``is_on`` True/False, or ``None`` when the state is not known.

    An open on-period is credited up to ``now`` (even if the light is now off or unknown). While the light is on, a new
    period starts at ``now``. Returns ``light`` itself when nothing changes.
    """
    hours = light.operating_hours
    since = light.operating_hours_since
    on_since = light.on_since
    if on_since is not None:
        credit = max((now - on_since).total_seconds(), 0.0) / _SECONDS_PER_HOUR
        hours = (hours or 0.0) + credit
        on_since = None
    if is_on is not None and hours is None:
        hours = 0.0  # a state is known: counting begins
    if is_on is not None and since is None:
        since = now
    if is_on:
        on_since = now
    if (hours, since, on_since) == (light.operating_hours, light.operating_hours_since, light.on_since):
        return light
    return dataclasses.replace(light, operating_hours=hours, operating_hours_since=since, on_since=on_since)


def restart(light: GrowLight, now: datetime, is_on: bool | None) -> GrowLight:
    """Start of the integration: the open period is dropped (the downtime is not counted), then the reading counts."""
    if light.on_since is not None:
        light = dataclasses.replace(light, on_since=None)
    return advance(light, now, is_on)


def reset(light: GrowLight, now: datetime, *, is_on: bool | None = None) -> GrowLight:
    """Hours back to 0.0 (the lamp was replaced): counting starts again at ``now``; an on light is on from now."""
    return dataclasses.replace(
        light, operating_hours=0.0, operating_hours_since=now, on_since=now if is_on else None
    )


def normalize_document(document: dict[str, Any]) -> dict[str, Any]:
    """Stage LR migration (idempotent): ``operating_hours`` 0.0 that was never counted becomes ``None`` ("not counted").

    Before stage LR the field defaulted to 0.0 and nothing counted it, so 0.0 without a start of counting means "never
    counted". A counted light has ``operating_hours_since`` and keeps its 0.0.
    """
    records = document.get("records")
    items = records.get("GrowLight") if isinstance(records, dict) else None
    if not items:
        return document
    new_items = [
        {**item, "operating_hours": None}
        if isinstance(item, dict) and item.get("operating_hours") == 0 and not item.get("operating_hours_since")
        else item
        for item in items
    ]
    if new_items == items:
        return document
    return {**document, "records": {**records, "GrowLight": new_items}}

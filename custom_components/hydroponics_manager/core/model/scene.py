"""Settings of the isometric greenhouse view (stage W3-A): which elements are drawn and the assigned weather entity.

One record per greenhouse entry. No Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..errors import ValidationFailed
from .common import Record

__all__ = ["CHOICE_OPTIONS", "DEFAULT_PROJECTION", "DISPLAY_OPTIONS", "PROJECTIONS", "SceneSettings"]

#: The switchable elements of the view (owner wish 2026-11-02: every element on or off).
DISPLAY_OPTIONS: tuple[str, ...] = ("sun", "sun_path", "moon", "moon_path", "stars", "sky_colour", "weather", "compass", "grow_light_glow")
#: The ways to draw the picture (stage W3-D2): a camera outside the house with perspective, or the 2:1 isometric view;
#: "realistic" (stage 3D, owner decision 2026-11-03) is the freely turnable WebGL view, with the perspective SVG as its fallback.
PROJECTIONS: tuple[str, ...] = ("perspective", "isometric", "realistic")
#: Owner decision 2026-11-03 (stage W3-D2): perspective is the default.
DEFAULT_PROJECTION = "perspective"
#: Options with a choice instead of on/off: key -> allowed values.
CHOICE_OPTIONS: dict[str, tuple[str, ...]] = {"projection": PROJECTIONS}
_WEATHER_DOMAIN = "weather."


def normalize_document(document: dict[str, Any]) -> dict[str, Any]:
    """Drop a stored choice option whose value is not allowed (idempotent; the default applies again).

    Until 0.1.70 loading turned a stored ``projection`` word into ``True`` (``bool | str`` was read as bool first), and the
    next save wrote ``True`` back; which word it was cannot be told any more.
    """
    records = document.get("records")
    items = records.get("SceneSettings") if isinstance(records, dict) else None
    if not items:
        return document

    def fixed(item: Any) -> Any:
        options = item.get("options") if isinstance(item, dict) else None
        if not isinstance(options, dict):
            return item
        kept = {k: v for k, v in options.items() if k not in CHOICE_OPTIONS or v in CHOICE_OPTIONS[k]}
        return item if kept == options else {**item, "options": kept}

    new_items = [fixed(item) for item in items]
    if new_items == items:
        return document
    return {**document, "records": {**records, "SceneSettings": new_items}}


@dataclass(slots=True, kw_only=True)
class SceneSettings(Record):
    """Display options and the weather entity of the view of one greenhouse.

    ``options`` holds only what the user set (option key -> on/off); a missing key means the default applies (all on,
    the weather only once a weather entity is assigned; see ``core.scene.display_options``). ``weather_entity_id`` is a
    Home Assistant ``weather.*`` entity; ``None`` = not assigned (the weather is unknown then).
    """

    greenhouse_id: str = ""
    options: dict[str, bool | str] = field(default_factory=dict)
    weather_entity_id: str | None = None

    def validate(self) -> None:
        """Known option keys: booleans, or one of the allowed values; the weather entity belongs to the weather domain."""
        for key, value in self.options.items():
            if key in CHOICE_OPTIONS:
                if value not in CHOICE_OPTIONS[key]:
                    raise ValidationFailed("display_option_not_allowed", field=key, value=str(value), allowed=", ".join(CHOICE_OPTIONS[key]))
                continue
            if key not in DISPLAY_OPTIONS:
                raise ValidationFailed("display_option_unknown", value=key)
            if not isinstance(value, bool):
                raise ValidationFailed("display_option_not_boolean", field=key)
        if self.weather_entity_id is not None and not self.weather_entity_id.startswith(_WEATHER_DOMAIN):
            raise ValidationFailed("weather_entity_invalid", value=self.weather_entity_id)

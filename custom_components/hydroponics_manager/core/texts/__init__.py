"""Keyed texts of the core (decision 28): a user-facing sentence is a key plus parameters, never only an English string.

``Note`` is a ``str`` subclass: its string value is the English text (rendered from the catalogue), so every join, comparison
and API consumer that expects plain text keeps working, while ``key`` and ``params`` travel along and the panel translates
from them. The English templates live in the modules of this package (one per area, ``TEXTS = {key: template}``); the German
texts exist only in the panel (``www/hydroponics-panel.js``, block ``NOTE_TEXTS``), as for all other user text.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any

from . import (
    assistant,
    availability,
    climate,
    demo,
    emhass,
    envelope,
    facility,
    finance,
    heat,
    heater_control,
    light_control,
    lighting,
    misc,
    nutrient,
    nutrient_compromise,
    nutrient_recipes,
    planning,
    registry,
    reminders,
    reports,
    safety,
    scene,
    season,
    shading,
    simulation,
    stars,
    temperature_compromise,
)

_MODULES = (assistant, availability, climate, demo, emhass, envelope, facility, finance, heat, heater_control, light_control, lighting, misc, nutrient, nutrient_compromise, nutrient_recipes, planning, registry, reminders, reports, safety, scene, season, shading, simulation, stars, temperature_compromise)

#: Key -> English template (``str.format`` placeholders named like the parameters).
CATALOGUE: dict[str, str] = {}
for _module in _MODULES:
    for _key, _template in _module.TEXTS.items():
        if _key in CATALOGUE:
            msg = f"duplicate text key {_key}"
            raise ValueError(msg)
        CATALOGUE[_key] = _template


def _plain(value: Any) -> Any:
    """A JSON-compatible parameter value (notes inside parameters keep their key)."""
    if isinstance(value, Note):
        return value.as_dict()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, list | tuple | set | frozenset):
        return [_plain(v) for v in value]
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return str(value)


def _flat(value: Any) -> Any:
    """The value as the English template shows it (lists of notes are joined by ``; ``)."""
    if isinstance(value, list | tuple):
        return "; ".join(str(v) for v in value)
    return value


def render(key: str, params: dict[str, Any]) -> str:
    """The English text of ``key``; an unknown key renders as the key itself (never an exception)."""
    template = CATALOGUE.get(key)
    if template is None:
        return key
    try:
        return template.format(**{k: _flat(v) for k, v in params.items()})
    except (KeyError, IndexError, ValueError):
        return template


class Note(str):
    """An English sentence that also knows its key and parameters."""

    key: str
    params: dict[str, Any]

    def __new__(cls, key: str, params: dict[str, Any] | None = None, text: str | None = None) -> Note:
        params = dict(params or {})
        obj = super().__new__(cls, render(key, params) if text is None else text)
        obj.key = key
        obj.params = params
        return obj

    def __reduce__(self) -> tuple[Any, ...]:
        return (Note, (self.key, self.params, str(self)))

    def as_dict(self) -> dict[str, Any]:
        """``{"key", "params", "text"}``: the key form for the panel, with the English text for API users."""
        return {"key": self.key, "params": {k: _plain(v) for k, v in self.params.items()}, "text": str(self)}


def note(key: str, /, **params: Any) -> Note:
    """Build the note ``key`` with its parameters."""
    return Note(key, params)


def as_notes(items: Any) -> list[dict[str, Any]]:
    """The key form of a list of notes; a plain string (not yet keyed) becomes ``{"key": "", "text": ...}``."""
    return [x.as_dict() if isinstance(x, Note) else {"key": "", "params": {}, "text": str(x)} for x in items]


def keyed(value: Any) -> Any:
    """A service response made for the wire: every ``Note`` becomes its English string, and the key form travels beside it.

    In a dict, a ``Note`` value ``x`` gets the sibling ``x_key`` (``{"key", "params", "text"}``) and a list holding notes
    ``xs`` gets the sibling ``xs_keys`` (a plain string of that list has ``{"key": ""}``). Everything else is copied as it is.
    """
    if isinstance(value, Note):
        return str(value)
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for name, item in value.items():
            out[name] = keyed(item)
            if isinstance(item, Note):
                out[f"{name}_key"] = item.as_dict()
            elif isinstance(item, list | tuple) and any(isinstance(x, Note) for x in item):
                out[f"{name}_keys"] = as_notes(item)
        return out
    if isinstance(value, list | tuple):
        return [keyed(x) for x in value]
    return value

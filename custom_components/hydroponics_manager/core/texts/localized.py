"""German and English texts for what Python itself puts in front of the user (stage L10N): the background messages.

The notifier and the to-do list send texts to Home Assistant that no panel translates. Their sentences already come from the
translation files of the integration (``exceptions.<message key>.message``, in the language of Home Assistant); this module
localizes the *values* those sentences are filled with (the name of a crop, the label of a care rule key and the text of a
care rule) from the same catalogue the panel uses. There is no second copy of any text: the tables are read from the marked
blocks ``NOTE_TEXTS`` and ``CARE_TEXTS`` of ``www/hydroponics-panel.js`` (JSON between the markers), so the panel and the
background texts cannot drift apart (``tests/core/test_l10n_background.py``).

Pure Python, no Home Assistant. The first read of the panel file is blocking: ``load()`` is called once from an executor job by the
notifier (``ha/notifier.py``); until it ran, every function answers in English (the original text), never with an exception.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

__all__ = ["care_key_label", "care_text", "crop_label", "language_of", "load", "render", "rule_label"]

PANEL = Path(__file__).resolve().parents[2] / "www" / "hydroponics-panel.js"

_BLOCKS: dict[str, Any] = {}


def language_of(value: str | None) -> str:
    """``"de"`` or ``"en"`` from a Home Assistant language such as ``de``, ``de-AT`` or ``en-GB``; anything else is English."""
    base = str(value or "en").lower().split("-")[0]
    return "de" if base == "de" else "en"


def _read_block(name: str, source: str) -> Any:
    match = re.search(rf"// {name} BEGIN\nconst {name} = (\{{.*?\}});\n// {name} END", source, re.DOTALL)
    if match is None:
        msg = f"the block {name} of the panel is missing"
        raise ValueError(msg)
    return json.loads(match.group(1))


def load(path: Path = PANEL) -> None:
    """Read the tables from the panel file (blocking, once). A missing or unreadable file leaves English texts in place."""
    if _BLOCKS:
        return
    try:
        source = path.read_text(encoding="utf-8")
        blocks = {name: _read_block(name, source) for name in ("NOTE_TEXTS", "CARE_TEXTS")}
    except (OSError, ValueError):
        return
    _BLOCKS.update(blocks)


def _table(name: str, lang: str) -> dict[str, Any]:
    block = _BLOCKS.get(name) or {}
    return block.get(lang) or {}


def care_key_label(key: str, lang: str) -> str:
    """The label of a care rule key in ``lang`` (an own rule's key, or an unknown one, stays as it is)."""
    return str(_table("CARE_TEXTS", lang).get("keys", {}).get(key, key))


def rule_label(rule: str, lang: str) -> str:
    """The name of a disease or safety rule (``rh_high_watch``) in ``lang``; an unknown rule stays as it is."""
    return str(_table("CARE_TEXTS", lang).get("rules", {}).get(rule, rule))


def care_text(text: str, lang: str) -> str:
    """The text of a registry care rule in ``lang`` (the English text for ``en`` and for a text that is not in the table)."""
    return str(_table("CARE_TEXTS", lang).get("texts", {}).get(text, text))


def crop_label(name: str, common_names_de: list[str] | tuple[str, ...], lang: str) -> str:
    """The name of a crop as the panel shows it: the first German common name in German, else the crop's own name."""
    if lang == "de" and common_names_de:
        return str(common_names_de[0])
    return name


def render(key: str, params: dict[str, Any], lang: str) -> str:
    """The text of the note ``key`` in ``lang`` from the catalogue of the panel (``str.format`` with the parameters).

    The English text of the core (``core.texts.render``) is the fallback for a missing table, an unknown key or parameters that do not fit.
    """
    from . import render as english  # noqa: PLC0415 - the package imports this module's siblings first

    template = _table("NOTE_TEXTS", lang).get(key)
    if template is None:
        return english(key, params)
    try:
        return str(template.format(**{k: ("; ".join(str(x) for x in v) if isinstance(v, list | tuple) else v) for k, v in params.items()}))
    except (KeyError, IndexError, ValueError):
        return english(key, params)

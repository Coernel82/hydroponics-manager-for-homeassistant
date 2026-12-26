"""The panel side of the keyed core texts (decision 28, stage T1): German and English texts of every key.

The block ``NOTE_TEXTS`` of ``www/hydroponics-panel.js`` holds exactly the keys of the catalogue (``core/texts/``), for both
languages, with the same parameters as the English template; the English panel text is the English template. Pure static
check (reads the panel file as text), so it runs with the core suite.
"""

import json
import re
import string
from pathlib import Path

from custom_components.hydroponics_manager.core.texts import CATALOGUE

PANEL = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager" / "www" / "hydroponics-panel.js"
#: Texts of keys whose panel entries are still to come (another stage owns the panel; stage 3D: ``pending_panel_texts_stars.json``).
#: The panel stage moves them into ``NOTE_TEXTS`` and deletes the file; the keys in a file that the panel already has are checked
#: like all others.
PENDING_DIR = Path(__file__).resolve().parents[2] / "docs"


def _fields(template: str) -> set[str]:
    return {name.split(".")[0].split("[")[0] for _, name, _, _ in string.Formatter().parse(template) if name}


def _panel_texts() -> dict[str, dict[str, str]]:
    source = PANEL.read_text(encoding="utf-8")
    match = re.search(r"// NOTE_TEXTS BEGIN\nconst NOTE_TEXTS = (\{.*?\});\n// NOTE_TEXTS END", source, re.DOTALL)
    assert match, "the NOTE_TEXTS block of the panel is missing"
    return json.loads(match.group(1))


def _pending() -> dict[str, dict[str, str]]:
    pending: dict[str, dict[str, str]] = {}
    for path in sorted(PENDING_DIR.glob("pending_panel_texts_*.json")):
        pending.update(json.loads(path.read_text(encoding="utf-8")))
    return pending


def _owed(texts: dict[str, dict[str, str]]) -> set[str]:
    """The catalogue keys that may be missing from the panel for now: those of the pending file that the panel does not have."""
    return {key for key in _pending() if key not in texts["de"] and key not in texts["en"]}


def _panel_form(template: str) -> str:
    """The English template as the panel shows it: no conversion (``!r``); the format specification stays (the panel applies it)."""
    return re.sub(r"\{(\w+)![rsa]", r"{\1", template)


def test_the_panel_has_german_and_english_text_for_exactly_the_keys_of_the_catalogue():
    texts = _panel_texts()
    assert set(texts) == {"de", "en"}
    expected = set(CATALOGUE) - _owed(texts)
    assert set(texts["de"]) == expected, (sorted(expected - set(texts["de"]))[:10], sorted(set(texts["de"]) - expected)[:10])
    assert set(texts["en"]) == expected


def test_the_panel_texts_take_the_parameters_of_the_template():
    texts = _panel_texts()
    owed = _owed(texts)
    problems = []
    for lang in ("de", "en"):
        for key, template in CATALOGUE.items():
            if key in owed:
                continue
            text = texts[lang].get(key, "")
            if not text.strip():
                problems.append(f"{lang} {key}: empty")
            elif set(re.findall(r"\{(\w+)(?::[^}]*)?\}", text)) != _fields(template):
                problems.append(f"{lang} {key}: {sorted(set(re.findall(r'{(\w+)(?::[^}]*)?}', text)))} instead of {sorted(_fields(template))}")
    assert not problems, "\n".join(problems[:30])


def test_the_english_panel_text_is_the_english_template():
    texts = _panel_texts()["en"]
    owed = _owed(_panel_texts())
    differing = [k for k, v in CATALOGUE.items() if k not in owed and texts.get(k) != _panel_form(v)]
    assert not differing, differing[:10]


def test_the_pending_panel_texts_cover_exactly_the_owed_keys_with_the_template_parameters():
    """Every key the panel does not have yet is in the pending file (de and en, same parameters); nothing else is exempt."""
    texts = _panel_texts()
    pending = _pending()
    missing = set(CATALOGUE) - set(texts["de"])
    assert missing <= set(pending), sorted(missing - set(pending))[:10]
    assert set(pending) <= set(CATALOGUE), sorted(set(pending) - set(CATALOGUE))
    problems = []
    for key, row in pending.items():
        if set(row) != {"de", "en"}:
            problems.append(f"{key}: needs exactly de and en")
            continue
        for lang in ("de", "en"):
            if set(re.findall(r"\{(\w+)(?::[^}]*)?\}", row[lang])) != _fields(CATALOGUE[key]):
                problems.append(f"{lang} {key}: parameters differ from the template")
        if row["en"] != _panel_form(CATALOGUE[key]):
            problems.append(f"en {key}: not the English template")
    assert not problems, "\n".join(problems[:20])


def test_the_pending_text_file_is_gone():
    assert not (PANEL.parents[3] / "docs" / "pending_panel_texts_r4.json").exists()
    assert not (PANEL.parents[3] / "docs" / "pending_panel_texts_stars.json").exists()  # stage 3D: moved into NOTE_TEXTS

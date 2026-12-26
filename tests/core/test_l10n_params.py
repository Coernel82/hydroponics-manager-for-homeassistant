"""Stage L10N: the words that core texts pass as parameters (enum values, rule keys, short phrases) are shown as words.

``tests/core/data/l10n_note_params.json`` lists the values of such parameters that the core tests produce (made with a recorder
over the whole core suite; see docs/STATUS.md, stage L10N). The panel (``_paramWord`` in ``www/hydroponics-panel.js``, run by node
with its real tables) must translate every one of them, in German and in English, and the German word must be clean in the
sense of the audit (no English word, no code).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from l10n_tools import audit_text

ROOT = Path(__file__).resolve().parents[2]
PANEL = ROOT / "custom_components" / "hydroponics_manager" / "www" / "hydroponics-panel.js"
JS = Path(__file__).parent / "js"
SNAPSHOT = Path(__file__).parent / "data" / "l10n_note_params.json"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")


def _run(lang: str) -> dict[str, dict[str, str | None]]:
    done = subprocess.run(
        ["node", str(JS / "param_words.mjs"), str(PANEL), lang],
        input=SNAPSHOT.read_text(encoding="utf-8"), capture_output=True, text=True, timeout=60, encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _strings() -> dict:
    done = subprocess.run(["node", str(JS / "static_texts.mjs"), str(PANEL.parent)], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _covered_elsewhere(name: str, value: str, strings: dict, care: dict) -> bool:
    """Values the panel translates before it asks ``_paramWord``: crop value fields by their label, care rule keys."""
    if name == "field":
        return value in strings["lib_cv"]
    if name == "key":
        return value in care
    return False


@needs_node
@pytest.mark.parametrize("lang", ["de", "en"])
def test_every_word_parameter_of_the_core_tests_is_translated(lang: str) -> None:
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert sum(len(v) for v in snapshot.values()) > 150
    words = _run(lang)
    all_strings = _strings()
    strings = all_strings["panel"] if lang == "de" else all_strings["panel_en"]
    block = json.loads(re.search(r"// CARE_TEXTS BEGIN\nconst CARE_TEXTS = (\{.*?\});\n// CARE_TEXTS END", PANEL.read_text(encoding="utf-8"), re.DOTALL).group(1))
    care = block[lang]["keys"]
    missing = [
        f"{name}={value!r}" for name, values in words.items() for value, word in values.items()
        if word is None and not _covered_elsewhere(name, value, strings, care)
    ]
    assert not missing, missing[:20]


@needs_node
def test_the_german_words_are_clean_german() -> None:
    bad = [f"{n}={v!r}: {w}" for n, values in _run("de").items() for v, w in values.items() if w and audit_text(w)]
    assert not bad, bad[:20]


def test_the_word_tables_have_german_and_english_for_the_same_values() -> None:
    source = PANEL.read_text(encoding="utf-8")
    block = json.loads(re.search(r"// PARAM_WORDS BEGIN\nconst PARAM_WORDS = (\{.*?\});\n// PARAM_WORDS END", source, re.DOTALL).group(1))
    assert set(block["de"]) == set(block["en"])
    assert all(str(w).strip() for lang in ("de", "en") for w in block[lang].values())
    # the German word is never the code itself (a value with a space or an upper-case first letter is a phrase or a name)
    same = [k for k, w in block["de"].items() if w == k and re.fullmatch(r"[a-z][a-z0-9_.]*_[a-z0-9_.]+", k)]
    assert not same, same


def test_the_panel_asks_for_the_word_before_it_shows_a_parameter() -> None:
    source = PANEL.read_text(encoding="utf-8")
    note_param = source[source.index("  _noteParam(name, value, spec) {"):source.index("  // Stage L10N: parameters that carry a word of the core")]
    assert "this._paramWord(name, text)" in note_param
    assert note_param.index("this._paramWord(name, text)") < note_param.index("return text;")

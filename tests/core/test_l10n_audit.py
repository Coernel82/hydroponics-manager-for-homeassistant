"""Stage L10N: the localization audit. No English words, snake_case codes, raw ids or untranslated note keys in the German texts.

Three layers, all in the core suite:

1. The engine (``tools/l10n_audit.py``) on small examples: what it finds and what it leaves alone.
2. The static sources, always: ``STRINGS`` de of the panel, ``NOTE_TEXTS`` de, the shared module, the dashboard cards and
   ``translations/de.json`` (needs node for the three JS files).
3. The rendered German views: ``tests/core/data/l10n_corpus_de.json`` holds every text node (visible, behind an info button
   or inside a closed section) of all views of the panel, rendered in German with the demo and the seeded greenhouse in the
   browser bench (headless Edge, the real handlers, fake stores; ``docs/STATUS.md``, stage L10N, says how it is made). A new
   snapshot is made after a change of the panel; this test then checks it.

The allowlist ``tests/core/data/l10n_allowlist.json`` names the legitimate rest, each entry with its reason.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from l10n_tools import audit, allowlist

ROOT = Path(__file__).resolve().parents[2]
CORPUS = Path(__file__).parent / "data" / "l10n_corpus_de.json"
WWW = ROOT / "custom_components" / "hydroponics_manager" / "www"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")


def _kinds(text: str) -> set[tuple[str, str]]:
    return {(f.kind, f.token) for f in audit.analyse(text, audit.Allowlist({}, []))}


def test_the_engine_finds_snake_case_raw_ids_english_words_and_note_keys() -> None:
    assert ("snake", "growth_form") in _kinds("Die Wuchsform growth_form fehlt")
    assert ("raw_id", "crop:cucumis_sativus") in _kinds("Gurke: crop:cucumis_sativus")
    assert ("raw_id", "7f06469bff522edb") in _kinds("Lichtzone 7f06469bff522edb")
    assert ("english", "unknown") in _kinds("Der Wert ist unknown")
    assert ("english", "the") in _kinds("Remove the runners.")
    assert ("note_key", "assistant.crop_not_found") in _kinds("Hinweis: assistant.crop_not_found")


def test_the_engine_leaves_data_and_german_alone() -> None:
    allow = audit.Allowlist({}, [])
    for text in (
        "Die Pflanze verträgt die frühere Düngung nicht, über Nacht",  # umlauts must not split words ("fr" + "here")
        "Lampe (light.demo_lamp, 80 %)",  # an entity id and the name before it are Home Assistant data
        "Zeitzone Europe/Berlin und America/Port_of_Spain",
        "Quelle https://example.org/some_file.pdf",
        "pH 5,5 bis 6,5; EC 1,8 mS/cm; DLI 12 mol/m2/d",
    ):
        assert not audit.analyse(text, allow), text
    registry = audit.Allowlist({}, ["University of Kentucky CCD-CP-57: Greenhouse tomatoes (2018)"])
    assert not audit.analyse("Quelle: University of Kentucky CCD-CP-57: Greenhouse tomatoes (2018)", registry)  # quoted source data
    assert audit.analyse("Quelle: University of Kentucky CCD-CP-57: Greenhouse tomatoes (2019)", registry)  # another title is not


def test_every_allowlist_entry_has_a_reason() -> None:
    assert not allowlist().reasons_missing()
    data = json.loads(audit.ALLOWLIST_PATH.read_text(encoding="utf-8"))
    for group in ("tokens", "words", "texts"):
        assert all(str(reason).strip() for reason in data[group].values()), group
    for group in ("token_patterns", "text_patterns", "span_patterns"):
        assert all(str(entry["reason"]).strip() and entry["regex"] for entry in data[group]), group


@needs_node
def test_the_static_german_texts_are_clean() -> None:
    found = audit.audit_static(allowlist())
    assert not found, "\n".join(f.short() for f in found[:40])


@needs_node
def test_every_german_text_of_the_panel_differs_from_the_english_one_or_is_listed() -> None:
    """A German entry that is the English one word for word is an untranslated text (names, units and symbols are listed)."""
    same: list[str] = []
    for source, rows in audit.static_sources().items():
        for path, german, english in rows:
            letters = "".join(ch for ch in german if ch.isalpha())
            if english is not None and german == english and len(letters) >= 6 and " " in german:
                same.append(f"{source}:{path}: {german[:60]}")
    allowed = json.loads((Path(__file__).parent / "data" / "l10n_same_in_both.json").read_text(encoding="utf-8"))
    unlisted = [s for s in same if s.split(": ")[0] not in allowed]
    assert not unlisted, "\n".join(unlisted[:30])
    stale = sorted(set(allowed) - {s.split(": ")[0] for s in same})
    assert not stale, f"entries that no longer apply: {stale[:10]}"


def test_the_rendered_german_views_are_clean() -> None:
    data = json.loads(CORPUS.read_text(encoding="utf-8"))
    assert len(data["views"]) >= 40 and sum(len(v) for v in data["views"].values()) > 5000
    allow = allowlist()
    items = [(view, text) for view, texts in data["views"].items() for text in texts]
    found = audit.audit(items, allow)
    assert not found, f"{len(found)} findings {audit.summary(found)}\n" + "\n".join(f.short() for f in found[:40])


def test_the_corpus_covers_every_view_of_the_panel() -> None:
    import re

    panel = (WWW / "hydroponics-panel.js").read_text(encoding="utf-8")
    nav = re.search(r"const NAV = \[(.*?)\n\];", panel, re.DOTALL)
    assert nav
    views = set(re.findall(r'view: "(\w+)"', nav.group(1))) or set(re.findall(r'\["(\w+)", "nav_', nav.group(1)))
    shown = {name.split("@")[0].split(".")[0] for name in json.loads(CORPUS.read_text(encoding="utf-8"))["views"]}
    assert views, "the views of the menu could not be read"
    assert views <= shown, sorted(views - shown)


def test_the_allowlist_has_no_stale_entry() -> None:
    """Runs the checks that use the allowlist, then refuses entries that matched nothing."""
    allow = audit.Allowlist.load()
    data = json.loads(CORPUS.read_text(encoding="utf-8"))
    audit.audit([(v, t) for v, ts in data["views"].items() for t in ts], allow)
    if shutil.which("node"):
        audit.audit_static(allow)
    declared = (
        {f"token:{k}" for k in allow.tokens}
        | {f"word:{k}" for k in allow.words}
        | {f"text:{k}" for k in allow.texts}
        | {f"text_pattern:{p.pattern}" for p, _ in allow.text_patterns}
        | {f"span_pattern:{p.pattern}" for p, _ in allow.span_patterns}
        | {f"token_pattern:{p.pattern}" for p, _ in allow.token_patterns}
    )
    stale = sorted(declared - allow.used)
    assert not stale, stale


def test_the_dashboard_cards_name_crops_and_targets_in_the_view_language() -> None:
    cards = (WWW / "hydroponics-cards.js").read_text(encoding="utf-8")
    assert "function cropName(inv, cropId, lang)" in cards
    assert "`${planting.crop} (${planting.variety})`" not in cards  # the name of the crop in the library, not the raw crop field
    assert 'replace(/^oversupply:/, `${t.dash_oversupply}: `)' not in cards  # the target is resolved, not printed raw
    assert "nutrient_warnings_keys" in cards and "today_nutrient" in cards
    assert cards.count("today_nutrient:") == 2  # the text exists in both languages

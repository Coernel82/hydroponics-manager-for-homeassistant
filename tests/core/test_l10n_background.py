"""Stage L10N: the background texts (notifier, to-do list) and the care rule texts in the language of Home Assistant.

The sentences of the messages come from the translation files; the values they are filled with (crop names, the label of a
care rule key, the text of a care rule) are localized from the tables of the panel (``core/texts/localized.py``), so the panel
and the background texts cannot drift apart. Registry care rules are checked here: every key has a label and every text a
German text.
"""

from __future__ import annotations

import json
import re
import string
from datetime import UTC, datetime
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core.automation import Measured, derive
from custom_components.hydroponics_manager.core.model.automation import AutomationKind
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.household import DemandOrigin
from custom_components.hydroponics_manager.core.texts import CATALOGUE, localized

from assistant_fixtures import ENTRY, NOW, STRAWBERRY, TOMATO, facility, global_repo
from l10n_tools import audit_text

ROOT = Path(__file__).resolve().parents[2]
PANEL = ROOT / "custom_components" / "hydroponics_manager" / "www" / "hydroponics-panel.js"
REGISTRY = ROOT / "custom_components" / "hydroponics_manager" / "core" / "registry" / "offline" / "registry.json"
ALL = "ABCDEFGIJKL"
MARCH = datetime(2027, 3, 1, 9, 0, tzinfo=UTC)


@pytest.fixture(scope="module", autouse=True)
def _tables():
    localized.load()
    assert localized._BLOCKS, "the tables of the panel could not be read"  # noqa: SLF001


def _care_rules() -> list[dict]:
    data = json.loads(REGISTRY.read_text(encoding="utf-8"))
    return [r for c in data["crops"] for r in (c.get("care_rules") or [])]


def _digits(text: str) -> list[str]:
    return sorted(re.findall(r"\d+(?:[.,]\d+)?", text))


def test_every_registry_care_rule_key_has_a_label_and_every_text_a_german_text() -> None:
    rules = _care_rules()
    block = localized._BLOCKS["CARE_TEXTS"]  # noqa: SLF001
    assert set(block["de"]["keys"]) == set(block["en"]["keys"]) == {r["key"] for r in rules}
    assert set(block["de"]["texts"]) == {r["text"] for r in rules}
    for english, german in block["de"]["texts"].items():
        assert german.strip() and german != english
        # numbers, units and limits survive the translation unchanged (a decimal comma is the only allowed change)
        assert _digits(english.replace(".", ",")) == _digits(german), english
    for lang in ("de", "en"):
        assert all(label.strip() for label in block[lang]["keys"].values())


def test_the_german_care_texts_are_in_du_form_and_not_english() -> None:
    block = localized._BLOCKS["CARE_TEXTS"]  # noqa: SLF001
    problems = [t for t in block["de"]["texts"].values() if audit_text(t)]
    assert not problems, problems[:5]
    assert not [t for t in block["de"]["texts"].values() if re.search(r"\b(Sie|Ihre|Ihr|Ihnen)\b", t)]


def test_language_and_helpers() -> None:
    assert [localized.language_of(x) for x in ("de", "DE-at", "en-GB", "fr", None, "")] == ["de", "de", "en", "en", "en", "en"]
    assert localized.care_key_label("tying", "de") == "Aufbinden" and localized.care_key_label("tying", "en") == "Tie up"
    assert localized.care_key_label("my_own_rule", "de") == "my_own_rule"  # an own rule stays as the user wrote it
    text = "Remove the runners."
    assert localized.care_text(text, "de") == "Entferne die Ausläufer." and localized.care_text(text, "en") == text
    assert localized.care_text("Mein eigener Text", "de") == "Mein eigener Text"
    assert localized.crop_label("Strawberry", ["Erdbeere"], "de") == "Erdbeere"
    assert localized.crop_label("Strawberry", ["Erdbeere"], "en") == "Strawberry"
    assert localized.crop_label("Strawberry", [], "de") == "Strawberry"


def test_the_notes_render_in_german_from_the_catalogue_of_the_panel() -> None:
    assert localized.render("assistant.crop_not_found", {"crop_id": "x"}, "de") == "Kultur x nicht gefunden"
    assert localized.render("assistant.crop_not_found", {"crop_id": "x"}, "en") == "crop x not found"
    assert localized.render("no.such_key", {}, "de") == "no.such_key"  # like the English renderer: the key itself
    bad = []
    for key, template in CATALOGUE.items():
        params = {name.split(".")[0].split("[")[0]: 1.5 for _, name, _, _ in string.Formatter().parse(template) if name}
        german = localized.render(key, params, "de")
        if german == localized.render(key, params, "en") and re.search(r"[a-z]{4,} [a-z]{4,}", template):
            bad.append(key)
    # a few notes read the same in both languages (formulas, abbreviations); anything more means a missing German text
    assert len(bad) < 40, bad[:10]


def _accepted():
    glob = global_repo(persons=3)
    entry = facility(glob, towers=1, buckets=6)
    from custom_components.hydroponics_manager.core.assistant import accept_plan, propose_plan, save_wish

    save_wish(glob, STRAWBERRY, (5, 6, 7, 8, 9), 0.0629, heated=False, origin=DemandOrigin.RULE_OF_THUMB)
    save_wish(glob, TOMATO, (6, 7, 8, 9), 0.529, heated=False, origin=DemandOrigin.RULE_OF_THUMB)
    proposal = propose_plan(glob, {ENTRY: entry}, NOW).value
    accept_plan(glob, {ENTRY: entry}, proposal, NOW)
    return glob, entry, next(iter(entry.list(Greenhouse)))


def test_the_values_of_the_background_messages_follow_the_language() -> None:
    glob, entry, house = _accepted()
    german = derive(entry, glob, house.id, MARCH, UTC, Measured(), ALL, entry_id=ENTRY, household={ENTRY: entry}, lang="de")
    english = derive(entry, glob, house.id, MARCH, UTC, Measured(), ALL, entry_id=ENTRY, household={ENTRY: entry})
    steps_de = [o for o in german.occurrences if o.kind == AutomationKind.ASSISTANT_STEP]
    steps_en = [o for o in english.occurrences if o.kind == AutomationKind.ASSISTANT_STEP]
    assert steps_de and len(steps_de) == len(steps_en)
    assert [o.key for o in steps_de] == [o.key for o in steps_en]  # the keys do not depend on the language
    crops_de = {o.data["crop"] for o in steps_de if o.message_key != "auto_assistant_nutrient_prepare"}
    crops_en = {o.data["crop"] for o in steps_en if o.message_key != "auto_assistant_nutrient_prepare"}
    assert {"Erdbeere", "Tomate"} <= crops_de and crops_de != crops_en
    care = [o for o in steps_de if o.message_key == "auto_assistant_care"]
    registry_english = {r["text"] for r in _care_rules()}
    assert care and all(o.data["task"] not in registry_english and not re.search(r"\b(the|and|to|of)\b", o.data["task"]) for o in care)
    assert any(o.data["task"] in localized._BLOCKS["CARE_TEXTS"]["de"]["texts"].values() for o in care)  # noqa: SLF001


def test_the_panel_shows_care_rules_through_the_tables() -> None:
    panel = PANEL.read_text(encoding="utf-8")
    assert "this._careKey(rule.key)" in panel and "this._careText(rule.text)" in panel
    assert "this._careText(s.text)" in panel and "this._careKey(x.care_rule)" in panel
    assert not re.search(r"`\$\{rule\.key\}: \$\{rule\.text\}", panel)

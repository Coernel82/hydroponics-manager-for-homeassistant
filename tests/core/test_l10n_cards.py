"""Stage L10N: the dashboard cards (``www/hydroponics-cards.js``) in German and English, run with a DOM stub (needs node).

The today card names crops by the display name of the library (no ``crop:...`` id), resolves the supply targets of the surplus
warnings and shows ``Overview.nutrient_warnings`` in short, in the language of the card; the supply card names its crops the same way.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from l10n_tools import audit_text

WWW = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager" / "www"
SMOKE = Path(__file__).parent / "js" / "cards_smoke.mjs"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")


@pytest.fixture(scope="module")
def rendered() -> dict[str, list[str]]:
    done = subprocess.run(["node", str(SMOKE), str(WWW)], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_the_cards_show_crops_by_their_display_name(rendered) -> None:
    for key in ("today_de", "supply_de"):
        text = "\n".join(rendered[key])
        assert "Gurke" in text and "Cucumber" not in text and "crop:" not in text, key
    for key in ("today_en", "supply_en"):
        text = "\n".join(rendered[key])
        assert "Cucumber" in text and "Gurke:" not in text and "crop:" not in text, key


@needs_node
def test_the_surplus_warning_names_its_target_and_the_nutrient_warning_is_short_and_translated(rendered) -> None:
    german = rendered["today_de"]
    assert "Erwartete Ernte über dem Ziel: Gurke" in german
    assert "Erwartete Ernte über dem Ziel: Gurken fuer den Sommer" in german  # a target is shown by its name
    assert any(x.startswith("Nährlösung: Gurke verträgt die Lösung von Turm wahrscheinlich nicht (Ca 33,3 %") for x in german)
    assert any("Nährlösung: eine Warnung für Turm" in x for x in german)  # a key the card does not know: a neutral line, no English text
    assert any(x.startswith("Nutrient solution: Cucumber probably does not tolerate") for x in rendered["today_en"])


@needs_node
def test_the_german_texts_of_the_cards_are_clean(rendered) -> None:
    bad = [(x, [f.token for f in audit_text(x)]) for key in ("today_de", "supply_de", "bare_de") for x in rendered[key] if audit_text(x)]
    assert not bad, bad[:10]


@needs_node
def test_the_today_card_shows_the_status_of_the_greenhouse_and_every_circuit(rendered) -> None:
    """Stage C1 (open item 3 of SPEC_GAP): spots, occupied slots, self-sufficiency and the light of every circuit from ``overview``."""
    german, english = rendered["today_de"], rendered["today_en"]
    assert "Stand" in german and "Status" in english
    assert "Spots: 3 · Belegte Slots: 12 (2 weitere für das Wachstum frei gehalten)" in german
    assert "Spots: 3 · Occupied slots: 12 (2 more kept free for growth)" in english
    assert "Autarkiegrad in diesem Jahr: 35 %" in german and "Self-sufficiency this year: 35 %" in english  # whole percent from 10 on
    for line in ("Kreislauf Turm: in Ordnung", "Kreislauf Rinne: Alarm", "Kreislauf Kiste: unbekannt"):
        assert line in german, line
    for line in ("Circuit Turm: ok", "Circuit Rinne: alarm", "Circuit Kiste: unknown"):
        assert line in english, line
    # nothing computed: said, never 0 %; no circuit: said
    assert "Autarkiegrad in diesem Jahr: nicht berechnet" in rendered["bare_de"] and "Noch keine Kreisläufe." in rendered["bare_de"]
    assert "Self-sufficiency this year: not computed" in rendered["bare_en"] and "No circuits yet." in rendered["bare_en"]

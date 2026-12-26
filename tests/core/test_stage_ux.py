"""Stage UX (W3-G, "no scientific paper, but a tool"): the declutter primitives of the panel and what must stay visible.

Static checks of ``www/hydroponics-panel.js`` and ``www/hydroponics-shared.js`` (read as text, plus node for the string table and a
DOM stub for the primitives), so they run with the core suite. What the rendered views show (visible text before and after) is
measured in the browser bench and recorded in ``docs/DESIGN.md``; the bench also reports for every view whether each safety text
below is rendered visibly (not behind an info button, not inside a closed details).
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WWW = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager" / "www"
PANEL = WWW / "hydroponics-panel.js"
SHARED = WWW / "hydroponics-shared.js"
JS = Path(__file__).parent / "js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")

# Texts that must stay in the foreground: the demo banner, the light-control release marker, the maintenance lock, alarms,
# "nothing is switched" of the simulation and the season mode, and the approval confirmations.
SAFETY_KEYS = [
    "demo_banner", "demo_banner_entities", "start_demo", "sim_marker", "sim_result", "lc_marker_on", "lc_marker_off", "lc_demo",
    "lc_acting", "lc_options_hint", "apr_record_only", "apr_confirm", "ml_request_note", "today_alarms", "dl_proposal_only",
    "sm_hint", "sp_hint", "set_season_hint", "hv1_heater_hint", "notice", "unknown_result",
]
# calls that hide their text behind a button or in a closed section
HIDING = re.compile(r"this\._hint\(|this\._details\(|hmInfoButton\(|hmInfoAdd\(|hmDetails\(")


def _panel() -> str:
    return PANEL.read_text(encoding="utf-8")


def _strings() -> dict:
    done = subprocess.run(["node", str(JS / "panel_strings.mjs"), str(PANEL)], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _flat(obj, prefix=""):
    for key, value in obj.items():
        if isinstance(value, dict):
            yield from _flat(value, f"{prefix}{key}.")
        else:
            yield f"{prefix}{key}", value


def test_the_shared_module_defines_the_three_primitives_and_the_panel_uses_them():
    shared = SHARED.read_text(encoding="utf-8")
    for name in ("hmInfoButton", "hmInfoAdd", "hmBadge", "hmDetails", "HM_UX_CSS"):
        assert re.search(rf"export (function|const) {name}\b", shared), name
    panel = _panel()
    assert re.search(r"\bHM_UX_CSS, hmInfoButton, hmInfoAdd, hmBadge, hmDetails\b", panel)
    assert "${HM_UX_CSS}" in panel
    for method in ("_hint(parent, text)", "_badge(label, tone, title)", "_details(summary, body, id, open)"):
        assert f"  {method} {{" in panel, method


def test_the_primitives_are_used_across_the_views():
    panel = _panel()
    assert len(re.findall(r"this\._hint\(", panel)) >= 120
    assert len(re.findall(r"this\._badge\(", panel)) >= 6
    assert len(re.findall(r"this\._details\(", panel)) >= 5


def test_safety_texts_are_never_given_to_an_info_button_or_a_collapsed_section():
    panel = _panel()
    problems = []
    for key in SAFETY_KEYS:
        uses = [m.start() for m in re.finditer(rf"\bt\.{key}\b", panel)]
        assert uses, f"{key} is not shown anywhere"
        for at in uses:
            start = max(panel.rfind(";", 0, at), panel.rfind("\n", 0, at))
            if HIDING.search(panel[start:at]):
                problems.append(f"{key} at character {at}: {panel[start:at + 40].strip()[:120]}")
    assert not problems, "\n".join(problems)


def test_the_foreground_markers_keep_their_emphasis_classes():
    panel = _panel()
    for css in (".demo-banner {", ".lc-marker-on {", ".sim-marker {"):
        assert css in panel
    # the hiding calls never wrap the marker cards themselves
    for marker in ('"card demo-banner"', 'lc-marker-on'):
        for m in re.finditer(re.escape(marker), panel):
            line_start = panel.rfind("\n", 0, m.start())
            assert not HIDING.search(panel[line_start:m.start()]), marker


@needs_node
def test_new_ux_strings_exist_in_german_and_english_in_the_du_form():
    strings = _strings()
    de, en = dict(_flat(strings["de"])), dict(_flat(strings["en"]))
    ux = sorted(k for k in set(de) | set(en) if k.startswith("ux_"))
    assert {"ux_info", "ux_sources", "ux_details"} <= set(ux)
    for key in ux:
        assert key in de and key in en, key
        assert de[key].strip() and en[key].strip(), key
        assert not re.search(r"\b(Sie|Ihre?[nrms]?)\b", de[key]), f"{key}: not the du-form"


@needs_node
def test_the_german_and_english_string_tables_have_the_same_keys_and_placeholders():
    strings = _strings()
    de, en = dict(_flat(strings["de"])), dict(_flat(strings["en"]))
    assert set(de) == set(en), (sorted(set(de) - set(en))[:10], sorted(set(en) - set(de))[:10])
    placeholder = re.compile(r"\{(\w+)(?::[^}]*)?\}")
    differing = [k for k in de if isinstance(de[k], str) and set(placeholder.findall(de[k])) != set(placeholder.findall(en[k]))]
    assert not differing, differing[:10]


@needs_node
def test_every_hint_and_note_text_still_exists_in_both_languages_after_the_move():
    """Nothing is removed: each text given to an info button is a key of both tables."""
    strings = _strings()
    de, en = dict(_flat(strings["de"])), dict(_flat(strings["en"]))
    keys = set(re.findall(r"this\._hint\(\w+, t\.([\w.]+)\)", _panel()))
    assert len(keys) >= 100
    missing = sorted(k for k in keys if not de.get(k) or not en.get(k))
    assert not missing, missing


@needs_node
def test_the_primitives_run_against_a_dom_stub():
    done = subprocess.run(["node", str(JS / "ux_smoke.mjs"), str(WWW)], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert done.returncode == 0 and "OK" in done.stdout, done.stderr + done.stdout

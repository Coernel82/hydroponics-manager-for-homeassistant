"""Stage DB: dashboard cards, the shared drawing module and the dashboard strategy (static checks of the www files).

Pure checks that read the JavaScript files as text (and, where Node is installed, run ``node --check`` and a DOM-stub smoke
test), so they run with the core suite. The Home Assistant side (extra module url) is tested in ``tests/ha``.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager"
WWW = PACKAGE / "www"
SHARED = WWW / "hydroponics-shared.js"
CARDS = WWW / "hydroponics-cards.js"
PANEL = WWW / "hydroponics-panel.js"

#: Services the cards may call. All of them only read (no record is written, nothing is switched).
READ_ALLOWLIST = {
    "overview", "upcoming_tasks", "due_reminders", "climate_risks", "list_inventory",
    "greenhouse_scene", "sky_state", "technology_schematic", "supply_breakdown", "list_library",
}
WRITE_PREFIXES = ("create_", "set_", "update_", "assign_", "unassign_", "record_", "archive_", "restore_", "rename_", "plant", "move_",
                  "end_", "cancel_", "confirm_", "mark_", "request_", "release_", "reset_", "add_", "save_", "accept_", "deliver_",
                  "configure_", "send_", "calibrate_", "propose_")


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _service_names() -> set[str]:
    return set(re.findall(r"^([a-z_]+):\s*$", _text(PACKAGE / "services.yaml"), re.M))


def _block(source: str, name: str, lang: str) -> dict[str, str]:
    """The top-level keys (4 spaces) of the language block of a ``NAME = {en: {...}, de: {...}}`` constant."""
    start = source.index(f"const {name} = {{")
    a = source.index(f"\n  {lang}: {{\n", start)
    b = source.index("\n  },", a)
    return {m.group(1): m.group(0) for m in re.finditer(r"^    (\w+): .*$", source[a:b], re.M)}


def test_shared_module_exports_the_drawing_code():
    source = _text(SHARED)
    exported = set(re.findall(r"^export (?:async )?(?:function|const|class) (\w+)", source, re.M))
    needed = {"hmRenderScene", "hmFloorPlan", "hmTechLane", "hmSparkline", "hmSvg", "hmFinite", "hmFmt", "hmDefaultRotation",
              "HM_TEXT", "HM_TECH_CSS", "HM_SPARK_CSS", "TECH_NARROW_PX"}
    assert needed <= exported, sorted(needed - exported)
    assert "HydroponicsManagerPanel" not in source and "this._hass" not in source  # no panel state in the shared code
    assert "callWS" not in source and "callService" not in source  # no Home Assistant calls either


def test_panel_imports_the_shared_module_and_no_longer_defines_it():
    panel = _text(PANEL)
    assert re.search(r"await import\(`\./hydroponics-shared\.js\$\{new URL\(import\.meta\.url\)\.search\}`\)", panel)
    for name in ("hmRenderScene", "hmFloorPlan", "hmTechLane", "hmSparkline", "hmDefaultRotation"):
        assert not re.search(rf"^function {name}\b", panel, re.M), name  # moved, not copied
        assert re.search(rf"\b{name}\b", panel), name  # still used
    assert "HM_TEXT" in panel and "Object.assign(STRINGS[lang], HM_TEXT[lang])" in panel


def test_cards_import_the_shared_module_with_the_same_cache_buster():
    cards = _text(CARDS)
    assert re.search(r"await import\(`\./hydroponics-shared\.js\$\{new URL\(import\.meta\.url\)\.search\}`\)", cards)
    for name in ("hmRenderScene", "hmTechLane", "hmSparkline"):
        assert not re.search(rf"^(?:export )?function {name}\b", cards, re.M), name


def test_the_shared_texts_are_complete_in_both_languages_and_moved_out_of_the_panel():
    shared = _text(SHARED)
    en, de = _block(shared, "HM_TEXT", "en"), _block(shared, "HM_TEXT", "de")
    assert set(en) == set(de), (sorted(set(en) ^ set(de)))
    assert len(en) > 60
    panel = _text(PANEL)
    panel_en = _block(panel, "STRINGS", "en")
    assert not set(en) & set(panel_en)  # one place per text
    for key in ("dashcard_title", "dashcard_create", "dashcard_exists", "dashcard_yaml_hint"):
        assert key in panel_en and key in _block(panel, "STRINGS", "de")


def test_card_texts_have_both_languages_and_the_du_form():
    cards = _text(CARDS)
    en, de = _block(cards, "CARD_TEXT", "en"), _block(cards, "CARD_TEXT", "de")
    assert set(en) == set(de), (sorted(set(en) ^ set(de)))
    german = " ".join(de.values()) + " " + " ".join(_block(_text(PANEL), "STRINGS", "de").get(k, "") for k in ("dashcard_hint", "dashcard_admin", "dashcard_yaml_hint"))
    assert not re.search(r"\b(Sie|Ihre?[nmrs]?)\b", german)


def test_the_cards_only_call_read_services():
    cards = _text(CARDS)
    declared = set(re.findall(r'"(\w+)"', re.search(r"const READ_SERVICES = new Set\(\[(.*?)\]\);", cards, re.S).group(1)))
    assert declared == READ_ALLOWLIST
    assert not [s for s in declared if s.startswith(WRITE_PREFIXES)], "an allowlisted service looks like a write"
    called = set(re.findall(r"this\._read\(\s*\"(\w+)\"", cards))
    assert called and called <= READ_ALLOWLIST, called - READ_ALLOWLIST
    # every quoted string in the file that is the name of a service of the integration must be on the allowlist
    quoted = set(re.findall(r'"(\w+)"', cards))
    assert (quoted & _service_names()) <= READ_ALLOWLIST, sorted((quoted & _service_names()) - READ_ALLOWLIST)
    assert not re.search(r"(?<![\w.])fetch\(", cards)  # (the card's own method is this._fetch)
    # the one place that calls Home Assistant is the guarded read(); no other way to call a service or to change a state
    assert cards.count("callWS(") == 1 and "READ_SERVICES.has(service)" in cards
    for forbidden in ("callService", "turn_on", "turn_off", "homeassistant.", "XMLHttpRequest", "WebSocket", "sendMessage"):
        assert forbidden not in cards, forbidden


def test_the_read_services_of_the_cards_exist_and_the_cards_pass_no_unknown_data():
    assert READ_ALLOWLIST <= _service_names()


def test_cards_are_registered_for_the_card_picker_and_the_strategy():
    cards = _text(CARDS)
    for tag in ("hydroponics-today-card", "hydroponics-scene-card", "hydroponics-schematic-card", "hydroponics-supply-card"):
        assert f'"{tag}"' in cards, tag
    assert "window.customCards" in cards and "customElements.define(name, cls)" in cards
    assert "cls.getStubConfig = stub" in cards
    assert '"ll-strategy-dashboard-hydroponics"' in cards and '"ll-strategy-hydroponics"' in cards  # current and legacy tag
    assert "static async generate(config, hass)" in cards
    assert "setConfig(config)" in cards and "getCardSize()" in cards
    for tag in ("today", "scene", "schematic", "supply"):  # the strategy builds the cards in the described order
        assert f"custom:hydroponics-{tag}-card" in cards
    order = [cards.index(f"custom:hydroponics-{tag}-card") for tag in ("today", "scene", "schematic", "supply")]
    assert order == sorted(order)


def test_the_cards_module_is_part_of_the_package_and_served_with_the_panel():
    const = _text(PACKAGE / "const.py")
    assert 'CARDS_MODULE_FILE: Final = "hydroponics-cards.js"' in const
    assert (WWW / "hydroponics-cards.js").is_file()
    glue = _text(PACKAGE / "ha" / "panel.py")
    assert "add_extra_js_url(hass, f\"{STATIC_URL_PATH}/{CARDS_MODULE_FILE}?v={version}\")" in glue


def test_the_dashboard_button_acts_only_on_a_click_and_refuses_an_existing_path():
    panel = _text(PANEL)
    assert 'const DASHBOARD_PATH = "hydroponics-dashboard"' in panel and "-" in "hydroponics-dashboard"
    assert re.search(r'const DASHBOARD_YAML = "[^"\n]*\\nstrategy:\\n  type: custom:hydroponics\\n"', panel)
    assert len(re.findall(r"\bthis\._dashCreate\(\)", panel)) == 1  # only the click handler starts the creation
    assert 'create.addEventListener("click", () => this._dashCreate())' in panel
    body = panel[panel.index("async _dashCreate()"):]
    body = body[: body.index("\n  }\n")]
    assert body.index("_dashExists()") < body.index("lovelace/dashboards/create") < body.index("lovelace/config/save")
    assert '"custom:hydroponics"' in body
    for write in ("lovelace/dashboards/delete", "lovelace/dashboards/update", "lovelace/config/delete"):
        assert write not in panel  # nothing is deleted or overwritten


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
@pytest.mark.parametrize("path", [SHARED, CARDS, PANEL], ids=lambda p: p.name)
def test_javascript_files_pass_node_check(path: Path):
    done = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_shared_module_runs_against_a_dom_stub():
    script = Path(__file__).parent / "js" / "shared_smoke.mjs"
    done = subprocess.run(["node", str(script), str(WWW)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and "OK" in done.stdout, done.stderr + done.stdout


def test_manifest_still_valid_json():
    assert json.loads(_text(PACKAGE / "manifest.json"))["domain"] == "hydroponics_manager"

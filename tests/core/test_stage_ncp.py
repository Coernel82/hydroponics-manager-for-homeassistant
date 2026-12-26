"""Stage NCP: the panel part of the nutrient compromise (static checks of the panel source; no browser)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PANEL = (ROOT / "custom_components" / "hydroponics_manager" / "www" / "hydroponics-panel.js").read_text(encoding="utf-8")


def _block(lang: str, prefix: str) -> set[str]:
    """The keys with ``prefix`` of the STRINGS table of one language (a key at the start of a line, four spaces in)."""
    start = PANEL.index(f"\n  {lang}: {{\n    title:") if f"\n  {lang}: {{\n    title:" in PANEL else PANEL.index(f"\n  {lang}: {{")
    end = PANEL.index("\n  },\n", start)
    return set(re.findall(rf"^    ({prefix}\w*):", PANEL[start:end], re.M))


def test_the_pending_text_file_is_gone():
    assert not (ROOT / "docs" / "pending_panel_texts_nc.json").exists()


def test_new_strings_exist_in_german_and_english():
    for prefix in ("nc_", "ng_", "ncs_"):
        de, en = _block("de", prefix), _block("en", prefix)
        assert de and de == en, (prefix, sorted(de ^ en))


def test_the_panel_calls_the_existing_services_and_shows_the_codes():
    for service in ("nutrient_grouping", "set_nutrient_compromise_settings", "propose_nutrient_recipe"):
        assert f'"{service}"' in PANEL
    for code in ("tank_compromise_strong", "tank_not_tolerated"):
        assert code in PANEL
    for key in ("planned_status", "not_tolerated", "too_few_tanks_for_crops"):
        assert f"nutrient_compromise.{key}" in PANEL
    assert "nutrient_warnings" in PANEL


def test_not_tolerated_warnings_are_not_only_behind_an_info_button():
    # the intolerances of a compromise are paragraphs of the tone "bad"
    assert re.search(r'el\("p", "bad", this\._noteText\(\{ key: "nutrient_compromise\.not_tolerated"', PANEL)

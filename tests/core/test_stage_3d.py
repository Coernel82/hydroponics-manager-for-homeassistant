"""Stage 3D: the realistic WebGL view of the panel (www/hydroponics-scene3d.js), checked without a browser.

* three.js (www/vendor/three.min.js, 762 KB) is only ever loaded by a dynamic ``import(``, never by a static import, in every
  www file, and the 3D module itself only dynamically by the panel (the overview, the cards and the other views never load it).
* The module exports its mount function and the plain-number part (mapping, layout) runs in node without three.js; the mapping
  keeps the handedness and the first camera shows the compass rose and the sun where the perspective drawing shows them
  (tests/core/js/scene3d_check.mjs).
* The new panel texts exist in German and English with the same placeholders; German in the du-form.
* ``node --check`` of the changed www files.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WWW = ROOT / "custom_components" / "hydroponics_manager" / "www"
JS = Path(__file__).parent / "js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
OWN = sorted(p for p in WWW.glob("*.js"))  # the vendored bundle lives in www/vendor and is not ours


def _code_lines(path: Path) -> list[tuple[int, str]]:
    """The lines of a www file that are code (comment lines left out)."""
    return [(n, line) for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if not line.lstrip().startswith("//")]


def _node(*args: str) -> str:
    done = subprocess.run(["node", *args], capture_output=True, text=True, timeout=120, encoding="utf-8", check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def test_the_three_bundle_is_loaded_only_by_a_dynamic_import() -> None:
    hits = []
    for path in OWN:
        for number, line in _code_lines(path):
            if "vendor/three" in line:
                hits.append((path.name, number))
                assert "import(" in line, f"{path.name}:{number}: the bundle path outside a dynamic import"
            assert not re.match(r"\s*import\s[^(]*three", line), f"{path.name}:{number}: a static import of three.js"
            assert not re.match(r"\s*import\s[^(]*hydroponics-scene3d", line), f"{path.name}:{number}: a static import of the 3D module"
    assert [name for name, _ in hits] == ["hydroponics-scene3d.js"]


def test_only_the_panel_loads_the_3d_module() -> None:
    users = [(p.name, line) for p in OWN if p.name != "hydroponics-scene3d.js" for _, line in _code_lines(p) if "hydroponics-scene3d.js" in line]
    assert [name for name, _ in users] == ["hydroponics-panel.js"]
    assert "import(" in users[0][1]
    # the drawing stays the fallback and the compact pictures stay SVG: the shared renderer treats every projection but
    # "isometric" as the perspective camera
    shared = (WWW / "hydroponics-shared.js").read_text(encoding="utf-8")
    assert 'const persp = opts.projection !== "isometric";' in shared


def test_the_3d_view_is_disposed_when_it_is_not_shown() -> None:
    panel = (WWW / "hydroponics-panel.js").read_text(encoding="utf-8")
    assert "if (this._s3d && !this._s3dUsed) this._scene3dDispose();" in panel
    disconnected = panel[panel.index("  disconnectedCallback() {"):]
    assert "this._scene3dDispose()" in disconnected[: disconnected.index("\n  }\n")]
    module = (WWW / "hydroponics-scene3d.js").read_text(encoding="utf-8")
    for call in ("renderer.dispose()", "renderer.forceContextLoss()", "controls.dispose()", "ro.disconnect()"):
        assert call in module, call
    assert "requestAnimationFrame(" in module and "setAnimationLoop" not in module  # renders on demand, no loop


@needs_node
def test_node_checks_the_www_files() -> None:
    for path in OWN:
        _node("--check", str(path))


@needs_node
def test_the_mapping_and_the_first_camera_agree_with_the_drawing() -> None:
    assert _node(str(JS / "scene3d_check.mjs"), str(WWW)).strip().endswith("OK")


@needs_node
def test_the_new_panel_texts_exist_in_both_languages_in_the_du_form() -> None:
    strings = json.loads(_node(str(JS / "panel_strings.mjs"), str(WWW / "hydroponics-panel.js")))
    de, en = strings["de"], strings["en"]
    keys = ["s3_reset", "s3_loading", "s3_hint", "s3_no_webgl", "s3_load_failed", "s3_canvas", "s3_stars", "s3_stars_dim", "s3_stars_none"]
    for key in keys:
        assert de.get(key) and en.get(key), key
        assert set(re.findall(r"\{(\w+)\}", de[key])) == set(re.findall(r"\{(\w+)\}", en[key])), key
        assert not re.search(r"\b(Sie|Ihr|Ihre|Ihnen)\b", de[key]), key
    assert de["so_projection_opts"]["realistic"] == "3D (realistisch)"
    assert en["so_projection_opts"]["realistic"] == "3D (realistic)"
    assert de["so_opts"]["stars"] == "Sterne" and en["so_opts"]["stars"] == "Stars"
    assert set(de["so_opts"]) == set(en["so_opts"])
    assert "WebGL 2" in de["so_projection_hint"] and "WebGL 2" in en["so_projection_hint"]

"""Guiding principle: the data model has no dependency on Home Assistant."""

import ast
from pathlib import Path

CORE = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager" / "core"
FORBIDDEN = {"homeassistant", "voluptuous", "probatio"}


def test_no_core_file_imports_homeassistant():
    offenders = []
    for path in CORE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            else:
                continue
            offenders += [f"{path.name}: {n}" for n in names if n.split(".")[0] in FORBIDDEN]
    assert not offenders, offenders


def test_core_does_not_import_the_ha_layer():
    offenders = []
    for path in CORE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level >= 2 and (node.module or "").split(".")[0] == "ha":
                offenders.append(path.name)
    assert not offenders, offenders

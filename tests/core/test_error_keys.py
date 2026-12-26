"""Every error key raised in core or in the HA layer is mapped to its own translation, in both languages.

Pure static check (AST and JSON, no Home Assistant import), so it runs with the core suite on any machine. It guards
against the drift where a translated domain error reached the user as the raw fallback ``'<key> {placeholders}'``.
"""

import ast
import json
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager"
#: The module of the services package that defines DOMAIN_ERROR_KEYS and LAYER_ERROR_KEYS (one module before stage S1).
SERVICES = PACKAGE / "ha" / "services" / "common.py"
NOTIFIER = PACKAGE / "ha" / "notifier.py"
#: Classes whose first positional argument is a translation key (core/errors.py).
DOMAIN_ERRORS = {"DomainError", "ValidationFailed", "NotFound", "Archived", "OccupancyOverlap", "UnitError"}
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _name(func: ast.expr) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _raise_sites() -> tuple[dict[str, list[set[str]]], dict[str, list[set[str]]]]:
    """``(domain, layer)``: key -> keyword sets of every call that raises it with a literal key."""
    domain: dict[str, list[set[str]]] = {}
    layer: dict[str, list[set[str]]] = {}
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _name(node.func)
            kwargs = {k.arg for k in node.keywords if k.arg}
            first = node.args[0] if node.args else None
            literal = first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else None
            if name in DOMAIN_ERRORS and literal:
                domain.setdefault(literal, []).append(kwargs)
            elif name == "_service_error" and literal:
                layer.setdefault(literal, []).append(kwargs)
            elif name == "ConfigEntryError":
                key = next((k.value for k in node.keywords if k.arg == "translation_key"), None)
                if isinstance(key, ast.Constant):
                    placeholders = next((k.value for k in node.keywords if k.arg == "translation_placeholders"), None)
                    names = {k.value for k in placeholders.keys if isinstance(k, ast.Constant)} if isinstance(placeholders, ast.Dict) else set()
                    layer.setdefault(key.value, []).append(names)
    return domain, layer


def _constant_set(path: Path, name: str) -> set[str]:
    """The string literals of a module-level ``name = frozenset({...})`` or tuple assignment."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return {n.value for n in ast.walk(node.value) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    raise AssertionError(f"{name} not found in {path.name}")


def _exceptions(language: str) -> dict[str, str]:
    data = json.loads((PACKAGE / "translations" / f"{language}.json").read_text(encoding="utf-8"))
    return {key: entry["message"] for key, entry in data["exceptions"].items()}


def test_raised_domain_keys_are_mapped() -> None:
    """A domain key missing from DOMAIN_ERROR_KEYS would reach the user as the raw fallback text."""
    domain, _layer = _raise_sites()
    mapped = _constant_set(SERVICES, "DOMAIN_ERROR_KEYS")
    # The class defaults ("validation_failed" ...) are never raised without an explicit key.
    assert sorted(set(domain) - mapped) == []


def test_layer_keys_are_listed() -> None:
    _domain, layer = _raise_sites()
    listed = _constant_set(SERVICES, "LAYER_ERROR_KEYS")
    assert sorted(set(layer) - listed) == []


def test_translations_match_the_key_sets() -> None:
    """The exceptions sections hold exactly the mapped keys, the fallback and the notifier message texts."""
    expected = (
        _constant_set(SERVICES, "DOMAIN_ERROR_KEYS")
        | _constant_set(SERVICES, "LAYER_ERROR_KEYS")
        | {"domain_error"}
        | _constant_set(NOTIFIER, "MESSAGE_KEYS")
    )
    for language in ("en", "de"):
        assert set(_exceptions(language)) == expected, language


def test_placeholders_are_given_at_every_raise_site() -> None:
    """A placeholder of a message that a raise site does not pass would break the formatting of the message."""
    domain, layer = _raise_sites()
    problems = []
    for language in ("en", "de"):
        messages = _exceptions(language)
        for key, sites in (*domain.items(), *layer.items()):
            wanted = set(_PLACEHOLDER.findall(messages.get(key, "")))
            problems += [f"{language} {key}: missing {sorted(wanted - given)}" for given in sites if not wanted <= given]
    assert problems == []

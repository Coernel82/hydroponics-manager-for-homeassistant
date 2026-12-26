"""Keyed texts of the core (decision 28, stage T1): every text the core produces for the user is a key with parameters.

Pure static and unit checks (no Home Assistant), so they run with the core suite on any machine:

* the catalogue (``core/texts/``): keys, templates, every call site of ``note(...)`` uses an existing key with exactly the
  parameters of its template, and no key is dead;
* no emission site (``Result.unknown``/``contradictory``/``estimated``, the assumption and cause lists) builds a sentence as a
  string literal, f-string, concatenation or join any more;
* the runtime side (a ``Result`` built by the core with a plain cause fails in the whole suite: ``conftest.py``) and the
  wire form (``keyed``).
"""

import ast
import copy
import pickle
import re
import string
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core import status
from custom_components.hydroponics_manager.core.status import Result
from custom_components.hydroponics_manager.core.texts import CATALOGUE, Note, as_notes, keyed, note

PACKAGE = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager"
NAMESPACES = {key.split(".")[0] for key in CATALOGUE}
_KEY = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
_NAME = re.compile(r"(assum|cause|note)", re.IGNORECASE)


def _fields(template: str) -> set[str]:
    return {name.split(".")[0].split("[")[0] for _, name, _, _ in string.Formatter().parse(template) if name}


def _sources():
    for sub in ("core", "ha"):
        for path in sorted((PACKAGE / sub).rglob("*.py")):
            if "texts" in path.relative_to(PACKAGE).parts:
                continue
            yield path, ast.parse(path.read_text(encoding="utf-8"))


# ---- the catalogue ---------------------------------------------------------------------------------------------------


def test_catalogue_keys_and_templates_are_well_formed():
    assert len(CATALOGUE) > 500
    for key, template in CATALOGUE.items():
        assert _KEY.match(key), key
        assert isinstance(template, str), key
        _fields(template)  # a malformed template raises here


def test_every_note_call_uses_an_existing_key_with_the_parameters_of_its_template():
    problems = []
    used = 0
    for path, tree in _sources():
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "note"):
                continue
            first = node.args[0] if node.args else None
            if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
                continue  # a key chosen at run time (both branches are literals checked below)
            used += 1
            where = f"{path.name}:{node.lineno}"
            if first.value not in CATALOGUE:
                problems.append(f"{where}: unknown key {first.value}")
                continue
            if any(k.arg is None for k in node.keywords):
                continue
            given = {k.arg for k in node.keywords}
            wanted = _fields(CATALOGUE[first.value])
            if given != wanted:
                problems.append(f"{where}: {first.value} takes {sorted(wanted)}, given {sorted(given)}")
    assert used > 400
    assert not problems, "\n".join(problems)


def _key_literals(node: ast.AST):
    """The literal keys an expression can give: a string, or the branches of a conditional."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node
    elif isinstance(node, ast.IfExp):
        yield from _key_literals(node.body)
        yield from _key_literals(node.orelse)


def test_every_key_literal_is_in_the_catalogue_and_every_key_is_used():
    seen: set[str] = set()
    problems = []
    for path, tree in _sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in CATALOGUE:
                seen.add(node.value)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "note" and node.args:
                for literal in _key_literals(node.args[0]):
                    if literal.value not in CATALOGUE:
                        problems.append(f"{path.name}:{literal.lineno}: {literal.value}")
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):  # a table of keys: ``_MISSING_REASON_TEXTS``
                if any(isinstance(t, ast.Name) and t.id.endswith("_TEXTS") for t in node.targets):
                    for value in node.value.values:
                        if isinstance(value, ast.Constant) and value.value not in CATALOGUE:
                            problems.append(f"{path.name}:{value.lineno}: {value.value}")
    assert not problems, "\n".join(problems)
    dead = sorted(set(CATALOGUE) - seen - {"status.dummy", "status.not_implemented"})
    assert not dead, f"keys that no code uses: {dead}"


# ---- no sentence built as a string at an emission site --------------------------------------------------------------------


def _is_text(node: ast.AST) -> bool:
    """A sentence built in place: a non-empty literal, an f-string, a concatenation or format with a literal, a join."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and bool(re.search(r"\s", node.value))  # a code ("growth_height_unknown") is no sentence
    if isinstance(node, ast.JoinedStr):
        return any(isinstance(part, ast.Constant) and re.search(r"\s", part.value) for part in node.values)
    if isinstance(node, ast.BinOp):
        return _is_text(node.left) or _is_text(node.right)
    if isinstance(node, ast.IfExp):
        return _is_text(node.body) or _is_text(node.orelse)
    if isinstance(node, ast.Starred):
        return _is_text(node.value)
    if isinstance(node, ast.GeneratorExp | ast.ListComp):
        return _is_text(node.elt)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return node.func.attr in ("join", "format")
    return False


def _emission_args(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign | ast.AnnAssign) and getattr(node, "value", None) is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                name = target.id if isinstance(target, ast.Name) else target.attr if isinstance(target, ast.Attribute) else ""
                if (_NAME.search(name) or "ASSUMPTION" in name or "CAUSE" in name) and isinstance(node.value, ast.Tuple | ast.List):
                    yield from node.value.elts
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "Result":
            if func.attr in ("unknown", "contradictory"):
                yield from node.args
            elif func.attr == "estimated" and len(node.args) > 1 and isinstance(node.args[1], ast.List | ast.Tuple):
                yield from node.args[1].elts
        elif isinstance(func, ast.Attribute) and func.attr in ("append", "extend") and node.args:
            owner = func.value
            name = owner.id if isinstance(owner, ast.Name) else owner.attr if isinstance(owner, ast.Attribute) else ""
            if _NAME.search(name):
                arg = node.args[0]
                yield from arg.elts if func.attr == "extend" and isinstance(arg, ast.List | ast.Tuple) else [arg]
        for keyword in node.keywords:
            if keyword.arg in ("assumptions", "causes") and isinstance(keyword.value, ast.List | ast.Tuple):
                yield from keyword.value.elts


#: Emission sites that still carry a plain string on purpose (none: the list is the proof).
PLAIN_ALLOWED: set[str] = set()


def test_no_emission_site_builds_a_plain_sentence():
    problems = []
    for path, tree in _sources():
        for arg in _emission_args(tree):
            if _is_text(arg) and f"{path.name}:{arg.lineno}" not in PLAIN_ALLOWED:
                problems.append(f"{path.name}:{arg.lineno}: {ast.unparse(arg)[:80]}")
    assert not problems, "\n".join(problems)


# ---- the Note and the wire form --------------------------------------------------------------------------------------------


def test_a_note_is_its_english_text_and_carries_key_and_parameters():
    n = note("facility.greenhouse_not_found", greenhouse_id="gh1")
    assert n == "greenhouse 'gh1' not found" and isinstance(n, str)
    assert n.key == "facility.greenhouse_not_found" and n.params == {"greenhouse_id": "gh1"}
    assert n.as_dict() == {"key": n.key, "params": {"greenhouse_id": "gh1"}, "text": "greenhouse 'gh1' not found"}
    for copied in (copy.deepcopy(n), pickle.loads(pickle.dumps(n))):  # noqa: S301
        assert copied == n and copied.key == n.key and copied.params == n.params


def test_a_missing_key_renders_as_the_key_never_as_an_exception():
    assert note("nope.nothing", x=1) == "nope.nothing"


def test_a_list_parameter_of_notes_is_joined_and_travels_as_nested_keys():
    inner = [note("facility.greenhouse_not_found", greenhouse_id="a"), note("facility.greenhouse_not_found", greenhouse_id="b")]
    outer = note("planning.no_supply_target_can_be_checked", causes=inner)
    assert outer == "no supply target can be checked: greenhouse 'a' not found; greenhouse 'b' not found"
    assert [c["key"] for c in outer.as_dict()["params"]["causes"]] == ["facility.greenhouse_not_found"] * 2


def test_the_result_helpers_make_notes_and_combine_keeps_them():
    dummy = Result.not_implemented("module X")
    assert isinstance(dummy.causes[0], Note) and dummy.causes[0].key == "status.dummy" and dummy.causes[0] == "module X"
    joined = status.combine(1, [dummy])
    assert joined.causes[0].key == "status.not_implemented" and joined.causes[0] == "not_implemented:module X"
    several = Result.unknown(note("season.no_conditions_defined"), note("season.n_a"))
    assert [c.key for c in several.causes] == ["season.no_conditions_defined", "season.n_a"]


def test_the_suite_runs_in_strict_mode_and_a_plain_cause_built_by_the_core_is_refused():
    assert status.STRICT_NOTES, "tests/core/conftest.py turns the strict mode on (HM_STRICT_NOTES)"
    # built by test code: left alone (fakes of injected sources may speak plain text) ...
    assert Result.unknown("a plain text").causes == ("a plain text",)
    # ... built by the core: refused (the check looks at the code that builds the Result)
    from custom_components.hydroponics_manager.core import season_rules

    code = compile(
        "from custom_components.hydroponics_manager.core.status import Result\nR = Result.unknown('plain')",
        season_rules.__file__,
        "exec",
    )
    with pytest.raises(TypeError, match="without a key"):
        exec(code, {"__name__": "x"})  # noqa: S102


def test_keyed_puts_the_key_form_beside_the_english_text():
    one = note("season.no_conditions_defined")
    wire = keyed({
        "status": "unknown", "causes": (one, "a plain cause"), "assumptions": [], "name": one,
        "rows": [{"cause": one}], "plain": ["x", "y"],
    })
    assert wire["causes"] == ["no conditions defined", "a plain cause"]
    assert wire["causes_keys"] == [one.as_dict(), {"key": "", "params": {}, "text": "a plain cause"}]
    assert wire["name"] == "no conditions defined" and wire["name_key"] == one.as_dict()
    assert wire["rows"] == [{"cause": "no conditions defined", "cause_key": one.as_dict()}]
    assert "assumptions_keys" not in wire and "plain_keys" not in wire
    assert type(wire["causes"][0]) is str  # the wire carries plain strings
    assert as_notes([one])[0]["key"] == one.key

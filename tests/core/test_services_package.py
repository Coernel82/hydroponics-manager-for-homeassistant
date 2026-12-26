"""The services package keeps its shape (stage S1: ``ha/services.py`` became the package ``ha/services/``).

Pure static check (AST, no Home Assistant import), so it runs with the core suite on any machine. It guards what neither
``tools/check_names.py`` nor the core tests see: a name that ``ha/automation.py``, the integration setup or the HA tests
import from the package but the package does not bind any more would only fail when Home Assistant loads it.
"""

import ast
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "custom_components" / "hydroponics_manager"
SERVICES = PACKAGE / "ha" / "services"
SERVICES_MODULE = "custom_components.hydroponics_manager.ha.services"


def _tree(path: Path) -> ast.Module:
    with warnings.catch_warnings():  # a few test docstrings hold Windows paths (invalid escapes); only the tree counts
        warnings.simplefilter("ignore", SyntaxWarning)
        return ast.parse(path.read_text(encoding="utf-8"))


def _bound(tree: ast.Module) -> set[str]:
    """Names bound at the top level of a module: definitions, assignments and imports."""
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.TypeAlias):
            names.add(node.name.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
    return names


def _absolute(path: Path, node: ast.ImportFrom) -> str:
    """The absolute module an import refers to (relative imports resolved against the file's package)."""
    if node.level == 0:
        return node.module or ""
    package = list(path.relative_to(ROOT).with_suffix("").parts[:-1])
    base = package[: len(package) - (node.level - 1)]
    return ".".join([*base, *([node.module] if node.module else [])])


def test_area_modules_import_only_common() -> None:
    """An area module imports from ``common`` only, never from another area (no cycles); ``common`` imports no area."""
    problems = []
    for path in sorted(SERVICES.glob("*.py")):
        if path.name == "__init__.py":
            continue
        allowed = set() if path.name == "common.py" else {"common"}
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module not in allowed:
                problems.append(f"{path.name}: from .{node.module or ''} import {', '.join(a.name for a in node.names)}")
    assert problems == []


def test_package_binds_what_others_import() -> None:
    """Every name imported from the package elsewhere (integration and tests) is bound in its ``__init__.py``."""
    bound = _bound(_tree(SERVICES / "__init__.py"))
    imported: dict[str, list[str]] = {}
    for path in sorted([*PACKAGE.rglob("*.py"), *(ROOT / "tests").rglob("*.py")]):
        if SERVICES in path.parents:
            continue
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.ImportFrom) and _absolute(path, node) == SERVICES_MODULE:
                for alias in node.names:
                    imported.setdefault(alias.name, []).append(path.relative_to(ROOT).as_posix())
    assert {"async_register_services", "_commit", "ALL_ERROR_KEYS"} <= set(imported)  # the scan finds the known users
    assert sorted(name for name in imported if name not in bound) == []


def test_fallback_searches_every_module() -> None:
    """``__getattr__`` of the package (names of the former single module) searches every module of the package."""
    tree = _tree(SERVICES / "__init__.py")
    listed = next(
        {elt.id for elt in node.value.elts if isinstance(elt, ast.Name)}
        for node in tree.body
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_MODULES" for t in node.targets)
        and isinstance(node.value, ast.Tuple)
    )
    modules = {path.stem for path in SERVICES.glob("*.py") if path.name != "__init__.py"}
    assert listed == modules
    assert listed and "common" in listed

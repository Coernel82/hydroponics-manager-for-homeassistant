"""Static check for undefined names in the integration (HA cannot be imported on Windows).

Run before every deploy: ``python tools/check_names.py``. It catches typos such as a schema name that is used but never
defined, which only shows up as an import error on the live Home Assistant. Exit code 1 if anything is found.
"""

import ast
import builtins
import glob
import re
import sys

#: Names that exist at runtime without a definition in the file.
_RUNTIME = {"__file__", "T"}


def undefined_names(source: str) -> list[str]:
    """Names that are loaded but never bound anywhere in the file (a coarse check, no scoping)."""
    tree = ast.parse(source)
    defined = set(dir(builtins)) | _RUNTIME
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Import):
            defined.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            defined.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            defined.add(node.id)
        elif isinstance(node, ast.arg):
            defined.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            defined.add(node.name)
        elif isinstance(node, ast.TypeVar):
            defined.add(node.name)
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    return sorted(used - defined)


def _registration() -> tuple[dict[str, str], set[str] | None]:
    """``SERVICE_*`` constants (name -> service) and the constant names in the table ``_SERVICES`` (``None``: no table).

    The services are the package ``ha/services`` (one module per functional area since stage S1); every module is read.
    """
    constants: dict[str, str] = {}
    registered: set[str] | None = None
    for path in sorted(glob.glob("custom_components/hydroponics_manager/ha/services/*.py")):
        with open(path, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id.startswith("SERVICE_"):
                        constants[target.id] = node.value.value
            table = None
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_SERVICES" for t in node.targets):
                table = node.value
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_SERVICES" and node.value:
                table = node.value
            if table is not None:
                registered = {
                    elt.elts[0].id for elt in ast.walk(table) if isinstance(elt, ast.Tuple) and elt.elts and isinstance(elt.elts[0], ast.Name)
                }
    return constants, registered


def service_registration_gaps() -> list[str]:
    """Services that are defined (``SERVICE_*`` constant or ``services.yaml`` key) but not registered, or the reverse."""
    base = "custom_components/hydroponics_manager"
    constants, found = _registration()
    gaps = [] if constants else ["no SERVICE_* constant found in ha/services/"]
    if found is None:
        gaps.append("the registration table _SERVICES was not found in ha/services/")
    registered = found or set()
    with open(f"{base}/services.yaml", encoding="utf-8") as handle:
        yaml_keys = set(re.findall(r"^([a-z_0-9]+):", handle.read(), re.MULTILINE))
    registered_names = {constants[name] for name in registered if name in constants}
    gaps += [f"constant {name} is not registered" for name, value in constants.items() if name not in registered]
    gaps += [f"{value} is registered but missing in services.yaml" for value in sorted(registered_names - yaml_keys)]
    gaps += [f"{value} is in services.yaml but not registered" for value in sorted(yaml_keys - registered_names)]
    return gaps


def main() -> int:
    """Check every Python file of the integration."""
    failed = False
    for gap in service_registration_gaps():
        failed = True
        print(gap)
    constants, registered = _registration()
    print(f"{len(registered or ())} services registered, {len(constants)} SERVICE_* constants")
    for path in glob.glob("custom_components/hydroponics_manager/**/*.py", recursive=True):
        with open(path, encoding="utf-8") as handle:
            bad = undefined_names(handle.read())
        if bad:
            failed = True
            print(f"{path}: {', '.join(bad)}")
    print("undefined names found" if failed else "no undefined names")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

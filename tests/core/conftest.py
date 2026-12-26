"""Pure-core tests: import ``core`` without running the integration ``__init__`` (which imports Home Assistant).

Run with ``.venv-core`` (pytest only) so no Home Assistant pytest plugin is loaded:
    .venv-core\Scripts\python -B -m pytest tests/core -p no:cacheprovider
"""

import os
import sys
import types
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2] / "custom_components"
_PKG = _ROOT / "hydroponics_manager"

if "custom_components.hydroponics_manager" not in sys.modules:
    namespace = types.ModuleType("custom_components")
    namespace.__path__ = [str(_ROOT)]
    package = types.ModuleType("custom_components.hydroponics_manager")
    package.__path__ = [str(_PKG)]
    sys.modules["custom_components"] = namespace
    sys.modules["custom_components.hydroponics_manager"] = package
    namespace.hydroponics_manager = package


def pytest_configure(config):
    """Decision 28: in the whole core suite every cause and assumption of a Result must be a keyed ``Note``."""
    from custom_components.hydroponics_manager.core import status

    mode = os.environ.get("HM_STRICT_NOTES", "1")
    status.STRICT_NOTES = "record" if mode == "record" else mode not in ("", "0")


def pytest_terminal_summary(terminalreporter):
    from custom_components.hydroponics_manager.core import status

    for path, line, text in sorted(status.PLAIN_NOTES):
        terminalreporter.write_line(f"PLAIN NOTE {Path(path).name}:{line}: {text}")

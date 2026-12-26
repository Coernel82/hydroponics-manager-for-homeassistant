"""Loads ``tools/l10n_audit.py`` for the tests (``tools/`` is not a package) and offers a one-line check of a single text."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_PATH = Path(__file__).resolve().parents[2] / "tools" / "l10n_audit.py"
_spec = importlib.util.spec_from_file_location("l10n_audit", _PATH)
audit = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
sys.modules["l10n_audit"] = audit
_spec.loader.exec_module(audit)  # type: ignore[union-attr]

_ALLOW = None


def allowlist():
    """The allowlist of the project (``tests/core/data/l10n_allowlist.json``), loaded once."""
    global _ALLOW  # noqa: PLW0603
    if _ALLOW is None:
        _ALLOW = audit.Allowlist.load()
    return _ALLOW


def audit_text(text: str) -> list:
    """Findings of one German text (empty list: fine)."""
    return audit.analyse(text, allowlist())

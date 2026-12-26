"""Stage MCP: the access policy of the AI tools covers every service action exactly once (default deny)."""

from __future__ import annotations

import re
from pathlib import Path

from custom_components.hydroponics_manager.core.ai_access import (
    API_ID,
    BLOCKED_ACTIONS,
    MCP_PATH,
    READ_ACTIONS,
    WRITE_ACTIONS,
    action_kind,
)

_PKG = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager"


def _service_names() -> set[str]:
    text = (_PKG / "services.yaml").read_text(encoding="utf-8")
    return set(re.findall(r"^([a-z0-9_]+):", text, re.MULTILINE))


def test_every_action_is_classified_exactly_once() -> None:
    names = _service_names()
    assert names, "services.yaml has no actions"
    assert not READ_ACTIONS & WRITE_ACTIONS
    assert not READ_ACTIONS & BLOCKED_ACTIONS
    assert not WRITE_ACTIONS & BLOCKED_ACTIONS
    classified = READ_ACTIONS | WRITE_ACTIONS | BLOCKED_ACTIONS
    assert names - classified == set(), "new actions must be classified in core/ai_access.py"
    assert classified - names == set(), "core/ai_access.py names actions that do not exist"


def test_the_ai_has_the_rights_of_the_user() -> None:
    """Owner decision 2026-12-03: nothing is blocked; switching, approvals and the demo switch are write actions."""
    assert BLOCKED_ACTIONS == frozenset()
    for name in ("grant_control_approval", "request_maintenance_lock", "set_demo_mode", "assign_actuator", "deliver_due"):
        assert action_kind(name) == "write"


def test_kinds() -> None:
    assert action_kind("overview") == "read"
    assert action_kind("save_assistant_wish") == "write"
    assert action_kind("no_such_action") is None
    assert MCP_PATH == f"/api/mcp/{API_ID}"

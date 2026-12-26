"""Owner decision (2026-11-03): demo values never become Home Assistant states.

A state set by code (``hass.states.async_set``) or posted through the REST API (``/api/states/``) is recorded by the
recorder and written to InfluxDB like a real sensor. The integration and the repository tools must do neither; the
demo world keeps its values in memory only.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN = re.compile(r"states\.async_set|states\.set\(|/api/states/")


def test_integration_and_tools_never_write_states() -> None:
    files = [*ROOT.joinpath("custom_components").rglob("*.py"), *ROOT.joinpath("custom_components").rglob("*.js"),
             *ROOT.joinpath("tools").rglob("*.py")]
    offenders = [
        f"{path.relative_to(ROOT)}:{number}"
        for path in files
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if FORBIDDEN.search(line)
    ]
    assert not offenders, offenders

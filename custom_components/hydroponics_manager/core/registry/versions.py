"""Natural ordering of registry release names (``offline-9`` before ``offline-10``). Pure, no Home Assistant."""

from __future__ import annotations

import re
from collections.abc import Iterable

__all__ = ["newest_version", "version_key"]


def version_key(text: str) -> list[tuple[int, int, str]]:
    """Sort key that compares the digit runs of a release name as numbers, so ``offline-10`` sorts after ``offline-9``."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.split(r"(\d+)", text)]


def newest_version(versions: Iterable[str]) -> str | None:
    """The newest release name of ``versions`` in natural order; ``None`` for none."""
    return max(versions, key=version_key, default=None)

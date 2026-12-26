"""Stable random object IDs, and a deterministic sequence for generated data (the demo world)."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

#: While set, ``new_id`` draws from this ``(seed, counter)`` instead of the random source (``seeded_ids``).
_SEED: ContextVar[list | None] = ContextVar("hydroponics_id_seed", default=None)


def new_id(prefix: str = "") -> str:
    """Return a new random ID (16 hex chars), optionally prefixed, e.g. ``spot_3fa9...``.

    Inside ``seeded_ids`` the ID is the next one of a deterministic sequence (same seed, same IDs, same format).
    """
    seed = _SEED.get()
    if seed is None:
        token = secrets.token_hex(8)
    else:
        seed[1] += 1
        token = hashlib.sha256(f"{seed[0]}:{seed[1]}".encode()).hexdigest()[:16]
    return f"{prefix}_{token}" if prefix else token


@contextmanager
def seeded_ids(seed: str) -> Iterator[None]:
    """Make every ``new_id`` inside the block deterministic (the demo world is the same for the same inputs)."""
    token = _SEED.set([seed, 0])
    try:
        yield
    finally:
        _SEED.reset(token)

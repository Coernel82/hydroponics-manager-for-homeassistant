"""Ed25519 verification of register releases (stage RC): the real ``ReleaseVerifier`` of the HA layer.

Uses ``cryptography``, which Home Assistant itself requires (HA 2026.10.4: ``cryptography==50.0.1``); the integration adds no
requirement. The module imports nothing from Home Assistant, so it can be tested on its own. It only verifies: the private
key is never needed here, and nothing is stored.

Library check (stage C2, 2026-11-05): ``osv-scanner scan source`` 2.7.0 (the latest release, v2.7.0 of 2026-10-12) on
``cryptography==50.0.1``: no issues found. The pin of the HA version running live was not confirmed from here.
"""

from __future__ import annotations

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from ..core.registry.signature import PINNED_PUBLIC_KEYS
from ..core.status import Result
from ..core.texts import note

__all__ = ["Ed25519ReleaseVerifier", "pinned_public_keys"]

ED25519_SIGNATURE_LENGTH = 64


class Ed25519ReleaseVerifier:
    """Verifies a detached Ed25519 signature over the release bytes with one raw 32-byte public key."""

    def verify(self, data: bytes, signature: bytes, public_key: bytes) -> Result[bool]:
        """Valid ``True`` only for a matching signature; wrong, missing or malformed input is a keyed rejection."""
        if not signature:
            return Result.unknown(note("registry.signature_missing"))
        if len(signature) != ED25519_SIGNATURE_LENGTH:
            return Result.unknown(note("registry.signature_malformed"))
        try:
            key = Ed25519PublicKey.from_public_bytes(public_key)
        except (ValueError, TypeError):
            return Result.unknown(note("registry.signature_key_malformed"))
        try:
            key.verify(signature, data)
        except InvalidSignature:
            return Result.contradictory(note("registry.signature_invalid"))
        return Result.valid(True)


def pinned_public_keys() -> tuple[bytes, ...]:
    """The pinned maintainer keys (empty until the owner pins them: fetch adoption is off then)."""
    return PINNED_PUBLIC_KEYS

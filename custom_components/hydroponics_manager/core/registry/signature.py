"""Release signature verification (stage RC). Stdlib only, no Home Assistant.

Spec (section 4 "Ort, Pflege und Abruf"): registry releases are signed by the maintainer; the software
checks the signature with the built-in public key before any update. **Without a valid signature
nothing is adopted.**

Algorithm: Ed25519, a detached signature over the exact release file bytes, checked against a pinned list of public keys
(a key that signs, and a replacement key for rotation; either one may sign a release). The real verifier is in the HA layer
(``ha/release_verifier.py``, the ``cryptography`` package): Home Assistant 2026.10.4 requires ``cryptography==50.0.1``
(confirmed in ``.venv/Lib/site-packages/homeassistant-2026.10.4.dist-info/METADATA``; the live instance runs an older HA,
which is not confirmed here), so the integration adds no requirement. This core package stays dependency-free: the HA layer
injects the real ``ReleaseVerifier``; the default is the dummy that answers NOT_IMPLEMENTED, which ``may_adopt`` treats as
"do not adopt".

``PINNED_PUBLIC_KEYS`` is empty: the maintainer key and the offline replacement key are an owner decision (spec: the private
keys stay outside the repository and CI). With no pinned key adoption of a fetched registry is off, and the UI says so.

The private key never appears in the repository, in tests (a test generates its own pair) or in logs.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from ..status import Result, ResultStatus
from ..texts import note
from .loader import RegistryData, load_registry_document
from .schema import validate_registry_document

__all__ = [
    "PINNED_PUBLIC_KEYS",
    "DummyReleaseVerifier",
    "ReleaseVerifier",
    "adopt_release",
    "check_release_signature",
    "fetch_adoption_enabled",
    "may_adopt",
    "verify_release",
]

#: The pinned maintainer public keys (raw 32-byte Ed25519 keys). BLOCKED (owner): empty until the owner creates the signing key
#: pair and the offline replacement key and pins the public halves here. Never put a private key here.
PINNED_PUBLIC_KEYS: tuple[bytes, ...] = ()


@runtime_checkable
class ReleaseVerifier(Protocol):
    """Verifies a detached signature over the release bytes."""

    def verify(self, data: bytes, signature: bytes, public_key: bytes) -> Result[bool]:
        """Return a valid ``True`` result only for a valid signature; ``False`` or any other status = reject."""
        ...


def verify_release(data: bytes, signature: bytes, public_key: bytes) -> Result[bool]:
    """The default verifier: always NOT_IMPLEMENTED, so nothing is adopted (the HA layer injects the real one)."""
    return Result.not_implemented("release_signature")


class DummyReleaseVerifier:
    """Default ``ReleaseVerifier`` until the HA layer injects the real one."""

    def verify(self, data: bytes, signature: bytes, public_key: bytes) -> Result[bool]:
        """Delegate to the dummy ``verify_release``."""
        return verify_release(data, signature, public_key)


def may_adopt(result: Result[bool]) -> bool:
    """Adopt a release only if the signature result is VALID and True. Everything else rejects."""
    return result.status is ResultStatus.VALID and result.value is True


def fetch_adoption_enabled(keys: Sequence[bytes] | None = None) -> bool:
    """Whether a fetched registry can be adopted at all: at least one public key is pinned."""
    return bool(PINNED_PUBLIC_KEYS if keys is None else keys)


def check_release_signature(
    data: bytes, signature: bytes | None, *, keys: Sequence[bytes], verifier: ReleaseVerifier
) -> Result[bool]:
    """The signature of a release against the pinned keys: valid when one key verifies it.

    No pinned key, no signature, a malformed signature or no matching key all reject (keyed reason, never an exception).
    """
    if not keys:
        return Result.unknown(note("registry.signature_no_key"))
    if not signature:
        return Result.unknown(note("registry.signature_missing"))
    last: Result[bool] | None = None
    for key in keys:
        last = verifier.verify(data, signature, key)
        if may_adopt(last):
            return Result.valid(True)
    return last if last is not None else Result.unknown(note("registry.signature_invalid"))


def adopt_release(
    data: bytes, signature: bytes | None, *, keys: Sequence[bytes], verifier: ReleaseVerifier
) -> Result[RegistryData]:
    """Fetched data to adopt: signature first, then the schema, then the model objects. Anything else rejects.

    Returns the loaded registry only for a valid signature and a valid document; this function stores nothing (no fetch and
    no store write exists yet, and fetch adoption stays off while ``PINNED_PUBLIC_KEYS`` is empty).
    """
    signed = check_release_signature(data, signature, keys=keys, verifier=verifier)
    if not may_adopt(signed):
        status = signed.status if signed.status is not ResultStatus.VALID else ResultStatus.UNKNOWN
        return Result(None, status, causes=signed.causes)
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return Result.unknown(note("registry.release_not_json"))
    if not isinstance(document, dict):
        return Result.unknown(note("registry.release_not_json"))
    problems = validate_registry_document(document)
    if problems:
        return Result.unknown(note("registry.release_schema_problems", count=len(problems)))
    return Result.valid(load_registry_document(document))

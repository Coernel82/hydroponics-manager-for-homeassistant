"""Register checker and release signature (stage RC): ``check_registry`` and ``verify_registry_release``.

``check_registry`` runs the checker on the register data that is loaded (the shipped offline register merged with the user's
changes) and, since stage B2, keeps the computed marks beside the source values (``core/check_marks.py``: one global record keyed
by source value id; the source values themselves are not changed). ``verify_registry_release`` answers whether a fetched release would be adopted; it stores
nothing: there is no fetch yet, and adoption is off until the owner pins the maintainer key (``PINNED_PUBLIC_KEYS``).
"""

import base64
import binascii

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...core.check_marks import record_check_marks
from ...core.model.crops import Crop, CropVariety, RegistryValue, Source, SourceValue
from ...core.registry.checker import Severity, check_registry_data
from ...core.registry.loader import RegistryData
from ...core.registry.signature import PINNED_PUBLIC_KEYS, adopt_release, fetch_adoption_enabled
from ...core.registry.versions import version_key
from ...core.status import ResultStatus
from ...core.texts import as_notes, note
from ..release_verifier import Ed25519ReleaseVerifier
from .common import ATTR_RELEASE, ATTR_SIGNATURE, _global, _service_error

CHECK_REGISTRY_SCHEMA = vol.Schema({})
VERIFY_REGISTRY_RELEASE_SCHEMA = vol.Schema({vol.Required(ATTR_RELEASE): cv.string, vol.Optional(ATTR_SIGNATURE): cv.string})


def _loaded_registry(hass: HomeAssistant) -> RegistryData:
    """The register data as loaded: the records of the global repository that came from the register (and user overrides)."""
    repo = _global(hass).repository

    def active(cls: type) -> tuple:
        return tuple(r for r in repo.list(cls) if isinstance(r, cls))

    crops = tuple(c for c in active(Crop) if c.from_registry)
    crop_ids = {c.id for c in crops}
    # natural order, so offline-10 sorts after offline-9
    versions = sorted({v.registry_version for v in active(RegistryValue) if v.registry_version}, key=version_key)
    return RegistryData(
        version=versions[-1] if versions else "",
        crops=crops,
        varieties=tuple(v for v in active(CropVariety) if v.from_registry),
        sources=active(Source),
        source_values=tuple(v for v in active(SourceValue) if v.crop_id in crop_ids),
        registry_values=tuple(v for v in active(RegistryValue) if v.crop_id in crop_ids),
    )


def _adoption_state() -> dict[str, object]:
    enabled = fetch_adoption_enabled()
    return {"enabled": enabled, "pinned_keys": len(PINNED_PUBLIC_KEYS), "reason": None if enabled else note("registry.fetch_adoption_disabled")}


async def _async_check_registry(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Check the loaded register beyond the schema: ranges, programmes, durations, source comparison, independence.

    Stage B2: the computed marks are kept beside the source values (``RegistryCheckMarks``, replacing those of the previous
    check); nothing else is written and no source value changes. The answer lists the findings by severity (error, warning, info) with a keyed note and a path into the
    document, the rules that could not run ("not checked") and the state of fetch adoption. A check is a report, never an
    approval of any value for control.
    """
    data = _loaded_registry(hass)
    result = await hass.async_add_executor_job(check_registry_data, data)
    report = result.value
    assert report is not None  # noqa: S101 - the checker always returns a report
    errors, warnings, infos = (report.count(s) for s in (Severity.ERROR, Severity.WARNING, Severity.INFO))
    global_data = _global(hass)
    stored = record_check_marks(global_data.repository, report, data.version, dt_util.utcnow())
    global_data.async_schedule_save()
    return {
        "version": data.version,
        "counts": {"error": errors, "warning": warnings, "info": infos},
        "issues": [i.as_dict() for i in report.issues],
        "not_checked": as_notes(report.not_checked),
        "confirmations": len(report.confirmations),
        "values_checked": len(report.findings),
        "fetch_adoption": _adoption_state(),
        "summary": note("registry.checker_ran", version=data.version or "-", errors=errors, warnings=warnings, infos=infos),
        "marks_stored": note("registry.check_marks_stored", count=len(stored.marks), version=data.version or "-"),
        "checked_at": stored.checked_at.isoformat() if stored.checked_at else None,
    }


async def _async_verify_registry_release(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Whether a release (JSON text) with a detached Ed25519 signature (base64) would be adopted. Stores nothing.

    Without a valid signature there is no adoption: a missing signature, no pinned key, a wrong key or a changed release
    each answer with a keyed reason.
    """
    text: str = call.data[ATTR_RELEASE]
    raw = call.data.get(ATTR_SIGNATURE)
    try:
        signature = base64.b64decode(raw, validate=True) if raw else None
    except (binascii.Error, ValueError) as error:
        raise _service_error("release_signature_encoding") from error
    result = await hass.async_add_executor_job(
        lambda: adopt_release(text.encode("utf-8"), signature, keys=PINNED_PUBLIC_KEYS, verifier=Ed25519ReleaseVerifier())
    )
    adoptable = result.status is ResultStatus.VALID
    return {
        "adoptable": adoptable,
        "version": result.value.version if adoptable and result.value is not None else None,
        "reasons": as_notes(result.causes),
        "fetch_adoption": _adoption_state(),
    }

"""Control approval (stage RC, spec data rule 10): request, grant, revoke, list, and the targets shown in the dialog.

An approval is only a RECORD of a local decision per circuit, light zone or (stage E2) electric heater, crop and phase with a
concrete target configuration. Nothing here switches anything and no Home Assistant service of another domain is called; light control
(a later stage) will require a granted approval. Approvals and their log are history: archived, never deleted.
"""

from datetime import datetime
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE
from ...core.approval import (
    default_registry_values,
    describe_targets,
    grant_approval,
    record_only_note,
    request_approval,
    revoke_approval,
)
from ...core.errors import NotFound
from ...core.model.circuit import Circuit
from ...core.model.crops import ApprovalTargetKind, ControlApproval, ControlApprovalEvent, Crop, OwnTarget, Quantity, RegistryValue
from ...core.model.lighting import LightZone
from .common import (
    _FLOAT,
    _NAME,
    ATTR_APPROVAL_ID,
    ATTR_CROP,
    ATTR_ENTRY_ID,
    ATTR_INCLUDE_ARCHIVED,
    ATTR_OWN_TARGETS,
    ATTR_PERSON,
    ATTR_PHASE,
    ATTR_QUANTITY,
    ATTR_REGISTRY_VALUES,
    ATTR_TARGET,
    ATTR_TARGET_KIND,
    ATTR_UNIT,
    _commit,
    _crop_names,
    _get_entry,
    _global,
    _resolve,
    _resolve_phase,
    resolve_heater,
)

ATTR_MINIMUM = "minimum"
ATTR_MAXIMUM = "maximum"

_KINDS = [k.value for k in ApprovalTargetKind]
_OWN_TARGET = vol.Schema(
    {
        vol.Required(ATTR_QUANTITY): vol.In([q.value for q in Quantity]),
        vol.Optional(ATTR_MINIMUM): _FLOAT,
        vol.Optional(ATTR_MAXIMUM): _FLOAT,
        vol.Required(ATTR_UNIT): cv.string,
    }
)
REQUEST_CONTROL_APPROVAL_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_TARGET_KIND): vol.In(_KINDS),
        vol.Required(ATTR_TARGET): _NAME,
        vol.Required(ATTR_CROP): _NAME,
        vol.Optional(ATTR_PHASE): cv.string,
        vol.Optional(ATTR_REGISTRY_VALUES): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional(ATTR_OWN_TARGETS): vol.All(cv.ensure_list, [_OWN_TARGET]),
        vol.Optional(ATTR_PERSON): cv.string,
    }
)
GRANT_CONTROL_APPROVAL_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_APPROVAL_ID): cv.string, vol.Optional(ATTR_PERSON): cv.string}
)
REVOKE_CONTROL_APPROVAL_SCHEMA = GRANT_CONTROL_APPROVAL_SCHEMA
LIST_CONTROL_APPROVALS_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_INCLUDE_ARCHIVED, default=True): cv.boolean}
)
CONTROL_APPROVAL_TARGETS_SCHEMA = vol.Schema(
    {vol.Required(ATTR_TARGET_KIND): vol.In(_KINDS), vol.Required(ATTR_CROP): _NAME, vol.Optional(ATTR_PHASE): cv.string}
)


async def _person(hass: HomeAssistant, call: ServiceCall) -> str:
    """Who decides: the Home Assistant user of the call; without one (a call from a script) the given ``person``."""
    user_id = call.context.user_id
    if user_id:
        user = await hass.auth.async_get_user(user_id)
        if user is not None and user.name:
            return str(user.name)
    return str(call.data.get(ATTR_PERSON) or "")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _crop_and_phase(hass: HomeAssistant, call: ServiceCall) -> tuple[Crop, str | None]:
    crop = _resolve(_global(hass).repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    reference = call.data.get(ATTR_PHASE)
    return crop, (_resolve_phase(crop.phases, reference) if reference else None)


def _target_name(hass: HomeAssistant, entry: Any, approval: ControlApproval) -> str | None:
    """The name of the approval's target; ``None`` when it is gone (the row still shows its id)."""
    if approval.target_kind is ApprovalTargetKind.HEATER:  # stage E2: a heat source of the greenhouse, keyed (not a record here)
        try:
            return resolve_heater(hass, entry, approval.target_id).name
        except HomeAssistantError:
            return None
    target_cls = Circuit if approval.target_kind is ApprovalTargetKind.CIRCUIT else LightZone
    try:
        return entry.runtime_data.repository.get(target_cls, approval.target_id).name
    except NotFound:
        return None


def _approval_row(hass: HomeAssistant, entry: Any, approval: ControlApproval) -> dict[str, Any]:
    glob = _global(hass).repository
    known = {v.id: v for v in glob.list(RegistryValue) if isinstance(v, RegistryValue)}
    target_name = _target_name(hass, entry, approval)
    crop = next((c for c in glob.list(Crop, include_archived=True) if c.id == approval.crop_id), None)
    return {
        "approval_id": approval.id, "state": approval.state, "granted": approval.is_granted, "archived": approval.archived,
        "target_kind": approval.target_kind.value, "target_id": approval.target_id, "target_name": target_name,
        "crop_id": approval.crop_id, "crop_name": crop.name if crop else None, "phase_id": approval.phase_id,
        "registry_version": approval.registry_version,
        "targets": describe_targets(glob, [known[i] for i in approval.registry_value_ids if i in known]),
        "own_targets": [
            {"quantity": t.quantity.value, "minimum": t.minimum, "maximum": t.maximum, "unit": t.unit} for t in approval.own_targets
        ],
        "requested_by": approval.requested_by, "requested_at": _iso(approval.requested_at),
        "approved_by": approval.approved_by, "approved_at": _iso(approval.approved_at),
        "revoked": approval.revoked, "revoked_at": _iso(approval.revoked_at), "revoked_by": approval.revoked_by,
    }  # fmt: skip


async def _async_control_approval_targets(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The registry values an approval of this kind would use for a crop (and phase), with sources, evidence and marks.

    Read only: for the approval dialog, so the person sees what is approved before asking. A value marked contradictory
    is listed with ``contradictory`` set and cannot be approved.
    """
    crop, phase = _crop_and_phase(hass, call)
    kind = ApprovalTargetKind(call.data[ATTR_TARGET_KIND])
    glob = _global(hass).repository
    values = default_registry_values(glob, kind, crop.id, phase)
    return {"crop_id": crop.id, "crop_name": crop.name, "phase_id": phase, "targets": describe_targets(glob, values), "note": record_only_note()}


async def _async_request_control_approval(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Ask for the approval of a target configuration (stored as pending; it counts only after ``grant_control_approval``).

    Without ``registry_values`` and ``own_targets`` the registry values of the crop and phase for this kind of target are used.
    A value marked contradictory cannot be approved. Logged with person and time; nothing is switched.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    kind = ApprovalTargetKind(call.data[ATTR_TARGET_KIND])
    if kind is ApprovalTargetKind.HEATER:  # stage E2: an electric heat source of the greenhouse (its key is the target id)
        target_id = resolve_heater(hass, entry, call.data[ATTR_TARGET]).key
    else:
        target_id = _resolve(repo, Circuit if kind is ApprovalTargetKind.CIRCUIT else LightZone, call.data[ATTR_TARGET]).id
    crop, phase = _crop_and_phase(hass, call)
    own = tuple(
        OwnTarget(quantity=Quantity(t[ATTR_QUANTITY]), minimum=t.get(ATTR_MINIMUM), maximum=t.get(ATTR_MAXIMUM), unit=t[ATTR_UNIT])
        for t in call.data.get(ATTR_OWN_TARGETS, [])
    )
    approval = request_approval(
        repo, _global(hass).repository, target_kind=kind, target_id=target_id, crop_id=crop.id, phase_id=phase,
        registry_value_ids=tuple(call.data.get(ATTR_REGISTRY_VALUES, [])), own_targets=own,
        requested_by=await _person(hass, call), now=dt_util.utcnow(),
    )  # fmt: skip
    _commit(hass, entry)
    return {**_approval_row(hass, entry, approval), "note": record_only_note()}


async def _async_grant_control_approval(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Grant a pending approval: the local decision of the person. A value that turned contradictory blocks it."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    approval = grant_approval(
        entry.runtime_data.repository, _global(hass).repository, call.data[ATTR_APPROVAL_ID],
        approved_by=await _person(hass, call), now=dt_util.utcnow(),
    )  # fmt: skip
    _commit(hass, entry)
    return {**_approval_row(hass, entry, approval), "note": record_only_note()}


async def _async_revoke_control_approval(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Revoke a pending or granted approval at any time. It is archived (kept as history), the log gets a line."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    approval = revoke_approval(
        entry.runtime_data.repository, call.data[ATTR_APPROVAL_ID], revoked_by=await _person(hass, call), now=dt_util.utcnow()
    )
    _commit(hass, entry)
    return {**_approval_row(hass, entry, approval), "note": record_only_note()}


async def _async_list_control_approvals(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The approvals of a greenhouse (granted, requested and, by default, revoked ones) with their target values, and the log.

    The log is append-only: one keyed line per request, grant and revoke with person and time, newest first.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    include = call.data.get(ATTR_INCLUDE_ARCHIVED, True)
    approvals = [a for a in repo.list(ControlApproval, include_archived=include) if isinstance(a, ControlApproval)]
    log = [e for e in repo.list(ControlApprovalEvent, include_archived=True) if isinstance(e, ControlApprovalEvent)]
    log.sort(key=lambda e: e.at.isoformat() if e.at else "")
    log.reverse()  # newest first; lines with equal times keep the newest-appended first
    return {
        "approvals": [_approval_row(hass, entry, a) for a in approvals],
        "log": [
            {"id": e.id, "approval_id": e.approval_id, "action": e.action, "at": _iso(e.at), "by": e.by, "key": e.key, "params": e.params,
             "registry_version": e.registry_version}
            for e in log
        ],
        "note": record_only_note(),
    }  # fmt: skip

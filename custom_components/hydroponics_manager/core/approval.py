"""Control approval (stage RC, spec data rule 10): an explicit, local decision per circuit or light zone, crop and phase.

An approval names a concrete target configuration: registry values (with the register version) or the user's own targets.
Values marked contradictory (stored mark, or found by the register checker) cannot be approved. The approval is only a
RECORD: it is a local decision, never a professional validation, and nothing in this module switches anything. A later
control stage will require a granted approval (``ControlApproval.is_granted``); a pending request does not count.

Life cycle: ``request`` stores a pending approval, ``grant`` makes it count, ``revoke`` ends it (the approval is then archived,
never deleted). Every step appends a keyed line to the approval log (``ControlApprovalEvent``, append-only history).
Pure Python: the callers (the HA services) pass the repositories and the person.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .errors import NotFound, ValidationFailed
from .model.common import ValidationMark
from .model.crops import (
    ApprovalTargetKind,
    ControlApproval,
    ControlApprovalEvent,
    OwnTarget,
    Quantity,
    RegistryValue,
    Source,
    SourceValue,
)
from .registry.checker import PHYSICAL_DOMAIN, check_source_values, contradictory_value_ids, domain_problems
from .registry.versions import version_key
from .repository import Repository
from .texts import Note, note

__all__ = [
    "CONTROL_QUANTITIES",
    "COVERAGE_APPROVED",
    "COVERAGE_PROPOSAL",
    "Coverage",
    "climate_coverage",
    "covers_crop_phase",
    "crop_coverage",
    "granted_approvals",
    "hypothetical_coverage",
    "register_coverage",
    "target_coverage",
    "default_registry_values",
    "contradictory_registry_values",
    "describe_targets",
    "grant_approval",
    "record_only_note",
    "request_approval",
    "revoke_approval",
]

#: The quantities a control of the target kind would be driven by (the default selection of registry values).
CONTROL_QUANTITIES: dict[ApprovalTargetKind, tuple[Quantity, ...]] = {
    ApprovalTargetKind.CIRCUIT: (Quantity.PH, Quantity.EC),
    ApprovalTargetKind.LIGHT_ZONE: (Quantity.PPFD, Quantity.DLI, Quantity.PHOTOPERIOD, Quantity.DARK_PERIOD),
    #: Stage E2: the heater control is driven by the frost limit and the air temperature band of the crops it heats.
    ApprovalTargetKind.HEATER: (Quantity.FROST_TOLERANCE_MIN, Quantity.AIR_TEMPERATURE_MIN_GROWTH, Quantity.AIR_TEMPERATURE_OPTIMUM),
}


def _applies(value: RegistryValue, crop_id: str, phase_id: str | None) -> bool:
    return value.crop_id == crop_id and not value.archived and (value.phase_id is None or value.phase_id == phase_id)


def default_registry_values(
    glob: Repository, target_kind: ApprovalTargetKind, crop_id: str, phase_id: str | None
) -> list[RegistryValue]:
    """The registry values of the crop (and phase) a control of this kind would use; whole-crop values apply to every phase."""
    wanted = CONTROL_QUANTITIES[target_kind]
    return [v for v in glob.list(RegistryValue) if isinstance(v, RegistryValue) and v.quantity in wanted and _applies(v, crop_id, phase_id)]


def contradictory_registry_values(glob: Repository, values: Iterable[RegistryValue]) -> dict[str, str]:
    """Registry value id -> the first contradictory source value behind it.

    Contradictory means: the source value carries the stored mark ``contradictory``, or the register checker finds it
    contradictory now (computed over all source values of the crop). Both count; a mark is never overruled by the check.
    """
    chosen = list(values)
    by_crop: dict[str, list[SourceValue]] = {}
    for sv in glob.list(SourceValue):
        if isinstance(sv, SourceValue):
            by_crop.setdefault(sv.crop_id, []).append(sv)
    sources = [s for s in glob.list(Source) if isinstance(s, Source)]
    computed: set[str] = set()
    for crop_id in {v.crop_id for v in chosen}:
        report = check_source_values(by_crop.get(crop_id, []), sources).value
        if report is not None:
            computed |= contradictory_value_ids(report)
    found: dict[str, str] = {}
    for rv in chosen:
        for sid in rv.source_value_ids:
            sv = next((x for x in by_crop.get(rv.crop_id, []) if x.id == sid), None)
            if (sv is not None and ValidationMark.CONTRADICTORY in sv.validation_marks) or sid in computed:
                found[rv.id] = sid
                break
    return found


def describe_targets(glob: Repository, values: Sequence[RegistryValue]) -> list[dict[str, Any]]:
    """The target values for the approval dialog: range, unit, register version, sources with evidence, marks, contradictory flag."""
    sources = {s.id: s for s in glob.list(Source) if isinstance(s, Source)}
    source_values = {v.id: v for v in glob.list(SourceValue) if isinstance(v, SourceValue)}
    blocked = contradictory_registry_values(glob, values)
    rows = []
    for rv in values:
        origins = []
        marks: set[str] = set()
        for sid in rv.source_value_ids:
            sv = source_values.get(sid)
            if sv is None:
                continue
            src = sources.get(sv.source_id or "")
            origins.append({
                "source_value_id": sv.id, "source": src.name if src else None, "url": src.url if src else "",
                "evidence_level": sv.evidence_level.value, "marks": sorted(m.value for m in sv.validation_marks),
            })  # fmt: skip
            marks |= {m.value for m in sv.validation_marks}
        rows.append({
            "id": rv.id, "quantity": rv.quantity.value, "minimum": rv.minimum, "maximum": rv.maximum, "unit": rv.unit,
            "phase_id": rv.phase_id, "registry_version": rv.registry_version, "rationale": rv.rationale,
            "sources": origins, "marks": sorted(marks),
            "contradictory": rv.id in blocked, "blocked_by": blocked.get(rv.id),
        })  # fmt: skip
    return rows


_LOG_KEYS = {
    "requested": "registry.approval_requested",
    "granted": "registry.approval_granted",
    "revoked": "registry.approval_revoked",
}


def _log(
    entry: Repository, approval: ControlApproval, action: str, by: str, at: datetime, extra: dict[str, str] | None = None
) -> ControlApprovalEvent:
    params = {"target_kind": approval.target_kind.value, "target_id": approval.target_id, "crop_id": approval.crop_id, **(extra or {})}
    key = _LOG_KEYS[action]
    event = ControlApprovalEvent(
        name=str(note(key, **params)), approval_id=approval.id, action=action, at=at, by=by, key=key, params=params,
        registry_version=approval.registry_version,
    )  # fmt: skip
    return entry.add(event)  # type: ignore[return-value]


def _check_own_targets(targets: Sequence[OwnTarget]) -> None:
    for target in targets:
        if target.minimum is None and target.maximum is None:
            raise ValidationFailed("approval_own_target_empty", quantity=target.quantity.value)
        if not target.unit:
            raise ValidationFailed("approval_own_target_unit", quantity=target.quantity.value)
        if target.quantity in PHYSICAL_DOMAIN and domain_problems(target.quantity, target.minimum, target.maximum, target.unit):
            raise ValidationFailed("approval_own_target_domain", quantity=target.quantity.value)


def request_approval(
    entry: Repository,
    glob: Repository,
    *,
    target_kind: ApprovalTargetKind,
    target_id: str,
    crop_id: str,
    phase_id: str | None,
    registry_value_ids: Sequence[str],
    own_targets: Sequence[OwnTarget],
    requested_by: str,
    now: datetime,
) -> ControlApproval:
    """Store a pending approval with a concrete target configuration and log the request.

    ``registry_value_ids`` empty and no own targets: the default registry values of the crop and phase for this kind of target
    (``default_registry_values``). Refused: no values at all (``approval_without_targets``), a registry value the crop does not
    have (``approval_value_unknown``), a contradictory value (``approval_value_contradictory``) and a second open approval
    for the same target, crop and phase (``approval_exists``). The register version recorded is the release(s) of the values.
    """
    if now.tzinfo is None:
        raise ValidationFailed("approval_time_needs_timezone")
    if not requested_by:
        raise ValidationFailed("approval_person_unknown")
    if crop_id == "":
        raise ValidationFailed("approval_crop_required")
    _check_own_targets(own_targets)
    ids = list(dict.fromkeys(registry_value_ids))
    if ids:
        known = {v.id: v for v in glob.list(RegistryValue) if isinstance(v, RegistryValue)}
        for value_id in ids:
            value = known.get(value_id)
            if value is None or not _applies(value, crop_id, phase_id):
                raise ValidationFailed("approval_value_unknown", value=value_id)
        values = [known[i] for i in ids]
    elif own_targets:
        values = []
    else:
        values = default_registry_values(glob, target_kind, crop_id, phase_id)
        ids = [v.id for v in values]
    if not ids and not own_targets:
        raise ValidationFailed("approval_without_targets")
    blocked = contradictory_registry_values(glob, values)
    if blocked:
        raise ValidationFailed("approval_value_contradictory", value=next(iter(blocked)))
    # A register value carries the release it was last changed in, so the values of one crop may name several releases: the
    # approval records all of them (sorted, joined), never a single invented one.
    versions = sorted({v.registry_version for v in values if v.registry_version}, key=version_key)  # natural order: offline-9 before offline-10
    for other in entry.list(ControlApproval):
        if (
            isinstance(other, ControlApproval) and not other.revoked
            and (other.target_kind, other.target_id, other.crop_id, other.phase_id) == (target_kind, target_id, crop_id, phase_id)
        ):
            raise ValidationFailed("approval_exists", approval=other.id)
    approval = ControlApproval(
        name=f"{target_kind.value}:{target_id}:{crop_id}", target_kind=target_kind, target_id=target_id, crop_id=crop_id,
        phase_id=phase_id, registry_value_ids=tuple(ids), registry_version=", ".join(versions) or None,
        own_targets=tuple(own_targets), requested_by=requested_by, requested_at=now,
    )  # fmt: skip
    approval.validate()
    stored: ControlApproval = entry.add(approval)  # type: ignore[assignment]
    _log(entry, stored, "requested", requested_by, now)
    return stored


def _get(entry: Repository, approval_id: str) -> ControlApproval:
    approval = entry.get(ControlApproval, approval_id)
    if not isinstance(approval, ControlApproval):
        raise NotFound("not_found", kind="ControlApproval", id=approval_id)
    return approval


def grant_approval(entry: Repository, glob: Repository, approval_id: str, *, approved_by: str, now: datetime) -> ControlApproval:
    """Grant a pending approval (the person decides, locally). The contradiction guard runs again at the grant."""
    if now.tzinfo is None:
        raise ValidationFailed("approval_time_needs_timezone")
    if not approved_by:
        raise ValidationFailed("approval_person_unknown")
    approval = _get(entry, approval_id)
    if approval.state != "requested" or approval.archived:
        raise ValidationFailed("approval_state", approval=approval_id, state=approval.state)
    known = {v.id: v for v in glob.list(RegistryValue) if isinstance(v, RegistryValue)}
    blocked = contradictory_registry_values(glob, [known[i] for i in approval.registry_value_ids if i in known])
    if blocked:
        raise ValidationFailed("approval_value_contradictory", value=next(iter(blocked)))
    granted: ControlApproval = entry.update(dataclasses.replace(approval, approved_by=approved_by, approved_at=now))  # type: ignore[assignment]
    _log(entry, granted, "granted", approved_by, now)
    return granted


def revoke_approval(entry: Repository, approval_id: str, *, revoked_by: str, now: datetime) -> ControlApproval:
    """Revoke a pending or granted approval. It is archived (kept as history), never deleted; the log gets a line."""
    if now.tzinfo is None:
        raise ValidationFailed("approval_time_needs_timezone")
    if not revoked_by:
        raise ValidationFailed("approval_person_unknown")
    approval = _get(entry, approval_id)
    if approval.revoked:
        raise ValidationFailed("approval_state", approval=approval_id, state=approval.state)
    revoked: ControlApproval = entry.update(  # type: ignore[assignment]
        dataclasses.replace(approval, revoked=True, revoked_at=now, revoked_by=revoked_by, archived=True)
    )
    _log(entry, revoked, "revoked", revoked_by, now)
    return revoked


def record_only_note():  # noqa: ANN201 - a keyed ``Note``
    """The sentence every answer of the approval services carries: an approval is a record, it switches nothing."""
    return note("registry.approval_record_only")


# ---- stage A1: approved or proposal (spec data rule 10: without an approval a value is only a labelled proposal) -------------

COVERAGE_APPROVED = "approved"
COVERAGE_PROPOSAL = "proposal"


@dataclass(frozen=True, slots=True)
class Coverage:
    """Whether a granted control approval covers a target value: ``approved`` or ``proposal``, with the keyed reason.

    ``approved`` only says that a local approval exists for the circuit or light zone, crop and phase; it stays a record and is
    never a professional validation. Everything else is a ``proposal``.
    """

    state: str
    note: Note

    @property
    def approved(self) -> bool:
        """True when the state is ``approved``."""
        return self.state == COVERAGE_APPROVED

    def as_dict(self) -> dict[str, Any]:
        """The wire form; the HA layer puts the key form of the note beside it (``note_key``)."""
        return {"state": self.state, "note": self.note}


def covers_crop_phase(approval_crop: str, approval_phase: str | None, crop_id: str, phase_id: str | None) -> bool:
    """The matching rule of every consumer (stage LC2): the approval names the crop, and its phase or no phase (= every phase).

    A crop whose phase is not known (``phase_id`` None) is covered only by an approval without a phase (like a register value
    without a phase, ``_applies``).
    """
    return approval_crop == crop_id and (approval_phase is None or approval_phase == phase_id)


def granted_approvals(entry: Repository) -> list[ControlApproval]:
    """The approvals of an entry that count (``ControlApproval.is_granted``: granted, not revoked, not archived)."""
    return [a for a in entry.list(ControlApproval) if isinstance(a, ControlApproval) and a.is_granted]


def _mine(approvals: Iterable[ControlApproval], target_kind: ApprovalTargetKind, target_id: str) -> list[ControlApproval]:
    return [a for a in approvals if a.is_granted and a.target_kind is target_kind and a.target_id == target_id]


def _not_matching(target_kind: ApprovalTargetKind, target_id: str, crop_id: str, phase_id: str | None) -> Note:
    if phase_id is None:
        return note("registry.coverage_phase_unknown", target_kind=target_kind.value, target=target_id, crop=crop_id)
    return note("registry.coverage_not_matching", target_kind=target_kind.value, target=target_id, crop=crop_id, phase=phase_id)


def crop_coverage(
    approvals: Iterable[ControlApproval], target_kind: ApprovalTargetKind, target_id: str | None, crop_id: str, phase_id: str | None
) -> Coverage:
    """Coverage of the target value of one crop (and phase) on a circuit or in a light zone (``target_id`` None = on none)."""
    if not target_id:
        return Coverage(COVERAGE_PROPOSAL, note("registry.coverage_no_target"))
    mine = _mine(approvals, target_kind, target_id)
    if not mine:
        return Coverage(COVERAGE_PROPOSAL, note("registry.coverage_no_approval", target_kind=target_kind.value, target=target_id))
    if any(covers_crop_phase(a.crop_id, a.phase_id, crop_id, phase_id) for a in mine):
        return Coverage(COVERAGE_APPROVED, note("registry.coverage_approved", target_kind=target_kind.value, target=target_id))
    return Coverage(COVERAGE_PROPOSAL, _not_matching(target_kind, target_id, crop_id, phase_id))


def target_coverage(
    approvals: Iterable[ControlApproval],
    target_kind: ApprovalTargetKind,
    target_id: str | None,
    crops: Iterable[tuple[str, str | None]],
) -> Coverage:
    """Coverage of a value of a whole circuit or light zone (a zone's DLI target, a circuit's recipe): every crop standing there
    now (crop id, phase key) must be covered. With no crop standing there nothing can be matched, so the value stays a proposal
    (the conservative reading of the light executor, ``light_control.approval_blocks``)."""
    if not target_id:
        return Coverage(COVERAGE_PROPOSAL, note("registry.coverage_no_target"))
    mine = _mine(approvals, target_kind, target_id)
    if not mine:
        return Coverage(COVERAGE_PROPOSAL, note("registry.coverage_no_approval", target_kind=target_kind.value, target=target_id))
    pairs = list(dict.fromkeys(crops))
    if not pairs:
        return Coverage(COVERAGE_PROPOSAL, note("registry.coverage_no_crop", target_kind=target_kind.value, target=target_id))
    for crop_id, phase_id in pairs:
        if not any(covers_crop_phase(a.crop_id, a.phase_id, crop_id, phase_id) for a in mine):
            return Coverage(COVERAGE_PROPOSAL, _not_matching(target_kind, target_id, crop_id, phase_id))
    return Coverage(COVERAGE_APPROVED, note("registry.coverage_approved_all", target_kind=target_kind.value, target=target_id))


def climate_coverage() -> Coverage:
    """Climate targets (air and root-zone temperature, VPD, season setpoints): an approval is per circuit, light zone or (stage E2)
    electric heater, never per climate value, so they are always a proposal. The heater control of stage E2 switches a heater on
    and off only; it does not make a climate target approved."""
    return Coverage(COVERAGE_PROPOSAL, note("registry.coverage_climate"))


def register_coverage() -> Coverage:
    """A register value in the library: an approval is made per circuit or light zone, crop and phase, so here it is a proposal."""
    return Coverage(COVERAGE_PROPOSAL, note("registry.coverage_register"))


def hypothetical_coverage() -> Coverage:
    """A value for crops that stand nowhere yet (a suggested tank grouping, a planned crop): a proposal."""
    return Coverage(COVERAGE_PROPOSAL, note("registry.coverage_hypothetical"))

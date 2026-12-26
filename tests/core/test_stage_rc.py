"""Stage RC: register checker findings, release signature pipeline, control approval (pure core).

The Ed25519 verifier itself needs ``cryptography`` (not in ``.venv-core``): its tests skip there and run with the HA venv:
``.venv\\Scripts\\python -B -m pytest tests/core/test_stage_rc.py -p no:cacheprovider -p no:homeassistant`` (or on Linux CI).
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime

import pytest

from custom_components.hydroponics_manager.core.approval import (
    contradictory_registry_values,
    describe_targets,
    grant_approval,
    request_approval,
    revoke_approval,
)
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.model.common import EvidenceLevel, ValidationMark
from custom_components.hydroponics_manager.core.model.crops import (
    ApprovalTargetKind,
    ControlApproval,
    ControlApprovalEvent,
    Crop,
    LightingMode,
    OwnTarget,
    ParameterGroup,
    Phase,
    PhaseArrangement,
    Quantity,
    RegistryValue,
    Source,
    SourceValue,
    TimeReference,
)
from custom_components.hydroponics_manager.core.registry.checker import (
    PLAUSIBLE_RANGES,
    RegistryChecker,
    Severity,
    check_registry_data,
)
from custom_components.hydroponics_manager.core.registry.loader import RegistryData, dump_registry, load_offline_registry
from custom_components.hydroponics_manager.core.registry.signature import (
    PINNED_PUBLIC_KEYS,
    DummyReleaseVerifier,
    adopt_release,
    check_release_signature,
    fetch_adoption_enabled,
)
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, HISTORY_KINDS, Repository
from custom_components.hydroponics_manager.core.status import ResultStatus

NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)
CROP = "crop:test"


def _sv(value_id: str, quantity: Quantity, lo: float | None, hi: float | None, unit: str, **extra) -> SourceValue:
    return SourceValue(id=value_id, name=value_id, crop_id=CROP, quantity=quantity, minimum=lo, maximum=hi, unit=unit, **extra)


# --- checker ---------------------------------------------------------------------------------------


def test_plausible_limits_ship_unset_and_the_report_says_not_checked():
    assert PLAUSIBLE_RANGES == {Quantity.PH: (None, None), Quantity.EC: (None, None)}
    report = RegistryChecker().check([_sv("a", Quantity.PH, 5.5, 6.5, "pH")]).value
    assert [n.key for n in report.not_checked] == ["registry.plausible_limits_not_set"]
    assert report.finding("a").notes == ()  # an inactive rule adds neither a note nor a mark


def test_plausible_limits_are_a_configurable_rule_set():
    checker = RegistryChecker(plausible_ranges={Quantity.PH: (1.0, 2.0), Quantity.EC: (None, None)})
    report = checker.check([_sv("a", Quantity.PH, 5.5, 6.5, "pH")]).value
    assert [n.key for n in report.finding("a").notes] == ["registry.outside_plausible_range"]
    assert [i.severity for i in report.issues] == [Severity.WARNING]
    assert [n.key for n in report.not_checked] == ["registry.plausible_limits_not_set"]  # EC is still unset


@pytest.mark.parametrize(
    ("quantity", "lo", "hi", "unit"),
    [
        (Quantity.PH, -0.5, 6.0, "pH"),
        (Quantity.PH, 5.0, 14.5, "pH"),
        (Quantity.EC, -1.0, 2.0, "mS/cm"),
        (Quantity.DLI, -2.0, 10.0, "mol/m2/d"),
        (Quantity.TOTAL_GROWTH_DAYS, 0.0, 90.0, "d"),
    ],
)
def test_values_outside_the_physical_domain_are_errors(quantity, lo, hi, unit):
    report = RegistryChecker().check([_sv("a", quantity, lo, hi, unit)]).value
    errors = [i for i in report.issues if i.severity is Severity.ERROR]
    assert len(errors) == 1
    assert errors[0].path == "source_values/a"
    assert errors[0].note.key in ("registry.value_outside_domain", "registry.duration_not_positive")


def test_ph_0_to_14_is_inside_the_domain():
    report = RegistryChecker().check([_sv("a", Quantity.PH, 0.0, 14.0, "pH")]).value
    assert report.count(Severity.ERROR) == 0


def test_issue_has_severity_keyed_note_and_path_and_serialises():
    report = RegistryChecker().check([_sv("a", Quantity.OTHER, 5, 2, "")]).value
    keys = {i.note.key for i in report.issues}
    assert keys == {"misc.range_min_greater_than_max", "misc.unit_unknown"}
    wire = report.issues[0].as_dict()
    assert wire["severity"] == "error" and wire["path"] == "source_values/a" and wire["note"]["key"] in keys
    json.dumps(wire)


def test_shared_origin_is_a_warning_and_distinct_origins_are_info():
    sources = {"src:o": Source(id="src:o", name="O"), "src:c": Source(id="src:c", name="C", origin_source_id="src:o"),
               "src:x": Source(id="src:x", name="X")}  # fmt: skip
    from custom_components.hydroponics_manager.core.registry.checker import ParameterGroupContext

    context = ParameterGroupContext(sources=sources)
    shared = RegistryChecker().check([_sv("a", Quantity.OTHER, 1, 2, "x", source_id="src:o"), _sv("b", Quantity.OTHER, 1, 2, "x", source_id="src:c")], context).value
    assert [(i.severity, i.note.key) for i in shared.issues] == [(Severity.WARNING, "registry.shared_origin")]
    distinct = RegistryChecker().check([_sv("a", Quantity.OTHER, 1, 2, "x", source_id="src:o"), _sv("b", Quantity.OTHER, 1, 2, "x", source_id="src:x")], context).value
    assert [(i.severity, i.note.key) for i in distinct.issues] == [(Severity.INFO, "registry.confirmed_independently")]


def test_origin_chain_cycle_does_not_hang():
    from custom_components.hydroponics_manager.core.registry.checker import ParameterGroupContext

    sources = {"src:a": Source(id="src:a", name="A", origin_source_id="src:b"), "src:b": Source(id="src:b", name="B", origin_source_id="src:a")}
    report = RegistryChecker().check(
        [_sv("a", Quantity.OTHER, 1, 2, "x", source_id="src:a"), _sv("b", Quantity.OTHER, 1, 2, "x", source_id="src:b")], ParameterGroupContext(sources=sources)
    ).value
    assert report.confirmations[0].independent_count == 1


def test_nutrient_recipes_with_a_group_are_not_marked_by_the_light_rule():
    group = ParameterGroup(group_id="recipe", context="recipe", lighting=None)
    report = RegistryChecker().check([_sv("n", Quantity.NUTRIENT_N, 100, 150, "mg/L", parameter_group=group)]).value
    assert report.finding("n").marks == frozenset()


def test_group_with_variable_lighting_is_not_conclusively_checkable():
    group = ParameterGroup(group_id="g", lighting=LightingMode.VARIABLE)
    values = [
        _sv("p", Quantity.PPFD, 100, 100, "umol/m2/s", parameter_group=group),
        _sv("h", Quantity.PHOTOPERIOD, 10, 10, "h", parameter_group=group),
        _sv("d", Quantity.DLI, 3, 4, "mol/m2/d", parameter_group=group),
    ]
    report = RegistryChecker().check(values).value
    assert all(f.marks == {ValidationMark.NOT_CONCLUSIVELY_CHECKABLE} for f in report.findings)


def _data(**kwargs) -> RegistryData:
    return RegistryData(version="t-1", **kwargs)


def test_phase_durations_exceeding_the_total_are_an_error():
    crop = Crop(id=CROP, name="c", scientific_name="c", total_growth_days=100, phases=(Phase(name="a", duration_days=60), Phase(name="b", duration_days=60)))
    report = check_registry_data(_data(crops=(crop,))).value
    assert [(i.severity, i.note.key, i.path) for i in report.issues] == [(Severity.ERROR, "registry.phase_durations_exceed_total", f"crops/{CROP}/phases")]


def test_phase_durations_within_the_total_pass():
    crop = Crop(id=CROP, name="c", scientific_name="c", total_growth_days=100, phases=(Phase(name="a", duration_days=40), Phase(name="b", duration_days=50)))
    assert check_registry_data(_data(crops=(crop,))).value.issues == ()


@pytest.mark.parametrize(
    "phases",
    [
        (Phase(name="a", duration_days=40), Phase(name="b", duration_days=None)),
        (Phase(name="a", duration_days=40), Phase(name="b", duration_days=70, arrangement=PhaseArrangement.PARALLEL)),
        (Phase(name="a", duration_days=40), Phase(name="b", duration_days=70, time_reference=TimeReference.TRANSPLANTING)),
    ],
)
def test_phase_sum_is_not_concluded_for_open_parallel_or_mixed_reference(phases):
    crop = Crop(id=CROP, name="c", scientific_name="c", total_growth_days=100, phases=phases)
    issues = check_registry_data(_data(crops=(crop,))).value.issues
    assert [(i.severity, i.note.key) for i in issues] == [(Severity.INFO, "registry.phase_sum_not_checkable")]


def test_registry_value_resting_on_a_contradictory_source_value_is_an_error():
    group = ParameterGroup(group_id="g", lighting=LightingMode.CONSTANT)
    values = (
        _sv("p", Quantity.PPFD, 20, 40, "umol/m2/s", parameter_group=group),
        _sv("h", Quantity.PHOTOPERIOD, 24, 24, "h", parameter_group=group),
        _sv("d", Quantity.DLI, 5, 15, "mol/m2/d", parameter_group=group),
    )
    rv = RegistryValue(id="rv:d", name="rv:d", crop_id=CROP, quantity=Quantity.DLI, minimum=5, maximum=15, unit="mol/m2/d", source_value_ids=("d",))
    report = check_registry_data(_data(source_values=values, registry_values=(rv,))).value
    assert any(i.path == "registry_values/rv:d" and i.severity is Severity.ERROR for i in report.issues)
    assert report.issues[0].severity is Severity.ERROR  # errors first


def test_the_shipped_offline_registry_has_no_checker_error():
    data = load_offline_registry()
    report = check_registry_data(data).value
    assert report.count(Severity.ERROR) == 0, [(i.path, str(i.note)) for i in report.issues if i.severity is Severity.ERROR]
    assert report.not_checked
    json.dumps([i.as_dict() for i in report.issues])
    assert dump_registry(data)  # the check changed nothing


# --- signature (the pipeline of the core, with a stand-in verifier) -------------------------------------


class _Accepting:
    """A stand-in verifier that accepts one fixed signature for one fixed key."""

    def __init__(self, key: bytes, signature: bytes) -> None:
        self.key, self.signature = key, signature

    def verify(self, data: bytes, signature: bytes, public_key: bytes):
        from custom_components.hydroponics_manager.core.status import Result
        from custom_components.hydroponics_manager.core.texts import note

        if public_key == self.key and signature == self.signature:
            return Result.valid(True)
        return Result.contradictory(note("registry.signature_invalid"))


def _release() -> bytes:
    document = {"schema_version": 1, "version": "t-1", "crops": [], "sources": [], "source_values": [], "registry_values": []}
    return json.dumps(document).encode()


def test_no_pinned_key_means_fetch_adoption_is_off():
    assert PINNED_PUBLIC_KEYS == ()
    assert fetch_adoption_enabled() is False
    result = adopt_release(_release(), b"s" * 64, keys=PINNED_PUBLIC_KEYS, verifier=_Accepting(b"k", b"s" * 64))
    assert result.status is ResultStatus.UNKNOWN
    assert [c.key for c in result.causes] == ["registry.signature_no_key"]  # type: ignore[attr-defined]


def test_no_signature_refuses_with_a_keyed_reason():
    for missing in (None, b""):
        result = adopt_release(_release(), missing, keys=(b"k",), verifier=_Accepting(b"k", b"s"))
        assert result.status is ResultStatus.UNKNOWN and result.value is None
        assert [c.key for c in result.causes] == ["registry.signature_missing"]  # type: ignore[attr-defined]


def test_default_verifier_adopts_nothing():
    result = adopt_release(_release(), b"s" * 64, keys=(b"k",), verifier=DummyReleaseVerifier())
    assert result.value is None


def test_valid_signature_then_schema_is_checked():
    good = adopt_release(_release(), b"s", keys=(b"k",), verifier=_Accepting(b"k", b"s"))
    assert good.status is ResultStatus.VALID and good.value.version == "t-1"
    bad_json = adopt_release(b"not json", b"s", keys=(b"k",), verifier=_Accepting(b"k", b"s"))
    assert [c.key for c in bad_json.causes] == ["registry.release_not_json"]  # type: ignore[attr-defined]
    bad_schema = adopt_release(b'{"schema_version": 1}', b"s", keys=(b"k",), verifier=_Accepting(b"k", b"s"))
    assert [c.key for c in bad_schema.causes] == ["registry.release_schema_problems"]  # type: ignore[attr-defined]


def test_second_pinned_key_may_sign():
    result = check_release_signature(b"d", b"s", keys=(b"old", b"new"), verifier=_Accepting(b"new", b"s"))
    assert result.status is ResultStatus.VALID


# --- the real Ed25519 verifier (needs cryptography) ----------------------------------------------------


def _pair():
    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    private = Ed25519PrivateKey.generate()  # generated here, never stored or committed
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return private, public


def test_ed25519_good_bad_missing_and_wrong_key():
    private, public = _pair()
    from custom_components.hydroponics_manager.ha.release_verifier import Ed25519ReleaseVerifier

    verifier = Ed25519ReleaseVerifier()
    data = _release()
    signature = private.sign(data)
    assert check_release_signature(data, signature, keys=(public,), verifier=verifier).status is ResultStatus.VALID
    # bad: the bytes changed after signing
    tampered = check_release_signature(data + b" ", signature, keys=(public,), verifier=verifier)
    assert tampered.status is ResultStatus.CONTRADICTORY and [c.key for c in tampered.causes] == ["registry.signature_invalid"]  # type: ignore[attr-defined]
    # missing
    assert [c.key for c in check_release_signature(data, None, keys=(public,), verifier=verifier).causes] == ["registry.signature_missing"]  # type: ignore[attr-defined]
    # wrong key
    _, other = _pair()
    wrong = check_release_signature(data, signature, keys=(other,), verifier=verifier)
    assert wrong.status is ResultStatus.CONTRADICTORY
    # malformed signature and malformed key
    assert [c.key for c in verifier.verify(data, b"short", public).causes] == ["registry.signature_malformed"]  # type: ignore[attr-defined]
    assert [c.key for c in verifier.verify(data, signature, b"short").causes] == ["registry.signature_key_malformed"]  # type: ignore[attr-defined]


def test_ed25519_adoption_end_to_end():
    private, public = _pair()
    from custom_components.hydroponics_manager.ha.release_verifier import Ed25519ReleaseVerifier

    data = _release()
    adopted = adopt_release(data, private.sign(data), keys=(public,), verifier=Ed25519ReleaseVerifier())
    assert adopted.status is ResultStatus.VALID and adopted.value.version == "t-1"
    refused = adopt_release(data, private.sign(data + b"x"), keys=(public,), verifier=Ed25519ReleaseVerifier())
    assert refused.value is None


# --- control approval -----------------------------------------------------------------------------------


def _world(*, contradictory_mark: bool = False, computed_contradiction: bool = False):
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    glob.add(Source(id="src:a", name="Source A", url="https://example.invalid/a"))
    marks = frozenset({ValidationMark.CONTRADICTORY}) if contradictory_mark else frozenset()
    glob.add(_sv("sv:ph", Quantity.PH, 5.5, 6.0, "pH", source_id="src:a", evidence_level=EvidenceLevel.UNIVERSITY_EXTENSION, validation_marks=marks))
    glob.add(_sv("sv:ec", Quantity.EC, 1.2, 1.8, "mS/cm", source_id="src:a"))
    if computed_contradiction:
        group = ParameterGroup(group_id="g", lighting=LightingMode.CONSTANT)
        glob.add(_sv("sv:ppfd", Quantity.PPFD, 20, 40, "umol/m2/s", source_id="src:a", parameter_group=group))
        glob.add(_sv("sv:h", Quantity.PHOTOPERIOD, 24, 24, "h", source_id="src:a", parameter_group=group))
        glob.add(_sv("sv:dli", Quantity.DLI, 5, 15, "mol/m2/d", source_id="src:a", parameter_group=group))
        for vid, q, lo, hi, unit in (("rv:ppfd", Quantity.PPFD, 20, 40, "umol/m2/s"), ("rv:dli", Quantity.DLI, 5, 15, "mol/m2/d")):
            glob.add(RegistryValue(id=vid, name=vid, crop_id=CROP, quantity=q, minimum=lo, maximum=hi, unit=unit, registry_version="r-1", source_value_ids=("sv:dli",)))
    glob.add(RegistryValue(id="rv:ph", name="rv:ph", crop_id=CROP, quantity=Quantity.PH, minimum=5.5, maximum=6.0, unit="pH", registry_version="r-1", source_value_ids=("sv:ph",)))
    glob.add(RegistryValue(id="rv:ec", name="rv:ec", crop_id=CROP, quantity=Quantity.EC, minimum=1.2, maximum=1.8, unit="mS/cm", registry_version="r-1", source_value_ids=("sv:ec",)))
    return entry, glob


def _request(entry, glob, **over):
    args = dict(target_kind=ApprovalTargetKind.CIRCUIT, target_id="circuit:1", crop_id=CROP, phase_id=None, registry_value_ids=(),
                own_targets=(), requested_by="Anna", now=NOW)  # fmt: skip
    args.update(over)
    return request_approval(entry, glob, **args)


def test_request_without_ids_takes_the_default_registry_values_with_the_register_version():
    entry, glob = _world()
    approval = _request(entry, glob)
    assert set(approval.registry_value_ids) == {"rv:ph", "rv:ec"} and approval.registry_version == "r-1"
    assert approval.state == "requested" and not approval.is_granted  # a request alone is no approval


def test_grant_makes_it_count_and_revoke_ends_it_and_archives_it():
    entry, glob = _world()
    approval = _request(entry, glob)
    granted = grant_approval(entry, glob, approval.id, approved_by="Anna", now=NOW)
    assert granted.is_granted and granted.approved_by == "Anna" and granted.approved_at == NOW
    revoked = revoke_approval(entry, approval.id, revoked_by="Ben", now=NOW)
    assert revoked.revoked and revoked.archived and not revoked.is_granted and revoked.revoked_by == "Ben"
    assert entry.get(ControlApproval, approval.id).archived  # kept, never deleted
    with pytest.raises(ValidationFailed) as err:
        entry.delete(ControlApproval, approval.id)
    assert err.value.translation_key == "history_record_use_archive"


def test_stored_contradictory_mark_blocks_the_request():
    entry, glob = _world(contradictory_mark=True)
    with pytest.raises(ValidationFailed) as err:
        _request(entry, glob)
    assert err.value.translation_key == "approval_value_contradictory" and err.value.placeholders["value"] == "rv:ph"
    assert entry.list(ControlApproval) == [] and entry.list(ControlApprovalEvent) == []  # nothing was logged or stored


def test_checker_found_contradiction_blocks_the_request():
    entry, glob = _world(computed_contradiction=True)
    assert set(contradictory_registry_values(glob, [glob.get(RegistryValue, "rv:dli")])) == {"rv:dli"}
    with pytest.raises(ValidationFailed) as err:
        _request(entry, glob, target_kind=ApprovalTargetKind.LIGHT_ZONE, target_id="zone:1")
    assert err.value.translation_key == "approval_value_contradictory"


def test_contradiction_appearing_after_the_request_blocks_the_grant():
    entry, glob = _world()
    approval = _request(entry, glob)
    glob.update(dataclasses.replace(glob.get(SourceValue, "sv:ph"), validation_marks=frozenset({ValidationMark.CONTRADICTORY})))
    with pytest.raises(ValidationFailed) as err:
        grant_approval(entry, glob, approval.id, approved_by="Anna", now=NOW)
    assert err.value.translation_key == "approval_value_contradictory"
    assert not entry.get(ControlApproval, approval.id).is_granted


def test_own_targets_are_allowed_and_checked():
    entry, glob = _world()
    own = (OwnTarget(quantity=Quantity.PH, minimum=5.8, maximum=6.2, unit="pH"),)
    approval = _request(entry, glob, own_targets=own)
    assert approval.registry_value_ids == () and approval.registry_version is None and approval.own_targets == own
    for bad, key in (
        (OwnTarget(quantity=Quantity.PH, minimum=5.0, maximum=15.0, unit="pH"), "approval_own_target_domain"),
        (OwnTarget(quantity=Quantity.PH, minimum=6.0, maximum=5.0, unit="pH"), "range_min_greater_than_max"),
        (OwnTarget(quantity=Quantity.PH, minimum=5.0, maximum=6.0, unit=""), "approval_own_target_unit"),
        (OwnTarget(quantity=Quantity.PH, unit="pH"), "approval_own_target_empty"),
    ):
        with pytest.raises(ValidationFailed) as err:
            _request(entry, glob, target_id="circuit:2", own_targets=(bad,))
        assert err.value.translation_key == key


def test_refusals_unknown_value_nothing_to_approve_and_duplicates():
    entry, glob = _world()
    with pytest.raises(ValidationFailed) as err:
        _request(entry, glob, registry_value_ids=("rv:nope",))
    assert err.value.translation_key == "approval_value_unknown"
    with pytest.raises(ValidationFailed) as err:
        _request(entry, glob, crop_id="crop:other")
    assert err.value.translation_key == "approval_without_targets"
    with pytest.raises(ValidationFailed) as err:
        _request(entry, glob, requested_by="")
    assert err.value.translation_key == "approval_person_unknown"
    first = _request(entry, glob)
    with pytest.raises(ValidationFailed) as err:
        _request(entry, glob)
    assert err.value.translation_key == "approval_exists"
    revoke_approval(entry, first.id, revoked_by="Anna", now=NOW)
    _request(entry, glob)  # after a revoke a new approval may be requested


def test_state_transitions_are_guarded():
    entry, glob = _world()
    approval = _request(entry, glob)
    grant_approval(entry, glob, approval.id, approved_by="Anna", now=NOW)
    with pytest.raises(ValidationFailed) as err:
        grant_approval(entry, glob, approval.id, approved_by="Anna", now=NOW)
    assert err.value.translation_key == "approval_state"
    revoke_approval(entry, approval.id, revoked_by="Anna", now=NOW)
    with pytest.raises(ValidationFailed) as err:
        revoke_approval(entry, approval.id, revoked_by="Anna", now=NOW)
    assert err.value.translation_key == "approval_state"
    with pytest.raises(ValidationFailed):
        request_approval(entry, glob, target_kind=ApprovalTargetKind.CIRCUIT, target_id="c", crop_id=CROP, phase_id=None, registry_value_ids=(), own_targets=(),
                         requested_by="A", now=datetime(2026, 1, 1))  # naive time  # fmt: skip


def test_the_log_is_append_only_and_keyed():
    entry, glob = _world()
    approval = _request(entry, glob)
    grant_approval(entry, glob, approval.id, approved_by="Anna", now=NOW)
    revoke_approval(entry, approval.id, revoked_by="Ben", now=NOW)
    log = sorted(entry.list(ControlApprovalEvent, include_archived=True), key=lambda e: e.action)
    assert [e.action for e in log] == ["granted", "requested", "revoked"]
    assert {e.key for e in log} == {"registry.approval_granted", "registry.approval_requested", "registry.approval_revoked"}
    assert all(e.at == NOW and e.params["crop_id"] == CROP and e.registry_version == "r-1" for e in log)
    assert [e.by for e in log] == ["Anna", "Anna", "Ben"]
    assert ControlApprovalEvent.__name__ in HISTORY_KINDS
    for event in log:
        with pytest.raises(ValidationFailed) as err:
            entry.delete(ControlApprovalEvent, event.id)  # the log cannot be deleted
        assert err.value.translation_key == "history_record_use_archive"
    # a failed request writes no log line
    count = len(entry.list(ControlApprovalEvent, include_archived=True))
    with pytest.raises(ValidationFailed):
        _request(entry, glob, registry_value_ids=("rv:nope",))
    assert len(entry.list(ControlApprovalEvent, include_archived=True)) == count


def test_approval_records_survive_a_round_trip_and_an_older_reader():
    entry, glob = _world()
    approval = _request(entry, glob)
    grant_approval(entry, glob, approval.id, approved_by="Anna", now=NOW)
    document = json.loads(json.dumps(entry.to_document()))
    again = Repository.from_document(document, ENTRY_KINDS)
    assert again.to_document() == entry.to_document()
    assert again.get(ControlApproval, approval.id).is_granted
    old_kinds = tuple(k for k in ENTRY_KINDS if k is not ControlApprovalEvent)
    older = Repository.from_document(json.loads(json.dumps(document)), old_kinds)
    back = Repository.from_document(json.loads(json.dumps(older.to_document())), ENTRY_KINDS)
    assert back.to_document()["records"] == entry.to_document()["records"]


def test_describe_targets_shows_range_sources_evidence_and_marks():
    entry, glob = _world(contradictory_mark=True)
    rows = {r["id"]: r for r in describe_targets(glob, [glob.get(RegistryValue, "rv:ph"), glob.get(RegistryValue, "rv:ec")])}
    assert rows["rv:ph"]["contradictory"] is True and rows["rv:ph"]["blocked_by"] == "sv:ph"
    assert rows["rv:ec"]["contradictory"] is False
    ph = rows["rv:ph"]
    assert (ph["minimum"], ph["maximum"], ph["unit"], ph["registry_version"]) == (5.5, 6.0, "pH", "r-1")
    assert ph["sources"][0]["source"] == "Source A" and ph["sources"][0]["evidence_level"] == "university_extension"
    json.dumps(rows)
    del entry


def test_a_pending_request_does_not_count_until_it_is_granted():
    entry, glob = _world()
    own = (OwnTarget(quantity=Quantity.DLI, minimum=10, maximum=14, unit="mol/m2/d"),)
    approval = _request(entry, glob, target_kind=ApprovalTargetKind.LIGHT_ZONE, target_id="zone:1", own_targets=own)
    assert not approval.is_granted
    assert grant_approval(entry, glob, approval.id, approved_by="Anna", now=NOW).is_granted


def test_values_of_several_register_releases_record_all_versions():
    entry, glob = _world()
    glob.update(dataclasses.replace(glob.get(RegistryValue, "rv:ec"), registry_version="r-0"))
    approval = _request(entry, glob)
    assert approval.registry_version == "r-0, r-1"

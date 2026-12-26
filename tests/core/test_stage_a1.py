"""Stage A1: proposal labels (approved or proposal by the crop and phase rule), the dimming profile setter's model checks,
grow light types archived while lights use them."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.approval import (
    climate_coverage,
    covers_crop_phase,
    crop_coverage,
    hypothetical_coverage,
    register_coverage,
    target_coverage,
)
from custom_components.hydroponics_manager.core.archive import ARCHIVE_KINDS, GLOBAL_ARCHIVE_KINDS, archive_record
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.light_control import ApprovalGrant, ZonePlanting, approval_blocks
from custom_components.hydroponics_manager.core.model.circuit import Circuit
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import ApprovalTargetKind, ControlApproval, OwnTarget, Quantity
from custom_components.hydroponics_manager.core.model.lighting import (
    AssignmentKind,
    DimmingKind,
    DimmingProfile,
    DimPoint,
    GrowLight,
    GrowLightType,
    LightZone,
)
from custom_components.hydroponics_manager.core.model.planting import (
    EventOrigin,
    Occupancy,
    Planting,
    PlantingEvent,
    PlantingEventKind,
    PlantingStatus,
)
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository

NOW = datetime(2026, 6, 1, tzinfo=UTC)
CIRCUIT = ApprovalTargetKind.CIRCUIT
ZONE = ApprovalTargetKind.LIGHT_ZONE


def _approval(kind, target, crop, phase=None, *, granted=True, revoked=False):
    return ControlApproval(
        target_kind=kind, target_id=target, crop_id=crop, phase_id=phase,
        own_targets=(OwnTarget(quantity=Quantity.OTHER, minimum=1.0, maximum=2.0),),
        approved_by="test" if granted else "", approved_at=NOW if granted else None, revoked=revoked,
    )  # fmt: skip


# ---- the rule ---------------------------------------------------------------------------------------------------------


def test_covers_crop_phase_is_the_rule_of_the_light_executor():
    assert covers_crop_phase("lettuce", None, "lettuce", "seedling")  # no phase = every phase
    assert covers_crop_phase("lettuce", None, "lettuce", None)
    assert covers_crop_phase("lettuce", "seedling", "lettuce", "seedling")
    assert not covers_crop_phase("lettuce", "seedling", "lettuce", "harvest")
    assert not covers_crop_phase("lettuce", "seedling", "lettuce", None)  # an unknown phase needs a phase-less approval
    assert not covers_crop_phase("basil", None, "lettuce", None)
    # the executor gives the same answer for the same inputs
    assert approval_blocks("z", (ZonePlanting("p", "lettuce", None),), (ApprovalGrant("z", "lettuce", "seedling"),))
    assert not approval_blocks("z", (ZonePlanting("p", "lettuce", None),), (ApprovalGrant("z", "lettuce", None),))


def test_crop_coverage_states_and_notes():
    approvals = [_approval(CIRCUIT, "c1", "lettuce", "seedling"), _approval(CIRCUIT, "c2", "basil", granted=False)]
    assert crop_coverage(approvals, CIRCUIT, "c1", "lettuce", "seedling").state == "approved"
    assert crop_coverage(approvals, CIRCUIT, "c1", "lettuce", "harvest").note.key == "registry.coverage_not_matching"
    assert crop_coverage(approvals, CIRCUIT, "c1", "lettuce", None).note.key == "registry.coverage_phase_unknown"
    pending = crop_coverage(approvals, CIRCUIT, "c2", "basil", None)  # a request alone does not count
    assert pending.state == "proposal" and pending.note.key == "registry.coverage_no_approval"
    assert crop_coverage(approvals, ZONE, "c1", "lettuce", "seedling").state == "proposal"  # another target kind
    assert crop_coverage(approvals, CIRCUIT, None, "lettuce", "seedling").note.key == "registry.coverage_no_target"
    revoked = [_approval(CIRCUIT, "c1", "lettuce", revoked=True)]
    assert crop_coverage(revoked, CIRCUIT, "c1", "lettuce", None).state == "proposal"


def test_target_coverage_needs_every_crop_and_a_crop_at_all():
    approvals = [_approval(ZONE, "z", "lettuce"), _approval(ZONE, "z", "basil", "harvest")]
    assert target_coverage(approvals, ZONE, "z", [("lettuce", "a"), ("basil", "harvest")]).state == "approved"
    partly = target_coverage(approvals, ZONE, "z", [("lettuce", "a"), ("basil", "seedling")])
    assert partly.state == "proposal" and partly.note.params["crop"] == "basil"
    assert target_coverage(approvals, ZONE, "z", []).note.key == "registry.coverage_no_crop"
    assert target_coverage([], ZONE, "z", [("lettuce", "a")]).note.key == "registry.coverage_no_approval"
    assert target_coverage(approvals, ZONE, None, [("lettuce", "a")]).state == "proposal"
    for fixed in (climate_coverage(), register_coverage(), hypothetical_coverage()):
        assert fixed.state == "proposal" and fixed.as_dict()["note"].key.startswith("registry.coverage_")


# ---- module D and E: the world of the entry ---------------------------------------------------------------------------


def _greenhouse():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    circuit = entry.add(Circuit(name="C"))
    zone = entry.add(LightZone(name="Z"))
    spot = entry.add(Spot(name="S", circuit_id=circuit.id, light_zone_id=zone.id))
    slot = entry.add(Slot(spot_id=spot.id))
    context = ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob)
    return entry, glob, circuit, zone, slot, context


def _plant(entry, slot, crop, phase=None):
    planting = entry.add(Planting(name=crop, crop_id=crop, status=PlantingStatus.ACTIVE))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - timedelta(days=5)))
    if phase:
        entry.add(PlantingEvent(
            planting_id=planting.id, kind=PlantingEventKind.PHASE_CHANGE, time=NOW - timedelta(days=1),
            origin=EventOrigin.ACTUAL, phase_id=phase,
        ))  # fmt: skip
    return planting


def test_circuit_coverage_follows_the_crops_standing_on_the_circuit():
    entry, _glob, circuit, _zone, slot, context = _greenhouse()
    module = ALL_MODULES["D"](context)
    assert module.circuit_coverage(circuit.id, NOW).note.key == "registry.coverage_no_approval"
    entry.add(_approval(CIRCUIT, circuit.id, "lettuce", "harvest"))
    assert module.circuit_coverage(circuit.id, NOW).note.key == "registry.coverage_no_crop"
    _plant(entry, slot, "lettuce", "seedling")
    wrong = module.circuit_coverage(circuit.id, NOW)
    assert wrong.state == "proposal" and wrong.note.params["phase"] == "seedling"
    entry.add(_approval(CIRCUIT, circuit.id, "lettuce", "seedling"))
    assert module.circuit_coverage(circuit.id, NOW).state == "approved"
    assert module.crop_coverage(circuit.id, "lettuce", "harvest").state == "approved"
    assert module.crop_coverage(circuit.id, "basil", None).state == "proposal"
    assert module.circuit_coverage(None, NOW).state == "proposal"


def test_zone_coverage_matches_the_executor_world():
    entry, _glob, _circuit, zone, slot, context = _greenhouse()
    module = ALL_MODULES["E"](context)
    _plant(entry, slot, "basil", "harvest")
    entry.add(_approval(ZONE, zone.id, "basil", "seedling"))
    assert module.zone_coverage(zone.id, NOW).state == "proposal"
    entry.add(_approval(ZONE, zone.id, "basil"))
    assert module.zone_coverage(zone.id, NOW).state == "approved"
    assert module.zone_coverage(zone.id, NOW - timedelta(days=30)).note.key == "registry.coverage_no_crop"  # before it was planted


# ---- dimming profile -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("profile", "code"),
    [
        (DimmingProfile(kind=DimmingKind.SUNRISE_SIMULATION), "dimming_ramp_missing"),
        (DimmingProfile(kind=DimmingKind.SUNRISE_SIMULATION, ramp_minutes=0), "dimming_ramp_invalid"),
        (DimmingProfile(kind=DimmingKind.SUNRISE_SIMULATION, ramp_minutes=-5), "dimming_ramp_invalid"),
        (DimmingProfile(kind=DimmingKind.CUSTOM), "dimming_points_missing"),
        (DimmingProfile(kind=DimmingKind.CUSTOM, points=(DimPoint(minute=0, level_percent=120.0),)), "dimming_point_invalid"),
        (DimmingProfile(kind=DimmingKind.CUSTOM, points=(DimPoint(minute=-1, level_percent=20.0),)), "dimming_point_invalid"),
        (
            DimmingProfile(kind=DimmingKind.CUSTOM, points=(DimPoint(minute=30, level_percent=20.0), DimPoint(minute=10, level_percent=50.0))),
            "dimming_points_unsorted",
        ),
        (
            DimmingProfile(kind=DimmingKind.CUSTOM, points=(DimPoint(minute=10, level_percent=20.0), DimPoint(minute=10, level_percent=50.0))),
            "dimming_points_unsorted",
        ),
    ],
)
def test_a_zone_refuses_an_inconsistent_dimming_profile(profile, code):
    entry = Repository(ENTRY_KINDS)
    with pytest.raises(ValidationFailed) as error:
        entry.add(LightZone(name="Z", dimming_profile=profile))
    assert error.value.translation_key == code
    assert not entry.list(LightZone)


def test_a_valid_dimming_profile_is_stored_and_read_back():
    entry = Repository(ENTRY_KINDS)
    sunrise = entry.add(LightZone(name="A", dimming_profile=DimmingProfile(kind=DimmingKind.SUNRISE_SIMULATION, ramp_minutes=30.0)))
    points = (DimPoint(minute=0, level_percent=20.0), DimPoint(minute=45, level_percent=100.0))
    custom = entry.add(LightZone(name="B", dimming_profile=DimmingProfile(kind=DimmingKind.CUSTOM, points=points)))
    again = Repository.from_document(json.loads(json.dumps(entry.to_document())), ENTRY_KINDS)
    assert again.get(LightZone, sunrise.id).dimming_profile.ramp_minutes == 30.0
    read = again.get(LightZone, custom.id).dimming_profile
    assert read.kind is DimmingKind.CUSTOM and [(p.minute, p.level_percent) for p in read.points] == [(0, 20.0), (45, 100.0)]


# ---- grow light types: rename and archive ----------------------------------------------------------------------------


def test_grow_light_type_is_an_archivable_global_kind():
    assert ARCHIVE_KINDS["grow_light_type"] is GrowLightType
    assert "grow_light_type" in GLOBAL_ARCHIVE_KINDS


def test_a_type_used_by_a_light_is_archived_and_the_light_still_reads_it():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    light_type = glob.add(GrowLightType(name="Panel 200", ppf_umol_s=500.0, beam_angle_deg=120.0, power_w=200.0))
    zone = entry.add(LightZone(name="Z"))
    spot = entry.add(Spot(name="S", light_zone_id=zone.id))
    slot = entry.add(Slot(spot_id=spot.id, x=0.0, y=0.0, z=0.0))
    light = entry.add(GrowLight(
        name="L", entity_id="light.l", assignment_kind=AssignmentKind.LIGHT_ZONE, assignment_id=zone.id,
        grow_light_type_id=light_type.id, mount_height_m=1.0, x_m=0.0, y_m=0.0, tilt_deg=0.0,
    ))  # fmt: skip
    module = ALL_MODULES["E"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    before = module.estimate_slot_ppfd(light.id, slot.id).value
    assert before is not None and before > 0
    archived = archive_record("grow_light_type", light_type.id, glob, [entry], NOW)
    assert [r.id for r in archived] == [light_type.id]
    assert glob.get(GrowLightType, light_type.id).archived  # archived, never deleted
    assert not glob.list(GrowLightType)  # it leaves the pick lists
    assert entry.get(GrowLight, light.id).grow_light_type_id == light_type.id  # the light keeps it
    assert module.estimate_slot_ppfd(light.id, slot.id).value == pytest.approx(before)  # and still reads its values

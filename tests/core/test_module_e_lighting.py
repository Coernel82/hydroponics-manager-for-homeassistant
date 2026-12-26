"""Module E (lighting): zone conflicts and slot PPFD on a real repository."""

import math
from datetime import UTC, datetime

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import Crop
from custom_components.hydroponics_manager.core.model.lighting import (
    AssignmentKind,
    ControlPlan,
    ControlTargetKind,
    GrowLight,
    GrowLightType,
    LightZone,
    PlanKind,
    TimeWindow,
)
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import ResultStatus

T0 = datetime(2026, 5, 1, tzinfo=UTC)


@pytest.fixture
def world():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    zone = entry.add(LightZone(name="Z1"))
    spot = entry.add(Spot(name="S1", light_zone_id=zone.id))
    slot = entry.add(Slot(spot_id=spot.id, x=1.0, y=1.0, z=1.0))
    module = ALL_MODULES["E"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, entry, glob, zone, slot


def _plant(entry, glob, slot, dark):
    crop = glob.add(Crop(name=f"c{dark}", scientific_name="x", dark_phase_hours=dark))
    planting = entry.add(Planting(crop_id=crop.id))
    entry.add(Occupancy(slot_id=slot.id, planting_id=planting.id, start=T0))
    return crop


def test_no_values_is_unknown(world):
    module, _, _, zone, _ = world
    assert module.check_zone_conflicts(zone.id).status is ResultStatus.UNKNOWN
    assert module.check_zone_conflicts("nope").status is ResultStatus.UNKNOWN


def test_same_dark_phase_has_no_conflict(world):
    module, entry, glob, zone, slot = world
    _plant(entry, glob, slot, 8.0)
    result = module.check_zone_conflicts(zone.id)
    assert result.status is ResultStatus.VALID
    assert result.value == ()


def test_different_dark_phases_conflict(world):
    module, entry, glob, zone, slot = world
    a = _plant(entry, glob, slot, 8.0)
    slot2 = entry.add(Slot(spot_id=slot.spot_id, x=2.0, y=1.0, z=1.0))
    b = _plant(entry, glob, slot2, 10.0)
    result = module.check_zone_conflicts(zone.id)
    assert result.status is ResultStatus.VALID
    assert len(result.value) == 1
    assert set(result.value[0].crop_ids) == {a.id, b.id}


def test_zone_value_counts_and_missing_crop_value_is_estimated(world):
    module, entry, glob, zone, slot = world
    zone.dark_phase_hours = 6.0
    entry.update(zone)
    _plant(entry, glob, slot, 8.0)
    assert len(module.check_zone_conflicts(zone.id).value) == 1
    slot2 = entry.add(Slot(spot_id=slot.spot_id, x=2.0, y=1.0, z=1.0))
    _plant(entry, glob, slot2, None)
    result = module.check_zone_conflicts(zone.id)
    assert result.status is ResultStatus.ESTIMATED
    assert result.assumptions


def _light(entry, **kw):
    base = dict(name="L", ppf_umol_s=1000.0, beam_angle_deg=90.0, mount_height_m=2.0, x_m=1.0, y_m=1.0, tilt_deg=0.0)
    base.update(kw)
    return entry.add(GrowLight(**base))


def test_ppfd_directly_below(world):
    module, entry, _, _, slot = world
    light = _light(entry)
    result = module.estimate_slot_ppfd(light.id, slot.id)
    expected = 1000.0 / (2 * math.pi * (1 - math.cos(math.radians(45)))) / 1.0**2  # h = 2.0 - 1.0
    assert result.status is ResultStatus.ESTIMATED
    assert result.value == pytest.approx(expected)
    assert result.assumptions


def test_ppfd_off_axis_and_outside_cone(world):
    module, entry, _, _, slot = world
    below = module.estimate_slot_ppfd(_light(entry).id, slot.id).value
    off = module.estimate_slot_ppfd(_light(entry, x_m=1.5).id, slot.id).value
    assert 0 < off < below
    assert module.estimate_slot_ppfd(_light(entry, x_m=5.0).id, slot.id).value == 0.0


def test_ppfd_uses_type_values_and_reports_missing(world):
    module, entry, glob, _, slot = world
    kind = glob.add(GrowLightType(name="T", ppf_umol_s=500.0, beam_angle_deg=120.0))
    typed = _light(entry, ppf_umol_s=None, beam_angle_deg=None, grow_light_type_id=kind.id)
    assert module.estimate_slot_ppfd(typed.id, slot.id).status is ResultStatus.ESTIMATED
    for missing in ({"ppf_umol_s": None}, {"mount_height_m": None}, {"tilt_deg": None}):
        assert module.estimate_slot_ppfd(_light(entry, **missing).id, slot.id).status is ResultStatus.UNKNOWN
    assert module.estimate_slot_ppfd(_light(entry, tilt_deg=30.0).id, slot.id).status is ResultStatus.UNKNOWN
    assert module.estimate_slot_ppfd(_light(entry, mount_height_m=0.5).id, slot.id).status is ResultStatus.UNKNOWN
    assert module.estimate_slot_ppfd("nope", slot.id).status is ResultStatus.UNKNOWN


def test_dli_fill_without_inputs_is_unknown_not_a_dummy(world):
    module, _, _, zone, _ = world
    result = module.plan_dli_fill(zone.id, T0.date())
    assert result.status is ResultStatus.UNKNOWN
    assert "DLI target" in result.causes[0]


def _at(hour, minute=0):
    return datetime(2026, 5, 1, hour, minute, tzinfo=UTC)


def _zone_light(entry, zone, windows, *, dark=None, setpoints=None, dimmable=False):
    zone.dark_phase_hours = dark
    light = entry.add(
        GrowLight(
            name="L", entity_id="light.x", assignment_kind=AssignmentKind.LIGHT_ZONE, assignment_id=zone.id,
            dimmable=dimmable,
        )
    )
    zone.grow_light_ids = (light.id,)
    plan = entry.add(
        ControlPlan(
            target_kind=ControlTargetKind.LIGHT_ZONE, target_id=zone.id, kind=PlanKind.SCHEDULE,
            time_windows=tuple(TimeWindow(start_minute=a, end_minute=b) for a, b in windows),
            setpoints=setpoints or {},
        )
    )
    zone.control_plan_id = plan.id
    return light, plan


def test_evaluate_plan_follows_the_zone_schedule(world):
    module, entry, _, zone, _ = world
    light, _ = _zone_light(entry, zone, [(360, 1200)], dark=8.0)  # 06:00-20:00, 10 h dark
    on = module.evaluate_plan(light.id, _at(12))
    assert on.status is ResultStatus.VALID
    assert on.value.on and on.value.dim_percent == 100.0
    off = module.evaluate_plan(light.id, _at(22))
    assert not off.value.on and off.value.dim_percent == 0.0
    assert module.evaluate_plan(light.id, _at(20, 0)).value.on is False  # end is exclusive
    assert module.evaluate_plan(light.id, _at(6, 0)).value.on is True


def test_evaluate_plan_window_across_midnight(world):
    module, entry, _, zone, _ = world
    light, _ = _zone_light(entry, zone, [(1200, 360)])  # 20:00-06:00
    assert module.evaluate_plan(light.id, _at(23)).value.on is True
    assert module.evaluate_plan(light.id, _at(3)).value.on is True
    assert module.evaluate_plan(light.id, _at(12)).value.on is False
    # no dark phase set: the result is an estimate that says so
    assert module.evaluate_plan(light.id, _at(12)).status is ResultStatus.ESTIMATED


def test_evaluate_plan_dark_phase_violation_is_contradictory(world):
    module, entry, _, zone, _ = world
    light, _ = _zone_light(entry, zone, [(360, 1320)], dark=8.0)  # 06:00-22:00, 8 h dark
    assert module.evaluate_plan(light.id, _at(12)).status is ResultStatus.VALID
    zone.dark_phase_hours = 9.0
    assert module.evaluate_plan(light.id, _at(12)).status is ResultStatus.CONTRADICTORY
    # two windows split the dark period: the longest uninterrupted run counts, also around midnight
    light2, _ = _zone_light(entry, zone, [(0, 300), (900, 1200)], dark=10.0)  # runs: 5-15 h (10 h) and 20-24 h
    assert module.evaluate_plan(light2.id, _at(12)).status is ResultStatus.VALID
    zone.dark_phase_hours = 10.5
    assert module.evaluate_plan(light2.id, _at(12)).status is ResultStatus.CONTRADICTORY
    light3, _ = _zone_light(entry, zone, [(300, 900)], dark=14.0)  # dark 15:00-05:00 wraps midnight: 14 h
    assert module.evaluate_plan(light3.id, _at(12)).status is ResultStatus.VALID
    zone.dark_phase_hours = 14.5
    assert module.evaluate_plan(light3.id, _at(12)).status is ResultStatus.CONTRADICTORY


def test_evaluate_plan_dimming(world):
    module, entry, _, zone, _ = world
    light, plan = _zone_light(entry, zone, [(360, 1200)], dimmable=True, dark=8.0)
    assert module.evaluate_plan(light.id, _at(12)).status is ResultStatus.UNKNOWN
    plan.setpoints = {"dim_percent": 60.0}
    assert module.evaluate_plan(light.id, _at(12)).value.dim_percent == 60.0
    plan.setpoints = {"dim_percent": 160.0}
    assert module.evaluate_plan(light.id, _at(12)).status is ResultStatus.UNKNOWN


def test_evaluate_plan_needs_exactly_one_supported_plan(world):
    module, entry, _, zone, _ = world
    assert module.evaluate_plan("nope", _at(12)).status is ResultStatus.UNKNOWN
    lone = entry.add(GrowLight(name="L2", entity_id="light.y"))
    assert module.evaluate_plan(lone.id, _at(12)).status is ResultStatus.UNKNOWN  # no plan
    entry.add(ControlPlan(target_kind=ControlTargetKind.GROW_LIGHT, target_id=lone.id, kind=PlanKind.DLI_TARGET))
    assert module.evaluate_plan(lone.id, _at(12)).status is ResultStatus.UNKNOWN  # kind not evaluated
    entry.add(ControlPlan(target_kind=ControlTargetKind.GROW_LIGHT, target_id=lone.id, kind=PlanKind.SCHEDULE))
    assert module.evaluate_plan(lone.id, _at(12)).status is ResultStatus.CONTRADICTORY  # two plans
    light, _ = _zone_light(entry, zone, [(360, 1200)])
    entry.add(ControlPlan(target_kind=ControlTargetKind.GROW_LIGHT, target_id=light.id, kind=PlanKind.SCHEDULE))
    assert module.evaluate_plan(light.id, _at(12)).status is ResultStatus.CONTRADICTORY  # zone and own plan


def test_evaluate_plan_non_dimmable_light_cannot_follow_a_dim_level(world):
    module, entry, _, zone, _ = world
    light, plan = _zone_light(entry, zone, [(360, 1200)], dark=8.0, setpoints={"dim_percent": 50.0})
    assert module.evaluate_plan(light.id, _at(12)).status is ResultStatus.UNKNOWN
    plan.setpoints = {"dim_percent": 100.0}
    assert module.evaluate_plan(light.id, _at(12)).value.dim_percent == 100.0


def test_evaluate_plan_light_without_zone_is_valid_with_its_own_plan(world):
    module, entry, _, _, _ = world
    lone = entry.add(GrowLight(name="L3", entity_id="light.z"))
    entry.add(
        ControlPlan(
            target_kind=ControlTargetKind.GROW_LIGHT, target_id=lone.id, kind=PlanKind.SCHEDULE,
            time_windows=(TimeWindow(start_minute=360, end_minute=1200),),
        )
    )
    result = module.evaluate_plan(lone.id, _at(12))
    assert result.status is ResultStatus.VALID
    assert result.value.on is True

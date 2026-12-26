"""Module E: daylight DLI (sensor first, then irradiance estimate) and the DLI fill plan, with synthetic numbers."""

import math
from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces, IrradiancePoint, SeriesPoint
from custom_components.hydroponics_manager.core.model.circuit import MeasuredQuantity, SensorAssignment
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import (
    ApprovalTargetKind,
    ControlApproval,
    OwnTarget,
    Quantity,
)
from custom_components.hydroponics_manager.core.model.greenhouse import FaceGlazing, Greenhouse
from custom_components.hydroponics_manager.core.model.lighting import AssignmentKind, GrowLight, LightZone
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting, PlantingStatus
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

DAY = date(2026, 6, 10)
MIDNIGHT = datetime(2026, 6, 10, tzinfo=UTC)
# 400 W/m2 in the hours 06:00..16:00 (hour-ending convention): 10 h
IRRADIANCE = tuple(IrradiancePoint(MIDNIGHT + timedelta(hours=h), 400.0 if 7 <= h <= 16 else 0.0) for h in range(1, 25))
# 400 W/m2 * 0.5 * 4.6 * 0.8 = 736 umol/m2/s for 10 h
EXPECTED_ESTIMATE = 736.0 * 10 * 3600 / 1e6


class FakeSource:
    """Time series source returning the points of the window plus the value in force at its start."""

    def __init__(self, series=None, result=None):
        self.series = series or {}
        self.result = result
        self.reads = []

    def read(self, entity_id, start, end):
        self.reads.append(entity_id)
        if self.result is not None:
            return self.result
        points = self.series.get(entity_id, [])
        inside = [p for p in points if start <= p.time < end]
        before = [p for p in points if p.time < start]
        if before:
            inside.insert(0, SeriesPoint(start, max(before, key=lambda p: p.time).value))
        return Result.valid(tuple(inside))


class FakeShading:
    def __init__(self, fraction):
        self.fraction = fraction

    def sunlit_fraction(self, greenhouse_id, slot_id, when):
        return Result.valid(self.fraction)


def _steady(value, start_h, end_h, step_min=10):
    """Samples every ``step_min`` from start_h to end_h (exclusive) with ``value``, then 0, preceded by 0 at midnight."""
    pts = [SeriesPoint(MIDNIGHT, 0.0)]
    t = MIDNIGHT + timedelta(hours=start_h)
    while t < MIDNIGHT + timedelta(hours=end_h):
        pts.append(SeriesPoint(t, value))
        t += timedelta(minutes=step_min)
    pts.append(SeriesPoint(MIDNIGHT + timedelta(hours=end_h), 0.0))
    return pts


def _world(*, glazing=0.8, target=30.0, series=None, shading=None, lights=True, dark=None):
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    face = {"roof": FaceGlazing(par_transmission=glazing)} if glazing is not None else {}
    gh = entry.add(Greenhouse(name="G", glazing=face))
    zone = entry.add(LightZone(name="Z", greenhouse_id=gh.id, dli_target_mol_m2_d=target, dark_phase_hours=dark))
    spot = entry.add(Spot(name="S", light_zone_id=zone.id))
    slot = entry.add(Slot(spot_id=spot.id, x=0.0, y=0.0, z=0.0))
    if lights:
        entry.add(
            GrowLight(
                name="L", entity_id="light.x", assignment_kind=AssignmentKind.LIGHT_ZONE, assignment_id=zone.id,
                ppf_umol_s=2000.0, beam_angle_deg=90.0, mount_height_m=1.0, x_m=0.0, y_m=0.0, tilt_deg=0.0,
            )
        )
    interfaces = Interfaces(time_series_source=FakeSource(series or {}))
    if shading is not None:
        interfaces.shading = shading
    module = ALL_MODULES["E"](ModuleContext(repository=entry, interfaces=interfaces, global_repository=glob))
    return module, entry, zone, slot


def _assign(entry, quantity, entity, **kw):
    return entry.add(SensorAssignment(name=entity, quantity=quantity, entity_id=entity, **kw))


LAMP_PPFD = 2000.0 / (2 * math.pi * (1 - math.cos(math.radians(45))))  # straight below, 1 m


def _rule_keys(rules):
    return {r.key for r in rules}


# ----------------------------------------------------------------------------- daylight_dli


def test_par_sensor_is_integrated_and_valid():
    module, entry, zone, _ = _world(series={"sensor.par": _steady(500.0, 8, 16)})
    _assign(entry, MeasuredQuantity.PAR, "sensor.par")
    result = module.daylight_dli(zone.id, DAY)
    assert result.status is ResultStatus.VALID
    assert result.value.source == "par_sensor"
    assert result.value.dli_mol_m2_d == pytest.approx(500 * 8 * 3600 / 1e6)  # 14.4
    assert result.value.gap_hours == pytest.approx(0)
    # the sensor never touches the glazing: no transmission needed
    assert "glazing_par_transmission" not in _rule_keys(result.value.rules)


def test_par_sensor_gap_is_estimated_lower_bound():
    pts = [p for p in _steady(500.0, 8, 16) if not (timedelta(hours=10) <= p.time - MIDNIGHT < timedelta(hours=12))]
    module, entry, zone, _ = _world(series={"sensor.par": pts})
    _assign(entry, MeasuredQuantity.PAR, "sensor.par")
    result = module.daylight_dli(zone.id, DAY)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.dli_mol_m2_d < 14.4
    assert result.value.gap_hours > 1
    assert any("lower bound" in a for a in result.assumptions)
    assert "max_hold_minutes" in _rule_keys(result.value.rules)


def test_night_zero_reading_is_not_a_gap():
    module, entry, zone, _ = _world(series={"sensor.par": [SeriesPoint(MIDNIGHT, 0.0)]})
    _assign(entry, MeasuredQuantity.PAR, "sensor.par")
    result = module.daylight_dli(zone.id, DAY)
    assert result.status is ResultStatus.VALID
    assert result.value.dli_mol_m2_d == 0.0


def test_sensor_overrides_estimate():
    module, entry, zone, _ = _world(series={"sensor.par": _steady(500.0, 8, 16)})
    _assign(entry, MeasuredQuantity.PAR, "sensor.par")
    result = module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE)
    assert result.value.source == "par_sensor"
    assert result.value.dli_mol_m2_d == pytest.approx(14.4)


def test_sparse_sensor_is_replaced_by_the_estimate():
    module, entry, zone, _ = _world(series={"sensor.par": _steady(500.0, 12, 13)})
    _assign(entry, MeasuredQuantity.PAR, "sensor.par")
    # a sensor that only started at noon: before 12:00 there is no reading
    module.context.interfaces.time_series_source.series["sensor.par"] = [SeriesPoint(MIDNIGHT + timedelta(hours=12), 300.0)]
    result = module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.source == "irradiance_estimate"
    assert any("replaced by the estimate" in a for a in result.assumptions)


def test_sparse_sensor_without_estimate_is_returned_as_lower_bound():
    module, entry, zone, _ = _world(series={"sensor.par": [SeriesPoint(MIDNIGHT + timedelta(hours=12), 300.0)]})
    _assign(entry, MeasuredQuantity.PAR, "sensor.par")
    result = module.daylight_dli(zone.id, DAY)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.source == "par_sensor"
    assert any("no estimate was possible" in a for a in result.assumptions)


def test_illuminance_sensor_is_converted_and_estimated():
    module, entry, zone, _ = _world(series={"sensor.lux": _steady(50000.0, 8, 18)})
    _assign(entry, MeasuredQuantity.ILLUMINANCE, "sensor.lux")
    result = module.daylight_dli(zone.id, DAY)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.source == "illuminance_sensor"
    assert result.value.dli_mol_m2_d == pytest.approx(50000 * 0.0185 * 10 * 3600 / 1e6)
    assert "lux_to_ppfd_sunlight" in _rule_keys(result.value.rules)


def test_par_wins_over_illuminance_and_zone_scope_over_greenhouse():
    module, entry, zone, _ = _world(
        series={"sensor.par": _steady(100.0, 8, 16), "sensor.lux": _steady(50000.0, 8, 18), "sensor.par_zone": _steady(200.0, 8, 16)}
    )
    _assign(entry, MeasuredQuantity.PAR, "sensor.par")
    _assign(entry, MeasuredQuantity.ILLUMINANCE, "sensor.lux")
    assert module.daylight_dli(zone.id, DAY).value.dli_mol_m2_d == pytest.approx(100 * 8 * 3600 / 1e6)
    _assign(entry, MeasuredQuantity.PAR, "sensor.par_zone", scope_kind="light_zone", scope_id=zone.id)
    assert module.daylight_dli(zone.id, DAY).value.dli_mol_m2_d == pytest.approx(200 * 8 * 3600 / 1e6)


def test_implausible_readings_are_a_gap():
    pts = _steady(500.0, 8, 16)
    pts[20] = SeriesPoint(pts[20].time, 99999.0)
    module, entry, zone, _ = _world(series={"sensor.par": pts})
    _assign(entry, MeasuredQuantity.PAR, "sensor.par", valid_max=3000.0)
    result = module.daylight_dli(zone.id, DAY)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.dli_mol_m2_d < 14.4


def test_estimate_from_irradiance_with_evidence_factors():
    module, _, zone, _ = _world()
    result = module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.source == "irradiance_estimate"
    assert result.value.dli_mol_m2_d == pytest.approx(EXPECTED_ESTIMATE)
    assert any("without shading" in a for a in result.assumptions)
    keys = _rule_keys(result.value.rules)
    assert {"par_fraction_of_global", "umol_per_j_par", "glazing_par_transmission"} <= keys
    by_key = {r.key: r for r in result.value.rules}
    assert "bigleaf" in by_key["par_fraction_of_global"].provenance
    assert "greenhouse glazing" in by_key["glazing_par_transmission"].provenance


def test_missing_glazing_is_unknown_and_never_preset():
    module, _, zone, _ = _world(glazing=None)
    result = module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE)
    assert result.status is ResultStatus.UNKNOWN
    assert "glazing PAR transmission" in result.causes[0]
    # the user may choose a value
    chosen = module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE, par_transmission=0.8)
    assert chosen.value.dli_mol_m2_d == pytest.approx(EXPECTED_ESTIMATE)
    assert "user value" in {r.key: r for r in chosen.value.rules}["glazing_par_transmission"].provenance
    assert module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE, par_transmission=1.5).status is ResultStatus.UNKNOWN


def test_glazing_preset_value_is_used(  ):
    module, entry, zone, _ = _world(glazing=None)
    from custom_components.hydroponics_manager.core.model.greenhouse import GlazingPreset

    preset = module.context.global_repository.add(GlazingPreset(name="p", par_transmission=0.7))
    gh = entry.list(Greenhouse)[0]
    gh.glazing = {"roof": FaceGlazing(preset_id=preset.id)}
    entry.update(gh)
    result = module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE)
    assert result.value.dli_mol_m2_d == pytest.approx(400 * 2.3 * 0.7 * 10 * 3600 / 1e6)


def test_no_source_names_what_is_missing():
    module, _, zone, _ = _world()
    result = module.daylight_dli(zone.id, DAY)
    assert result.status is ResultStatus.UNKNOWN
    text = " ".join(result.causes)
    assert "irradiance series" in text and "PAR or illuminance sensor" in text
    both = _world(glazing=None)[0].daylight_dli(zone.id, DAY)
    assert both.status is ResultStatus.UNKNOWN


def test_unknown_zone_is_unknown():
    module, _, _, _ = _world()
    assert module.daylight_dli("nope", DAY).status is ResultStatus.UNKNOWN


def test_split_applies_shading_to_the_direct_part_only():
    module, _, zone, _ = _world()
    direct = tuple(IrradiancePoint(p.time, 600.0 if p.value else 0.0) for p in IRRADIANCE)
    diffuse = tuple(IrradiancePoint(p.time, 100.0 if p.value else 0.0) for p in IRRADIANCE)
    result = module.daylight_dli(zone.id, DAY, direct_w_m2=direct, diffuse_w_m2=diffuse, sunlit_fraction=lambda when: Result.valid(0.5))
    # 600 * 0.5 + 100 = 400 W/m2 again
    assert result.value.dli_mol_m2_d == pytest.approx(EXPECTED_ESTIMATE)
    assert any("direct part only" in a for a in result.assumptions)
    assert "sunlit_fraction_mean" in _rule_keys(result.value.rules)


def test_split_uses_the_shading_interface_of_the_zone_slots():
    module, _, zone, _ = _world(shading=FakeShading(0.0))
    direct = tuple(IrradiancePoint(p.time, 600.0 if p.value else 0.0) for p in IRRADIANCE)
    diffuse = tuple(IrradiancePoint(p.time, 100.0 if p.value else 0.0) for p in IRRADIANCE)
    result = module.daylight_dli(zone.id, DAY, direct_w_m2=direct, diffuse_w_m2=diffuse)
    assert result.value.dli_mol_m2_d == pytest.approx(100 * 2.3 * 0.8 * 10 * 3600 / 1e6)  # diffuse only


def test_split_without_shading_source_is_unshaded_and_says_so():
    module, _, zone, _ = _world(lights=False)
    direct = tuple(IrradiancePoint(p.time, 600.0 if p.value else 0.0) for p in IRRADIANCE)
    diffuse = tuple(IrradiancePoint(p.time, 100.0 if p.value else 0.0) for p in IRRADIANCE)
    result = module.daylight_dli(zone.id, DAY, direct_w_m2=direct, diffuse_w_m2=diffuse)  # dummy shading: not implemented
    assert result.value.dli_mol_m2_d == pytest.approx(700 * 2.3 * 0.8 * 10 * 3600 / 1e6)
    assert any("not shaded" in a for a in result.assumptions)


def test_split_needs_both_parts():
    module, _, zone, _ = _world()
    result = module.daylight_dli(zone.id, DAY, direct_w_m2=IRRADIANCE)
    assert result.status is ResultStatus.UNKNOWN


def test_global_irradiance_sensor_estimate():
    module, entry, zone, _ = _world(series={"sensor.rg": _steady(400.0, 6, 16)})
    _assign(entry, MeasuredQuantity.GLOBAL_IRRADIANCE, "sensor.rg")
    result = module.daylight_dli(zone.id, DAY)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.source == "global_irradiance_sensor_estimate"
    assert result.value.dli_mol_m2_d == pytest.approx(EXPECTED_ESTIMATE)


def test_parameter_override_changes_the_result_and_the_provenance():
    module, _, zone, _ = _world()
    result = module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE, parameters={"par_fraction_of_global": 0.45})
    assert result.value.dli_mol_m2_d == pytest.approx(EXPECTED_ESTIMATE * 0.45 / 0.5)
    rule = {r.key: r for r in result.value.rules}["par_fraction_of_global"]
    assert rule.value == 0.45 and "user override" in rule.provenance
    assert module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE, parameters={"par_fraction_of_global": 7}).status is ResultStatus.UNKNOWN
    assert module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE, parameters={"nonsense": 1}).status is ResultStatus.UNKNOWN


def test_until_limits_the_window():
    module, _, zone, _ = _world()
    result = module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE, until=MIDNIGHT + timedelta(hours=12))
    assert result.value.dli_mol_m2_d == pytest.approx(736.0 * 6 * 3600 / 1e6)  # 06:00..12:00
    assert module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE, until=MIDNIGHT).status is ResultStatus.UNKNOWN
    assert module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE, until=datetime(2026, 6, 10, 12)).status is ResultStatus.UNKNOWN


def test_unreadable_sensor_falls_back_and_notes_it():
    module, entry, zone, _ = _world()
    module.context.interfaces.time_series_source = FakeSource(result=Result.unknown("entity unavailable"))
    _assign(entry, MeasuredQuantity.PAR, "sensor.par")
    result = module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE)
    assert result.value.source == "irradiance_estimate"
    assert any("unreadable" in a for a in result.assumptions)


def test_lamp_caveat_is_named_for_sensors():
    module, entry, zone, _ = _world(series={"sensor.par": _steady(500.0, 8, 16)})
    _assign(entry, MeasuredQuantity.PAR, "sensor.par")
    assert any("lamps" in a for a in module.daylight_dli(zone.id, DAY).assumptions)


def test_time_zone_of_the_greenhouse_sets_the_day():
    pytest.importorskip("zoneinfo")
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo("Europe/Berlin")
    except Exception:  # noqa: BLE001
        pytest.skip("tzdata not installed")
    module, entry, zone, _ = _world()
    gh = entry.list(Greenhouse)[0]
    gh.timezone = "Europe/Berlin"
    entry.update(gh)
    result = module.daylight_dli(zone.id, DAY, irradiance=IRRADIANCE)
    assert result.value.window_start == datetime(2026, 6, 9, 22, tzinfo=UTC)
    assert not any("UTC" in a for a in result.assumptions)


# ----------------------------------------------------------------------------- plan_dli_fill


def test_plan_closes_the_gap_with_the_lamp_contribution():
    module, _, zone, _ = _world(target=30.0)
    result = module.plan_dli_fill(zone.id, DAY, irradiance=IRRADIANCE)
    assert result.status is ResultStatus.ESTIMATED
    plan = result.value
    assert plan.proposal_only
    assert plan.daylight_total_mol_m2_d == pytest.approx(EXPECTED_ESTIMATE)
    assert plan.deficit_mol_m2_d == pytest.approx(30.0 - EXPECTED_ESTIMATE)
    assert plan.lamp_ppfd_umol_m2_s == pytest.approx(LAMP_PPFD)
    assert plan.lamp_hours == pytest.approx((30.0 - EXPECTED_ESTIMATE) / (LAMP_PPFD * 3600 / 1e6))
    assert plan.reachable
    assert sum(h.minutes for h in plan.hours) == pytest.approx(plan.lamp_hours * 60)
    # no dark phase: the least daylight, nearest to midnight, is the first hour of the day
    assert plan.windows[0][0] == MIDNIGHT
    assert plan.protected_dark is None
    assert {"dli_target", "lamp_hours", "par_fraction_of_global"} <= _rule_keys(plan.rules)
    assert any("proposal only, needs a control approval" in a for a in result.assumptions)


def test_plan_protects_the_dark_phase():
    module, _, zone, _ = _world(target=30.0, dark=8.0)
    plan = module.plan_dli_fill(zone.id, DAY, irradiance=IRRADIANCE).value
    assert plan.protected_dark == (MIDNIGHT + timedelta(hours=20), MIDNIGHT + timedelta(hours=28))  # wraps over midnight
    start = plan.windows[0][0]
    assert start - timedelta(days=0) not in (MIDNIGHT + timedelta(hours=h) for h in (0, 1, 2, 3, 20, 21, 22, 23))
    assert start == MIDNIGHT + timedelta(hours=4)  # nearest eligible dark hour to midnight


def test_plan_with_now_uses_measured_so_far_and_forecast_for_the_rest():
    module, entry, zone, _ = _world(target=30.0, series={"sensor.par": _steady(736.0, 6, 10)})
    _assign(entry, MeasuredQuantity.PAR, "sensor.par")
    now = MIDNIGHT + timedelta(hours=10)
    # the forecast says 0 for the whole day, the sensor is used for the past part
    flat = tuple(IrradiancePoint(p.time, 0.0 if p.time > now else 400.0) for p in IRRADIANCE)
    result = module.plan_dli_fill(zone.id, DAY, now=now, irradiance=flat)
    plan = result.value
    assert plan.daylight_measured_mol_m2 == pytest.approx(736.0 * 4 * 3600 / 1e6)
    assert plan.daylight_forecast_mol_m2 == pytest.approx(0.0)
    assert all(h.start >= now for h in plan.hours)


def test_plan_with_now_splits_a_partial_hour():
    module, _, zone, _ = _world(target=30.0)
    now = MIDNIGHT + timedelta(hours=10, minutes=30)
    plan = module.plan_dli_fill(zone.id, DAY, now=now, irradiance=IRRADIANCE).value
    assert plan.daylight_total_mol_m2_d == pytest.approx(EXPECTED_ESTIMATE)
    assert plan.daylight_measured_mol_m2 == pytest.approx(736.0 * 4.5 * 3600 / 1e6)
    assert all(h.start >= now for h in plan.hours)


def test_plan_without_a_forecast_for_the_rest_is_unknown():
    module, _, zone, _ = _world()
    early = tuple(p for p in IRRADIANCE if p.time <= MIDNIGHT + timedelta(hours=8))
    result = module.plan_dli_fill(zone.id, DAY, now=MIDNIGHT + timedelta(hours=9), irradiance=early)
    assert result.status is ResultStatus.UNKNOWN
    assert "rest of the day" in result.causes[0]


def test_plan_names_every_missing_input():
    module, _, zone, _ = _world(target=None, lights=False)
    result = module.plan_dli_fill(zone.id, DAY)
    assert result.status is ResultStatus.UNKNOWN
    text = result.causes[0]
    assert "DLI target" in text and "grow lights" in text and "daylight" in text


def test_plan_unknown_when_lamp_geometry_is_missing():
    module, entry, zone, _ = _world()
    light = entry.list(GrowLight)[0]
    light.mount_height_m = None
    entry.update(light)
    result = module.plan_dli_fill(zone.id, DAY, irradiance=IRRADIANCE)
    assert result.status is ResultStatus.UNKNOWN
    assert "mount_height_m" in result.causes[0]
    given = module.plan_dli_fill(zone.id, DAY, irradiance=IRRADIANCE, lamp_ppfd_umol_m2_s=500.0)
    assert given.status is ResultStatus.ESTIMATED
    assert given.value.lamp_ppfd_umol_m2_s == 500.0


def test_plan_unreachable_target_reports_the_shortfall():
    module, _, zone, _ = _world(target=500.0, dark=22.0)
    result = module.plan_dli_fill(zone.id, DAY, irradiance=IRRADIANCE)
    plan = result.value
    assert not plan.reachable
    assert plan.shortfall_mol_m2_d > 0
    assert any("not enough" in a for a in result.assumptions)


def test_plan_target_already_met_needs_no_lamps():
    module, _, zone, _ = _world(target=10.0)
    plan = module.plan_dli_fill(zone.id, DAY, irradiance=IRRADIANCE).value
    assert plan.deficit_mol_m2_d == 0 and plan.lamp_hours == 0 and plan.hours == () and plan.windows == ()


def _plant(entry, slot, crop_id):
    planting = entry.add(Planting(name=crop_id, crop_id=crop_id, status=PlantingStatus.ACTIVE))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=MIDNIGHT - timedelta(days=3)))
    return planting


def _grant(entry, zone, crop_id, phase_id=None):
    entry.add(
        ControlApproval(
            target_kind=ApprovalTargetKind.LIGHT_ZONE, target_id=zone.id, crop_id=crop_id, phase_id=phase_id,
            own_targets=(OwnTarget(quantity=Quantity.OTHER, minimum=1.0, maximum=2.0),),
            approved_by="test", approved_at=MIDNIGHT,  # stage RC: only a granted approval counts, a request does not
        )
    )


def test_plan_with_control_approval_still_only_proposes():
    module, entry, zone, slot = _world()
    _plant(entry, slot, "c")  # stage A1: the approval must cover the crop standing in the zone
    _grant(entry, zone, "c")
    result = module.plan_dli_fill(zone.id, DAY, irradiance=IRRADIANCE)
    assert result.value.proposal_only
    assert not any("needs a control approval" in a for a in result.assumptions)
    assert any("still only a proposal" in a for a in result.assumptions)


def test_plan_approval_of_the_zone_must_cover_crop_and_phase():
    """Stage A1: the DLI fill label uses the crop and phase rule of the light executor, not the zone alone."""
    module, entry, zone, slot = _world()
    _grant(entry, zone, "c")
    empty = module.plan_dli_fill(zone.id, DAY, irradiance=IRRADIANCE)  # nothing stands in the zone: nothing to match
    assert any("needs a control approval" in a for a in empty.assumptions)
    assert any(getattr(a, "key", "") == "registry.coverage_no_crop" for a in empty.assumptions)
    _plant(entry, slot, "other")
    other = module.plan_dli_fill(zone.id, DAY, irradiance=IRRADIANCE)
    assert any(getattr(a, "key", "") == "registry.coverage_phase_unknown" for a in other.assumptions)
    assert module.zone_coverage(zone.id, MIDNIGHT).state == "proposal"
    _grant(entry, zone, "other")
    assert module.zone_coverage(zone.id, MIDNIGHT).state == "approved"
    assert module.zone_coverage(None, MIDNIGHT).state == "proposal"  # a light in no zone


def test_plan_probe_without_repository_is_unknown():
    module = ALL_MODULES["E"](ModuleContext(repository=None, interfaces=Interfaces()))
    probe = module.probe()
    assert probe["daylight_dli"].status is ResultStatus.UNKNOWN
    assert probe["plan_dli_fill"].status is ResultStatus.UNKNOWN

def test_plan_windows_cover_exactly_the_planned_minutes():
    # 3.5 lamp hours with an 8 h dark phase: the partial hour (18:00, 30 min) comes before a full hour (19:00).
    module, _, zone, _ = _world(target=EXPECTED_ESTIMATE + 3.5 * LAMP_PPFD * 3600 / 1e6, dark=8.0)
    plan = module.plan_dli_fill(zone.id, DAY, irradiance=IRRADIANCE).value
    by_hours = sum(h.minutes for h in plan.hours)
    by_windows = sum((b - a).total_seconds() / 60 for a, b in plan.windows)
    assert by_windows == pytest.approx(by_hours)
    for start, end in plan.windows:  # every window lies inside the lit parts of the planned hours
        lit = [h for h in plan.hours if h.start <= start < h.start + timedelta(minutes=h.minutes + 1e-6)]
        assert lit, (start, end)
    partial = [h for h in plan.hours if h.minutes < 59]
    assert partial and any(abs((a - partial[0].start).total_seconds()) < 1 and (b - a).total_seconds() / 60 == pytest.approx(partial[0].minutes) for a, b in plan.windows)

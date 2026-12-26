"""Stage LR (lighting remainders): operating hours, tilted lamps, the PPFD sum, energy with standby, lamp calibration, the
grow light type link and the operating-hours reminder. Pure core, no Home Assistant."""

import dataclasses
import math
from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core import automation as auto
from custom_components.hydroponics_manager.core import schema
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces, SeriesPoint
from custom_components.hydroponics_manager.core.model.circuit import MeasuredQuantity, SensorAssignment
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.lighting import (
    ControlPlan,
    ControlTargetKind,
    GrowLight,
    GrowLightType,
    LampCalibration,
    PlanKind,
    TimeWindow,
)
from custom_components.hydroponics_manager.core.model.reminder import Reminder, ReminderTrigger, TriggerKind
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.operating_hours import advance, normalize_document, reset, restart
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

T0 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)


class FakeSeries:
    """A time-series source with fixed samples per entity."""

    def __init__(self, series=None):
        self.series = series or {}

    def read(self, entity_id, start, end):
        if entity_id not in self.series:
            return Result.unknown("no such entity")
        return Result.valid(tuple(p for p in self.series[entity_id] if start <= p.time < end))


def _world(series=None):
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    spot = entry.add(Spot(name="S1"))
    slot = entry.add(Slot(spot_id=spot.id, x=1.0, y=1.0, z=1.0))
    context = ModuleContext(repository=entry, interfaces=Interfaces(time_series_source=FakeSeries(series)), global_repository=glob)
    return ALL_MODULES["E"](context), entry, glob, slot


def _light(entry, **kw):
    base = {"name": "L", "ppf_umol_s": 1000.0, "beam_angle_deg": 90.0, "mount_height_m": 2.0, "x_m": 1.0, "y_m": 1.0, "tilt_deg": 0.0}
    base.update(kw)
    return entry.add(GrowLight(**base))


# -- operating hours: the pure counter ------------------------------------------------------------------------------------


def test_operating_hours_default_is_not_counted_not_zero():
    light = GrowLight(name="L", entity_id="light.a", power_w=100.0)
    assert light.operating_hours is None and light.operating_hours_since is None and light.on_since is None


def test_advance_counts_an_on_period_and_starts_counting_with_a_known_state():
    light = GrowLight(name="L")
    assert advance(light, T0, None) is light  # unknown state: nothing counted, still None
    off = advance(light, T0, False)
    assert off.operating_hours == 0.0 and off.operating_hours_since == T0 and off.on_since is None
    on = advance(off, T0 + timedelta(hours=1), True)
    assert on.operating_hours == 0.0 and on.on_since == T0 + timedelta(hours=1)
    tick = advance(on, T0 + timedelta(hours=3), True)  # the tick credits the open period and goes on
    assert tick.operating_hours == pytest.approx(2.0) and tick.on_since == T0 + timedelta(hours=3)
    done = advance(tick, T0 + timedelta(hours=4, minutes=30), False)
    assert done.operating_hours == pytest.approx(3.5) and done.on_since is None
    assert advance(done, T0 + timedelta(hours=9), False) is done  # an off light stays as it is


def test_unavailable_credits_the_open_period_then_pauses_the_count():
    on = advance(GrowLight(name="L"), T0, True)
    gone = advance(on, T0 + timedelta(hours=2), None)
    assert gone.operating_hours == pytest.approx(2.0) and gone.on_since is None
    back = advance(gone, T0 + timedelta(hours=10), True)  # the hours while unavailable are not counted
    assert back.operating_hours == pytest.approx(2.0) and back.on_since == T0 + timedelta(hours=10)


def test_restart_drops_the_open_period_so_downtime_is_not_counted():
    on = advance(GrowLight(name="L"), T0, True)
    restarted = restart(on, T0 + timedelta(days=2), True)
    assert restarted.operating_hours == 0.0 and restarted.on_since == T0 + timedelta(days=2)
    still_off = restart(on, T0 + timedelta(days=2), None)
    assert still_off.operating_hours == 0.0 and still_off.on_since is None


def test_reset_sets_zero_and_a_new_start():
    counted = dataclasses.replace(advance(GrowLight(name="L"), T0, True), operating_hours=800.0)
    fresh = reset(counted, T0 + timedelta(days=1), is_on=False)
    assert fresh.operating_hours == 0.0 and fresh.operating_hours_since == T0 + timedelta(days=1) and fresh.on_since is None
    assert reset(counted, T0, is_on=True).on_since == T0


def test_validation_refuses_negative_hours():
    with pytest.raises(ValidationFailed):
        GrowLight(name="L", operating_hours=-1.0).validate()


def test_stored_zero_that_was_never_counted_becomes_none_and_the_migration_is_idempotent():
    document = {
        "schema_version": 1,
        "records": {
            "GrowLight": [
                {"id": "a", "name": "old", "operating_hours": 0.0},
                {"id": "b", "name": "counted", "operating_hours": 0.0, "operating_hours_since": T0.isoformat()},
                {"id": "c", "name": "hours", "operating_hours": 12.5},
                {"id": "d", "name": "none", "operating_hours": None},
            ]
        },
    }
    migrated = schema.migrate(document)
    rows = {r["id"]: r for r in migrated["records"]["GrowLight"]}
    assert rows["a"]["operating_hours"] is None
    assert rows["b"]["operating_hours"] == 0.0 and rows["c"]["operating_hours"] == 12.5 and rows["d"]["operating_hours"] is None
    assert schema.migrate(migrated) == migrated
    assert normalize_document({"records": {}}) == {"records": {}}
    repo = Repository.from_document(migrated, ENTRY_KINDS)
    assert repo.get(GrowLight, "a").operating_hours is None


def test_grow_light_with_calibration_survives_a_round_trip():
    calibration = LampCalibration(
        factor=0.8, calibrated_at=T0, slot_id="s", reading_on_umol_m2_s=300.0, reading_off_umol_m2_s=20.0,
        modelled_umol_m2_s=350.0, sensor_entity_id="sensor.par",
    )
    light = GrowLight(name="L", calibration=calibration, operating_hours=3.0, operating_hours_since=T0, on_since=T0)
    assert from_dict(GrowLight, to_dict(light)) == light
    with pytest.raises(ValidationFailed) as error:
        GrowLight(name="L", calibration=dataclasses.replace(calibration, factor=0.0)).validate()
    assert error.value.translation_key == "calibration_factor_invalid"


# -- tilted lamps ---------------------------------------------------------------------------------------------------------


def _floor_slot(entry, x, y):
    spot = entry.list(Spot)[0]
    return entry.add(Slot(spot_id=spot.id, x=x, y=y, z=0.0))


def test_straight_down_keeps_the_old_formula_off_axis_too():
    module, entry, _, _ = _world()
    slot = _floor_slot(entry, 1.5, 1.0)
    value = module.estimate_slot_ppfd(_light(entry).id, slot.id).value
    drop, radial = 2.0, 0.5
    cos_theta = drop / math.hypot(radial, drop)
    expected = 1000.0 / (2 * math.pi * (1 - math.cos(math.radians(45)))) * cos_theta**3 / drop**2
    assert value == pytest.approx(expected)


def test_a_tilted_lamp_with_a_heading_lights_the_slot_it_points_at():
    module, entry, _, _ = _world()
    light = _light(entry, x_m=0.0, y_m=0.0, tilt_deg=45.0, heading_deg=0.0)  # tilts toward +x
    ahead = _floor_slot(entry, 2.0, 0.0)
    behind = _floor_slot(entry, -2.0, 0.0)
    result = module.estimate_slot_ppfd(light.id, ahead.id)
    distance = math.hypot(2.0, 2.0)
    expected = 1000.0 / (2 * math.pi * (1 - math.cos(math.radians(45)))) * (2.0 / distance) / distance**2
    assert result.status is ResultStatus.ESTIMATED and result.value == pytest.approx(expected)
    assert module.estimate_slot_ppfd(light.id, behind.id).value == 0.0  # 90 degrees off the axis: outside the cone


def test_the_heading_is_clockwise_from_the_x_axis():
    module, entry, _, _ = _world()
    light = _light(entry, x_m=0.0, y_m=0.0, tilt_deg=45.0, heading_deg=90.0)  # plan vector (cos 90, -sin 90) = (0, -1)
    toward = _floor_slot(entry, 0.0, -2.0)
    away = _floor_slot(entry, 0.0, 2.0)
    assert module.estimate_slot_ppfd(light.id, toward.id).value > 0
    assert module.estimate_slot_ppfd(light.id, away.id).value == 0.0


def test_a_tilted_lamp_without_a_heading_is_unknown_with_its_own_key():
    module, entry, _, slot = _world()
    result = module.estimate_slot_ppfd(_light(entry, tilt_deg=30.0).id, slot.id)
    assert result.status is ResultStatus.UNKNOWN
    assert [c.key for c in result.causes] == ["lighting.tilted_light_needs_heading"]
    outside = module.estimate_slot_ppfd(_light(entry, tilt_deg=200.0, heading_deg=0.0).id, slot.id)
    assert [c.key for c in outside.causes] == ["lighting.tilt_outside_0_180"]


def test_a_type_supplies_the_beam_angle_of_a_tilted_lamp():
    module, entry, glob, _ = _world()
    kind = glob.add(GrowLightType(name="T", ppf_umol_s=800.0, beam_angle_deg=120.0))
    light = _light(entry, ppf_umol_s=None, beam_angle_deg=None, tilt_deg=20.0, heading_deg=180.0, grow_light_type_id=kind.id)
    assert module.estimate_slot_ppfd(light.id, _floor_slot(entry, 1.0, 1.0).id).status is ResultStatus.ESTIMATED


# -- the sum over all lamps -----------------------------------------------------------------------------------------------


def test_the_total_is_the_sum_of_all_lamps_and_names_each():
    module, entry, _, slot = _world()
    a = _light(entry, name="A")
    b = _light(entry, name="B", ppf_umol_s=500.0)
    result = module.slot_ppfd_total(slot.id)
    single = {x.id: module.estimate_slot_ppfd(x.id, slot.id).value for x in (a, b)}
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.total_umol_m2_s == pytest.approx(sum(single.values())) and result.value.complete
    assert {p.name: p.ppfd_umol_m2_s for p in result.value.lamps} == {"A": single[a.id], "B": single[b.id]}


def test_a_lamp_with_an_unknown_contribution_makes_the_total_a_lower_bound_with_its_causes():
    module, entry, _, slot = _world()
    _light(entry, name="A")
    _light(entry, name="B", mount_height_m=None)
    result = module.slot_ppfd_total(slot.id)
    assert result.status is ResultStatus.ESTIMATED and not result.value.complete
    assert any(a.key == "lighting.lamps_left_out_lower_bound" for a in result.assumptions)
    assert any(a.key == "lighting.missing" for a in result.assumptions)  # the cause of the lamp left out
    unknown = next(p for p in result.value.lamps if p.name == "B")
    assert unknown.ppfd_umol_m2_s is None and unknown.causes


def test_no_known_lamp_or_no_lamp_is_unknown():
    module, entry, _, slot = _world()
    assert module.slot_ppfd_total(slot.id).status is ResultStatus.UNKNOWN
    _light(entry, mount_height_m=None)
    result = module.slot_ppfd_total(slot.id)
    assert result.status is ResultStatus.UNKNOWN and result.value.total_umol_m2_s is None and result.causes
    assert module.slot_ppfd_total("nope").status is ResultStatus.UNKNOWN


# -- energy with standby --------------------------------------------------------------------------------------------------


def _schedule(entry, light, windows):
    entry.add(
        ControlPlan(name="p", target_kind=ControlTargetKind.GROW_LIGHT, target_id=light.id, kind=PlanKind.SCHEDULE,
                    time_windows=tuple(TimeWindow(start_minute=a, end_minute=b) for a, b in windows))
    )


def test_energy_is_on_hours_times_power_plus_off_hours_times_standby():
    module, entry, _, _ = _world()
    light = _light(entry, power_w=100.0, standby_w=2.0)
    _schedule(entry, light, [(6 * 60, 18 * 60)])  # 12 h on
    result = module.lamp_energy(date(2026, 6, 15))
    row = result.value.lamps[0]
    assert result.status is ResultStatus.ESTIMATED
    assert row.on_hours_per_day == 12.0 and row.on_kwh_day == pytest.approx(1.2) and row.standby_kwh_day == pytest.approx(0.024)
    assert row.total_kwh_day == pytest.approx(1.224) and row.total_kwh_month == pytest.approx(1.224 * 30)
    assert result.value.total_kwh_month == pytest.approx(1.224 * 30) and result.value.complete and result.value.month == "2026-06"


def test_a_window_across_midnight_counts_its_hours():
    module, entry, _, _ = _world()
    light = _light(entry, power_w=50.0, standby_w=0.0)
    _schedule(entry, light, [(22 * 60, 4 * 60)])  # 6 h
    assert module.lamp_energy(date(2026, 2, 1)).value.lamps[0].on_hours_per_day == 6.0
    assert module.lamp_energy(date(2026, 2, 1)).value.days == 28


def test_a_missing_standby_power_leaves_the_total_open_but_keeps_the_on_part():
    module, entry, _, _ = _world()
    light = _light(entry, power_w=100.0)
    _schedule(entry, light, [(0, 600)])
    result = module.lamp_energy(date(2026, 6, 1))
    row = result.value.lamps[0]
    assert result.status is ResultStatus.UNKNOWN
    assert row.on_kwh_day == pytest.approx(1.0) and row.standby_kwh_day is None and row.total_kwh_day is None
    assert any(c.key == "lighting.standby_power_not_set" for c in result.causes)
    assert result.value.total_kwh_day is None and not result.value.complete


def test_no_schedule_or_no_power_is_unknown_and_incomplete_lamps_are_left_out_of_the_sum():
    module, entry, _, _ = _world()
    good = _light(entry, name="good", power_w=100.0, standby_w=1.0)
    _schedule(entry, good, [(0, 120)])
    _light(entry, name="no plan", power_w=100.0, standby_w=1.0)
    _light(entry, name="no power", standby_w=1.0)
    result = module.lamp_energy(date(2026, 6, 1))
    assert result.status is ResultStatus.ESTIMATED and not result.value.complete
    assert result.value.total_kwh_day == pytest.approx(0.2 + 0.022)
    assert any(a.key == "lighting.lamps_left_out_of_energy" for a in result.assumptions)
    assert module.lamp_energy(date(2026, 6, 1)).value.lamps[2].on_kwh_day is None


# -- calibration ----------------------------------------------------------------------------------------------------------


def test_calibration_from_two_readings_gives_the_factor_and_the_estimate_follows_it():
    module, entry, _, slot = _world()
    light = _light(entry)
    plain = module.estimate_slot_ppfd(light.id, slot.id).value
    result = module.calibrate_lamp(light.id, slot.id, T0, ppfd_on=plain * 0.5 + 40.0, ppfd_off=40.0, sensor_entity_id="sensor.par")
    assert result.status is ResultStatus.ESTIMATED
    calibration = result.value
    assert calibration.factor == pytest.approx(0.5) and calibration.source == "readings" and calibration.slot_id == slot.id
    assert (calibration.reading_on_umol_m2_s, calibration.reading_off_umol_m2_s) == (plain * 0.5 + 40.0, 40.0)
    assert calibration.modelled_umol_m2_s == pytest.approx(plain)
    entry.update(dataclasses.replace(light, calibration=calibration))
    calibrated = module.estimate_slot_ppfd(light.id, slot.id)
    assert calibrated.value == pytest.approx(plain * 0.5)
    assert any(a.key == "lighting.calibration_factor_applied" for a in calibrated.assumptions)
    assert module.estimate_slot_ppfd(light.id, slot.id, calibrated=False).value == pytest.approx(plain)
    assert module.slot_ppfd_total(slot.id).value.lamps[0].calibrated


def test_calibration_from_the_history_of_an_assigned_par_sensor():
    sensor = [SeriesPoint(T0 + timedelta(minutes=m), 300.0) for m in (0, 5)] + [SeriesPoint(T0 + timedelta(hours=1, minutes=m), 20.0) for m in (0, 5)]
    module, entry, _, slot = _world({"sensor.par": sensor})
    light = _light(entry)
    kwargs = {"sensor_entity_id": "sensor.par", "time_on": T0, "time_off": T0 + timedelta(hours=1)}
    unassigned = module.calibrate_lamp(light.id, slot.id, T0, **kwargs)
    assert unassigned.status is ResultStatus.UNKNOWN and unassigned.causes[0].key == "lighting.calibration_sensor_not_par"
    entry.add(SensorAssignment(name="par", quantity=MeasuredQuantity.PAR, entity_id="sensor.par"))
    result = module.calibrate_lamp(light.id, slot.id, T0, **kwargs)
    plain = module.estimate_slot_ppfd(light.id, slot.id).value
    assert result.status is ResultStatus.ESTIMATED and result.value.source == "history"
    assert (result.value.reading_on_umol_m2_s, result.value.reading_off_umol_m2_s) == (300.0, 20.0)
    assert result.value.factor == pytest.approx(280.0 / plain)
    late = module.calibrate_lamp(light.id, slot.id, T0, sensor_entity_id="sensor.par", time_on=T0 + timedelta(days=3), time_off=T0)
    assert late.status is ResultStatus.UNKNOWN and late.causes[0].key == "lighting.calibration_no_reading_at"


def test_calibration_refusals():
    module, entry, _, slot = _world()
    light = _light(entry)
    assert module.calibrate_lamp(light.id, slot.id, T0, ppfd_on=100.0).causes[0].key == "lighting.calibration_needs_both_readings"
    assert module.calibrate_lamp(light.id, slot.id, T0).causes[0].key == "lighting.calibration_needs_readings_or_sensor"
    assert module.calibrate_lamp(light.id, slot.id, T0, ppfd_on=-1.0, ppfd_off=0.0).causes[0].key == "lighting.calibration_reading_negative"
    assert module.calibrate_lamp(light.id, slot.id, T0, ppfd_on=50.0, ppfd_off=60.0).causes[0].key == "lighting.calibration_lamp_adds_no_light"
    outside = _light(entry, name="far", x_m=9.0)
    assert module.calibrate_lamp(outside.id, slot.id, T0, ppfd_on=50.0, ppfd_off=0.0).causes[0].key == "lighting.model_estimate_zero_for_calibration"
    unknown = _light(entry, name="bare", ppf_umol_s=None)
    assert module.calibrate_lamp(unknown.id, slot.id, T0, ppfd_on=50.0, ppfd_off=0.0).causes[0].key == "lighting.no_model_estimate_for_calibration"
    assert module.calibrate_lamp("nope", slot.id, T0, ppfd_on=50.0, ppfd_off=0.0).status is ResultStatus.UNKNOWN


# -- grow light type link -------------------------------------------------------------------------------------------------


def test_the_type_link_must_be_an_http_address_and_presets_stay_unset():
    GrowLightType(name="T", link="https://example.org/datasheet.pdf").validate()
    GrowLightType(name="T").validate()
    for bad in ("ftp://x", "datasheet", "javascript:alert(1)", "http://"):
        with pytest.raises(ValidationFailed) as error:
            GrowLightType(name="T", link=bad).validate()
        assert error.value.translation_key == "link_invalid"
    with pytest.raises(ValidationFailed):
        GrowLightType(name="T", power_w=-5.0).validate()
    from custom_components.hydroponics_manager.core.presets.loader import load_presets

    for preset in load_presets()["grow_light_types"]:
        assert preset.link is None and preset.power_w is None and preset.ppf_umol_s is None


# -- operating-hours reminder ---------------------------------------------------------------------------------------------


def _reminder(entry, light, hours, **kw):
    return entry.add(
        Reminder(name="replace lamp", subject_id=light.id, trigger=ReminderTrigger(kind=TriggerKind.OPERATING_HOURS, hours_threshold=hours), **kw)
    )


def test_an_hours_reminder_needs_a_positive_threshold_and_a_lamp():
    with pytest.raises(ValidationFailed):
        Reminder(name="r", subject_id="x", trigger=ReminderTrigger(kind=TriggerKind.OPERATING_HOURS, hours_threshold=0)).validate()
    with pytest.raises(ValidationFailed) as error:
        Reminder(name="r", trigger=ReminderTrigger(kind=TriggerKind.OPERATING_HOURS, hours_threshold=10)).validate()
    assert error.value.translation_key == "hours_reminder_needs_lamp"


def test_the_hours_reminder_is_due_when_the_lamp_ran_the_hours_and_done_starts_over():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    module = ALL_MODULES["F"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    light = entry.add(GrowLight(name="L"))
    reminder = _reminder(entry, light, 1000.0)
    result = module.list_due(T0)  # not counted yet: unknown, named, not due
    assert result.value == () and any(a.key == "reminders.lamp_hours_unknown" for a in result.assumptions)
    entry.update(dataclasses.replace(light, operating_hours=999.0))
    assert module.list_due(T0).value == ()
    entry.update(dataclasses.replace(entry.get(GrowLight, light.id), operating_hours=1000.5))
    due = module.list_due(T0)
    assert [d.reminder_id for d in due.value] == [reminder.id] and due.value[0].due_since == T0
    done = module.mark_done(reminder.id, T0)
    stored = entry.get(Reminder, reminder.id)
    assert done.value == T0 and stored.hours_at_done == 1000.5 and stored.last_done == T0
    assert module.list_due(T0).value == ()
    entry.update(dataclasses.replace(entry.get(GrowLight, light.id), operating_hours=2000.5))
    assert [d.reminder_id for d in module.list_due(T0).value] == [reminder.id]


def test_mark_done_of_an_hours_reminder_needs_counted_hours():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    module = ALL_MODULES["F"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    light = entry.add(GrowLight(name="L"))
    reminder = _reminder(entry, light, 100.0)
    assert module.mark_done(reminder.id, T0).status is ResultStatus.UNKNOWN
    assert entry.get(Reminder, reminder.id).hours_at_done is None


def test_the_automatic_reminders_derive_an_occurrence_for_a_due_hours_reminder_once_per_round():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    entry.add(Greenhouse(name="Main house"))
    light = entry.add(GrowLight(name="L", operating_hours=1200.0, operating_hours_since=T0))
    reminder = _reminder(entry, light, 1000.0, notify_target="notify.me")
    occurrences = _derive(entry, glob)
    mine = [o for o in occurrences if o.reminder_id == reminder.id]
    assert len(mine) == 1 and mine[0].own_targets == ("notify.me",) and mine[0].key.endswith(":hours:0")
    entry.update(dataclasses.replace(entry.get(Reminder, reminder.id), hours_at_done=1200.0))
    assert [o for o in _derive(entry, glob) if o.reminder_id == reminder.id] == []


def _derive(entry, glob):
    house = entry.list(Greenhouse)[0]
    return auto.derive(entry, glob, house.id, T0, UTC, auto.Measured(), "ABCDEFGIJKL").occurrences

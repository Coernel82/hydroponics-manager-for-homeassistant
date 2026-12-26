"""Stage PR (planning remainders): oversupply with wanted surplus and other crops, backward planning with an own
propagation phase, season mode setpoints, planting windows from the climate check, reminder escalation and editing."""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from custom_components.hydroponics_manager.core.automation import Measured, derive, plan
from custom_components.hydroponics_manager.core.climate_check import BORDERLINE, OK, TOO_COLD, UNKNOWN, ClimateMonth, ClimateWindows
from custom_components.hydroponics_manager.core.crop_values import effective_crop
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.automation import AutomationSettings
from custom_components.hydroponics_manager.core.model.crops import Crop, CropGroup, DemandUnit, LightClass, SeasonalConditions, TimeReference
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse, SeasonMode
from custom_components.hydroponics_manager.core.model.household import Demand, DemandPurpose, Household, SupplyTarget
from custom_components.hydroponics_manager.core.model.planting import Planting
from custom_components.hydroponics_manager.core.model.reminder import EscalationStep, Reminder, ReminderTrigger, TriggerKind
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.modules.c_season_climate import compare_air_temperature
from custom_components.hydroponics_manager.core.modules.f_reminders import edited_reminder
from custom_components.hydroponics_manager.core.planting_plan import propagation_days
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.status import ResultStatus

FIRST = datetime(2026, 6, 1, tzinfo=UTC)
NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
TZ = timezone(timedelta(hours=2))


def _module(code, entry, glob):
    return ALL_MODULES[code](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))


# ---- 1. oversupply: wanted surplus and other crops ------------------------------------------------------------------

def _oversupplied(*, purpose=None, wanted_amount=None):
    """Basil planted for 2 x its yearly target, a second crop (mint) with unmet demand."""
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    basil = glob.add(Crop(name="Basil", scientific_name="Ocimum basilicum", group=CropGroup.HERB, expected_yield_per_plant=1.0,
                          harvest_duration_days=10.0, light_class=LightClass.MEDIUM))
    mint = glob.add(Crop(name="Mint", scientific_name="Mentha spicata", group=CropGroup.HERB, light_class=LightClass.LOW))
    tall = glob.add(Crop(name="Tall", scientific_name="Tallus altus", group=CropGroup.HERB, light_class=LightClass.HIGH))
    glob.add(Household(person_count=1.0))
    glob.add(SupplyTarget(name="Basil", crop_id=basil.id, amount_per_week=7.0, unit=DemandUnit.KG, surplus_tolerance=0.0, months=(6,)))
    glob.add(Demand(crop_id=mint.id, amount_per_person_per_week=7.0, unit=DemandUnit.KG, months=(6,)))  # unmet: nothing planted
    glob.add(Demand(crop_id=tall.id, amount_per_person_per_week=3.5, unit=DemandUnit.KG, months=(6,)))
    if purpose is not None:
        glob.add(Demand(name="Pesto", crop_id=basil.id, amount_per_person_per_week=wanted_amount, unit=DemandUnit.KG, months=(6,),
                        purpose=purpose))
    # June has 30 days = 30/7 weeks -> limit 30 kg; 60 plants x 1 kg = 60 kg in June
    entry.add(Planting(crop_id=basil.id, plant_count=60, planned_first_harvest=FIRST))
    return _module("B", entry, glob), basil, mint, tall


def test_oversupply_warns_and_names_other_crops_with_unmet_demand():
    module, basil, mint, tall = _oversupplied()
    result = module.oversupply_warnings(2026)
    assert result.status is ResultStatus.ESTIMATED
    [warning] = result.value
    assert warning.expected_kg == pytest.approx(60.0) and warning.wanted_kg == 0.0
    names = [o.crop_name for o in warning.alternatives]
    assert names == ["Mint", "Tall"]  # most uncovered demand first; the oversupplied crop itself is never proposed
    assert warning.alternatives[0].fits_size is None  # no slot: unknown, not "fits"
    assert any(getattr(a, "key", "") == "planning.other_crop_proposal" for a in result.assumptions)


def test_a_wanted_surplus_for_preserving_is_labelled_not_warned():
    # 30 kg limit; wanted 40 kg (1 person x 40/30*7 kg/week over the 30 days of June... computed: amount x 30/7)
    module, basil, *_ = _oversupplied(purpose=DemandPurpose.PRESERVING, wanted_amount=10.5)  # 10.5 x 30/7 = 45 kg wanted
    result = module.oversupply_warnings(2026)
    assert result.value == ()  # 60 <= 30 + 45
    assert any(getattr(a, "key", "") == "planning.oversupply_wanted_surplus" for a in result.assumptions)


def test_a_surplus_above_the_wanted_one_still_warns_and_fresh_use_does_not_excuse():
    module, *_ = _oversupplied(purpose=DemandPurpose.SHARING, wanted_amount=3.5)  # 15 kg wanted: 60 > 30 + 15
    [warning] = module.oversupply_warnings(2026).value
    assert warning.wanted_kg == pytest.approx(15.0)
    module, *_ = _oversupplied(purpose=DemandPurpose.FRESH_USE, wanted_amount=10.5)
    assert len(module.oversupply_warnings(2026).value) == 1


def test_wanted_surplus_without_household_is_not_counted_and_named():
    module, basil, *_ = _oversupplied(purpose=DemandPurpose.PRESERVING, wanted_amount=10.5)
    glob = module.context.global_repository
    for household in list(glob.list(Household)):
        glob.archive(Household, household.id)
    result = module.oversupply_warnings(2026)
    assert len(result.value) == 1
    assert any(getattr(a, "key", "") == "planning.wanted_surplus_needs_household" for a in result.assumptions)


def test_check_planting_labels_and_proposes_with_the_codes_kept():
    from custom_components.hydroponics_manager.core.model.container import Slot, Spot

    module, basil, mint, tall = _oversupplied()
    entry = module.context.repository
    spot = entry.add(Spot(name="Tower"))
    slot = entry.add(Slot(spot_id=spot.id))
    result = module.check_planting(basil.id, slot.id, FIRST, plant_count=10, start_event=None)
    codes = list(result.value.warnings)
    assert any(c.startswith("oversupply:") for c in codes)  # the existing code programs read
    others = [c for c in codes if c.startswith("oversupply_other_crop:")]
    assert [c.split(":")[2] for c in others] == [mint.id]  # "Tall" needs more light than the planned medium crop: dropped
    assert any(getattr(a, "key", "") == "planning.other_crop_fit_checked_where_known" for a in result.assumptions)


def test_check_planting_marks_a_wanted_surplus_with_its_own_code():
    from custom_components.hydroponics_manager.core.model.container import Slot, Spot

    module, basil, *_ = _oversupplied(purpose=DemandPurpose.PRESERVING, wanted_amount=10.5)
    entry = module.context.repository
    slot = entry.add(Slot(spot_id=entry.add(Spot(name="Tower")).id))
    codes = module.check_planting(basil.id, slot.id, FIRST, plant_count=10, start_event=None).value.warnings
    assert not any(c.startswith("oversupply:") for c in codes)
    assert any(c.startswith("oversupply_wanted:") for c in codes)


def test_the_sharing_purpose_exists_and_round_trips():
    demand = Demand(crop_id="crop:x", purpose=DemandPurpose.SHARING)
    assert from_dict(Demand, to_dict(demand)).purpose is DemandPurpose.SHARING


# ---- 2. backward planning with an own propagation phase -------------------------------------------------------------

def _crop_world(**crop):
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    found = glob.add(Crop(name="Chili", scientific_name="Capsicum annuum", harvest_begin_day=120.0, **crop))
    return _module("B", entry, glob), glob, found


def test_backward_planning_has_no_transplant_date_without_a_propagation_phase():
    module, _glob, crop = _crop_world()
    result = module.plan_backwards(crop.id, date(2026, 8, 3))
    assert result.value.sow_date == date(2026, 4, 5) and result.value.transplant_date is None
    assert any(getattr(a, "key", "") == "planning.transplant_unknown_no_propagation" for a in result.assumptions)


def test_an_own_propagation_phase_gives_the_transplant_date():
    module, glob, crop = _crop_world(user_propagation_days=42.0, user_propagation_reference=TimeReference.SOWING)
    result = module.plan_backwards(crop.id, date(2026, 8, 3))
    assert result.value.sow_date == date(2026, 4, 5)
    assert result.value.transplant_date == date(2026, 4, 5) + timedelta(days=42)
    assert any(getattr(a, "key", "") == "planning.transplant_from_own_propagation" for a in result.assumptions)
    # the effective crop shows the own phase, the stored crop (and so every registry value) is untouched
    effective = effective_crop(glob, crop).crop
    assert [(p.key, p.duration_days, p.time_reference) for p in effective.phases] == [("propagation", 42.0, TimeReference.SOWING)]
    assert propagation_days(effective) == 42.0


def test_a_propagation_counted_from_germination_leaves_the_transplant_date_unknown():
    module, _glob, crop = _crop_world(user_propagation_days=30.0, user_propagation_reference=TimeReference.GERMINATION)
    result = module.plan_backwards(crop.id, date(2026, 8, 3))
    assert result.value.transplant_date is None
    assert any(getattr(a, "key", "") == "planning.transplant_unknown_from_germination" for a in result.assumptions)


def test_an_own_propagation_cannot_count_from_transplanting_or_be_negative():
    with pytest.raises(ValidationFailed):
        Crop(scientific_name="X y", user_propagation_days=5.0, user_propagation_reference=TimeReference.TRANSPLANTING).validate()
    with pytest.raises(ValidationFailed):
        Crop(scientific_name="X y", user_propagation_days=0.0).validate()


def test_the_own_crop_values_survive_a_round_trip_and_default_to_not_set():
    plain = Crop(scientific_name="X y")
    assert (plain.user_name_de, plain.user_name_en, plain.user_propagation_days, plain.user_propagation_reference) == ("", "", None, None)
    crop = Crop(scientific_name="X y", user_name_de="Chili", user_name_en="Chilli", user_propagation_days=21.0,
                user_propagation_reference=TimeReference.GERMINATION)
    again = from_dict(Crop, to_dict(crop))
    assert (again.user_name_de, again.user_name_en, again.user_propagation_days, again.user_propagation_reference) == (
        "Chili", "Chilli", 21.0, TimeReference.GERMINATION)


# ---- 3. season mode setpoints ---------------------------------------------------------------------------------------

def test_setpoints_are_none_by_default_and_shipped_presets_state_none():
    from custom_components.hydroponics_manager.core.presets.loader import load_presets

    for mode in load_presets()["season_modes"]:
        assert (mode.air_temperature_min, mode.air_temperature_max, mode.light_hours_target, mode.ventilation_note) == (None, None, None, "")


def test_season_mode_setpoints_validate_and_round_trip():
    mode = SeasonMode(name="Cold frame", air_temperature_min=5.0, air_temperature_max=25.0, light_hours_target=12.0,
                      ventilation_note="open the vents above 22", custom=True, from_preset="preset:season_main")
    mode.validate()
    assert from_dict(SeasonMode, to_dict(mode)).ventilation_note == "open the vents above 22"
    with pytest.raises(ValidationFailed):
        SeasonMode(air_temperature_min=30.0, air_temperature_max=10.0).validate()
    with pytest.raises(ValidationFailed):
        SeasonMode(light_hours_target=25.0).validate()


@pytest.mark.parametrize(
    ("measured", "status"), [(3.0, "below"), (5.0, "ok"), (15.0, "ok"), (25.0, "ok"), (25.1, "above"), (None, "unknown")]
)
def test_the_measured_air_temperature_is_compared_with_the_setpoints(measured, status):
    mode = SeasonMode(name="M", air_temperature_min=5.0, air_temperature_max=25.0)
    comparison = compare_air_temperature(mode, measured)
    assert comparison.status == status
    if status == "unknown":
        assert comparison.causes


def test_one_sided_setpoints_and_missing_setpoints():
    assert compare_air_temperature(SeasonMode(name="M", air_temperature_min=5.0), 40.0).status == "ok"
    assert compare_air_temperature(SeasonMode(name="M", air_temperature_max=25.0), -5.0).status == "ok"
    assert compare_air_temperature(SeasonMode(name="M"), 20.0).status == "unknown"  # no setpoint: unknown, never ok
    assert compare_air_temperature(None, 20.0).status == "unknown"


# ---- 4. planting windows from the climate check ---------------------------------------------------------------------

def _season_world(months=()):
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    greenhouse = entry.add(Greenhouse(name="GH"))
    crop = glob.add(Crop(scientific_name="Capsicum annuum", seasonal=SeasonalConditions(suitable_months=months)))
    return _module("C", entry, glob), greenhouse, crop


def _climate(crop_id, statuses, **kwargs):
    months = tuple(ClimateMonth(m, date(2026, m, 1), s) for m, s in statuses.items())
    return ClimateWindows(crop_id, months, date(2026, 1, 1), OK, reference=f"climate_check:{crop_id}", **kwargs)


def test_a_crop_without_months_gets_a_window_derived_from_the_climate_check():
    module, greenhouse, crop = _season_world()
    climate = _climate(crop.id, {3: TOO_COLD, 4: BORDERLINE, 5: OK, 6: OK, 7: UNKNOWN}, earliest=date(2026, 4, 20))
    result = module.planting_windows(crop.id, greenhouse.id, climate)
    assert result.status is ResultStatus.ESTIMATED
    assert [(w.month, w.suitable, w.basis, w.reference) for w in result.value] == [
        (3, False, "climate", climate.reference), (4, True, "climate", climate.reference),
        (5, True, "climate", climate.reference), (6, True, "climate", climate.reference),
    ]  # July is not decided: it stays out of the list instead of being read as suitable
    keys = [getattr(a, "key", "") for a in result.assumptions]
    assert "season.window_derived_from_climate" in keys and "season.window_earliest_unheated" in keys
    assert "season.window_borderline_months" in keys


def test_entered_months_stay_the_window_and_carry_the_climate_status_beside():
    module, greenhouse, crop = _season_world(months=(5, 6))
    result = module.planting_windows(crop.id, greenhouse.id, _climate(crop.id, {5: OK, 6: TOO_COLD}))
    by_month = {w.month: w for w in result.value}
    assert [m for m, w in by_month.items() if w.suitable] == [5, 6]
    assert by_month[6].climate_status == TOO_COLD and by_month[6].basis == "planting_months"
    assert by_month[1].climate_status is None


def test_without_months_and_without_a_decision_the_window_is_unknown():
    module, greenhouse, crop = _season_world()
    assert module.planting_windows(crop.id, greenhouse.id).status is ResultStatus.UNKNOWN
    undecided = module.planting_windows(crop.id, greenhouse.id, _climate(crop.id, {3: UNKNOWN}, causes=("no outside temperatures",)))
    assert undecided.status is ResultStatus.UNKNOWN and undecided.causes


# ---- 5. reminders: escalation steps and editing ---------------------------------------------------------------------

def _interval_reminder(entry, **kwargs):
    return entry.add(Reminder(name="Clean filter", trigger=ReminderTrigger(kind=TriggerKind.INTERVAL, interval_days=14), **kwargs))


def test_escalation_steps_are_entered_in_days_and_stored_in_hours():
    entry = Repository(ENTRY_KINDS)
    reminder = _interval_reminder(entry, next_due=NOW)
    edited = edited_reminder(reminder, escalation=[(1, "notify.partner"), (3, "notify.neighbour")])
    assert [(s.after_hours, s.recipient) for s in edited.escalation] == [(24.0, "notify.partner"), (72.0, "notify.neighbour")]
    assert edited.escalation[1].after_days == 3.0
    with pytest.raises(ValidationFailed):
        edited_reminder(reminder, escalation=[(3, "a"), (1, "b")])  # not ascending
    with pytest.raises(ValidationFailed):
        edited_reminder(reminder, escalation=[(0, "a")])
    with pytest.raises(ValidationFailed):
        edited_reminder(reminder, escalation=[(1, " ")])
    assert edited_reminder(edited, escalation=[]).escalation == ()


def test_update_changes_interval_title_targets_and_keeps_the_rest():
    entry = Repository(ENTRY_KINDS)
    done = NOW - timedelta(days=3)
    reminder = _interval_reminder(entry, last_done=done, next_due=done + timedelta(days=14), notify_target="notify.me")
    edited = edited_reminder(reminder, name="Filter", interval_days=7)
    assert (edited.name, edited.trigger.interval_days, edited.notify_target) == ("Filter", 7, "notify.me")
    assert edited.next_due == done + timedelta(days=7)  # the derived due time follows the new interval
    explicit = edited_reminder(reminder, interval_days=7, next_due=NOW)
    assert explicit.next_due == NOW
    pending = _interval_reminder(entry, next_due=NOW)  # never done: the due time is the user's and stays
    assert edited_reminder(pending, interval_days=7).next_due == NOW
    assert edited_reminder(reminder, clear=("notify_target",)).notify_target is None
    assert edited_reminder(reminder, notify_target="notify.other", todo_entity_id="todo.garden").todo_entity_id == "todo.garden"


def test_update_refuses_fields_of_another_kind_and_bad_values():
    entry = Repository(ENTRY_KINDS)
    reminder = _interval_reminder(entry, next_due=NOW)
    with pytest.raises(ValidationFailed):
        edited_reminder(reminder, hours_threshold=100.0)
    with pytest.raises(ValidationFailed):
        edited_reminder(reminder, interval_days=0)
    with pytest.raises(ValidationFailed):
        edited_reminder(reminder, clear=("name",))
    hours = entry.add(Reminder(name="Lamp", subject_id="light:1", trigger=ReminderTrigger(kind=TriggerKind.OPERATING_HOURS, hours_threshold=500)))
    assert edited_reminder(hours, hours_threshold=800.0).trigger.hours_threshold == 800.0
    with pytest.raises(ValidationFailed):
        edited_reminder(hours, interval_days=7)


def _run(entry, glob, settings, now):
    house = next(iter(entry.list(Greenhouse)))
    return plan(derive(entry, glob, house.id, now, TZ, Measured(), "ABCDEFGIJKL"), settings, {}, now, TZ)


def test_the_scheduler_escalates_an_overdue_reminder_and_respects_quiet_hours():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    entry.add(Greenhouse(name="Main house"))
    due = NOW - timedelta(hours=2)
    reminder = _interval_reminder(entry, next_due=due, notify_target="notify.me")
    entry.update(edited_reminder(reminder, escalation=[(1, "notify.partner")]))
    open_hours = AutomationSettings(enabled=True, default_channels=("notify.x",), quiet_start="00:00", quiet_end="00:00")
    first = _run(entry, glob, open_hours, NOW)
    assert [(d.level, d.targets) for d in first.deliveries] == [(0, ("notify.me",))]  # one day not passed yet
    later = NOW + timedelta(days=1)
    escalated = _run(entry, glob, open_hours, later)
    assert [(d.message_key, d.level, d.targets) for d in escalated.deliveries] == [
        ("reminder_escalated", 1, ("notify.me", "notify.partner"))]
    quiet = AutomationSettings(enabled=True, default_channels=("notify.x",), quiet_start="13:00", quiet_end="17:00")
    held = _run(entry, glob, quiet, later)  # 14:00 local: quiet hours hold the escalation back
    assert held.deliveries == () and [r.status for r in held.rows] == ["quiet_hours"]

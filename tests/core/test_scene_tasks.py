"""Scene: the current phase of a slot and the tasks that are due now (pins on slots, spots and the house)."""

from datetime import UTC, datetime, timedelta

from custom_components.hydroponics_manager.core.model.assistant import AssistantPlan, PlanItem, PlanSet, SlotBooking
from custom_components.hydroponics_manager.core.model.crops import Crop
from custom_components.hydroponics_manager.core.model.planting import (
    Occupancy,
    Planting,
    PlantingEvent,
    PlantingEventKind,
    PlantingStatus,
)
from custom_components.hydroponics_manager.core.model.reminder import Reminder, ReminderTrigger, TriggerKind
from custom_components.hydroponics_manager.core.serde import to_dict
from custom_components.hydroponics_manager.core.status import ResultStatus

from test_stage_w3a import NOW, _scene, _world

DAY = timedelta(days=1)


def _interval(name: str, subject: str | None, due: datetime) -> Reminder:
    return Reminder(name=name, subject_id=subject, trigger=ReminderTrigger(kind=TriggerKind.INTERVAL, interval_days=7.0), next_due=due)


def _tasks(items):
    return {t.id: t for t in items}


def test_phase_id_is_the_last_phase_change_up_to_now():
    entry, glob, gh, slots, _things = _world()
    crop = glob.add(Crop(name="Herb", scientific_name="H"))
    slot = slots["B1"][0]
    planting = entry.add(Planting(crop_id=crop.id, status=PlantingStatus.ACTIVE))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - 30 * DAY))
    for days, phase in ((-20, "seedling"), (-5, "vegetative"), (+5, "flowering")):
        entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.PHASE_CHANGE, time=NOW + days * DAY, phase_id=phase))
    scene = _scene(entry, glob, gh).value
    by_id = {s.id: s for s in scene.slots}
    assert by_id[slot.id].phase_id == "vegetative"
    assert all(s.phase_id is None for s in scene.slots if s.id != slot.id)


def test_interval_reminder_of_a_planting_sits_on_its_slot_and_future_ones_are_absent():
    entry, glob, gh, slots, _things = _world()
    crop = glob.add(Crop(name="Herb", scientific_name="H"))
    slot = slots["B1"][0]
    planting = entry.add(Planting(crop_id=crop.id, status=PlantingStatus.ACTIVE))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - DAY))
    due = entry.add(_interval("Water", planting.id, NOW - DAY))
    entry.add(_interval("Later", planting.id, NOW + DAY))
    scene = _scene(entry, glob, gh).value
    row = next(s for s in scene.slots if s.id == slot.id)
    assert [(t.id, t.kind, t.reminder_id, t.name, t.planting_id) for t in row.tasks] == [
        (f"reminder:{due.id}", "reminder", due.id, "Water", None)
    ]
    assert row.tasks[0].due == NOW - DAY
    assert not scene.tasks and all(not s.tasks for s in scene.spots)
    assert all(not s.tasks for s in scene.slots if s.id != slot.id)
    assert to_dict(scene)["slots"][0]["tasks"] is not None and "phase_id" in to_dict(scene)["slots"][0]
    assert to_dict(row)["tasks"][0]["due"] == (NOW - DAY).isoformat()


def test_reminder_of_a_circuit_sits_on_its_spots_and_one_without_subject_in_the_house():
    entry, glob, gh, _slots, things = _world()
    circuit = entry.add(_interval("Rinse", things["circuit"].id, NOW - DAY))
    house = entry.add(_interval("Clean", None, NOW - 2 * DAY))
    lamp = entry.add(_interval("Wipe", things["lamp"].id, NOW - DAY))
    scene = _scene(entry, glob, gh).value
    tower = next(s for s in scene.spots if s.id == things["spot"].id)
    pail = next(s for s in scene.spots if s.id == things["pail"].id)
    assert [t.reminder_id for t in tower.tasks] == [circuit.id, lamp.id] or {t.reminder_id for t in tower.tasks} == {circuit.id, lamp.id}
    assert not pail.tasks
    assert [(t.reminder_id, t.name) for t in scene.tasks] == [(house.id, "Clean")]
    assert scene.tasks[0].planting_id is None


def test_confirm_start_of_a_passed_planned_planting_sits_on_its_slot():
    entry, glob, gh, slots, _things = _world()
    crop = glob.add(Crop(name="Herb", scientific_name="H"))
    slot = slots["B1"][0]
    planting = entry.add(Planting(crop_id=crop.id, status=PlantingStatus.PLANNED))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=NOW - DAY))
    scene = _scene(entry, glob, gh).value
    row = next(s for s in scene.slots if s.id == slot.id)
    task = _tasks(row.tasks)[f"confirm_start:{planting.id}"]
    assert (task.kind, task.planting_id, task.reminder_id, task.due) == ("confirm_start", planting.id, None, NOW - DAY)


def test_due_plan_booking_sits_on_its_slot_and_a_later_one_does_not():
    entry, glob, gh, slots, _things = _world()
    crop = glob.add(Crop(name="Herb", scientific_name="H"))
    due_slot, later_slot = slots["B1"][0], slots["T1"][0]
    start = NOW - DAY
    bookings = (SlotBooking(entry_id="e1", slot_id=due_slot.id, planting_id=None),)
    later = (SlotBooking(entry_id="e1", slot_id=later_slot.id, planting_id=None),)
    glob.add(AssistantPlan(items=(PlanItem(wish_id="w", crop_id=crop.id, sets=(
        PlanSet(index=0, start=start, bookings=bookings), PlanSet(index=1, start=NOW + DAY, bookings=later),
    )),)))
    result = _scene(entry, glob, gh)
    assert result.status is ResultStatus.ESTIMATED
    by_id = {s.id: s for s in result.value.slots}
    assert [(t.id, t.kind, t.due) for t in by_id[due_slot.id].tasks] == [(f"plan_booking:{due_slot.id}", "plan_booking", start)]
    assert not by_id[later_slot.id].tasks


def test_reminder_of_a_planting_elsewhere_is_dropped():
    entry, glob, gh, _slots, _things = _world()
    crop = glob.add(Crop(name="Herb", scientific_name="H"))
    elsewhere = entry.add(Planting(crop_id=crop.id, status=PlantingStatus.ACTIVE))  # no slot in this greenhouse
    entry.add(_interval("Elsewhere", elsewhere.id, NOW - DAY))
    scene = _scene(entry, glob, gh).value
    assert not scene.tasks and all(not s.tasks for s in scene.slots) and all(not s.tasks for s in scene.spots)


def test_planting_row_carries_the_planned_first_harvest_and_whether_it_was_harvested_by_the_scene_time():
    from custom_components.hydroponics_manager.core.model.planting import Harvest

    entry, glob, gh, slots, _things = _world()
    crop = glob.add(Crop(name="Herb", scientific_name="H"))
    a, b = slots["T1"][0], slots["B1"][0]
    first = entry.add(Planting(crop_id=crop.id, status=PlantingStatus.ACTIVE, planned_first_harvest=NOW + 3 * DAY))
    second = entry.add(Planting(crop_id=crop.id, status=PlantingStatus.ACTIVE))
    entry.add_occupancy(Occupancy(slot_id=a.id, planting_id=first.id, start=NOW - 10 * DAY))
    entry.add_occupancy(Occupancy(slot_id=b.id, planting_id=second.id, start=NOW - 10 * DAY))
    entry.add(Harvest(planting_id=second.id, time=NOW - DAY, weight_kg=0.1))
    entry.add(Harvest(planting_id=first.id, time=NOW + DAY, weight_kg=0.1))  # after the scene's time: not yet harvested
    by_id = {s.id: s for s in _scene(entry, glob, gh).value.slots}
    assert by_id[a.id].planting.planned_first_harvest == NOW + 3 * DAY
    assert by_id[a.id].planting.harvested is False
    assert by_id[b.id].planting.planned_first_harvest is None
    assert by_id[b.id].planting.harvested is True

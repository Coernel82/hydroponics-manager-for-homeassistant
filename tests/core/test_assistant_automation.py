"""Stage W2-B (core part): the steps of the planting assistant's plan as occurrences of the automatic reminders.

Dated, open steps of the sets booked in an entry become ``assistant_step`` occurrences (key with the plan, the step and
its day); ticking one confirms the step; the planned steps and phase care tasks of the plan's own plantings are left
out (developer decision 104), and come back for a planting that is not the plan's.
"""

from __future__ import annotations

from datetime import UTC, datetime

from custom_components.hydroponics_manager.core import task_list as tasks
from custom_components.hydroponics_manager.core.assistant import accept_plan, propose_plan, save_wish
from custom_components.hydroponics_manager.core.automation import KIND_MODULES, Measured, derive
from custom_components.hydroponics_manager.core.automation_defaults import LEAD_DAYS
from custom_components.hydroponics_manager.core.model.automation import AutomationKind
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.household import DemandOrigin
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting, PlantingEventKind, PlantingStatus

from assistant_fixtures import ENTRY, NOW, STRAWBERRY, TOMATO, facility, global_repo

ALL = "ABCDEFGIJKL"
MARCH = datetime(2027, 3, 1, 9, 0, tzinfo=UTC)


def _accepted():
    glob = global_repo(persons=3)
    entry = facility(glob, towers=1, buckets=6)
    save_wish(glob, STRAWBERRY, (5, 6, 7, 8, 9), 0.0629, heated=False, origin=DemandOrigin.RULE_OF_THUMB)
    save_wish(glob, TOMATO, (6, 7, 8, 9), 0.529, heated=False, origin=DemandOrigin.RULE_OF_THUMB)
    proposal = propose_plan(glob, {ENTRY: entry}, NOW).value
    plan = accept_plan(glob, {ENTRY: entry}, proposal, NOW)
    house = next(iter(entry.list(Greenhouse)))
    return glob, entry, plan, house


def test_kind_is_registered_with_module_and_lead() -> None:
    assert KIND_MODULES[AutomationKind.ASSISTANT_STEP] == "B"
    assert LEAD_DAYS[AutomationKind.ASSISTANT_STEP] == 0.0


def test_due_steps_become_occurrences_and_replace_planned_steps() -> None:
    glob, entry, plan, house = _accepted()
    derived = derive(entry, glob, house.id, MARCH, UTC, Measured(), ALL, entry_id=ENTRY, household={ENTRY: entry})
    steps = [o for o in derived.occurrences if o.kind == AutomationKind.ASSISTANT_STEP]
    assert steps and all(o.key.startswith(f"assistant_step:{plan.id}:") and o.data["plan_id"] == plan.id for o in steps)
    assert all(o.due is not None and o.message_key.startswith("auto_assistant_") for o in steps)
    starts = [o for o in steps if o.subject_id.endswith("/start")]
    assert {o.message_key for o in starts} <= {"auto_assistant_plant", "auto_assistant_sow_slot"} and starts
    assert all(tasks.tick_action(o) == tasks.TICK_CONFIRM_STEP for o in steps)
    # decision 104: the plan's plantings give no planned step (confirm start, sowing ...) and no phase care task
    ours = {p.id for p in entry.list(Planting)}
    assert not any(o.kind in (AutomationKind.PLANNED_STEP, AutomationKind.PHASE_CARE) and o.subject_id in ours for o in derived.occurrences)
    items = tasks.open_tasks(derived, None, MARCH, None)
    assert {i.uid for i in items} >= {o.key for o in steps if o.due <= MARCH}


def test_other_entries_and_missing_household() -> None:
    glob, entry, _plan, house = _accepted()
    other = derive(entry, glob, house.id, MARCH, UTC, Measured(), ALL, entry_id="another", household={ENTRY: entry, "another": entry})
    assert not any(o.kind == AutomationKind.ASSISTANT_STEP for o in other.occurrences)  # no set is booked in "another"
    blind = derive(entry, glob, house.id, MARCH, UTC, Measured(), ALL)
    assert not any(o.kind == AutomationKind.ASSISTANT_STEP for o in blind.occurrences)
    assert any("household entries are not given" in n for n in blind.notes)
    off = derive(entry, glob, house.id, MARCH, UTC, Measured(), "ACDEFGIJKL", entry_id=ENTRY, household={ENTRY: entry})
    assert not any(o.kind == AutomationKind.ASSISTANT_STEP for o in off.occurrences)  # module B off


def test_a_planting_outside_the_plan_keeps_its_planned_steps() -> None:
    glob, entry, _plan, house = _accepted()
    taken = {o.slot_id for o in entry.list(Occupancy)}
    from custom_components.hydroponics_manager.core.model.container import Slot

    free = next(s for s in entry.list(Slot) if s.id not in taken)
    start = datetime(2027, 2, 20, tzinfo=UTC)
    own = Planting(name="Own", crop_id=TOMATO, status=PlantingStatus.PLANNED, start_event=PlantingEventKind.TRANSPLANTING)
    entry.add_occupancy(Occupancy(slot_id=free.id, planting_id=own.id, start=start))
    entry.add(own)
    derived = derive(entry, glob, house.id, MARCH, UTC, Measured(), ALL, entry_id=ENTRY, household={ENTRY: entry})
    assert any(o.kind == AutomationKind.PLANNED_STEP and o.subject_id == own.id for o in derived.occurrences)

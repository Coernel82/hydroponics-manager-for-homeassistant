"""Module J "Bedienung und Planung im Voraus" (spec section 5, J). Stage: V1.

Partly filled (session 9): ``overview`` and ``upcoming_tasks`` aggregate stored data (spots, occupancy, watchdog results
of module G, reminders, planting dates); ``simulation_state`` reports a given simulation session. The harvest basket of
the week and the sandbox year follow in V2. Nothing here reports "no tasks" or "all green" for something that was not
computed: a missing part is ``None`` and named in the assumptions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from ..errors import DomainError
from ..model.assistant import AssistantPlan
from ..model.circuit import Circuit, PumpValve
from ..model.common import EventOrigin
from ..model.container import Slot, Spot
from ..model.greenhouse import Greenhouse
from ..model.planting import Harvest, Occupancy, Planting, PlantingEvent, PlantingEventKind, PlantingStatus
from ..model.reminder import Reminder, TriggerKind
from ..planting_plan import awaiting_confirmation, start_step
from ..simulation import SimulationSession
from ..status import Result, ResultStatus
from .b_planting_planning import PlantingPlanningModule
from .d_nutrient_tank import NutrientTankModule
from .base import FunctionModule, ModuleInfo, Stage
from .f_reminders import RemindersModule
from .g_monitoring_safety import MonitoringSafetyModule
from .i_evaluation_yield import EvaluationYieldModule
from ..nutrient_compromise import intolerance_notes
from ..texts import Note, note

#: Traffic light states of a circuit.
LIGHT_OK = "ok"
LIGHT_ALARM = "alarm"
LIGHT_UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class CircuitTrafficLight:
    """Traffic light of one circuit: ``ok`` (every irrigation check passed), ``alarm`` or ``unknown``."""

    circuit_id: str
    state: str
    escalation_level: int = 0


@dataclass(frozen=True, slots=True)
class Overview:
    """Content of the dashboard card: spots, occupancy, circuit lights, self-sufficiency, surplus warnings.

    ``self_sufficiency`` is the ACTUAL self-sufficiency of the calendar year in percent (module I), ``None`` while it
    cannot be computed. ``surplus_warnings`` is ``None`` while not computed. Neither is ever 0 or empty by default.
    """

    greenhouse_id: str
    spot_count: int
    occupied_slot_count: int
    circuits: tuple[CircuitTrafficLight, ...]
    self_sufficiency: float | None  # percent, 0..100
    surplus_warnings: tuple[str, ...] | None
    #: Empty slots kept free at ``when`` by the growth of a planting in their column; ``None`` while not computed.
    kept_free_slot_count: int | None = None
    #: Stage NC: the keyed warnings "the crop probably does not tolerate the nutrient solution of the circuit" of every circuit of
    #: the greenhouse (empty = none found; a circuit without crops or recipes adds nothing). A warning only, nothing is blocked.
    nutrient_warnings: tuple[Note, ...] = ()


@dataclass(frozen=True, slots=True)
class SimulationState:
    """State of the simulation mode (guiding principle 9)."""

    active: bool
    scenario_id: str | None


@dataclass(frozen=True, slots=True)
class UpcomingTask:
    """One of the next tasks; ``subject_id`` is the reminder or planting it belongs to."""

    task_id: str
    due: datetime
    title_key: str
    subject_id: str | None = None


class OperationPlanningModule(FunctionModule):
    """Dashboard overview, simulation state and the list of upcoming tasks."""

    info = ModuleInfo(
        code="J",
        key="operation_planning",
        stage=Stage.V1,
        operations=("overview", "simulation_state", "upcoming_tasks"),
    )

    def _greenhouse(self, greenhouse_id: str) -> Greenhouse | None:
        repo = self.context.repository
        if repo is None:
            return None
        try:
            record = repo.get(Greenhouse, greenhouse_id)
        except DomainError:
            return None
        return None if record.archived else record  # type: ignore[return-value]

    def _light(
        self, circuit_id: str, spot_ids: list[str], when: datetime
    ) -> tuple[CircuitTrafficLight, list[str]]:
        """Traffic light of a circuit from the irrigation checks of module G; unknown without a usable check."""
        if not spot_ids:
            return CircuitTrafficLight(circuit_id, LIGHT_UNKNOWN), [note("operation.circuit_no_valve_with_flow_check", circuit_id=circuit_id)]
        watchdog = MonitoringSafetyModule(self.context)
        notes: list[str] = []
        level, unknown = 0, 0
        for spot_id in spot_ids:
            result = watchdog.check_irrigation_flow(circuit_id, spot_id, when)
            if result.status not in (ResultStatus.VALID, ResultStatus.ESTIMATED) or result.value is None:
                unknown += 1
                notes.extend(note("operation.circuit_spot_cause", circuit_id=circuit_id, spot_id=spot_id, cause=c) for c in result.causes)
            else:
                level = max(level, result.value.escalation_level)
        if level > 0:
            return CircuitTrafficLight(circuit_id, LIGHT_ALARM, level), notes
        if unknown:
            return CircuitTrafficLight(circuit_id, LIGHT_UNKNOWN), notes
        return CircuitTrafficLight(circuit_id, LIGHT_OK), notes

    def overview(self, greenhouse_id: str, when: datetime) -> Result[Overview]:
        """Compute the dashboard-card overview of one greenhouse at ``when``.

        Spots and the slots occupied at ``when`` come from the stored data. The light of a circuit is ``alarm`` if an
        irrigation check of module G found missed cycles, ``ok`` only if every check of the circuit passed, and
        ``unknown`` otherwise (also without any check). The self-sufficiency is the actual one of the current year from
        module I (percent; ``None`` if it is unknown, the reason is named); the surplus warnings are the ``oversupply:<target>`` keys of module B for
        the current year, ``None`` if they cannot be computed (the reason is named), never an empty tuple by default.
        The current year and the days are those of the time zone ``when`` carries: the caller passes the local time.
        """
        repo = self.context.repository
        if repo is None or self._greenhouse(greenhouse_id) is None:
            return Result.unknown(note("facility.greenhouse_not_found", greenhouse_id=greenhouse_id))
        spots = [s for s in repo.list(Spot) if isinstance(s, Spot) and not s.archived and s.greenhouse_id == greenhouse_id]
        spot_ids = {s.id for s in spots}
        slot_ids = {s.id for s in repo.list(Slot) if isinstance(s, Slot) and not s.archived and s.spot_id in spot_ids}
        plantings = {p.id: p for p in repo.list(Planting) if isinstance(p, Planting)}
        occupied = {
            o.slot_id
            for o in repo.list(Occupancy)
            if isinstance(o, Occupancy)
            and o.slot_id in slot_ids
            and o.start is not None
            and o.start <= when
            and (o.end is None or when < o.end)
            and o.planting_id in plantings
            and plantings[o.planting_id].status is not PlantingStatus.CANCELLED
        }
        circuits = [
            c for c in repo.list(Circuit) if isinstance(c, Circuit) and not c.archived and c.greenhouse_id == greenhouse_id
        ]
        valves = [
            v for v in repo.list(PumpValve) if isinstance(v, PumpValve) and not v.archived and v.flow_check is not None
        ]
        lights: list[CircuitTrafficLight] = []
        notes: list[str] = []
        for circuit in sorted(circuits, key=lambda c: c.id):
            checked = sorted({sid for v in valves if v.circuit_id == circuit.id for sid in v.spot_ids})
            light, light_notes = self._light(circuit.id, checked, when)
            lights.append(light)
            notes.extend(light_notes)
        actual = EvaluationYieldModule(self.context).self_sufficiency_actual(when.year, None, None, when.tzinfo)
        self_sufficiency = actual.value.covered_fraction * 100 if actual.value is not None else None
        oversupply = PlantingPlanningModule(self.context).oversupply_warnings(when.year, when.tzinfo)
        surplus_warnings = (
            tuple(f"oversupply:{w.target_name}" for w in oversupply.value) if oversupply.value is not None else None
        )
        nutrient_warnings: list[Note] = []
        for circuit in sorted(circuits, key=lambda c: c.id):
            proposal = NutrientTankModule(self.context).propose_nutrient_recipe(circuit.id, when).value
            if proposal is not None and proposal.compromise is not None:
                nutrient_warnings.extend(intolerance_notes(proposal.compromise.intolerances, circuit.name or circuit.id))
        kept_free = PlantingPlanningModule(self.context).growth_blocked_slots(when)
        kept_free_count = len(kept_free.value) if kept_free.value is not None else None
        assumptions = [
            *(kept_free.assumptions if kept_free.value is not None else [note("operation.kept_free_levels_unknown", cause=c) for c in kept_free.causes]),
            *(
                [note("operation.surplus_warnings_are_supply_targets")]
                if surplus_warnings is not None
                else [note("operation.surplus_warnings_unknown", cause=c) for c in oversupply.causes]
            ),
            *([note("operation.self_sufficiency_is_actual_one")] if self_sufficiency is not None else []),
            *([note("operation.self_sufficiency_unknown", cause=c) for c in actual.causes] if self_sufficiency is None else []),
            *([note("operation.surplus_warnings_compare_household_wide")] if surplus_warnings is not None else []),
            note("reminders.circuit_light_ok_only_if"),
            *notes,
        ]
        return Result.estimated(
            Overview(greenhouse_id, len(spots), len(occupied), tuple(lights), self_sufficiency, surplus_warnings, kept_free_count, tuple(dict.fromkeys(nutrient_warnings))),
            assumptions,
        )

    def simulation_state(self, session: SimulationSession | None = None) -> Result[SimulationState]:
        """Report whether a simulation session is active and the scenario it ran last (stage C2; ``None`` before the first run).

        ``session`` is the simulation session of the installation, ``None`` if there is none. In simulation mode no
        control is issued (guiding principle 9); this module only reports.
        """
        if session is None:
            return Result.valid(SimulationState(active=False, scenario_id=None))
        return Result.valid(SimulationState(active=True, scenario_id=session.scenario_id))

    def upcoming_tasks(self, greenhouse_id: str, limit: int, now: datetime | None = None) -> Result[tuple[UpcomingTask, ...]]:
        """List the next tasks of a greenhouse, oldest due time first (overdue ones lead), at most ``limit``.

        Sources: interval reminders with a known due time, and the planned sowing, transplanting and first harvest of
        the plantings of the greenhouse that have not happened yet (no actual event of that kind, no harvest).
        With ``now``, a planned planting whose start has passed waits for confirmation (owner decision 2026-10-26): its
        start step (planned sowing or transplanting) is replaced by the task ``confirm_start``, due at the planned start.
        Phase and state reminders have no due time here and are not listed. Delivery is a separate step (module F).
        The plantings of the active plan of the planting assistant are left out: the plan's steps replace their planned
        steps (developer decision 104; the panel shows them in the planting assistant). After the plan is archived
        they are listed again.
        """
        if limit <= 0:
            return Result.unknown(note("reminders.limit_must_positive"))
        repo = self.context.repository
        if repo is None or self._greenhouse(greenhouse_id) is None:
            return Result.unknown(note("facility.greenhouse_not_found", greenhouse_id=greenhouse_id))
        tasks: list[UpcomingTask] = []
        skipped = 0
        for reminder in repo.list(Reminder):
            if not isinstance(reminder, Reminder) or reminder.archived or not reminder.enabled:
                continue
            due = RemindersModule.due_time(reminder) if reminder.trigger.kind is TriggerKind.INTERVAL else None
            if due is None:
                skipped += 1
                continue
            tasks.append(UpcomingTask(f"reminder:{reminder.id}", due, "reminder", reminder.id))
        spot_ids = {s.id for s in repo.list(Spot) if isinstance(s, Spot) and s.greenhouse_id == greenhouse_id}
        slot_ids = {s.id for s in repo.list(Slot) if isinstance(s, Slot) and s.spot_id in spot_ids}
        occupancies = [o for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.slot_id in slot_ids and o.start is not None]
        in_house = {o.planting_id for o in occupancies}
        events = [e for e in repo.list(PlantingEvent) if isinstance(e, PlantingEvent)]
        harvested = {h.planting_id for h in repo.list(Harvest) if isinstance(h, Harvest)}
        by_plan = self._plan_plantings()
        left_out = 0
        for planting in repo.list(Planting):
            if not isinstance(planting, Planting) or planting.archived or planting.id not in in_house:
                continue
            if planting.id in by_plan:
                left_out += 1
                continue
            if planting.status in (PlantingStatus.CANCELLED, PlantingStatus.ENDED):
                continue
            start = min((o.start for o in occupancies if o.planting_id == planting.id), default=None)  # type: ignore[type-var]
            awaiting = now is not None and awaiting_confirmation(planting, start, now)
            replaced = start_step(planting) if awaiting else None
            done = {e.kind for e in events if e.planting_id == planting.id and e.origin is EventOrigin.ACTUAL}
            steps = (
                (PlantingEventKind.SOWING, planting.planned_sowing, "planned_sowing"),
                (PlantingEventKind.TRANSPLANTING, planting.planned_transplanting, "planned_transplanting"),
            )
            for kind, planned, key in steps:
                if planned is not None and kind not in done and key != replaced:
                    tasks.append(UpcomingTask(f"{key}:{planting.id}", planned, key, planting.id))
            if awaiting:
                tasks.append(UpcomingTask(f"confirm_start:{planting.id}", start, "confirm_start", planting.id))  # type: ignore[arg-type]
            first_harvest = planting.planned_first_harvest
            if first_harvest is not None and planting.id not in harvested:
                tasks.append(UpcomingTask(f"first_harvest:{planting.id}", first_harvest, "first_harvest", planting.id))
        tasks.sort(key=lambda t: (t.due, t.task_id))
        assumptions = [note("reminders.planned_step_counts_as_done")]
        if now is not None:
            assumptions.append(note("reminders.planned_planting_whose_start_has"))
        if skipped:
            assumptions.append(
                note("reminders.enabled_reminders_have_no_due", skipped=skipped)
            )
        if left_out:
            assumptions.append(note("reminders.steps_plantings_planting_assistant_s"))
        return Result.estimated(tuple(tasks[:limit]), assumptions)

    def _plan_plantings(self) -> set[str]:
        """Ids of the plantings booked by the active (not archived) plan of the planting assistant (global store)."""
        glob = self.context.global_repository
        if glob is None:
            return set()
        try:
            plans = [p for p in glob.list(AssistantPlan) if isinstance(p, AssistantPlan)]
        except DomainError:  # a repository without the assistant's kinds
            return set()
        return {b.planting_id for plan in plans for item in plan.items for planned in item.sets for b in planned.bookings if b.planting_id}

    def probe(self) -> dict[str, Result]:
        """Call every operation with minimal neutral input."""
        when = datetime(2026, 1, 1, tzinfo=UTC)
        return {
            "overview": self.overview("probe", when),
            "simulation_state": self.simulation_state(),
            "upcoming_tasks": self.upcoming_tasks("probe", 5),
        }

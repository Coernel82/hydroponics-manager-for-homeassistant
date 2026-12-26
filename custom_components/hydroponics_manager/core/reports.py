"""Period reports (stage RP): a month or a year of one greenhouse entry in one answer (pure, no Home Assistant).

``period_report`` gathers what the integration has stored about a local calendar month or year: the harvests per crop
and variety, the self-sufficiency against the household demand (module I), the plantings that started, ended or were
active at the end, the circuit events and the fertilizer used (module D data), the reminders done and the alarms the
automatic delivery recorded, the planned lamp energy (module E) and, in an annual report, a season review that compares
the varieties of each crop, and (stage FIN) the expenses and returns of the period. Each section is its own ``Result``, so one unknown section never hides the others. Nothing is
estimated without saying so, nothing that is not stored is invented: what the stored data cannot tell (an alarm whose
episode ended, the measured lamp energy, the heat energy that needs the meter history) is unknown or a named lower bound.

The period is local: ``tz`` is the site zone the Home Assistant layer passes (as for the other evaluations); a harvest
belongs to the month of its local day.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .crop_values import effective_lookup
from .finance import Totals, finance_overview
from .model.automation import AutomationKind, AutomationSettings, DeliveryLog, TaskListState
from .model.circuit import Circuit, CircuitEvent, CircuitEventKind, Fertilizer
from .model.common import EventOrigin
from .model.planting import Harvest, Occupancy, Planting, PlantingEvent, PlantingEventKind, PlantingStatus
from .model.reminder import Reminder
from .modules.base import ModuleContext
from .modules.e_lighting import LightingModule
from .modules.i_evaluation_yield import EvaluationYieldModule
from .status import Result, ResultStatus
from .texts import note

__all__ = ["SECTIONS", "PeriodReport", "period_report", "report_period"]

#: The sections of a report in the order they are shown; ``season_review`` only in an annual report.
SECTIONS = (
    "harvests", "self_sufficiency", "plantings", "nutrient", "reminders", "alarms", "lamp_energy", "heat_energy", "finance",
    "season_review",
)  # fmt: skip

#: Kinds of the automatic delivery that are alarms (conditions from readings or stock), not reminders of a task.
ALARM_KINDS = frozenset(
    {AutomationKind.IRRIGATION_WATCHDOG, AutomationKind.DISEASE_RISK, AutomationKind.TANK_EMPTY, AutomationKind.FERTILIZER_EMPTY}
)
_START_KINDS = (PlantingEventKind.SOWING, PlantingEventKind.TRANSPLANTING)


# ---- values ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReportPeriod:
    """A local calendar month (``month`` set) or year: first and last day, and whether it is over at the time of the report."""

    year: int
    month: int | None
    first_day: date
    last_day: date
    complete: bool


@dataclass(frozen=True, slots=True)
class HarvestRow:
    """The harvests of one crop and variety in the period, as recorded: weighed kg and counted pieces kept apart.

    ``total_kg`` adds the counted pieces converted with the piece weight (an estimate) to the weighed kg; pieces without a
    piece weight are left out of it (``unconverted_pieces``).
    """

    crop_id: str
    variety_id: str | None
    harvest_count: int
    weighed_kg: float
    pieces: int
    converted_kg: float
    unconverted_pieces: int
    without_amount: int
    total_kg: float


@dataclass(frozen=True, slots=True)
class HarvestSummary:
    """Harvest rows and their totals."""

    rows: tuple[HarvestRow, ...]
    harvest_count: int
    weighed_kg: float
    pieces: int
    total_kg: float


@dataclass(frozen=True, slots=True)
class SupplyRow:
    """Demand and harvest of one demand target (``crop`` or ``category``) in the period; ``percent`` None without demand."""

    target_kind: str
    target_id: str
    demand_kg: float
    harvested_kg: float
    covered_kg: float
    surplus_kg: float
    gap_kg: float
    percent: float | None


@dataclass(frozen=True, slots=True)
class SelfSufficiencySummary:
    """Actual self-sufficiency of the period (module I): the covered share of the demand never exceeds 100 %, the surplus
    is kept apart."""

    covered_percent: float
    demand_kg: float
    harvested_kg: float
    surplus_kg: float
    rows: tuple[SupplyRow, ...]


@dataclass(frozen=True, slots=True)
class PlantingRow:
    """A planting with its recorded start and end (``None`` = not recorded or not yet)."""

    planting_id: str
    name: str
    crop_id: str
    variety_id: str | None
    plant_count: int | None
    status: str
    start: datetime | None
    end: datetime | None


@dataclass(frozen=True, slots=True)
class YieldRow:
    """Yield against expectation of a crop and variety for the year (``yield_comparison`` of module I) with its status."""

    crop_id: str
    variety_id: str | None
    year: int
    status: str
    actual_kg_per_plant: float | None
    expected_kg_per_plant: float | None
    plant_count: int | None
    causes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PlantingSummary:
    """Plantings started and ended in the period, those active at its end, and the yield comparisons."""

    started: tuple[PlantingRow, ...]
    ended: tuple[PlantingRow, ...]
    active_at_end: tuple[PlantingRow, ...]
    yields: tuple[YieldRow, ...]


@dataclass(frozen=True, slots=True)
class CircuitSummary:
    """Circuit events of one circuit in the period, by kind, with the water of tank changes and refills."""

    circuit_id: str
    name: str
    tank_changes: int
    refills: int
    dosings: int
    calibrations: int
    measurements: int
    water_l: float


@dataclass(frozen=True, slots=True)
class FertilizerUse:
    """Fertilizer used in the period (sum of the recorded amounts of every circuit event)."""

    fertilizer_id: str
    name: str
    ml: float


@dataclass(frozen=True, slots=True)
class NutrientSummary:
    """Circuit events and fertilizer used in the period."""

    circuits: tuple[CircuitSummary, ...]
    fertilizers: tuple[FertilizerUse, ...]
    event_count: int


@dataclass(frozen=True, slots=True)
class ReminderDone:
    """A reminder whose last completion lies in the period."""

    reminder_id: str
    name: str
    done_at: datetime


@dataclass(frozen=True, slots=True)
class ReminderSummary:
    """Reminders done in the period (a lower bound, see ``reports.reminders_last_done_only``)."""

    done: tuple[ReminderDone, ...]
    reminder_count: int


@dataclass(frozen=True, slots=True)
class AlarmRow:
    """An alarm the automatic delivery recorded in the period: its kind, occurrence key, time and level."""

    kind: str
    key: str
    at: datetime
    level: int


@dataclass(frozen=True, slots=True)
class AlarmSummary:
    """Alarms still recorded for the period, and how many per kind."""

    alarms: tuple[AlarmRow, ...]
    by_kind: dict[str, int]


@dataclass(frozen=True, slots=True)
class LampRow:
    """Planned energy of one lamp: per day and for the days of the period (kWh); None when an input is not set."""

    growlight_id: str
    name: str
    kwh_day: float | None
    kwh_period: float | None


@dataclass(frozen=True, slots=True)
class LampEnergySummary:
    """Planned lamp energy of the period (sum of the complete lamps) and the lamps."""

    days: int
    kwh_period: float
    complete: bool
    lamps: tuple[LampRow, ...]


@dataclass(frozen=True, slots=True)
class VarietyReview:
    """One variety of a crop in the season: plantings, harvest, kg per plant and slot, days from sowing to the first harvest."""

    variety_id: str | None
    planting_count: int
    harvested_planting_count: int
    plant_count: int | None
    slot_count: int
    harvest_count: int
    weighed_kg: float
    pieces: int
    total_kg: float
    kg_per_plant: float | None
    kg_per_slot: float | None
    days_to_first_harvest: float | None
    days_samples: int


@dataclass(frozen=True, slots=True)
class CropReview:
    """The varieties of one crop side by side."""

    crop_id: str
    varieties: tuple[VarietyReview, ...]


@dataclass(frozen=True, slots=True)
class SeasonReview:
    """Season review of a year: one entry per crop grown."""

    year: int
    crops: tuple[CropReview, ...]


@dataclass(frozen=True, slots=True)
class PeriodReport:
    """The report: the period, notes on the whole report, and one ``Result`` per section (``SECTIONS`` order)."""

    period: ReportPeriod
    sections: dict[str, Result]
    notes: tuple[str, ...] = field(default_factory=tuple)


# ---- period ---------------------------------------------------------------------------------------------------------


def report_period(year: int, month: int | None, tz: tzinfo, now: datetime) -> tuple[ReportPeriod, datetime, datetime]:
    """The period and its bounds as aware datetimes ``[start, end)`` at local midnight in ``tz``."""
    if month is None:
        first, after = date(year, 1, 1), date(year + 1, 1, 1)
    else:
        if not 1 <= month <= 12:  # noqa: PLR2004
            msg = "month must be 1..12"
            raise ValueError(msg)
        first = date(year, month, 1)
        after = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)  # noqa: PLR2004
    start = datetime(first.year, first.month, first.day, tzinfo=tz)
    end = datetime(after.year, after.month, after.day, tzinfo=tz)
    return ReportPeriod(year, month, first, after - timedelta(days=1), now >= end), start, end


def _within(when: datetime | None, start: datetime, end: datetime) -> bool:
    return when is not None and start <= when < end


# ---- harvests -------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class _Tally:
    harvests: int = 0
    weighed: float = 0.0
    pieces: int = 0
    converted: float = 0.0
    unconverted: int = 0
    empty: int = 0

    def add(self, harvest: Harvest, piece_weight: float | None) -> None:
        self.harvests += 1
        if harvest.weight_kg is not None:
            self.weighed += harvest.weight_kg
        elif harvest.piece_count is not None:
            self.pieces += harvest.piece_count
            if piece_weight is not None:
                self.converted += harvest.piece_count * piece_weight
            else:
                self.unconverted += harvest.piece_count
        else:
            self.empty += 1

    @property
    def total(self) -> float:
        return self.weighed + self.converted


class _Data:
    """The records a report reads, collected once."""

    def __init__(self, context: ModuleContext) -> None:
        self.context = context
        self.repo = context.repository
        self.glob = context.global_repository
        repo = self.repo
        self.plantings: dict[str, Planting] = (
            {p.id: p for p in repo.list(Planting) if isinstance(p, Planting) and p.status is not PlantingStatus.CANCELLED}
            if repo is not None else {}
        )  # fmt: skip
        self.harvests: list[Harvest] = (
            [h for h in repo.list(Harvest) if isinstance(h, Harvest) and h.time is not None and h.planting_id in self.plantings]
            if repo is not None else []
        )  # fmt: skip
        self.events: list[PlantingEvent] = (
            [e for e in repo.list(PlantingEvent) if isinstance(e, PlantingEvent) and e.origin is EventOrigin.ACTUAL and e.time is not None]
            if repo is not None else []
        )  # fmt: skip
        self.occupancies: list[Occupancy] = (
            [o for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.planting_id in self.plantings] if repo is not None else []
        )
        self.lookup = effective_lookup(self.glob) if self.glob is not None else (lambda _c, _v=None: None)

    def piece_weight(self, planting: Planting) -> float | None:
        effective = self.lookup(planting.crop_id, planting.variety)
        return effective.crop.piece_weight if effective is not None else None

    def start(self, planting: Planting) -> datetime | None:
        """The recorded start: the actual event of its start kind, else the earliest actual sowing or transplanting, else
        (a planting that is not planned any more) the start of its first slot booking."""
        own = [e for e in self.events if e.planting_id == planting.id and e.time is not None]
        found = [e.time for e in own if e.kind is planting.start_event and e.kind in _START_KINDS]
        found = found or [e.time for e in own if e.kind in _START_KINDS]
        if found:
            return min(found)
        if planting.status is PlantingStatus.PLANNED:
            return None
        starts = [o.start for o in self.occupancies if o.planting_id == planting.id and o.start is not None]
        return min(starts, default=None)

    def end(self, planting: Planting) -> datetime | None:
        """The recorded end: the actual end event, else (an ended planting) the end of its last slot booking."""
        found = [e.time for e in self.events if e.planting_id == planting.id and e.kind is PlantingEventKind.END and e.time is not None]
        if found:
            return min(found)
        if planting.status is not PlantingStatus.ENDED:
            return None
        ends = [o.end for o in self.occupancies if o.planting_id == planting.id and o.end is not None]
        return max(ends, default=None)

    def sowing(self, planting_id: str) -> datetime | None:
        found = [e.time for e in self.events if e.planting_id == planting_id and e.kind is PlantingEventKind.SOWING and e.time is not None]
        return min(found, default=None)


def _harvests(data: _Data, start: datetime, end: datetime) -> Result[HarvestSummary]:
    """Harvests of this greenhouse in the period per crop and variety, as recorded."""
    if data.repo is None:
        return Result.unknown(note("planning.no_repository"))
    tallies: dict[tuple[str, str | None], _Tally] = {}
    for harvest in data.harvests:
        if not _within(harvest.time, start, end):
            continue
        planting = data.plantings[harvest.planting_id]
        tallies.setdefault((planting.crop_id, planting.variety), _Tally()).add(harvest, data.piece_weight(planting))
    rows = tuple(
        HarvestRow(crop, variety, t.harvests, t.weighed, t.pieces, t.converted, t.unconverted, t.empty, t.total)
        for (crop, variety), t in sorted(tallies.items(), key=lambda item: (item[0][0], item[0][1] or ""))
    )
    value = HarvestSummary(
        rows, sum(r.harvest_count for r in rows), sum(r.weighed_kg for r in rows), sum(r.pieces for r in rows),
        sum(r.total_kg for r in rows),
    )  # fmt: skip
    assumptions: list[str] = []
    if any(r.converted_kg for r in rows):
        assumptions.append(note("reports.pieces_converted"))
    for row in rows:
        if row.unconverted_pieces:
            assumptions.append(note("reports.pieces_without_weight", crop_id=row.crop_id, count=row.unconverted_pieces))
        if row.without_amount:
            assumptions.append(note("reports.harvests_without_amount", crop_id=row.crop_id, count=row.without_amount))
    return Result.estimated(value, assumptions) if assumptions else Result.valid(value)


# ---- self-sufficiency -------------------------------------------------------------------------------------------------


def _self_sufficiency(context: ModuleContext, year: int, month: int | None, tz: tzinfo) -> Result[SelfSufficiencySummary]:
    """Actual self-sufficiency (module I, recorded harvests of the household against its demand) with the rows per target."""
    evaluation = EvaluationYieldModule(context)
    head = evaluation.self_sufficiency_actual(year, month, None, tz)
    if head.value is None:
        return Result(None, head.status, head.assumptions, head.causes)
    items, notes = evaluation.actual_items(tz)
    breakdown = evaluation.breakdown(year, items, notes, "actual")
    assumptions = [*head.assumptions, note("reports.self_sufficiency_household")]
    rows: tuple[SupplyRow, ...] = ()
    if breakdown.value is None:
        assumptions.append(note("reports.target_rows_unknown", causes=list(breakdown.causes)))
    elif month is None:
        rows = tuple(
            SupplyRow(*_target(t.key), t.demand_kg, t.harvested_kg, t.covered_kg, t.surplus_kg, t.gap_kg, t.percent)
            for t in breakdown.value.by_target
        )
    else:
        rows = tuple(
            SupplyRow(
                r.target_kind, r.target_id, r.demand_kg, r.harvested_kg, r.covered_kg, r.surplus_kg, r.gap_kg,
                r.covered_kg / r.demand_kg * 100 if r.demand_kg > 0 else None,
            )  # fmt: skip
            for r in breakdown.value.rows
            if r.month == month
        )
    value = head.value
    summary = SelfSufficiencySummary(value.covered_fraction * 100, value.demand_kg, value.harvested_kg, value.surplus_kg, rows)
    return Result.estimated(summary, list(dict.fromkeys(assumptions)))


def _target(key: str) -> tuple[str, str]:
    kind, _, target = key.partition(":")
    return kind, target


# ---- plantings --------------------------------------------------------------------------------------------------------


def _row(data: _Data, planting: Planting) -> PlantingRow:
    return PlantingRow(
        planting.id, planting.name, planting.crop_id, planting.variety, planting.plant_count, planting.status.value,
        data.start(planting), data.end(planting),
    )  # fmt: skip


def _plantings(data: _Data, start: datetime, end: datetime, year: int, month: int | None, tz: tzinfo) -> Result[PlantingSummary]:
    """Plantings started, ended and active at the end of the period, and the yield comparison of the crops harvested."""
    if data.repo is None:
        return Result.unknown(note("planning.no_repository"))
    started: list[PlantingRow] = []
    ended: list[PlantingRow] = []
    active: list[PlantingRow] = []
    assumptions = [note("reports.planting_start_end_rule")]
    for planting in data.plantings.values():
        row = _row(data, planting)
        if _within(row.start, start, end):
            started.append(row)
        if _within(row.end, start, end):
            ended.append(row)
        if planting.status is PlantingStatus.ENDED and row.end is None:
            assumptions.append(note("reports.planting_end_unknown", name=planting.name or planting.id))
        if row.start is not None and row.start < end and (row.end is None or row.end >= end):
            if planting.status is not PlantingStatus.ENDED or row.end is not None:
                active.append(row)
    harvested = sorted({
        (data.plantings[h.planting_id].crop_id, data.plantings[h.planting_id].variety)
        for h in data.harvests if _within(h.time, start, end)
    }, key=lambda pair: (pair[0], pair[1] or ""))  # fmt: skip
    evaluation = EvaluationYieldModule(data.context)
    yields = []
    for crop_id, variety_id in harvested:
        result = evaluation.yield_comparison(crop_id, variety_id, year, tz)
        v = result.value
        yields.append(
            YieldRow(
                crop_id, variety_id, year, result.status.value,
                v.actual_kg_per_plant if v is not None else None, v.expected_kg_per_plant if v is not None else None,
                v.plant_count if v is not None else None, tuple(result.causes) + tuple(result.assumptions),
            )
        )  # fmt: skip
    if yields and month is not None:
        assumptions.append(note("reports.yield_whole_year", year=year))
    key = lambda r: (r.start or r.end or start, r.name)  # noqa: E731
    value = PlantingSummary(tuple(sorted(started, key=key)), tuple(sorted(ended, key=key)), tuple(sorted(active, key=key)), tuple(yields))
    return Result.estimated(value, list(dict.fromkeys(assumptions)))


# ---- nutrient ---------------------------------------------------------------------------------------------------------


def _nutrient(data: _Data, greenhouse_id: str, start: datetime, end: datetime) -> Result[NutrientSummary]:
    """Circuit events of the greenhouse's circuits in the period and the fertilizer they used."""
    repo = data.repo
    if repo is None:
        return Result.unknown(note("planning.no_repository"))
    circuits = [c for c in repo.list(Circuit, include_archived=True) if isinstance(c, Circuit) and c.greenhouse_id == greenhouse_id]
    if not circuits:
        return Result.unknown(note("reports.no_circuit"))
    ids = {c.id for c in circuits}
    events = [
        e for e in repo.list(CircuitEvent) if isinstance(e, CircuitEvent) and e.circuit_id in ids and _within(e.time, start, end)
    ]
    rows = []
    for circuit in circuits:
        own = [e for e in events if e.circuit_id == circuit.id]
        if circuit.archived and not own:
            continue
        count = lambda kind: sum(1 for e in own if e.kind is kind)  # noqa: E731
        water = sum(e.water_l or 0.0 for e in own if e.kind in (CircuitEventKind.TANK_CHANGE, CircuitEventKind.REFILL))
        rows.append(
            CircuitSummary(
                circuit.id, circuit.name, count(CircuitEventKind.TANK_CHANGE), count(CircuitEventKind.REFILL),
                count(CircuitEventKind.DOSING), count(CircuitEventKind.CALIBRATION), count(CircuitEventKind.MANUAL_MEASUREMENT), water,
            )
        )  # fmt: skip
    used: dict[str, float] = {}
    for event in events:
        for fertilizer_id, ml in event.fertilizer_ml.items():
            used[fertilizer_id] = used.get(fertilizer_id, 0.0) + ml
    glob = data.glob  # fertilizers are global records
    names = {f.id: f.name for f in glob.list(Fertilizer, include_archived=True) if isinstance(f, Fertilizer)} if glob is not None else {}
    fertilizers = tuple(FertilizerUse(fid, names.get(fid, fid), ml) for fid, ml in sorted(used.items(), key=lambda x: names.get(x[0], x[0])))
    return Result.valid(NutrientSummary(tuple(rows), fertilizers, len(events)))


# ---- reminders and alarms ---------------------------------------------------------------------------------------------


def _reminders(data: _Data, start: datetime, end: datetime) -> Result[ReminderSummary]:
    """Reminders whose last completion lies in the period (only the last one is stored: a lower bound)."""
    repo = data.repo
    if repo is None:
        return Result.unknown(note("planning.no_repository"))
    reminders = [r for r in repo.list(Reminder, include_archived=True) if isinstance(r, Reminder)]
    done = tuple(
        sorted(
            (ReminderDone(r.id, r.name, r.last_done) for r in reminders if r.last_done is not None and _within(r.last_done, start, end)),
            key=lambda d: d.done_at,
        )
    )
    return Result.estimated(ReminderSummary(done, len(reminders)), [note("reports.reminders_last_done_only")])


def _alarms(data: _Data, start: datetime, end: datetime) -> Result[AlarmSummary]:
    """Alarms the automatic delivery recorded in the period: the delivery log and the messages of the own to-do list."""
    repo = data.repo
    if repo is None:
        return Result.unknown(note("planning.no_repository"))
    settings = next((s for s in repo.list(AutomationSettings) if isinstance(s, AutomationSettings)), None)
    if settings is None or not settings.enabled:
        return Result.unknown(note("reports.alarms_delivery_off"))
    found: dict[str, AlarmRow] = {}
    for log in repo.list(DeliveryLog):
        if isinstance(log, DeliveryLog):
            for key, marker in log.markers.items():
                if marker.kind in ALARM_KINDS and _within(marker.sent_at, start, end):
                    found[key] = AlarmRow(marker.kind, key, marker.sent_at, marker.level)  # type: ignore[arg-type]
    for state in repo.list(TaskListState):
        if isinstance(state, TaskListState):
            for key, message in state.messages.items():
                if message.kind in ALARM_KINDS and key not in found and _within(message.at, start, end):
                    found[key] = AlarmRow(message.kind, key, message.at, message.level)  # type: ignore[arg-type]
    alarms = tuple(sorted(found.values(), key=lambda a: (a.at, a.key)))
    by_kind: dict[str, int] = {}
    for alarm in alarms:
        by_kind[alarm.kind] = by_kind.get(alarm.kind, 0) + 1
    return Result.estimated(AlarmSummary(alarms, by_kind), [note("reports.alarms_open_only")])


# ---- energy -----------------------------------------------------------------------------------------------------------


def _months(period: ReportPeriod) -> list[date]:
    return [date(period.year, period.month, 1)] if period.month is not None else [date(period.year, m, 1) for m in range(1, 13)]


def _lamp_energy(context: ModuleContext, period: ReportPeriod, tz: tzinfo, now: datetime) -> Result[LampEnergySummary]:
    """Planned lamp energy of the period: ``lamp_energy`` of module E for every month, summed.

    Stage C1: every day counts its own lamp time, shortened by the season photoperiod in force that day (the mode of the day
    from the recorded switches); the energy per day of a lamp is the mean over the days of the period.
    """
    lighting = LightingModule(context)
    per_lamp: dict[str, LampRow] = {}
    total = 0.0
    days = 0
    complete = True
    assumptions: list[str] = []
    for first in _months(period):
        result = lighting.lamp_energy(first, tz, now)
        if result.value is None or result.status is ResultStatus.UNKNOWN:
            return Result(None, ResultStatus.UNKNOWN, result.assumptions, result.causes)
        report = result.value
        assumptions.extend(result.assumptions)
        days += report.days
        total += report.total_kwh_month or 0.0
        complete = complete and report.complete
        for lamp in report.lamps:
            before = per_lamp.get(lamp.growlight_id)
            parts = [lamp.total_kwh_month, before.kwh_period if before is not None else 0.0]
            summed = None if any(p is None for p in parts) else sum(p for p in parts if p is not None)
            per_lamp[lamp.growlight_id] = LampRow(lamp.growlight_id, lamp.name, None, summed)
    lamps = [dataclasses.replace(r, kwh_day=r.kwh_period / days if r.kwh_period is not None and days else None) for r in per_lamp.values()]
    assumptions = _merge_season_notes(assumptions, days)
    assumptions.append(note("reports.lamp_energy_planned"))
    value = LampEnergySummary(days, total, complete, tuple(sorted(lamps, key=lambda r: r.name)))
    return Result.estimated(value, list(dict.fromkeys(assumptions)))


_SEASON_ENERGY_NOTES = ("lighting.energy_season_days", "lighting.energy_season_mode_assumed", "lighting.energy_season_future_assumed")


def _merge_season_notes(notes: list[str], days: int) -> list[str]:
    """One note per kind for the season photoperiod over all months of the period (stage C1): the day counts are summed, the
    modes joined; with any season day the months without one are counted in, so "the same every day" is dropped."""
    merged: dict[str, dict[str, Any]] = {}
    rest: list[str] = []
    for text in notes:
        key = getattr(text, "key", "")
        if key not in _SEASON_ENERGY_NOTES:
            rest.append(text)
            continue
        params = getattr(text, "params", {})
        row = merged.setdefault(key, {"days": 0, "shortened": 0, "modes": {}})
        row["days"] += int(params.get("days", 0))
        row["shortened"] += int(params.get("shortened", 0))
        for name in str(params.get("modes", "")).split(", "):
            if name:
                row["modes"][name] = None
    if not merged:
        return rest
    out = [t for t in rest if getattr(t, "key", "") != "lighting.energy_plan_same_every_day"]
    for key in _SEASON_ENERGY_NOTES:
        row = merged.get(key)
        if row is None:
            continue
        modes = ", ".join(row["modes"])
        if key == "lighting.energy_season_days":
            out.append(note(key, days=row["days"], total=days, shortened=row["shortened"], modes=modes))
        else:
            out.append(note(key, days=row["days"], modes=modes))
    return out


# ---- finance (stage FIN) ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FinanceSummary:
    """Expenses and returns of the period (``core/finance.py``): the totals and the cost per harvested kg."""

    totals: Totals
    cost_per_kg: float | None


def _finance(context: ModuleContext, year: int, month: int | None, tz: tzinfo, now: datetime) -> Result[FinanceSummary]:
    """The totals of the finance overview for the period; electricity needs the history source of the call."""
    overview = finance_overview(context, year, month, tz, now)
    totals, per_kg = overview.sections["totals"], overview.sections["cost_per_kg"]
    if totals.value is None:
        return Result(None, totals.status, totals.assumptions, totals.causes)
    value = FinanceSummary(totals.value, per_kg.value.total_per_kg if per_kg.value is not None else None)
    return Result(value, totals.status, tuple(dict.fromkeys([*overview.notes, *totals.assumptions])), totals.causes)


# ---- season review ----------------------------------------------------------------------------------------------------


def _season_review(data: _Data, year: int, start: datetime, end: datetime) -> Result[SeasonReview]:
    """Per crop the varieties side by side: plantings of the year, harvest, kg per plant and per slot, days to first harvest."""
    if data.repo is None:
        return Result.unknown(note("planning.no_repository"))
    in_year = {}
    for planting in data.plantings.values():
        first, last = data.start(planting), data.end(planting)
        if first is not None and first < end and (last is None or last >= start):
            in_year[planting.id] = planting
    harvests = [h for h in data.harvests if _within(h.time, start, end)]
    for harvest in harvests:
        in_year.setdefault(harvest.planting_id, data.plantings[harvest.planting_id])
    first_harvest: dict[str, datetime] = {}
    for harvest in data.harvests:
        if harvest.time is not None:
            first_harvest[harvest.planting_id] = min(harvest.time, first_harvest.get(harvest.planting_id, harvest.time))
    assumptions: list[str] = [note("reports.variety_comparison_basis", year=year)]
    groups: dict[tuple[str, str | None], list[Planting]] = {}
    for planting in in_year.values():
        groups.setdefault((planting.crop_id, planting.variety), []).append(planting)
    crops: dict[str, list[VarietyReview]] = {}
    converted = False
    for (crop_id, variety_id), plantings in sorted(groups.items(), key=lambda item: (item[0][0], item[0][1] or "")):
        ids = {p.id for p in plantings}
        tally = _Tally()
        for harvest in harvests:
            if harvest.planting_id in ids:
                tally.add(harvest, data.piece_weight(data.plantings[harvest.planting_id]))
        converted = converted or tally.converted > 0
        if tally.unconverted:
            assumptions.append(note("reports.pieces_without_weight", crop_id=crop_id, count=tally.unconverted))
        harvested = [p for p in plantings if any(h.planting_id == p.id for h in harvests)]
        counts = [p.plant_count for p in harvested]
        plants = sum(c for c in counts if c) if harvested and all(c is not None and c > 0 for c in counts) else None
        for p in harvested:
            if p.plant_count is None or p.plant_count <= 0:
                assumptions.append(note("reports.plant_count_missing", name=p.name or p.id))
        slots = {
            o.slot_id for o in data.occupancies
            if o.planting_id in {p.id for p in harvested} and o.start is not None and o.start < end and (o.end is None or o.end > start)
        }  # fmt: skip
        days = [
            (first_harvest[p.id] - sown).total_seconds() / 86400
            for p in harvested
            if (sown := data.sowing(p.id)) is not None and p.id in first_harvest and first_harvest[p.id] >= sown
            and _within(first_harvest[p.id], start, end)
        ]  # fmt: skip
        total = tally.total
        crops.setdefault(crop_id, []).append(
            VarietyReview(
                variety_id, len(plantings), len(harvested), plants, len(slots), tally.harvests, tally.weighed, tally.pieces, total,
                total / plants if plants else None, total / len(slots) if slots and harvested else None,
                sum(days) / len(days) if days else None, len(days),
            )
        )  # fmt: skip
    if converted:
        assumptions.append(note("reports.pieces_converted"))
    review = SeasonReview(year, tuple(CropReview(crop_id, tuple(rows)) for crop_id, rows in crops.items()))
    return Result.estimated(review, list(dict.fromkeys(assumptions)))


# ---- the report -------------------------------------------------------------------------------------------------------


def period_report(
    context: ModuleContext, greenhouse_id: str, year: int, month: int | None, tz: tzinfo, now: datetime
) -> PeriodReport:
    """The report of a local calendar month (``month`` 1..12) or year (``month`` None) of one greenhouse entry.

    ``context`` is the module context of the entry (its repository, the global repository and the other greenhouses of the
    household, which the self-sufficiency counts); ``now`` is aware (UTC). Read-only.
    """
    period, start, end = report_period(year, month, tz, now)
    data = _Data(context)
    sections: dict[str, Result] = {
        "harvests": _harvests(data, start, end),
        "self_sufficiency": _self_sufficiency(context, year, month, tz),
        "plantings": _plantings(data, start, end, year, month, tz),
        "nutrient": _nutrient(data, greenhouse_id, start, end),
        "reminders": _reminders(data, start, end),
        "alarms": _alarms(data, start, end),
        "lamp_energy": _lamp_energy(context, period, tz, now),
        "heat_energy": Result.unknown(note("reports.heat_energy_needs_history")),
        "finance": _finance(context, year, month, tz, now),
    }
    if month is None:
        sections["season_review"] = _season_review(data, year, start, end)
    notes: list[str] = []
    if not period.complete:
        notes.append(note("reports.period_not_over"))
    if start > now:
        notes.append(note("reports.period_in_future"))
    return PeriodReport(period, sections, tuple(notes))

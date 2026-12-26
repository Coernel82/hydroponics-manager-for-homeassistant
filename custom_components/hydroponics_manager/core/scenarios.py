"""Simulation scenarios (stage SIM, guiding principle 9): a scenario runs on a simulated clock with fake sensors.

Pure (no Home Assistant). ``run_scenario`` takes the DEMO world (``core.demo.DemoWorldData``), copies it (the input is
never changed, and the real stores are never seen), feeds the modules of the copy with generated sensor series and runs
their checks and rules step by step: alarms, reminders, the season rules, the tank forecast and the tank-change advice, the
irrigation watchdog, the climate model and (stage C2) every full hour the disease risk of module G from the demo's air
temperature (the climate model's inside temperature) and air humidity sensors. The answer is a timeline of keyed events and
the generated series; the panel replays it as a time lapse.

Nothing is switched and nothing is sent: the interfaces the modules get are ``SimNotifier`` and ``SimLockSwitch``
(``core/simulation.py``), which only report what they would have done; those reports become timeline events ("would notify",
"would lock").

Numbers: every parameter of a scenario is a developer default of the simulation (``ScenarioParams``, listed with its unit
and the provenance ``developer default`` by ``parameter_rows``); no plant fact is invented: the alarm limits are the
scenario's own limits, not crop targets, and where a module has no input (no location, no heat loss coefficient) the check
is skipped with a keyed note, never replaced by a guess. The demo wiring added to the copy (a flow sensor, a valve cycle,
a maintenance lock) exists in the copy only.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .climate_check import greenhouse_thermal
from .climate_model import HourlyDay, HouseModel, simulate_sequence
from .demo import DemoWorldData
from .interfaces import Interfaces, SeriesPoint
from .model.circuit import Circuit, FlowCheck, MeasuredQuantity, PumpKind, PumpValve, SensorAssignment, Tank, ValveCycle
from .model.greenhouse import Greenhouse
from .model.heat import HeatConsumer
from .modules.base import ModuleContext
from .modules.c_season_climate import SeasonClimateModule, last_mode_change
from .modules.d_nutrient_tank import NutrientTankModule
from .modules.f_reminders import RemindersModule
from .modules.g_monitoring_safety import MonitoringSafetyModule
from .repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from .simulation import SimLockSwitch, SimNotifier, SimulationClock
from .status import Result, ResultStatus
from .sun import NoaaSunPosition
from .texts import Note, note

__all__ = [
    "DEVELOPER_DEFAULT", "MAX_DAYS", "SCENARIOS", "Scenario", "ScenarioParams", "ScenarioResult", "SimEvent", "SimSeries",
    "parameter_rows", "run_scenario", "scenario_rows",
]  # fmt: skip

DEVELOPER_DEFAULT = "developer default"
#: The longest run (days) and the allowed step (minutes) of a run.
MAX_DAYS = 30
MIN_STEP_MIN, MAX_STEP_MIN = 15, 240
#: The fake sensors are sampled on this grid (minutes); the modules read the series in windows of it.
_GRID = timedelta(minutes=15)
#: Stage C2: the fake air sensors (temperature, humidity) have this much history before the start, so the 24 h window of the
#: disease risk (plus its longest dwell time) is covered from the first hour on. The other fake sensors start at the start.
_AIR_HISTORY = timedelta(hours=32)
_FORECAST_DAYS = 16

INFO, WARNING, ALARM = "info", "warning", "alarm"


@dataclass(frozen=True, slots=True)
class ScenarioParams:
    """All numbers of a scenario (developer defaults of the simulation, see the module docstring)."""

    # fake solution sensors
    ph_start: float = 6.0
    ph_drift_per_day: float = 0.02
    ec_start: float = 1.6  # mS/cm
    ec_drift_per_day: float = 0.03
    level_start_fraction: float = 0.9  # of the tank volume
    uptake_l_per_day: float = 5.0
    solution_temperature_mean_c: float = 20.0
    solution_temperature_amplitude_c: float = 1.5
    solution_follows_air: float = 0.3  # share of the weather event that reaches the solution
    # fake air humidity inside (stage C2): highest before dawn, lowest in the afternoon, plus the weather event's shift
    humidity_mean_pct: float = 60.0
    humidity_amplitude_pct: float = 10.0
    humidity_event_pct: float = 0.0
    # fake weather (the outside temperature is the input of the climate model and the season rules)
    air_mean_c: float = 14.0
    air_amplitude_c: float = 5.0
    event_start_day: float | None = None  # a heat wave or cold spell: from this day ...
    event_end_day: float | None = None  # ... to this day (a smooth bump in between)
    event_delta_c: float = 0.0  # its largest shift of the outside temperature
    # irrigation
    flow_l_min: float = 3.0
    flow_stops_at_day: float | None = None
    valve_cycle_min: float = 60.0
    flow_min_l_min: float = 1.0
    lock_auto_off_min: float = 120.0
    lock_after_missed: int = 2
    # alarm limits of the scenario (not crop targets)
    ph_low: float = 5.5
    ph_high: float = 6.5
    ec_low: float = 0.8
    ec_high: float = 2.5
    inside_low_c: float = 5.0
    inside_high_c: float = 32.0
    tank_low_days: float = 2.0


_UNITS = {
    "ph_start": "", "ph_drift_per_day": "1/d", "ec_start": "mS/cm", "ec_drift_per_day": "mS/cm/d", "level_start_fraction": "",
    "uptake_l_per_day": "L/d", "solution_temperature_mean_c": "°C", "solution_temperature_amplitude_c": "K",
    "solution_follows_air": "", "humidity_mean_pct": "%", "humidity_amplitude_pct": "%", "humidity_event_pct": "%", "air_mean_c": "°C", "air_amplitude_c": "K", "event_start_day": "d", "event_end_day": "d",
    "event_delta_c": "K", "flow_l_min": "L/min", "flow_stops_at_day": "d", "valve_cycle_min": "min", "flow_min_l_min": "L/min",
    "lock_auto_off_min": "min", "lock_after_missed": "cycles", "ph_low": "", "ph_high": "", "ec_low": "mS/cm", "ec_high": "mS/cm",
    "inside_low_c": "°C", "inside_high_c": "°C", "tank_low_days": "d",
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Scenario:
    """A scenario of the fixed set: its texts, its default length and its parameters."""

    id: str
    name: Note
    description: Note
    default_days: int
    params: ScenarioParams


SCENARIOS: dict[str, Scenario] = {
    s.id: s
    for s in (
        Scenario("normal_week", note("simulation.name_normal_week"), note("simulation.desc_normal_week"), 7, ScenarioParams()),
        Scenario(
            "ph_drift", note("simulation.name_ph_drift"), note("simulation.desc_ph_drift"), 5,
            ScenarioParams(ph_drift_per_day=0.3),
        ),
        Scenario(
            "pump_failure", note("simulation.name_pump_failure"), note("simulation.desc_pump_failure"), 5,
            ScenarioParams(flow_stops_at_day=2.5),
        ),
        Scenario(
            "heat_wave", note("simulation.name_heat_wave"), note("simulation.desc_heat_wave"), 8,
            ScenarioParams(air_mean_c=20.0, air_amplitude_c=6.0, event_start_day=1.0, event_end_day=7.0, event_delta_c=14.0),
        ),
        Scenario(
            "cold_night", note("simulation.name_cold_night"), note("simulation.desc_cold_night"), 8,
            ScenarioParams(air_mean_c=10.0, air_amplitude_c=4.0, event_start_day=1.0, event_end_day=7.0, event_delta_c=-14.0),
        ),
        Scenario(
            "tank_runs_low", note("simulation.name_tank_runs_low"), note("simulation.desc_tank_runs_low"), 4,
            ScenarioParams(level_start_fraction=0.3, uptake_l_per_day=9.0),
        ),
        Scenario(  # stage C2: cool, damp nights; the disease risk of module G reacts
            "humid_nights", note("simulation.name_humid_nights"), note("simulation.desc_humid_nights"), 6,
            ScenarioParams(event_start_day=1.0, event_end_day=5.0, event_delta_c=-3.0, humidity_event_pct=35.0),
        ),
    )
}  # fmt: skip


def parameter_rows(scenario: Scenario) -> list[dict[str, Any]]:
    """The set parameters of a scenario with unit and provenance (always a developer default)."""
    return [
        {"name": f.name, "value": getattr(scenario.params, f.name), "unit": _UNITS.get(f.name, ""), "provenance": DEVELOPER_DEFAULT}
        for f in dataclasses.fields(ScenarioParams)
        if getattr(scenario.params, f.name) is not None
    ]


def scenario_rows() -> list[dict[str, Any]]:
    """All scenarios for the service ``list_scenarios``."""
    return [
        {"id": s.id, "name": s.name, "description": s.description, "default_days": s.default_days, "parameters": parameter_rows(s)}
        for s in SCENARIOS.values()
    ]


# ---- the result ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SimEvent:
    """One entry of the timeline: when (simulated), what kind and how severe, and the keyed note."""

    time: datetime
    day: int
    kind: str
    severity: str
    note: Note


@dataclass(frozen=True, slots=True)
class SimSeries:
    """A generated series, one value per step (``None`` where there is none)."""

    key: str
    unit: str
    values: tuple[float | None, ...]


@dataclass(frozen=True, slots=True)
class ScenarioResult:
    """The timeline and the series of a run; nothing of it is stored."""

    scenario_id: str
    start: datetime
    days: int
    step_minutes: int
    times: tuple[datetime, ...]
    events: tuple[SimEvent, ...]
    series: tuple[SimSeries, ...]
    parameters: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    def kinds(self) -> set[str]:
        """The kinds of the events."""
        return {e.kind for e in self.events}

    def to_dict(self) -> dict[str, Any]:
        """The wire form (notes stay ``Note`` objects, so the service layer adds their keys)."""
        zero = self.start
        return {
            "scenario": self.scenario_id,
            "name": SCENARIOS[self.scenario_id].name,
            "start": self.start.isoformat(),
            "days": self.days,
            "step_minutes": self.step_minutes,
            "offsets_minutes": [round((t - zero).total_seconds() / 60) for t in self.times],
            "events": [
                {
                    "time": e.time.isoformat(), "day": e.day, "clock": e.time.strftime("%H:%M"), "kind": e.kind,
                    "severity": e.severity, "note": e.note,
                }
                for e in self.events
            ],
            "series": [
                {
                    "key": s.key, "unit": s.unit, "values": list(s.values),
                    "min": min((v for v in s.values if v is not None), default=None),
                    "max": max((v for v in s.values if v is not None), default=None),
                }
                for s in self.series
            ],
            "parameters": list(self.parameters),
            "nothing_switched": True,
            "nothing_sent": True,
        }  # fmt: skip


# ---- the fake world -----------------------------------------------------------------------------------------------------


def _copy(repo: Repository, kinds: Any) -> Repository:
    return Repository.from_document(repo.to_document(), kinds)


def _bump(days: float, p: ScenarioParams) -> float:
    """The weather event at ``days`` after the start: 0 outside, a smooth bump between its start and end day."""
    if p.event_start_day is None or p.event_end_day is None or p.event_end_day <= p.event_start_day:
        return 0.0
    x = (days - p.event_start_day) / (p.event_end_day - p.event_start_day)
    return math.sin(math.pi * x) ** 2 if 0.0 <= x <= 1.0 else 0.0


class _Weather:
    """The fake sensors as functions of the time: pure and deterministic (no random numbers)."""

    def __init__(self, p: ScenarioParams, start: datetime, tank_volume_l: float) -> None:
        self.p, self.start, self.volume = p, start, tank_volume_l

    def days(self, when: datetime) -> float:
        return (when - self.start).total_seconds() / 86400.0

    def _hour(self, when: datetime) -> float:
        local = when.astimezone(self.start.tzinfo)
        return local.hour + local.minute / 60.0

    def outside(self, when: datetime) -> float:
        p = self.p
        return p.air_mean_c + p.air_amplitude_c * math.cos(2 * math.pi * (self._hour(when) - 15.0) / 24.0) + p.event_delta_c * _bump(self.days(when), p)

    def humidity(self, when: datetime) -> float:
        """Relative air humidity inside (%): highest at 05:00, lowest at 17:00, plus the weather event's shift; within 0..100."""
        p = self.p
        daily = p.humidity_amplitude_pct * math.cos(2 * math.pi * (self._hour(when) - 5.0) / 24.0)
        return max(0.0, min(100.0, p.humidity_mean_pct + daily + p.humidity_event_pct * _bump(self.days(when), p)))

    def solution_temperature(self, when: datetime) -> float:
        p = self.p
        daily = p.solution_temperature_amplitude_c * math.cos(2 * math.pi * (self._hour(when) - 16.0) / 24.0)
        return p.solution_temperature_mean_c + daily + p.solution_follows_air * p.event_delta_c * _bump(self.days(when), p)

    def ph(self, when: datetime) -> float:
        return self.p.ph_start + self.p.ph_drift_per_day * max(0.0, self.days(when))

    def ec(self, when: datetime) -> float:
        return self.p.ec_start + self.p.ec_drift_per_day * max(0.0, self.days(when))

    def flowing(self, when: datetime) -> bool:
        stop = self.p.flow_stops_at_day
        return stop is None or self.days(when) < stop

    def flow(self, when: datetime) -> float:
        return self.p.flow_l_min if self.flowing(when) else 0.0

    def level(self, when: datetime) -> float:
        """The tank level (L): falls with the uptake while the water flows, never below zero."""
        p = self.p
        running = max(0.0, self.days(when))
        if p.flow_stops_at_day is not None:
            running = min(running, p.flow_stops_at_day)
        return max(0.0, p.level_start_fraction * self.volume - p.uptake_l_per_day * running)


class _Source:
    """The time series source of the modules: the fake sensors sampled on a grid from the start of the run on."""

    def __init__(self, start: datetime, functions: dict[str, Any], early: frozenset[str] = frozenset()) -> None:
        self.start, self.functions, self.early = start, functions, early

    def read(self, entity_id: str, start: datetime, end: datetime) -> Result[tuple[SeriesPoint, ...]]:
        function = self.functions.get(entity_id)
        if function is None:
            return Result.unknown(note("misc.unknown_sensor", entity_id=entity_id))
        origin = self.start - _AIR_HISTORY if entity_id in self.early else self.start
        first = max(start, origin)
        points: list[SeriesPoint] = []
        if first < end:
            moments = [first]
            index = int((first - origin) / _GRID) + 1
            while (when := origin + index * _GRID) < end:
                moments.append(when)
                index += 1
            for when in moments:
                value = function(when)
                if value is not None:  # a fake sensor without a value there (the climate model's edge) gives no point
                    points.append(SeriesPoint(when, float(value)))
        return Result.valid(tuple(points))


# ---- the run -----------------------------------------------------------------------------------------------------------


def _heating_zone_entry(heat: Repository) -> str | None:
    """The id of the greenhouse entry the heat system's zone heats (the demo world knows it only there)."""
    for consumer in heat.list(HeatConsumer):
        if isinstance(consumer, HeatConsumer) and consumer.target_id:
            return consumer.target_id
    return None


class _Run:
    """One run: the copy of the world, the fake sensors, the modules and the timeline."""

    def __init__(
        self, world: DemoWorldData, scenario: Scenario, start: datetime, days: int, step: timedelta,
        latitude: float | None, longitude: float | None,
    ) -> None:  # fmt: skip
        self.scenario, self.p, self.start, self.days, self.step = scenario, scenario.params, start, days, step
        self.latitude, self.longitude = latitude, longitude
        self.events: list[SimEvent] = []
        self.entry = _copy(world.entry, ENTRY_KINDS)
        self.heat = _copy(world.heat, ENTRY_KINDS)
        self.glob = _copy(world.glob, GLOBAL_KINDS)
        self.greenhouse_id = world.greenhouse_id
        self.entry_id = _heating_zone_entry(self.heat)
        self.ok: set[str] = set()
        self.unknown: dict[str, Any] = {}
        self.circuit: Circuit | None = None
        self.spot_id: str | None = None
        self.tank_volume = 0.0
        self.inside: dict[datetime, float] = {}
        self._wire()
        self.weather = _Weather(self.p, start, self.tank_volume)
        functions = self._functions()
        self.source = _Source(start, functions, frozenset(e for e in (self.air_entity, self.humidity_entity) if e is not None))
        interfaces = Interfaces(
            time_series_source=self.source,
            notifier=SimNotifier(self._blocked),
            lock_switch=SimLockSwitch(self._blocked),
        )
        context = ModuleContext(self.entry, interfaces, self.glob)
        self.tanks, self.safety = NutrientTankModule(context), MonitoringSafetyModule(context)
        self.reminders, self.season = RemindersModule(context), SeasonClimateModule(context)
        self.notifier = interfaces.notifier
        self.clock = SimulationClock(start)

    # -- the copy gets the fake wiring (in the copy only) --

    def _wire(self) -> None:
        circuits = [c for c in self.entry.list(Circuit) if isinstance(c, Circuit) and not c.archived and c.level_source_entity]
        if not circuits:
            self.unknown["tank"] = note("simulation.no_circuit")
            return
        circuit = circuits[0]
        tanks = [t for t in self.entry.list(Tank) if isinstance(t, Tank) and t.circuit_id == circuit.id and not t.archived]
        self.tank_volume = sum(t.volume_l or 0.0 for t in tanks) or circuit.volume_l or 0.0
        self.circuit = self.entry.update(
            dataclasses.replace(
                circuit, maintenance_lock_entity_id="switch.sim_maintenance_lock", maintenance_lock_auto_off_min=self.p.lock_auto_off_min
            )
        )
        flow = self.entry.add(
            SensorAssignment(
                name=note("simulation.check_watchdog"), quantity=MeasuredQuantity.FLOW, entity_id="sensor.sim_flow",
                input_unit="L/min", scope_kind="circuit", scope_id=circuit.id,
            )
        )
        for valve in self.entry.list(PumpValve):
            if isinstance(valve, PumpValve) and valve.kind is PumpKind.VALVE and valve.circuit_id == circuit.id and valve.spot_ids:
                self.entry.update(
                    dataclasses.replace(
                        valve, flow_check=FlowCheck(flow_sensor_assignment_id=flow.id, min_flow_l_min=self.p.flow_min_l_min),
                        valve_cycle=ValveCycle(interval_min=self.p.valve_cycle_min),
                    )
                )
                self.spot_id = valve.spot_ids[0]
                break
        if self.spot_id is None:
            self.unknown["watchdog"] = note("simulation.no_circuit")

    def _assigned(self, quantity: MeasuredQuantity) -> str | None:
        """The entity of the demo's greenhouse-wide assignment of ``quantity`` (its fake sensor gets a generated series)."""
        found = [
            a for a in self.entry.list(SensorAssignment)
            if isinstance(a, SensorAssignment) and not a.archived and a.quantity is quantity and not a.scope_id
        ]  # fmt: skip
        return found[0].entity_id if found else None

    def _functions(self) -> dict[str, Any]:
        w = self.weather
        functions: dict[str, Any] = {"sensor.sim_flow": w.flow}
        # stage C2: the disease risk reads the greenhouse air: the climate model's inside temperature and the fake humidity
        self.air_entity = self._assigned(MeasuredQuantity.AIR_TEMPERATURE)
        if self.air_entity is not None:
            functions[self.air_entity] = self.inside_at
        self.humidity_entity = self._assigned(MeasuredQuantity.AIR_HUMIDITY)
        if self.humidity_entity is not None:
            functions[self.humidity_entity] = w.humidity
        else:
            self.unknown["disease"] = note("simulation.no_humidity_sensor")
        if self.circuit is not None:
            functions[self.circuit.level_source_entity] = w.level
            for tank in self.entry.list(Tank):
                if isinstance(tank, Tank) and tank.circuit_id == self.circuit.id and tank.level_source_entity:
                    functions[tank.level_source_entity] = w.level
        return functions

    # -- the timeline --

    def _day(self, when: datetime) -> int:
        zone = self.start.tzinfo
        return (when.astimezone(zone).date() - self.start.astimezone(zone).date()).days + 1

    def emit(self, kind: str, severity: str, text: Note, *, notify: bool = False) -> None:
        when = self.clock.now()
        self.events.append(SimEvent(when, self._day(when), kind, severity, text))
        if notify:
            self.notifier.notify("household", text.key, text.params)

    def _blocked(self, kind: str, data: dict[str, Any]) -> None:
        """The actuator block: what would have been sent or switched becomes a timeline event."""
        when = self.clock.now()
        if kind == "notify":
            text = note("simulation.would_notify", target=data["target"], message=Note(data["message_key"], data["data"]))
            self.events.append(SimEvent(when, self._day(when), "would_notify", INFO, text))
        elif kind == "lock":
            circuit = self.circuit.name if self.circuit is not None else ""
            text = note("simulation.would_lock", circuit=circuit, entity=data["entity_id"])
            self.events.append(SimEvent(when, self._day(when), "would_lock", INFO, text))
        else:
            text = note("simulation.would_switch", entity=data["entity_id"], command=data["command"])
            self.events.append(SimEvent(when, self._day(when), "would_switch", INFO, text))

    def _track(self, check: str, result: Result[Any]) -> Any:
        """Remember whether a check ever worked; a check that never did is reported once at the end, with its cause."""
        if result.status in (ResultStatus.VALID, ResultStatus.ESTIMATED) and result.value is not None:
            self.ok.add(check)
            return result.value
        self.unknown[check] = result.causes[0] if result.causes else result.status.value
        return None

    # -- the climate model --

    def _inside_series(self) -> None:
        greenhouse = self.entry.get(Greenhouse, self.greenhouse_id)
        thermal = greenhouse_thermal(greenhouse, self.entry_id or "", [self.heat])  # type: ignore[arg-type]
        cold = self.p.event_delta_c < 0
        h = (thermal.h_high if cold and thermal.h_high is not None else thermal.h_low)
        if h is None or h <= 0:
            self.unknown["climate"] = thermal.causes[0] if thermal.causes else note("simulation.no_circuit")
            return
        house = HouseModel.of(h, thermal.c_wh_per_k, (), 0.2)
        heating = thermal.heating
        setpoint, power = (heating.cap_c, heating.power_w or 0.0) if heating.state == "set" and heating.cap_c is not None else (None, 0.0)
        first = self.start.astimezone(UTC).date() - timedelta(days=1)
        last = (self.start + timedelta(days=self.days)).astimezone(UTC).date() + timedelta(days=1)
        dates = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        zero = (0.0,) * 24
        hourly = []
        for d in dates:
            midnight = datetime(d.year, d.month, d.day, tzinfo=UTC)
            hourly.append(HourlyDay(tuple(self.weather.outside(midnight + timedelta(hours=i)) for i in range(24)), zero, zero, zero))
        results = simulate_sequence(hourly, [zero] * len(hourly), house, None, setpoint, power, 3)
        for d, result in zip(dates, results, strict=True):
            midnight = datetime(d.year, d.month, d.day, tzinfo=UTC)
            for i, temp in enumerate(result.temps):
                self.inside[midnight + timedelta(hours=i)] = temp
        self.ok.add("climate")
        self._h_used = h

    def inside_at(self, when: datetime) -> float | None:
        utc = when.astimezone(UTC)
        return self.inside.get(utc.replace(minute=0, second=0, microsecond=0))

    # -- the checks --

    def _band(self, name: str, quantity: Note, unit: str, value: float | None, low: float, high: float) -> None:
        if value is None:
            return
        state = "low" if value < low else "high" if value > high else None
        previous = self.bands.get(name)
        if state == previous:
            return
        self.bands[name] = state
        if state == "low":
            self.emit("alarm", ALARM, note("simulation.alarm_low", quantity=quantity, value=value, unit=unit, limit=low), notify=True)
        elif state == "high":
            self.emit("alarm", ALARM, note("simulation.alarm_high", quantity=quantity, value=value, unit=unit, limit=high), notify=True)
        elif previous is not None:
            self.emit("alarm", INFO, note("simulation.alarm_cleared", quantity=quantity, value=value, unit=unit))

    def _tank(self, now: datetime) -> None:
        if self.circuit is None:
            return
        level = self.weather.level(now)
        tank = next((t for t in self.entry.list(Tank) if isinstance(t, Tank) and t.circuit_id == self.circuit.id and not t.archived), None)
        name = tank.name if tank is not None else self.circuit.name
        if level <= 0 and not self.flags.get("empty"):
            self.flags["empty"] = True
            self.emit("tank", ALARM, note("simulation.tank_empty", tank=name), notify=True)
        found = self._track("tank", self.tanks.tank_forecasts(self.circuit.id, now, 1.0))
        if not found:
            return
        for forecast in found:
            low = forecast.days_until_empty < self.p.tank_low_days
            if low and not self.flags.get("low") and level > 0:
                self.flags["low"] = True
                self.emit(
                    "tank", WARNING,
                    note("simulation.tank_low", tank=forecast.tank_name or name, days=forecast.days_until_empty, per_day=forecast.consumption_l_per_day,
                         level=forecast.level_l, limit=self.p.tank_low_days),
                    notify=True,
                )  # fmt: skip
            elif not low:
                self.flags["low"] = False

    def _watchdog(self, now: datetime) -> None:
        if self.circuit is None or self.spot_id is None:
            return
        finding = self._track("watchdog", self.safety.check_irrigation_flow(self.circuit.id, self.spot_id, now))
        if finding is None:
            return
        name = self.circuit.name
        missed, before = finding.escalation_level, self.missed
        self.missed = missed
        if missed > 0 and before == 0:
            self.emit(
                "watchdog", ALARM, note("simulation.watchdog_no_flow", spot=self._spot_name(), circuit=name, missed=missed), notify=True
            )
        elif missed == 0 and before > 0:
            self.emit("watchdog", INFO, note("simulation.watchdog_flow_back", spot=self._spot_name(), circuit=name))
            self.flags["locked"] = False
        if missed >= self.p.lock_after_missed and not self.flags.get("locked"):
            self.flags["locked"] = True
            self.emit(
                "watchdog", ALARM,
                note("simulation.watchdog_no_flow", spot=self._spot_name(), circuit=name, missed=missed), notify=True,
            )  # the escalation
            expires = now + timedelta(minutes=self.p.lock_auto_off_min)
            self.safety.request_maintenance_lock(self.circuit.id, expires, now)

    def _disease(self, now: datetime) -> None:
        """Stage C2: the disease risk of module G every full hour; a change of its level is an event (rules of thumb)."""
        if self.humidity_entity is None:
            return
        risk = self._track("disease", self.safety.disease_risk(self.greenhouse_id, now))
        if risk is None or risk.level == self.disease_level:
            return
        before, self.disease_level = self.disease_level, risk.level
        rules = list(dict.fromkeys(f.description for f in risk.findings if f.state == "fired"))  # keyed rule texts
        if risk.level == "high":
            self.emit("disease", ALARM, note("simulation.disease_high", rules=rules), notify=True)
        elif risk.level == "watch":
            self.emit("disease", WARNING, note("simulation.disease_watch", rules=rules), notify=True)
        elif before in ("watch", "high"):
            self.emit("disease", INFO, note("simulation.disease_cleared"))

    def _spot_name(self) -> str:
        spot = next((s for s in self.entry.records() if s.id == self.spot_id), None)
        return str(getattr(spot, "name", "") or self.spot_id)

    def _daily(self, now: datetime) -> None:
        self._tank_change(now)
        due = self._track("reminders", self.reminders.list_due(now))
        for item in due or ():
            if item.reminder_id not in self.seen:
                self.seen.add(item.reminder_id)
                reminder = next((r for r in self.entry.records() if r.id == item.reminder_id), None)
                self.emit("reminder", INFO, note("simulation.reminder_due", name=getattr(reminder, "name", "") or item.reminder_id), notify=True)
        self._season(now)

    def _tank_change(self, now: datetime) -> None:
        if self.circuit is None:
            return
        advice = self._track("tank_change", self.tanks.advise_tank_change(self.circuit.id, now))
        if advice is None or advice.advice == self.advice:
            return
        self.advice = advice.advice
        name = self.circuit.name
        if advice.advice == "due":
            self.emit("tank_change", WARNING, note("simulation.tank_change_due", days=advice.days_remaining, circuit=name), notify=True)
        elif advice.advice == "overdue":
            self.emit("tank_change", ALARM, note("simulation.tank_change_overdue", days=-advice.days_remaining, circuit=name), notify=True)

    def _season(self, now: datetime) -> None:
        zone = self.start.tzinfo
        today = now.astimezone(zone).date()
        forecast = [(today + timedelta(days=i), self._daily_min(today + timedelta(days=i), zone)) for i in range(_FORECAST_DAYS)]
        greenhouse = self.entry.get(Greenhouse, self.greenhouse_id)
        changed_at = last_mode_change(self.entry, greenhouse)  # type: ignore[arg-type]
        recommendation = self._track(
            "season", self.season.recommend_season_mode(self.greenhouse_id, now, forecast_min_temperature=forecast, mode_changed_at=changed_at)
        )
        if recommendation is None or not recommendation.changed or recommendation.pending_mode_id is not None:
            return
        if recommendation.season_mode_id == self.recommended:
            return
        self.recommended = recommendation.season_mode_id
        current = next((m for m in self.glob.records() if m.id == recommendation.current_mode_id), None)
        self.emit(
            "season", WARNING,
            note("simulation.season_recommended", to_mode=recommendation.season_mode_name or recommendation.season_mode_id,
                 from_mode=getattr(current, "name", None) or recommendation.current_mode_id),
        )  # fmt: skip

    def _daily_min(self, day: date, zone: Any) -> float:
        midnight = datetime(day.year, day.month, day.day, tzinfo=zone)
        return min(self.weather.outside(midnight + timedelta(hours=h)) for h in range(24))

    # -- the loop --

    def run(self) -> ScenarioResult:
        self.bands: dict[str, str | None] = {}
        self.flags: dict[str, bool] = {}
        self.missed, self.advice, self.recommended = 0, None, None
        self.disease_level: str | None = None
        self.disease_hour: datetime | None = None
        self.seen: set[str] = set()
        self.emit("info", INFO, note("simulation.started", scenario=self.scenario.name, days=self.days))
        self._inside_series()
        if self.inside:
            self.emit("info", INFO, note("simulation.thermal_basis", h=self._h_used))
        w = self.weather
        columns: dict[str, tuple[str, list[float | None]]] = {
            "ph": ("", []), "ec": ("mS/cm", []), "tank_level": ("L", []), "solution_temperature": ("°C", []),
            "outside_temperature": ("°C", []), "inside_temperature": ("°C", []), "air_humidity": ("%", []), "flow": ("L/min", []),
            "sun_elevation": ("°", []),
        }  # fmt: skip
        times: list[datetime] = []
        steps = int(self.days * 24 * 60 / (self.step.total_seconds() / 60))
        sun = NoaaSunPosition()
        located = self.latitude is not None and self.longitude is not None
        if not located:
            self.unknown["light"] = note("simulation.no_location")
        last_day = 0
        for i in range(steps):
            now = self.clock.now()
            times.append(now)
            ph, ec = w.ph(now), w.ec(now)
            inside = self.inside_at(now)
            values = {
                "ph": ph, "ec": ec, "tank_level": w.level(now), "solution_temperature": w.solution_temperature(now),
                "outside_temperature": w.outside(now), "inside_temperature": inside, "air_humidity": w.humidity(now),
                "flow": w.flow(now), "sun_elevation": None,
            }  # fmt: skip
            if located:
                position = sun.position(now, self.latitude, self.longitude, 0.0)  # type: ignore[arg-type]
                if position.value is not None:
                    values["sun_elevation"] = position.value.elevation
                    self.ok.add("light")
            for key, value in values.items():
                columns[key][1].append(value)
            day = self._day(now)
            if day != last_day:
                last_day = day
                self._daily(now)
            self._band("ph", note("simulation.quantity_ph"), "", ph, self.p.ph_low, self.p.ph_high)
            self._band("ec", note("simulation.quantity_ec"), " mS/cm", ec, self.p.ec_low, self.p.ec_high)
            self._band(
                "inside", note("simulation.quantity_inside_temperature"), " °C", inside, self.p.inside_low_c, self.p.inside_high_c
            )
            self._tank(now)
            self._watchdog(now)
            hour = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
            if hour != self.disease_hour:  # once per hour, whatever the step
                self.disease_hour = hour
                self._disease(now)
            if i + 1 < steps:
                self.clock.advance(self.step)
        self._report_skipped()
        self.emit("info", INFO, note("simulation.finished", days=self.days, events=len(self.events) + 1))
        series = tuple(
            SimSeries(key, unit, tuple(values))
            for key, (unit, values) in columns.items()
            if any(v is not None for v in values)
        )
        return ScenarioResult(
            self.scenario.id, self.start, self.days, round(self.step.total_seconds() / 60), tuple(times), tuple(self.events), series,
            tuple(parameter_rows(self.scenario)),
        )

    _h_used = 0.0

    def _report_skipped(self) -> None:
        labels = {
            "season": "simulation.check_season", "climate": "simulation.check_climate", "tank": "simulation.check_tank",
            "watchdog": "simulation.check_watchdog", "tank_change": "simulation.check_tank_change",
            "reminders": "simulation.check_reminders", "light": "simulation.check_light", "disease": "simulation.check_disease",
        }
        for check, cause in self.unknown.items():
            if check not in self.ok:
                self.emit("skipped", WARNING, note("simulation.check_skipped", check=note(labels[check]), cause=cause))


def run_scenario(  # noqa: PLR0913
    world: DemoWorldData, scenario: Scenario | str, start: datetime, days: int, step: timedelta = timedelta(hours=1),
    *, latitude: float | None = None, longitude: float | None = None,
) -> ScenarioResult:  # fmt: skip
    """Run a scenario on a COPY of the demo world, from ``start`` for ``days`` days in steps of ``step``.

    Pure and deterministic: the same inputs give the same timeline. ``world`` is never changed; nothing is switched or
    sent (the modules get the recording interfaces of ``core/simulation.py``). ``latitude`` and ``longitude`` (the site of
    Home Assistant) are only needed for the sun series; without them that series is missing and the timeline says so.
    Raises ``ValueError`` for an unknown scenario, a naive start, ``days`` outside 1..``MAX_DAYS`` or a step outside
    ``MIN_STEP_MIN``..``MAX_STEP_MIN`` minutes.
    """
    chosen = SCENARIOS.get(scenario) if isinstance(scenario, str) else scenario
    if chosen is None:
        msg = f"unknown scenario {scenario!r}"
        raise ValueError(msg)
    if start.tzinfo is None or start.utcoffset() is None:
        msg = "the start of a simulation must be timezone-aware"
        raise ValueError(msg)
    if not 1 <= days <= MAX_DAYS:
        msg = f"days must be between 1 and {MAX_DAYS}"
        raise ValueError(msg)
    minutes = step.total_seconds() / 60
    if not MIN_STEP_MIN <= minutes <= MAX_STEP_MIN:
        msg = f"the step must be between {MIN_STEP_MIN} and {MAX_STEP_MIN} minutes"
        raise ValueError(msg)
    return _Run(world, chosen, start, days, step, latitude, longitude).run()

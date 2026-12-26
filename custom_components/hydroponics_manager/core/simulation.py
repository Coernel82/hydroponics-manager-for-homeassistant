"""Simulation mode (guiding principle 9): fast-forward clock, fake sensors and the blocked actuator paths, deterministic.

Pure, stdlib only. The clock, the fake sensors and the actuator block (``SimNotifier``, ``SimLockSwitch``,
``ActuatorBlock``: every path that would switch or send something is redirected into a recorder) work here; the
scenarios run in ``core/scenarios.py`` (stage SIM). Stage C2: a ``SimulationSession`` with a demo world runs a scenario of
the fixed set from its simulated clock (``run_scenario``) and records every actuator command it is given instead of
executing it (``simulate_actuator``); module J reports the session and its scenario.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from .status import Result
from .texts import note

if TYPE_CHECKING:
    from .scenarios import ScenarioResult

#: A value generator maps the simulated time to a sensor value.
ValueGenerator = Callable[[datetime], float]


class SimulationClock:
    """Deterministic fast-forward clock. Time only moves via ``advance``; there is no wall-clock access."""

    def __init__(self, start: datetime, speed: float = 1.0) -> None:
        """Create the clock. ``start`` must be timezone-aware; ``speed`` must be positive."""
        if start.tzinfo is None or start.utcoffset() is None:
            msg = "SimulationClock start must be timezone-aware"
            raise ValueError(msg)
        if not speed > 0:
            msg = "SimulationClock speed must be positive"
            raise ValueError(msg)
        self._start = start
        self._now = start
        self.speed = float(speed)

    @property
    def start(self) -> datetime:
        """Return the start time."""
        return self._start

    def now(self) -> datetime:
        """Return the current simulated time."""
        return self._now

    def advance(self, delta: timedelta) -> datetime:
        """Advance by ``delta`` real time multiplied by ``speed``; return the new simulated time."""
        if delta < timedelta(0):
            msg = "SimulationClock cannot go backwards"
            raise ValueError(msg)
        self._now = self._now + delta * self.speed
        return self._now


@dataclass(frozen=True, slots=True)
class FakeSensor:
    """A fake sensor: a constant or a generator of the simulated time."""

    entity_id: str
    quantity: str
    value: float | ValueGenerator

    def read(self, clock: SimulationClock) -> Result[float]:
        """Return the current fake value as a valid result (simulated, never from a real device)."""
        source = self.value
        if callable(source):
            return Result.valid(float(source(clock.now())))
        return Result.valid(float(source))


@dataclass(slots=True)
class SimulationSession:
    """A clock, fake sensors and (stage C2) the demo world a scenario runs on, with the record of what it would have switched.

    ``world`` is a ``core.demo.DemoWorldData`` (never the real data); ``latitude``/``longitude`` the site for the sun series.
    ``scenario_id`` and ``last_result`` are the last scenario run; ``actuations`` every command given to ``simulate_actuator``.
    """

    clock: SimulationClock
    sensors: dict[str, FakeSensor] = field(default_factory=dict)
    world: Any = None
    latitude: float | None = None
    longitude: float | None = None
    scenario_id: str | None = None
    last_result: ScenarioResult | None = None
    actuations: list[dict[str, Any]] = field(default_factory=list)

    def add_sensor(self, sensor: FakeSensor) -> None:
        """Register a fake sensor by its entity id (replaces an existing one)."""
        self.sensors[sensor.entity_id] = sensor

    def advance(self, delta: timedelta) -> datetime:
        """Advance the simulated time."""
        return self.clock.advance(delta)

    def read(self, entity_id: str) -> Result[float]:
        """Read a fake sensor; unknown entity ids are an unknown result."""
        sensor = self.sensors.get(entity_id)
        if sensor is None:
            return Result.unknown(note("misc.unknown_sensor", entity_id=entity_id))
        return sensor.read(self.clock)

    def run_scenario(self, name: str, days: int | None = None, step: timedelta = timedelta(hours=1)) -> Result[ScenarioResult]:
        """Run the scenario ``name`` of the fixed set on the session's demo world from the simulated now (stage C2).

        ``days`` defaults to the scenario's length. The world is copied by the run and never changed; nothing is switched or
        sent. Unknown without a world or for a name outside the set; ``ValueError`` for days or a step outside the limits of
        ``core.scenarios.run_scenario``.
        """
        from .scenarios import SCENARIOS, run_scenario  # noqa: PLC0415 - the scenarios import this module

        if self.world is None:
            return Result.unknown(note("simulation.session_no_world"))
        scenario = SCENARIOS.get(name)
        if scenario is None:
            return Result.unknown(note("simulation.session_unknown_scenario", scenario=name))
        result = run_scenario(
            self.world, scenario, self.clock.now(), days or scenario.default_days, step, latitude=self.latitude, longitude=self.longitude
        )
        self.scenario_id, self.last_result = name, result
        return Result.valid(result)

    def simulate_actuator(self, entity_id: str, command: str) -> Result[bool]:
        """Record an actuator command at the simulated now instead of executing it (stage C2); never switches anything."""
        return ActuatorBlock(self._record).switch(entity_id, command)

    def _record(self, kind: str, data: dict[str, Any]) -> None:
        self.actuations.append({"time": self.clock.now(), "kind": kind, **data})


# ---- the actuator block (stage SIM) -----------------------------------------------------------------------------------

#: Called with ``(kind, data)`` for every blocked actuation: kind ``notify``, ``lock`` or ``switch``.
Sink = Callable[[str, dict[str, Any]], None]


class SimNotifier:
    """The ``Notifier`` of a simulation: sends nothing, tells the sink what it would have sent."""

    def __init__(self, sink: Sink) -> None:
        """Keep the sink."""
        self._sink = sink

    def notify(self, target: str, message_key: str, data: dict[str, Any]) -> Result[bool]:
        """Record "would notify"; never sends."""
        self._sink("notify", {"target": target, "message_key": message_key, "data": dict(data)})
        return Result.valid(True)


class SimLockSwitch:
    """The ``LockSwitch`` of a simulation: switches nothing, tells the sink what it would have locked."""

    def __init__(self, sink: Sink) -> None:
        """Keep the sink."""
        self._sink = sink

    def set_lock(self, entity_id: str, locked: bool) -> Result[bool]:  # noqa: FBT001
        """Record "would lock"; never switches."""
        self._sink("lock", {"entity_id": entity_id, "locked": bool(locked)})
        return Result.valid(True)


class ActuatorBlock:
    """Any other actuation path (a light, a pump) of a simulation: recorded, never executed."""

    def __init__(self, sink: Sink) -> None:
        """Keep the sink."""
        self._sink = sink

    def switch(self, entity_id: str, command: str) -> Result[bool]:
        """Record "would switch"; never switches."""
        self._sink("switch", {"entity_id": entity_id, "command": command})
        return Result.valid(True)

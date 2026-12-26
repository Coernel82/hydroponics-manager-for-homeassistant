"""History sources: the Home Assistant recorder and, since stage W3-E, InfluxDB 2 (read only).

``read`` blocks (recorder database, or waiting for an InfluxDB answer on the event loop): call it through
``async_run``, which runs the work in a worker thread, never on the event loop.
"""

from __future__ import annotations

import asyncio
import functools
import math
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.core import HomeAssistant

from ..core.errors import UnitError
from ..core.interfaces import SeriesPoint
from ..core.model.circuit import MeasuredQuantity, SensorAssignment
from ..core.status import Result
from ..core.units import convert
from ..core.texts import note

if TYPE_CHECKING:
    from .influx import InfluxHistory

#: ``history_source`` of a result: where its sensor history came from ("mixed": some entities from each).
HISTORY_INFLUXDB = "influxdb"
HISTORY_RECORDER = "recorder"
HISTORY_NONE = "none"
HISTORY_MIXED = "mixed"
#: Developer default: the longest wait of a worker thread for one InfluxDB read (two requests at most).
_INFLUX_WAIT_S = 25.0

#: Quantities this source converts to internal units (the others have no unit table yet).
_DIMENSIONS = {
    MeasuredQuantity.FLOW: "flow",
    MeasuredQuantity.LEVEL: "volume",
    MeasuredQuantity.AIR_TEMPERATURE: "temperature",
    MeasuredQuantity.HEATER_TEMPERATURE: "temperature",  # stage E2: the start temperature of a heater
    MeasuredQuantity.SOLUTION_TEMPERATURE: "temperature",
    MeasuredQuantity.OUTDOOR_TEMPERATURE: "temperature",
    MeasuredQuantity.COLLECTOR_TEMPERATURE: "temperature",
    MeasuredQuantity.AIR_HUMIDITY: "humidity",
    MeasuredQuantity.PAR: "ppfd",
    MeasuredQuantity.ILLUMINANCE: "illuminance",
    MeasuredQuantity.GLOBAL_IRRADIANCE: "irradiance",
    MeasuredQuantity.EC: "ec",  # stage D2: the EC drift of the tank change advice (display only)
    MeasuredQuantity.WIND_SPEED: "speed",  # stage W3-D
    MeasuredQuantity.HEATING_STATE: "binary",  # stage W3-D: on/off states as 1/0
    MeasuredQuantity.STORAGE_TEMPERATURE: "temperature",  # stage HS
    MeasuredQuantity.SUPPLY_TEMPERATURE: "temperature",
    MeasuredQuantity.RETURN_TEMPERATURE: "temperature",
    MeasuredQuantity.HEAT_QUANTITY: "energy",  # a heat meter, kWh (cumulative)
    MeasuredQuantity.ENERGY: "energy",  # an electric energy meter, kWh (cumulative)
    MeasuredQuantity.ELECTRICITY_PRICE: "price_energy",  # stage FIN: EUR/kWh, ct/kWh ...
}
#: States of a heating entity (switch, binary sensor, climate) read as on (1) or off (0); anything else is a gap.
BINARY_STATES = {"on": 1.0, "heat": 1.0, "heating": 1.0, "true": 1.0, "off": 0.0, "idle": 0.0, "false": 0.0}


def state_value(raw: str, unit: str | None, dimension: str) -> float:
    """A recorded state in internal units; a heating state maps on/off (and numbers: above 0 is on). ValueError = gap."""
    if dimension == "binary":
        text = raw.strip().casefold()
        if text in BINARY_STATES:
            return BINARY_STATES[text]
        return 1.0 if float(text) > 0 else 0.0
    return convert(float(raw), unit, dimension)


def _input_unit(assignment: SensorAssignment) -> str | None:
    """The unit the conversion gets: an EC sensor in ppm names its scale (``ppm500``/``ppm700``); without a scale the
    plain ``ppm`` stays and the conversion refuses it (no silent scale)."""
    if assignment.quantity is MeasuredQuantity.EC and assignment.input_unit == "ppm" and assignment.ppm_scale:
        return f"ppm{assignment.ppm_scale}"
    return assignment.input_unit


class RecorderTimeSeriesSource:
    """Reads states of mapped sensor entities from the recorder and converts them to internal units."""

    def __init__(self, hass: HomeAssistant, assignments: list[SensorAssignment]) -> None:
        """Map each assigned entity to its input unit and dimension (the system boundary)."""
        self._hass = hass
        self._mapping = {
            a.entity_id: (_input_unit(a), _DIMENSIONS[a.quantity])
            for a in assignments
            if not a.archived and a.quantity in _DIMENSIONS
        }

    async def async_run[T](self, func, *args) -> T:
        """Run a blocking call (that uses ``read``) in the recorder executor."""
        return await get_instance(self._hass).async_add_executor_job(func, *args)

    def read(self, entity_id: str, start: datetime, end: datetime) -> Result[tuple[SeriesPoint, ...]]:
        """Return the numeric states of ``entity_id`` in ``[start, end)`` in internal units, with the carry-in at ``start``."""
        if entity_id not in self._mapping:
            return Result.unknown(note("misc.no_sensor_assignment_with_supported", entity_id=entity_id))
        unit, dimension = self._mapping[entity_id]
        states = get_significant_states(
            self._hass,
            start,
            end,
            [entity_id],
            include_start_time_state=True,
            significant_changes_only=False,
            no_attributes=True,
        ).get(entity_id, [])
        points: list[SeriesPoint] = []
        gaps = 0
        for state in states:
            try:
                value = state_value(state.state, unit, dimension)
            except UnitError as error:
                return Result.unknown(note("misc.entity_cause", entity_id=entity_id, error=error))
            except ValueError:
                gaps += 1  # unknown / unavailable
                continue
            if not math.isfinite(value):
                gaps += 1
                continue
            # the carry-in state (value in force at ``start``) keeps its change time before ``start``
            points.append(SeriesPoint(max(state.last_changed, start), value))
        if gaps:
            return Result.estimated(tuple(points), [note(
                "misc.unavailable_or_non_numeric_states",
                gaps=gaps,
                entity_id=entity_id,
            )])
        return Result.valid(tuple(points))


class HistorySource:
    """The history source of one call (stage W3-E): InfluxDB first when configured and the entity is in the bucket, else
    the recorder. Same ``read``/``async_run`` as ``RecorderTimeSeriesSource``, so the core modules are unchanged.

    It remembers per entity where the values came from (``used``) and why InfluxDB was not used (``notes``); a handler
    adds both to its response with ``apply`` (the fallback reasons go into the response's assumptions, never into the
    series result the module sees, so a module's gap logic is unchanged). ``aggregate`` maps a quantity to a window for
    server-side means in InfluxDB (the recorder still delivers the raw values).
    """

    def __init__(
        self,
        hass: HomeAssistant,
        assignments: list[SensorAssignment],
        influx: InfluxHistory | None = None,
        aggregate: dict[MeasuredQuantity, timedelta] | None = None,
    ) -> None:
        """Map the assigned entities; the recorder part exists only when the recorder is loaded."""
        self._hass = hass
        active = [a for a in assignments if not a.archived and a.quantity in _DIMENSIONS]
        self._mapping = {a.entity_id: (_input_unit(a), _DIMENSIONS[a.quantity], a.quantity) for a in active}
        self._recorder = RecorderTimeSeriesSource(hass, assignments) if "recorder" in hass.config.components else None
        self._influx = influx
        self.aggregate = dict(aggregate or {})
        self.used: dict[str, str] = {}
        self.notes: list[str] = []
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def available(self) -> bool:
        """True when at least one source can be read."""
        return self._recorder is not None or self._influx is not None

    async def async_run[T](self, func, *args) -> T:
        """Run a blocking call (that uses ``read``) in a worker thread: the recorder executor, else the default one."""
        self._loop = asyncio.get_running_loop()
        if self._recorder is not None:
            return await get_instance(self._hass).async_add_executor_job(func, *args)
        return await self._loop.run_in_executor(None, functools.partial(func, *args))

    def read(self, entity_id: str, start: datetime, end: datetime) -> Result[tuple[SeriesPoint, ...]]:
        """The values of ``entity_id`` in ``[start, end)`` in internal units: InfluxDB, else the recorder."""
        if entity_id not in self._mapping:
            return Result.unknown(note("misc.no_sensor_assignment_with_supported", entity_id=entity_id))
        if self._influx is not None:
            result = self._read_influx(entity_id, start, end)
            if result is not None:
                self.used[entity_id] = HISTORY_INFLUXDB
                return result
        if self._recorder is None:
            self.used.setdefault(entity_id, HISTORY_NONE)
            return Result.unknown(note("misc.no_history_source_recorder_not"))
        result = self._recorder.read(entity_id, start, end)
        if result.value:
            self.used[entity_id] = HISTORY_RECORDER
        else:
            self.used.setdefault(entity_id, HISTORY_NONE)
        return result

    def _read_influx(self, entity_id: str, start: datetime, end: datetime) -> Result[tuple[SeriesPoint, ...]] | None:
        """Wait in this worker thread for the InfluxDB read on the event loop; None (and a note) to fall back."""
        loop = self._loop
        try:
            on_loop = asyncio.get_running_loop() is loop
        except RuntimeError:
            on_loop = False
        if loop is None or on_loop:  # never block the event loop
            self._note(entity_id, "not read (called outside a worker thread)")
            return None
        unit, dimension, quantity = self._mapping[entity_id]
        every = self.aggregate.get(quantity)
        assert self._influx is not None  # noqa: S101
        coro = self._influx.async_read(entity_id, start, end, unit, dimension, sorted(self._mapping), every)
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        try:
            result, reason = future.result(_INFLUX_WAIT_S)
        except TimeoutError:
            future.cancel()
            self._note(entity_id, "did not answer in time")
            return None
        except Exception as error:  # noqa: BLE001 - any failure of the optional source falls back to the recorder
            self._note(entity_id, f"read failed ({type(error).__name__})")
            return None
        if result is None:
            if reason:
                self._note(entity_id, reason)
            return None
        if every is not None:
            self._note(entity_id, f"values are means over {int(every.total_seconds() // 60)} min computed by InfluxDB", fallback=False)
        return result

    def _note(self, entity_id: str, reason: str, *, fallback: bool = True) -> None:
        text = f"InfluxDB {reason} for {entity_id!r}" + ("; the recorder is used" if fallback else "")
        if text not in self.notes:
            self.notes.append(text)

    def report(self) -> dict[str, Any]:
        """``history_source`` (influxdb, recorder, mixed or none) and ``history_sources`` per entity read."""
        found = {source for source in self.used.values() if source != HISTORY_NONE}
        overall = HISTORY_NONE if not found else found.pop() if len(found) == 1 else HISTORY_MIXED
        return {"history_source": overall, "history_sources": dict(sorted(self.used.items()))}

    def apply(self, response: dict[str, Any]) -> dict[str, Any]:
        """Add the report to a result response and the fallback notes to its assumptions."""
        response.update(self.report())
        if self.notes:
            response["assumptions"] = [*response.get("assumptions", []), *self.notes]
        return response


def recorder_coverage(hass: HomeAssistant, entity_ids: list[str]) -> dict[str, tuple[datetime, datetime]]:
    """Oldest and newest recorded state change per entity (what the recorder still keeps). Blocking: recorder executor."""
    from homeassistant.components.recorder.history import state_changes_during_period  # noqa: PLC0415

    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    found: dict[str, tuple[datetime, datetime]] = {}
    for entity_id in entity_ids:
        ends = []
        for descending in (False, True):
            states = state_changes_during_period(
                hass, epoch, None, entity_id, no_attributes=True, descending=descending, limit=1, include_start_time_state=False
            ).get(entity_id, [])
            if states:
                ends.append(states[0].last_changed)
        if len(ends) == 2:  # noqa: PLR2004
            found[entity_id] = (ends[0], ends[1])
    return found


async def async_recorder_coverage(hass: HomeAssistant, entity_ids: list[str]) -> dict[str, tuple[datetime, datetime]] | None:
    """``recorder_coverage`` in the recorder executor; None when the recorder is not loaded."""
    if "recorder" not in hass.config.components:
        return None
    if not entity_ids:
        return {}
    return await get_instance(hass).async_add_executor_job(recorder_coverage, hass, entity_ids)

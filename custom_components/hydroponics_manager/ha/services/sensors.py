"""Sensor assignments: a measured quantity mapped to a Home Assistant entity (generic, nothing hardcoded).

A sensor of a heat system lives in the store of its heat-system entry, next to the heat system (stage D3, developer
decision 27); every other assignment lives in the store of its greenhouse entry.
"""

import dataclasses

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv

from ...const import ENTRY_TYPE_HEAT_SYSTEM, simulation_mode_on
from ...core.model.circuit import Circuit, MeasuredQuantity, SensorAssignment
from ...core.model.lighting import LightZone
from ...core.influx import CACHE_TTL_S, EXISTENCE_TTL_S, RATE_LIMIT_PER_MINUTE, InfluxQueryError
from ...core.influx_write import DEFAULT_MEASUREMENT_PREFIX, MEASUREMENT_SUFFIXES, SOURCE_TAG, WRITE_INTERVAL
from ...core.sensors import HEAT_SYSTEM_SCOPE
from ..timeseries import HISTORY_INFLUXDB, HISTORY_NONE, HISTORY_RECORDER, async_recorder_coverage
from .common import (
    _FLOAT,
    ATTR_ASSIGNMENT_ID,
    ATTR_ENTITY,
    ATTR_ENTRY_ID,
    ATTR_INPUT_UNIT,
    ATTR_QUANTITY,
    ATTR_SCOPE,
    ATTR_SCOPE_KIND,
    ATTR_VALID_MAX,
    ATTR_VALID_MIN,
    _commit,
    _get_active,
    _get_loaded_entry,
    _iso,
    _resolve,
    _resolve_heat_system,
    _service_error,
)

_SENSOR_QUANTITIES = [
    q.value for q in MeasuredQuantity
    if q.value not in ("light", "temperature", "level")
]  # fmt: skip

ASSIGN_SENSOR_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_QUANTITY): vol.In(_SENSOR_QUANTITIES),
        vol.Required(ATTR_ENTITY): cv.entity_id,
        vol.Optional(ATTR_SCOPE_KIND): vol.In(["greenhouse", "circuit", "light_zone", "heat_system"]),
        vol.Optional(ATTR_SCOPE): cv.string,
        vol.Optional(ATTR_INPUT_UNIT): cv.string,
        vol.Optional(ATTR_VALID_MIN): _FLOAT,
        vol.Optional(ATTR_VALID_MAX): _FLOAT,
    }
)

LIST_SENSORS_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})

HISTORY_SOURCES_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})

INFLUX_WRITE_STATUS_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})

UNASSIGN_SENSOR_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_ASSIGNMENT_ID): cv.string})


async def _async_assign_sensor(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Map a measured quantity to a Home Assistant entity (generic setup, nothing hardcoded).

    The unit is taken from the entity (``unit_of_measurement``) unless given; without any unit the assignment is refused,
    because a missing unit would block automatic use. A new assignment for the same quantity and scope replaces the old one
    (archived, not deleted). A sensor of a heat system (developer decision 27) is called with a greenhouse entry and the
    heat system as the place (its entry id, heat system id or name), or with the heat-system entry itself; it is stored
    in the heat-system entry, whose id the response names.
    """
    entry = _get_loaded_entry(hass, call.data[ATTR_ENTRY_ID])
    quantity = MeasuredQuantity(call.data[ATTR_QUANTITY])
    entity_id = call.data[ATTR_ENTITY]
    state = hass.states.get(entity_id)
    unit = call.data.get(ATTR_INPUT_UNIT) or (state.attributes.get("unit_of_measurement") if state else None)
    if quantity in (MeasuredQuantity.HEATING_STATE, MeasuredQuantity.EMHASS_STATUS):
        unit = "state"  # stage W3-D: on/off, no unit (read as 1/0); stage E1: the EMHASS optimisation status is a text
    if not unit:
        raise _service_error("sensor_unit_missing", entity=entity_id)
    scope_kind = call.data.get(ATTR_SCOPE_KIND)
    scope = call.data.get(ATTR_SCOPE)
    if entry.runtime_data.entry_type == ENTRY_TYPE_HEAT_SYSTEM:
        # A heat-system entry holds the sensors of its own heat system only.
        if scope_kind not in (None, HEAT_SYSTEM_SCOPE) or (scope and _resolve_heat_system(hass, scope)[0].entry_id != entry.entry_id):
            raise _service_error("sensor_scope_heat_system_only", target=entry.title)
        scope_kind, scope = HEAT_SYSTEM_SCOPE, entry.entry_id
    if scope_kind == "greenhouse":
        scope_kind = None
    if quantity in (MeasuredQuantity.EMHASS_PLAN, MeasuredQuantity.EMHASS_STATUS) and scope_kind != "light_zone":
        raise _service_error("sensor_scope_light_zone_only", quantity=quantity.value)  # stage E1: one plan per zone, never shared
    if scope_kind in ("circuit", "light_zone", HEAT_SYSTEM_SCOPE) and not scope:
        raise _service_error("sensor_scope_missing", kind=scope_kind)
    target = entry
    scope_id = None
    if scope_kind == "circuit":
        scope_id = _resolve(entry.runtime_data.repository, Circuit, scope).id
    elif scope_kind == "light_zone":
        scope_id = _resolve(entry.runtime_data.repository, LightZone, scope).id
    elif scope_kind == HEAT_SYSTEM_SCOPE:
        target, scope_id = _resolve_heat_system(hass, scope)  # stored with the heat system (decision 27)
    # All checks first: the replaced assignment is archived only once the new one is valid.
    assignment = SensorAssignment(
        name=f"{quantity.value} {entity_id}",
        quantity=quantity,
        entity_id=entity_id,
        input_unit=unit,
        valid_min=call.data.get(ATTR_VALID_MIN),
        valid_max=call.data.get(ATTR_VALID_MAX),
        scope_kind=scope_kind,
        scope_id=scope_id,
    )
    assignment.validate()
    repo = target.runtime_data.repository
    for old in repo.list(SensorAssignment):
        if isinstance(old, SensorAssignment) and old.quantity is quantity and old.scope_kind == scope_kind and old.scope_id == scope_id:
            # several temperature sensors can sit in one heat storage (top, middle, bottom): only the same entity is replaced
            if quantity is MeasuredQuantity.STORAGE_TEMPERATURE and old.entity_id != entity_id:
                continue
            repo.update(dataclasses.replace(old, archived=True))
    repo.add(assignment)
    _commit(hass, target)
    return {"assignment_id": assignment.id, "unit": unit, "entry_id": target.entry_id}


async def _async_list_sensors(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The sensor assignments stored in a greenhouse entry, or in a heat-system entry (its heat system's sensors)."""
    entry = _get_loaded_entry(hass, call.data[ATTR_ENTRY_ID])
    rows = []
    for a in entry.runtime_data.repository.list(SensorAssignment):
        if not isinstance(a, SensorAssignment):
            continue
        state = hass.states.get(a.entity_id)
        rows.append(
            {
                "assignment_id": a.id,
                "quantity": a.quantity.value,
                "entity_id": a.entity_id,
                "input_unit": a.input_unit,
                "scope_kind": a.scope_kind,
                "scope_id": a.scope_id,
                "state": state.state if state else None,
                "entity_exists": state is not None,
                "calibrated_at": _iso(a.calibrated_at),
                "calibration_interval_days": a.calibration_interval_days,
            }
        )
    return {"sensors": rows}


async def _async_unassign_sensor(hass: HomeAssistant, call: ServiceCall) -> None:
    """Archive an assignment of a greenhouse or heat-system entry (never deleted)."""
    entry = _get_loaded_entry(hass, call.data[ATTR_ENTRY_ID])
    repo = entry.runtime_data.repository
    repo.update(dataclasses.replace(_get_active(repo, SensorAssignment, call.data[ATTR_ASSIGNMENT_ID]), archived=True))
    _commit(hass, entry)


async def _async_history_sources(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Coverage of the history sources (stage W3-E): per active sensor assignment of the entry, whether InfluxDB and the
    recorder hold its values, with the first and last time, and which source a history read would use.

    Read only: one InfluxDB query (all sensors at once, counted by the rate limit) and two recorder lookups per sensor.
    Never names the url or the token.
    """
    entry = _get_loaded_entry(hass, call.data[ATTR_ENTRY_ID])
    assignments = [
        a for a in entry.runtime_data.repository.list(SensorAssignment) if isinstance(a, SensorAssignment) and not a.archived
    ]
    ids = sorted({a.entity_id for a in assignments})
    influx = getattr(entry.runtime_data, "influx", None)
    influx_info: dict = {
        "configured": influx is not None,
        "status": "not_configured",
        "error": None,
        "bucket": influx.settings.bucket if influx is not None else None,
        "org": influx.settings.org if influx is not None else None,
        "refused": bool(influx is not None and influx.refused),
        "rate_limit_per_minute": RATE_LIMIT_PER_MINUTE,
        "cache_ttl_s": CACHE_TTL_S,
        "coverage_ttl_s": EXISTENCE_TTL_S,
    }
    coverage: dict = {}
    if influx is not None:
        influx_info["status"] = "ok"
        if ids:
            try:
                coverage = await influx.async_coverage(ids, fresh=True)
            except InfluxQueryError as error:
                influx_info["status"], influx_info["error"] = "error", error.reason
        influx_info["refused"] = influx.refused
    recorded = await async_recorder_coverage(hass, ids)
    rows = []
    for a in sorted(assignments, key=lambda x: (x.quantity.value, x.entity_id)):
        in_influx = coverage.get(a.entity_id)
        in_recorder = recorded.get(a.entity_id) if recorded is not None else None
        influx_known = influx is not None and influx_info["status"] == "ok"
        source = HISTORY_INFLUXDB if in_influx else HISTORY_RECORDER if in_recorder else HISTORY_NONE
        rows.append(
            {
                "assignment_id": a.id,
                "entity_id": a.entity_id,
                "quantity": a.quantity.value,
                "influxdb": {
                    "found": bool(in_influx) if influx_known else None,
                    "first": _iso(in_influx.first) if in_influx else None,
                    "last": _iso(in_influx.last) if in_influx else None,
                    "measurements": list(in_influx.measurements) if in_influx else [],
                },
                "recorder": {
                    "found": bool(in_recorder) if recorded is not None else None,
                    "first": _iso(in_recorder[0]) if in_recorder else None,
                    "last": _iso(in_recorder[1]) if in_recorder else None,
                },
                "source": source,
            }
        )
    return {"influxdb": influx_info, "recorder": {"loaded": recorded is not None}, "sensors": rows}


async def _async_influx_write_status(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """State of the optional InfluxDB writing (stage IW): switch, last attempt and write, counts, last error; stage Q: the
    values are computed once per clock hour and only the changed ones are sent (``unchanged_attempts``, ``last_unchanged_points``).

    Read only: sends nothing, makes no InfluxDB request. Never names the url or the token. The demo world has no writer
    (it never writes) and reports ``demo``.
    """
    entry = _get_loaded_entry(hass, call.data[ATTR_ENTRY_ID])
    data = entry.runtime_data
    writer = getattr(data, "influx_writer", None)
    base = {
        "measurement_prefix": DEFAULT_MEASUREMENT_PREFIX,
        "measurements": [DEFAULT_MEASUREMENT_PREFIX + suffix for suffix in MEASUREMENT_SUFFIXES],
        "source_tag": SOURCE_TAG,
        "interval_s": int(WRITE_INTERVAL.total_seconds()),
    }
    if getattr(data, "is_demo", False):
        return {**base, "state": "demo", "enabled": False, "configured": False}
    if writer is None:
        return {**base, "state": "not_configured", "enabled": False, "configured": False}
    status = writer.status
    simulation = simulation_mode_on(entry.options)  # stage C2: nothing is written while the simulation mode is on
    state = (
        "off" if not writer.enabled else "simulation" if simulation else "refused" if writer.refused else "error" if status.last_error else "on"
    )
    next_not_before = status.next_not_before()
    return {
        **base,
        "state": state,
        "configured": True,
        "enabled": writer.enabled,
        "bucket": writer.history.settings.bucket,
        "org": writer.history.settings.org,
        "refused": writer.refused,
        "last_attempt": _iso(status.last_attempt),
        "last_write": _iso(status.last_write),
        "next_not_before": _iso(next_not_before),
        "writes": status.writes,
        "points": status.points,
        "failures": status.failures,
        "last_points": status.last_points,
        "last_error": status.last_error,
        "last_skipped": status.last_skipped,
        "written_measurements": sorted(status.measurements),
        "change_only": True,
        "unchanged_attempts": status.unchanged,
        "last_unchanged_points": status.last_unchanged_points,
        "remembered_series": len(writer.written),
        # stage C2: the queue of Interfaces.time_series_sink and the heat systems written under no greenhouse (several, none linked)
        "queued_points": writer.sink.pending(),
        "unscoped_heat_systems": writer.unscoped_heat_systems,
        "simulation_mode": simulation,
    }

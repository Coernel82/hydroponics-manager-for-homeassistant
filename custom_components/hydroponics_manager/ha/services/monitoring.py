"""Monitoring and safety: valves and irrigation check, maintenance lock, disease risk and thresholds (module G)."""

import dataclasses
from datetime import datetime, timedelta
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE
from ...core.disease_defaults import DEFAULTS as DISEASE_DEFAULTS
from ...core.interfaces import Interfaces
from ...core.model.circuit import (
    Circuit,
    FlowCheck,
    MeasuredQuantity,
    PumpKind,
    PumpValve,
    SensorAssignment,
    ValveCycle,
)
from ...core.model.container import Spot
from ...core.model.greenhouse import Greenhouse
from ...core.modules import ALL_MODULES, ModuleContext
from ...core.night import night_hours_for
from ...core.serde import to_dict
from ..data import HydroponicsConfigEntry
from ..lock import HassLockSwitch
from .common import (
    _DATETIME,
    _FLOAT,
    _MINUTES,
    _NAME,
    _NO_RECORDER,
    _POSITIVE,
    _SECONDS,
    ATTR_AUTO_OFF_MIN,
    ATTR_CIRCUIT,
    ATTR_ENTITY,
    ATTR_ENTRY_ID,
    ATTR_FLOW_ENTITY,
    ATTR_FLOW_UNIT,
    ATTR_INTERVAL_MIN,
    ATTR_LOCK_ENTITY,
    ATTR_MIN_FLOW,
    ATTR_MINUTES,
    ATTR_NAME,
    ATTR_OPEN_S,
    ATTR_SPOT,
    ATTR_SPOTS,
    ATTR_THRESHOLDS,
    ATTR_WHEN,
    _commit,
    _get_active,
    _get_entry,
    _global,
    _greenhouse_id,
    _recorder_module,
    _resolve,
    _result_response,
    _service_error,
    _site,
)

LIST_DISEASE_THRESHOLDS_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})

DISEASE_RISK_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_WHEN): _DATETIME})

SET_DISEASE_THRESHOLDS_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_THRESHOLDS, default=dict): {cv.string: _FLOAT}}
)

CONFIGURE_LOCK_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CIRCUIT): _NAME,
        vol.Required(ATTR_LOCK_ENTITY): cv.entity_id,
        vol.Required(ATTR_AUTO_OFF_MIN): _MINUTES,
    }
)
REQUEST_LOCK_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_CIRCUIT): _NAME, vol.Required(ATTR_MINUTES): _MINUTES}
)
RELEASE_LOCK_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_CIRCUIT): _NAME})

CREATE_VALVE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_NAME): _NAME,
        vol.Required(ATTR_ENTITY): cv.entity_id,
        vol.Required(ATTR_CIRCUIT): _NAME,
        vol.Required(ATTR_SPOTS): vol.All(cv.ensure_list, [_NAME], vol.Length(min=1)),
        vol.Optional(ATTR_INTERVAL_MIN): _MINUTES,
        vol.Optional(ATTR_OPEN_S): _SECONDS,
        vol.Optional(ATTR_FLOW_ENTITY): cv.entity_id,
        vol.Optional(ATTR_FLOW_UNIT): _NAME,
        vol.Optional(ATTR_MIN_FLOW): _POSITIVE,
    }
)

IRRIGATION_CHECK_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CIRCUIT): _NAME,
        vol.Required(ATTR_SPOT): _NAME,
    }
)


async def async_disease_result(hass: HomeAssistant, entry: HydroponicsConfigEntry, when: datetime, sources: list | None = None) -> Any:
    """Disease risk of a greenhouse entry at ``when`` from the sensor history; ``None`` without a history source.

    ``sources`` (stage W3-E) receives the history source, so the caller can report where the history came from.
    """
    built = _recorder_module(hass, entry, "G")
    if built is None:
        return None
    module, source = built
    if sources is not None:
        sources.append(source)
    latitude, longitude, _elevation, _zone = await _site(hass, entry)
    try:
        night = night_hours_for(latitude, longitude)  # night-only rules count the hours with the sun below the horizon
    except ValueError:
        night = None  # bad site: all hours count, the result says so
    return await source.async_run(module.disease_risk, _greenhouse_id(entry), when, night)


async def _async_disease_risk(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    sources: list = []
    result = await async_disease_result(hass, entry, call.data.get(ATTR_WHEN) or dt_util.utcnow(), sources)
    return _NO_RECORDER if result is None else _result_response(result, sources[0] if sources else None)


async def _async_set_disease_thresholds(hass: HomeAssistant, call: ServiceCall) -> None:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    # Replaces the overrides; keys are '<rule>.<threshold|hours|severity>' and 'leaf_air_offset_k'. Empty = defaults only.
    data.repository.update(dataclasses.replace(greenhouse, disease_thresholds=dict(call.data[ATTR_THRESHOLDS])))
    _commit(hass, entry)


async def _async_list_disease_thresholds(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """All disease-risk thresholds with default, effective value, override flag and provenance. Read-only."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    overrides = greenhouse.disease_thresholds or {}
    return {
        "rows": [
            {
                "key": d.key,
                "default": d.value,
                "value": overrides.get(d.key, d.value),
                "override": d.key in overrides,
                "unit": d.unit,
                "provenance_kind": d.provenance_kind,
                "evidence": d.evidence,
                "source_url": d.source_url,
                "note": d.note,
            }
            for d in DISEASE_DEFAULTS.values()
        ]
    }


async def _async_create_valve(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    data = call.data
    circuit = _resolve(repo, Circuit, data[ATTR_CIRCUIT])
    spots = tuple(_resolve(repo, Spot, name).id for name in data[ATTR_SPOTS])
    flow_check = None
    if ATTR_FLOW_ENTITY in data:
        if ATTR_FLOW_UNIT not in data:
            raise _service_error("flow_unit_required")
        assignment = repo.add(
            SensorAssignment(
                name=f"{data[ATTR_NAME]} flow",
                quantity=MeasuredQuantity.FLOW,
                entity_id=data[ATTR_FLOW_ENTITY],
                input_unit=data[ATTR_FLOW_UNIT],
            )
        )
        flow_check = FlowCheck(flow_sensor_assignment_id=assignment.id, min_flow_l_min=data.get(ATTR_MIN_FLOW))
    valve = repo.add(
        PumpValve(
            name=data[ATTR_NAME],
            kind=PumpKind.VALVE,
            circuit_id=circuit.id,
            entity_id=data[ATTR_ENTITY],
            valve_cycle=ValveCycle(interval_min=data.get(ATTR_INTERVAL_MIN), open_s=data.get(ATTR_OPEN_S)),
            flow_check=flow_check,
            spot_ids=spots,
        )
    )
    _commit(hass, entry)
    return {"valve_id": valve.id}


async def _async_irrigation_check(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    circuit = _resolve(repo, Circuit, call.data[ATTR_CIRCUIT])
    spot = _resolve(repo, Spot, call.data[ATTR_SPOT])
    built = _recorder_module(hass, entry, "G")
    if built is None:
        return dict(_NO_RECORDER)
    module, source = built
    result = await source.async_run(module.check_irrigation_flow, circuit.id, spot.id, dt_util.utcnow())
    return _result_response(result, source)


async def _async_configure_lock(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    circuit = _resolve(repo, Circuit, call.data[ATTR_CIRCUIT])
    updated = dataclasses.replace(
        circuit,
        maintenance_lock_entity_id=call.data[ATTR_LOCK_ENTITY],
        maintenance_lock_auto_off_min=call.data[ATTR_AUTO_OFF_MIN],
    )
    updated.validate()
    repo.update(updated)
    _commit(hass, entry)
    return {"circuit_id": circuit.id}


async def _lock_module(hass: HomeAssistant, call: ServiceCall) -> tuple[Any, Circuit]:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    circuit = _resolve(repo, Circuit, call.data[ATTR_CIRCUIT])
    context = ModuleContext(
        repository=repo,
        interfaces=Interfaces(lock_switch=HassLockSwitch(hass)),
        global_repository=_global(hass).repository,
    )
    return ALL_MODULES["G"](context), circuit


async def _async_request_lock(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    module, circuit = await _lock_module(hass, call)
    now = dt_util.utcnow()
    expires_at = now + timedelta(minutes=call.data[ATTR_MINUTES])
    return _result_response(await hass.async_add_executor_job(module.request_maintenance_lock, circuit.id, expires_at, now))


async def _async_release_lock(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    module, circuit = await _lock_module(hass, call)
    return _result_response(await hass.async_add_executor_job(module.release_maintenance_lock, circuit.id))

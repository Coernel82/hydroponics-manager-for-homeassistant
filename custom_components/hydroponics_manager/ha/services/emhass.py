"""EMHASS (stage E1): the setting of a light zone and the EMHASS view with the prompt.

The integration never calls EMHASS and never edits its configuration (owner decision 2026-11-05). ``set_light_zone_emhass``
stores what the user chose for a light zone (the deferrable load index, the follow mode, the split choice, the startup penalty)
and assigns the zone's EMHASS plan sensor and optional status sensor (sensor assignments with the scope of the zone, quantities
``emhass_plan`` and ``emhass_status``). ``emhass_overview`` answers the setting, the load each zone offers now and the prompt an
AI reads to build the user's EMHASS automation. Every call names a greenhouse entry, so a call in the demo world reads and
writes the demo world (``ha/world.py``); the load sensors exist for the real data only.

Stage E2: ``set_heater_emhass`` stores the setting of an electric heater of the greenhouse (the deferrable load index, the follow
mode, the control entity) and assigns its plan, status and start temperature sensors (scope ``heater``); ``emhass_overview`` also
answers every heater with its thermal parameters and adds the heater section to the prompt; ``heater_control_status`` answers what
the heater control would do now and its log. The load index is unique over the light zones and the heaters of a greenhouse.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE, module_enabled
from ...core.emhass import (
    EMHASS_DOCS_VERSION,
    EMHASS_NAMES_SINCE,
    PromptZone,
    build_prompt,
    lights_prompt_sections,
    parameter_rows,
    plan_entity_suggestion,
)
from ...core.emhass_heater import HeaterSource, PromptHeater, heater_prompt_sections
from ...core.emhass_heater import parameter_rows as heater_parameter_rows
from ...core.heater_control import HeaterDecision
from ...core.model.greenhouse import EmhassHeater, Greenhouse
from ...core.model.heat import HeaterSwitchEvent
from ...core.model.circuit import MeasuredQuantity, SensorAssignment
from ...core.model.lighting import EmhassLoad, LightZone
from ...core.serde import to_dict
from ...core.texts import Note, note
from ..emhass import (
    async_heater_thermals,
    async_offers,
    emhass_heaters,
    emhass_zones,
    heater_assignment,
    heater_entity_id,
    load_entity_id,
    zone_assignment,
    zone_lights,
)
from ..heater_control import evaluate_heaters, heater_release_is_on
from ..light_control import is_demo_world, release_is_on
from .common import (
    _FLOAT,
    ATTR_CLEAR,
    ATTR_ENTRY_ID,
    ATTR_LIGHT_ZONE,
    _commit,
    _entries,
    _heater_sources,
    resolve_heater,
    _get_active,
    _get_entry,
    _global,
    _resolve,
    _service_error,
)

ATTR_LOAD_INDEX = "load_index"
ATTR_FOLLOW = "follow"
ATTR_SINGLE_CONSTANT = "single_constant"
ATTR_STARTUP_PENALTY = "startup_penalty"
ATTR_PLAN_ENTITY = "plan_entity_id"
ATTR_STATUS_ENTITY = "status_entity_id"
_CLEARABLE = ("emhass", ATTR_STARTUP_PENALTY, ATTR_STATUS_ENTITY)

SET_LIGHT_ZONE_EMHASS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_LIGHT_ZONE): cv.string,
        vol.Optional(ATTR_LOAD_INDEX): vol.All(vol.Coerce(int), vol.Range(min=0, max=99)),
        vol.Optional(ATTR_FOLLOW): cv.boolean,
        vol.Optional(ATTR_SINGLE_CONSTANT): cv.boolean,
        vol.Optional(ATTR_STARTUP_PENALTY): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Optional(ATTR_PLAN_ENTITY): cv.entity_id,
        vol.Optional(ATTR_STATUS_ENTITY): cv.entity_id,
        vol.Optional(ATTR_CLEAR, default=[]): vol.All(cv.ensure_list, [vol.In(_CLEARABLE)]),
    }
)

EMHASS_OVERVIEW_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})

ATTR_HEATER = "heater"
ATTR_CONTROL_ENTITY = "control_entity_id"
ATTR_TEMPERATURE_ENTITY = "temperature_entity_id"
_HEATER_CLEARABLE = ("emhass", ATTR_CONTROL_ENTITY, ATTR_STATUS_ENTITY, ATTR_TEMPERATURE_ENTITY)

SET_HEATER_EMHASS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_HEATER): cv.string,
        vol.Optional(ATTR_LOAD_INDEX): vol.All(vol.Coerce(int), vol.Range(min=0, max=99)),
        vol.Optional(ATTR_FOLLOW): cv.boolean,
        vol.Optional(ATTR_CONTROL_ENTITY): cv.entity_id,
        vol.Optional(ATTR_PLAN_ENTITY): cv.entity_id,
        vol.Optional(ATTR_STATUS_ENTITY): cv.entity_id,
        vol.Optional(ATTR_TEMPERATURE_ENTITY): cv.entity_id,
        vol.Optional(ATTR_CLEAR, default=[]): vol.All(cv.ensure_list, [vol.In(_HEATER_CLEARABLE)]),
    }
)
HEATER_CONTROL_STATUS_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional("log_limit", default=20): vol.All(vol.Coerce(int), vol.Range(min=0, max=500))}
)


def _assign(repo: Any, zone_id: str, quantity: MeasuredQuantity, entity_id: str | None, unit: str) -> None:
    """Replace the zone's assignment of ``quantity`` (the old one is archived, never deleted); ``None`` only archives."""
    old = zone_assignment(repo, zone_id, quantity)
    if old is not None and old.entity_id == entity_id:
        return
    if old is not None:
        repo.update(dataclasses.replace(old, archived=True))
    if entity_id:
        repo.add(SensorAssignment(
            name=f"{quantity.value} {entity_id}", quantity=quantity, entity_id=entity_id, input_unit=unit,
            scope_kind="light_zone", scope_id=zone_id,
        ))  # fmt: skip


async def _async_set_light_zone_emhass(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Store the EMHASS setting of a light zone and its plan and status sensors. Nothing is sent to EMHASS.

    The first call needs ``load_index`` (the index the user chose in EMHASS; nothing is assumed). An index another active zone
    of the greenhouse uses is refused. The follow mode is off unless the call switches it on. ``clear: [emhass]`` removes the
    setting and archives both sensor assignments of the zone.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    zone = _resolve(repo, LightZone, call.data[ATTR_LIGHT_ZONE])  # an archived zone is refused here
    clear = list(dict.fromkeys(call.data[ATTR_CLEAR]))
    both = sorted(key for key in clear if key in call.data)
    if both:
        raise _service_error("value_set_and_cleared", field=", ".join(both))
    if "emhass" in clear:
        given = sorted(k for k in (ATTR_LOAD_INDEX, ATTR_FOLLOW, ATTR_SINGLE_CONSTANT, ATTR_STARTUP_PENALTY, ATTR_PLAN_ENTITY) if k in call.data)
        if given:
            raise _service_error("value_set_and_cleared", field=", ".join(["emhass", *given]))
        repo.update(dataclasses.replace(zone, emhass=None))
        for quantity in (MeasuredQuantity.EMHASS_PLAN, MeasuredQuantity.EMHASS_STATUS):
            _assign(repo, zone.id, quantity, None, "")
        _commit(hass, entry)
        _refresh(entry)
        return {"light_zone_id": zone.id, "emhass": None}
    current = zone.emhass
    if current is None and ATTR_LOAD_INDEX not in call.data:
        raise _service_error("emhass_load_index_required", zone=zone.name)
    setting = current or EmhassLoad(load_index=call.data[ATTR_LOAD_INDEX])
    changes: dict[str, Any] = {
        field: call.data[key]
        for key, field in (
            (ATTR_LOAD_INDEX, "load_index"), (ATTR_FOLLOW, "follow"), (ATTR_SINGLE_CONSTANT, "single_constant"),
            (ATTR_STARTUP_PENALTY, "startup_penalty"),
        )
        if key in call.data
    }  # fmt: skip
    if ATTR_STARTUP_PENALTY in clear:
        changes["startup_penalty"] = None
    setting = dataclasses.replace(setting, **changes)
    other = next((z for z in emhass_zones(repo) if z.id != zone.id and z.emhass is not None and z.emhass.load_index == setting.load_index), None)
    if other is not None:
        raise _service_error("emhass_load_index_taken", index=setting.load_index, zone=other.name)
    taken = next((key for key, h in emhass_heaters(entry).items() if h.load_index == setting.load_index), None)
    if taken is not None:  # stage E2: one EMHASS configuration, so the index is unique over the zones and the heaters
        raise _service_error("emhass_load_index_taken", index=setting.load_index, zone=_heater_name(hass, entry, taken))
    updated = dataclasses.replace(zone, emhass=setting)
    repo.update(updated)  # validates the zone with its setting before anything else is stored
    if ATTR_PLAN_ENTITY in call.data:
        state = hass.states.get(call.data[ATTR_PLAN_ENTITY])
        unit = (state.attributes.get("unit_of_measurement") if state is not None else None) or "W"
        _assign(repo, zone.id, MeasuredQuantity.EMHASS_PLAN, call.data[ATTR_PLAN_ENTITY], unit)
    if ATTR_STATUS_ENTITY in call.data or ATTR_STATUS_ENTITY in clear:
        _assign(repo, zone.id, MeasuredQuantity.EMHASS_STATUS, call.data.get(ATTR_STATUS_ENTITY), "state")
    _commit(hass, entry)
    _refresh(entry)
    plan = zone_assignment(repo, zone.id, MeasuredQuantity.EMHASS_PLAN)
    status = zone_assignment(repo, zone.id, MeasuredQuantity.EMHASS_STATUS)
    return {
        "light_zone_id": zone.id, "emhass": to_dict(setting), "plan_entity_id": plan.entity_id if plan else None,
        "status_entity_id": status.entity_id if status else None,
    }  # fmt: skip


def _refresh(entry: Any) -> None:
    controller = getattr(entry.runtime_data, "emhass", None)
    if controller is not None:
        controller.request_refresh()


async def _async_emhass_overview(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The EMHASS view: per light zone the setting, the assigned sensors, the load it offers now; and the prompt. Read only.

    The load is computed now (not taken from the sensors), so it also shows for a zone without a setting and in the demo world.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    lights_on, heaters_on = module_enabled(entry.options, "E"), module_enabled(entry.options, "L")
    if not lights_on and not heaters_on:  # stage C2: the view belongs to E (grow lights) and L (heaters); refused only when both are off
        raise _service_error("module_disabled", module="E, L", target=entry.title)
    repo = entry.runtime_data.repository
    zones = [z for z in repo.list(LightZone) if isinstance(z, LightZone) and not z.archived] if lights_on else []
    now = dt_util.now()
    offers = await async_offers(hass, entry, [z.id for z in zones], now, global_repository=_global(hass).repository) if zones else {}
    real = not entry.runtime_data.is_demo
    rows: list[dict[str, Any]] = []
    prompt_zones: list[PromptZone] = []
    for zone in zones:
        setting = zone.emhass
        plan = zone_assignment(repo, zone.id, MeasuredQuantity.EMHASS_PLAN)
        status = zone_assignment(repo, zone.id, MeasuredQuantity.EMHASS_STATUS)
        result = offers.get(zone.id)
        load = result.value if result is not None else None
        sensor = load_entity_id(hass, entry.entry_id, zone.id) if real and setting is not None else None
        lights = [g.entity_id for g in zone_lights(repo, zone) if g.entity_id]
        reason = (load.reason() if load is not None else None) if setting is not None else None
        if setting is not None and load is None:
            reason = result.causes[0] if result is not None and result.causes else None
        rows.append({
            "id": zone.id, "name": zone.name, "emhass": to_dict(setting) if setting is not None else None,
            "plan_entity_id": plan.entity_id if plan else None, "status_entity_id": status.entity_id if status else None,
            "plan_suggestion": plan_entity_suggestion(setting.load_index) if setting is not None else None,
            "load_entity_id": sensor, "light_entity_ids": lights,
            "offer": load.as_dict() if load is not None else None,
            "offer_status": result.status.value if result is not None else None,
            "offer_causes": list(result.causes) if result is not None else [],
            "offer_assumptions": list(result.assumptions) if result is not None else [],
        })  # fmt: skip
        if setting is None:
            continue
        prompt_zones.append(PromptZone(
            name=zone.name, load_index=setting.load_index, follow=setting.follow, single_constant=setting.single_constant,
            startup_penalty=setting.startup_penalty, load_entity_id=sensor, plan_entity_id=plan.entity_id if plan else None,
            status_entity_id=status.entity_id if status else None, light_entity_ids=tuple(lights),
            nominal_power_w=load.nominal_power_w if load is not None else None,
            reason=str(reason) if reason is not None else None,
        ))  # fmt: skip
    heaters, prompt_heaters, no_crop = await _heater_rows(hass, entry, now, real) if heaters_on else ([], [], False)
    return {
        "zones": rows, "prompt": build_prompt([*lights_prompt_sections(prompt_zones), *heater_prompt_sections(prompt_heaters)]),
        "prompt_language": "en", "emhass_docs_version": EMHASS_DOCS_VERSION, "emhass_names_since": EMHASS_NAMES_SINCE,
        "parameters": [*parameter_rows(), *heater_parameter_rows()], "heaters": heaters,
        "release_on": release_is_on(entry) if real else False, "heater_release_on": heater_release_is_on(entry) if real else False,
        "heater_module_enabled": heaters_on, "lights_module_enabled": lights_on, "demo_world": not real, "checked_at": now.isoformat(),
        # stage C2: no crop stands in the greenhouse, so the integration gives no frost protection (owner question pending)
        "heater_no_crop": no_crop,
    }  # fmt: skip


# ---- stage E2: the electric heaters --------------------------------------------------------------------------------------------


def _sources(hass: HomeAssistant, entry: Any) -> list[HeaterSource]:
    """The electric heat sources of the greenhouse entry in the world of the call."""
    return _heater_sources(hass, entry)


def _heater_name(hass: HomeAssistant, entry: Any, key: str) -> str:
    return next((h.name for h in _sources(hass, entry) if h.key == key), key)


def _assign_heater(repo: Any, key: str, quantity: MeasuredQuantity, entity_id: str | None, unit: str) -> None:
    """Replace the heater's assignment of ``quantity`` (the old one is archived, never deleted); ``None`` only archives."""
    old = heater_assignment(repo, key, quantity)
    if old is not None and old.entity_id == entity_id:
        return
    if old is not None:
        repo.update(dataclasses.replace(old, archived=True))
    if entity_id:
        repo.add(SensorAssignment(
            name=f"{quantity.value} {entity_id}", quantity=quantity, entity_id=entity_id, input_unit=unit, scope_kind="heater",
            scope_id=key,
        ))  # fmt: skip


async def _async_set_heater_emhass(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Store the EMHASS setting of an electric heater of the greenhouse and its sensors. Nothing is sent to EMHASS, nothing switched.

    The first call needs ``load_index`` (nothing is assumed); an index a light zone or another heater of the greenhouse uses is
    refused. The follow mode is off unless the call switches it on. ``control_entity_id`` is the switch or climate entity the heater
    control would switch (only with its own release and approvals). ``temperature_entity_id`` is the start temperature sensor (air
    or floor); without one the greenhouse air temperature is used and said so. ``clear: [emhass]`` removes the setting and archives
    the heater's sensor assignments.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    repo = data.repository
    greenhouse = _get_active(repo, Greenhouse, data.greenhouse_id or "")
    source = resolve_heater(hass, entry, call.data[ATTR_HEATER])
    clear = list(dict.fromkeys(call.data[ATTR_CLEAR]))
    both = sorted(key for key in clear if key in call.data)
    if both:
        raise _service_error("value_set_and_cleared", field=", ".join(both))
    settings = dict(greenhouse.emhass_heaters or {})
    quantities = (
        (MeasuredQuantity.EMHASS_PLAN, ATTR_PLAN_ENTITY), (MeasuredQuantity.EMHASS_STATUS, ATTR_STATUS_ENTITY),
        (MeasuredQuantity.HEATER_TEMPERATURE, ATTR_TEMPERATURE_ENTITY),
    )  # fmt: skip
    if "emhass" in clear:
        given = sorted(k for k in (ATTR_LOAD_INDEX, ATTR_FOLLOW, ATTR_CONTROL_ENTITY, ATTR_PLAN_ENTITY, ATTR_STATUS_ENTITY, ATTR_TEMPERATURE_ENTITY) if k in call.data)
        if given:
            raise _service_error("value_set_and_cleared", field=", ".join(["emhass", *given]))
        settings.pop(source.key, None)
        repo.update(dataclasses.replace(greenhouse, emhass_heaters=settings))
        for quantity, _key in quantities:
            _assign_heater(repo, source.key, quantity, None, "")
        _commit(hass, entry)
        _refresh(entry)
        return {"heater": source.key, "emhass": None}
    current = settings.get(source.key)
    if current is None and ATTR_LOAD_INDEX not in call.data:
        raise _service_error("emhass_load_index_required", zone=source.name)
    setting = current or EmhassHeater(load_index=call.data[ATTR_LOAD_INDEX])
    changes: dict[str, Any] = {
        field: call.data[key]
        for key, field in ((ATTR_LOAD_INDEX, "load_index"), (ATTR_FOLLOW, "follow"), (ATTR_CONTROL_ENTITY, "control_entity_id"))
        if key in call.data
    }
    if ATTR_CONTROL_ENTITY in clear:
        changes["control_entity_id"] = None
    setting = dataclasses.replace(setting, **changes)
    zone = next((z for z in emhass_zones(repo) if z.emhass is not None and z.emhass.load_index == setting.load_index), None)
    if zone is not None:
        raise _service_error("emhass_load_index_taken", index=setting.load_index, zone=zone.name)
    other = next((k for k, h in settings.items() if k != source.key and h.load_index == setting.load_index), None)
    if other is not None:
        raise _service_error("emhass_load_index_taken", index=setting.load_index, zone=_heater_name(hass, entry, other))
    settings[source.key] = setting
    repo.update(dataclasses.replace(greenhouse, emhass_heaters=settings))  # validates the setting before anything else is stored
    if ATTR_PLAN_ENTITY in call.data:
        state = hass.states.get(call.data[ATTR_PLAN_ENTITY])
        unit = (state.attributes.get("unit_of_measurement") if state is not None else None) or "W"
        _assign_heater(repo, source.key, MeasuredQuantity.EMHASS_PLAN, call.data[ATTR_PLAN_ENTITY], unit)
    if ATTR_STATUS_ENTITY in call.data or ATTR_STATUS_ENTITY in clear:
        _assign_heater(repo, source.key, MeasuredQuantity.EMHASS_STATUS, call.data.get(ATTR_STATUS_ENTITY), "state")
    if ATTR_TEMPERATURE_ENTITY in call.data or ATTR_TEMPERATURE_ENTITY in clear:
        entity = call.data.get(ATTR_TEMPERATURE_ENTITY)
        state = hass.states.get(entity) if entity else None
        unit = (state.attributes.get("unit_of_measurement") if state is not None else None) or None
        if entity and not unit:
            raise _service_error("sensor_unit_missing", entity=entity)
        _assign_heater(repo, source.key, MeasuredQuantity.HEATER_TEMPERATURE, entity, unit or "")
    _commit(hass, entry)
    _refresh(entry)
    return {"heater": source.key, "emhass": to_dict(setting), **_heater_entities(repo, source.key)}


def _heater_entities(repo: Any, key: str) -> dict[str, str | None]:
    found = {}
    for quantity, name in (
        (MeasuredQuantity.EMHASS_PLAN, "plan_entity_id"), (MeasuredQuantity.EMHASS_STATUS, "status_entity_id"),
        (MeasuredQuantity.HEATER_TEMPERATURE, "temperature_entity_id"),
    ):  # fmt: skip
        assignment = heater_assignment(repo, key, quantity)
        found[name] = assignment.entity_id if assignment else None
    return found


def _decision_row(d: HeaterDecision) -> dict[str, Any]:
    return {
        "key": d.key, "name": d.name, "entity_id": d.entity_id, "desired_on": d.desired_on, "current_on": d.current_on,
        "in_sync": d.in_sync, "would_switch": bool(d.actions), "blocked": bool(d.block_codes), "block_codes": list(d.block_codes),
        "blocks": list(d.blocks), "rule": d.rule, "deferred_until": d.deferred_until.isoformat() if d.deferred_until else None,
        "next_change": d.next_change.isoformat() if d.next_change else None, "status": d.status or "", "emhass": d.emhass or "",
        "actions": [{"service": f"{a.domain}.{a.service}", "entity_id": a.entity_id, "to_state": a.to_state, "reason": a.reason} for a in d.actions],
    }  # fmt: skip


async def _heater_rows(
    hass: HomeAssistant, entry: Any, now: Any, real: bool  # noqa: FBT001
) -> tuple[list[dict[str, Any]], list[PromptHeater], bool]:
    """Every heat source of the greenhouse with its setting, sensors, thermal load computed now and control decision; and
    whether no crop stands in the greenhouse (stage C2: then the integration gives no frost protection)."""
    repo = entry.runtime_data.repository
    sources = _sources(hass, entry)
    if not sources:
        return [], [], False
    settings = emhass_heaters(entry)
    world = _entries(hass)
    glob = _global(hass).repository
    thermals = await async_heater_thermals(hass, entry, now, keys=[h.key for h in sources], global_repository=glob, entries=world)
    env, decisions = evaluate_heaters(hass, entry, now, global_repository=glob, entries=world)
    no_crop = not env.plantings
    by_key = {d.key: d for d in decisions}
    rows: list[dict[str, Any]] = []
    prompt: list[PromptHeater] = []
    for source in sources:
        setting = settings.get(source.key)
        thermal = thermals.get(source.key)
        sensor = heater_entity_id(hass, entry.entry_id, source.key) if real and setting is not None else None
        entities = _heater_entities(repo, source.key)
        decision = by_key.get(source.key)
        rows.append({
            **source.as_dict(), "emhass": to_dict(setting) if setting is not None else None, **entities,
            "plan_suggestion": plan_entity_suggestion(setting.load_index) if setting is not None else None,
            "sensor_entity_id": sensor, "thermal": thermal.as_dict() if thermal is not None else None,
            "control": _decision_row(decision) if decision is not None else None,
        })  # fmt: skip
        if setting is None:
            continue
        reason = thermal.reason() if thermal is not None else None
        prompt.append(PromptHeater(
            name=source.name, load_index=setting.load_index, follow=setting.follow, sensor_entity_id=sensor,
            plan_entity_id=entities["plan_entity_id"], status_entity_id=entities["status_entity_id"],
            control_entity_id=setting.control_entity_id, nominal_power_w=source.power_w,
            reason=str(reason) if reason is not None else (None if thermal is not None else "not computed"), no_crop=no_crop,
        ))  # fmt: skip
    return rows, prompt, no_crop


def _log_reason(event: HeaterSwitchEvent) -> Any:
    """The reason of a log line as a keyed note (numbers back as numbers, so the panel formats them)."""
    if not event.reason_key:
        return ""
    params: dict[str, Any] = {}
    for name, value in event.params.items():
        try:
            params[name] = float(value) if name not in ("error",) else value
        except ValueError:
            params[name] = value
    return Note(event.reason_key, params)


async def _async_heater_control_status(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """What the heater control would do now and what it did: the release, a decision per heater with an EMHASS setting, the log.

    Read only: it decides with the same rules as the executor but sends nothing. In the demo world every heater is blocked.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    now = dt_util.now()
    env, decisions = evaluate_heaters(hass, entry, now, global_repository=_global(hass).repository, entries=_entries(hass))
    log = [e for e in repo.list(HeaterSwitchEvent, include_archived=True) if isinstance(e, HeaterSwitchEvent)]
    log.sort(key=lambda e: e.at.isoformat() if e.at else "")
    log.reverse()  # newest first
    names = {h.key: h.name for h in _sources(hass, entry)}
    rows = [
        {
            "id": e.id, "heater_key": e.heater_key, "heater_name": names.get(e.heater_key, e.heater_key), "entity_id": e.entity_id,
            "service": e.service, "at": e.at.isoformat() if e.at else None, "from_state": e.from_state, "to_state": e.to_state,
            "trigger": e.trigger, "reason": _log_reason(e), "outcome": e.outcome, "error": e.error,
        }
        for e in log[: call.data["log_limit"]]
    ]  # fmt: skip
    controller = entry.runtime_data.heater_control
    return {
        "release_on": heater_release_is_on(entry), "demo_world": is_demo_world(entry), "module_enabled": env.module_enabled,
        "checked_at": now.isoformat(), "last_run": controller.last_run.isoformat() if controller is not None and controller.last_run else None,
        "heaters": [_decision_row(d) for d in decisions], "log": rows,
        "plantings": [{"planting_id": p.planting_id, "crop_id": p.crop_id, "phase_id": p.phase_id} for p in env.plantings],
        # stage C2: no crop stands in the greenhouse, so the integration gives no frost protection (the rule is unchanged, owner question)
        "no_crop": not env.plantings,
        "no_crop_note": note("heater_control.no_crop_no_frost_protection") if not env.plantings else None,
    }  # fmt: skip

"""Heat system: collector types and arrays, heat storages and consumers, demand and distribution (module L)."""

import dataclasses
from collections.abc import Iterable
from datetime import UTC, datetime, time, timedelta
from typing import Any

import probatio as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import CONF_ENTRY_TYPE, DOMAIN, ENTRY_TYPE_GREENHOUSE, ENTRY_TYPE_HEAT_SYSTEM
from ...core.availability import KINDS as AVAILABILITY_KINDS
from ...core.availability import excluded_note, is_available
from ...core.errors import DomainError, ValidationFailed
from ...core.interfaces import Interfaces
from ...core.model.circuit import Circuit, MeasuredQuantity, SensorAssignment
from ...core.model.common import ModelStateInfo
from ...core.model.common import Record
from ...core.model.greenhouse import ElectricityPriceSource, Greenhouse, HorizonProfile
from ...core.model.heat import (
    AuxiliaryHeater,
    AuxiliaryHeaterKind,
    CollectorArray,
    CollectorDesign,
    CollectorType,
    DemandSource,
    HeatConsumer,
    HeatConsumerKind,
    HeatStorage,
    HeatSystem,
    IamPoint,
)
from ...core.modules import ALL_MODULES, ModuleContext
from ...core.modules.l_heat_energy import WeatherHour
from ...core.open_meteo import ATTRIBUTION, OpenMeteoHourly, OpenMeteoIrradiance
from ...core.season_overrides import heating_setpoint
from ...core.sensors import HEAT_SYSTEM_SCOPE
from ...core.serde import to_dict
from ...core.status import ResultStatus
from ...core.sun import NoaaSunPosition
from ..data import HydroponicsConfigEntry
from ..timeseries import HistorySource
from .common import (
    _FLOAT,
    _envelope_of,
    _NAME,
    ATTR_ENTRY_ID,
    ATTR_NAME,
    _commit,
    _entries,
    _entry_by_id,
    _get_active,
    _get_entry,
    _fetcher,
    _global,
    _history_source,
    _prefetch_json,
    _resolve,
    _season_mode_name,
    _service_error,
    _site,
)
from ...core.texts import note

_OPT_NUMBER = _FLOAT
_HEAT_POSITIVE = vol.All(_FLOAT, vol.Range(min=0, min_included=False))
_NON_NEGATIVE = vol.All(_FLOAT, vol.Range(min=0))
_MODIFIER = vol.All(_FLOAT, vol.Range(min=0, max=2))
_ANGLE_90 = vol.All(_FLOAT, vol.Range(min=0, max=90))
_IAM_POINT = vol.Schema(
    {
        vol.Required("longitudinal_deg"): _ANGLE_90,
        vol.Required("transversal_deg"): _ANGLE_90,
        vol.Required("factor"): _MODIFIER,
    }
)
#: The modifier fields of a collector type, shared by the create and the update service.
_IAM_FIELDS = {
    vol.Optional("iam_longitudinal"): _MODIFIER,
    vol.Optional("iam_transversal"): _MODIFIER,
    vol.Optional("iam_diffuse"): _MODIFIER,
    vol.Optional("iam_biaxial"): vol.All(cv.ensure_list, [_IAM_POINT]),
}


def _profile(value: Any) -> list[float | None]:
    """A demand profile: twelve entries (January first), each kWh per day (not negative) or empty (``None``, "" or "-")."""
    items = cv.ensure_list(value)
    if len(items) != 12:  # noqa: PLR2004
        raise vol.Invalid("a demand profile has exactly 12 months")
    out: list[float | None] = []
    for item in items:
        if item is None or (isinstance(item, str) and item.strip() in ("", "-")):
            out.append(None)
        else:
            out.append(_NON_NEGATIVE(item))
    return out


#: Stage C1: the inputs of the demand sources measurement, profile and estimate (create and update a consumer).
_DEMAND_FIELDS = {
    vol.Optional("demand_meter_entity"): cv.entity_id,
    vol.Optional("demand_profile_kwh_per_day"): _profile,
    vol.Optional("demand_estimate_kwh_per_day"): _NON_NEGATIVE,
}
CREATE_COLLECTOR_TYPE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_NAME): _NAME,
        # Developer decision 24: the design is named by the caller, never defaulted.
        vol.Required("design"): vol.In([d.value for d in CollectorDesign]),
        vol.Optional("reference_area_m2"): _HEAT_POSITIVE,
        vol.Optional("eta0"): vol.All(_FLOAT, vol.Range(min=0, max=1)),
        vol.Optional("a1"): _NON_NEGATIVE,
        vol.Optional("a2"): _NON_NEGATIVE,
        vol.Optional("source"): cv.string,
        **_IAM_FIELDS,
    }
)
CREATE_COLLECTOR_ARRAY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_NAME): _NAME,
        vol.Optional("collector_type"): _NAME,
        vol.Optional("area_m2"): _HEAT_POSITIVE,
        vol.Optional("azimuth_deg"): vol.All(_FLOAT, vol.Range(min=0, max=360)),
        vol.Optional("tilt_deg"): vol.All(_FLOAT, vol.Range(min=0, max=90)),
    }
)
CREATE_HEAT_STORAGE_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_NAME): _NAME, vol.Optional("volume_l"): _HEAT_POSITIVE}
)
CREATE_HEAT_CONSUMER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_NAME): _NAME,
        # Developer decision 24: the kind is named by the caller, never defaulted.
        vol.Required("kind"): vol.In([k.value for k in HeatConsumerKind]),
        vol.Optional("priority", default=0): vol.Coerce(int),
        # heating zone: its greenhouse entry (entry id or title, decision 25); circuit: the circuit id; third party: none
        vol.Optional("target_id"): cv.string,
        vol.Optional("min_temperature_c"): _OPT_NUMBER,
        vol.Optional("target_temperature_c"): _OPT_NUMBER,
        vol.Optional("power_limit_w"): _HEAT_POSITIVE,
        vol.Optional("demand_source"): vol.In([d.value for d in DemandSource]),
        vol.Optional("heat_loss_coefficient_w_per_k"): _HEAT_POSITIVE,
        **_DEMAND_FIELDS,
    }
)
LIST_HEAT_SYSTEM_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})
_NUMBER_SERIES = vol.All(cv.ensure_list, [_FLOAT])
HEAT_DEMAND_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required("consumer"): _NAME,
        # the model source: hourly series from now (both needed, else the demand is unknown)
        vol.Optional("outdoor_temps_c"): vol.All(_NUMBER_SERIES, vol.Length(min=1)),
        vol.Optional("solar_gains_w"): vol.All(_NUMBER_SERIES, vol.Length(min=1)),
        vol.Optional("ua_w_per_k"): _HEAT_POSITIVE,
        # stage C1: the period of a measured, profiled or estimated demand (local days from ``day``, default today)
        vol.Optional("day"): cv.date,
        vol.Optional("days", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=366)),
    }
)
DISTRIBUTE_HEAT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required("available_kwh"): _NON_NEGATIVE,
        vol.Required("demand_kwh"): vol.Schema({cv.string: _NON_NEGATIVE}),
    }
)


def _heat_system(entry: HydroponicsConfigEntry) -> HeatSystem:
    data = entry.runtime_data
    return _get_active(data.repository, HeatSystem, data.heat_system_id or "")


def _add_to_heat_system(hass: HomeAssistant, entry: HydroponicsConfigEntry, record: Record, field: str) -> None:
    """Add ``record`` and append its id to the member list ``field`` of the heat system."""
    repo = entry.runtime_data.repository
    system = _heat_system(entry)
    repo.add(record)
    repo.update(dataclasses.replace(system, **{field: (*getattr(system, field), record.id)}))
    _commit(hass, entry)


async def _async_create_collector_type(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    ctype = CollectorType(
        name=call.data[ATTR_NAME],
        design=CollectorDesign(call.data["design"]),
        reference_area_m2=call.data.get("reference_area_m2"),
        eta0=call.data.get("eta0"),
        a1=call.data.get("a1"),
        a2=call.data.get("a2"),
        iam_longitudinal=call.data.get("iam_longitudinal"),
        iam_transversal=call.data.get("iam_transversal"),
        iam_diffuse=call.data.get("iam_diffuse"),
        iam_biaxial=_iam_points(call.data.get("iam_biaxial", ())),
        source=call.data.get("source", ""),
    )
    global_data = _global(hass)
    global_data.repository.add(ctype)
    global_data.async_schedule_save()
    return {"collector_type_id": ctype.id}


async def _async_create_collector_array(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    ctype = (
        _resolve(_global(hass).repository, CollectorType, call.data["collector_type"])
        if call.data.get("collector_type")
        else None
    )
    array = CollectorArray(
        name=call.data[ATTR_NAME],
        collector_type_id=ctype.id if ctype else None,
        area_m2=call.data.get("area_m2"),
        azimuth_deg=call.data.get("azimuth_deg"),
        tilt_deg=call.data.get("tilt_deg"),
    )
    _add_to_heat_system(hass, entry, array, "collector_array_ids")
    return {"collector_array_id": array.id}


async def _async_create_heat_storage(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    storage = HeatStorage(name=call.data[ATTR_NAME], volume_l=call.data.get("volume_l"))
    _add_to_heat_system(hass, entry, storage, "heat_storage_ids")
    return {"heat_storage_id": storage.id}


def _greenhouse_entry(hass: HomeAssistant, reference: str) -> Any:
    """The greenhouse entry a heating zone names (developer decision 25: a heating zone is a greenhouse entry).

    Found by entry id, else by title (compared without case); the type is read from the entry's data, so the entry need
    not be loaded. Another entry type, an unknown reference or an ambiguous title is refused.
    """
    entries = _entries(hass)
    found = [e for e in entries if e.entry_id == reference]
    if not found:
        wanted = " ".join(reference.split()).casefold()
        found = [e for e in entries if " ".join(e.title.split()).casefold() == wanted]
        greenhouses = [e for e in found if e.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_GREENHOUSE]
        if len(greenhouses) > 1:
            raise ValidationFailed("ambiguous_reference", kind="Greenhouse", value=reference)
        found = greenhouses or found[:1]
    if not found:
        raise _service_error("entry_not_found", target=reference)
    if found[0].data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_GREENHOUSE:
        raise _service_error("heat_target_not_greenhouse", target=found[0].title)
    return found[0]


def _check_zone_free(hass: HomeAssistant, greenhouse: Any, own_id: str | None = None) -> None:
    """Refuse a greenhouse that already is the heating zone of an active consumer of a loaded heat system.

    Spec, model rules: every heating zone belongs to at most one heat system; one consumer per zone also keeps its demand
    from being counted twice. A heat system that is not loaded is not known and not checked.
    """
    for other in _entries(hass):
        if other.state is not ConfigEntryState.LOADED or other.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_HEAT_SYSTEM:
            continue
        for consumer in other.runtime_data.repository.list(HeatConsumer):
            if isinstance(consumer, HeatConsumer) and consumer.kind is HeatConsumerKind.HEATING_ZONE and consumer.target_id == greenhouse.entry_id and consumer.id != own_id:
                raise _service_error("heat_zone_taken", target=greenhouse.title, consumer=consumer.name)


async def _async_create_heat_consumer(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Create a heat consumer of the heat system.

    The kind is required (developer decision 24). A heating zone is a greenhouse entry (decision 25): its target is that
    entry (id or title, stored as the entry id), required, and the zone of no other consumer. A circuit names its
    circuit (optional, as before); a third party has no target.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    source = call.data.get("demand_source")
    kind = HeatConsumerKind(call.data["kind"])
    target = call.data.get("target_id")
    if kind is HeatConsumerKind.HEATING_ZONE:
        if not target:
            raise _service_error("heat_target_required")
        greenhouse = _greenhouse_entry(hass, target)
        _check_zone_free(hass, greenhouse)
        target = greenhouse.entry_id
    elif kind is HeatConsumerKind.THIRD_PARTY and target:
        raise _service_error("heat_target_third_party")
    consumer = HeatConsumer(
        name=call.data[ATTR_NAME],
        kind=kind,
        priority=call.data["priority"],
        target_id=target,
        min_temperature_c=call.data.get("min_temperature_c"),
        target_temperature_c=call.data.get("target_temperature_c"),
        power_limit_w=call.data.get("power_limit_w"),
        demand_source=DemandSource(source) if source else None,
        heat_loss_coefficient_w_per_k=call.data.get("heat_loss_coefficient_w_per_k"),
        demand_meter_entity=call.data.get("demand_meter_entity"),
        demand_profile_kwh_per_day=tuple(call.data.get("demand_profile_kwh_per_day") or ()),
        demand_estimate_kwh_per_day=call.data.get("demand_estimate_kwh_per_day"),
    )
    consumer.validate()
    _add_to_heat_system(hass, entry, consumer, "heat_consumer_ids")
    return {"heat_consumer_id": consumer.id}


def _season_setpoint(hass: HomeAssistant, consumer: HeatConsumer) -> tuple[float | None, str | None]:
    """Stage Q: the heating set temperature the active season mode of the consumer's greenhouse overrides, and the mode's name;
    ``(None, None)`` for a consumer that is no heating zone, a greenhouse that is not loaded or a mode without an override."""
    if consumer.kind is not HeatConsumerKind.HEATING_ZONE or not consumer.target_id:
        return None, None
    target = _entry_by_id(hass, consumer.target_id)
    if target is None or target.domain != DOMAIN or target.state is not ConfigEntryState.LOADED:
        return None, None
    data = target.runtime_data
    found = next((g for g in data.repository.list(Greenhouse) if isinstance(g, Greenhouse) and g.id == data.greenhouse_id), None)
    override = heating_setpoint(found)
    if override is None:
        return None, None
    return override.value, _season_mode_name(hass, override.mode_id)


def _greenhouse_ua(hass: HomeAssistant, consumer: HeatConsumer) -> tuple[tuple[float, float | None] | None, str, str | None]:
    """The heat loss coefficient (low, high) of the greenhouse a heating zone is (decision 25), a note and its origin.

    Stage W3-D: the greenhouse's own value (``user``) wins; else the envelope's H = H_T + H_V (``envelope``, a range from
    the infiltration class; the upper bound may be unknown).
    """
    target = _entry_by_id(hass, consumer.target_id or "")
    if target is None or target.domain != DOMAIN:
        return None, note("heat.greenhouse_entry_heating_zone_does_not_exist", entry_id=consumer.target_id), None
    if target.state is not ConfigEntryState.LOADED:
        return None, note("heat.greenhouse_entry_heating_zone_not_loaded", title=target.title), None
    data = target.runtime_data
    try:
        greenhouse = data.repository.get(Greenhouse, data.greenhouse_id or "")
    except DomainError:
        return None, note("heat.greenhouse_entry_has_no_greenhouse", title=target.title), None
    if greenhouse.heat_loss_coefficient is not None:
        value = greenhouse.heat_loss_coefficient
        return (value, value), note("heat.heat_loss_coefficient_greenhouse_own_value", title=target.title), "user"
    result, _, _ = _envelope_of(hass, target)
    total = result.value.h_total if result.value is not None else None
    if total is None or total.low is None:
        return None, note("heat.no_heat_loss_coefficient_envelope_incomplete", title=target.title), None
    text = f"{total.low:.1f}" + (f" to {total.high:.1f}" if total.high is not None else " to unknown")
    return (total.low, total.high), note("heat.envelope_gives_h_range", title=target.title, text=text), "envelope"


async def _async_heat_demand(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Heat demand of one consumer from hourly series given in the call. Read-only.

    The UA is the one given, else the consumer's, else for a heating zone the one of its greenhouse (named in the result).
    Stage C1: a consumer whose demand source is a measurement, a profile or an estimate gets the demand of the local days
    ``day`` .. ``day + days`` from that source (``_source_demand``); the series are not used then.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    consumer = _resolve(entry.runtime_data.repository, HeatConsumer, call.data["consumer"])
    if consumer.demand_source is not None and consumer.demand_source is not DemandSource.MODEL:
        return await _source_demand(hass, entry, consumer, call.data.get("day"), call.data["days"])
    ua = call.data.get("ua_w_per_k")
    origin = "given" if ua is not None else None
    if ua is None and consumer.heat_loss_coefficient_w_per_k is not None:
        ua, origin = consumer.heat_loss_coefficient_w_per_k, "consumer"
    ua_note = ""
    ua_range: tuple[float, float | None] | None = (ua, ua) if ua is not None else None
    if ua is None and consumer.kind is HeatConsumerKind.HEATING_ZONE and consumer.target_id:
        ua_range, ua_note, origin = _greenhouse_ua(hass, consumer)
    start = dt_util.utcnow()
    end = start + timedelta(hours=len(call.data.get("outdoor_temps_c") or ()))
    module = ALL_MODULES["L"](
        ModuleContext(repository=entry.runtime_data.repository, interfaces=Interfaces(), global_repository=_global(hass).repository)
    )

    season_setpoint, season_mode = _season_setpoint(hass, consumer)

    def demand(value: float | None) -> Any:
        return module.heat_demand(
            consumer.id, start, end, ua_w_per_k=value, outdoor_temps_c=call.data.get("outdoor_temps_c"),
            solar_gains_w=call.data.get("solar_gains_w"), season_setpoint_c=season_setpoint, season_mode=season_mode,
        )  # fmt: skip

    low, high = ua_range if ua_range is not None else (None, None)
    result = demand(low)
    value = to_dict(result.value)
    assumptions = list(result.assumptions)
    if low is not None and high != low and result.value is not None:
        # stage W3-D: a range of H gives a range of demand (never a silent midpoint)
        upper = demand(high) if high is not None else None
        value = {"kwh": None, "kwh_low": result.value.kwh, "kwh_high": upper.value.kwh if upper is not None and upper.value is not None else None}
        assumptions.append(note("misc.heat_loss_coefficient_range_demand"))
    used = ua_note and low is not None
    return {
        "status": result.status.value,
        "value": value,
        "assumptions": [*assumptions, *([ua_note] if used else [])],
        "causes": [*result.causes, *([ua_note] if ua_note and not used else [])],
        "ua_w_per_k": {"low": low, "high": high, "origin": origin},
    }


async def _source_demand(
    hass: HomeAssistant, entry: HydroponicsConfigEntry, consumer: HeatConsumer, day: Any, days: int
) -> ServiceResponse:
    """The demand of a consumer from its measurement, profile or estimate over local days (stage C1). Read-only.

    A measurement reads the consumer's heat meter from the history (InfluxDB first, else the recorder, as the energy of the
    auxiliary heaters): its unit comes from the heat-quantity sensor assignment of that entity, else from the entity's unit
    now (a transient assignment, never stored; without a unit the read stays unknown).
    """
    repo = entry.runtime_data.repository
    _latitude, _longitude, _elevation, zone = await _site(hass, None)
    start, end = _period(day, days, zone)
    interfaces = Interfaces()
    source = None
    if consumer.demand_source is DemandSource.MEASUREMENT and consumer.demand_meter_entity:
        entity = consumer.demand_meter_entity
        stored = [a for a in repo.list(SensorAssignment) if isinstance(a, SensorAssignment)]
        extra = []
        if not any(a.entity_id == entity and a.quantity is MeasuredQuantity.HEAT_QUANTITY and not a.archived for a in stored):
            state = hass.states.get(entity)
            unit = state.attributes.get("unit_of_measurement") if state is not None else None
            if unit:
                extra.append(SensorAssignment(name=f"heat {entity}", quantity=MeasuredQuantity.HEAT_QUANTITY, entity_id=entity, input_unit=unit,
                                              scope_kind=HEAT_SYSTEM_SCOPE, scope_id=_heat_system(entry).id))
        source = HistorySource(hass, [*stored, *extra], getattr(entry.runtime_data, "influx", None))
        if source.available:
            interfaces.time_series_source = source
    module = ALL_MODULES["L"](
        ModuleContext(repository=repo, interfaces=interfaces, global_repository=_global(hass).repository, timezone=zone)
    )
    if source is not None:
        result = await source.async_run(lambda: module.heat_demand(consumer.id, start, end))
    else:
        result = module.heat_demand(consumer.id, start, end)
    response = {
        "status": result.status.value, "value": to_dict(result.value), "assumptions": list(result.assumptions),
        "causes": list(result.causes), "demand_source": consumer.demand_source.value if consumer.demand_source else None,
        "period": {"start": start.isoformat(), "end": end.isoformat()}, "ua_w_per_k": None,
    }  # fmt: skip
    return source.apply(response) if source is not None else response


async def _async_distribute_heat(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Distribute available solar heat to the consumers by priority; demand keys are consumer ids or names. Read-only."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    repo = entry.runtime_data.repository
    demand = {_resolve(repo, HeatConsumer, key).id: value for key, value in call.data["demand_kwh"].items()}
    now = dt_util.utcnow()
    module = ALL_MODULES["L"](
        ModuleContext(repository=repo, interfaces=Interfaces(), global_repository=_global(hass).repository)
    )
    result = module.distribute_by_priority(
        _heat_system(entry).id, now, now, available_kwh=call.data["available_kwh"], demand_kwh=demand
    )
    return {
        "status": result.status.value,
        "value": to_dict(result.value),
        "assumptions": list(result.assumptions),
        "causes": list(result.causes),
    }


def _target_name(hass: HomeAssistant, consumer: dict[str, Any]) -> str | None:
    """The name of what a consumer heats: the title of a heating zone's greenhouse entry (decision 25), or the name of a
    circuit found in a loaded greenhouse entry; ``None`` when it is not known."""
    target = consumer.get("target_id")
    if not target:
        return None
    if consumer.get("kind") == HeatConsumerKind.HEATING_ZONE.value:
        found = _entry_by_id(hass, target)
        return found.title if found is not None and found.domain == DOMAIN else None
    for other in _entries(hass):
        if other.state is ConfigEntryState.LOADED and other.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_GREENHOUSE:
            try:
                circuit = other.runtime_data.repository.get(Circuit, target)
            except DomainError:
                continue
            return circuit.name
    return None


async def _async_list_heat_system(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The heat system with its members and the collector types. Read-only.

    Each consumer carries ``target_name``: the greenhouse entry of a heating zone or the circuit it heats (or ``None``).
    Stage C1: ``sensor_assignments`` are the active sensor assignments of the heat-system entry (id, name, entity, quantity), so
    the panel can link them to a collector array and name the linked ones.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    repo = entry.runtime_data.repository
    system = _heat_system(entry)

    def members(cls: type[Record], ids: Iterable[str]) -> list[dict[str, Any]]:
        rows = []
        for record_id in ids:
            record = repo.get(cls, record_id)
            if not record.archived:
                rows.append(to_dict(record))
        return rows

    types = [t for t in _global(hass).repository.list(CollectorType) if isinstance(t, CollectorType)]
    consumers = [{**row, "target_name": _target_name(hass, row)} for row in members(HeatConsumer, system.heat_consumer_ids)]
    return {
        "heat_system": {"id": system.id, "name": system.name},
        "collector_arrays": members(CollectorArray, system.collector_array_ids),
        "heat_storages": members(HeatStorage, system.heat_storage_ids),
        "heat_consumers": consumers,
        "auxiliary_heaters": members(AuxiliaryHeater, system.auxiliary_heater_ids),
        "horizon_profiles": [to_dict(p) for p in repo.list(HorizonProfile)],
        "collector_types": [to_dict(t) for t in sorted(types, key=lambda t: t.name.casefold())],
        "sensor_assignments": [
            {"id": a.id, "name": a.name, "entity_id": a.entity_id, "quantity": a.quantity.value}
            for a in repo.list(SensorAssignment) if isinstance(a, SensorAssignment) and not a.archived
        ],
    }


# ---------------------------------------------------------------------------------------------------------------------
# Stage HS: heat system V1 capture (collector arrays, horizon profile, collector types with the incidence angle modifier,
# storage, consumers, electric auxiliary heaters), the collector yield and the energy and cost of the heaters.
#
# Nothing here switches anything: an auxiliary heater is captured (entity, power, consumers, energy meter) and its meter
# is read from the history; no service of Home Assistant is called with the heater entity.
# ---------------------------------------------------------------------------------------------------------------------

_REFS = vol.All(cv.ensure_list, [cv.string])
_CLEAR_TYPE = ("reference_area_m2", "eta0", "a1", "a2", "iam_longitudinal", "iam_transversal", "iam_diffuse", "iam_biaxial", "source")
_CLEAR_ARRAY = ("collector_type", "area_m2", "azimuth_deg", "tilt_deg", "horizon_profile", "sensors")
_CLEAR_STORAGE = ("volume_l", "temperature_sensors", "loss_coefficient")
_CLEAR_CONSUMER = (
    "target_id", "min_temperature_c", "target_temperature_c", "power_limit_w", "demand_source", "heat_loss_coefficient_w_per_k",
    "demand_meter_entity", "demand_profile_kwh_per_day", "demand_estimate_kwh_per_day",
)
_CLEAR_HEATER = ("entity_id", "power_w", "consumers", "energy_meter_entity")


UPDATE_COLLECTOR_TYPE_SCHEMA = vol.Schema(
    {
        vol.Required("collector_type"): _NAME,
        vol.Optional(ATTR_NAME): _NAME,
        vol.Optional("design"): vol.In([d.value for d in CollectorDesign]),
        vol.Optional("reference_area_m2"): _HEAT_POSITIVE,
        vol.Optional("eta0"): vol.All(_FLOAT, vol.Range(min=0, max=1)),
        vol.Optional("a1"): _NON_NEGATIVE,
        vol.Optional("a2"): _NON_NEGATIVE,
        vol.Optional("source"): cv.string,
        **_IAM_FIELDS,
        vol.Optional("clear", default=list): vol.All(cv.ensure_list, [vol.In(_CLEAR_TYPE)]),
    }
)
UPDATE_COLLECTOR_ARRAY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required("array"): _NAME,
        vol.Optional(ATTR_NAME): _NAME,
        vol.Optional("collector_type"): _NAME,
        vol.Optional("area_m2"): _HEAT_POSITIVE,
        vol.Optional("azimuth_deg"): vol.All(_FLOAT, vol.Range(min=0, max=360)),
        vol.Optional("tilt_deg"): _ANGLE_90,
        vol.Optional("horizon_profile"): _NAME,
        vol.Optional("sensor_assignment_ids"): _REFS,
        vol.Optional("clear", default=list): vol.All(cv.ensure_list, [vol.In(_CLEAR_ARRAY)]),
    }
)
SET_HORIZON_PROFILE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_NAME): _NAME,
        vol.Required("points"): vol.All(
            cv.ensure_list,
            [
                vol.Schema(
                    {
                        vol.Required("azimuth_deg"): vol.All(_FLOAT, vol.Range(min=0, max=360, max_included=False)),
                        vol.Required("elevation_deg"): vol.All(_FLOAT, vol.Range(min=-90, max=90)),
                    }
                )
            ],
            vol.Length(min=1),
        ),
        vol.Optional("array"): _NAME,
    }
)
UPDATE_HEAT_STORAGE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required("storage"): _NAME,
        vol.Optional(ATTR_NAME): _NAME,
        vol.Optional("volume_l"): _HEAT_POSITIVE,
        vol.Optional("temperature_sensors"): _REFS,
        vol.Optional("loss_coefficient"): _HEAT_POSITIVE,
        vol.Optional("clear", default=list): vol.All(cv.ensure_list, [vol.In(_CLEAR_STORAGE)]),
    }
)
UPDATE_HEAT_CONSUMER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required("consumer"): _NAME,
        vol.Optional(ATTR_NAME): _NAME,
        vol.Optional("kind"): vol.In([k.value for k in HeatConsumerKind]),
        vol.Optional("priority"): vol.Coerce(int),
        vol.Optional("target_id"): cv.string,
        vol.Optional("min_temperature_c"): _OPT_NUMBER,
        vol.Optional("target_temperature_c"): _OPT_NUMBER,
        vol.Optional("power_limit_w"): _HEAT_POSITIVE,
        vol.Optional("demand_source"): vol.In([d.value for d in DemandSource]),
        vol.Optional("heat_loss_coefficient_w_per_k"): _HEAT_POSITIVE,
        **_DEMAND_FIELDS,
        vol.Optional("clear", default=list): vol.All(cv.ensure_list, [vol.In(_CLEAR_CONSUMER)]),
    }
)
_HEATER_FIELDS = {
    vol.Optional("entity_id"): cv.entity_id,
    vol.Optional("power_w"): _HEAT_POSITIVE,
    vol.Optional("consumers"): _REFS,
    vol.Optional("energy_meter_entity"): cv.entity_id,
}
CREATE_AUXILIARY_HEATER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_NAME): _NAME,
        # like the design of a collector and the kind of a consumer (developer decision 24): named, never defaulted
        vol.Required("kind"): vol.In([k.value for k in AuxiliaryHeaterKind]),
        **_HEATER_FIELDS,
    }
)
UPDATE_AUXILIARY_HEATER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required("heater"): _NAME,
        vol.Optional(ATTR_NAME): _NAME,
        vol.Optional("kind"): vol.In([k.value for k in AuxiliaryHeaterKind]),
        **_HEATER_FIELDS,
        vol.Optional("clear", default=list): vol.All(cv.ensure_list, [vol.In(_CLEAR_HEATER)]),
    }
)
COLLECTOR_YIELD_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional("array"): _NAME,
        vol.Optional("day"): cv.date,
        vol.Optional("days", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=7)),
        vol.Optional("mean_collector_temp_c"): _OPT_NUMBER,
        vol.Optional("ambient_temp_c"): _OPT_NUMBER,
    }
)
HEAT_ENERGY_COST_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional("day"): cv.date,
        vol.Optional("days", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=31)),
        vol.Optional("price_per_kwh"): _NON_NEGATIVE,
    }
)
SET_ELECTRICITY_PRICE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional("fixed_value"): _NON_NEGATIVE,
        vol.Optional("price_entity_id"): cv.entity_id,
        vol.Optional("clear", default=False): cv.boolean,
    }
)


def _check_clear_conflicts(data: Any, pairs: Iterable[tuple[str, str]]) -> None:
    """Refuse a field that is set and cleared in the same call; ``pairs`` are (call key, clear key)."""
    clear = set(data["clear"])
    for key, clear_key in pairs:
        if key in data and clear_key in clear:
            raise _service_error("value_set_and_cleared", field=key)


def _iam_points(rows: Iterable[dict[str, Any]]) -> tuple[IamPoint, ...]:
    """The table of the biaxial modifier; a pair of angles twice is refused."""
    points = tuple(IamPoint(longitudinal_deg=r["longitudinal_deg"], transversal_deg=r["transversal_deg"], factor=r["factor"]) for r in rows)
    pairs = [(p.longitudinal_deg, p.transversal_deg) for p in points]
    if len(set(pairs)) != len(pairs):
        raise _service_error("heat_iam_duplicate_angles")
    return points


def _sensor_ids(repo: Any, references: Iterable[str]) -> tuple[str, ...]:
    """Active sensor assignments of this heat-system entry, named by their id or their entity."""
    active = [a for a in repo.list(SensorAssignment) if isinstance(a, SensorAssignment)]
    ids: list[str] = []
    for reference in references:
        found = [a for a in active if a.id == reference or a.entity_id == reference]
        if not found:
            raise _service_error("heat_sensor_unknown", sensor=reference)
        if found[0].id not in ids:
            ids.append(found[0].id)
    return tuple(ids)


async def _async_update_collector_type(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Change a collector type (also a shipped one: the change is stored beside the shipped template).

    Only the fields named in the call change; ``clear`` sets a number back to "not set". The modifiers stay unset until the
    user enters them (datasheet or Solar Keymark certificate): nothing is filled in.
    """
    data = call.data
    global_data = _global(hass)
    ctype = _resolve(global_data.repository, CollectorType, data["collector_type"], id_prefixes=("preset:",))
    _check_clear_conflicts(data, [(k, k) for k in _CLEAR_TYPE])
    changes: dict[str, Any] = {k: data[k] for k in ("reference_area_m2", "eta0", "a1", "a2", "source", "iam_longitudinal", "iam_transversal", "iam_diffuse") if k in data}
    if ATTR_NAME in data:
        changes["name"] = data[ATTR_NAME]
    if "design" in data:
        changes["design"] = CollectorDesign(data["design"])
    if "iam_biaxial" in data:
        changes["iam_biaxial"] = _iam_points(data["iam_biaxial"])
    for key in data["clear"]:
        changes[key] = () if key == "iam_biaxial" else "" if key == "source" else None
    if not changes:
        raise _service_error("heat_update_empty")
    global_data.repository.update(dataclasses.replace(ctype, **changes))
    global_data.async_schedule_save()
    return {"collector_type_id": ctype.id}


async def _async_update_collector_array(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Change a collector array: name, type, area, azimuth, tilt, horizon profile, assigned sensors."""
    data = call.data
    entry = _get_entry(hass, data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    repo = entry.runtime_data.repository
    array = _resolve(repo, CollectorArray, data["array"])
    _check_clear_conflicts(data, [("collector_type", "collector_type"), ("area_m2", "area_m2"), ("azimuth_deg", "azimuth_deg"),
                                  ("tilt_deg", "tilt_deg"), ("horizon_profile", "horizon_profile"), ("sensor_assignment_ids", "sensors")])
    changes: dict[str, Any] = {k: data[k] for k in ("area_m2", "azimuth_deg", "tilt_deg") if k in data}
    if ATTR_NAME in data:
        changes["name"] = data[ATTR_NAME]
    if "collector_type" in data:
        changes["collector_type_id"] = _resolve(_global(hass).repository, CollectorType, data["collector_type"], id_prefixes=("preset:",)).id
    if "horizon_profile" in data:
        changes["horizon_profile_id"] = _resolve(repo, HorizonProfile, data["horizon_profile"]).id
    if "sensor_assignment_ids" in data:
        changes["sensor_assignment_ids"] = _sensor_ids(repo, data["sensor_assignment_ids"])
    for key in data["clear"]:
        changes.update({
            "collector_type": {"collector_type_id": None}, "horizon_profile": {"horizon_profile_id": None},
            "sensors": {"sensor_assignment_ids": ()},
        }.get(key, {key: None}))
    if not changes:
        raise _service_error("heat_update_empty")
    repo.update(dataclasses.replace(array, **changes))
    _commit(hass, entry)
    return {"collector_array_id": array.id}


async def _async_set_horizon_profile(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Create a horizon profile (points of azimuth and elevation) or replace the points of the one with this name.

    The profile is stored in the heat-system entry; a collector array refers to it (``update_collector_array`` or the
    optional ``array`` here). Archive it with ``archive_record`` (kind ``horizon_profile``) while no array uses it.
    """
    data = call.data
    entry = _get_entry(hass, data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    repo = entry.runtime_data.repository
    system = _heat_system(entry)
    points = tuple(sorted((p["azimuth_deg"], p["elevation_deg"]) for p in data["points"]))
    if len({p[0] for p in points}) != len(points):
        raise _service_error("heat_horizon_duplicate_azimuth")
    wanted = " ".join(data[ATTR_NAME].split()).casefold()
    existing = next(
        (p for p in repo.list(HorizonProfile) if isinstance(p, HorizonProfile) and " ".join(p.name.split()).casefold() == wanted), None
    )
    if existing is None:
        profile: HorizonProfile = HorizonProfile(name=data[ATTR_NAME], owner_id=system.id, points=points)
        repo.add(profile)
    else:
        profile = dataclasses.replace(existing, points=points)  # type: ignore[type-var]
        repo.update(profile)
    if data.get("array"):
        array = _resolve(repo, CollectorArray, data["array"])
        repo.update(dataclasses.replace(array, horizon_profile_id=profile.id))
    _commit(hass, entry)
    return {"horizon_profile_id": profile.id, "points": len(points), "created": existing is None}


async def _async_update_heat_storage(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Change a heat storage: name, volume, temperature sensors, loss coefficient.

    The loss coefficient entered by the user is stored with its origin ``user`` (a learned value would say otherwise).
    """
    data = call.data
    entry = _get_entry(hass, data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    repo = entry.runtime_data.repository
    storage = _resolve(repo, HeatStorage, data["storage"])
    _check_clear_conflicts(data, [("volume_l", "volume_l"), ("temperature_sensors", "temperature_sensors"), ("loss_coefficient", "loss_coefficient")])
    changes: dict[str, Any] = {}
    if ATTR_NAME in data:
        changes["name"] = data[ATTR_NAME]
    if "volume_l" in data:
        changes["volume_l"] = data["volume_l"]
    if "temperature_sensors" in data:
        ids = _sensor_ids(repo, data["temperature_sensors"])
        for sensor_id in ids:
            sensor = repo.get(SensorAssignment, sensor_id)
            if sensor.quantity is not MeasuredQuantity.STORAGE_TEMPERATURE:  # type: ignore[attr-defined]
                raise _service_error("heat_sensor_wrong_quantity", sensor=sensor.entity_id, quantity=MeasuredQuantity.STORAGE_TEMPERATURE.value)  # type: ignore[attr-defined]
        changes["temperature_sensor_ids"] = ids
    if "loss_coefficient" in data:
        changes["loss_coefficient"] = data["loss_coefficient"]
        changes["loss_coefficient_state"] = ModelStateInfo(origin="user", valid_from=dt_util.utcnow())
    for key in data["clear"]:
        if key == "temperature_sensors":
            changes["temperature_sensor_ids"] = ()
        elif key == "loss_coefficient":
            changes["loss_coefficient"], changes["loss_coefficient_state"] = None, None
        else:
            changes[key] = None
    if not changes:
        raise _service_error("heat_update_empty")
    repo.update(dataclasses.replace(storage, **changes))
    _commit(hass, entry)
    return {"heat_storage_id": storage.id}


def _consumer_target(hass: HomeAssistant, kind: HeatConsumerKind, target: str | None, own_id: str | None) -> str | None:
    """The target a consumer of ``kind`` may have (decisions 24 and 25): a heating zone needs a free greenhouse entry, a
    circuit may name its circuit, a third party has none."""
    if kind is HeatConsumerKind.HEATING_ZONE:
        if not target:
            raise _service_error("heat_target_required")
        greenhouse = _greenhouse_entry(hass, target)
        _check_zone_free(hass, greenhouse, own_id)
        return greenhouse.entry_id
    if kind is HeatConsumerKind.THIRD_PARTY and target:
        raise _service_error("heat_target_third_party")
    return target


async def _async_update_heat_consumer(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Change a heat consumer: name, kind, priority, target, temperatures, power limit, demand source, loss coefficient.

    Changing the kind applies the rules of the creation again (a heating zone needs its greenhouse, a third party has no
    target). The priority is not defaulted: it changes only when given.
    """
    data = call.data
    entry = _get_entry(hass, data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    repo = entry.runtime_data.repository
    consumer = _resolve(repo, HeatConsumer, data["consumer"])
    _check_clear_conflicts(data, [(k, k) for k in _CLEAR_CONSUMER])
    changes: dict[str, Any] = {
        k: data[k] for k in (
            "priority", "min_temperature_c", "target_temperature_c", "power_limit_w", "heat_loss_coefficient_w_per_k",
            "demand_meter_entity", "demand_estimate_kwh_per_day",
        ) if k in data
    }  # fmt: skip
    if ATTR_NAME in data:
        changes["name"] = data[ATTR_NAME]
    if "demand_source" in data:
        changes["demand_source"] = DemandSource(data["demand_source"])
    if "demand_profile_kwh_per_day" in data:
        changes["demand_profile_kwh_per_day"] = tuple(data["demand_profile_kwh_per_day"])
    for key in data["clear"]:
        changes[key] = () if key == "demand_profile_kwh_per_day" else None
    kind = HeatConsumerKind(data["kind"]) if "kind" in data else consumer.kind
    if "kind" in data or "target_id" in data or "target_id" in data["clear"]:
        target = data.get("target_id") if "target_id" in data else (None if "target_id" in data["clear"] or kind is not consumer.kind else consumer.target_id)
        changes["kind"] = kind
        changes["target_id"] = _consumer_target(hass, kind, target, consumer.id)
    if not changes:
        raise _service_error("heat_update_empty")
    updated = dataclasses.replace(consumer, **changes)
    updated.validate()
    repo.update(updated)
    _commit(hass, entry)
    return {"heat_consumer_id": consumer.id}


def _heater_consumers(repo: Any, references: Iterable[str]) -> tuple[str, ...]:
    ids: list[str] = []
    for reference in references:
        found = _resolve(repo, HeatConsumer, reference).id
        if found not in ids:
            ids.append(found)
    return tuple(ids)


async def _async_create_auxiliary_heater(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Capture an electric auxiliary heater: its entity, power, the consumers it serves and its energy meter entity.

    Capture only: this software never switches the entity (stage HS; the release fields of the model stay unused).
    """
    data = call.data
    entry = _get_entry(hass, data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    repo = entry.runtime_data.repository
    heater = AuxiliaryHeater(
        name=data[ATTR_NAME],
        kind=AuxiliaryHeaterKind(data["kind"]),
        entity_id=data.get("entity_id"),
        power_w=data.get("power_w"),
        consumer_ids=_heater_consumers(repo, data.get("consumers", ())),
        energy_meter_entity=data.get("energy_meter_entity"),
    )
    _add_to_heat_system(hass, entry, heater, "auxiliary_heater_ids")
    return {"auxiliary_heater_id": heater.id}


async def _async_update_auxiliary_heater(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Change a captured auxiliary heater (capture only, nothing is switched)."""
    data = call.data
    entry = _get_entry(hass, data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    repo = entry.runtime_data.repository
    heater = _resolve(repo, AuxiliaryHeater, data["heater"])
    _check_clear_conflicts(data, [(k, k) for k in _CLEAR_HEATER])
    changes: dict[str, Any] = {k: data[k] for k in ("entity_id", "power_w", "energy_meter_entity") if k in data}
    if ATTR_NAME in data:
        changes["name"] = data[ATTR_NAME]
    if "kind" in data:
        changes["kind"] = AuxiliaryHeaterKind(data["kind"])
    if "consumers" in data:
        changes["consumer_ids"] = _heater_consumers(repo, data["consumers"])
    for key in data["clear"]:
        changes["consumer_ids" if key == "consumers" else key] = () if key == "consumers" else None
    if not changes:
        raise _service_error("heat_update_empty")
    repo.update(dataclasses.replace(heater, **changes))
    _commit(hass, entry)
    return {"auxiliary_heater_id": heater.id}


# ---------------------------------------------------------------------------------------------------------------------
# Stage AV (owner decision 2026-11-04): every heat source gets an availability switch. Information only: it never actuates
# anything; every calculation leaves an unavailable source out and says so (core/availability.py).
# ---------------------------------------------------------------------------------------------------------------------

SET_HEAT_SOURCE_AVAILABLE_SCHEMA = vol.Schema(
    {
        # the heat-system entry for a collector array, auxiliary heater or heat storage; the greenhouse entry for greenhouse_heating
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required("kind"): vol.In(list(AVAILABILITY_KINDS)),
        # name or id of the source (not for greenhouse_heating: the greenhouse's own heating power has no name)
        vol.Optional("source"): _NAME,
        vol.Required("available"): cv.boolean,
        # free text, e.g. "not mounted yet"; an empty text removes the note
        vol.Optional("note"): cv.string,
    }
)
_AVAILABILITY_CLASSES = {"collector_array": CollectorArray, "auxiliary_heater": AuxiliaryHeater, "heat_storage": HeatStorage}


async def _async_set_heat_source_available(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Mark a heat source as available or not available (information only, nothing is switched).

    ``kind`` is ``collector_array``, ``auxiliary_heater`` or ``heat_storage`` (``entry_id`` = the heat system, ``source`` =
    the name or id of the source), or ``greenhouse_heating`` (``entry_id`` = the greenhouse whose own heating power, set with
    ``set_heating_power``, is meant). The optional ``note`` says why ("not mounted yet"); a note given without a change of
    ``available`` is kept as it is, an empty note removes it. Nothing is deleted: marking it available again restores it.
    """
    data = call.data
    kind = data["kind"]
    flag = bool(data["available"])
    stamp = dt_util.utcnow()
    if kind == "greenhouse_heating":
        entry = _get_entry(hass, data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
        store = entry.runtime_data
        greenhouse = _get_active(store.repository, Greenhouse, store.greenhouse_id or "")
        if greenhouse.heating_power_w is None:
            raise _service_error("availability_heating_power_missing")
        changes: dict[str, Any] = {"heating_available": flag, "heating_available_changed_at": stamp}
        if "note" in data:
            changes["heating_available_note"] = data["note"].strip() or None
        store.repository.update(dataclasses.replace(greenhouse, **changes))
        _commit(hass, entry)
        return {
            "kind": kind, "id": greenhouse.id, "name": greenhouse.name, "available": flag,
            "available_note": changes.get("heating_available_note", greenhouse.heating_available_note),
            "available_changed_at": stamp.isoformat(),
        }
    if not data.get("source"):
        raise _service_error("availability_source_required")
    entry = _get_entry(hass, data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    repo = entry.runtime_data.repository
    record = _resolve(repo, _AVAILABILITY_CLASSES[kind], data["source"])
    changes = {"available": flag, "available_changed_at": stamp}
    if "note" in data:
        changes["available_note"] = data["note"].strip() or None
    repo.update(dataclasses.replace(record, **changes))
    _commit(hass, entry)
    return {
        "kind": kind, "id": record.id, "name": record.name, "available": flag,
        "available_note": changes.get("available_note", record.available_note), "available_changed_at": stamp.isoformat(),
    }


def _period(day: Any, days: int, zone: Any) -> tuple[datetime, datetime]:
    """The local days from ``day`` (default today) as UTC times ``[start, end)``."""
    first = day or datetime.now(zone).date()
    start = datetime.combine(first, time(), tzinfo=zone)
    end = datetime.combine(first + timedelta(days=days), time(), tzinfo=zone)
    return dt_util.as_utc(start), dt_util.as_utc(end)


def _weather_hours(block: dict[str, list[Any]]) -> tuple[WeatherHour, ...]:
    """The Open-Meteo hourly block as hours (UTC; a missing value stays ``None``)."""
    hours = []
    for index, stamp in enumerate(block["time"]):
        dni, temperature = block["direct_normal_irradiance"][index], block["temperature_2m"][index]
        hours.append(
            WeatherHour(
                datetime.fromisoformat(stamp).replace(tzinfo=UTC),
                None if dni is None else float(dni),
                None if temperature is None else float(temperature),
            )
        )
    return tuple(hours)


async def _async_collector_yield(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Expected heat yield of the collector arrays for a day or a period (read-only).

    EN ISO 9806 characteristic with the irradiance on the tilted plane of Open-Meteo (``global_tilted_irradiance``), its
    direct share for the incidence angle modifier and the horizon profile, the sun position of the built-in sun code and the
    ambient temperature (outdoor sensor of the heat system, else the Open-Meteo forecast, else the value given). The mean
    collector temperature is the collector sensor or the value given. A value that is missing gives ``unknown`` with the
    causes, never a guess. The location is the one of Home Assistant (the heat system stores no site); it is sent to
    Open-Meteo for the data and neither stored nor logged here. Past days work as far as the forecast service reaches back.
    """
    data = call.data
    entry = _get_entry(hass, data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    repo = entry.runtime_data.repository
    system = _heat_system(entry)
    requested = [_resolve(repo, CollectorArray, data["array"])] if data.get("array") else [
        a for a in (repo.get(CollectorArray, i) for i in system.collector_array_ids) if not a.archived
    ]
    # stage AV: an array marked as not available is listed as excluded and not calculated, never a silent zero
    arrays = [a for a in requested if is_available(a)]
    excluded_rows = [
        {
            "array_id": a.id, "name": a.name, "status": "excluded", "excluded": True, "value": None, "assumptions": [],
            "causes": [excluded_note("collector_array", a.name, a.available_note)],
        }
        for a in requested if not is_available(a)
    ]
    latitude, longitude, elevation, zone = await _site(hass, None)
    start, end = _period(data.get("day"), data["days"], zone)
    response: dict[str, Any] = {
        "status": ResultStatus.UNKNOWN.value, "total_kwh": None, "arrays": excluded_rows, "assumptions": [], "causes": [],
        "period": {"start": start.isoformat(), "end": end.isoformat()}, "attribution": ATTRIBUTION,
    }
    if not requested:
        response["causes"].append(note("heat.yield_no_arrays"))
        return response
    if not arrays:
        response["causes"].extend([note("availability.no_collector_available"), *(r["causes"][0] for r in excluded_rows)])
        return response
    notes: list[Any] = [note("heat.yield_location_from_home_assistant"), *(r["causes"][0] for r in excluded_rows)]
    days_utc = (end.date() - start.date()).days + 1
    url = OpenMeteoHourly.forecast_url(latitude, longitude, start.date(), days_utc)
    weather_result = OpenMeteoHourly(_fetcher(await _prefetch_json(hass, url))).get(url)
    weather: tuple[WeatherHour, ...] = ()
    if weather_result.value is not None:
        weather = _weather_hours(weather_result.value)
    else:
        notes.append(note("heat.yield_weather_unavailable"))
    source = _history_source(hass, entry)
    rows = []
    for array in arrays:
        irradiance: Any = None
        if array.tilt_deg is not None and array.azimuth_deg is not None:
            tilt, azimuth = array.tilt_deg, array.azimuth_deg
            document = await _prefetch_json(hass, OpenMeteoIrradiance.build_url(latitude, longitude, tilt, azimuth, start, end))
            irradiance = OpenMeteoIrradiance(_fetcher(document))
        interfaces = Interfaces(sun_position=NoaaSunPosition())
        if irradiance is not None:
            interfaces.irradiance_forecast = irradiance
        if source.available:
            interfaces.time_series_source = source
        module = ALL_MODULES["L"](ModuleContext(repository=repo, interfaces=interfaces, global_repository=_global(hass).repository))
        result = await source.async_run(
            lambda m=module, a=array: m.collector_yield(
                a.id, start, end, latitude=latitude, longitude=longitude, elevation_m=elevation,
                mean_collector_temp_c=data.get("mean_collector_temp_c"), ambient_temp_c=data.get("ambient_temp_c"), weather=weather,
            )
        )
        rows.append(
            {
                "array_id": array.id, "name": array.name, "status": result.status.value, "value": to_dict(result.value),
                "assumptions": list(result.assumptions), "causes": list(result.causes),
            }
        )
    known = [r["value"]["kwh"] for r in rows if r["value"] is not None]
    response["arrays"] = [*rows, *excluded_rows]
    if len(known) == len(rows):
        response["status"], response["total_kwh"] = ResultStatus.ESTIMATED.value, sum(known)
    else:
        notes.append(note("heat.yield_total_incomplete"))
    response["assumptions"] = notes
    return source.apply(response)


def _price_of(hass: HomeAssistant, entry_like: Any) -> tuple[float | None, bool, Any | None]:
    """The electricity price set at the greenhouse of an entry: ``(price, from an entity, cause)``; ``None`` = not set."""
    if entry_like is None or entry_like.state is not ConfigEntryState.LOADED:
        return None, False, None
    data = entry_like.runtime_data
    try:
        greenhouse = data.repository.get(Greenhouse, data.greenhouse_id or "")
    except DomainError:
        return None, False, None
    source = greenhouse.electricity_price
    if source.fixed_value is not None:
        return source.fixed_value, False, None
    if source.entity_id:
        state = hass.states.get(source.entity_id)
        try:
            return float(state.state), True, None  # type: ignore[union-attr]
        except (AttributeError, TypeError, ValueError):
            return None, True, note("heat.price_entity_unavailable", entity_id=source.entity_id)
    return None, False, None


def _consumer_greenhouse_entry(hass: HomeAssistant, consumer: HeatConsumer) -> Any:
    """The greenhouse entry a consumer heats: the entry of a heating zone, the entry that holds the circuit of a circuit consumer."""
    if consumer.kind is HeatConsumerKind.HEATING_ZONE:
        found = _entry_by_id(hass, consumer.target_id or "")
        return found if found is not None and found.domain == DOMAIN else None
    if consumer.kind is HeatConsumerKind.CIRCUIT and consumer.target_id:
        for other in _entries(hass):
            if other.state is ConfigEntryState.LOADED and other.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_GREENHOUSE:
                try:
                    other.runtime_data.repository.get(Circuit, consumer.target_id)
                except DomainError:
                    continue
                return other
    return None


def _heater_prices(
    hass: HomeAssistant, repo: Any, heaters: list[AuxiliaryHeater], given: float | None
) -> tuple[dict[str, float], dict[str, Any], list[Any]]:
    """The price per kWh of each heater: the one given, else the price set at the greenhouse of its consumers.

    The consumers of a heater name their greenhouses (heating zone: that greenhouse; circuit: the greenhouse of the circuit);
    the heater has a price when every price found is the same one. No price, or different ones, gives the cause instead.
    """
    prices: dict[str, float] = {}
    causes: dict[str, Any] = {}
    notes: list[Any] = []
    if given is not None:
        notes.append(note("heat.price_given"))
        return {h.id: given for h in heaters}, causes, notes
    from_entity = False
    for heater in heaters:
        found: set[float] = set()
        reached = False
        cause: Any = None
        for consumer_id in heater.consumer_ids:
            try:
                consumer = repo.get(HeatConsumer, consumer_id)
            except DomainError:
                continue
            if consumer.archived:
                continue
            greenhouse_entry = _consumer_greenhouse_entry(hass, consumer)
            if greenhouse_entry is None:
                continue
            reached = True
            price, by_entity, why = _price_of(hass, greenhouse_entry)
            from_entity = from_entity or by_entity
            cause = cause or why
            if price is not None:
                found.add(price)
        if len(found) == 1:
            prices[heater.id] = next(iter(found))
        elif len(found) > 1:
            causes[heater.id] = note("heat.price_differs")
        elif cause is not None:
            causes[heater.id] = cause
        elif not reached:
            causes[heater.id] = note("heat.price_no_zone")
    if from_entity:
        notes.append(note("heat.price_entity_current"))
    return prices, causes, notes


async def _async_heat_energy_cost(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Electric energy and cost per auxiliary heater and per consumer for a day or a period (read-only).

    The energy is read from each heater's energy meter entity in the history (InfluxDB first, else the recorder): the sum of
    the rises of the cumulative meter. The unit comes from the energy sensor assignment of that entity, else from the
    entity's unit now. The cost is the energy times the price per kWh of the greenhouse the consumers of the heater heat
    (set with ``set_electricity_price``), or the price given in the call. Nothing is switched.
    """
    data = call.data
    entry = _get_entry(hass, data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM)
    repo = entry.runtime_data.repository
    system = _heat_system(entry)
    _latitude, _longitude, _elevation, zone = await _site(hass, None)
    start, end = _period(data.get("day"), data["days"], zone)
    heaters = [h for h in (repo.get(AuxiliaryHeater, i) for i in system.auxiliary_heater_ids) if not h.archived]
    stored = [a for a in repo.list(SensorAssignment) if isinstance(a, SensorAssignment)]
    known = {a.entity_id for a in stored if a.quantity is MeasuredQuantity.ENERGY}
    extra = []
    for heater in heaters:
        entity = heater.energy_meter_entity
        if entity and entity not in known:
            state = hass.states.get(entity)
            unit = state.attributes.get("unit_of_measurement") if state is not None else None
            if unit:  # a transient assignment, never stored: without a unit the read stays unknown
                extra.append(SensorAssignment(name=f"energy {entity}", quantity=MeasuredQuantity.ENERGY, entity_id=entity, input_unit=unit,
                                              scope_kind=HEAT_SYSTEM_SCOPE, scope_id=system.id))
                known.add(entity)
    source = HistorySource(hass, [*stored, *extra], getattr(entry.runtime_data, "influx", None))
    prices, price_causes, notes = _heater_prices(hass, repo, heaters, data.get("price_per_kwh"))
    interfaces = Interfaces()
    if source.available:
        interfaces.time_series_source = source
    module = ALL_MODULES["L"](ModuleContext(repository=repo, interfaces=interfaces, global_repository=_global(hass).repository))
    result = await source.async_run(lambda: module.auxiliary_energy(system.id, start, end, prices=prices, price_causes=price_causes))
    response = {
        "status": result.status.value, "value": to_dict(result.value), "assumptions": [*result.assumptions, *notes],
        "causes": list(result.causes), "period": {"start": start.isoformat(), "end": end.isoformat()},
        "price_unit": "currency unit per kWh",
    }
    return source.apply(response)


async def _async_set_electricity_price(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set where the electricity price of a greenhouse comes from: a fixed value or an entity (currency unit per kWh).

    The price source is one of the two, so giving both is refused; ``clear`` sets it back to "not set". The cost of an
    auxiliary heater uses the price of the greenhouse its consumers heat.
    """
    data = call.data
    entry = _get_entry(hass, data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    if "fixed_value" in data and "price_entity_id" in data:
        raise _service_error("electricity_price_one_source")
    if data["clear"] and ("fixed_value" in data or "price_entity_id" in data):
        raise _service_error("value_set_and_cleared", field="price")
    if not data["clear"] and "fixed_value" not in data and "price_entity_id" not in data:
        raise _service_error("heat_update_empty")
    repo = entry.runtime_data.repository
    greenhouse = repo.get(Greenhouse, entry.runtime_data.greenhouse_id or "")
    price = ElectricityPriceSource(entity_id=data.get("price_entity_id"), fixed_value=data.get("fixed_value"))
    repo.update(dataclasses.replace(greenhouse, electricity_price=price))
    _commit(hass, entry)
    return {"entry_id": entry.entry_id, "fixed_value": price.fixed_value, "price_entity_id": price.entity_id}

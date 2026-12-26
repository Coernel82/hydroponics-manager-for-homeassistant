"""Nutrient solution: circuits, tanks, fertilizers, recipes, circuit events, probes, tank change (D), water uptake."""

import dataclasses
from datetime import timedelta
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE
from ...core.approval import climate_coverage, hypothetical_coverage
from ...core.circuit_events import calibrate, new_circuit_event
from ...core.errors import DomainError, NotFound, ValidationFailed
from ...core.interfaces import Interfaces
from ...core.model.circuit import (
    Circuit,
    CircuitEventKind,
    Fertilizer,
    MeasuredQuantity,
    Recipe,
    RecipeItem,
    SensorAssignment,
    Tank,
)
from ...core.model.crops import Crop, NUTRIENT_QUANTITIES
from ...core.model.assistant import NutrientCompromiseSettings
from ...core.model.greenhouse import Greenhouse
from ...core.temperature_compromise import STRONG_COMPROMISE_KELVIN, strong_limit_of
from ...core.nutrient_compromise import (
    NOT_TOLERATED_PERCENT,
    PH_NOT_TOLERATED_UNITS,
    PH_STRONG_UNITS,
    STRONG_COMPROMISE_PERCENT,
    ph_settings_of,
    settings_of,
    tolerance_of,
)
from ...core.modules import ALL_MODULES, ModuleContext
from ...core.phases import phase_key
from ...core.sensors import find_assignment
from ...core.texts import note
from ..data import HydroponicsConfigEntry
from .common import (
    _DATETIME,
    _DAYS,
    _FLOAT,
    _NAME,
    _POSITIVE,
    ATTR_ASSIGNMENT_ID,
    ATTR_AT,
    ATTR_CIRCUIT,
    ATTR_CLEAR,
    ATTR_COMPOSITION,
    ATTR_COMPOSITION_BASIS,
    ATTR_CONCENTRATION,
    ATTR_CROP,
    ATTR_EC_AFTER,
    ATTR_ENTRY_ID,
    ATTR_FERTILIZER,
    ATTR_FERTILIZERS,
    ATTR_INTERVAL_DAYS,
    ATTR_ITEMS,
    ATTR_KIND,
    ATTR_LEVEL_ENTITY,
    ATTR_LEVEL_UNIT,
    ATTR_LITERS,
    ATTR_ML,
    ATTR_ML_PER_L,
    ATTR_NAME,
    ATTR_NOTE,
    ATTR_PH_AFTER,
    ATTR_PHASE,
    ATTR_RECIPE,
    ATTR_REORDER_THRESHOLD_ML,
    ATTR_STAGE,
    ATTR_CROPS,
    ATTR_STOCK_ML,
    ATTR_NOT_TOLERATED_PERCENT,
    ATTR_PH_NOT_TOLERATED_UNITS,
    ATTR_PH_STRONG_UNITS,
    ATTR_TEMPERATURE_STRONG_KELVIN,
    ATTR_STRONG_PERCENT,
    ATTR_TANKS,
    ATTR_SYSTEM,
    ATTR_TOPUP_RATIO,
    ATTR_VOLUME_L,
    ATTR_WATER_L,
    ATTR_WINDOW_DAYS,
    _check_name_free,
    _commit,
    _get_active,
    _get_entry,
    _global,
    _history_source,
    _iso,
    _library_phases,
    _module_context,
    _module_response,
    _NO_RECORDER,
    _recorder_module,
    _refresh_entries,
    _resolve,
    _resolve_phase,
    _result_response,
    _service_error,
)

ADVISE_TANK_CHANGE_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_CIRCUIT): _NAME})

SET_TANK_CHANGE_SETTINGS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CIRCUIT): _NAME,
        vol.Optional(ATTR_INTERVAL_DAYS): vol.All(_FLOAT, vol.Range(min=0.0, min_included=False, max=3650)),
        vol.Optional(ATTR_TOPUP_RATIO): vol.All(_FLOAT, vol.Range(min=0.0, min_included=False, max=100)),
    }
)

FERTILIZER_STOCK_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_FERTILIZER): _NAME,
    }
)

RECIPE_DOSES_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CIRCUIT): _NAME,
        vol.Optional(ATTR_PHASE, default=""): cv.string,
        vol.Required(ATTR_LITERS): vol.All(_FLOAT, vol.Range(min=0)),
    }
)

#: The element keys of a composition as the user writes them (``n``, ``ca`` ...); stored as the nutrient quantity (``nutrient_n``).
_COMPOSITION_KEYS = tuple(q.value.removeprefix("nutrient_") for q in NUTRIENT_QUANTITIES)
#: mg of the element per ml (liquid) or per g (solid) of the product, as the user entered it from the label or data sheet.
_COMPOSITION = vol.All(
    vol.Schema({vol.In(_COMPOSITION_KEYS): vol.All(_FLOAT, vol.Range(min=0, max=1_000_000))}), vol.Length(min=1)
)
_COMPOSITION_BASIS = vol.In(["ml", "g"])

CREATE_FERTILIZER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_NAME): _NAME,
        vol.Inclusive(ATTR_COMPOSITION, "composition"): _COMPOSITION,
        vol.Inclusive(ATTR_COMPOSITION_BASIS, "composition"): _COMPOSITION_BASIS,
        vol.Optional(ATTR_STOCK_ML): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Optional(ATTR_CONCENTRATION): cv.string,
        # Omitted: the developer default (a share of the entered stock, developer decision 32).
        vol.Optional(ATTR_REORDER_THRESHOLD_ML): vol.All(_FLOAT, vol.Range(min=0)),
    }
)

#: Fields of a fertilizer that ``update_fertilizer`` can reset (``clear``): the threshold goes back to the developer default.
_FERTILIZER_CLEARABLE = (ATTR_REORDER_THRESHOLD_ML, ATTR_CONCENTRATION, ATTR_COMPOSITION)
UPDATE_FERTILIZER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_FERTILIZER): _NAME,
        # A new stock (a restock or a count): dosing from ``at`` on is subtracted from it.
        vol.Optional(ATTR_STOCK_ML): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Optional(ATTR_AT): _DATETIME,
        vol.Optional(ATTR_REORDER_THRESHOLD_ML): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Optional(ATTR_CONCENTRATION): vol.All(cv.string, vol.Length(min=1, max=100)),
        # Stage NR: the composition replaces the stored one as a whole (the basis comes with it).
        vol.Optional(ATTR_COMPOSITION): _COMPOSITION,
        vol.Optional(ATTR_COMPOSITION_BASIS): _COMPOSITION_BASIS,
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In(_FERTILIZER_CLEARABLE)]),
    }
)

CREATE_CIRCUIT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_NAME): _NAME,
        vol.Optional(ATTR_VOLUME_L): _POSITIVE,
    }
)

CREATE_RECIPE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CIRCUIT): _NAME,
        vol.Optional(ATTR_PHASE, default=""): cv.string,
        vol.Required(ATTR_ITEMS): vol.All(
            cv.ensure_list,
            vol.Length(min=1),
            [vol.Schema({vol.Required(ATTR_FERTILIZER): _NAME, vol.Required(ATTR_ML_PER_L): _POSITIVE})],
        ),
    }
)

SET_LEVEL_SENSOR_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CIRCUIT): _NAME,
        vol.Required(ATTR_LEVEL_ENTITY): cv.entity_id,
        vol.Required(ATTR_LEVEL_UNIT): _NAME,
    }
)
ADD_TANK_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CIRCUIT): _NAME,
        vol.Required(ATTR_NAME): _NAME,
        vol.Optional(ATTR_VOLUME_L): _POSITIVE,
        vol.Inclusive(ATTR_LEVEL_ENTITY, "level"): cv.entity_id,
        vol.Inclusive(ATTR_LEVEL_UNIT, "level"): _NAME,
    }
)

TANK_FORECAST_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_CIRCUIT): _NAME, vol.Required(ATTR_WINDOW_DAYS): _DAYS}
)
WATER_UPTAKE_SCHEMA = TANK_FORECAST_SCHEMA

_FERTILIZER_LINE = vol.Schema({vol.Required(ATTR_FERTILIZER): _NAME, vol.Required(ATTR_ML): vol.All(_FLOAT, vol.Range(min=0, min_included=False))})
RECORD_CIRCUIT_EVENT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CIRCUIT): _NAME,
        vol.Required(ATTR_KIND): vol.In(
            [CircuitEventKind.DOSING.value, CircuitEventKind.TANK_CHANGE.value, CircuitEventKind.REFILL.value]
        ),
        vol.Optional(ATTR_AT): _DATETIME,
        vol.Optional(ATTR_WATER_L): vol.All(_FLOAT, vol.Range(min=0, min_included=False)),
        vol.Optional(ATTR_FERTILIZERS, default=[]): vol.All(cv.ensure_list, [_FERTILIZER_LINE]),
        vol.Optional(ATTR_PH_AFTER): vol.All(_FLOAT, vol.Range(min=0, max=14)),
        vol.Optional(ATTR_EC_AFTER): vol.All(_FLOAT, vol.Range(min=0, max=20)),
        vol.Optional(ATTR_NOTE, default=""): vol.All(cv.string, vol.Length(max=500)),
    }
)
RECORD_CALIBRATION_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_ASSIGNMENT_ID): cv.string,
        vol.Optional(ATTR_AT): _DATETIME,
        # The sensor's own calibration interval (omitted: unchanged; never set: the developer default of module D).
        vol.Optional(ATTR_INTERVAL_DAYS): vol.All(_FLOAT, vol.Range(min=0, min_included=False, max=3650)),
        vol.Optional(ATTR_NOTE, default=""): vol.All(cv.string, vol.Length(max=500)),
    }
)
PROBE_CALIBRATION_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})


async def _async_advise_tank_change(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Tank change advice; with the recorder, the latest reading of the circuit's EC sensor feeds the EC drift (display)."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    circuit = _resolve(repo, Circuit, call.data[ATTR_CIRCUIT])
    now = dt_util.utcnow()
    history: list = []
    reading, notes = await _ec_reading(hass, entry, circuit.id, now, history)
    response = _module_response(hass, entry, "D", "advise_tank_change", circuit.id, now, reading)
    response["assumptions"] = [*response["assumptions"], *notes]
    return history[0].apply(response) if history else response


async def _ec_reading(
    hass: HomeAssistant, entry: Any, circuit_id: str, now: Any, history: list | None = None
) -> tuple[tuple[Any, float] | None, list[Any]]:
    """The latest EC sensor reading of a circuit since its last tank change ``(time, mS/cm)``, and notes.

    The EC sensor is the assignment of quantity EC for the circuit (else the greenhouse-wide one). ``None`` without a
    tank change, without such a sensor, without recorder or without a usable reading (named in the notes).
    """
    repo = entry.runtime_data.repository
    context = ModuleContext(repository=repo, interfaces=Interfaces(), global_repository=_global(hass).repository)
    change = ALL_MODULES["D"](context).last_tank_change(circuit_id, now)
    assignment = find_assignment(repo, MeasuredQuantity.EC, "circuit", circuit_id)
    if change is None or assignment is None:
        return None, [] if change is None else [note("nutrient.ec_drift_no_sensor")]
    source = _history_source(hass, entry)
    if not source.available:
        return None, [note("nutrient.ec_drift_recorder_not_loaded")]
    series = await source.async_run(source.read, assignment.entity_id, change.time, now)
    if history is not None:
        history.append(source)
    points = [
        p
        for p in (series.value or ())
        if (assignment.valid_min is None or p.value >= assignment.valid_min) and (assignment.valid_max is None or p.value <= assignment.valid_max)
    ]
    if not points:
        causes = list(series.causes) or [note("nutrient.ec_drift_no_usable_reading")]
        return None, [note("nutrient.ec_drift_sensor_causes", entity_id=assignment.entity_id, causes=causes)]
    last = max(points, key=lambda p: p.time)
    return (last.time, last.value), [note("nutrient.ec_drift_latest_reading", entity_id=assignment.entity_id)]


async def _async_set_tank_change_settings(hass: HomeAssistant, call: ServiceCall) -> None:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    circuit = _resolve(repo, Circuit, call.data[ATTR_CIRCUIT])
    # Replaces both values: a missing value clears the setting (the developer default applies / the trigger is off).
    changed = dataclasses.replace(
        circuit, tank_change_interval_days=call.data.get(ATTR_INTERVAL_DAYS), tank_change_topup_ratio=call.data.get(ATTR_TOPUP_RATIO)
    )
    changed.validate()
    repo.update(changed)
    _commit(hass, entry)


async def _async_fertilizer_stock(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    fertilizer = _resolve(_global(hass).repository, Fertilizer, call.data[ATTR_FERTILIZER])
    return _module_response(hass, entry, "D", "fertilizer_stock", fertilizer.id)


async def _async_recipe_doses(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    circuit = _resolve(entry.runtime_data.repository, Circuit, call.data[ATTR_CIRCUIT])
    phase = _phase_ref(_global(hass).repository, call.data[ATTR_PHASE])
    return _module_response(hass, entry, "D", "recipe_doses", circuit.id, phase, call.data[ATTR_LITERS])


def _phase_ref(glob: Any, reference: str) -> str:
    """The key of the phase a recipe call names (key or name; developer decision 8); ``""`` = all phases.

    An unknown phase is passed on as its key form: a read finds no recipe then and says so.
    """
    if not reference.strip():
        return ""
    try:
        return _resolve_phase(_library_phases(glob), reference)
    except (ServiceValidationError, DomainError):
        return phase_key(reference)


def _composition_of(entered: dict[str, float] | None) -> dict[str, float]:
    """The composition as stored: keys as nutrient quantities (``n`` -> ``nutrient_n``), amounts as floats."""
    return {f"nutrient_{key}": float(value) for key, value in (entered or {}).items()}


async def _async_create_fertilizer(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    fertilizer = Fertilizer(
        name=call.data[ATTR_NAME],
        stock_ml=call.data.get(ATTR_STOCK_ML),
        concentration=call.data.get(ATTR_CONCENTRATION),
        reorder_threshold_ml=call.data.get(ATTR_REORDER_THRESHOLD_ML),
        composition=_composition_of(call.data.get(ATTR_COMPOSITION)),
        composition_basis=call.data.get(ATTR_COMPOSITION_BASIS),
    )
    global_data = _global(hass)
    global_data.repository.add(fertilizer)
    global_data.async_schedule_save()
    _refresh_entries(hass)  # the own to-do lists show a fertilizer to reorder
    return {"fertilizer_id": fertilizer.id}


async def _async_update_fertilizer(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Change the stock, the reorder threshold or the concentration of a fertilizer (shared by all greenhouses).

    A new stock is the stock at ``at`` (default now, never in the future): dosing recorded from then on is subtracted
    from it, earlier dosing no longer counts. Omitted fields stay as they are; ``clear`` resets the threshold (to the
    developer default, developer decision 32) or removes the concentration.
    """
    global_data = _global(hass)
    fertilizer = _resolve(global_data.repository, Fertilizer, call.data[ATTR_FERTILIZER])
    data, clear = call.data, set(call.data[ATTR_CLEAR])
    both = [key for key in clear if key in data]
    if both:
        raise _service_error("fertilizer_value_set_and_cleared", field=", ".join(sorted(both)))
    if ATTR_AT in data and ATTR_STOCK_ML not in data:
        raise _service_error("fertilizer_update_empty")
    changes: dict[str, Any] = {key: data[key] for key in (ATTR_REORDER_THRESHOLD_ML, ATTR_CONCENTRATION) if key in data}
    changes.update(dict.fromkeys(clear - {ATTR_COMPOSITION}))
    if ATTR_COMPOSITION in data:
        if ATTR_COMPOSITION_BASIS not in data:
            raise _service_error("fertilizer_composition_basis_missing")
        changes |= {"composition": _composition_of(data[ATTR_COMPOSITION]), "composition_basis": data[ATTR_COMPOSITION_BASIS]}
    elif ATTR_COMPOSITION in clear:
        changes |= {"composition": {}, "composition_basis": None}
    elif ATTR_COMPOSITION_BASIS in data:
        if not fertilizer.composition:
            raise _service_error("fertilizer_composition_basis_missing")
        changes["composition_basis"] = data[ATTR_COMPOSITION_BASIS]
    if ATTR_STOCK_ML in data:
        now = dt_util.utcnow()
        at = data.get(ATTR_AT) or now
        if at > now:
            raise ValidationFailed("event_in_future", time=at.isoformat())
        changes |= {"stock_ml": data[ATTR_STOCK_ML], "stock_set_at": at}
    if not changes:
        raise _service_error("fertilizer_update_empty")
    updated = dataclasses.replace(fertilizer, **changes)
    global_data.repository.update(updated)
    global_data.async_schedule_save()
    _refresh_entries(hass)  # a restock or a new threshold changes the items of the own to-do lists at once
    return {
        "fertilizer_id": updated.id, "stock_ml": updated.stock_ml, "stock_set_at": _iso(updated.stock_set_at),
        "reorder_threshold_ml": updated.reorder_threshold_ml, "concentration": updated.concentration,
        "composition": dict(updated.composition), "composition_basis": updated.composition_basis,
    }  # fmt: skip


async def _async_create_circuit(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    _check_name_free(data.repository, Circuit, call.data[ATTR_NAME])  # unique per kind and entry (decision 22)
    circuit = Circuit(name=call.data[ATTR_NAME], greenhouse_id=greenhouse.id, volume_l=call.data.get(ATTR_VOLUME_L))
    data.repository.add(circuit)
    _commit(hass, entry)
    return {"circuit_id": circuit.id}


async def _async_create_recipe(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    circuit = _resolve(entry.runtime_data.repository, Circuit, call.data[ATTR_CIRCUIT])
    global_data = _global(hass)
    # The phase is named by its key or its name and stored as its key (developer decision 8); "" = all phases.
    phase = _resolve_phase(_library_phases(global_data.repository), call.data[ATTR_PHASE]) if call.data[ATTR_PHASE].strip() else ""
    items = tuple(
        RecipeItem(
            fertilizer_id=_resolve(global_data.repository, Fertilizer, line[ATTR_FERTILIZER]).id,
            ml_per_l=line[ATTR_ML_PER_L],
        )
        for line in call.data[ATTR_ITEMS]
    )
    recipe = Recipe(
        name=f"{circuit.name} {call.data[ATTR_PHASE]}".strip(),
        circuit_id=circuit.id,
        phase_id=phase or None,
        items=items,
    )
    global_data.repository.add(recipe)
    global_data.async_schedule_save()
    _refresh_entries(hass)  # the fertilizers of the recipes of a circuit are watched for reordering
    return {"recipe_id": recipe.id}


async def _async_set_level_sensor(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    circuit = _resolve(repo, Circuit, call.data[ATTR_CIRCUIT])
    if any(isinstance(t, Tank) and not t.archived and t.circuit_id == circuit.id for t in repo.list(Tank)):
        raise _service_error("circuit_has_tanks")
    assignment = SensorAssignment(
        name=f"{circuit.name} level",
        quantity=MeasuredQuantity.LEVEL,
        entity_id=call.data[ATTR_LEVEL_ENTITY],
        input_unit=call.data[ATTR_LEVEL_UNIT],
    )
    assignment.validate()
    # Setting the sensor again replaces the circuit's previous level assignment (archived, not deleted), unless another
    # circuit or a tank still reads that entity; otherwise two active level assignments would remain.
    old_entity = circuit.level_source_entity
    still_used = old_entity is not None and (
        any(
            isinstance(c, Circuit) and c.id != circuit.id and c.level_source_entity == old_entity
            for c in repo.list(Circuit)
        )
        or any(isinstance(t, Tank) and t.level_source_entity == old_entity for t in repo.list(Tank))
    )
    if old_entity is not None and not still_used:
        for old in repo.list(SensorAssignment):
            if (
                isinstance(old, SensorAssignment) and old.quantity is MeasuredQuantity.LEVEL and old.scope_kind is None
                and old.entity_id == old_entity
            ):  # fmt: skip
                repo.update(dataclasses.replace(old, archived=True))
    repo.add(assignment)
    repo.update(dataclasses.replace(circuit, level_source_entity=call.data[ATTR_LEVEL_ENTITY]))
    _commit(hass, entry)
    return {"assignment_id": assignment.id}


async def _async_tank_forecast(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    circuit = _resolve(repo, Circuit, call.data[ATTR_CIRCUIT])
    built = _recorder_module(hass, entry, "D")
    if built is None:
        return dict(_NO_RECORDER)
    module, source = built
    result = await source.async_run(module.tank_forecasts, circuit.id, dt_util.utcnow(), call.data[ATTR_WINDOW_DAYS])
    return _result_response(result, source)


async def _async_add_tank(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    circuit = _resolve(repo, Circuit, call.data[ATTR_CIRCUIT])
    _check_name_free(repo, Tank, call.data[ATTR_NAME])  # unique per kind and entry (decision 22)
    if circuit.level_source_entity and not any(
        isinstance(t, Tank) and not t.archived and t.circuit_id == circuit.id for t in repo.list(Tank)
    ):
        raise _service_error("circuit_sensor_before_tanks")
    entity = call.data.get(ATTR_LEVEL_ENTITY)
    if entity and any(
        isinstance(t, Tank) and not t.archived and t.level_source_entity == entity for t in repo.list(Tank)
    ):
        raise _service_error("tank_level_entity_in_use")
    tank = Tank(
        name=call.data[ATTR_NAME],
        circuit_id=circuit.id,
        volume_l=call.data.get(ATTR_VOLUME_L),
        level_source_entity=entity,
    )
    tank.validate()
    repo.add(tank)
    if entity:
        repo.add(
            SensorAssignment(
                name=f"{circuit.name} {tank.name} level",
                quantity=MeasuredQuantity.LEVEL,
                entity_id=entity,
                input_unit=call.data[ATTR_LEVEL_UNIT],
            )
        )
    _commit(hass, entry)
    return {"tank_id": tank.id}


async def _async_water_uptake(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    circuit = _resolve(repo, Circuit, call.data[ATTR_CIRCUIT])
    built = _recorder_module(hass, entry, "G")
    if built is None:
        return dict(_NO_RECORDER)
    module, source = built
    end = dt_util.utcnow()
    start = end - timedelta(days=call.data[ATTR_WINDOW_DAYS])
    result = await source.async_run(module.water_uptake, circuit.id, start, end)
    return _result_response(result, source)


def _fertilizer_amounts(hass: HomeAssistant, lines: list[dict[str, Any]]) -> dict[str, float]:
    """Fertilizer lines (name or id, ml) as ``{fertilizer id: ml}``; a fertilizer named twice adds up."""
    amounts: dict[str, float] = {}
    for line in lines:
        fertilizer = _resolve(_global(hass).repository, Fertilizer, line[ATTR_FERTILIZER])
        amounts[fertilizer.id] = amounts.get(fertilizer.id, 0.0) + line[ATTR_ML]
    return amounts


async def _async_record_circuit_event(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Record a dosing, a tank change or a refill of a circuit that has happened (never in the future).

    The fertilizer amounts are subtracted from the stock (``fertilizer_stock``); a tank change restarts the tank change
    advice; the water of refills counts for its top-up trigger. pH and EC after the event are kept with it.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    circuit = _resolve(repo, Circuit, call.data[ATTR_CIRCUIT])
    now = dt_util.utcnow()
    after = {
        quantity.value: call.data[key]
        for key, quantity in ((ATTR_PH_AFTER, MeasuredQuantity.PH), (ATTR_EC_AFTER, MeasuredQuantity.EC))
        if key in call.data
    }
    event = new_circuit_event(
        CircuitEventKind(call.data[ATTR_KIND]),
        circuit.id,
        call.data.get(ATTR_AT) or now,
        now,
        water_l=call.data.get(ATTR_WATER_L),
        fertilizer_ml=_fertilizer_amounts(hass, call.data[ATTR_FERTILIZERS]),
        values_after=after,
        note=call.data[ATTR_NOTE],
    )
    repo.add(event)
    _commit(hass, entry)
    return {"event_id": event.id, "circuit_id": circuit.id, "kind": event.kind.value}


async def _async_record_calibration(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Record a calibration of a pH or EC probe: its calibration date (and, if given, its own interval) and an event."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    try:
        assignment = _get_active(repo, SensorAssignment, call.data[ATTR_ASSIGNMENT_ID])
    except NotFound as err:
        raise _service_error("sensor_not_assigned", assignment=call.data[ATTR_ASSIGNMENT_ID]) from err
    now = dt_util.utcnow()
    updated, event = calibrate(assignment, call.data.get(ATTR_AT) or now, now, call.data.get(ATTR_INTERVAL_DAYS), call.data[ATTR_NOTE])
    repo.update(updated)
    if event is not None:
        repo.add(event)
    _commit(hass, entry)
    return {
        "assignment_id": updated.id, "calibrated_at": _iso(updated.calibrated_at),
        "calibration_interval_days": updated.calibration_interval_days, "event_id": event.id if event is not None else None,
    }  # fmt: skip


async def _async_probe_calibration(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    return _module_response(hass, entry, "D", "probe_calibration", dt_util.utcnow())


# ---- stage NR: nutrient recipes of the registry, proposal, fertilizer dose, crop conditions (all read-only) ------------------

NUTRIENT_RECIPES_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_CIRCUIT): _NAME,
        vol.Optional(ATTR_CROP): _NAME,
        vol.Optional(ATTR_STAGE): vol.All(cv.string, vol.Length(min=1, max=40)),
        vol.Optional(ATTR_SYSTEM): vol.All(cv.string, vol.Length(min=1, max=40)),
    }
)
PROPOSE_NUTRIENT_RECIPE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CIRCUIT): _NAME,
        vol.Optional(ATTR_STAGE): vol.All(cv.string, vol.Length(min=1, max=40)),
        vol.Optional(ATTR_SYSTEM): vol.All(cv.string, vol.Length(min=1, max=40)),
    }
)
FERTILIZER_DOSE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_CIRCUIT): _NAME,
        # The group id of a registry recipe (from ``nutrient_recipes``); omitted: the recipe proposed for the circuit.
        vol.Optional(ATTR_RECIPE): vol.All(cv.string, vol.Length(min=1, max=200)),
        vol.Optional(ATTR_STAGE): vol.All(cv.string, vol.Length(min=1, max=40)),
        vol.Optional(ATTR_SYSTEM): vol.All(cv.string, vol.Length(min=1, max=40)),
    }
)
NUTRIENT_GROUPING_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        # the number of tanks to plan with ("what if I had 3 tanks"); omitted: the number of circuits of the greenhouse
        vol.Optional(ATTR_TANKS): vol.All(vol.Coerce(int), vol.Range(min=1, max=50)),
        # crops (ids or names) to group instead of the crops of the plantings, the accepted plan and the wishes
        vol.Optional(ATTR_CROPS): vol.All([_NAME], vol.Length(min=1, max=100)),
    }
)
SET_NUTRIENT_COMPROMISE_SETTINGS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_STRONG_PERCENT): vol.All(_FLOAT, vol.Range(min=0.0, min_included=False, max=1000)),
        vol.Optional(ATTR_NOT_TOLERATED_PERCENT): vol.All(_FLOAT, vol.Range(min=0.0, min_included=False, max=1000)),
        # stage Q: the pH limits in pH units outside a crop's range
        vol.Optional(ATTR_PH_STRONG_UNITS): vol.All(_FLOAT, vol.Range(min=0.0, min_included=False, max=14)),
        vol.Optional(ATTR_PH_NOT_TOLERATED_UNITS): vol.All(_FLOAT, vol.Range(min=0.0, min_included=False, max=14)),
        # stage TC: the strong limit of the temperature compromise in kelvin
        vol.Optional(ATTR_TEMPERATURE_STRONG_KELVIN): vol.All(_FLOAT, vol.Range(min=0.0, min_included=False, max=50)),
        vol.Optional(ATTR_CLEAR, default=False): cv.boolean,
    }
)
CROP_CONDITIONS_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_CIRCUIT): _NAME})


async def _async_nutrient_recipes(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The registry recipes of the crops of a circuit (or of one crop) next to the circuit's current recipe. Read-only."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    if ATTR_CIRCUIT not in call.data and ATTR_CROP not in call.data:
        raise _service_error("nutrient_recipes_target")
    circuit = _resolve(entry.runtime_data.repository, Circuit, call.data[ATTR_CIRCUIT]).id if ATTR_CIRCUIT in call.data else None
    crop = _resolve(_global(hass).repository, Crop, call.data[ATTR_CROP]).id if ATTR_CROP in call.data else None
    now = dt_util.utcnow()
    response = _module_response(
        hass, entry, "D", "nutrient_recipes", circuit, crop, now, call.data.get(ATTR_STAGE), call.data.get(ATTR_SYSTEM)
    )
    return _with_crop_coverage(hass, entry, response, circuit, now)


def _with_crop_coverage(hass: HomeAssistant, entry: HydroponicsConfigEntry, response: dict, circuit: str | None, now: Any) -> dict:
    """Stage A1: approved or proposal per crop row (``control_approval`` beside each ``proposal``) and for the whole circuit.

    The rule is the core's (``core/approval.py``, the crop and phase rule of the light executor); the panel only shows it.
    """
    module = ALL_MODULES["D"](_module_context(hass, entry))
    for row in (response.get("value") or {}).get("crops") or []:
        proposal = row.get("proposal", row)  # ``nutrient_recipes`` nests the crop proposal, ``propose_nutrient_recipe`` does not
        row["control_approval"] = module.crop_coverage(circuit, proposal.get("crop_id") or "", proposal.get("phase_key")).as_dict()
    response["control_approval"] = module.circuit_coverage(circuit, now).as_dict()
    return response


async def _async_propose_nutrient_recipe(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The registry recipe proposed for a circuit from its crops and phases; a conflict is shown, nothing is stored."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    circuit = _resolve(entry.runtime_data.repository, Circuit, call.data[ATTR_CIRCUIT])
    now = dt_util.utcnow()
    response = _module_response(
        hass, entry, "D", "propose_nutrient_recipe", circuit.id, now, call.data.get(ATTR_STAGE), call.data.get(ATTR_SYSTEM)
    )
    return _with_crop_coverage(hass, entry, response, circuit.id, now)


async def _async_fertilizer_dose(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The dose of the user's fertilizers (stored compositions) that meets a registry recipe best. Read-only."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    if ATTR_CIRCUIT not in call.data and ATTR_RECIPE not in call.data:
        raise _service_error("fertilizer_dose_target")
    circuit = _resolve(entry.runtime_data.repository, Circuit, call.data[ATTR_CIRCUIT]).id if ATTR_CIRCUIT in call.data else None
    now = dt_util.utcnow()
    response = _module_response(
        hass, entry, "D", "fertilizer_dose", circuit, call.data.get(ATTR_RECIPE), now,
        call.data.get(ATTR_STAGE), call.data.get(ATTR_SYSTEM),
    )  # fmt: skip
    # Stage A1: the recipe targets of a circuit are a proposal unless approvals cover its crops; a recipe alone (no circuit) is one.
    response["control_approval"] = ALL_MODULES["D"](_module_context(hass, entry)).circuit_coverage(circuit, now).as_dict()
    return response


async def _async_crop_conditions(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Root zone temperature and VPD of the crops of a circuit against the current readings; not checked where data is missing."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    circuit = _resolve(entry.runtime_data.repository, Circuit, call.data[ATTR_CIRCUIT])
    response = _module_response(hass, entry, "D", "crop_conditions", circuit.id, dt_util.utcnow())
    response["control_approval"] = climate_coverage().as_dict()  # stage A1: root-zone temperature and VPD cannot be approved
    return response


async def _async_nutrient_grouping(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The crops grouped onto the tanks (circuits) against the current assignment; which plantings sit on a strong compromise. Read-only."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    glob = _global(hass).repository
    crops = [_resolve(glob, Crop, reference).id for reference in call.data[ATTR_CROPS]] if ATTR_CROPS in call.data else None
    now = dt_util.utcnow()
    response = _module_response(hass, entry, "D", "nutrient_grouping", now, call.data.get(ATTR_TANKS), crops, None)
    # Stage A1: the compromise of a real circuit is approved or a proposal; the suggested tanks hold no crop yet (a proposal).
    module = ALL_MODULES["D"](_module_context(hass, entry))
    for row in (response.get("value") or {}).get("current") or []:
        row["control_approval"] = module.circuit_coverage(row.get("circuit_id"), now).as_dict()
    response["suggested_approval"] = hypothetical_coverage().as_dict()
    return response


async def _async_set_nutrient_compromise_settings(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set or clear the household's own limits of the nutrient compromise: from where it is strong and from where the plant probably
    does not tolerate it (the developer defaults apply again when cleared). ``clear`` clears the limits not given in the same call."""
    global_data = _global(hass)
    glob = global_data.repository
    names = (ATTR_STRONG_PERCENT, ATTR_NOT_TOLERATED_PERCENT, ATTR_PH_STRONG_UNITS, ATTR_PH_NOT_TOLERATED_UNITS, ATTR_TEMPERATURE_STRONG_KELVIN)
    given = {n: call.data[n] for n in names if n in call.data}
    clear = call.data[ATTR_CLEAR]
    if clear and given:
        raise _service_error("value_set_and_cleared", field=", ".join(sorted(given)))
    record = next((r for r in glob.list(NutrientCompromiseSettings) if isinstance(r, NutrientCompromiseSettings)), None)
    if given or clear:
        values = dict.fromkeys(names) if clear else dict(given)
        if record is None:
            if given:
                glob.add(NutrientCompromiseSettings(name="Nutrient compromise", **given))
        else:
            glob.update(dataclasses.replace(record, **values))
        global_data.async_schedule_save()
    percent, origin = settings_of(glob)
    tolerated, tolerated_origin = tolerance_of(glob)
    ph_strong, ph_strong_origin, ph_bad, ph_bad_origin = ph_settings_of(glob)
    kelvin, kelvin_origin = strong_limit_of(glob)
    return {
        "strong_percent": percent, "origin": origin, "developer_default": STRONG_COMPROMISE_PERCENT,
        "not_tolerated_percent": tolerated, "not_tolerated_origin": tolerated_origin, "not_tolerated_developer_default": NOT_TOLERATED_PERCENT,
        "ph_strong_units": ph_strong, "ph_strong_origin": ph_strong_origin, "ph_strong_developer_default": PH_STRONG_UNITS,
        "ph_not_tolerated_units": ph_bad, "ph_not_tolerated_origin": ph_bad_origin, "ph_not_tolerated_developer_default": PH_NOT_TOLERATED_UNITS,
        "temperature_strong_kelvin": kelvin, "temperature_strong_origin": kelvin_origin, "temperature_strong_developer_default": STRONG_COMPROMISE_KELVIN,
    }  # fmt: skip

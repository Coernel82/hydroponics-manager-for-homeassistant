"""Plantings: plant, confirm the start, move, end and cancel; harvests, phase changes and planned dates; checks and
calendar (B).

A planting with a start in the future stays planned until the user confirms its start (owner decision 2026-10-26,
``confirm_planting_start``, also back-dated); harvests, phase changes, moves and the end need a confirmed start.
"""

import dataclasses
from datetime import datetime
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE
from ...core.crop_values import effective_crop
from ...core.errors import NotFound
from ...core.model.common import EventOrigin
from ...core.model.container import Slot, SlotSide, Spot
from ...core.model.crops import Crop
from ...core.model.lighting import GrowLight
from ...core.model.planting import (
    Harvest,
    HarvestKind,
    HarvestRecording,
    Occupancy,
    Planting,
    PlantingEvent,
    PlantingEventKind,
    PlantingStatus,
    YieldEstimate,
)
from ...core.planting_plan import (
    PLANNED_FIELDS,
    START_KINDS,
    cancel_refused,
    confirm_start,
    derive_planned_dates,
    estimate_total_yield,
    first_start,
    parse_start_kind,
    start_kind,
    yield_registry_version,
)
from ...core.repository import Repository
from ..data import HydroponicsConfigEntry
from .common import (
    _DATETIME,
    _FLOAT,
    _NAME,
    ATTR_AT,
    ATTR_CLEAR,
    ATTR_CROP,
    ATTR_DERIVE,
    ATTR_ENTRY_ID,
    ATTR_FINAL,
    ATTR_HARVEST_WEEK_START,
    ATTR_HORIZON_DAYS,
    ATTR_LEVEL,
    ATTR_PHASE,
    ATTR_PIECE_COUNT,
    ATTR_PLANT_COUNT,
    ATTR_PLANTING_ID,
    ATTR_SIDE,
    ATTR_SLOT_ID,
    ATTR_SLOT_INDEX,
    ATTR_SPOT,
    ATTR_END,
    ATTR_START,
    ATTR_START_EVENT,
    ATTR_TO_SLOT_ID,
    ATTR_VARIETY,
    ATTR_WEIGHT_KG,
    ATTR_YEAR,
    _commit,
    _crop_names,
    _get_active,
    _get_entry,
    _global,
    _greenhouse_id,
    _module_response,
    _planned_row,
    _planting_phases,
    _resolve,
    _resolve_phase,
    _resolve_slot,
    _resolve_variety,
    _service_error,
    _site,
)

#: What the start of a planting in its first slot is: sown there (later transplanted), sown in the final slot (direct
#: sowing, developer decision 16), or a young plant planted out there.
_START_EVENT = vol.In(list(START_KINDS))

PLANT_SCHEMA = vol.Schema(
    {
        # Required since stage D1 (developer decision 15): the start decides the start event and the planned dates.
        vol.Required(ATTR_START_EVENT): _START_EVENT,
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CROP): _NAME,
        vol.Optional(ATTR_SLOT_ID): cv.string,
        vol.Optional(ATTR_SPOT): cv.string,
        vol.Optional(ATTR_LEVEL, default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_SLOT_INDEX, default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_SIDE): vol.In([item.value for item in SlotSide]),
        vol.Optional(ATTR_PLANT_COUNT): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_START): _DATETIME,
        vol.Optional(ATTR_VARIETY): _NAME,
    }
)

MOVE_PLANTING_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_PLANTING_ID): cv.string,
        vol.Required(ATTR_TO_SLOT_ID): cv.string,
        vol.Optional(ATTR_AT): _DATETIME,
    }
)

END_PLANTING_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_PLANTING_ID): cv.string,
        vol.Optional(ATTR_AT): _DATETIME,
    }
)

GROWTH_BLOCKED_SLOTS_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_START): _DATETIME})

FREE_SLOTS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CROP): _NAME,
        vol.Optional(ATTR_VARIETY): _NAME,
        vol.Optional(ATTR_START): _DATETIME,
    }
)

_SLOT_QUERY = {
    vol.Required(ATTR_ENTRY_ID): cv.string,
    vol.Required(ATTR_CROP): _NAME,
    vol.Optional(ATTR_VARIETY): _NAME,
    vol.Optional(ATTR_SLOT_ID): cv.string,
    vol.Optional(ATTR_SPOT): cv.string,
    vol.Optional(ATTR_LEVEL, default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
    vol.Optional(ATTR_SLOT_INDEX, default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
    vol.Optional(ATTR_SIDE): vol.In([item.value for item in SlotSide]),
    vol.Optional(ATTR_START): _DATETIME,
}
CHECK_PLANTING_SCHEMA = vol.Schema(
    {
        **_SLOT_QUERY,
        # With both, the new planting itself is part of the oversupply check (and gets proposals).
        vol.Optional(ATTR_PLANT_COUNT): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_START_EVENT): _START_EVENT,
    }
)

GROWTH_PREVIEW_SCHEMA = vol.Schema(_SLOT_QUERY)

# stage TC: the window of the temperature compromise (without a start: now; without an end: open)
TEMPERATURE_COMPROMISE_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_START): _DATETIME, vol.Optional(ATTR_END): _DATETIME}
)

COLUMN_GROWTH_REPORT_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_SPOT): cv.string, vol.Optional(ATTR_START): _DATETIME}
)

YEAR_CALENDAR_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_YEAR): vol.All(vol.Coerce(int), vol.Range(min=1900, max=2200)),
    }
)

PLAN_BACKWARDS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CROP): _NAME,
        vol.Required(ATTR_HARVEST_WEEK_START): cv.date,
    }
)

RECORD_HARVEST_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_PLANTING_ID): cv.string,
        vol.Optional(ATTR_WEIGHT_KG): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Optional(ATTR_PIECE_COUNT): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_FINAL, default=False): cv.boolean,
        vol.Optional(ATTR_AT): _DATETIME,
    }
)

RECORD_PHASE_CHANGE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_PLANTING_ID): cv.string,
        vol.Required(ATTR_PHASE): vol.All(cv.string, vol.Length(min=1)),
        vol.Optional(ATTR_AT): _DATETIME,
    }
)

CANCEL_PLANTING_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_PLANTING_ID): cv.string})

CONFIRM_PLANTING_START_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_PLANTING_ID): cv.string,
        # When the start happened; omitted: the planned start (the confirmation may come days later).
        vol.Optional(ATTR_AT): _DATETIME,
        # Only for a planting of an older version that does not state its start.
        vol.Optional(ATTR_START_EVENT): _START_EVENT,
    }
)

SET_PLANTING_DATES_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_PLANTING_ID): cv.string,
        **{vol.Optional(name): _DATETIME for name in PLANNED_FIELDS},
        vol.Optional(ATTR_CLEAR, default=[]): vol.All(cv.ensure_list, [vol.In(list(PLANNED_FIELDS))]),
        # True: derive the dates again from the crop data and the start of the planting (given dates win).
        vol.Optional(ATTR_DERIVE, default=False): cv.boolean,
    }
)

ROTATION_PROPOSALS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        # Omitted: the developer default of module B (ROTATION_HORIZON_DAYS).
        vol.Optional(ATTR_HORIZON_DAYS): vol.All(_FLOAT, vol.Range(min=1, max=366)),
    }
)


def _require_started(repo: Repository, planting: Planting) -> None:
    """Refuse a write that needs a started planting while its start is not confirmed (it is still planned)."""
    if planting.status is PlantingStatus.PLANNED:
        start = first_start(repo, planting.id)
        raise _service_error(
            "planting_start_unconfirmed",
            planting=planting.name,
            start=dt_util.as_local(start).date().isoformat() if start is not None else "-",  # the day, not a time stamp
        )


async def _async_plant(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Plant a crop into a slot; the start is a sowing, a direct sowing or a transplanting (``start_event``).

    A start in the future stores the planting as planned: when the start has passed it waits for the user's
    confirmation (``confirm_planting_start``; nothing flips it automatically). A start that has passed is what the user
    states happened: the planting is active and the actual start event is written. The planned dates (sowing,
    transplanting, first harvest, end) are derived from the values of the crop and its variety where they allow
    (else unknown); a direct sowing plans no transplanting.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    glob = _global(hass).repository
    now = dt_util.utcnow()
    crop = _resolve(glob, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    slot = _resolve_slot(repo, call.data)
    start = call.data.get(ATTR_START) or now
    variety = _resolve_variety(hass, crop, call.data.get(ATTR_VARIETY))
    start_event, direct = parse_start_kind(call.data[ATTR_START_EVENT])
    count = call.data.get(ATTR_PLANT_COUNT)
    checked = _module_response(
        hass, entry, "B", "check_planting", crop.id, slot.id, start, None, variety.id if variety else None, None, count, start_event
    )
    notes = _refuse_growth_conflicts(repo, checked)
    effective = effective_crop(glob, crop, variety)
    dates, date_notes = derive_planned_dates(effective, start, start_event, direct_sowing=direct)
    planting = Planting(
        name=crop.name,
        crop_id=crop.id,
        variety=variety.id if variety else None,
        plant_count=count,
        status=PlantingStatus.ACTIVE if start <= now else PlantingStatus.PLANNED,
        start_event=start_event,
        direct_sowing=direct,
        **dates.as_fields(),
    )
    occupancy = Occupancy(slot_id=slot.id, planting_id=planting.id, start=start)
    # Order matters: validate the planting, then the occupancy (overlap check) and only then store the planting.
    planting.validate()
    repo.add_occupancy(occupancy)
    repo.add(planting)
    if start_event is not None and start <= now:  # it has happened: the actual event (a future start is a plan)
        repo.add(PlantingEvent(planting_id=planting.id, kind=start_event, time=start, origin=EventOrigin.ACTUAL))
    _commit(hass, entry)
    return {
        "planting_id": planting.id, "slot_id": slot.id, "warnings": notes, "status": planting.status.value,
        "start_event": start_kind(planting), "planned": _planned_row(planting), "planned_notes": date_notes,
    }  # fmt: skip


async def _async_confirm_planting_start(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Confirm the start of a planned planting, also back-dated (owner decision 2026-10-26).

    ``at`` (default: the planned start) is when the start happened, never in the future: the actual start event is
    written then, the slot is booked from then on and the planting becomes active. The planned dates after the start
    move with it. Example: planned for 1 May, confirmed on 5 May without a date -> started on 1 May.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    planting = _get_active(repo, Planting, call.data[ATTR_PLANTING_ID])
    start_event, direct = (
        parse_start_kind(call.data[ATTR_START_EVENT]) if ATTR_START_EVENT in call.data else (None, None)
    )
    # An earlier start than planned that meets the previous planting of the slot raises the (translated) overlap error.
    done = confirm_start(repo, planting.id, dt_util.utcnow(), call.data.get(ATTR_AT), start_event, direct_sowing=direct)
    _commit(hass, entry)
    updated = repo.get(Planting, planting.id)
    return {
        "planting_id": planting.id, "status": updated.status.value, "start": done.start.isoformat(),  # type: ignore[attr-defined]
        "shift_days": done.shift_days, "shifted": list(done.shifted), "planned": _planned_row(updated),  # type: ignore[arg-type]
    }  # fmt: skip


def _refuse_growth_conflicts(repo: Repository, checked: dict) -> list[str]:
    """Refuse the hard conflicts of ``check_planting`` with a translated error; return the remaining notes.

    Refused: the growth space of the column (``growth_space_*:<id>``), a grow light in the way (``growth_reaches_light``)
    and the roof (``growth_above_ridge``/``growth_above_roof``). Overlaps are left to the occupancy check of the
    repository (it names the slot); a missing height, tank and supply notes only warn (owner decision: tank conflicts warn).
    """
    warnings = list((checked["value"] or {}).get("warnings", []))
    space = [w for w in warnings if w.startswith("growth_space_") and ":" in w]
    if space:
        raise _service_error("growth_space_conflict", detail=", ".join(space))
    lights = [w.split(":", 1)[1] for w in warnings if w.startswith("growth_reaches_light:")]
    if lights:
        names = []
        for light_id in lights:
            try:
                names.append(repo.get(GrowLight, light_id).name or light_id)
            except NotFound:
                names.append(light_id)
        raise _service_error("growth_light_conflict", light=", ".join(names))
    if "growth_above_ridge" in warnings or "growth_above_roof" in warnings:
        raise _service_error("growth_roof_conflict")
    impossible = [w for w in warnings if w.startswith("temperature_impossible:")]
    if impossible:  # stage TC: the sourced limits of the crops in this greenhouse contradict each other
        _, lower_crop, upper_crop, lower, upper = impossible[0].split(":")
        raise _service_error("temperature_conflict", lower_crop=lower_crop, lower=lower, upper_crop=upper_crop, upper=upper)
    return [w for w in warnings if not w.startswith("occupancy_overlap:")]


async def _async_move_planting(hass: HomeAssistant, call: ServiceCall) -> None:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    planting = _get_active(repo, Planting, call.data[ATTR_PLANTING_ID])
    _require_started(repo, planting)  # a planned planting is re-planned by cancelling it; its start is confirmed first
    slot = _get_active(repo, Slot, call.data[ATTR_TO_SLOT_ID])  # the core does not check that the target exists
    at = call.data.get(ATTR_AT) or dt_util.utcnow()
    # with the moved planting named, the core keeps the plant age (from its first occupancy, not from the move)
    checked = _module_response(hass, entry, "B", "check_planting", planting.crop_id, slot.id, at, planting.id, planting.variety)
    _refuse_growth_conflicts(repo, checked)  # same rule as for planting
    now = dt_util.utcnow()
    repo.move_planting(planting.id, slot.id, at)
    if at <= now:  # the actual transplanting event; a move at a future time is a plan (planned transplanting)
        repo.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.TRANSPLANTING, time=at, origin=EventOrigin.ACTUAL))
    else:
        repo.update(dataclasses.replace(repo.get(Planting, planting.id), planned_transplanting=at))
    _commit(hass, entry)


def _open_occupancy(repo: Repository, planting: Planting) -> Occupancy:
    open_occupancies = [
        o for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.planting_id == planting.id and o.end is None
    ]
    if not open_occupancies:
        raise NotFound("no_open_occupancy", planting_id=planting.id)
    return open_occupancies[0]


async def _async_end_planting(hass: HomeAssistant, call: ServiceCall) -> None:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    planting = _get_active(repo, Planting, call.data[ATTR_PLANTING_ID])
    occupancy = _open_occupancy(repo, planting)
    at = call.data.get(ATTR_AT) or dt_util.utcnow()
    if occupancy.start is not None and at <= occupancy.start:  # a planting that has not started is cancelled, not ended
        raise _service_error("planting_not_started", planting=planting.name, start=occupancy.start.isoformat())
    _require_started(repo, planting)  # a planned planting whose start passed is confirmed first (or cancelled)
    now = dt_util.utcnow()
    repo.update(dataclasses.replace(occupancy, end=at))
    # An end at a future time is stored as before (the slot is booked until then) and as the planned end; the actual
    # end event is written only for a time that has passed.
    changes: dict[str, Any] = {"status": PlantingStatus.ENDED}
    if at > now:
        changes["planned_end"] = at
    repo.update(dataclasses.replace(planting, **changes))
    if at <= now:
        repo.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.END, time=at, origin=EventOrigin.ACTUAL))
    _commit(hass, entry)


async def _async_cancel_planting(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Cancel a planting that was entered by mistake or never grew: it does not count anywhere.

    Developer decision 13: allowed for a planned planting and for a started one without harvest and without any actual
    event besides its start event. The planting becomes cancelled and is archived together with its occupancies and
    events (archive, never delete); the slot is free again. A planting with history is ended with ``end_planting``.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    planting = _get_active(repo, Planting, call.data[ATTR_PLANTING_ID])
    occupancies = [o for o in repo.list(Occupancy) if isinstance(o, Occupancy) and o.planting_id == planting.id]
    if cancel_refused(repo, planting):
        raise _service_error("planting_cancel_refused", planting=planting.name)
    for occupancy in occupancies:
        repo.update(dataclasses.replace(occupancy, archived=True))
    for record in (*repo.list(PlantingEvent), *repo.list(YieldEstimate)):  # its plan and estimates count nowhere either
        if isinstance(record, PlantingEvent | YieldEstimate) and record.planting_id == planting.id:
            repo.update(dataclasses.replace(record, archived=True))
    repo.update(dataclasses.replace(planting, status=PlantingStatus.CANCELLED, archived=True))
    _commit(hass, entry)
    return {"planting_id": planting.id, "status": PlantingStatus.CANCELLED.value}


async def _async_check_planting(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    crop = _resolve(_global(hass).repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    slot = _resolve_slot(entry.runtime_data.repository, call.data)
    start = call.data.get(ATTR_START) or dt_util.utcnow()
    variety = _resolve_variety(hass, crop, call.data.get(ATTR_VARIETY))
    start_event = parse_start_kind(call.data.get(ATTR_START_EVENT))[0]
    return _module_response(
        hass, entry, "B", "check_planting", crop.id, slot.id, start, None, variety.id if variety else None, None,
        call.data.get(ATTR_PLANT_COUNT), start_event,
    )  # fmt: skip


async def _async_temperature_compromise(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Temperature conflicts and the proposed compromise temperature of the greenhouse air for the plantings of a window. Read-only:
    nothing is written to a heating zone or a set point."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    return _module_response(hass, entry, "B", "temperature_compromise", call.data.get(ATTR_START) or dt_util.utcnow(), call.data.get(ATTR_END))


async def _async_year_calendar(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    zone = (await _site(hass, entry))[3]
    year = call.data.get(ATTR_YEAR) or dt_util.utcnow().astimezone(zone).year
    return _module_response(hass, entry, "B", "year_calendar", _greenhouse_id(entry), year, zone)


async def _async_plan_backwards(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    crop = _resolve(_global(hass).repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    return _module_response(hass, entry, "B", "plan_backwards", crop.id, call.data[ATTR_HARVEST_WEEK_START])


async def _async_growth_blocked_slots(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    return _module_response(hass, entry, "B", "growth_blocked_slots", call.data.get(ATTR_START) or dt_util.utcnow())


async def _async_free_slots(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    crop = _resolve(_global(hass).repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    start = call.data.get(ATTR_START) or dt_util.utcnow()
    variety = _resolve_variety(hass, crop, call.data.get(ATTR_VARIETY))
    return _module_response(hass, entry, "B", "free_slots", crop.id, start, variety.id if variety else None)


async def _async_growth_preview(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    crop = _resolve(_global(hass).repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    slot = _resolve_slot(entry.runtime_data.repository, call.data)
    start = call.data.get(ATTR_START) or dt_util.utcnow()
    variety = _resolve_variety(hass, crop, call.data.get(ATTR_VARIETY))
    return _module_response(hass, entry, "B", "growth_preview", crop.id, slot.id, start, variety.id if variety else None)


async def _async_column_growth_report(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    spot = _resolve(entry.runtime_data.repository, Spot, call.data[ATTR_SPOT])
    when = call.data.get(ATTR_START) or dt_util.utcnow()
    return _module_response(hass, entry, "B", "column_growth_report", spot.id, when)


async def _async_record_harvest(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    planting = _get_active(repo, Planting, call.data[ATTR_PLANTING_ID])
    _require_started(repo, planting)
    weight = call.data.get(ATTR_WEIGHT_KG)
    pieces = call.data.get(ATTR_PIECE_COUNT)
    estimate: YieldEstimate | None = None
    created = False
    if weight is None and pieces is None:
        # Spec: without an amount the yield estimate from the standard yield applies, once per planting and stored
        # apart from the harvests (a harvest event without an amount; it never counts as a measurement).
        estimate = next(
            (e for e in repo.list(YieldEstimate) if isinstance(e, YieldEstimate) and e.planting_id == planting.id), None
        )
        if estimate is None:
            glob = _global(hass).repository
            effective = effective_crop(glob, _get_active(glob, Crop, planting.crop_id), planting.variety)
            total, reasons = estimate_total_yield(effective, planting)
            if total is None:
                raise _service_error("harvest_amount_required", reason="; ".join(reasons))
            estimate = YieldEstimate(
                name=planting.name, planting_id=planting.id, estimated_total_yield_kg=total,
                registry_version=yield_registry_version(glob, effective),
            )  # fmt: skip
            created = True
    harvest = Harvest(
        planting_id=planting.id,
        time=call.data.get(ATTR_AT) or dt_util.utcnow(),
        kind=HarvestKind.FINAL if call.data[ATTR_FINAL] else HarvestKind.PARTIAL,
        weight_kg=weight,
        piece_count=pieces,
        recording=None if estimate is not None else HarvestRecording.WEIGHED if weight is not None else HarvestRecording.COUNTED,
    )
    repo.add(harvest)
    if created:
        repo.add(estimate)  # type: ignore[arg-type]
    _commit(hass, entry)
    response: dict[str, Any] = {"harvest_id": harvest.id}
    if estimate is not None:
        response.update(
            yield_estimate_id=estimate.id, estimated_total_yield_kg=estimate.estimated_total_yield_kg, estimate_created=created
        )
    return response


async def _async_record_phase_change(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    planting = _get_active(repo, Planting, call.data[ATTR_PLANTING_ID])
    _require_started(repo, planting)
    # The phase is named by its key or its name and stored as its key (developer decision 8), so renaming the phase
    # keeps the reference; an unknown phase is refused.
    phase = _resolve_phase(_planting_phases(_global(hass).repository, planting), call.data[ATTR_PHASE])
    event = repo.add(
        PlantingEvent(
            planting_id=planting.id,
            kind=PlantingEventKind.PHASE_CHANGE,
            time=call.data.get(ATTR_AT) or dt_util.utcnow(),
            phase_id=phase,
        )
    )
    _commit(hass, entry)
    return {"event_id": event.id, "phase": phase}


async def _async_set_planting_dates(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set or clear the planned dates of a planting (sowing, transplanting, first harvest, end); nothing else changes.

    ``derive`` takes the dates again from the crop data and the start of the planting (needs its start event); dates
    given in the call win over derived ones, ``clear`` removes dates. A planned date is a plan: the occupancy of the
    slot and the actual events are not changed (the calendar shows a planned end as "free from (planned)").
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    repo = entry.runtime_data.repository
    planting = _get_active(repo, Planting, call.data[ATTR_PLANTING_ID])
    cleared = set(call.data[ATTR_CLEAR])
    both = sorted(cleared & {name for name in PLANNED_FIELDS if name in call.data})
    if both:
        raise _service_error("planting_dates_set_and_cleared", fields=", ".join(both))
    changes: dict[str, Any] = {}
    notes: list[str] = []
    if call.data[ATTR_DERIVE]:
        start = first_start(repo, planting.id)
        if planting.start_event is None or start is None:
            raise _service_error("planting_dates_not_derived", planting=planting.name)
        glob = _global(hass).repository
        effective = effective_crop(glob, _get_active(glob, Crop, planting.crop_id), planting.variety)
        dates, notes = derive_planned_dates(effective, start, planting.start_event, direct_sowing=planting.direct_sowing)
        changes.update(dates.as_fields())
    changes.update({name: call.data[name] for name in PLANNED_FIELDS if name in call.data})
    changes.update(dict.fromkeys(cleared))
    updated = dataclasses.replace(planting, **changes)
    repo.update(updated)
    _commit(hass, entry)
    return {"planting_id": updated.id, "planned": _planned_row(updated), "planned_notes": notes}


async def _async_rotation_proposals(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    zone = (await _site(hass, entry))[3]
    args: list[Any] = [_greenhouse_id(entry), dt_util.utcnow(), zone]
    if ATTR_HORIZON_DAYS in call.data:
        args.append(call.data[ATTR_HORIZON_DAYS])
    return _module_response(hass, entry, "B", "rotation_proposals", *args)

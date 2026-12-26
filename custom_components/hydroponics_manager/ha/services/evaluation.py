"""Evaluation and overview: yields, ripening, actual self-sufficiency (module I), overview and tasks (module J)."""

import dataclasses

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE
from ...core.interfaces import Interfaces
from ...core.model.crops import Crop, CropGroup
from ...core.modules import ALL_MODULES
from .common import (
    _MONTH,
    _NAME,
    ATTR_CATEGORY,
    ATTR_CROP,
    ATTR_ENTRY_ID,
    ATTR_LIMIT,
    ATTR_MONTH,
    ATTR_VARIETY,
    ATTR_YEAR,
    _crop_names,
    _get_entry,
    _global,
    _greenhouse_id,
    _history_source,
    _module_context,
    _module_response,
    _resolve,
    _result_response,
    _site,
    _variety_id,
)

OVERVIEW_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})

UPCOMING_TASKS_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_LIMIT, default=10): vol.All(int, vol.Range(min=1, max=100))}
)

YIELD_COMPARISON_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CROP): _NAME,
        vol.Optional(ATTR_VARIETY): _NAME,
        vol.Required(ATTR_YEAR): vol.All(vol.Coerce(int), vol.Range(min=1900, max=2200)),
    }
)
RIPENING_CORRECTION_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_CROP): _NAME, vol.Optional(ATTR_VARIETY): _NAME}
)

SELF_SUFFICIENCY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_YEAR): vol.All(vol.Coerce(int), vol.Range(min=1900, max=2200)),
        vol.Optional(ATTR_MONTH): _MONTH,
        # A crop group (developer decision 6: the category of a demand is its crop group).
        vol.Optional(ATTR_CATEGORY): vol.In([group.value for group in CropGroup]),
    }
)


async def _async_yield_comparison(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    crop = _resolve(_global(hass).repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    variety_id = _variety_id(hass, crop, call.data.get(ATTR_VARIETY))
    zone = (await _site(hass, entry))[3]
    return _module_response(hass, entry, "I", "yield_comparison", crop.id, variety_id, call.data[ATTR_YEAR], zone)


async def _async_ripening_correction(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    crop = _resolve(_global(hass).repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    return _module_response(hass, entry, "I", "ripening_correction", crop.id, _variety_id(hass, crop, call.data.get(ATTR_VARIETY)))


async def _async_self_sufficiency(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    return _module_response(
        hass, entry, "I", "self_sufficiency_actual", call.data[ATTR_YEAR], call.data.get(ATTR_MONTH), call.data.get(ATTR_CATEGORY),
        (await _site(hass, entry))[3],
    )


async def _async_overview(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    now = dt_util.utcnow().astimezone((await _site(hass, entry))[3])  # local: the current year and days are local ones
    source = _history_source(hass, entry)
    if not source.available:  # circuit lights stay unknown without flow readings
        return _module_response(hass, entry, "J", "overview", _greenhouse_id(entry), now)
    context = dataclasses.replace(_module_context(hass, entry), interfaces=Interfaces(time_series_source=source))
    module = ALL_MODULES["J"](context)
    result = await source.async_run(module.overview, _greenhouse_id(entry), now)
    return _result_response(result, source)


async def _async_upcoming_tasks(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    # With the time: a planned planting whose start has passed is listed as "confirm the start" (owner decision).
    return _module_response(hass, entry, "J", "upcoming_tasks", _greenhouse_id(entry), call.data[ATTR_LIMIT], dt_util.utcnow())

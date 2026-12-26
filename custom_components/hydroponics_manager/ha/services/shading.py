"""Sun and shading of slots and glazing (module K) and the irradiance forecast (Open-Meteo)."""

from datetime import timedelta
from typing import Any

import aiohttp
import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE
from ...core.interfaces import Interfaces
from ...core.model.container import SlotSide
from ...core.modules import ALL_MODULES, ModuleContext
from ...core.modules.k_geometry_shading import SiteLocation
from ...core.open_meteo import ATTRIBUTION, OpenMeteoIrradiance
from ...core.serde import to_dict
from ...core.sun import NoaaSunPosition
from ..data import HydroponicsConfigEntry
from .common import (
    _DATETIME,
    _FLOAT,
    ATTR_AZIMUTH,
    ATTR_DAY,
    ATTR_ENTRY_ID,
    ATTR_HOURS,
    ATTR_LEVEL,
    ATTR_SIDE,
    ATTR_SLOT_ID,
    ATTR_SLOT_INDEX,
    ATTR_SPOT,
    ATTR_START,
    ATTR_TILT_DEG,
    _get_entry,
    _global,
    _resolve_slot,
    _site,
)

_SLOT_FIELDS = {
    vol.Optional(ATTR_SLOT_ID): cv.string,
    vol.Optional(ATTR_SPOT): cv.string,
    vol.Optional(ATTR_LEVEL, default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
    vol.Optional(ATTR_SLOT_INDEX, default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
    vol.Optional(ATTR_SIDE): vol.In([item.value for item in SlotSide]),
}

SUNLIT_FRACTION_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, **_SLOT_FIELDS, vol.Optional(ATTR_START): _DATETIME})

RELATIVE_DAILY_SUNLIGHT_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, **_SLOT_FIELDS, vol.Optional(ATTR_DAY): cv.date})

GLAZING_SHADING_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_START): _DATETIME})

IRRADIANCE_FORECAST_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_TILT_DEG): vol.All(_FLOAT, vol.Range(min=0, max=90)),
        vol.Required(ATTR_AZIMUTH): vol.All(_FLOAT, vol.Range(min=0, max=360)),
        vol.Optional(ATTR_START): _DATETIME,
        vol.Optional(ATTR_HOURS, default=48): vol.All(vol.Coerce(int), vol.Range(min=1, max=168)),
    }
)


async def _async_irradiance_forecast(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Hourly irradiance on a tilted plane at the greenhouse site or, without one, the Home Assistant location. Read-only.

    The location is read at call time; it is sent to Open-Meteo to get the data and
    is neither stored nor logged by this integration.
    """
    start = call.data.get(ATTR_START) or dt_util.utcnow()
    end = start + timedelta(hours=call.data[ATTR_HOURS])
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE) if call.data.get(ATTR_ENTRY_ID) else None
    latitude, longitude, _elevation, _zone = await _site(hass, entry)
    url = OpenMeteoIrradiance.build_url(latitude, longitude, call.data[ATTR_TILT_DEG], call.data[ATTR_AZIMUTH], start, end)
    document: Any = None
    try:
        async with async_get_clientsession(hass).get(url, timeout=aiohttp.ClientTimeout(total=20)) as response:
            response.raise_for_status()
            document = await response.json()
    except (aiohttp.ClientError, TimeoutError, ValueError):
        document = None  # the adapter turns the missing document into status unknown

    def fetch(_url: str) -> Any:
        if document is None:
            raise ConnectionError
        return document

    result = OpenMeteoIrradiance(fetch).forecast(latitude, longitude, call.data[ATTR_TILT_DEG], call.data[ATTR_AZIMUTH], start, end)
    return {
        "status": result.status.value,
        "value": to_dict(result.value),
        "assumptions": list(result.assumptions),
        "causes": list(result.causes),
        "attribution": ATTRIBUTION,
    }


async def _shading_module(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> Any:
    """Module K with the built-in sun position and the Home Assistant location (read at call time, never stored)."""
    context = ModuleContext(
        repository=entry.runtime_data.repository,
        interfaces=Interfaces(sun_position=NoaaSunPosition()),
        global_repository=_global(hass).repository,
    )
    module = ALL_MODULES["K"](context)
    latitude, longitude, elevation, zone = await _site(hass, entry)
    module.set_location(SiteLocation(latitude=latitude, longitude=longitude, elevation_m=elevation, timezone=zone))
    return module


def _result_dict(result: Any) -> dict:
    return {
        "status": result.status.value,
        "value": to_dict(result.value),
        "assumptions": list(result.assumptions),
        "causes": list(result.causes),
    }


async def _async_sunlit_fraction(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    slot = _resolve_slot(entry.runtime_data.repository, call.data)
    when = call.data.get(ATTR_START) or dt_util.utcnow()
    module = await _shading_module(hass, entry)
    return _result_dict(module.sunlit_fraction(slot.id, when, greenhouse_id=entry.runtime_data.greenhouse_id))


async def _async_relative_daily_sunlight(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    slot = _resolve_slot(entry.runtime_data.repository, call.data)
    day = call.data.get(ATTR_DAY) or dt_util.now().date()
    return _result_dict((await _shading_module(hass, entry)).relative_daily_sunlight(slot.id, day))


async def _async_glazing_shading(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    when = call.data.get(ATTR_START) or dt_util.utcnow()
    return _result_dict((await _shading_module(hass, entry)).glazing_shading(entry.runtime_data.greenhouse_id, when))

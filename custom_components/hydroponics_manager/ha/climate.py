"""Outside data for the climate check of the planting assistant (stages W3-F2 and W3-F3).

- Forecast: the Open-Meteo hourly forecast (temperature and radiation, UTC hours) for the Home Assistant location, kept
  in memory for a short time (never stored; the URL holds the site).
- Climatology: the Open-Meteo historical archive (ERA5) of the last N full years, hourly, ONE request per refresh. Only
  the compact day-of-year x hour statistics (``core/climate_model.HourlyClimatology``) are kept in the store
  ``hydroponics_manager.climate``, with source, period, fetch time and the settings they were built with; the raw hourly
  series, the answer's grid coordinates, elevation and time zone are dropped, and the site is kept as a short digest of
  the coordinates rounded to 0.01 degrees (to tell a moved site), never as coordinates. Statistics built with other
  settings (years, window, percentiles) are stale and fetched again (one request; decision 165).
- Sun: the sun table of the site (``SunTable``) is built in memory from the coordinates at call time; it never goes into
  a response, a store or a log.
- The assigned outdoor temperature sensor's history is not used yet (BACKLOG: a later tier).
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import CONF_ENTRY_TYPE, DOMAIN, ENTRY_TYPE_GREENHOUSE, ENTRY_TYPE_HEAT_SYSTEM
from ..core.climate_check import (
    ARCHIVE_SETTINGS,
    CLIMATE_DEFAULTS,
    ClimateContext,
    ClimateInputs,
    ClimateSettings,
    climate_context,
    location_hash,
)
from ..core.climate_model import HourlyClimatology, HourlyForecast, HourlySeries, SunTable, build_hourly_climatology
from ..core.open_meteo import ARCHIVE_URL, ATTRIBUTION, OpenMeteoArchive, OpenMeteoHourly
from ..core.texts import note

STORE_KEY = f"{DOMAIN}.climate"
STORE_VERSION = 1
_DATA_KEY = f"{DOMAIN}_climate"
#: Developer default: the forecast is kept in memory this long (it changes a few times a day; spares the provider).
FORECAST_CACHE_SECONDS = 1800.0
#: Developer default: after a failed request the same request is not sent again for this long (no retry bursts).
RETRY_PAUSE_SECONDS = 1800.0
_TIMEOUT = aiohttp.ClientTimeout(total=120)
_FORMAT = "hourly_climatology_v1"
#: Developer default: the simulation memo is started afresh above this many entries (bounds the memory).
MEMO_LIMIT = 200_000


class _State:
    """The loaded climate store, the forecast cache, the climatology, the sun table and the simulation memo."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, STORE_KEY)
        self.loaded = False
        self.document: dict[str, Any] | None = None
        self.forecast: dict[str, tuple[float, Any]] = {}
        self.climatology: tuple[Any, HourlyClimatology | None] | None = None
        self.sun: tuple[str, SunTable] | None = None
        self.memo: tuple[Any, dict[Any, Any]] | None = None
        #: One fetch at a time: calls that arrive together (the panel loads several views at once) wait and reuse it.
        self.lock = asyncio.Lock()
        #: The last failed attempt per request kind ("forecast", "archive"), monotonic seconds.
        self.failed: dict[str, float] = {}
        #: The last successful archive fetch (monotonic seconds): a stored document is not fetched again within
        #: ``RETRY_PAUSE_SECONDS`` unless forced (settings saved in a row would otherwise each fetch it).
        self.fetched_ok: float | None = None

    def may_try(self, kind: str) -> bool:
        """False within ``RETRY_PAUSE_SECONDS`` after a failed attempt of this kind."""
        return time.monotonic() - self.failed.get(kind, -RETRY_PAUSE_SECONDS) >= RETRY_PAUSE_SECONDS


def _state(hass: HomeAssistant) -> _State:
    state = hass.data.get(_DATA_KEY)
    if state is None:
        state = hass.data[_DATA_KEY] = _State(hass)
    return state


async def _get_json(hass: HomeAssistant, url: str) -> Any:
    """GET a JSON document, parsed in an executor thread (the archive is a few MB); ``None`` on any failure (nothing
    is logged: the URL holds the site)."""
    try:
        async with async_get_clientsession(hass).get(url, timeout=_TIMEOUT) as response:
            response.raise_for_status()
            raw = await response.read()
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return None
    try:
        return await hass.async_add_executor_job(json.loads, raw)
    except ValueError:
        return None


def _fetcher(document: Any) -> Any:
    def fetch(_url: str) -> Any:
        if document is None:
            raise ConnectionError
        return document

    return fetch


def _site(hass: HomeAssistant) -> tuple[float | None, float | None]:
    lat, lon = hass.config.latitude, hass.config.longitude
    if lat is None or lon is None or (lat == 0 and lon == 0):
        return None, None
    return float(lat), float(lon)


def home_site(hass: HomeAssistant) -> tuple[float, float, float] | None:
    """The Home Assistant location as ``(latitude, longitude, elevation m)`` for ``ModuleContext.site`` (stage Q2); ``None``
    when it is not set (no position, or 0/0). A greenhouse with its own site uses that instead (module E). Never stored."""
    lat, lon = _site(hass)
    if lat is None or lon is None:
        return None
    elevation = hass.config.elevation
    return lat, lon, float(elevation) if elevation is not None else 0.0


def _archive_settings(settings: ClimateSettings) -> dict[str, float]:
    return {name: getattr(settings, name) for name in ARCHIVE_SETTINGS}


def archive_meta(document: dict[str, Any] | None) -> dict[str, Any] | None:
    """Source, period, years, the settings of the statistics and fetch time of the stored archive; never the site."""
    if not document:
        return None
    return {
        "source": document.get("source"),
        "attribution": ATTRIBUTION,
        "period_start": document.get("period_start"),
        "period_end": document.get("period_end"),
        "years": document.get("years"),
        "fetched_at": document.get("fetched_at"),
        "kind": "hourly" if document.get("statistics") else "daily",
        "settings": document.get("settings"),
    }


def _build_statistics(block: dict[str, Any], settings: ClimateSettings) -> HourlyClimatology | None:
    """The statistics of an archive answer (runs in an executor thread: a few seconds for ten years)."""
    series = HourlySeries.from_hourly(block)
    return build_hourly_climatology(series, settings.window_days, settings.cold_percentile, settings.radiation_percentile).value


def _usable(doc: dict[str, Any] | None, digest: str) -> dict[str, Any] | None:
    """The stored document when it is of this site and of the hourly format (W3-F2's daily documents are not)."""
    if not doc or doc.get("location") != digest:
        return None
    return doc if (doc.get("statistics") or {}).get("format") == _FORMAT else None


async def async_archive_document(
    hass: HomeAssistant, settings: ClimateSettings, *, allow_fetch: bool = True, force: bool = False
) -> tuple[dict[str, Any] | None, list[str]]:
    """The stored statistics of the site, fetched (one request) when missing, of another site, of other years or
    settings, older than ``refresh_days`` or ``force``d. A failed refresh keeps a stored document of the same site."""
    state = _state(hass)
    if not state.loaded:
        state.document = await state.store.async_load()
        state.loaded = True
    lat, lon = _site(hass)
    if lat is None or lon is None:
        return None, ["the Home Assistant location is not set"]
    digest = location_hash(lat, lon)
    doc = _usable(state.document, digest)
    today = dt_util.now().date()
    start, end = OpenMeteoArchive.full_years(today, settings.years)
    fresh = False
    causes: list[str] = []
    if doc is not None:
        try:
            age = dt_util.utcnow() - datetime.fromisoformat(doc["fetched_at"])
            same = doc.get("settings") == _archive_settings(settings)
            if not same:
                causes.append(note("climate.stored_statistics_were_built_with"))
            fresh = (
                age < timedelta(days=settings.refresh_days) and same
                and doc.get("period_start") == start.isoformat() and doc.get("period_end") == end.isoformat()
            )  # fmt: skip
        except (KeyError, TypeError, ValueError):
            fresh = False
    if (fresh and not force) or not allow_fetch:
        return doc, ([] if doc is not None else ["no archive of the site is stored yet"]) + ([] if fresh else causes)
    if not force and not state.may_try("archive"):
        pause = "the archive request failed a short time ago and is not sent again yet"
        return doc, [pause] + ([f"the stored archive from {doc.get('fetched_at')} is used"] if doc is not None else [])
    recent = state.fetched_ok is not None and time.monotonic() - state.fetched_ok < RETRY_PAUSE_SECONDS
    if not force and doc is not None and recent:
        return doc, [*causes, "the archive was fetched a short time ago: it is fetched again later or with 'refresh'"]
    document = await _get_json(hass, OpenMeteoHourly.archive_url(lat, lon, start, end))
    result = OpenMeteoHourly(_fetcher(document)).get("archive")
    clim = await hass.async_add_executor_job(_build_statistics, result.value, settings) if result.value is not None else None
    if clim is None:
        state.failed["archive"] = time.monotonic()
        causes = list(result.causes) or ["the archive has too few hourly values"]
        if doc is not None:
            causes.append(note("climate.stored_archive_from_used", get=doc.get('fetched_at')))
        return doc, causes
    new = {
        "location": digest,
        "source": ARCHIVE_URL,
        "model": "ERA5 reanalysis (Open-Meteo historical weather), hourly",
        "years": settings.years,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "fetched_at": dt_util.utcnow().isoformat(),
        "settings": _archive_settings(settings),
        "statistics": clim.to_compact(),
    }
    state.document = new
    state.climatology = None
    state.fetched_ok = time.monotonic()
    await state.store.async_save(new)
    return new, []


async def async_climate_inputs(
    hass: HomeAssistant,
    settings: ClimateSettings = CLIMATE_DEFAULTS,
    origins: dict[str, str] | None = None,
    *,
    allow_fetch: bool = True,
    force: bool = False,
) -> ClimateInputs:
    """The forecast, the climatology and the sun table of the Home Assistant location (see the module docstring).

    Fetches run one at a time (``_State.lock``): calls that arrive together reuse the first one's result.
    """
    state = _state(hass)
    async with state.lock:
        return await _async_inputs_locked(hass, state, settings, origins, allow_fetch=allow_fetch, force=force)


async def _async_forecast(hass: HomeAssistant, state: _State, settings: ClimateSettings, lat: float, lon: float, allow_fetch: bool) -> tuple[HourlyForecast | None, list[str]]:  # noqa: FBT001
    today = dt_util.utcnow().date()
    url = OpenMeteoHourly.forecast_url(lat, lon, today, settings.forecast_days)
    now = time.monotonic()
    for key in [k for k, (stamp, _doc) in state.forecast.items() if now - stamp > FORECAST_CACHE_SECONDS]:
        del state.forecast[key]
    document = state.forecast[url][1] if url in state.forecast else None
    if document is None and allow_fetch and state.may_try("forecast"):
        document = await _get_json(hass, url)
        if document is not None:
            state.forecast[url] = (now, document)
        else:
            state.failed["forecast"] = now
    result = OpenMeteoHourly(_fetcher(document)).get(url)
    if result.value is None:
        return None, ["forecast: " + "; ".join(result.causes)]
    return HourlyForecast.from_series(HourlySeries.from_hourly(result.value)), []


async def _async_inputs_locked(
    hass: HomeAssistant,
    state: _State,
    settings: ClimateSettings,
    origins: dict[str, str] | None,
    *,
    allow_fetch: bool,
    force: bool,
) -> ClimateInputs:
    causes: list[str] = []
    lat, lon = _site(hass)
    forecast = None
    sun = None
    if lat is not None and lon is not None:
        forecast, more = await _async_forecast(hass, state, settings, lat, lon, allow_fetch)
        causes.extend(more)
        digest = location_hash(lat, lon)
        if state.sun is None or state.sun[0] != digest:
            state.sun = (digest, await hass.async_add_executor_job(SunTable.build, lat, lon))
        sun = state.sun[1]
    else:
        causes.append(note("climate.home_assistant_location_not_set"))
    doc, archive_causes = await async_archive_document(hass, settings, allow_fetch=allow_fetch, force=force)
    causes.extend(note("climate.climatology_cause", cause=c) for c in archive_causes)
    climatology = None
    fetched_at = None
    if doc is not None:
        key = (doc.get("fetched_at"), doc.get("location"))
        if state.climatology is not None and state.climatology[0] == key:
            climatology = state.climatology[1]
        else:
            climatology = await hass.async_add_executor_job(HourlyClimatology.from_compact, doc["statistics"])
            state.climatology = (key, climatology)
        try:
            fetched_at = datetime.fromisoformat(doc["fetched_at"])
        except (KeyError, TypeError, ValueError):
            fetched_at = None
    if sun is None and (forecast is not None or climatology is not None):
        causes.append(note("climate.no_sun_position_without_site"))
    return ClimateInputs(forecast, climatology, settings, tuple(causes), fetched_at, dict(origins or {}), sun)


def stored_archive(hass: HomeAssistant) -> dict[str, Any] | None:
    """The meta data of the stored archive (after a first load), for the responses."""
    state = hass.data.get(_DATA_KEY)
    return archive_meta(state.document) if state is not None else None


def _memo(hass: HomeAssistant, inputs: ClimateInputs) -> dict[Any, Any]:
    """The simulation memo of these inputs (kept while the archive, the forecast and the settings stay the same)."""
    state = _state(hass)
    key = (inputs.fetched_at, inputs.forecast, inputs.settings)
    if state.memo is None or state.memo[0] != key or len(state.memo[1]) > MEMO_LIMIT:
        state.memo = (key, {})
    return state.memo[1]


def context_for(hass: HomeAssistant, inputs: ClimateInputs, entries: list[Any]) -> ClimateContext:
    """The climate context of the loaded greenhouse entries among ``entries`` (with the heat systems' stores)."""
    greenhouses = {}
    heat = []
    for entry in entries:
        if entry.state is not ConfigEntryState.LOADED:
            continue
        kind = entry.data.get(CONF_ENTRY_TYPE)
        if kind == ENTRY_TYPE_GREENHOUSE:
            greenhouses[entry.entry_id] = entry.runtime_data.repository
        elif kind == ENTRY_TYPE_HEAT_SYSTEM:
            heat.append(entry.runtime_data.repository)
    return climate_context(inputs, greenhouses, heat, _memo(hass, inputs))

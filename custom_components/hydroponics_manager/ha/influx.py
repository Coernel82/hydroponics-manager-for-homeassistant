"""InfluxDB 2 client of the history source (stage W3-E): read only (optional writing: ``ha/influx_write.py``), rate limited, cached, async over HA's shared session.

The token lives only in the options of the config entry. It is sent in the ``Authorization`` header and never logged,
never put into a result, an error text or the diagnostics (``influxdb_token`` is redacted there). After a refusal
(HTTP 401/403) the client asks nothing more until the options are saved again (the entry reloads with a new client).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from ..const import (
    CONF_INFLUXDB_BUCKET,
    CONF_INFLUXDB_ORG,
    CONF_INFLUXDB_TOKEN,
    CONF_INFLUXDB_URL,
    CONF_INFLUXDB_VERIFY_SSL,
    LOGGER,
)
from ..core.influx import (
    CACHE_SIZE,
    CACHE_TTL_S,
    DOWN_PAUSE_S,
    EXISTENCE_TTL_S,
    RATE_LIMIT_PER_MINUTE,
    REQUEST_TIMEOUT_S,
    Coverage,
    InfluxQueryError,
    RateLimiter,
    TtlCache,
    cache_key,
    coverage_from_rows,
    flux_coverage,
    flux_probe,
    flux_series,
    parse_csv,
    points_from_rows,
)
from ..core.interfaces import SeriesPoint
from ..core.status import Result

_HTTP_UNAUTHORIZED = 401
_HTTP_FORBIDDEN = 403
_HTTP_NOT_FOUND = 404
_HTTP_OK = 200


@dataclass(frozen=True, slots=True)
class InfluxSettings:
    """Connection settings from the entry options. ``repr`` hides the token."""

    url: str
    token: str
    org: str
    bucket: str
    verify_ssl: bool = True

    def __repr__(self) -> str:
        """No token in any text."""
        return f"InfluxSettings(bucket={self.bucket!r}, org={self.org!r}, verify_ssl={self.verify_ssl})"


def settings_from_options(options: Mapping[str, Any]) -> InfluxSettings | None:
    """The InfluxDB settings of an entry, or None when not configured (all four of url, token, org, bucket needed)."""
    values = [str(options.get(key) or "").strip() for key in (CONF_INFLUXDB_URL, CONF_INFLUXDB_TOKEN, CONF_INFLUXDB_ORG, CONF_INFLUXDB_BUCKET)]
    if not all(values):
        return None
    url, token, org, bucket = values
    return InfluxSettings(url.rstrip("/"), token, org, bucket, bool(options.get(CONF_INFLUXDB_VERIFY_SSL, True)))


def client_session(hass: HomeAssistant, verify_ssl: bool) -> aiohttp.ClientSession:
    """Home Assistant's shared session (tests replace this function)."""
    return async_get_clientsession(hass, verify_ssl=verify_ssl)


def _reason_of(status: int, body: str) -> str:
    """A machine-readable reason for an HTTP error answer of InfluxDB."""
    if status in (_HTTP_UNAUTHORIZED, _HTTP_FORBIDDEN):
        return "unauthorized"
    lowered = body.lower()
    if status == _HTTP_NOT_FOUND and "bucket" in lowered:
        return "bucket_not_found"
    if status == _HTTP_NOT_FOUND and "organization" in lowered:
        return "org_not_found"
    return "query_failed"


async def _post_query(session: aiohttp.ClientSession, settings: InfluxSettings, flux: str) -> str:
    """POST one Flux query; the CSV body, or ``InfluxQueryError`` (``unreachable``, ``unauthorized``, ...)."""
    try:
        async with session.post(
            f"{settings.url}/api/v2/query",
            params={"org": settings.org},
            data=flux.encode("utf-8"),
            headers={
                "Authorization": f"Token {settings.token}",
                "Accept": "application/csv",
                "Content-Type": "application/vnd.flux",
            },
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S),
        ) as response:
            body = await response.text()
            if response.status != _HTTP_OK:
                raise InfluxQueryError(_reason_of(response.status, body), f"HTTP {response.status}")
            return body
    except (aiohttp.ClientError, TimeoutError) as error:
        raise InfluxQueryError("unreachable", type(error).__name__) from error


async def async_test_connection(hass: HomeAssistant, settings: InfluxSettings) -> str | None:
    """Connection test of the options flow: ``/health``, then one tiny query. None when fine, else an error key.

    Error keys: ``invalid_url``, ``cannot_connect``, ``invalid_auth`` (401/403: never repeated), ``bucket_not_found``,
    ``org_not_found``, ``query_failed``. Exactly one try, no retry.
    """
    if not settings.url.startswith(("http://", "https://")):
        return "invalid_url"
    session = client_session(hass, settings.verify_ssl)
    try:
        async with session.get(f"{settings.url}/health", timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S)) as response:
            if response.status != _HTTP_OK:
                return "cannot_connect"
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return "cannot_connect"
    try:
        parse_csv(await _post_query(session, settings, flux_probe(settings.bucket)))
    except InfluxQueryError as error:
        return {"unreachable": "cannot_connect", "unauthorized": "invalid_auth"}.get(error.reason, error.reason)
    return None


class InfluxHistory:
    """The InfluxDB history of one greenhouse entry: rate limit, cache and the refusal latch shared by all its readers."""

    def __init__(self, hass: HomeAssistant, settings: InfluxSettings, clock: Callable[[], float] = time.monotonic) -> None:
        """Create the client (no request is made here)."""
        self._hass = hass
        self.settings = settings
        self._clock = clock
        #: After ``unreachable`` (network error or timeout) no request before this clock value (``DOWN_PAUSE_S``), so a
        #: dead InfluxDB costs one timeout per pause and does not hold the recorder's worker threads on every read.
        self._down_until = 0.0
        self.limiter = RateLimiter(RATE_LIMIT_PER_MINUTE, clock)
        self._series: TtlCache[tuple, list[dict[str, str]]] = TtlCache(CACHE_TTL_S, CACHE_SIZE, clock)
        self._coverage: TtlCache[tuple, dict[str, Coverage]] = TtlCache(EXISTENCE_TTL_S, 8, clock)
        #: Set after HTTP 401/403: no further request until the options are saved again.
        self.refused = False
        #: Reason of the last failed request (``unreachable``, ``rate_limited`` ...), None after a success.
        self.last_error: str | None = None
        self.queries = 0

    async def async_query(self, flux: str) -> list[dict[str, str]]:
        """Rows of one query; ``InfluxQueryError`` on refusal, rate limit, network or server error."""
        if self.refused:
            raise InfluxQueryError("unauthorized", "refused before; save the options again")
        if self._clock() < self._down_until:
            raise InfluxQueryError("unreachable", "paused after a failure")
        if not self.limiter.admit():
            raise InfluxQueryError("rate_limited", f"more than {self.limiter.per_minute} queries per minute")
        self.queries += 1
        try:
            rows = parse_csv(await _post_query(client_session(self._hass, self.settings.verify_ssl), self.settings, flux))
        except InfluxQueryError as error:
            self.last_error = error.reason
            if error.reason == "unreachable":
                self._down_until = self._clock() + DOWN_PAUSE_S
            if error.reason == "unauthorized" and not self.refused:
                self.refused = True
                LOGGER.warning("InfluxDB refused the token (HTTP 401/403); it is not asked again until the options are saved")
            raise
        self.last_error = None
        return rows

    async def async_coverage(self, entity_ids: list[str], *, fresh: bool = False) -> dict[str, Coverage]:
        """First and last value time of the entities found in the bucket (cached for ``EXISTENCE_TTL_S``)."""
        key = tuple(sorted(set(entity_ids)))
        if not key:
            return {}
        cached = None if fresh else self._coverage.get(key)
        if cached is not None:
            return cached
        coverage = coverage_from_rows(await self.async_query(flux_coverage(self.settings.bucket, key)), key)
        self._coverage.put(key, coverage)
        return coverage

    async def async_read(
        self,
        entity_id: str,
        start: datetime,
        end: datetime,
        unit: str | None,
        dimension: str,
        known: list[str],
        every: timedelta | None = None,
    ) -> tuple[Result[tuple[SeriesPoint, ...]] | None, str | None]:
        """The series of ``entity_id`` from InfluxDB: ``(result, None)``, or ``(None, reason)`` to fall back.

        ``reason`` is None when the entity is simply not in the bucket (``known``: the assigned entities, checked in one
        cached coverage query), else a short text for the assumptions.
        """
        try:
            if entity_id not in await self.async_coverage(known):
                return None, None
            key = cache_key(entity_id, start, end, every)
            rows = self._series.get(key)
            if rows is None:
                rows = await self.async_query(flux_series(self.settings.bucket, entity_id, start, end, every))
                self._series.put(key, rows)
        except InfluxQueryError as error:
            return None, _REASON_TEXT.get(error.reason, error.reason)
        result = points_from_rows(rows, start, end, unit, dimension)
        if result.value is None:
            return None, "; ".join(result.causes)
        if not result.value:
            return None, "has no values in the window"
        return result, None


#: Fallback reasons as written into the assumptions of a result (English core-style text; the panel shows them raw).
_REASON_TEXT = {
    "unreachable": f"not reachable (not asked again for {DOWN_PAUSE_S:g} s, developer default)",
    "unauthorized": "refused the token (HTTP 401/403); not asked again until the options are saved",
    "rate_limited": f"rate limit reached ({RATE_LIMIT_PER_MINUTE} queries per minute, developer default)",
    "bucket_not_found": "bucket not found",
    "org_not_found": "organization not found",
    "query_failed": "query failed",
}


def influx_from_options(hass: HomeAssistant, options: Mapping[str, Any]) -> InfluxHistory | None:
    """The client of an entry, or None without (complete) InfluxDB options."""
    settings = settings_from_options(options)
    return None if settings is None else InfluxHistory(hass, settings)

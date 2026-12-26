"""Open-Meteo irradiance forecast on a tilted plane (pure; the HTTP call is injected, no Home Assistant imports).

Implements ``IrradianceForecastSource``. Open-Meteo returns ``global_tilted_irradiance`` (W/m2, mean of the preceding hour,
fixed 20 percent albedo, isotropic sky) for a given tilt and azimuth; its azimuth is 0 = south, -90 = east, 90 = west,
while this software uses compass angles (0 = north, clockwise), converted here. The data is CC BY 4.0: show ``ATTRIBUTION``
next to anything derived from it. The network call must not run in the event loop: pass a ``fetch`` that is safe to call
where this source is used (for example a prefetched cache or an executor job).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlencode

from .interfaces import IrradiancePoint
from .status import Result
from .texts import note

__all__ = [
    "API_URL",
    "ARCHIVE_URL",
    "ATTRIBUTION",
    "HOURLY_CLIMATE",
    "OpenMeteoArchive",
    "OpenMeteoHourly",
    "OpenMeteoIrradiance",
    "OpenMeteoTemperature",
]

API_URL = "https://api.open-meteo.com/v1/forecast"
#: Historical weather (ERA5 reanalysis and successors), daily aggregates since 1940 (stage W3-F2).
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
ATTRIBUTION = "Weather data by Open-Meteo.com"
_VARIABLE = "global_tilted_irradiance"


class OpenMeteoIrradiance:
    """Irradiance forecast source backed by Open-Meteo; ``fetch(url)`` returns the parsed JSON or raises."""

    def __init__(self, fetch: Callable[[str], Any]) -> None:
        """Keep the injected ``fetch``."""
        self._fetch = fetch

    @staticmethod
    def build_url(latitude: float, longitude: float, tilt: float, azimuth: float, start: datetime, end: datetime) -> str:
        """Return the request URL; ``azimuth`` is a compass angle and is converted to the Open-Meteo convention."""
        query = {
            "latitude": f"{latitude:.4f}",
            "longitude": f"{longitude:.4f}",
            "hourly": _VARIABLE,
            "tilt": f"{tilt:g}",
            "azimuth": f"{azimuth % 360 - 180:g}",
            "start_date": start.astimezone(UTC).date().isoformat(),
            "end_date": end.astimezone(UTC).date().isoformat(),
            "timezone": "GMT",
        }
        return f"{API_URL}?{urlencode(query)}"

    def forecast(
        self, latitude: float, longitude: float, tilt: float, azimuth: float, start: datetime, end: datetime
    ) -> Result[tuple[IrradiancePoint, ...]]:
        """Return the hourly irradiance points with ``start < time <= end``, estimated, or ``unknown`` with the cause."""
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):  # noqa: PLR2004
            return Result.unknown(note("misc.latitude_or_longitude_outside_valid"))
        if not 0 <= tilt <= 90:  # noqa: PLR2004
            return Result.unknown(note("misc.tilt_must_within_0_90"))
        if start.tzinfo is None or end.tzinfo is None or end <= start:
            return Result.unknown(note("misc.start_end_must_timezone_aware"))
        url = self.build_url(latitude, longitude, tilt, azimuth, start, end)
        try:
            document = self._fetch(url)
            hourly = document["hourly"]
            times, values = hourly["time"], hourly[_VARIABLE]
        except Exception as err:  # noqa: BLE001 - any failure of the call or the shape means no forecast
            return Result.unknown(note("misc.open_meteo_request_failed", name=type(err).__name__))
        points = []
        for stamp, value in zip(times, values, strict=False):
            if value is None:  # a gap stays a gap, it is never filled with 0
                continue
            moment = datetime.fromisoformat(stamp).replace(tzinfo=UTC)
            if start < moment <= end:
                points.append(IrradiancePoint(moment, float(value)))
        assumptions = [
            note("misc.open_meteo_transposes_with_fixed"),
            note("misc.values_mean_preceding_hour"),
            note("misc.data_source_cc_by_4", attribution=ATTRIBUTION),
        ]
        return Result.estimated(tuple(points), assumptions)


class OpenMeteoTemperature:
    """Daily minimum outdoor temperature forecast (``temperature_2m_min``, degC) from Open-Meteo.

    ``fetch(url)`` returns the parsed JSON or raises, as for ``OpenMeteoIrradiance``. Days are dates in the requested
    ``timezone`` (default ``auto`` = the local time of the coordinates). Attribution: ``ATTRIBUTION`` (CC BY 4.0).
    """

    _DAILY = "temperature_2m_min"

    def __init__(self, fetch: Callable[[str], Any]) -> None:
        """Keep the injected ``fetch``."""
        self._fetch = fetch

    @classmethod
    def build_url(cls, latitude: float, longitude: float, start: date, days: int, timezone: str = "auto") -> str:
        """Return the request URL for ``days`` daily values starting at ``start``."""
        query = {
            "latitude": f"{latitude:.4f}",
            "longitude": f"{longitude:.4f}",
            "daily": cls._DAILY,
            "start_date": start.isoformat(),
            "end_date": date.fromordinal(start.toordinal() + days - 1).isoformat(),
            "timezone": timezone,
        }
        return f"{API_URL}?{urlencode(query)}"

    def daily_minimum(
        self, latitude: float, longitude: float, start: date, days: int = 7, timezone: str = "auto"
    ) -> Result[tuple[tuple[date, float], ...]]:
        """Return ``(date, degC)`` pairs of the daily forecast minimum, estimated, or ``unknown`` with the cause.

        A day without a value is left out (a gap is never filled).
        """
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):  # noqa: PLR2004
            return Result.unknown(note("misc.latitude_or_longitude_outside_valid"))
        if not 1 <= days <= 16:  # noqa: PLR2004 - the forecast API covers at most 16 days
            return Result.unknown(note("misc.days_must_within_1_16"))
        url = self.build_url(latitude, longitude, start, days, timezone)
        try:
            daily = self._fetch(url)["daily"]
            times, values = daily["time"], daily[self._DAILY]
        except Exception as err:  # noqa: BLE001 - any failure of the call or the shape means no forecast
            return Result.unknown(note("misc.open_meteo_request_failed", name=type(err).__name__))
        points = tuple(
            (date.fromisoformat(stamp), float(value)) for stamp, value in zip(times, values, strict=False) if value is not None
        )
        if not points:
            return Result.unknown(note("misc.open_meteo_returned_no_daily"))
        assumptions = [
            note("misc.daily_minimum_2_m_air"),
            note("misc.data_source_cc_by_4", attribution=ATTRIBUTION),
        ]
        return Result.estimated(points, assumptions)

    _DAILY_MIN_MEAN = "temperature_2m_min,temperature_2m_mean"

    @classmethod
    def build_min_mean_url(cls, latitude: float, longitude: float, start: date, days: int, timezone: str = "auto") -> str:
        """The request URL for ``days`` daily minima and means from ``start`` (stage W3-F2, the climate check)."""
        query = {
            "latitude": f"{latitude:.4f}",
            "longitude": f"{longitude:.4f}",
            "daily": cls._DAILY_MIN_MEAN,
            "start_date": start.isoformat(),
            "end_date": date.fromordinal(start.toordinal() + days - 1).isoformat(),
            "timezone": timezone,
        }
        return f"{API_URL}?{urlencode(query)}"

    def daily_min_mean(
        self, latitude: float, longitude: float, start: date, days: int = 16, timezone: str = "auto"
    ) -> Result[tuple[tuple[date, float | None, float | None], ...]]:
        """``(date, minimum, mean)`` of the daily forecast (degC; ``None`` = no value), estimated, or ``unknown``."""
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):  # noqa: PLR2004
            return Result.unknown(note("misc.latitude_or_longitude_outside_valid"))
        if not 1 <= days <= 16:  # noqa: PLR2004 - the forecast API covers at most 16 days
            return Result.unknown(note("misc.days_must_within_1_16"))
        url = self.build_min_mean_url(latitude, longitude, start, days, timezone)
        try:
            daily = self._fetch(url)["daily"]
            rows = tuple(
                (date.fromisoformat(stamp), None if low is None else float(low), None if mean is None else float(mean))
                for stamp, low, mean in zip(daily["time"], daily["temperature_2m_min"], daily["temperature_2m_mean"], strict=False)
            )
        except Exception as err:  # noqa: BLE001 - any failure of the call or the shape means no forecast
            return Result.unknown(note("misc.open_meteo_request_failed", name=type(err).__name__))
        rows = tuple(r for r in rows if r[1] is not None or r[2] is not None)
        if not rows:
            return Result.unknown(note("misc.open_meteo_returned_no_daily_2"))
        return Result.estimated(rows, [
            note("misc.daily_minimum_mean_2_m"),
            note("misc.data_source_cc_by_4", attribution=ATTRIBUTION),
        ])  # fmt: skip


class OpenMeteoArchive:
    """Daily minimum and mean air temperature of past years from the Open-Meteo historical archive (stage W3-F2).

    One request covers the whole period. Only the ``daily`` block is kept: the answer's grid coordinates, elevation and
    time zone are dropped (the site is never stored by this software). ``fetch(url)`` as for ``OpenMeteoIrradiance``.
    """

    _DAILY = "temperature_2m_min,temperature_2m_mean"

    def __init__(self, fetch: Callable[[str], Any]) -> None:
        """Keep the injected ``fetch``."""
        self._fetch = fetch

    @staticmethod
    def full_years(today: date, years: int) -> tuple[date, date]:
        """The last ``years`` full calendar years before the year of ``today``: (1 January, 31 December)."""
        return date(today.year - years, 1, 1), date(today.year - 1, 12, 31)

    @classmethod
    def build_url(cls, latitude: float, longitude: float, start: date, end: date, timezone: str = "auto") -> str:
        """The request URL for the daily values from ``start`` to ``end`` (both included)."""
        query = {
            "latitude": f"{latitude:.4f}",
            "longitude": f"{longitude:.4f}",
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "daily": cls._DAILY,
            "timezone": timezone,
        }
        return f"{ARCHIVE_URL}?{urlencode(query)}"

    def daily(self, latitude: float, longitude: float, start: date, end: date, timezone: str = "auto") -> Result[dict[str, list[Any]]]:
        """The ``daily`` block (``time``, ``temperature_2m_min``, ``temperature_2m_mean``), estimated, or ``unknown``."""
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):  # noqa: PLR2004
            return Result.unknown(note("misc.latitude_or_longitude_outside_valid"))
        if end < start:
            return Result.unknown(note("misc.archive_period_ends_before_starts"))
        try:
            block = self._fetch(self.build_url(latitude, longitude, start, end, timezone))["daily"]
            daily = {key: list(block[key]) for key in ("time", "temperature_2m_min", "temperature_2m_mean")}
        except Exception as err:  # noqa: BLE001 - any failure of the call or the shape means no archive
            return Result.unknown(note("misc.open_meteo_archive_request_failed", name=type(err).__name__))
        if not daily["time"] or not any(v is not None for v in daily["temperature_2m_min"]):
            return Result.unknown(note("misc.open_meteo_archive_returned_no"))
        return Result.estimated(daily, [
            note("misc.daily_minimum_mean_2_m_2"),
            note("misc.data_source_cc_by_4", attribution=ATTRIBUTION),
        ])  # fmt: skip


#: Stage W3-F3: the hourly variables of the climate check (temperature at the hour; radiation as the mean of the
#: preceding hour): 2 m air temperature, direct normal irradiance, diffuse horizontal and global horizontal radiation.
HOURLY_CLIMATE = "temperature_2m,direct_normal_irradiance,diffuse_radiation,shortwave_radiation"
_HOURLY_KEYS = ("time", "temperature_2m", "direct_normal_irradiance", "diffuse_radiation", "shortwave_radiation")


def _hourly_block(document: Any) -> dict[str, list[Any]]:
    block = document["hourly"]
    return {key: list(block[key]) for key in _HOURLY_KEYS}


class OpenMeteoHourly:
    """Hourly temperature and radiation of the forecast or the archive (stage W3-F3), UTC hours (``timezone=GMT``).

    Only the ``hourly`` block is kept: the answer's grid coordinates, elevation and time zone are dropped. ``fetch(url)``
    as for ``OpenMeteoIrradiance``. Attribution: ``ATTRIBUTION`` (CC BY 4.0).
    """

    def __init__(self, fetch: Callable[[str], Any]) -> None:
        """Keep the injected ``fetch``."""
        self._fetch = fetch

    @staticmethod
    def forecast_url(latitude: float, longitude: float, start: date, days: int) -> str:
        """The forecast request for ``days`` whole UTC days from ``start``."""
        query = {
            "latitude": f"{latitude:.4f}", "longitude": f"{longitude:.4f}", "hourly": HOURLY_CLIMATE,
            "start_date": start.isoformat(), "end_date": date.fromordinal(start.toordinal() + days - 1).isoformat(),
            "timezone": "GMT",
        }  # fmt: skip
        return f"{API_URL}?{urlencode(query)}"

    @staticmethod
    def archive_url(latitude: float, longitude: float, start: date, end: date) -> str:
        """The archive request for the hours of ``start`` to ``end`` (both days included)."""
        query = {
            "latitude": f"{latitude:.4f}", "longitude": f"{longitude:.4f}", "start_date": start.isoformat(),
            "end_date": end.isoformat(), "hourly": HOURLY_CLIMATE, "timezone": "GMT",
        }  # fmt: skip
        return f"{ARCHIVE_URL}?{urlencode(query)}"

    def get(self, url: str) -> Result[dict[str, list[Any]]]:
        """The ``hourly`` block of the answer to ``url`` (``time`` and the four variables), estimated, or ``unknown``."""
        try:
            block = _hourly_block(self._fetch(url))
        except Exception as err:  # noqa: BLE001 - any failure of the call or the shape means no data
            return Result.unknown(note("misc.open_meteo_request_failed", name=type(err).__name__))
        if not block["time"] or not any(v is not None for v in block["temperature_2m"]):
            return Result.unknown(note("misc.open_meteo_returned_no_hourly"))
        return Result.estimated(block, [
            note("misc.hourly_2_m_air_temperature"),
            note("misc.data_source_cc_by_4", attribution=ATTRIBUTION),
        ])  # fmt: skip

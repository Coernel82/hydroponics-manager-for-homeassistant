"""Reading outside price data (stage FIN): Open Food Facts price reports and electricity price forecasts. Pure.

Open Food Facts Prices (``https://prices.openfoodfacts.org/api/v1/prices``, data licence ODbL, attribution required) is only
ever a suggestion the user must confirm (owner decision 2026-11-05). ``summarize_off`` reads one answer page
(``{items, page, pages, size, total}``; an item has ``price``, ``price_per`` (``KILOGRAM`` or ``UNIT``), ``currency``,
``date``, ``labels_tags`` (``en:organic``), ``price_is_discounted`` and ``location.osm_address_country_code``) and gives the
median of the matching reports: Germany when it has enough reports (developer default ``OFF_MIN_REPORTS``), else every
country (said so); organic reports when the quality is organic and there are enough, else all qualities (said so). Too few
reports are reported as such, never stretched into a price.

``parse_price_forecast`` reads the price forecast that a price sensor carries in its attributes, in the common shapes:
EMHASS (``<name>_forecasts``: ``[{"date": ..., "<name>": value}]``), Nord Pool (``raw_today``/``raw_tomorrow``:
``[{"start", "end", "value"}]``, or ``today``/``tomorrow``: a list of values from local midnight, 24 = hourly, 96 = 15 min)
and generic lists of ``{start|startsAt|time|datetime|date|from, price|value|total}``. Values are in the unit of the sensor.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .finance_defaults import OFF_MIN_REPORTS

__all__ = ["OffSummary", "ForecastPoint", "parse_price_forecast", "summarize_off"]

OFF_ATTRIBUTION = "Open Food Facts Prices, prices.openfoodfacts.org, Open Database License (ODbL)"
_PER = {"kg": "KILOGRAM", "piece": "UNIT"}


@dataclass(frozen=True, slots=True)
class OffSummary:
    """A suggestion from Open Food Facts reports: the median and what it is based on. ``median`` None = too few reports."""

    category_tag: str
    unit: str  # kg or piece
    median: float | None
    count: int  # reports the median is taken from
    total_reports: int  # reports in the answer (all countries, units and qualities)
    country: str | None  # "DE" or None (every country)
    organic_only: bool
    newest: str | None  # ISO date
    oldest: str | None
    age_days: int | None  # of the newest report
    enough: bool
    attribution: str = OFF_ATTRIBUTION


def _country(item: dict[str, Any]) -> str | None:
    location = item.get("location") or {}
    code = location.get("osm_address_country_code") if isinstance(location, dict) else None
    return str(code).upper() if code else None


def summarize_off(answer: dict[str, Any], category_tag: str, unit: str, organic: bool, today: date, min_reports: int = OFF_MIN_REPORTS) -> OffSummary:  # noqa: FBT001
    """The suggestion from one Open Food Facts answer page (see the module docstring)."""
    per = _PER.get(unit)
    items = [i for i in answer.get("items") or [] if isinstance(i, dict)]
    usable = [
        i for i in items
        if per is not None and i.get("price_per") == per and i.get("currency") == "EUR" and isinstance(i.get("price"), int | float)
        and i.get("price") > 0 and not i.get("price_is_discounted") and i.get("duplicate_of") is None
    ]  # fmt: skip
    german = [i for i in usable if _country(i) == "DE"]
    pool, country = (german, "DE") if len(german) >= min_reports else (usable, None)
    organic_only = False
    if organic:
        bio = [i for i in pool if "en:organic" in (i.get("labels_tags") or [])]
        if len(bio) >= min_reports:
            pool, organic_only = bio, True
    dates = sorted(str(i.get("date")) for i in pool if i.get("date"))
    newest = dates[-1] if dates else None
    age = None
    if newest:
        try:
            age = (today - date.fromisoformat(newest[:10])).days
        except ValueError:
            age = None
    enough = len(pool) >= min_reports
    median = statistics.median(float(i["price"]) for i in pool) if enough else None
    return OffSummary(category_tag, unit, median, len(pool), len(items), country, organic_only, newest, dates[0] if dates else None, age, enough)


# ---- electricity price forecast --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ForecastPoint:
    """A forecast price in force from ``time`` (in the unit of the sensor)."""

    time: datetime
    value: float


_TIME_KEYS = ("start", "startsAt", "starts_at", "start_time", "time", "datetime", "date", "from", "period_start")
_VALUE_KEYS = ("price", "value", "total", "price_per_kwh")


def _time(raw: Any, tz: tzinfo) -> datetime | None:
    if isinstance(raw, datetime):
        moment = raw
    elif isinstance(raw, str):
        try:
            moment = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=tz)


def _float(raw: Any) -> float | None:
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value == value and abs(value) != float("inf") else None  # noqa: PLR0124


def _from_dicts(items: list[Any], tz: tzinfo, own: str | None = None) -> list[ForecastPoint]:
    points = []
    for item in items:
        if not isinstance(item, dict):
            continue
        when = next((t for k in _TIME_KEYS if k in item and (t := _time(item[k], tz)) is not None), None)
        keys = ([own] if own else []) + list(_VALUE_KEYS)
        value = next((v for k in keys if k in item and (v := _float(item[k])) is not None), None)
        if value is None:  # EMHASS: the value key is the sensor's name; take the one numeric field that is not a time
            numeric = [v for k, v in item.items() if k not in _TIME_KEYS and k != "end" and _float(v) is not None]
            value = _float(numeric[0]) if len(numeric) == 1 else None
        if when is not None and value is not None:
            points.append(ForecastPoint(when, value))
    return points


def _from_day_list(values: list[Any], day: date, tz: tzinfo) -> list[ForecastPoint]:
    count = len(values)
    if count not in (23, 24, 25, 92, 96, 100) or not all(_float(v) is not None for v in values):
        return []
    step = timedelta(minutes=15) if count >= 92 else timedelta(hours=1)  # noqa: PLR2004
    start = datetime(day.year, day.month, day.day, tzinfo=tz)
    return [ForecastPoint(start + step * i, float(v)) for i, v in enumerate(values)]


def parse_price_forecast(attributes: dict[str, Any], tz: tzinfo, today: date) -> tuple[list[ForecastPoint], str | None]:
    """Forecast points (sorted, one per start time) from the attributes of a price sensor and the attribute they came from.

    ``([], None)`` when no known shape is found. ``today`` is the local day the ``today``/``tomorrow`` lists start at.
    """
    found: list[ForecastPoint] = []
    source: str | None = None
    for key, value in attributes.items():
        if not isinstance(value, list) or not value:
            continue
        name = str(key)
        if name.endswith("_forecasts") or name in ("forecast", "forecasts", "prices", "raw_today", "raw_tomorrow", "data"):
            own = name.removesuffix("_forecasts") if name.endswith("_forecasts") else None
            points = _from_dicts(value, tz, own)
            if points:
                found.extend(points)
                source = source or name
    if not found:
        for key, day in (("today", today), ("tomorrow", today + timedelta(days=1))):
            value = attributes.get(key)
            if isinstance(value, list) and value:
                points = _from_day_list(value, day, tz)
                if points:
                    found.extend(points)
                    source = source or key
    unique = {p.time: p for p in found}
    return sorted(unique.values(), key=lambda p: p.time), source

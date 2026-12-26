"""Financial planning (stage FIN): reference prices, expenses, investments, harvest uses, settings, the overview, the
consumer price index (GENESIS-Online) and the Open Food Facts suggestion.

Reference prices and the index cache are global (the household's prices); expenses, investments, harvest uses and the
settings belong to a greenhouse entry. Every call names a greenhouse entry (``entry_id``), so a call in the demo world reads
and writes the demo world (``ha/world.py``). Network: ``fetch_price_index`` sends one request to GENESIS with the user's
token from the options of the entry (refused in the demo: the demo never stores); ``price_suggestion`` sends one request to
Open Food Facts and only answers (nothing is stored; the user confirms a suggestion with ``add_reference_price``).
"""

from __future__ import annotations

import dataclasses
import hashlib
from datetime import date, datetime
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import CONF_GENESIS_TABLE, CONF_GENESIS_TOKEN, ENTRY_TYPE_GREENHOUSE
from ...core.errors import DomainError, UnitError
from ...core.finance import carried_price, finance_overview, settings_of
from ...core.finance_defaults import FORECAST_MEAN_DAYS, OFF_MIN_REPORTS, PRICE_RECHECK_MONTHS
from ...core.model.circuit import Fertilizer, SensorAssignment
from ...core.model.crops import Crop
from ...core.model.finance import (
    Expense,
    ExpenseCategory,
    FinanceSettings,
    HarvestUse,
    HarvestUseKind,
    Investment,
    PriceIndexValue,
    PriceOrigin,
    PriceQuality,
    PriceUnit,
    ReferencePrice,
)
from ...core.model.planting import SeedLot
from ...core.price_index import attribution, index_mapping, mapping_for, months_between, off_category, parse_genesis_table, table_candidate
from ...core.price_sources import OFF_ATTRIBUTION, parse_price_forecast, summarize_off
from ...core.serde import to_dict
from ...core.texts import note
from ...core.units import convert
from ..price_fetch import FetchError, GenesisState, async_fetch_genesis, async_fetch_off
from ..world import current as _current_world
from .common import (
    _FLOAT,
    _MONTH,
    _NAME,
    ATTR_CLEAR,
    ATTR_CROP,
    ATTR_ENTRY_ID,
    ATTR_KIND,
    ATTR_MONTH,
    ATTR_NAME,
    ATTR_NOTE,
    ATTR_UNIT,
    ATTR_VARIETY,
    ATTR_YEAR,
    _commit,
    _price_sensor,
    history_source_for_finance,
    _crop_names,
    _get_entry,
    _global,
    _module_context,
    _resolve,
    _service_error,
    _site,
    _variety_id,
)

ATTR_PRICE = "price"
ATTR_GRAMS_PER_BUNCH = "grams_per_bunch"
ATTR_OBSERVED_ON = "observed_on"
ATTR_QUALITY = "quality"
ATTR_SHOP = "shop"
ATTR_ORIGIN = "origin"
ATTR_ORIGIN_NOTE = "origin_note"
ATTR_EXPENSE_ID = "expense_id"
ATTR_CATEGORY = "category"
ATTR_SPENT_ON = "spent_on"
ATTR_AMOUNT_EUR = "amount"
ATTR_LINKED = "linked"
ATTR_QUANTITY = "quantity"
ATTR_QUANTITY_UNIT = "quantity_unit"
ATTR_INVESTMENT_ID = "investment_id"
ATTR_PURCHASED_ON = "purchased_on"
ATTR_USEFUL_LIFE = "useful_life_years"
ATTR_USED_ON = "used_on"
ATTR_WEIGHT_KG = "weight_kg"
ATTR_PIECE_COUNT = "piece_count"
ATTR_REVENUE = "revenue"
ATTR_WATER_PRICE = "water_price_per_m3"
ATTR_RECHECK_MONTHS = "price_recheck_months"
ATTR_FORECAST_DAYS = "forecast_mean_days"
ATTR_CATEGORY_TAG = "category_tag"

_EURO = vol.All(_FLOAT, vol.Range(min=0))
_POSITIVE_EURO = vol.All(_FLOAT, vol.Range(min=0, min_included=False))
_POSITIVE_INT = vol.All(vol.Coerce(int), vol.Range(min=1, max=600))

FINANCE_OVERVIEW_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_YEAR): vol.All(vol.Coerce(int), vol.Range(min=1900, max=2200)),
        vol.Optional(ATTR_MONTH): _MONTH,
    }
)
LIST_FINANCE_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})
ADD_REFERENCE_PRICE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CROP): _NAME,
        vol.Optional(ATTR_VARIETY): _NAME,
        vol.Required(ATTR_PRICE): _POSITIVE_EURO,
        vol.Required(ATTR_UNIT): vol.In([u.value for u in PriceUnit]),
        vol.Optional(ATTR_GRAMS_PER_BUNCH): _POSITIVE_EURO,
        vol.Required(ATTR_OBSERVED_ON): cv.date,
        vol.Optional(ATTR_QUALITY): vol.In([q.value for q in PriceQuality]),
        vol.Optional(ATTR_SHOP): cv.string,
        vol.Optional(ATTR_ORIGIN): vol.In([o.value for o in PriceOrigin]),
        vol.Optional(ATTR_ORIGIN_NOTE): cv.string,
        vol.Optional(ATTR_NOTE): cv.string,
    }
)
RECORD_EXPENSE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_EXPENSE_ID): cv.string,
        vol.Optional(ATTR_CATEGORY): vol.In([c.value for c in ExpenseCategory]),
        vol.Optional(ATTR_SPENT_ON): cv.date,
        vol.Optional(ATTR_AMOUNT_EUR): _EURO,
        vol.Optional(ATTR_LINKED): _NAME,
        vol.Optional(ATTR_QUANTITY): _POSITIVE_EURO,
        vol.Optional(ATTR_QUANTITY_UNIT): cv.string,
        vol.Optional(ATTR_NAME): cv.string,
        vol.Optional(ATTR_NOTE): cv.string,
    }
)
RECORD_INVESTMENT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_INVESTMENT_ID): cv.string,
        vol.Optional(ATTR_NAME): _NAME,
        vol.Optional(ATTR_PRICE): _EURO,
        vol.Optional(ATTR_PURCHASED_ON): cv.date,
        vol.Optional(ATTR_USEFUL_LIFE): vol.All(_FLOAT, vol.Range(min=0, min_included=False, max=200)),
        vol.Optional(ATTR_LINKED): cv.string,
        vol.Optional(ATTR_NOTE): cv.string,
        vol.Optional(ATTR_CLEAR, default=[]): vol.All(cv.ensure_list, [vol.In([ATTR_USEFUL_LIFE, ATTR_LINKED])]),
    }
)
RECORD_HARVEST_USE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CROP): _NAME,
        vol.Optional(ATTR_VARIETY): _NAME,
        vol.Required(ATTR_KIND): vol.In([k.value for k in HarvestUseKind]),
        vol.Required(ATTR_USED_ON): cv.date,
        vol.Optional(ATTR_WEIGHT_KG): _POSITIVE_EURO,
        vol.Optional(ATTR_PIECE_COUNT): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Optional(ATTR_REVENUE): _EURO,
        vol.Optional(ATTR_NOTE): cv.string,
    }
)
SET_FINANCE_SETTINGS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_WATER_PRICE): _EURO,
        vol.Optional(ATTR_RECHECK_MONTHS): _POSITIVE_INT,
        vol.Optional(ATTR_FORECAST_DAYS): vol.All(vol.Coerce(int), vol.Range(min=1, max=90)),
        vol.Optional(ATTR_CLEAR, default=[]): vol.All(cv.ensure_list, [vol.In([ATTR_WATER_PRICE, ATTR_RECHECK_MONTHS, ATTR_FORECAST_DAYS])]),
    }
)
PRICE_SUGGESTION_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CROP): _NAME,
        vol.Optional(ATTR_UNIT, default="kg"): vol.In(["kg", "piece"]),
        vol.Optional(ATTR_QUALITY, default=PriceQuality.ORGANIC.value): vol.In([q.value for q in PriceQuality]),
        vol.Optional(ATTR_CATEGORY_TAG): vol.All(cv.string, vol.Match(r"^[a-z]{2}:[a-z0-9-]+$")),
    }
)
FETCH_PRICE_INDEX_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})

#: Per entry, token and table: whether GENESIS refused (a new token or table starts afresh, as saving the options does).
_GENESIS: dict[str, GenesisState] = {}


# ---- helpers -----------------------------------------------------------------------------------------------------------


def _entry(hass: HomeAssistant, call: ServiceCall) -> Any:
    return _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)


def _crop(hass: HomeAssistant, reference: str) -> Crop:
    return _resolve(_global(hass).repository, Crop, reference, id_prefixes=("crop:",), names=_crop_names)


def _forecast(hass: HomeAssistant, repo: Any, zone: Any) -> tuple[list[tuple[datetime, float]], str | None]:
    """The price forecast of the price sensor's attributes in EUR/kWh, and the attribute it came from."""
    source, extra = _price_sensor(hass, repo)
    if source.kind != "sensor" or not source.entity_id:
        return [], None
    state = hass.states.get(source.entity_id)
    if state is None:
        return [], None
    assigned = [a for a in repo.list(SensorAssignment) if isinstance(a, SensorAssignment) and a.entity_id == source.entity_id]
    unit = (assigned or extra)[0].input_unit if (assigned or extra) else state.attributes.get("unit_of_measurement")
    points, attribute = parse_price_forecast(dict(state.attributes), zone, dt_util.now(zone).date())
    try:
        return [(p.time, convert(p.value, unit, "price_energy")) for p in points], attribute
    except UnitError:
        return [], None


def _price_row(glob: Any, price: ReferencePrice, today: date, recheck: int, crop: Crop | None) -> dict[str, Any]:
    carried = carried_price(glob, price, crop, today.year, today.month)
    age = months_between(price.observed_on, today) if price.observed_on else None  # type: ignore[arg-type]
    mapping = mapping_for(crop)
    notes = list(carried.notes)
    due = age is not None and age >= recheck
    if due:
        notes.append(note("finance.price_recheck_due", months=recheck))
    return {
        **to_dict(price), "age_months": age, "recheck_due": due, "carried": to_dict(carried), "notes": notes,
        "index": {"code": mapping.code, "text": mapping.text, "group": mapping.group} if mapping else None,
    }  # fmt: skip


def _genesis_key(entry_id: str, token: str, table: str) -> str:
    return f"{entry_id}:{hashlib.sha256(f'{token}|{table}'.encode()).hexdigest()[:16]}"


# ---- reads -------------------------------------------------------------------------------------------------------------


async def _async_finance_overview(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Expenses, returns, balance, cost per kg and amortisation of a year or month (read-only; history through the source)."""
    entry = _entry(hass, call)
    zone = (await _site(hass, entry))[3]
    context = _module_context(hass, entry)
    source = history_source_for_finance(hass, entry)
    if source.available:
        context.interfaces.time_series_source = source
    forecast, attribute = _forecast(hass, entry.runtime_data.repository, zone)
    now = dt_util.utcnow()
    overview = await source.async_run(lambda: finance_overview(context, call.data[ATTR_YEAR], call.data.get(ATTR_MONTH), zone, now, forecast))
    sections = {
        name: {"status": r.status.value, "value": to_dict(r.value), "assumptions": list(r.assumptions), "causes": list(r.causes)}
        for name, r in overview.sections.items()
    }  # fmt: skip
    response = {
        "entry_id": entry.entry_id, "year": overview.year, "month": overview.month, "time_zone": str(zone), "notes": list(overview.notes),
        "sections": sections, "forecast_attribute": attribute, "currency": "EUR",
    }  # fmt: skip
    return source.apply(response)


async def _async_list_finance(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Prices (with age and the price carried to this month), expenses, investments, sales and gifts, settings, the price
    source, the index cache and the attribution lines (read-only)."""
    entry = _entry(hass, call)
    zone = (await _site(hass, entry))[3]
    repo = entry.runtime_data.repository
    glob = _global(hass).repository
    settings = settings_of(repo)
    today = dt_util.now(zone).date()
    crops = {c.id: c for c in glob.list(Crop, include_archived=True) if isinstance(c, Crop)}
    prices = sorted(
        (p for p in glob.list(ReferencePrice) if isinstance(p, ReferencePrice)), key=lambda p: (p.crop_id, p.variety or "", p.observed_on or date.min)
    )  # fmt: skip
    source, _extra = _price_sensor(hass, repo)
    state = hass.states.get(source.entity_id) if source.entity_id else None
    forecast, attribute = _forecast(hass, repo, zone)
    cache: dict[str, dict[str, Any]] = {}
    for item in glob.list(PriceIndexValue):
        if isinstance(item, PriceIndexValue):
            row = cache.setdefault(item.code, {"code": item.code, "values": 0, "first": None, "last": None, "fetched_at": None, "source": item.source})
            month = f"{item.year:04d}-{item.month:02d}"
            row["values"] += 1
            row["first"] = min(row["first"] or month, month)
            row["last"] = max(row["last"] or month, month)
            row["fetched_at"] = max(row["fetched_at"] or "", item.fetched_at.isoformat() if item.fetched_at else "") or None
    options = entry.options
    view_entry_options = _real_options(hass, entry)
    return {
        "entry_id": entry.entry_id,
        "today": today.isoformat(),
        "prices": [_price_row(glob, p, today, settings.price_recheck_months, crops.get(p.crop_id)) for p in prices],
        "expenses": [to_dict(e) for e in sorted((e for e in repo.list(Expense) if isinstance(e, Expense)), key=lambda e: e.spent_on or date.min, reverse=True)],
        "investments": [to_dict(i) for i in repo.list(Investment) if isinstance(i, Investment)],
        "harvest_uses": [to_dict(u) for u in sorted((u for u in repo.list(HarvestUse) if isinstance(u, HarvestUse)), key=lambda u: u.used_on or date.min, reverse=True)],
        "settings": {
            "water_price_per_m3": settings.water_price_per_m3,
            "price_recheck_months": settings.price_recheck_months, "price_recheck_months_default": settings.recheck_is_default,
            "forecast_mean_days": settings.forecast_mean_days, "forecast_mean_days_default": settings.forecast_is_default,
            "developer_defaults": {"price_recheck_months": PRICE_RECHECK_MONTHS, "forecast_mean_days": FORECAST_MEAN_DAYS, "off_min_reports": OFF_MIN_REPORTS},
        },
        "price_source": {
            "kind": source.kind, "entity_id": source.entity_id, "fixed_value": source.fixed_value, "assigned": source.assigned,
            "state": state.state if state is not None else None,
            "unit": state.attributes.get("unit_of_measurement") if state is not None else None,
            "forecast_points": len(forecast), "forecast_attribute": attribute,
        },
        "index": {
            "configured": bool(view_entry_options.get(CONF_GENESIS_TOKEN)),
            "table": view_entry_options.get(CONF_GENESIS_TABLE) or table_candidate(),
            "table_is_candidate": not view_entry_options.get(CONF_GENESIS_TABLE),
            "cache": sorted(cache.values(), key=lambda r: r["code"]),
            "groups": index_mapping()["groups"],
        },
        "off_categories": {crop_id: {"tag": tag, "verified": verified} for crop_id in crops for tag, verified in [off_category(crop_id)] if tag},
        "attribution": {"destatis": attribution(), "open_food_facts": OFF_ATTRIBUTION},
        "demo": _current_world() is not None,
        "options_present": bool(options),
    }


def _real_options(hass: HomeAssistant, entry: Any) -> Any:
    """The options of the real entry (the token lives only there, also while the demo of the entry is on)."""
    real = hass.config_entries.async_get_entry(entry.entry_id)
    return real.options if real is not None else entry.options


# ---- writes ------------------------------------------------------------------------------------------------------------


async def _async_add_reference_price(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """A new reference price (a receipt, or an Open Food Facts suggestion the user confirmed); older ones stay (history)."""
    data = call.data
    _entry(hass, call)
    crop = _crop(hass, data[ATTR_CROP])
    unit = PriceUnit(data[ATTR_UNIT])
    if data.get(ATTR_GRAMS_PER_BUNCH) is not None and unit is not PriceUnit.BUNCH:
        raise _service_error("grams_per_bunch_needs_bunch")
    price = ReferencePrice(
        name=data.get(ATTR_SHOP) or "", crop_id=crop.id, variety=_variety_id(hass, crop, data.get(ATTR_VARIETY)), price=data[ATTR_PRICE], unit=unit,
        grams_per_bunch=data.get(ATTR_GRAMS_PER_BUNCH), observed_on=data[ATTR_OBSERVED_ON],
        quality=PriceQuality(data.get(ATTR_QUALITY, PriceQuality.ORGANIC.value)), shop=data.get(ATTR_SHOP, ""),
        origin=PriceOrigin(data.get(ATTR_ORIGIN, PriceOrigin.RECEIPT.value)), origin_note=data.get(ATTR_ORIGIN_NOTE, ""), note=data.get(ATTR_NOTE, ""),
    )  # fmt: skip
    global_data = _global(hass)
    global_data.repository.add(price)
    global_data.async_schedule_save()
    return {"price_id": price.id, "crop_id": crop.id}


def _linked(hass: HomeAssistant, reference: str) -> tuple[str, float | None, str]:
    """A fertilizer or seed lot named by id or name: ``(id, price per pack or lot, kind)``."""
    glob = _global(hass).repository
    for cls in (Fertilizer, SeedLot):
        try:
            record = _resolve(glob, cls, reference)
        except DomainError:
            continue
        return record.id, record.price, cls.__name__  # type: ignore[attr-defined]
    raise _service_error("expense_link_unknown", value=reference)


async def _async_record_expense(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Enter or change a running expense. Without an amount, a linked fertilizer gives quantity (packs) x its price per pack,
    a linked seed lot its price; without such a price the amount is required."""
    data = call.data
    entry = _entry(hass, call)
    repo = entry.runtime_data.repository
    old = repo.get(Expense, data[ATTR_EXPENSE_ID]) if ATTR_EXPENSE_ID in data else None
    if old is None and (ATTR_CATEGORY not in data or ATTR_SPENT_ON not in data):
        raise _service_error("expense_fields_missing")
    linked_id, unit_price, kind = (None, None, None)
    if data.get(ATTR_LINKED):
        linked_id, unit_price, kind = _linked(hass, data[ATTR_LINKED])
    amount = data.get(ATTR_AMOUNT_EUR)
    quantity = data.get(ATTR_QUANTITY, old.quantity if old else None)
    if amount is None and linked_id is not None:
        if unit_price is None:
            raise _service_error("expense_amount_missing")
        if kind == "Fertilizer":
            if quantity is None:
                raise _service_error("expense_quantity_missing")
            amount = quantity * unit_price
        else:
            amount = unit_price
    if amount is None and old is None:
        raise _service_error("expense_amount_missing")
    changes = {
        "category": ExpenseCategory(data[ATTR_CATEGORY]) if ATTR_CATEGORY in data else None,
        "spent_on": data.get(ATTR_SPENT_ON), "amount": amount, "linked_id": linked_id, "quantity": data.get(ATTR_QUANTITY),
        "quantity_unit": data.get(ATTR_QUANTITY_UNIT), "name": data.get(ATTR_NAME), "note": data.get(ATTR_NOTE),
    }  # fmt: skip
    changes = {k: v for k, v in changes.items() if v is not None}
    record = dataclasses.replace(old, **changes) if old is not None else Expense(**changes)
    (repo.update if old is not None else repo.add)(record)
    _commit(hass, entry)
    return {"expense_id": record.id, "amount": record.amount}


async def _async_record_investment(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Enter or change an investment (price, purchase date, useful life in years; optional link to a facility record)."""
    data = call.data
    entry = _entry(hass, call)
    repo = entry.runtime_data.repository
    old = repo.get(Investment, data[ATTR_INVESTMENT_ID]) if ATTR_INVESTMENT_ID in data else None
    if old is None and (ATTR_NAME not in data or ATTR_PRICE not in data or ATTR_PURCHASED_ON not in data):
        raise _service_error("investment_fields_missing")
    for key in data[ATTR_CLEAR]:
        if key in data:
            raise _service_error("value_set_and_cleared", field=key)
    linked = data.get(ATTR_LINKED)
    if linked:
        known = {r.id for r in repo.records()} | {r.id for r in _global(hass).repository.records()}
        if linked not in known:
            raise _service_error("expense_link_unknown", value=linked)
    changes: dict[str, Any] = {
        "name": data.get(ATTR_NAME), "price": data.get(ATTR_PRICE), "purchased_on": data.get(ATTR_PURCHASED_ON),
        "useful_life_years": data.get(ATTR_USEFUL_LIFE), "linked_id": linked, "note": data.get(ATTR_NOTE),
    }  # fmt: skip
    changes = {k: v for k, v in changes.items() if v is not None}
    for key in data[ATTR_CLEAR]:
        changes["useful_life_years" if key == ATTR_USEFUL_LIFE else "linked_id"] = None
    record = dataclasses.replace(old, **changes) if old is not None else Investment(**changes)
    (repo.update if old is not None else repo.add)(record)
    _commit(hass, entry)
    return {"investment_id": record.id}


async def _async_record_harvest_use(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Record a sold (with the revenue) or gifted part of the harvest."""
    data = call.data
    entry = _entry(hass, call)
    crop = _crop(hass, data[ATTR_CROP])
    use = HarvestUse(
        used_on=data[ATTR_USED_ON], crop_id=crop.id, variety=_variety_id(hass, crop, data.get(ATTR_VARIETY)), kind=HarvestUseKind(data[ATTR_KIND]),
        weight_kg=data.get(ATTR_WEIGHT_KG), piece_count=data.get(ATTR_PIECE_COUNT), revenue=data.get(ATTR_REVENUE), note=data.get(ATTR_NOTE, ""),
    )  # fmt: skip
    entry.runtime_data.repository.add(use)
    _commit(hass, entry)
    return {"harvest_use_id": use.id}


async def _async_set_finance_settings(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Water price per m3, the months after which a price is to be checked again and the days of the mean price (user values)."""
    data = call.data
    entry = _entry(hass, call)
    repo = entry.runtime_data.repository
    for key in data[ATTR_CLEAR]:
        if key in data:
            raise _service_error("value_set_and_cleared", field=key)
    old = next((s for s in repo.list(FinanceSettings) if isinstance(s, FinanceSettings)), None)
    record = old or FinanceSettings(name="finance")
    changes = {k: data[k] for k in (ATTR_WATER_PRICE, ATTR_RECHECK_MONTHS, ATTR_FORECAST_DAYS) if k in data}
    changes.update(dict.fromkeys(data[ATTR_CLEAR]))
    record = dataclasses.replace(record, **changes)
    (repo.update if old is not None else repo.add)(record)
    _commit(hass, entry)
    return to_dict(record)


# ---- network -----------------------------------------------------------------------------------------------------------


async def _async_price_suggestion(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """One request to Open Food Facts Prices: the median of recent reports as a suggestion (nothing is stored)."""
    data = call.data
    entry = _entry(hass, call)
    crop = _crop(hass, data[ATTR_CROP])
    tag = data.get(ATTR_CATEGORY_TAG) or off_category(crop.id)[0]
    if not tag:
        raise _service_error("off_category_missing", crop=crop.name or crop.id)
    zone = (await _site(hass, entry))[3]
    try:
        answer = await async_fetch_off(hass, tag)
    except FetchError as err:
        raise _service_error("price_fetch_failed", detail=str(err)) from err
    summary = summarize_off(answer, tag, data[ATTR_UNIT], data[ATTR_QUALITY] == PriceQuality.ORGANIC.value, dt_util.now(zone).date())
    notes = []
    if not summary.enough:
        notes.append(note("finance.off_too_few", count=summary.count))
    if summary.country is None:
        notes.append(note("finance.off_all_countries", minimum=OFF_MIN_REPORTS))
    if data[ATTR_QUALITY] == PriceQuality.ORGANIC.value and not summary.organic_only:
        notes.append(note("finance.off_all_qualities", minimum=OFF_MIN_REPORTS))
    return {"crop_id": crop.id, "suggestion": to_dict(summary), "notes": notes, "verified_tag": off_category(crop.id)[1] and tag == off_category(crop.id)[0]}


async def _async_fetch_price_index(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """One request to GENESIS-Online for the index codes the stored reference prices need; the values go into the cache."""
    if _current_world() is not None:
        raise _service_error("finance_fetch_demo_refused")
    entry = _entry(hass, call)
    options = entry.options
    token = options.get(CONF_GENESIS_TOKEN)
    if not token:
        raise _service_error("genesis_token_missing")
    table = options.get(CONF_GENESIS_TABLE) or table_candidate()
    global_data = _global(hass)
    glob = global_data.repository
    zone = (await _site(hass, entry))[3]
    today = dt_util.now(zone).date()
    crops = {c.id: c for c in glob.list(Crop, include_archived=True) if isinstance(c, Crop)}
    needed: dict[str, int] = {}
    for price in glob.list(ReferencePrice):
        if isinstance(price, ReferencePrice) and price.observed_on is not None and (mapping := mapping_for(crops.get(price.crop_id))) is not None:
            needed[mapping.code] = min(needed.get(mapping.code, price.observed_on.year), price.observed_on.year)
    if not needed:
        return {"fetched": 0, "notes": [note("finance.index_nothing_needed")]}
    key = _genesis_key(entry.entry_id, token, table)
    state = _GENESIS.setdefault(key, GenesisState())
    try:
        content = await async_fetch_genesis(hass, state, token, table, min(needed.values()), today.year)
    except FetchError as err:
        state.last_error = str(err)
        raise _service_error("price_fetch_failed", detail=str(err)) from err
    found = parse_genesis_table(content, set(needed))
    if not found:
        return {"fetched": 0, "table": table, "notes": [note("finance.index_parse_empty", codes=", ".join(sorted(needed)))]}
    now = dt_util.utcnow()
    existing = {(i.code, i.year, i.month): i for i in glob.list(PriceIndexValue) if isinstance(i, PriceIndexValue)}
    count = 0
    for code, values in found.items():
        for (year, month), value in values.items():
            old = existing.get((code, year, month))
            if old is not None:
                glob.update(dataclasses.replace(old, value=value, fetched_at=now, source=table))
            else:
                glob.add(PriceIndexValue(name=f"{code} {year:04d}-{month:02d}", code=code, year=year, month=month, value=value, fetched_at=now, source=table))
            count += 1
    global_data.async_schedule_save()
    state.last_fetch = now.isoformat()
    notes = [note("finance.index_fetched", count=count, codes=", ".join(sorted(found)), table=table)]
    if not options.get(CONF_GENESIS_TABLE):
        notes.append(note("finance.index_table_candidate", table=table))
    return {"fetched": count, "table": table, "codes": sorted(found), "notes": notes, "attribution": attribution()}


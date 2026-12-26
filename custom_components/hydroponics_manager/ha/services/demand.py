"""Household demand and supply: household, demands, supply targets, suggestions, forecast and gaps (B, I)."""

import dataclasses

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE, module_enabled
from ...core.demand import demand_suggestions, portion_demand
from ...core.model.common import EvidenceLevel
from ...core.model.crops import Crop, CropGroup, DemandUnit
from ...core.model.household import Demand, DemandOrigin, DemandPurpose, Household, SupplyTarget
from ...core.serde import to_dict
from .common import (
    _FLOAT,
    _MONTH,
    _MONTH_LIST,
    _NAME,
    ATTR_AMOUNT,
    ATTR_AMOUNT_PER_WEEK,
    ATTR_BASIS,
    ATTR_CATEGORY,
    ATTR_CROP,
    ATTR_ENTRY_ID,
    ATTR_EVIDENCE_LEVEL,
    ATTR_MONTHS,
    ATTR_ORIGIN,
    ATTR_PERSON_COUNT,
    ATTR_PORTION_G,
    ATTR_PORTIONS_PER_WEEK,
    ATTR_PURPOSE,
    ATTR_SURPLUS_TOLERANCE,
    ATTR_UNIT,
    ATTR_YEAR,
    _crop_names,
    _get_entry,
    _global,
    _module_response,
    _ref_row,
    _resolve,
    _service_error,
    _site,
)

DEMAND_SUGGESTIONS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_PERSON_COUNT): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Optional(ATTR_CROP): _NAME,
        vol.Optional(ATTR_PORTION_G): vol.All(_FLOAT, vol.Range(min=0, min_included=False)),
        vol.Optional(ATTR_PORTIONS_PER_WEEK): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Optional(ATTR_MONTHS, default=[]): _MONTH_LIST,
        vol.Optional(ATTR_YEAR): vol.All(vol.Coerce(int), vol.Range(min=1900, max=2200)),
    }
)

SET_HOUSEHOLD_SCHEMA = vol.Schema({vol.Required(ATTR_PERSON_COUNT): vol.All(_FLOAT, vol.Range(min=0))})
#: The category of a demand or supply target is a crop group (developer decision 6: fruit, vegetable, herb, mushroom).
_CATEGORY = vol.In([group.value for group in CropGroup])
SET_DEMAND_SCHEMA = vol.Schema(
    {
        vol.Exclusive(ATTR_CROP, "target"): _NAME,
        vol.Exclusive(ATTR_CATEGORY, "target"): _CATEGORY,
        vol.Required(ATTR_AMOUNT): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Required(ATTR_UNIT): vol.In([u.value for u in DemandUnit]),
        vol.Optional(ATTR_MONTHS, default=[]): vol.All(cv.ensure_list, [_MONTH]),
        vol.Optional(ATTR_ORIGIN): vol.In([o.value for o in DemandOrigin]),
        vol.Optional(ATTR_EVIDENCE_LEVEL): vol.In([e.value for e in EvidenceLevel]),
        # stage PR: fresh use (default), preserving or sharing; the last two are a wanted surplus (labelled, not warned)
        vol.Optional(ATTR_PURPOSE, default=DemandPurpose.FRESH_USE.value): vol.In([p.value for p in DemandPurpose]),
    }
)

SET_SUPPLY_TARGET_SCHEMA = vol.Schema(
    {
        vol.Exclusive(ATTR_CROP, "target"): _NAME,
        vol.Exclusive(ATTR_CATEGORY, "target"): _CATEGORY,
        vol.Required(ATTR_AMOUNT_PER_WEEK): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Required(ATTR_UNIT): vol.In([u.value for u in DemandUnit]),
        vol.Required(ATTR_SURPLUS_TOLERANCE): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Optional(ATTR_MONTHS, default=[]): vol.All(cv.ensure_list, [_MONTH]),
    }
)
OVERSUPPLY_WARNINGS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_YEAR): vol.All(vol.Coerce(int), vol.Range(min=1900, max=2200)),
    }
)

FORECAST_SELF_SUFFICIENCY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_YEAR): vol.All(vol.Coerce(int), vol.Range(min=1900, max=2200)),
    }
)

SUPPLY_GAPS_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTRY_ID): cv.string, vol.Optional(ATTR_YEAR): vol.All(vol.Coerce(int), vol.Range(min=1900, max=2200))}
)
SUPPLY_BREAKDOWN_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_YEAR): vol.All(vol.Coerce(int), vol.Range(min=1900, max=2200)),
        vol.Required(ATTR_BASIS): vol.In(["forecast", "actual"]),
    }
)


async def _async_demand_suggestions(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Demand suggestions per crop for a household size, and the portion calculator. Read-only, changes nothing."""
    repo = _global(hass).repository
    persons = call.data.get(ATTR_PERSON_COUNT)
    persons_from = "input" if persons is not None else None
    if persons is None:
        households = [h for h in repo.list(Household) if isinstance(h, Household)]
        if len(households) == 1 and households[0].effective_persons() is not None:
            persons, persons_from = households[0].effective_persons(), "household"
    crop_ids = None
    if ATTR_CROP in call.data:
        crop_ids = [_resolve(repo, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names).id]
    result = demand_suggestions(repo, persons, crop_ids)
    rows = [
        {
            "crop_id": s.crop_id, "kg_per_person_week": s.kg_per_person_week, "kg_per_week": s.kg_per_week,
            "per_capita": _ref_row(s.per_capita), "portion_kg": s.portion_kg, "portion": _ref_row(s.portion),
            "harvest_months": list(s.harvest_months), "harvest_months_source": _ref_row(s.harvest_months_origin),
        }
        for s in (result.value or ())
    ]  # fmt: skip
    calculation = None
    assumptions = list(result.assumptions)
    if ATTR_PORTION_G in call.data or ATTR_PORTIONS_PER_WEEK in call.data:
        if ATTR_PORTION_G not in call.data or ATTR_PORTIONS_PER_WEEK not in call.data:
            raise _service_error("portion_needs_frequency")
        year = call.data.get(ATTR_YEAR) or dt_util.now().year
        calc = portion_demand(call.data[ATTR_PORTION_G] / 1000, call.data[ATTR_PORTIONS_PER_WEEK], persons, call.data[ATTR_MONTHS], year)
        calculation = to_dict(calc.value) if calc.value is not None else None
        assumptions += list(calc.assumptions) + list(calc.causes)
    return {
        "status": result.status.value, "persons": persons, "persons_from": persons_from, "suggestions": rows,
        "calculation": calculation, "assumptions": list(dict.fromkeys(assumptions)), "causes": list(result.causes),
    }  # fmt: skip


async def _async_set_household(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    global_data = _global(hass)
    existing = [h for h in global_data.repository.list(Household) if isinstance(h, Household)]
    if existing:
        household = dataclasses.replace(existing[0], person_count=call.data[ATTR_PERSON_COUNT])
        household.validate()
        global_data.repository.update(household)
    else:
        household = Household(name="Household", person_count=call.data[ATTR_PERSON_COUNT])
        household.validate()
        global_data.repository.add(household)
    global_data.async_schedule_save()
    return {"household_id": household.id}


async def _async_set_demand(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    global_data = _global(hass)
    if ATTR_CROP not in call.data and ATTR_CATEGORY not in call.data:
        raise _service_error("demand_target_required")
    crop = None
    if ATTR_CROP in call.data:
        crop = _resolve(global_data.repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    demand = Demand(
        name=crop.name if crop is not None else call.data[ATTR_CATEGORY],
        crop_id=crop.id if crop is not None else None,
        category=call.data.get(ATTR_CATEGORY),
        amount_per_person_per_week=call.data[ATTR_AMOUNT],
        unit=DemandUnit(call.data[ATTR_UNIT]),
        months=tuple(sorted(set(call.data[ATTR_MONTHS]))),
        # A taken-over suggestion is a rule of thumb with the evidence of its source; without it the entry is the user's.
        origin=DemandOrigin(call.data[ATTR_ORIGIN]) if ATTR_ORIGIN in call.data else None,
        evidence_level=EvidenceLevel(call.data.get(ATTR_EVIDENCE_LEVEL, EvidenceLevel.UNSET.value)),
        purpose=DemandPurpose(call.data[ATTR_PURPOSE]),
    )
    demand.validate()
    # One demand per crop or category, months and purpose: setting it again corrects the amount instead of adding a second
    # demand (which would count the demand and the harvests twice). Other months are a separate seasonal demand, and a demand
    # for preserving or sharing is a separate demand beside the one for fresh use (stage PR; module I adds them up).
    existing = next(
        (
            d
            for d in global_data.repository.list(Demand)
            if isinstance(d, Demand) and d.crop_id == demand.crop_id and d.category == demand.category
            and tuple(sorted(set(d.months))) == demand.months and d.purpose is demand.purpose
        ),
        None,
    )  # fmt: skip
    if existing is not None:
        demand = dataclasses.replace(demand, id=existing.id)
        global_data.repository.update(demand)
    else:
        global_data.repository.add(demand)
    global_data.async_schedule_save()
    return {"demand_id": demand.id, "replaced": existing is not None}


async def _async_forecast_self_sufficiency(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    households = [h for h in _global(hass).repository.list(Household) if isinstance(h, Household)]
    household_id = households[0].id if len(households) == 1 else ""
    zone = (await _site(hass, entry))[3]
    return _module_response(hass, entry, "B", "forecast_self_sufficiency", household_id, call.data[ATTR_YEAR], zone)


async def _async_set_supply_target(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    global_data = _global(hass)
    if ATTR_CROP not in call.data and ATTR_CATEGORY not in call.data:
        raise _service_error("demand_target_required")
    crop = None
    if ATTR_CROP in call.data:
        crop = _resolve(global_data.repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    target = SupplyTarget(
        name=crop.name if crop is not None else call.data[ATTR_CATEGORY],  # named after the crop, not the raw reference
        crop_id=crop.id if crop is not None else None,
        category=call.data.get(ATTR_CATEGORY),
        amount_per_week=call.data[ATTR_AMOUNT_PER_WEEK],
        unit=DemandUnit(call.data[ATTR_UNIT]),
        surplus_tolerance=call.data[ATTR_SURPLUS_TOLERANCE],
        months=tuple(call.data[ATTR_MONTHS]),
    )
    target.validate()
    existing = next(
        (
            t
            for t in global_data.repository.list(SupplyTarget)
            if isinstance(t, SupplyTarget) and not t.archived and t.crop_id == target.crop_id and t.category == target.category
        ),
        None,
    )
    if existing is not None:  # one target per crop or category: setting it again replaces the values
        target = dataclasses.replace(target, id=existing.id)
        global_data.repository.update(target)
    else:
        global_data.repository.add(target)
    global_data.async_schedule_save()
    return {"supply_target_id": target.id}


async def _async_oversupply_warnings(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    return _module_response(hass, entry, "B", "oversupply_warnings", call.data[ATTR_YEAR], (await _site(hass, entry))[3])


async def _async_supply_gaps(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    zone = (await _site(hass, entry))[3]
    today = dt_util.utcnow().astimezone(zone).date()
    return _module_response(hass, entry, "B", "supply_gaps", call.data.get(ATTR_YEAR) or today.year, today, zone)


async def _async_supply_breakdown(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Self-sufficiency per crop/category target, category and month: forecast (module B) or actual (module I)."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    if call.data[ATTR_BASIS] == "actual" and not module_enabled(entry.options, "I"):
        raise _service_error("module_disabled", module="I", target=entry.title)
    zone = (await _site(hass, entry))[3]
    year = call.data.get(ATTR_YEAR) or dt_util.utcnow().astimezone(zone).year
    return _module_response(hass, entry, "B", "supply_breakdown", year, call.data[ATTR_BASIS], zone)

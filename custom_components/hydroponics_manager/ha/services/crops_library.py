"""Crop library: crops, varieties, phases, own crop values and notes (global records)."""

import dataclasses
from collections.abc import Iterable
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv

from ...core.approval import register_coverage
from ...core.care_defaults import care_interval
from ...core.check_marks import check_marks_of, loaded_version, marks_row
from ...core.crop_names import NAME_LISTS, rename_crop
from ...core.crop_values import FieldOrigin, care_intervals, effective_crop, registry_values_of, source_ref, system_values, traits_for
from ...core.errors import ValidationFailed
from ...core.model.common import EvidenceLevel
from ...core.model.crops import (
    CROP_VALUE_FIELDS,
    CareRule,
    Crop,
    CropGroup,
    DayLengthResponse,
    FrostSensitivity,
    HarvestMode,
    LightClass,
    TimeReference,
    ValueProvenance,
    CropTrait,
    CropVariety,
    DemandUnit,
    PersonalCropNote,
    Phase,
    Source,
    SourceValue,
)
from ...core.phases import assign_phase_keys
from ...core.repository import Repository
from ...core.stage_values import stage_table
from .common import (
    _FLOAT,
    _MONTH_LIST,
    _NAME,
    ATTR_CARE_RULES,
    ATTR_CLEAR,
    ATTR_CATEGORY,
    ATTR_CROP,
    ATTR_DURATION_DAYS,
    ATTR_GROUP,
    ATTR_GROWTH_HABIT,
    ATTR_GROWTH_HEIGHT,
    ATTR_HARVEST_MODE,
    ATTR_HARVEST_MONTHS,
    ATTR_INCLUDE_ARCHIVED,
    ATTR_INTERVAL_DAYS,
    ATTR_KEY,
    ATTR_LIGHT_CLASS,
    ATTR_NAME,
    ATTR_NAME_DE,
    ATTR_NAME_EN,
    ATTR_PHASE_KEY,
    ATTR_PHASES,
    ATTR_SCIENTIFIC_NAME,
    ATTR_SUITABLE_MONTHS,
    ATTR_TEXT,
    ATTR_TIME_REFERENCE,
    ATTR_VARIETY,
    _check_crop_name_free,
    _crop_names,
    _global,
    _origin_row,
    _resolve_phase,
    _refresh_entries,
    _resolve,
    _resolve_variety,
    _service_error,
    _source_row,
    _variety_id,
)

CREATE_CROP_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_NAME): _NAME,
        vol.Required(ATTR_SCIENTIFIC_NAME): _NAME,
        vol.Optional(ATTR_GROWTH_HEIGHT): vol.All(_FLOAT, vol.Range(min=-10, max=10)),
    }
)

SET_CROP_GROWTH_HEIGHT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CROP): _NAME,
        vol.Optional(ATTR_GROWTH_HEIGHT): vol.All(_FLOAT, vol.Range(min=-10, max=10)),
    }
)

_PHASE = vol.Schema(
    {
        vol.Required(ATTR_NAME): _NAME,
        # The stable key of the phase (developer decision 8): give the key of a stored phase to rename it and keep its
        # references; omitted, the stored phase of the same name keeps its key, a new phase gets one from its name.
        vol.Optional(ATTR_KEY): vol.All(cv.string, vol.Length(min=1, max=64)),
        vol.Optional(ATTR_DURATION_DAYS): vol.All(_FLOAT, vol.Range(min=0.0, min_included=False, max=3650)),
        vol.Optional(ATTR_GROWTH_HEIGHT): vol.All(_FLOAT, vol.Range(min=-10, max=10)),
        # stage PR: what the duration counts from; omitted, the stored phase of the same key keeps its value (else sowing)
        vol.Optional(ATTR_TIME_REFERENCE): vol.In([r.value for r in TimeReference]),
    }
)


def _phases_from(stored: tuple[Phase, ...], items: list[dict[str, Any]]) -> tuple[Phase, ...]:
    """The new phase list of a crop or variety with stable keys (see ``core/phases.py``).

    The time reference of a phase is the one given; without it the stored phase of the same key keeps its own (a replaced
    list must not reset a reference the user set), else sowing.
    """
    keys = assign_phase_keys(stored, [(item[ATTR_NAME], item.get(ATTR_KEY)) for item in items])
    kept = {p.key: p.time_reference for p in stored if p.key}
    return tuple(
        Phase(
            name=item[ATTR_NAME], key=key, duration_days=item.get(ATTR_DURATION_DAYS), growth_height_m=item.get(ATTR_GROWTH_HEIGHT),
            time_reference=TimeReference(item[ATTR_TIME_REFERENCE]) if ATTR_TIME_REFERENCE in item else kept.get(key, TimeReference.SOWING),
        )
        for item, key in zip(items, keys, strict=True)
    )

CREATE_VARIETY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CROP): _NAME,
        vol.Required(ATTR_NAME): _NAME,
        vol.Optional(ATTR_GROWTH_HABIT): cv.string,
        vol.Optional(ATTR_GROWTH_HEIGHT): vol.All(_FLOAT, vol.Range(min=-10, max=10)),
    }
)

SET_VARIETY_GROWTH_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CROP): _NAME,
        vol.Required(ATTR_VARIETY): _NAME,
        vol.Optional(ATTR_GROWTH_HABIT): cv.string,
        vol.Optional(ATTR_GROWTH_HEIGHT): vol.All(_FLOAT, vol.Range(min=-10, max=10)),
        vol.Optional(ATTR_PHASES): vol.All(cv.ensure_list, [_PHASE]),
    }
)

SET_CROP_GROUP_SCHEMA = vol.Schema(
    {vol.Required(ATTR_CROP): _NAME, vol.Required(ATTR_GROUP): vol.In([item.value for item in CropGroup])}
)

#: ``include_archived``: also the hidden (archived) crops and varieties, marked ``archived`` (developer decision 26).
LIST_LIBRARY_SCHEMA = vol.Schema({vol.Optional(ATTR_INCLUDE_ARCHIVED, default=False): cv.boolean})
#: ``variety``: the values that apply to plantings of this variety (its registry values replace those of the crop).
CROP_DETAILS_SCHEMA = vol.Schema({vol.Required(ATTR_CROP): _NAME, vol.Optional(ATTR_VARIETY): _NAME})
#: Crop fields the user can set (internal units: kg, days, hours); the month fields are lists of months, the care rules
#: are the user's own rules (the registry rules of the crop stay; an own rule with the key of a registry rule wins).
_CROP_VALUE_KEYS = (*CROP_VALUE_FIELDS, ATTR_HARVEST_MONTHS, ATTR_SUITABLE_MONTHS, ATTR_CARE_RULES)

_CARE_RULE = vol.Schema(
    {
        vol.Required("key"): vol.All(cv.string, vol.Length(min=1, max=64)),
        vol.Required(ATTR_TEXT): vol.All(cv.string, vol.Length(min=1, max=500)),
        vol.Optional(ATTR_INTERVAL_DAYS): vol.All(_FLOAT, vol.Range(min=0, min_included=False)),
    }
)
SET_CROP_VALUES_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CROP): _NAME,
        **{vol.Optional(key): vol.All(_FLOAT, vol.Range(min=0)) for key in CROP_VALUE_FIELDS if key != "dark_phase_hours"},
        vol.Optional("dark_phase_hours"): vol.All(_FLOAT, vol.Range(min=0, max=24)),
        vol.Optional(ATTR_HARVEST_MONTHS): vol.All(_MONTH_LIST, vol.Length(min=1)),
        vol.Optional(ATTR_SUITABLE_MONTHS): vol.All(_MONTH_LIST, vol.Length(min=1)),
        vol.Optional(ATTR_CARE_RULES): vol.All(cv.ensure_list, [_CARE_RULE], vol.Length(min=1)),
        vol.Optional(ATTR_CLEAR, default=[]): vol.All(cv.ensure_list, [vol.In(_CROP_VALUE_KEYS)]),
    }
)
SET_CROP_NOTE_SCHEMA = vol.Schema(
    {vol.Required(ATTR_CROP): _NAME, vol.Optional(ATTR_VARIETY): _NAME, vol.Required(ATTR_TEXT): vol.All(cv.string, vol.Length(max=4000))}
)

SET_CROP_PHASES_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CROP): _NAME,
        vol.Required(ATTR_PHASES): vol.All(cv.ensure_list, [_PHASE]),
    }
)


#: Stage B2: the user's own climate values of a crop (``Crop.climate``, service ``set_crop_climate``). Numbers in degC.
_CLIMATE_NUMBERS = ("air_temperature_min", "air_temperature_max", "root_zone_temperature_min", "root_zone_temperature_max", "frost_limit")
_CLIMATE_CHOICES: dict[str, type] = {"frost_sensitivity": FrostSensitivity, "day_length_response": DayLengthResponse}
_CLIMATE_FIELDS = (*_CLIMATE_NUMBERS, *_CLIMATE_CHOICES)
#: Own climate values that no check reads yet (stored and shown; the answer of ``set_crop_climate`` names them).
_CLIMATE_NO_CONSUMER = ("air_temperature_max", "day_length_response")
#: Stage B2: the names of an own crop (``set_crop_names``).
_NAME_LISTS = NAME_LISTS  # common_names_de, common_names_en, former_scientific_names (``core/crop_names.py``)
#: The crop fields the user sets with ``set_crop_attributes`` / ``set_crop_propagation`` / ``set_crop_climate`` /
#: ``set_crop_names``; their provenance is "user".
_USER_FIELDS = (
    "category", "harvest_mode", "light_class", "name_de", "name_en", "propagation", *(f"climate.{f}" for f in _CLIMATE_FIELDS),
    ATTR_SCIENTIFIC_NAME, *_NAME_LISTS,
)
_ATTRIBUTE_CLEAR = ["category", "harvest_mode", "light_class", "name_de", "name_en"]
SET_CROP_ATTRIBUTES_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CROP): _NAME,
        vol.Optional(ATTR_CATEGORY): vol.All(cv.string, vol.Length(min=1, max=60)),
        vol.Optional(ATTR_HARVEST_MODE): vol.In([m.value for m in HarvestMode]),
        vol.Optional(ATTR_LIGHT_CLASS): vol.In([c.value for c in LightClass]),
        vol.Optional(ATTR_NAME_DE): vol.All(cv.string, vol.Length(min=1, max=120)),
        vol.Optional(ATTR_NAME_EN): vol.All(cv.string, vol.Length(min=1, max=120)),
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In(_ATTRIBUTE_CLEAR)]),
    }
)
SET_CROP_PROPAGATION_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CROP): _NAME,
        vol.Optional(ATTR_DURATION_DAYS): vol.All(_FLOAT, vol.Range(min=0.0, min_included=False, max=3650)),
        # a propagation phase counts from sowing (default) or from germination
        vol.Optional(ATTR_TIME_REFERENCE): vol.In([TimeReference.SOWING.value, TimeReference.GERMINATION.value]),
        vol.Optional(ATTR_CLEAR, default=False): cv.boolean,
    }
)


SET_CROP_CLIMATE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CROP): _NAME,
        **{vol.Optional(key): _FLOAT for key in _CLIMATE_NUMBERS},
        **{vol.Optional(key): vol.In([item.value for item in enum]) for key, enum in _CLIMATE_CHOICES.items()},
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In(_CLIMATE_FIELDS)]),
    }
)
_NAME_LIST = vol.All(cv.ensure_list, [vol.All(cv.string, vol.Length(min=1, max=120))])
SET_CROP_NAMES_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CROP): _NAME,
        vol.Optional(ATTR_SCIENTIFIC_NAME): vol.All(cv.string, vol.Length(min=1, max=200)),
        **{vol.Optional(key): _NAME_LIST for key in _NAME_LISTS},
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In(_NAME_LISTS)]),
    }
)


def _plain(value: Any) -> Any:
    return value.value if isinstance(value, FrostSensitivity | DayLengthResponse) else value


def _climate_rows(repo: Repository, crop: Crop) -> list[dict[str, Any]]:
    """The climate values of a crop: the own value, the value in use and its origin (own, registry or unknown)."""
    effective = effective_crop(repo, crop)
    rows = []
    for name in _CLIMATE_FIELDS:
        own = getattr(crop.climate, name)
        origin = effective.origins.get(f"climate.{name}")
        rows.append({
            "field": name, "own": _plain(own), "value": _plain(getattr(effective.crop.climate, name)),
            "origin": origin.origin if origin else ("own" if own is not None else None), "registry": _origin_row(origin),
            "no_consumer": name in _CLIMATE_NO_CONSUMER,
        })  # fmt: skip
    return rows


async def _async_set_crop_climate(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set or clear the user's own climate values of a crop (stage B2): air and root-zone temperature limits, a numeric frost
    limit, the frost sensitivity class and the day-length response.

    Own values win over the registry values like the other own values (``core/crop_values``): the climate check reads the own
    frost class and frost limit (the limit is the frost gate), the root-zone check of module D the own root-zone limits, the
    season control and the climate check (information) the own air minimum. The air maximum and the day-length response are
    stored and shown; no check reads them yet (the answer names them). Provenance "user"; a cleared field is unknown again (or
    the registry value applies).
    """
    global_data = _global(hass)
    crop = _resolve(global_data.repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    given = {key: call.data[key] for key in _CLIMATE_FIELDS if key in call.data}
    cleared = list(dict.fromkeys(call.data[ATTR_CLEAR]))
    if not given and not cleared:
        raise _service_error("crop_climate_missing", crop=crop.name)
    if both := sorted(set(given) & set(cleared)):
        raise _service_error("crop_value_set_and_cleared", field=both[0])
    changes: dict[str, Any] = dict.fromkeys(cleared)
    for key, value in given.items():
        changes[key] = _CLIMATE_CHOICES[key](value) if key in _CLIMATE_CHOICES else float(value)
    provenance = dict(crop.provenance)
    for key in cleared:
        provenance.pop(f"climate.{key}", None)
    for key in given:
        provenance[f"climate.{key}"] = ValueProvenance(note="user")
    updated = dataclasses.replace(crop, climate=dataclasses.replace(crop.climate, **changes), provenance=provenance)
    updated.validate()  # minimum <= maximum per pair
    global_data.repository.update(updated)
    global_data.async_schedule_save()
    _refresh_entries(hass)  # the own air minimum feeds the season control of the greenhouses
    return {
        "crop_id": crop.id, "set": sorted(given), "cleared": cleared, "climate": _climate_rows(global_data.repository, updated),
        "not_read_yet": [key for key in _CLIMATE_NO_CONSUMER if key in given],
    }  # fmt: skip


async def _async_set_crop_names(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Change the scientific name of an OWN crop and edit its synonyms (stage B2).

    A new scientific name moves the old one into ``former_scientific_names`` (the crop is still found by it; the id and every
    reference stay). The German and English common names (main name first, then the synonyms) and the former names are
    replaced as lists, or cleared. Registry crops are refused: the registry owns their names and the next load would put its
    names back (``core/registry/merge.py``); their own display names are set with ``set_crop_attributes``. A common name that
    another crop already has as its name or common name is refused (it would be ambiguous). Provenance "user".
    """
    global_data = _global(hass)
    repo = global_data.repository
    crop = _resolve(repo, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    if crop.from_registry:  # checked first: no other refusal hides this one
        raise _service_error("crop_names_registry_owned", crop=crop.name)
    given = {key: call.data[key] for key in (ATTR_SCIENTIFIC_NAME, *_NAME_LISTS) if key in call.data}
    cleared = list(dict.fromkeys(call.data[ATTR_CLEAR]))
    if not given and not cleared:
        raise _service_error("crop_names_missing", crop=crop.name)
    if both := sorted(set(given) & set(cleared)):
        raise _service_error("crop_value_set_and_cleared", field=both[0])
    renamed = rename_crop(crop, given.get(ATTR_SCIENTIFIC_NAME), {k: v for k, v in given.items() if k in _NAME_LISTS}, cleared)
    for name in (*renamed.common_names_de, *renamed.common_names_en):
        _check_crop_name_free(repo, name, own_id=crop.id)
    provenance = dict(crop.provenance)
    for key in cleared:
        provenance.pop(key, None)
    for key in given:
        provenance[key] = ValueProvenance(note="user")
    updated = dataclasses.replace(renamed, provenance=provenance)
    repo.update(updated)
    global_data.async_schedule_save()
    return {
        "crop_id": crop.id, "scientific_name": updated.scientific_name, "former_scientific_names": list(updated.former_scientific_names),
        "common_names_de": list(updated.common_names_de), "common_names_en": list(updated.common_names_en),
    }  # fmt: skip


async def _async_set_crop_attributes(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set or clear the user's own category, harvest mode, light class and display names (de/en) of a crop.

    The values sit on the crop beside the registry values (a registry refresh never overwrites them: the registry owns
    the scientific and common names and the traits, these are separate fields) and carry the provenance "user". Every
    field is optional and ``None`` / empty until set; a cleared field is not set again (unknown, never a default).
    """
    global_data = _global(hass)
    crop = _resolve(global_data.repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    given = {
        "category": call.data.get(ATTR_CATEGORY), "harvest_mode": call.data.get(ATTR_HARVEST_MODE),
        "light_class": call.data.get(ATTR_LIGHT_CLASS), "name_de": call.data.get(ATTR_NAME_DE), "name_en": call.data.get(ATTR_NAME_EN),
    }
    given = {k: v for k, v in given.items() if v is not None}
    cleared = list(dict.fromkeys(call.data[ATTR_CLEAR]))
    if not given and not cleared:
        raise _service_error("crop_attributes_missing", crop=crop.name)
    if both := sorted(set(given) & set(cleared)):
        raise _service_error("crop_value_set_and_cleared", field=both[0])
    changes: dict[str, Any] = {}
    provenance = dict(crop.provenance)
    for key in cleared:
        provenance.pop(key, None)
    cleared_values = {"category": ("category", ""), "harvest_mode": ("harvest_mode", None), "light_class": ("light_class", None),
                      "name_de": ("user_name_de", ""), "name_en": ("user_name_en", "")}
    for key in cleared:
        field_name, empty = cleared_values[key]
        changes[field_name] = empty
    values = {
        "category": lambda v: ("category", v.strip()), "harvest_mode": lambda v: ("harvest_mode", HarvestMode(v)),
        "light_class": lambda v: ("light_class", LightClass(v)), "name_de": lambda v: ("user_name_de", v.strip()),
        "name_en": lambda v: ("user_name_en", v.strip()),
    }
    for key, value in given.items():
        field_name, converted = values[key](value)
        changes[field_name] = converted
        provenance[key] = ValueProvenance(note="user")
    updated = dataclasses.replace(crop, provenance=provenance, **changes)
    updated.validate()
    global_data.repository.update(updated)
    global_data.async_schedule_save()
    return {"crop_id": crop.id, "set": sorted(given), "cleared": cleared}


async def _async_set_crop_propagation(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set or clear the user's own propagation phase of a crop: its duration and what it counts from (sowing, germination).

    It makes the transplant date of the backward planning work for a crop whose registry has no propagation phase, and it
    replaces a registry propagation phase in the effective crop; the registry value itself is not changed. Provenance "user".
    """
    global_data = _global(hass)
    crop = _resolve(global_data.repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    provenance = dict(crop.provenance)
    if call.data[ATTR_CLEAR]:
        if ATTR_DURATION_DAYS in call.data or ATTR_TIME_REFERENCE in call.data:
            raise _service_error("value_set_and_cleared", field="propagation")
        provenance.pop("propagation", None)
        updated = dataclasses.replace(crop, user_propagation_days=None, user_propagation_reference=None, provenance=provenance)
    else:
        days = call.data.get(ATTR_DURATION_DAYS, crop.user_propagation_days)
        if days is None:
            raise _service_error("propagation_values_missing", crop=crop.name)
        reference = TimeReference(call.data[ATTR_TIME_REFERENCE]) if ATTR_TIME_REFERENCE in call.data else (
            crop.user_propagation_reference or TimeReference.SOWING)
        provenance["propagation"] = ValueProvenance(note="user")
        updated = dataclasses.replace(crop, user_propagation_days=days, user_propagation_reference=reference, provenance=provenance)
    updated.validate()
    global_data.repository.update(updated)
    global_data.async_schedule_save()
    return {
        "crop_id": crop.id, "duration_days": updated.user_propagation_days,
        "time_reference": updated.user_propagation_reference.value if updated.user_propagation_reference else None,
    }


SET_CROP_PHASE_REFERENCE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CROP): _NAME,
        vol.Required(ATTR_PHASE_KEY): cv.string,
        vol.Required(ATTR_TIME_REFERENCE): vol.In([r.value for r in TimeReference]),
    }
)


async def _async_set_crop_phase_reference(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Change what the duration of one of the crop's OWN phases counts from (sowing, germination, transplanting).

    Only own phases can be changed: the phases the library builds from registry durations stay as the registry gives them
    (set the phases of the crop first to own them). The change has the provenance "user"; nothing else of the phase changes.
    """
    global_data = _global(hass)
    crop = _resolve(global_data.repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    if not crop.phases:
        raise _service_error("phase_reference_needs_own_phases", crop=crop.name)
    key = _resolve_phase(crop.phases, call.data[ATTR_PHASE_KEY])
    reference = TimeReference(call.data[ATTR_TIME_REFERENCE])
    phases = tuple(dataclasses.replace(p, time_reference=reference) if p.key == key else p for p in crop.phases)
    provenance = {**crop.provenance, f"phase:{key}": ValueProvenance(note="user")}
    global_data.repository.update(dataclasses.replace(crop, phases=phases, provenance=provenance))
    global_data.async_schedule_save()
    return {"crop_id": crop.id, "phase": key, "time_reference": reference.value}


async def _async_create_crop(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    crop = Crop(
        name=call.data[ATTR_NAME],
        scientific_name=call.data[ATTR_SCIENTIFIC_NAME],
        growth_height_m=call.data.get(ATTR_GROWTH_HEIGHT),
    )
    global_data = _global(hass)
    _check_crop_name_free(global_data.repository, crop.name)
    global_data.repository.add(crop)
    global_data.async_schedule_save()
    return {"crop_id": crop.id}


async def _async_set_crop_growth_height(hass: HomeAssistant, call: ServiceCall) -> None:
    global_data = _global(hass)
    crop = _resolve(global_data.repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    # No value clears the height again: unknown, never 0.
    global_data.repository.update(dataclasses.replace(crop, growth_height_m=call.data.get(ATTR_GROWTH_HEIGHT)))
    global_data.async_schedule_save()


async def _async_create_variety(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    global_data = _global(hass)
    crop = _resolve(global_data.repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    taken = {v.name.casefold() for v in global_data.repository.list(CropVariety) if isinstance(v, CropVariety) and v.crop_id == crop.id}
    if call.data[ATTR_NAME].casefold() in taken:
        raise ValidationFailed("variety_exists", variety=call.data[ATTR_NAME], crop=crop.name)
    variety = CropVariety(
        name=call.data[ATTR_NAME],
        crop_id=crop.id,
        growth_habit=call.data.get(ATTR_GROWTH_HABIT, ""),
        growth_height_m=call.data.get(ATTR_GROWTH_HEIGHT),
    )
    variety.validate()
    global_data.repository.add(variety)
    global_data.async_schedule_save()
    return {"variety_id": variety.id}


async def _async_set_variety_growth(hass: HomeAssistant, call: ServiceCall) -> None:
    global_data = _global(hass)
    crop = _resolve(global_data.repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    variety = _resolve_variety(hass, crop, call.data[ATTR_VARIETY])
    # Replaces the height of the variety (no height = "the variety states nothing", unknown). The phases are replaced
    # only when the key is given (an empty list clears them); without the key they stay, like the growth habit.
    phases = _phases_from(variety.phases, call.data[ATTR_PHASES]) if ATTR_PHASES in call.data else variety.phases
    global_data.repository.update(
        dataclasses.replace(
            variety,
            growth_habit=call.data.get(ATTR_GROWTH_HABIT, variety.growth_habit),
            growth_height_m=call.data.get(ATTR_GROWTH_HEIGHT),
            phases=phases,
        )
    )
    global_data.async_schedule_save()


async def _async_set_crop_group(hass: HomeAssistant, call: ServiceCall) -> None:
    global_data = _global(hass)
    crop = _resolve(global_data.repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    global_data.repository.update(dataclasses.replace(crop, group=CropGroup(call.data[ATTR_GROUP])))
    global_data.async_schedule_save()


async def _async_list_library(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The crop library in three levels: group -> crop -> variety. Crops without a group are listed under ``null``.

    With ``include_archived`` the hidden (archived) crops and varieties are listed too, each marked ``archived``.
    """
    repo = _global(hass).repository
    archived_too = call.data.get(ATTR_INCLUDE_ARCHIVED, False)

    def phases(items: Iterable[Phase]) -> list[dict[str, Any]]:
        return [
            {"name": p.name, "key": p.key or None, "duration_days": p.duration_days, "growth_height_m": p.growth_height_m} for p in items
        ]

    sources = {s.id: s for s in repo.list(Source) if isinstance(s, Source)}
    varieties: dict[str, list[dict[str, Any]]] = {}
    for variety in sorted(
        (v for v in repo.list(CropVariety, include_archived=archived_too) if isinstance(v, CropVariety)), key=lambda v: v.name.casefold()
    ):
        varieties.setdefault(variety.crop_id, []).append(
            {
                "id": variety.id,
                "name": variety.name,
                "archived": variety.archived,
                "growth_habit": variety.growth_habit,
                "growth_height_m": variety.growth_height_m,
                "has_phase_heights": any(p.growth_height_m is not None for p in variety.phases),
                "phases": phases(variety.phases),
                "from_registry": variety.from_registry,
                "registry_note": variety.registry_note,
                "flowering_type": variety.flowering_type.value if variety.flowering_type else None,
                "growth_form": variety.growth_form.value if variety.growth_form else None,
                "hydroponic_suitability": variety.hydroponic_suitability.value if variety.hydroponic_suitability else None,
                "trait_conflicts": list(variety.trait_conflicts),
                "trait_sources": {
                    trait: {
                        "source": sources[p.source_id].name if p.source_id in sources else p.source_id,
                        "url": sources[p.source_id].url if p.source_id in sources else "",
                        "evidence_level": p.evidence_level.value,
                        "note": p.note,
                    }
                    for trait, p in variety.provenance.items()
                },
            }
        )
    intervals: dict[str, dict[str, FieldOrigin]] = {}

    def sourced_of(crop: Crop) -> dict[str, FieldOrigin]:  # sourced care intervals of the crop (stage R-int), computed once
        if crop.id not in intervals:
            intervals[crop.id] = care_intervals(repo, crop)
        return intervals[crop.id]

    groups: dict[str | None, list[dict[str, Any]]] = {}
    for crop in sorted(
        (c for c in repo.list(Crop, include_archived=archived_too) if isinstance(c, Crop)), key=lambda c: c.name.casefold()
    ):
        effective = effective_crop(repo, crop)
        months = effective.origins.get("seasonal.harvest_months")
        groups.setdefault(crop.group.value if crop.group else None, []).append(
            {
                "id": crop.id,
                "name": crop.name,
                "archived": crop.archived,
                "scientific_name": crop.scientific_name,
                "common_names_de": list(crop.common_names_de),
                "common_names_en": list(crop.common_names_en),
                # stage PR: the user's own values beside the registry ones (provenance "user" where set)
                "category": crop.category, "harvest_mode": crop.harvest_mode.value if crop.harvest_mode else None,
                "light_class": crop.light_class.value if crop.light_class else None,
                "user_name_de": crop.user_name_de, "user_name_en": crop.user_name_en,
                "user_propagation_days": crop.user_propagation_days,
                "user_propagation_reference": crop.user_propagation_reference.value if crop.user_propagation_reference else None,
                "provenance": {k: v.note or "user" for k, v in crop.provenance.items() if k in _USER_FIELDS},
                "growth_height_m": crop.growth_height_m,
                "has_phase_heights": any(p.growth_height_m is not None for p in crop.phases),
                "phases": phases(effective.crop.phases),
                "from_registry": crop.from_registry,
                # Harvest months (own or registry) for the month choice of the demand form; empty = unknown.
                "harvest_months": list(effective.crop.seasonal.harvest_months),
                "harvest_months_origin": months.origin if months else None,
                "varieties": varieties.get(crop.id, []),
                # The care rules that act (an own rule with the key of a registry rule wins, like in module F), for the
                # pick list of the phase reminder form (developer decision 5), with the interval that applies.
                "care_rules": [
                    {"key": r.key, "text": r.text, "own": not r.source_id,
                     "effective_interval_days": _interval(crop.id, r, sourced_of(crop))[0], "interval_origin": _interval(crop.id, r, sourced_of(crop))[1]}
                    for r in {rule.key: rule for rule in crop.care_rules}.values()
                ],  # fmt: skip
            }
        )
    order = [g.value for g in CropGroup]
    keys = sorted(groups, key=lambda g: (g is None, order.index(g) if g in order else 0))
    return {"groups": [{"group": key, "crops": groups[key]} for key in keys]}


#: Internal unit of each crop value field (for the library view).
_CROP_VALUE_UNITS = {
    "expected_yield_per_plant": "kg", "piece_weight": "kg", "portion_size": "kg", "harvest_begin_day": "d",
    "harvest_duration_days": "d", "total_growth_days": "d", "dark_phase_hours": "h", "demand_per_person_per_week": "kg/person/week",
    "productive_years": "a", "regrowth_interval_days": "d", "succession_interval_days": "d", "plant_spacing_m": "m",
    ATTR_HARVEST_MONTHS: "month", ATTR_SUITABLE_MONTHS: "month",
}  # fmt: skip


def _interval(crop_id: str, rule: CareRule, sourced: dict[str, FieldOrigin]) -> tuple[float | None, str | None]:
    """The interval that applies to a care rule: own, sourced registry value (registry rules only) or developer default."""
    registry = sourced.get(rule.key) if rule.source_id else None
    return care_interval(crop_id, rule, registry.value if registry is not None else None)


def _source_fields(sources: dict[str, Source], source_id: str | None) -> dict[str, Any]:
    """What the library shows of the source of a trait or rule (name, link, licence)."""
    source = sources.get(source_id or "")
    return {
        "source": source.name if source else source_id, "url": source.url if source else "",
        "license_status": source.license_status.value if source else "", "license_note": source.license_note if source else "",
    }  # fmt: skip


def _trait_row(trait: CropTrait, sources: dict[str, Source]) -> dict[str, Any]:
    return {
        "kind": trait.kind.value, "value": trait.value, "rating": trait.rating.value if trait.rating else None, "variety": trait.variety,
        "scope": trait.scope, "growth_forms": [str(f) for f in trait.growth_forms], "evidence_level": trait.evidence_level.value,
        "note": trait.note, **_source_fields(sources, trait.source_id),
    }  # fmt: skip


def _crop_note(repo: Repository, crop_id: str, variety_id: str | None) -> PersonalCropNote | None:
    return next(
        (n for n in repo.list(PersonalCropNote) if isinstance(n, PersonalCropNote) and n.crop_id == crop_id and n.variety == variety_id),
        None,
    )


async def _async_crop_details(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """One crop of the library with every value, its origin (own, registry with sources, unknown) and the notes."""
    repo = _global(hass).repository
    crop = _resolve(repo, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    variety = _resolve_variety(hass, crop, call.data.get(ATTR_VARIETY))
    effective = effective_crop(repo, crop, variety)
    origins = effective.origins
    values = []
    for field in (*CROP_VALUE_FIELDS, ATTR_HARVEST_MONTHS, ATTR_SUITABLE_MONTHS):
        if field in (ATTR_HARVEST_MONTHS, ATTR_SUITABLE_MONTHS):
            months = list(getattr(effective.crop.seasonal, field))
            origin = origins.get(f"seasonal.{field}")
            if origin is None and months:  # suitable months come only from the user
                origin = FieldOrigin(field, "own", months)
            value: Any = months or None
        else:
            origin = origins.get(field)
            value = getattr(effective.crop, field)
        values.append(
            {
                "field": field, "value": value, "unit": _CROP_VALUE_UNITS[field],
                "origin": origin.origin if origin else None, "registry": _origin_row(origin),
                # A registry value limited to other flowering types leaves the field unknown (developer decision 36).
                "limited_to": list(effective.restricted.get(field, ())),
            }
        )  # fmt: skip
    sources = {s.id: s for s in repo.list(Source) if isinstance(s, Source)}
    picked: dict[str, list[str]] = {}
    chosen = []
    for value in registry_values_of(repo, crop.id):
        for sv_id in value.source_value_ids:
            picked.setdefault(sv_id, []).append(value.id)
        refs = [source_ref(sv, sources.get(sv.source_id or "")) for sv in repo.list(SourceValue) if sv.id in value.source_value_ids]  # type: ignore[union-attr]
        chosen.append(
            {
                "id": value.id, "quantity": value.quantity.value, "minimum": value.minimum, "maximum": value.maximum, "unit": value.unit,
                "growing_method": value.growing_method, "rationale": value.rationale, "sources": [_source_row(r) for r in refs],
                "variety_id": value.variety_id, "flowering_types": [str(t) for t in value.flowering_types],
                "phase_id": value.phase_id, "care_rule": value.care_rule,
            }
        )  # fmt: skip
    computed = check_marks_of(repo)
    source_values = [
        {**_source_row(source_ref(sv, sources.get(sv.source_id or ""))), "quantity": sv.quantity.value, "picked_by": picked.get(sv.id, []),
         "care_rule": sv.care_rule, "stage": sv.stage, "confidence": sv.confidence,
         # stage B2: the marks the register checker computed at its last run (kept beside the value, never merged with ``marks``)
         "checker_marks": list(computed.marks.get(sv.id, ())) if computed is not None else []}
        for sv in repo.list(SourceValue)
        if isinstance(sv, SourceValue) and sv.crop_id == crop.id
    ]  # fmt: skip
    by_id = {sv.id: sv for sv in repo.list(SourceValue) if isinstance(sv, SourceValue) and sv.crop_id == crop.id}
    # Stage B2: the values per growth stage (pH, EC, light, temperatures) with their origin; never approval targets.
    stage_rows = [
        {**row.as_dict(), "sources": sorted({source_ref(by_id[s], sources.get(by_id[s].source_id or "")).name for s in row.source_value_ids if s in by_id})}
        for row in stage_table(repo, crop, variety)
    ]  # fmt: skip
    note = _crop_note(repo, crop.id, None)
    phase_origin = origins.get("phases")
    sourced = care_intervals(repo, crop, variety)
    return {
        "crop": {
            "id": crop.id, "name": crop.name, "scientific_name": crop.scientific_name,
            "former_scientific_names": list(crop.former_scientific_names), "common_names_de": list(crop.common_names_de),
            "common_names_en": list(crop.common_names_en), "group": crop.group.value if crop.group else None,
            "from_registry": crop.from_registry, "registry_note": crop.registry_note,
            "category": crop.category, "harvest_mode": crop.harvest_mode.value if crop.harvest_mode else None,
            "light_class": crop.light_class.value if crop.light_class else None,
            "user_name_de": crop.user_name_de, "user_name_en": crop.user_name_en,
            "user_propagation_days": crop.user_propagation_days,
            "user_propagation_reference": crop.user_propagation_reference.value if crop.user_propagation_reference else None,
            "provenance": {k: v.note or "user" for k, v in crop.provenance.items() if k in _USER_FIELDS},
            "climate": _climate_rows(repo, crop),  # stage B2: own climate values beside those in use
        },
        "variety_id": variety.id if variety else None,
        "values": values,
        "phases": [
            {"name": p.name, "key": p.key or None, "duration_days": p.duration_days, "time_reference": p.time_reference.value}
            for p in effective.crop.phases
        ],
        "phases_origin": phase_origin.origin if phase_origin else None,
        "phases_own": bool(crop.phases),  # stage PR: only own phases can change their time reference
        "phases_registry": _origin_row(phase_origin),
        "care_rules": [
            {
                "key": r.key, "text": r.text, "interval_days": r.interval_days, "note": r.note, "own": not r.source_id,
                "source": sources[r.source_id].name if r.source_id in sources else None,
                "url": sources[r.source_id].url if r.source_id in sources else "",
                # The interval that applies: the rule's own, else a sourced registry interval (stage R-int), else the developer
                # default (developer decision 35); "interval_registry" names the registry value and its sources.
                "effective_interval_days": _interval(crop.id, r, sourced)[0], "interval_origin": _interval(crop.id, r, sourced)[1],
                "interval_registry": _origin_row(sourced.get(r.key)) if r.source_id and r.interval_days is None else None,
                "growth_forms": [str(f) for f in r.growth_forms],
            }
            for r in crop.care_rules
        ],
        # stage R-int: categorical facts with their sources (for a variety: the crop-wide ones that fit it and its own) and
        # the values that depend on the growing system (plants per slot)
        "traits": [_trait_row(t, sources) for t in (traits_for(crop, variety) if variety else crop.traits)],
        "system_values": [
            {"quantity": "plants_per_slot", "system": system, "value": origin.value, "registry": _origin_row(origin)}
            for system, origin in sorted(system_values(repo, crop, variety).items())
        ],
        "registry_values": chosen,
        "source_values": source_values,
        "stage_values": stage_rows,
        "register_check": marks_row(computed, loaded_version(repo)),
        "note": {"id": note.id, "text": note.text} if note else None,
        # Stage A1: register values are a proposal here; an approval is made per circuit or light zone, crop and phase.
        "control_approval": register_coverage().as_dict(),
    }  # fmt: skip


async def _async_set_crop_values(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Set or clear own crop values field by field; a cleared field falls back to the registry value (or unknown)."""
    global_data = _global(hass)
    crop = _resolve(global_data.repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    given = {key: call.data[key] for key in _CROP_VALUE_KEYS if key in call.data}
    cleared = list(dict.fromkeys(call.data.get(ATTR_CLEAR, [])))
    if not given and not cleared:
        raise _service_error("crop_values_missing", crop=crop.name)
    if both := sorted(set(given) & set(cleared)):
        raise _service_error("crop_value_set_and_cleared", field=both[0])
    lists = (ATTR_HARVEST_MONTHS, ATTR_SUITABLE_MONTHS, ATTR_CARE_RULES)
    changes: dict[str, Any] = {key: value for key, value in given.items() if key not in lists}
    changes.update({key: None for key in cleared if key not in lists})
    seasonal = crop.seasonal
    for key in (ATTR_HARVEST_MONTHS, ATTR_SUITABLE_MONTHS):
        if key in given:
            seasonal = dataclasses.replace(seasonal, **{key: tuple(sorted(set(given[key])))})
        elif key in cleared:
            seasonal = dataclasses.replace(seasonal, **{key: ()})
    # Care rules: the registry rules (with a source) stay; the own rules are replaced or cleared and come after them, so
    # an own rule with the key of a registry rule is the one module F uses.
    registry_rules = tuple(r for r in crop.care_rules if r.source_id)
    if ATTR_CARE_RULES in given:
        keys = [item["key"].strip() for item in given[ATTR_CARE_RULES]]
        if len(set(keys)) != len(keys):
            raise _service_error("care_rule_key_duplicate", crop=crop.name)
        own = tuple(
            CareRule(key=item["key"].strip(), text=item[ATTR_TEXT].strip(), interval_days=item.get(ATTR_INTERVAL_DAYS))
            for item in given[ATTR_CARE_RULES]
        )
        changes["care_rules"] = (*registry_rules, *own)
    elif ATTR_CARE_RULES in cleared:
        changes["care_rules"] = registry_rules
    if "demand_per_person_per_week" in given:  # an own rule-of-thumb amount is in kg and has no source
        changes.update(demand_unit=DemandUnit.KG, demand_evidence_level=EvidenceLevel.UNSET)
    elif "demand_per_person_per_week" in cleared:
        changes.update(demand_unit=None, demand_evidence_level=EvidenceLevel.UNSET)
    updated = dataclasses.replace(crop, seasonal=seasonal, **changes)
    updated.validate()
    global_data.repository.update(updated)
    global_data.async_schedule_save()
    _refresh_entries(hass)  # care rules feed the care tasks of the own to-do lists
    return {"crop_id": crop.id, "set": sorted(given), "cleared": cleared}


async def _async_set_crop_note(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Store the own note of a crop (or of one of its varieties). Local only; an empty text archives the note."""
    global_data = _global(hass)
    repo = global_data.repository
    crop = _resolve(repo, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    variety = _variety_id(hass, crop, call.data.get(ATTR_VARIETY))
    text = call.data[ATTR_TEXT].strip()
    note = _crop_note(repo, crop.id, variety)
    if note is None and not text:
        return {"note_id": None, "archived": False}
    if note is None:
        note = repo.add(PersonalCropNote(name=crop.name, crop_id=crop.id, variety=variety, text=text))  # type: ignore[assignment]
    elif text:
        repo.update(dataclasses.replace(note, text=text))
    else:
        repo.archive(PersonalCropNote, note.id)  # history is kept
    global_data.async_schedule_save()
    return {"note_id": note.id, "archived": not text}  # type: ignore[union-attr]


async def _async_set_crop_phases(hass: HomeAssistant, call: ServiceCall) -> None:
    global_data = _global(hass)
    crop = _resolve(global_data.repository, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    phases = _phases_from(crop.phases, call.data[ATTR_PHASES])
    global_data.repository.update(dataclasses.replace(crop, phases=phases))  # replaces the whole phase list
    global_data.async_schedule_save()

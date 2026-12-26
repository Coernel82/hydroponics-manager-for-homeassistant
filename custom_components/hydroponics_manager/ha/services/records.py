"""Records: archive a record created by mistake (never deleted), restore a hidden crop or variety, give a new name."""

import dataclasses

import probatio as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE, ENTRY_TYPE_HEAT_SYSTEM
from ...core.archive import ARCHIVE_KINDS, GLOBAL_ARCHIVE_KINDS, RESTORE_KINDS, archive_record, restore_record
from ...core.errors import NotFound, ValidationFailed
from ...core.model.common import Record
from ...core.model.container import Spot
from ...core.model.crops import Crop, CropVariety
from ...core.model.lighting import GrowLightType
from ...core.repository import Repository
from ..data import HydroponicsConfigEntry
from ..devices import async_rename_spot_device, async_sync_spot_devices
from .common import (
    _NAME,
    ATTR_CROP,
    ATTR_ENTRY_ID,
    ATTR_KIND,
    ATTR_NAME,
    ATTR_RECORD,
    UNIQUE_NAME_KINDS,
    _check_crop_name_free,
    _check_name_free,
    _commit,
    _crop_names,
    _get_entry,
    _get_loaded_entry,
    _entries,
    _global,
    _resolve,
    _resolve_container_type,
    _resolve_variety,
    _service_error,
)

#: Kinds whose name can be changed (demands, supply targets and sensor assignments are named after what they refer to).
RENAME_KINDS = tuple(k for k in ARCHIVE_KINDS if k not in ("demand", "supply_target", "sensor_assignment", "circuit_event", "reference_price", "harvest_use"))

ARCHIVE_RECORD_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_KIND): vol.In(list(ARCHIVE_KINDS)),
        vol.Required(ATTR_RECORD): _NAME,
        vol.Optional(ATTR_CROP): _NAME,
    }
)

#: Restore a hidden (archived) crop or variety of the library (developer decision 26).
RESTORE_RECORD_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_KIND): vol.In(list(RESTORE_KINDS)),
        vol.Required(ATTR_RECORD): _NAME,
        vol.Optional(ATTR_CROP): _NAME,
    }
)

RENAME_RECORD_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_KIND): vol.In(list(RENAME_KINDS)),
        vol.Required(ATTR_RECORD): _NAME,
        vol.Optional(ATTR_CROP): _NAME,
        vol.Required(ATTR_NAME): _NAME,
    }
)


def _archive_scope(hass: HomeAssistant, call: ServiceCall, kind: str) -> tuple[Repository, HydroponicsConfigEntry | None]:
    """The repository that holds records of ``kind`` and, for an entry kind, the entry."""
    if kind in GLOBAL_ARCHIVE_KINDS:
        return _global(hass).repository, None
    if not call.data.get(ATTR_ENTRY_ID):
        raise _service_error("entry_required", kind=kind)
    if kind == "sensor_assignment":  # a sensor of a heat system lives in its heat-system entry (developer decision 27)
        entry = _get_loaded_entry(hass, call.data[ATTR_ENTRY_ID])
        return entry.runtime_data.repository, entry
    heat = kind in ("collector_array", "heat_storage", "heat_consumer", "auxiliary_heater", "horizon_profile")
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_HEAT_SYSTEM if heat else ENTRY_TYPE_GREENHOUSE)
    return entry.runtime_data.repository, entry


def _find_record(hass: HomeAssistant, repo: Repository, kind: str, call: ServiceCall) -> Record:
    """The record of ``kind`` named by ``record`` (id or name); a variety can be narrowed down by its crop."""
    reference = call.data[ATTR_RECORD]
    cls = ARCHIVE_KINDS[kind]
    if kind == "crop":
        return _resolve(repo, Crop, reference, id_prefixes=("crop:",), names=_crop_names)
    if kind == "container_type":
        return _resolve_container_type(repo, reference)
    if kind == "grow_light_type":  # stage A1: a shipped type is named by its short id too (``generic`` for ``preset:...``)
        return _resolve(repo, GrowLightType, reference, id_prefixes=("preset:",))
    if kind == "variety" and call.data.get(ATTR_CROP):
        crop = _resolve(repo, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
        return _resolve_variety(hass, crop, reference)  # type: ignore[return-value]
    return _resolve(repo, cls, reference, id_prefixes=("variety:",) if kind == "variety" else ())


async def _async_archive_record(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Archive a record created by mistake (never deleted); refused while active records still use it.

    A global record (crop, variety, container type, fertilizer, recipe, demand, supply target, collector type) is checked
    against every entry; an entry record against its entry, the global store and every other entry (a heat consumer of
    a heat system can target a circuit of a greenhouse). So all entries must be loaded. Parts are archived along (slots
    of a spot, varieties of a crop, the control plan of a zone or light).
    """
    kind = call.data[ATTR_KIND]
    repo, entry = _archive_scope(hass, call, kind)
    record = _find_record(hass, repo, kind, call)
    global_data = _global(hass)
    others: list[Repository] = [] if entry is None else [global_data.repository]
    for other in _entries(hass):
        if entry is not None and other.entry_id == entry.entry_id:
            continue
        if other.state is not ConfigEntryState.LOADED:  # its records are not known: the check would be incomplete
            raise _service_error("entry_not_loaded", target=other.title)
        others.append(other.runtime_data.repository)
    archived = archive_record(kind, record.id, repo, others, dt_util.utcnow())
    if entry is None:
        global_data.async_schedule_save()
    else:
        if kind == "spot":
            async_sync_spot_devices(hass, entry)  # an archived spot loses its device
        _commit(hass, entry)
    return {"kind": kind, "id": record.id, "archived": [{"kind": type(r).__name__, "id": r.id} for r in archived]}


def _check_variety_name_free(repo: Repository, variety: CropVariety, name: str) -> None:
    """Refuse a variety name another active variety of the same crop has."""
    siblings = [v for v in repo.list(CropVariety) if isinstance(v, CropVariety) and v.crop_id == variety.crop_id]
    if any(v.id != variety.id and v.name.casefold() == name.casefold() for v in siblings):
        crop = repo.get(Crop, variety.crop_id)
        raise ValidationFailed("variety_exists", variety=name, crop=crop.name)


async def _async_restore_record(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Show a hidden crop or variety of the library again (developer decision 26: hiding archives it for the user).

    A crop comes back with the varieties that were hidden together with it; a variety needs its crop to be shown. The
    names must still be free (another crop may have taken the name meanwhile).
    """
    kind = call.data[ATTR_KIND]
    repo = _global(hass).repository
    reference = call.data[ATTR_RECORD]
    if kind == "crop":
        record = _resolve_archived(repo, Crop, reference, ("crop:",), _crop_names)
        _check_crop_name_free(repo, record.name, own_id=record.id)
    else:
        candidates = [v for v in repo.list(CropVariety, include_archived=True) if isinstance(v, CropVariety)]
        if call.data.get(ATTR_CROP):
            crop = _resolve_archived(repo, Crop, call.data[ATTR_CROP], ("crop:",), _crop_names)
            candidates = [v for v in candidates if v.crop_id == crop.id]
        record = _pick(candidates, reference, "CropVariety", ("variety:",))
        _check_variety_name_free(repo, record, record.name)  # type: ignore[arg-type]
    restored = restore_record(kind, record.id, repo)
    _global(hass).async_schedule_save()
    return {"kind": kind, "id": record.id, "restored": [{"kind": type(r).__name__, "id": r.id} for r in restored]}


def _resolve_archived(repo: Repository, cls: type[Record], reference: str, prefixes: tuple[str, ...], names) -> Record:  # noqa: ANN001
    """A record by id (with a known prefix) or name among active and archived ones; archived ones are preferred."""
    items = list(repo.list(cls, include_archived=True))
    return _pick(items, reference, cls.__name__, prefixes, names)


def _pick(items: list[Record], reference: str, kind: str, prefixes: tuple[str, ...], names=lambda r: (r.name,)) -> Record:  # noqa: ANN001
    by_id = {r.id: r for r in items}
    for candidate in (reference, *(prefix + reference for prefix in prefixes)):
        if candidate in by_id:
            return by_id[candidate]
    wanted = reference.casefold()
    matches = [r for r in items if wanted in {n.casefold() for n in names(r) if n}]
    hidden = [r for r in matches if r.archived]
    found = hidden or matches
    if len(found) > 1:
        raise ValidationFailed("ambiguous_reference", kind=kind, value=reference)
    if not found:
        raise NotFound("not_found", kind=kind, id=reference)
    return found[0]


async def _async_rename_record(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Give a record a new name. Crop names must stay unique (with the common names), variety names within their crop,
    and spots, circuits, light zones, grow lights and tanks within their entry (developer decision 22)."""
    kind = call.data[ATTR_KIND]
    repo, entry = _archive_scope(hass, call, kind)
    record = _find_record(hass, repo, kind, call)
    name = call.data[ATTR_NAME]
    if isinstance(record, Crop):
        _check_crop_name_free(repo, name, own_id=record.id)
    if isinstance(record, CropVariety):
        _check_variety_name_free(repo, record, name)
    if isinstance(record, (*UNIQUE_NAME_KINDS, GrowLightType)):  # stage A1: type names are unique as at their creation
        _check_name_free(repo, type(record), name, own_id=record.id)
    renamed = dataclasses.replace(record, name=name)
    repo.update(renamed)
    if entry is None:
        _global(hass).async_schedule_save()
    else:
        if isinstance(renamed, Spot):
            async_rename_spot_device(hass, entry, renamed)
        _commit(hass, entry)
    return {"kind": kind, "id": renamed.id, "name": renamed.name}

"""Period reports and the data export (stage RP).

``period_report`` (read-only) answers the report of a local calendar month or year of a greenhouse entry
(``core/reports.py``); it runs in the world of the call, so with the demo on it reports the demo world. It is not tied to
a module switch: it reads the stored records of several modules, like the overview.

``export_data`` writes the complete store of an entry and the global store (the user's records; the shipped built-ins
follow the software) as one JSON file into the export directory (``EXPORT_DIR_NAME``, the same one ``async_remove_entry``
writes to) and answers the path and the size. Secret-like keys (the InfluxDB token and URL and the other keys diagnostics
redact) are left out of the entry data, the options and the stores, and their names are listed in the file and the answer.
With the demo on for the entry the export is refused (developer decision, stage RP): the demo is never stored, and an
export must never be mistaken for real data; switching the demo off exports the real data.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from ...const import ENTRY_TYPE_GREENHOUSE, EXPORT_DIR_NAME
from ...core.reports import period_report
from ...core.serde import to_dict
from ...diagnostics import TO_REDACT
from ..light_control import create_log_archive_store
from ..world import current as _current_world
from .common import (
    _MONTH,
    ATTR_ENTRY_ID,
    ATTR_MONTH,
    ATTR_YEAR,
    _get_entry,
    _get_loaded_entry,
    _global,
    _greenhouse_id,
    _module_context,
    _service_error,
    _site,
    history_source_for_finance,
)

PERIOD_REPORT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_YEAR): vol.All(vol.Coerce(int), vol.Range(min=1900, max=2200)),
        vol.Optional(ATTR_MONTH): _MONTH,
    }
)
EXPORT_DATA_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})

#: Format name of the export file (read by people and tools; the stores inside carry their own schema version).
EXPORT_FORMAT = "hydroponics_manager.export"


def _section(result: Any) -> dict[str, Any]:
    return {
        "status": result.status.value,
        "value": to_dict(result.value),
        "assumptions": list(result.assumptions),
        "causes": list(result.causes),
    }


async def _async_period_report(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The report of a month (``month`` given) or a year of a greenhouse entry; every section with its own status."""
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    zone = (await _site(hass, entry))[3]
    context = _module_context(hass, entry)
    source = history_source_for_finance(hass, entry)  # stage FIN: the finance section prices the energy by the history
    if source.available:
        context.interfaces.time_series_source = source
    now = dt_util.utcnow()
    report = await source.async_run(
        lambda: period_report(context, _greenhouse_id(entry), call.data[ATTR_YEAR], call.data.get(ATTR_MONTH), zone, now)
    )
    return source.apply({
        "entry_id": entry.entry_id,
        "title": entry.title,
        "period": to_dict(report.period),
        "time_zone": str(zone),
        "notes": list(report.notes),
        "order": list(report.sections),
        "sections": {name: _section(result) for name, result in report.sections.items()},
    })


def _without_secrets(value: Any, removed: set[str]) -> Any:
    """A copy without the secret-like keys (``TO_REDACT`` of diagnostics), at any depth; their names go into ``removed``."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in TO_REDACT:
                removed.add(str(key))
                continue
            out[key] = _without_secrets(item, removed)
        return out
    if isinstance(value, list | tuple):
        return [_without_secrets(item, removed) for item in value]
    return value


def _write(path: Path, payload: dict[str, Any]) -> int:
    """Write the export file (runs in an executor job) and return its size in bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return path.stat().st_size


async def _async_export_data(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Write the store of an entry and the global store as one JSON file; answer the path and the size."""
    if _current_world() is not None:
        raise _service_error("demo_export_refused")
    entry = _get_loaded_entry(hass, call.data[ATTR_ENTRY_ID])
    data = entry.runtime_data
    now: datetime = dt_util.utcnow()
    try:
        archived_log = await create_log_archive_store(hass, entry.entry_id).async_load()
    except (HomeAssistantError, OSError, ValueError) as err:
        raise _service_error("export_failed", detail=str(err)) from err
    removed: set[str] = set()
    store = _without_secrets(data.document(), removed)
    global_store = _without_secrets(_global(hass).document(), removed)
    payload: dict[str, Any] = {
        "format": EXPORT_FORMAT,
        "exported_at": now.isoformat(),
        "entry": {
            "entry_id": entry.entry_id,
            "title": entry.title,
            "entry_type": data.entry_type,
            "data": _without_secrets(dict(entry.data), removed),
            "options": _without_secrets(dict(entry.options), removed),
        },
        "store": store,
        "global_store": global_store,
    }
    if archived_log is not None:
        payload["light_switch_log_archive"] = _without_secrets(archived_log, removed)
    payload["removed_keys"] = sorted(removed)
    path = Path(hass.config.path(EXPORT_DIR_NAME)) / f"{slugify(entry.title) or 'entry'}_{entry.entry_id}_export_{now:%Y%m%dT%H%M%SZ}.json"
    try:
        size = await hass.async_add_executor_job(_write, path, payload)
    except (OSError, TypeError, ValueError) as err:
        raise _service_error("export_failed", detail=str(err)) from err
    return {
        "entry_id": entry.entry_id,
        "path": str(path),
        "size_bytes": size,
        "exported_at": now.isoformat(),
        "removed_keys": sorted(removed),
        "record_counts": {
            "store": sum(len(items) for items in store.get("records", {}).values()),
            "global_store": sum(len(items) for items in global_store.get("records", {}).values()),
        },
    }

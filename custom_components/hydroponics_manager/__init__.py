"""Hydroponics Manager: Home Assistant integration (walking skeleton).

The pure core (data model, repository, slot generator, module dummies) lives in ``core/`` and has no Home Assistant
dependency. Everything that imports Home Assistant lives here and in ``ha/``.

Structure: ``async_setup`` loads the global store and registers the services and the sidebar panel once;
``async_setup_entry`` loads the store of one greenhouse or heat-system entry, removes the entities of switched-off
modules, forwards the sensor, binary sensor and to-do platforms and, for a greenhouse, starts the scheduler of the
automatic reminders (opt-in, see ``ha/automation.py``).
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import slugify

from .const import (
    CONF_COMPASS_ANGLE,
    CONF_DEMO_MODE,
    CONF_DEPTH,
    CONF_ENTRY_TYPE,
    CONF_INFLUXDB_WRITE,
    CONF_WIDTH,
    DOMAIN,
    ENTRY_TYPE_GREENHOUSE,
    ENTRY_TYPES,
    EXPORT_DIR_NAME,
    LOGGER,
    OPTION_MODULE_PREFIX,
    PLATFORMS,
    simulation_mode_on,
)
from .core.mixing_rules import load_mixing_rules
from .core.model.greenhouse import Greenhouse
from .core.model.heat import HeatSystem
from .core.planting_plan import revert_auto_started
from .core.price_index import index_mapping
from .core.repository import ENTRY_KINDS
from .core.texts import localized
from .ha.automation import async_setup_actions, async_setup_scheduler
from .ha.data import EntryData, HydroponicsConfigEntry
from .ha.devices import async_ensure_entry_device, async_sync_spot_devices
from .ha.entities import async_remove_switched_off_entities
from .ha.influx import influx_from_options
from .ha.influx_write import InfluxWriter, create_written_store
from .ha.emhass import async_setup_emhass
from .ha.heater_control import async_setup_heater_control, create_heater_log_archive_store
from .ha.light_control import async_setup_light_control, create_log_archive_store
from .ha.operating_hours import async_setup_operating_hours
from .ha.migrations import async_move_heat_sensor_assignments, async_strip_demo_records
from .ha.panel import async_register_panel
from .ha.services import async_register_services
from .ha.store import STORAGE_LOAD_ERRORS, async_load_global, async_load_repository, create_entry_store
from .ha.world import async_build_world

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Load the global store, register the services and the sidebar panel (once, not per entry)."""
    # Stage W3-C2: demo records of earlier versions leave the real stores (the demo is a separate world now). Idempotent.
    try:
        await async_strip_demo_records(hass)
    except Exception:  # noqa: BLE001 - the integration must start; the records are moved at the next start
        LOGGER.exception("The demo records of earlier versions could not be removed from the real data")
    try:
        hass.data[DOMAIN] = await async_load_global(hass)
    except STORAGE_LOAD_ERRORS as error:
        LOGGER.error("The global store cannot be read, the integration is not set up (data is left untouched): %s", error)
        return False
    await hass.async_add_executor_job(localized.load)  # the German texts of the background messages (blocking file read)
    # Cached data files that actions read on the event loop: fill the caches before any action can run.
    await hass.async_add_executor_job(load_mixing_rules)
    await hass.async_add_executor_job(index_mapping)
    async_register_services(hass)
    async_setup_actions(hass)  # "done" button of reminder notifications (companion app)
    # Stage MCP: the tools for AI clients (served by Home Assistant's MCP server). Imported here and guarded: an LLM
    # helper of Home Assistant that changed must never stop the integration.
    try:
        from .ha.llm_api import async_register_llm_api  # noqa: PLC0415

        async_register_llm_api(hass)
    except Exception:  # noqa: BLE001
        LOGGER.exception("The AI tools (LLM API for the MCP server) could not be registered")
    try:
        await async_register_panel(hass)
    except (ValueError, RuntimeError, OSError):
        LOGGER.exception("The sidebar panel could not be registered")
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> bool:
    """Migrate the entry. 1.1 -> 1.2: the module toggles were never read before 1.2 and the form defaulted them to off;
    they are dropped, so every module is on (a missing toggle means on) and nothing changes for the user."""
    if entry.version > 1:
        return False  # written by a newer version
    if entry.version == 1 and entry.minor_version < 2:  # noqa: PLR2004
        options = {key: value for key, value in entry.options.items() if not key.startswith(OPTION_MODULE_PREFIX)}
        hass.config_entries.async_update_entry(entry, options=options, minor_version=2)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> bool:
    """Set up a greenhouse or heat-system entry."""
    entry_type = entry.data.get(CONF_ENTRY_TYPE)
    if entry_type not in ENTRY_TYPES:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="unknown_entry_type",
            translation_placeholders={"entry_type": str(entry_type)},
        )
    store = create_entry_store(hass, entry.entry_id)
    try:
        repository = await async_load_repository(store, ENTRY_KINDS)
    except STORAGE_LOAD_ERRORS as error:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="storage_unreadable",
            translation_placeholders={"error": str(error)},
        ) from error

    data = EntryData(entry_type=entry_type, store=store, repository=repository)
    if entry_type == ENTRY_TYPE_GREENHOUSE:
        data.influx = influx_from_options(hass, entry.options)  # stage W3-E: None until the options name InfluxDB
        if data.influx is not None:  # stage IW: the writer exists but sends nothing unless the opt-in switch is on (default off)
            data.influx_writer = InfluxWriter(
                hass, data.influx, enabled=bool(entry.options.get(CONF_INFLUXDB_WRITE, False)),
                store=create_written_store(hass, entry.entry_id),  # stage Q: last written fingerprints, written only on change
                entry_id=entry.entry_id, simulation=lambda: simulation_mode_on(entry.options),  # stage C2: the modules' sink
            )
    _ensure_primary_record(entry, data)
    if entry_type == ENTRY_TYPE_GREENHOUSE and revert_auto_started(repository):
        # Migration of stage D1 (owner decision 2026-10-26): plantings that 0.1.34 flipped to active by itself wait
        # for the user's confirmation of their start again; the automatic start event is archived, never deleted.
        data.async_schedule_save()
    entry.runtime_data = data
    # Migration of stage D3 (developer decision 27): sensors of a heat system move from a greenhouse entry into their
    # heat-system entry once both are known (the original is archived, never deleted).
    async_move_heat_sensor_assignments(hass, entry)

    if entry_type == ENTRY_TYPE_GREENHOUSE and entry.data.get(CONF_DEMO_MODE):
        # Stage W3-C2: the demo was on before the restart; its world is built fresh (it is never stored).
        try:
            data.demo = await async_build_world(hass, entry, hass.data[DOMAIN].builtin_snapshot)
        except Exception:  # noqa: BLE001 - the real data must load even if the demo cannot be built
            LOGGER.exception("The demo of %s could not be built; the real data is shown", entry.title)

    async_ensure_entry_device(hass, entry)
    async_sync_spot_devices(hass, entry)
    # Developer decision 21: the entities of a switched-off module disappear (the options flow reloads the entry).
    async_remove_switched_off_entities(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if entry_type == ENTRY_TYPE_GREENHOUSE:
        async_setup_scheduler(hass, entry)  # automatic reminders: does nothing until the user switches delivery on
        async_setup_operating_hours(hass, entry)  # stage LR: reads the lamp states, never switches anything
        async_setup_light_control(hass, entry)  # stage LC: the only executor; does nothing while the release is off (default)
        async_setup_emhass(hass, entry)  # stage E1: the load each light zone offers to EMHASS (read only, never calls EMHASS)
        async_setup_heater_control(hass, entry)  # stage E2: the heater executor; does nothing while its release is off (default)
    return True


def _ensure_primary_record(entry: HydroponicsConfigEntry, data: EntryData) -> None:
    """Create the Greenhouse (or HeatSystem) record on first setup of the entry."""
    if data.entry_type == ENTRY_TYPE_GREENHOUSE:
        existing = data.repository.list(Greenhouse, include_archived=True)
        if existing:
            data.greenhouse_id = existing[0].id
            return
        width = float(entry.data.get(CONF_WIDTH, 0.0))
        depth = float(entry.data.get(CONF_DEPTH, 0.0))
        greenhouse = Greenhouse(
            name=entry.title,
            compass_angle=float(entry.data.get(CONF_COMPASS_ANGLE, 0.0)),
            floor_plan=((0.0, 0.0), (width, 0.0), (width, depth), (0.0, depth)),
        )
        data.repository.add(greenhouse)
        data.greenhouse_id = greenhouse.id
    else:
        existing_systems = data.repository.list(HeatSystem, include_archived=True)
        if existing_systems:
            data.heat_system_id = existing_systems[0].id
            return
        heat_system = HeatSystem(name=entry.title)
        data.repository.add(heat_system)
        data.heat_system_id = heat_system.id
    data.async_schedule_save()


async def async_unload_entry(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> bool:
    """Unload the platforms and flush pending changes (a reload must not read stale data)."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        data = entry.runtime_data
        if data.flush_operating_hours is not None:
            data.flush_operating_hours()  # stage LR: the open on-period of the lamps counts before the save
        await data.store.async_save(data.document())
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> None:
    """Write an export of the entry data, then delete its store. Without a successful export nothing is deleted.

    Stage LC2: the log archive of the light control (older switch log lines, its own store) is part of the export and removed
    with the entry store; stage E2: the same for the log archive of the heater control.
    """
    store = create_entry_store(hass, entry.entry_id)
    log_archive = create_log_archive_store(hass, entry.entry_id)
    heater_archive = create_heater_log_archive_store(hass, entry.entry_id)
    try:
        stored = await store.async_load()
        archived_log = await log_archive.async_load()
        archived_heater_log = await heater_archive.async_load()
    except STORAGE_LOAD_ERRORS:
        LOGGER.exception("The data of %s cannot be read, so it is kept and not exported", entry.title)
        return
    if stored is not None or archived_log is not None or archived_heater_log is not None:
        now = datetime.now(UTC)
        path = Path(hass.config.path(EXPORT_DIR_NAME)) / (
            f"{slugify(entry.title) or 'entry'}_{entry.entry_id}_{now:%Y%m%dT%H%M%SZ}.json"
        )
        payload = {
            "exported_at": now.isoformat(),
            "entry": {"entry_id": entry.entry_id, "title": entry.title, "data": dict(entry.data)},
            "store": stored,
        }
        if archived_log is not None:
            payload["light_switch_log_archive"] = archived_log
        if archived_heater_log is not None:
            payload["heater_switch_log_archive"] = archived_heater_log
        try:
            await hass.async_add_executor_job(_write_export, path, payload)
        except OSError:
            LOGGER.exception("The export of %s could not be written, so its data is kept", entry.title)
            return
        LOGGER.info("Exported the data of %s to %s", entry.title, path)
    await store.async_remove()
    await log_archive.async_remove()
    await heater_archive.async_remove()
    await create_written_store(hass, entry.entry_id).async_remove()  # stage Q: fingerprints only, nothing to export


def _write_export(path: Path, payload: dict[str, Any]) -> None:
    """Write the export file (runs in an executor job)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

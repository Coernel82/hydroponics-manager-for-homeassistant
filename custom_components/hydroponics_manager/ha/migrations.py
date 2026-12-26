"""Migrations of stored data that need more than one config entry (Home Assistant glue only).

Stage D3, developer decision 27: a sensor assignment of a heat system lives in the store of its heat-system entry. Before
stage D3 it was stored in the greenhouse entry the call named; such assignments are moved when both entries are known.
The move itself is pure (``core/sensors.py``); this module finds the entries and saves them.

Stage W3-C2: the demo records earlier versions mixed into the real stores are removed once (``async_strip_demo_records``).
"""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_send

from ..const import CONF_ENTRY_TYPE, DOMAIN, ENTRY_TYPE_GREENHOUSE, LOGGER, STORE_KEY_GLOBAL, signal_entry_updated
from ..core.demo import strip_flagged
from ..core.errors import DomainError
from ..core.repository import Repository
from ..core.sensors import move_heat_assignments
from .data import HydroponicsConfigEntry
from .services.common import _resolve_heat_system
from .store import STORAGE_LOAD_ERRORS, create_entry_store, create_store


def async_move_heat_sensor_assignments(hass: HomeAssistant, current: HydroponicsConfigEntry) -> list[tuple[str, str]]:
    """Move the heat-system sensor assignments of the greenhouse entries into their heat-system entries.

    Runs at the setup of every entry: ``current`` is being set up (not marked loaded yet), the others count while they are
    loaded. An assignment whose heat system is not known now stays where it is and is moved at a later setup. Both stores
    of a move are saved; the entities of a loaded entry are told. Idempotent. Returns ``(assignment id, heat system id)``.
    """
    sources = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_GREENHOUSE
        and (entry.entry_id == current.entry_id or entry.state is ConfigEntryState.LOADED)
    ]
    sources = [current if e.entry_id == current.entry_id else e for e in sources]
    targets: dict[str, HydroponicsConfigEntry] = {}

    def resolve(reference: str) -> tuple[str, Repository] | None:
        try:
            entry, system_id = _resolve_heat_system(hass, reference, current)
        except (DomainError, ServiceValidationError):
            return None  # not known now: it stays and a later setup tries again
        targets[system_id] = entry
        return system_id, entry.runtime_data.repository

    handled: list[tuple[str, str]] = []
    for source in sources:
        moved = move_heat_assignments(source.runtime_data.repository, resolve)
        if not moved:
            continue
        handled += moved
        changed = [source, *(targets[system_id] for _assignment, system_id in moved)]
        for entry in {e.entry_id: e for e in changed}.values():
            entry.runtime_data.async_schedule_save()
            if entry.entry_id != current.entry_id:
                async_dispatcher_send(hass, signal_entry_updated(entry.entry_id))
        LOGGER.info("Moved %d heat-system sensor assignment(s) of %s into their heat-system entry", len(moved), source.title)
    return handled


async def async_strip_demo_records(hass: HomeAssistant) -> list[tuple[str, str, str, str]]:
    """Stage W3-C2: remove the demo records earlier versions kept in the real stores (they live in the demo world now).

    Runs once per start in ``async_setup``, before the global store and the entries are loaded. Reads the global store
    and the store of every config entry of the integration as stored documents and removes the records flagged ``demo``
    (``core.demo.strip_flagged``): unflagged records stay exactly as stored; a flagged record a real one still needs
    stays (unflagged). Idempotent: without flagged records nothing is written. If a store cannot be read nothing is
    changed (its references would not be known). Returns the removed records ``(store, kind, id, name)``.
    """
    stores = {STORE_KEY_GLOBAL: create_store(hass, STORE_KEY_GLOBAL)}
    for entry in hass.config_entries.async_entries(DOMAIN):
        stores[entry.entry_id] = create_entry_store(hass, entry.entry_id)
    documents = {}
    for name, store in stores.items():
        try:
            data = await store.async_load()
        except STORAGE_LOAD_ERRORS as error:
            LOGGER.warning("Demo records not moved out of the stored data: the store %s cannot be read (%s)", name, error)
            return []
        if data is not None:
            documents[name] = data
    changed, removed, kept = strip_flagged(documents)
    for name, document in changed.items():
        await stores[name].async_save(document)
    if removed:
        LOGGER.info(
            "Demo records of earlier versions removed from the real data (stage W3-C2, the demo is a separate world now): %s",
            ", ".join(f"{kind} {record_id} {name!r}" for _store, kind, record_id, name in removed),
        )
    if kept:
        LOGGER.info("Demo records kept as real data because real records use them: %s", ", ".join(f"{k} {i}" for _s, k, i, _n in kept))
    return removed

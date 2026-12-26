"""Entities of switched-off modules (developer decision 21): they are not created and leave the entity registry.

Which module an entity belongs to follows from its unique id: the irrigation watchdog sensors (``<entry>_irrigation_
watchdog_<circuit>``) belong to module G, the own to-do list (``<entry>_tasks``) to module F, the EMHASS load sensors (``<entry>_emhass_load_<zone>``,
stage E1) to module E, the EMHASS heater sensors (``<entry>_emhass_heater_<key>``, stage E2) to module L. The counts of slots and
active plantings and the module summary belong to module A (always on): planting stays possible with module B off,
and its growth-space check keeps protecting the data (decision 21). The options flow reloads the entry after a change,
so this runs with the new switches before the platforms add their entities.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from ..const import DOMAIN, module_enabled
from .data import HydroponicsConfigEntry


def entity_module(unique_id: str, entry_id: str) -> str | None:
    """The function module of an entity of the entry ``entry_id``, by its unique id; ``None`` = module A (always on)."""
    own = unique_id.removeprefix(f"{entry_id}_")
    if own == unique_id:
        return None  # not an entity of this entry's naming scheme
    if own.startswith("irrigation_watchdog_"):
        return "G"
    if own == "tasks":
        return "F"
    if own.startswith("emhass_load_"):
        return "E"  # stage E1: the EMHASS load sensor of a light zone
    if own.startswith("emhass_heater_"):
        return "L"  # stage E2: the EMHASS thermal load of an electric heater
    return None


@callback
def async_remove_switched_off_entities(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> list[str]:
    """Remove the registry entries of this entry's entities whose module is switched off; returns their entity ids."""
    registry = er.async_get(hass)
    removed = []
    for registered in er.async_entries_for_config_entry(registry, entry.entry_id):
        if registered.platform != DOMAIN:
            continue
        code = entity_module(registered.unique_id, entry.entry_id)
        if code is not None and not module_enabled(entry.options, code):
            registry.async_remove(registered.entity_id)
            removed.append(registered.entity_id)
    return removed

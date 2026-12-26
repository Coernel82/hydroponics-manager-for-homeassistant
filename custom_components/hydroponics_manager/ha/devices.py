"""Device registry helpers: one device per entry, one device per spot (below the entry device).

The entries of the demo world (stage W3-C2, ``ha/world.py``) have no devices: the helpers do nothing for them.
"""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntry, DeviceEntryType

from ..const import DOMAIN, MANUFACTURER
from ..core.model.container import Spot
from .data import HydroponicsConfigEntry


def async_ensure_entry_device(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> DeviceEntry:
    """Create (or update) the device of a config entry."""
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer=MANUFACTURER,
        entry_type=DeviceEntryType.SERVICE,
    )


def async_ensure_spot_device(hass: HomeAssistant, entry: HydroponicsConfigEntry, spot: Spot) -> DeviceEntry | None:
    """Create (or update) the device of a spot, linked below the entry device via ``via_device_id``."""
    if entry.runtime_data.is_demo:
        return None
    parent = async_ensure_entry_device(hass, entry)
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, spot.id)},
        name=spot.name,
        manufacturer=MANUFACTURER,
        via_device_id=parent.id,
    )


def async_rename_spot_device(hass: HomeAssistant, entry: HydroponicsConfigEntry, spot: Spot) -> None:
    """Give the device of a spot the new name of the spot (a name the user set in Home Assistant stays in front)."""
    if entry.runtime_data.is_demo:
        return
    registry = dr.async_get(hass)
    # looked up within the entry: async_get_device(identifiers=...) is deprecated (identifiers are unique per entry)
    device = registry.async_get_device_by_identifier((DOMAIN, spot.id), entry.entry_id)
    if device is not None:
        registry.async_update_device(device.id, name=spot.name)


def async_sync_spot_devices(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> None:
    """Make sure every non-archived spot of the entry has a device and an archived or deleted spot has none.

    An archived spot keeps its record; only its device is removed from this entry. Un-archiving the spot creates the
    device again. A spot that is gone from the store (the demo spot of earlier versions, removed by the migration of
    stage W3-C2) loses its device too.
    """
    if entry.runtime_data.is_demo:
        return
    registry = dr.async_get(hass)
    known = {s.id for s in entry.runtime_data.repository.list(Spot)} | {entry.entry_id}
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if any(domain == DOMAIN and value not in known for domain, value in device.identifiers):
            registry.async_remove_device(device.id)
    for record in entry.runtime_data.repository.list(Spot, include_archived=True):
        if not isinstance(record, Spot):
            continue
        if not record.archived:
            async_ensure_spot_device(hass, entry, record)
            continue
        device = registry.async_get_device_by_identifier((DOMAIN, record.id), entry.entry_id)
        if device is not None:  # owned by this entry only (a device belongs to one config entry)
            registry.async_remove_device(device.id)

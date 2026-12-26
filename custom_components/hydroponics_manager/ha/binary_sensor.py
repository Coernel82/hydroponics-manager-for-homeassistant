"""Binary sensor platform: one irrigation watchdog sensor (device class problem) per circuit with a watched valve.

"On" = at least one spot of the circuit had no water flow in its last valve cycle(s); "off" = every watched spot had
flow; unknown when a reading is missing (no recorder, sensor without data). The sensors read the recorder every
``WATCHDOG_SCAN_MIN`` minutes (developer default), read-only and independent of automatic delivery (developer decision
39), so users can build their own automations on them. They exist only while module G is on: with module G switched
off they are not created and leave the entity registry (developer decision 21, ``ha/entities.py``). Demo circuits get
no sensor.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from ..const import DOMAIN, ENTRY_TYPE_GREENHOUSE, module_enabled, signal_entry_updated
from ..core.automation_defaults import WATCHDOG_SCAN_MIN
from ..core.model.circuit import Circuit, PumpValve
from .automation import async_watchdog
from .data import EntryData, HydroponicsConfigEntry

PARALLEL_UPDATES = 1
SCAN_INTERVAL = timedelta(minutes=WATCHDOG_SCAN_MIN)


def watched_circuits(data: EntryData) -> list[Circuit]:
    """Non-demo circuits with at least one active, non-demo valve that has a flow check and spots."""
    repo = data.repository
    watched = {
        v.circuit_id
        for v in repo.list(PumpValve)
        if isinstance(v, PumpValve) and not v.demo and v.flow_check is not None and v.spot_ids
    }
    return [c for c in repo.list(Circuit) if isinstance(c, Circuit) and not c.demo and c.id in watched]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HydroponicsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a watchdog sensor per watched circuit now and whenever a valve makes another circuit watched (module G on)."""
    if entry.runtime_data.entry_type != ENTRY_TYPE_GREENHOUSE or not module_enabled(entry.options, "G"):
        return
    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = [c for c in watched_circuits(entry.runtime_data) if c.id not in known]
        known.update(c.id for c in new)
        if new:
            async_add_entities([IrrigationWatchdogSensor(entry, c) for c in new], update_before_add=False)

    add_new()
    entry.async_on_unload(async_dispatcher_connect(hass, signal_entry_updated(entry.entry_id), add_new))


class IrrigationWatchdogSensor(BinarySensorEntity):
    """Problem sensor of the irrigation watchdog of one circuit (module G)."""

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "irrigation_watchdog"

    def __init__(self, entry: HydroponicsConfigEntry, circuit: Circuit) -> None:
        """Initialize the sensor of ``circuit``."""
        self._entry = entry
        self._circuit_id = circuit.id
        self._attr_unique_id = f"{entry.entry_id}_irrigation_watchdog_{circuit.id}"
        self._attr_translation_placeholders = {"circuit": circuit.name}
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})
        self._attr_is_on = None
        self._spots: dict[str, Any] = {}

    @property
    def available(self) -> bool:
        """Unavailable once the circuit is archived or gone."""
        circuit = next((c for c in self._entry.runtime_data.repository.list(Circuit) if c.id == self._circuit_id), None)
        return circuit is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Entry, circuit and per spot the state and the count of missed cycles."""
        return {"entry_id": self._entry.entry_id, "circuit_id": self._circuit_id, "spots": self._spots}

    async def async_update(self) -> None:
        """Read the watchdog (shared and cached with the automatic reminders)."""
        findings = await async_watchdog(self.hass, self._entry, dt_util.utcnow())
        mine = {spot: result for (circuit, spot), result in (findings or {}).items() if circuit == self._circuit_id}
        self._spots = {
            spot: {
                "status": result.status.value,
                "flow_ok": result.value.flow_ok if result.value is not None else None,
                "missed_cycles": result.value.escalation_level if result.value is not None else None,
            }
            for spot, result in mine.items()
        }
        values = [r.value for r in mine.values() if r.value is not None]
        if not mine:
            self._attr_is_on = None
        elif any(not v.flow_ok for v in values):
            self._attr_is_on = True
        elif len(values) == len(mine):
            self._attr_is_on = False
        else:
            self._attr_is_on = None

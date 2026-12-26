"""Runtime data classes: the loaded global store and the data of one config entry."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback

from ..const import SAVE_DELAY
from ..core.repository import Repository

if TYPE_CHECKING:
    from .store import HydroponicsStore


@dataclass(slots=True)
class GlobalData:
    """Cross-entry data (register, presets, own crops, container types ...), kept in ``hass.data[DOMAIN]``.

    The repository holds the shipped built-ins (presets, offline registry) merged with the user records.
    ``builtin_snapshot`` remembers the unmodified shipped records so that only user records are written
    to disk; shipped data therefore follows software updates and user overrides survive them.

    The global data of a demo world (stage W3-C2, ``ha/world.py``) has no store (``store`` None, ``is_demo``): it is
    never saved.
    """

    store: "HydroponicsStore | None"
    repository: Repository
    builtin_snapshot: dict[str, dict[str, Any]]
    is_demo: bool = False

    def document(self) -> dict[str, Any]:
        """Return the document to persist: all records except the unmodified shipped ones."""
        document = self.repository.to_document()
        kept: dict[str, list[dict[str, Any]]] = {}
        for kind, items in document["records"].items():
            shipped = self.builtin_snapshot.get(kind, {})
            user_items = [item for item in items if shipped.get(item["id"]) != item]
            if user_items:
                kept[kind] = user_items
        document["records"] = kept
        return document

    @callback
    def async_schedule_save(self) -> None:
        """Save debounced (the demo world is never saved)."""
        if self.store is not None:
            self.store.async_delay_save(self.document, SAVE_DELAY)


@dataclass(slots=True)
class EntryData:
    """Runtime data of one greenhouse or heat-system entry (``entry.runtime_data``).

    ``repository`` is always the real data of the entry: the scheduler, the entities, the to-do list and the lock read
    it, also while the demo is on. ``demo`` is the demo world (``ha/world.py``) while the demo of this greenhouse is on.
    An entry of the demo world itself is an ``EntryData`` with ``is_demo`` set, no store (never saved) and ``demo``
    naming its world.
    """

    entry_type: str
    store: "HydroponicsStore | None"
    repository: Repository
    greenhouse_id: str | None = None
    heat_system_id: str | None = None
    #: In-memory state of the automatic reminders (last run, cached readings); see ``ha/automation.py``.
    automation: Any = None
    demo: Any = None
    is_demo: bool = False
    #: InfluxDB history client of a greenhouse entry (``ha/influx.py``; stage W3-E), None when not configured.
    influx: Any = None
    #: Writer of own calculated and forecast values (``ha/influx_write.py``; stage IW), None without InfluxDB options.
    influx_writer: Any = None
    #: Credits the open on-period of the grow lights to their operating hours (``ha/operating_hours.py``; stage LR); called
    #: before the data is saved on unload. ``None`` until the counter is set up.
    flush_operating_hours: Any = None
    #: The light control executor (``ha/light_control.py``; stage LC); ``None`` for a demo world. It acts only with the release on.
    light_control: Any = None
    #: Stage E1: the EMHASS offers of the light zones (``ha/emhass.py``): the controller and the newest offer per zone id
    #: (``core/emhass.ZoneLoad``). ``None`` for a demo world and until the first computation.
    emhass: Any = None
    emhass_offers: Any = None
    #: Stage E2: the thermal load of each electric heater with an EMHASS setting (key -> ``core/emhass_heater.HeaterThermal``), the
    #: cached night-cooling calibration behind the cooling constant (``(computed_at, Result | None, notes)``) and the heater control
    #: executor (``ha/heater_control.py``). ``None`` for a demo world and until the first computation.
    emhass_heaters: Any = None
    emhass_calibration: Any = None
    heater_control: Any = None

    def document(self) -> dict[str, Any]:
        """Return the document to persist."""
        return self.repository.to_document()

    @callback
    def async_schedule_save(self) -> None:
        """Save debounced (an entry of the demo world is never saved)."""
        if self.store is not None:
            self.store.async_delay_save(self.document, SAVE_DELAY)


type HydroponicsConfigEntry = ConfigEntry[EntryData]

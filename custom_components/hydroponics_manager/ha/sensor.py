"""Sensor platform: counts of slots and active plantings, the heat-system status, the module summary, (stage E1) the EMHASS
load of every light zone with an EMHASS setting and (stage E2) the EMHASS thermal load of every heater with an EMHASS setting."""

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from ..const import (
    DOMAIN,
    ENTRY_TYPE_GREENHOUSE,
    ENTRY_TYPE_HEAT_SYSTEM,
    module_enabled,
    signal_entry_updated,
)
from ..core.emhass import ZoneLoad
from ..core.emhass_heater import HeaterThermal, heater_sources
from ..core.model.circuit import MeasuredQuantity
from ..core.model.lighting import LightZone
from ..core.interfaces import Interfaces
from ..core.model.container import Slot
from ..core.model.heat import HeatSystem
from ..core.model.planting import Occupancy, Planting, PlantingStatus
from ..core.modules import ALL_MODULES, ModuleContext
from ..core.status import ResultStatus
from .data import EntryData, HydroponicsConfigEntry
from .emhass import (
    emhass_heaters,
    emhass_zones,
    greenhouse_of,
    heat_repositories,
    heater_assignment,
    heater_unique_id,
    load_unique_id,
    signal_emhass_updated,
    zone_assignment,
    zone_lights,
)

PARALLEL_UPDATES = 0


def count_slots(data: EntryData) -> int:
    """Number of non-archived slots."""
    return len(data.repository.list(Slot))


def count_active_plantings(data: EntryData) -> int:
    """Number of active plantings with an open (not ended, not archived) occupancy.

    A planned planting is not counted, also not after its planned start: it counts as started only once the user
    confirms the start (owner decision 2026-10-26, stage D1).
    """
    active = {p.id for p in data.repository.list(Planting) if isinstance(p, Planting) and p.status is PlantingStatus.ACTIVE}
    return len({
        occupancy.planting_id
        for occupancy in data.repository.list(Occupancy)
        if isinstance(occupancy, Occupancy) and occupancy.end is None and occupancy.planting_id in active
    })


def count_modules_not_implemented(data: EntryData) -> int:
    """Number of modules whose probe results are all NOT_IMPLEMENTED."""
    context = ModuleContext(repository=data.repository, interfaces=Interfaces())
    return sum(
        1
        for module_class in ALL_MODULES.values()
        if all(result.status is ResultStatus.NOT_IMPLEMENTED for result in module_class(context).probe().values())
    )


HEAT_STATUS_EMPTY = "empty"
HEAT_STATUS_CONFIGURED = "configured"


def heat_system_status(data: EntryData) -> str:
    """``configured`` once the heat system has at least one member (array, storage, consumer, heater), else ``empty``."""
    system = data.repository.get(HeatSystem, data.heat_system_id) if data.heat_system_id else None
    members = (
        (system.collector_array_ids + system.heat_storage_ids + system.heat_consumer_ids + system.auxiliary_heater_ids)
        if system
        else ()
    )
    return HEAT_STATUS_CONFIGURED if members else HEAT_STATUS_EMPTY


@dataclass(frozen=True, kw_only=True)
class HydroponicsSensorDescription(SensorEntityDescription):
    """Sensor description with the function that computes the state from the entry data."""

    value_fn: Callable[[EntryData], StateType]


GREENHOUSE_SENSORS: tuple[HydroponicsSensorDescription, ...] = (
    HydroponicsSensorDescription(
        key="slots",
        translation_key="slots",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=count_slots,
    ),
    HydroponicsSensorDescription(
        key="active_plantings",
        translation_key="active_plantings",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=count_active_plantings,
    ),
)

HEAT_SYSTEM_SENSORS: tuple[HydroponicsSensorDescription, ...] = (
    HydroponicsSensorDescription(
        key="status",
        translation_key="status",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.ENUM,
        options=[HEAT_STATUS_EMPTY, HEAT_STATUS_CONFIGURED],
        value_fn=heat_system_status,
    ),
)

COMMON_SENSORS: tuple[HydroponicsSensorDescription, ...] = (
    HydroponicsSensorDescription(
        key="modules_not_implemented",
        translation_key="modules_not_implemented",
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=count_modules_not_implemented,
    ),
)

_SENSORS_BY_ENTRY_TYPE = {
    ENTRY_TYPE_GREENHOUSE: GREENHOUSE_SENSORS,
    ENTRY_TYPE_HEAT_SYSTEM: HEAT_SYSTEM_SENSORS,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HydroponicsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of an entry."""
    descriptions = (*_SENSORS_BY_ENTRY_TYPE[entry.runtime_data.entry_type], *COMMON_SENSORS)
    async_add_entities(HydroponicsSensor(entry, description) for description in descriptions)
    data = entry.runtime_data
    if data.entry_type != ENTRY_TYPE_GREENHOUSE or data.is_demo:
        return
    lights = module_enabled(entry.options, "E")
    heaters = module_enabled(entry.options, "L")
    known: set[str] = set()
    known_heaters: set[str] = set()

    @callback
    def add_new() -> None:
        """Stage E1: a load sensor for every light zone that has (or gets) an EMHASS setting; stage E2: a heater sensor for every
        heater that has (or gets) one. Real data only."""
        if lights:
            new = [z for z in emhass_zones(data.repository) if z.id not in known and not z.demo]
            known.update(z.id for z in new)
            if new:
                async_add_entities([EmhassLoadSensor(entry, zone) for zone in new])
        if heaters:
            fresh = [key for key in emhass_heaters(entry) if key not in known_heaters]
            known_heaters.update(fresh)
            if fresh:
                names = {h.key: h.name for h in heater_sources(entry.entry_id, greenhouse_of(entry), heat_repositories(hass))[0]}
                async_add_entities([EmhassHeaterSensor(entry, key, names.get(key, key)) for key in fresh])

    add_new()
    entry.async_on_unload(async_dispatcher_connect(hass, signal_entry_updated(entry.entry_id), add_new))


class HydroponicsSensor(SensorEntity):
    """A sensor computed from the entry data. No polling: it updates on the dispatcher signal sent by the services."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    entity_description: HydroponicsSensorDescription

    def __init__(self, entry: HydroponicsConfigEntry, description: HydroponicsSensorDescription) -> None:
        """Initialize the sensor."""
        self.entity_description = description
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    async def async_added_to_hass(self) -> None:
        """Subscribe to data changes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, signal_entry_updated(self._entry.entry_id), self.async_write_ha_state)
        )

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Let the panel (no admin rights, no entry registry access) find the entry id of its service calls."""
        return {"entry_id": self._entry.entry_id, "entry_type": self._entry.runtime_data.entry_type}

    @property
    def native_value(self) -> StateType:
        """Return the computed state."""
        return self.entity_description.value_fn(self._entry.runtime_data)


class EmhassLoadSensor(SensorEntity):
    """Stage E1: the load a light zone offers to EMHASS now (state = whole operating hours; attributes for the automation).

    The values come from ``EntryData.emhass_offers`` (``ha/emhass.py``, computed every few minutes); unknown while no offer is
    known. The entity is unavailable while the zone has no EMHASS setting any more or is archived. Read only.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "emhass_load"
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_suggested_display_precision = 0
    #: The day details change every few minutes; they stay out of the recorder.
    _unrecorded_attributes = frozenset({"today", "tomorrow", "notes"})

    def __init__(self, entry: HydroponicsConfigEntry, zone: LightZone) -> None:
        """Initialize the sensor of ``zone``."""
        self._entry = entry
        self._zone_id = zone.id
        self._attr_unique_id = load_unique_id(entry.entry_id, zone.id)
        self._attr_translation_placeholders = {"zone": zone.name}
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    async def async_added_to_hass(self) -> None:
        """Subscribe to new offers and to data changes (a changed setting)."""
        await super().async_added_to_hass()
        for signal in (signal_emhass_updated(self._entry.entry_id), signal_entry_updated(self._entry.entry_id)):
            self.async_on_remove(async_dispatcher_connect(self.hass, signal, self.async_write_ha_state))

    def _zone(self) -> LightZone | None:
        return next((z for z in emhass_zones(self._entry.runtime_data.repository) if z.id == self._zone_id), None)

    def _offer(self) -> ZoneLoad | None:
        offers = self._entry.runtime_data.emhass_offers or {}
        return offers.get(self._zone_id)

    @property
    def available(self) -> bool:
        """Only while the zone exists and has an EMHASS setting."""
        return self._zone() is not None

    @property
    def native_value(self) -> StateType:
        """The whole hours to offer for the running or next window; unknown while the offer is not known."""
        offer = self._offer()
        if offer is None or not offer.usable or offer.current is None:
            return None
        return offer.current.hours

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """What the EMHASS automation reads: index, power, window, hours, status; the day details; the assigned sensors."""
        zone = self._zone()
        repo = self._entry.runtime_data.repository
        setting = zone.emhass if zone is not None else None
        plan = zone_assignment(repo, self._zone_id, MeasuredQuantity.EMHASS_PLAN)
        status = zone_assignment(repo, self._zone_id, MeasuredQuantity.EMHASS_STATUS)
        attributes: dict[str, object] = {
            "entry_id": self._entry.entry_id,
            "zone_id": self._zone_id,
            "load_index": setting.load_index if setting else None,
            "follow": setting.follow if setting else False,
            "single_constant": setting.single_constant if setting else None,
            "startup_penalty": setting.startup_penalty if setting else None,
            "plan_entity_id": plan.entity_id if plan else None,
            "status_entity_id": status.entity_id if status else None,
            "light_entity_ids": [g.entity_id for g in zone_lights(repo, zone) if g.entity_id] if zone is not None else [],
        }
        offer = self._offer()
        if offer is None:
            attributes.update({"status": "not_computed", "nominal_power_w": None, "hours": None, "window_start": None, "window_end": None})
            return attributes
        data = offer.as_dict()
        reason = data.pop("reason")
        attributes.update({key: value for key, value in data.items() if key not in ("zone_id", "name", "notes")})
        attributes["reason"] = str(reason) if reason is not None else None
        for day in ("today", "tomorrow"):
            details = dict(attributes[day])  # type: ignore[arg-type]
            details["notes"] = [str(n) for n in details.get("notes", [])]  # type: ignore[union-attr]
            attributes[day] = details
        attributes["notes"] = [str(n) for n in offer.notes]
        return attributes


class EmhassHeaterSensor(SensorEntity):
    """Stage E2: the thermal load an electric heater offers to EMHASS now (state = the minimum temperature in force, degC; the
    thermal parameters, the hourly band and the outdoor forecast as attributes for the automation).

    The values come from ``EntryData.emhass_heaters`` (``ha/emhass.py``, computed every few minutes); unknown while not known. The
    entity is unavailable while the heater has no EMHASS setting any more. Read only; never the demo world.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "emhass_heater"
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_suggested_display_precision = 1
    #: The hourly lists and the notes change every few minutes; they stay out of the recorder.
    _unrecorded_attributes = frozenset({"min_temperatures", "max_temperatures", "outdoor_temperature_forecast", "notes", "band", "inputs"})

    def __init__(self, entry: HydroponicsConfigEntry, key: str, name: str) -> None:
        """Initialize the sensor of the heat source ``key`` named ``name``."""
        self._entry = entry
        self._key = key
        self._attr_unique_id = heater_unique_id(entry.entry_id, key)
        self._attr_translation_placeholders = {"heater": name}
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    async def async_added_to_hass(self) -> None:
        """Subscribe to new computations and to data changes (a changed setting)."""
        await super().async_added_to_hass()
        for signal in (signal_emhass_updated(self._entry.entry_id), signal_entry_updated(self._entry.entry_id)):
            self.async_on_remove(async_dispatcher_connect(self.hass, signal, self.async_write_ha_state))

    def _thermal(self) -> HeaterThermal | None:
        return (self._entry.runtime_data.emhass_heaters or {}).get(self._key)

    @property
    def available(self) -> bool:
        """Only while the heater has an EMHASS setting."""
        return self._key in emhass_heaters(self._entry)

    @property
    def native_value(self) -> StateType:
        """The minimum temperature in force now (degC); unknown while not known."""
        thermal = self._thermal()
        return thermal.band.minimum if thermal is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """What the EMHASS automation reads: index, power, the thermal parameters, the band, the start temperature, the lists."""
        setting = emhass_heaters(self._entry).get(self._key)
        repo = self._entry.runtime_data.repository
        plan = heater_assignment(repo, self._key, MeasuredQuantity.EMHASS_PLAN)
        status = heater_assignment(repo, self._key, MeasuredQuantity.EMHASS_STATUS)
        attributes: dict[str, object] = {
            "entry_id": self._entry.entry_id,
            "heater_key": self._key,
            "load_index": setting.load_index if setting else None,
            "follow": setting.follow if setting else False,
            "control_entity_id": setting.control_entity_id if setting else None,
            "plan_entity_id": plan.entity_id if plan else None,
            "status_entity_id": status.entity_id if status else None,
            "sense": "heat",
        }
        thermal = self._thermal()
        if thermal is None:
            attributes.update({"status": "not_computed", "nominal_power_w": None, "heating_rate": None, "cooling_constant": None})
            return attributes
        data = thermal.as_dict()
        reason = data["reason"]
        attributes.update({
            "status": data["status"],
            "reason": str(reason) if reason is not None else None,
            "nominal_power_w": data["nominal_power_w"],
            "heating_rate": thermal.heating_rate.value,
            "heating_rate_origin": thermal.heating_rate.origin,
            "cooling_constant": thermal.cooling_constant.value,
            "cooling_constant_origin": thermal.cooling_constant.origin,
            "inputs": {"heating_rate": dict(thermal.heating_rate.inputs), "cooling_constant": dict(thermal.cooling_constant.inputs)},
            "start_temperature": thermal.start_temperature,
            "start_entity_id": thermal.start_entity_id,
            "start_origin": thermal.start_origin,
            "minimum": thermal.band.minimum,
            "maximum": thermal.band.maximum,
            "frost_floor": thermal.band.frost_floor,
            "band": {k: v for k, v in thermal.band.as_dict().items() if k != "notes"},
            "min_temperatures": data["min_temperatures"],
            "max_temperatures": data["max_temperatures"],
            "outdoor_temperature_forecast": data["outdoor_temperature_forecast"],
            "computed_at": data["computed_at"],
            "notes": [str(n) for n in (*thermal.notes, *thermal.band.notes, *thermal.heating_rate.notes, *thermal.cooling_constant.notes)],
        })  # fmt: skip
        return attributes

"""The integration loads: global catalog, entries, devices, panel, persistence, export on removal."""

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.const import (
    CARDS_MODULE_FILE,
    DATA_PANEL_REGISTERED,
    DOMAIN,
    EXPORT_DIR_NAME,
    PANEL_URL_PATH,
    STATIC_URL_PATH,
    STORE_KEY_ENTRY_PREFIX,
    STORE_KEY_GLOBAL,
)
from custom_components.hydroponics_manager.core import price_index
from custom_components.hydroponics_manager.core.mixing_rules import load_mixing_rules
from custom_components.hydroponics_manager.core.model.container import ContainerType
from custom_components.hydroponics_manager.core.model.crops import Crop
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.heat import HeatSystem
from custom_components.hydroponics_manager.ha.data import EntryData, GlobalData
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL, DATA_PANELS
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component


async def test_setup_reads_cached_data_files(hass: HomeAssistant) -> None:
    """Setup fills the data file caches in the executor, so no action reads these files on the event loop."""
    load_mixing_rules.cache_clear()
    price_index._data.cache_clear()  # noqa: SLF001
    assert await async_setup_component(hass, DOMAIN, {})
    assert load_mixing_rules.cache_info().currsize == 1
    assert price_index._data.cache_info().currsize == 1  # noqa: SLF001


async def test_greenhouse_entry_loads(hass: HomeAssistant, greenhouse: MockConfigEntry) -> None:
    """A greenhouse entry loads, creates its Greenhouse record and its device."""
    assert greenhouse.state is ConfigEntryState.LOADED
    data: EntryData = greenhouse.runtime_data
    record = data.repository.get(Greenhouse, data.greenhouse_id)
    assert record.compass_angle == 90.0
    assert record.floor_plan == ((0.0, 0.0), (6.0, 0.0), (6.0, 3.0), (0.0, 3.0))
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, greenhouse.entry_id)})
    assert device is not None
    assert device.name == "Test greenhouse"


async def test_heat_system_entry_loads(hass: HomeAssistant, heat_system: MockConfigEntry) -> None:
    """A heat-system entry loads as a stub with a HeatSystem record."""
    assert heat_system.state is ConfigEntryState.LOADED
    data: EntryData = heat_system.runtime_data
    assert data.greenhouse_id is None
    assert data.repository.get(HeatSystem, data.heat_system_id).name == "Test heat system"


async def test_global_catalog_has_presets_and_registry(hass: HomeAssistant, greenhouse: MockConfigEntry) -> None:
    """The global repository is pre-filled with the shipped presets and the offline registry."""
    global_data: GlobalData = hass.data[DOMAIN]
    assert global_data.repository.get(ContainerType, "preset:tower").name == "Tower"
    assert global_data.repository.get(Crop, "crop:lactuca_sativa").scientific_name == "Lactuca sativa"
    # Nothing but shipped data: nothing would be written to disk.
    assert global_data.document()["records"] == {}


async def test_panel_registered_once(
    hass: HomeAssistant, greenhouse: MockConfigEntry, heat_system: MockConfigEntry
) -> None:
    """The sidebar panel is registered once, even with several entries and after a reload."""
    assert hass.data[DATA_PANEL_REGISTERED] is True
    assert PANEL_URL_PATH in hass.data[DATA_PANELS]
    assert await hass.config_entries.async_reload(greenhouse.entry_id)
    await hass.async_block_till_done()
    assert PANEL_URL_PATH in hass.data[DATA_PANELS]


async def test_cards_module_loaded_as_extra_module_once(
    hass: HomeAssistant, greenhouse: MockConfigEntry, heat_system: MockConfigEntry
) -> None:
    """Stage DB: the dashboard cards module is an extra frontend module (no manual resource), once, with the version."""
    wanted = [u for u in hass.data[DATA_EXTRA_MODULE_URL].urls if u.startswith(f"{STATIC_URL_PATH}/{CARDS_MODULE_FILE}")]
    assert len(wanted) == 1
    assert "?v=" in wanted[0]
    assert await hass.config_entries.async_reload(greenhouse.entry_id)
    await hass.async_block_till_done()
    again = [u for u in hass.data[DATA_EXTRA_MODULE_URL].urls if u.startswith(f"{STATIC_URL_PATH}/{CARDS_MODULE_FILE}")]
    assert again == wanted


async def test_user_records_only_in_global_store(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Callable[..., Awaitable[Any]]
) -> None:
    """Own records are persisted, unmodified shipped presets and registry crops are not."""
    await call_service("create_crop", {"name": "Bench basil", "scientific_name": "Ocimum basilicum"}, response=True)
    records = hass.data[DOMAIN].document()["records"]
    assert list(records) == ["Crop"]
    assert [crop["name"] for crop in records["Crop"]] == ["Bench basil"]


async def test_reload_keeps_entry_data(
    hass: HomeAssistant,
    greenhouse: MockConfigEntry,
    tower_type_id: str,
    call_service: Callable[..., Awaitable[Any]],
    mock_storage: dict[str, Any],
) -> None:
    """Unloading flushes the entry store, so a reload sees the spots again."""
    response = await call_service(
        "create_spot",
        {"entry_id": greenhouse.entry_id, "name": "Tower 1", "container_type": tower_type_id},
        response=True,
    )
    assert response["slot_count"] == 24
    assert await hass.config_entries.async_reload(greenhouse.entry_id)
    await hass.async_block_till_done()
    stored = mock_storage[f"{STORE_KEY_ENTRY_PREFIX}{greenhouse.entry_id}"]["data"]
    assert len(stored["records"]["Slot"]) == 24
    listed = await call_service("list_slots", {"entry_id": greenhouse.entry_id}, response=True)
    assert len(listed["slots"]) == 24


async def test_remove_entry_writes_export_and_deletes_store(
    hass: HomeAssistant,
    tmp_path: Path,
    greenhouse: MockConfigEntry,
    mock_storage: dict[str, Any],
) -> None:
    """Removing an entry first exports its data to a JSON file, then deletes its store."""
    hass.config.config_dir = str(tmp_path)
    key = f"{STORE_KEY_ENTRY_PREFIX}{greenhouse.entry_id}"
    assert await hass.config_entries.async_unload(greenhouse.entry_id)  # flushes the store
    assert key in mock_storage
    await hass.config_entries.async_remove(greenhouse.entry_id)
    await hass.async_block_till_done()
    exports = list((tmp_path / EXPORT_DIR_NAME).glob("*.json"))
    assert len(exports) == 1
    payload = json.loads(exports[0].read_text(encoding="utf-8"))
    assert payload["entry"]["entry_id"] == greenhouse.entry_id
    assert "Greenhouse" in payload["store"]["records"]
    assert key not in mock_storage
    assert STORE_KEY_GLOBAL not in mock_storage

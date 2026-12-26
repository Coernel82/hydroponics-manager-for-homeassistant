"""Config flow: the first step is a menu with both entry types; options flow with module toggles; entry migration."""

from custom_components.hydroponics_manager.config_flow import module_option_key, optional_module_codes
from custom_components.hydroponics_manager.const import (
    CONF_COMPASS_ANGLE,
    CONF_DEPTH,
    CONF_ENTRY_TYPE,
    CONF_SIMULATION_MODE,
    CONF_WIDTH,
    DOMAIN,
    ENTRY_TYPE_GREENHOUSE,
    ENTRY_TYPE_HEAT_SYSTEM,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType


async def _start(hass: HomeAssistant) -> dict:
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})


async def test_first_step_is_a_menu(hass: HomeAssistant) -> None:
    """The first step offers the greenhouse and the heat system."""
    result = await _start(hass)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "user"
    assert list(result["menu_options"]) == [ENTRY_TYPE_GREENHOUSE, ENTRY_TYPE_HEAT_SYSTEM]


async def test_create_greenhouse(hass: HomeAssistant) -> None:
    """The greenhouse form creates an entry with the rectangle and the compass angle."""
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "greenhouse"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "greenhouse"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"name": "My greenhouse", CONF_COMPASS_ANGLE: 360, CONF_WIDTH: 6, CONF_DEPTH: 3.5},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "My greenhouse"
    assert result["data"] == {
        CONF_ENTRY_TYPE: ENTRY_TYPE_GREENHOUSE,
        CONF_COMPASS_ANGLE: 0.0,  # 360 is normalised to 0
        CONF_WIDTH: 6.0,
        CONF_DEPTH: 3.5,
    }
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id


async def test_create_heat_system_stub(hass: HomeAssistant) -> None:
    """The heat-system form only asks for a name."""
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "heat_system"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "heat_system"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "Solar heat"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ENTRY_TYPE: ENTRY_TYPE_HEAT_SYSTEM}
    await hass.async_block_till_done()
    assert hass.config_entries.async_entries(DOMAIN)[0].state is ConfigEntryState.LOADED


async def test_empty_name_is_rejected(hass: HomeAssistant) -> None:
    """A blank name shows the form again with an error."""
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "heat_system"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "   "})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"name": "name_required"}


async def test_several_entries_have_distinct_unique_ids(hass: HomeAssistant) -> None:
    """Every created entry gets its own unique id, so several greenhouses can exist."""
    ids = set()
    for name in ("One", "Two"):
        result = await _start(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "heat_system"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": name})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        ids.add(result["result"].unique_id)
    assert len(ids) == 2


async def test_options_flow_module_toggles(hass: HomeAssistant, greenhouse: MockConfigEntry) -> None:
    """The options flow offers the simulation flag and one toggle per module B..M (A is always on)."""
    assert optional_module_codes() == list("BCDEFGHIJKLM")
    result = await hass.config_entries.options.async_init(greenhouse.entry_id)
    assert result["type"] is FlowResultType.MENU  # stage W3-E: modules or the InfluxDB history source
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "modules"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "modules"
    keys = {str(key) for key in result["data_schema"].schema}
    assert CONF_SIMULATION_MODE in keys
    assert {module_option_key(code) for code in "BCDEFGHIJKLM"} <= keys
    assert module_option_key("A") not in keys
    defaults = {str(key): key.default() for key in result["data_schema"].schema if str(key).startswith("module_")}
    assert set(defaults.values()) == {True}  # modules are on unless switched off

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SIMULATION_MODE: True, module_option_key("B"): True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert greenhouse.options[CONF_SIMULATION_MODE] is True
    assert greenhouse.options[module_option_key("B")] is True
    await hass.async_block_till_done()
    assert greenhouse.state is ConfigEntryState.LOADED


async def test_heat_system_options_have_no_simulation_flag(hass: HomeAssistant, heat_system: MockConfigEntry) -> None:
    """The simulation flag belongs to greenhouses only; a heat system has no InfluxDB step and opens the toggles directly."""
    result = await hass.config_entries.options.async_init(heat_system.entry_id)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "modules"
    keys = {str(key) for key in result["data_schema"].schema}
    assert CONF_SIMULATION_MODE not in keys


async def test_migration_drops_the_module_toggles_of_version_1_1(hass: HomeAssistant) -> None:
    """Before 1.2 the toggles were never read and defaulted to off; the migration drops them, so every module is on."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Old greenhouse",
        data={CONF_ENTRY_TYPE: ENTRY_TYPE_GREENHOUSE, CONF_COMPASS_ANGLE: 0.0, CONF_WIDTH: 4.0, CONF_DEPTH: 3.0},
        options={CONF_SIMULATION_MODE: False, module_option_key("B"): False, module_option_key("C"): False},
        version=1,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.minor_version == 2
    assert entry.options == {CONF_SIMULATION_MODE: False}

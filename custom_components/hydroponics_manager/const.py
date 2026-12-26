"""Constants of the Hydroponics Manager integration (Home Assistant layer)."""

import logging
from collections.abc import Mapping
from typing import Any, Final

from homeassistant.const import Platform

DOMAIN: Final = "hydroponics_manager"
LOGGER: Final = logging.getLogger(__package__)

PLATFORMS: Final = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.TODO]

# Config entry data / options keys.
CONF_ENTRY_TYPE: Final = "entry_type"
CONF_COMPASS_ANGLE: Final = "compass_angle"
CONF_WIDTH: Final = "width"
CONF_DEPTH: Final = "depth"
CONF_SIMULATION_MODE: Final = "simulation_mode"
#: In the entry data: the demo of this greenhouse is on (stage W3-C2); the demo world is built again at setup.
CONF_DEMO_MODE: Final = "demo_mode"
OPTION_MODULE_PREFIX: Final = "module_"
#: Stage LC: the release switch of the light control (option of a greenhouse entry). Missing or false = off: the executor then
#: switches nothing. Only the options flow changes it (with a confirmation); the integration itself never switches it on.
CONF_LIGHT_CONTROL_RELEASE: Final = "light_control_release"
#: Only a field of the options form (never stored): the tick that confirms switching the release on.
CONF_LIGHT_CONTROL_CONFIRM: Final = "light_control_confirm"
#: Stage E2: the release switch of the heater control (option of a greenhouse entry), separate from the light control's release so
#: that releasing the lamps never releases a heater. Missing or false = off. Only the options flow changes it (with a confirmation).
CONF_HEATER_CONTROL_RELEASE: Final = "heater_control_release"
#: Only a field of the options form (never stored): the tick that confirms switching the heater release on.
CONF_HEATER_CONTROL_CONFIRM: Final = "heater_control_confirm"
# Stage W3-E: InfluxDB 2 as history source (options of a greenhouse entry; the token only here, redacted in diagnostics).
CONF_INFLUXDB_URL: Final = "influxdb_url"
CONF_INFLUXDB_TOKEN: Final = "influxdb_token"
CONF_INFLUXDB_ORG: Final = "influxdb_org"
CONF_INFLUXDB_BUCKET: Final = "influxdb_bucket"
CONF_INFLUXDB_VERIFY_SSL: Final = "influxdb_verify_ssl"
#: Options flow field (not stored): remove the InfluxDB settings.
CONF_INFLUXDB_REMOVE: Final = "influxdb_remove"
#: Stage IW: opt-in switch (default OFF) for writing own calculated and forecast values with the fixed measurement prefix.
CONF_INFLUXDB_WRITE: Final = "influxdb_write"
INFLUXDB_OPTION_KEYS: Final = (
    CONF_INFLUXDB_URL, CONF_INFLUXDB_TOKEN, CONF_INFLUXDB_ORG, CONF_INFLUXDB_BUCKET, CONF_INFLUXDB_VERIFY_SSL,
    CONF_INFLUXDB_WRITE,
)  # fmt: skip

#: Stage FIN: the personal API token of GENESIS-Online (Destatis) for the consumer price index (option of a greenhouse entry;
#: only here, redacted in diagnostics and in the data export) and the table code to ask for (empty = the unverified candidate).
CONF_GENESIS_TOKEN: Final = "genesis_token"
CONF_GENESIS_TABLE: Final = "genesis_table"
#: Options flow field (not stored): remove the GENESIS settings.
CONF_GENESIS_REMOVE: Final = "genesis_remove"
GENESIS_OPTION_KEYS: Final = (CONF_GENESIS_TOKEN, CONF_GENESIS_TABLE)

ENTRY_TYPE_GREENHOUSE: Final = "greenhouse"
ENTRY_TYPE_HEAT_SYSTEM: Final = "heat_system"
ENTRY_TYPES: Final = (ENTRY_TYPE_GREENHOUSE, ENTRY_TYPE_HEAT_SYSTEM)

# Storage. STORE_VERSION is the file format of the HA Store; the data schema version lives in core/schema.py.
STORE_KEY_GLOBAL: Final = "hydroponics_manager.global"
STORE_KEY_ENTRY_PREFIX: Final = "hydroponics_manager.entry."
STORE_VERSION: Final = 1
STORE_MINOR_VERSION: Final = 1
SAVE_DELAY: Final = 1.0  # seconds, debounce for delayed saves
EXPORT_DIR_NAME: Final = "hydroponics_manager_exports"

# Panel.
PANEL_URL_PATH: Final = "hydroponics-manager"
PANEL_WEBCOMPONENT: Final = "hydroponics-manager-panel"
PANEL_TITLE: Final = "Hydroponics"  # product name, identical in all languages
PANEL_ICON: Final = "mdi:sprout"
STATIC_URL_PATH: Final = "/hydroponics_manager_static"
PANEL_MODULE_FILE: Final = "hydroponics-panel.js"
CARDS_MODULE_FILE: Final = "hydroponics-cards.js"  # dashboard cards and strategy, loaded on every page (stage DB)
DATA_PANEL_REGISTERED: Final = f"{DOMAIN}_panel_registered"

MANUFACTURER: Final = "Hydroponics Manager"


SIGNAL_ENTRY_UPDATED: Final = f"{DOMAIN}_entry_updated_{{}}"


def module_enabled(options: Mapping[str, Any], code: str) -> bool:
    """True if module ``code`` is switched on in the entry options; a missing toggle means on (module A is always on)."""
    return code == "A" or bool(options.get(f"{OPTION_MODULE_PREFIX}{code.lower()}", True))


def simulation_mode_on(options: Mapping[str, Any]) -> bool:
    """Stage C2: True while the option ``simulation_mode`` of a greenhouse entry is on: the integration computes and shows everything
    for that greenhouse, but nothing leaves it (no light or heater switched, no lock switched, no message or to-do item sent, nothing
    written to InfluxDB). Internal state (the own to-do list, records, the season mode) keeps working."""
    return bool(options.get(CONF_SIMULATION_MODE, False))


def signal_entry_updated(entry_id: str) -> str:
    """Return the dispatcher signal that tells the entities of an entry that its data changed."""
    return SIGNAL_ENTRY_UPDATED.format(entry_id)

"""Config flow: a menu offers the two entry types (greenhouse, heat system).

Options: module toggles B..M (default on); a greenhouse also has the InfluxDB history source (stage W3-E) and the release
switch of the light control (stage LC, default off) and of the heater control (stage E2, default off), so its options start with
a menu (``modules``, ``influxdb``, ``light_control``, ``heater_control``). A heat system goes straight to the module toggles.
"""

import uuid
from typing import Any

import probatio as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_COMPASS_ANGLE,
    CONF_HEATER_CONTROL_CONFIRM,
    CONF_HEATER_CONTROL_RELEASE,
    CONF_LIGHT_CONTROL_CONFIRM,
    CONF_LIGHT_CONTROL_RELEASE,
    CONF_DEPTH,
    CONF_ENTRY_TYPE,
    CONF_GENESIS_REMOVE,
    CONF_GENESIS_TABLE,
    CONF_GENESIS_TOKEN,
    CONF_INFLUXDB_BUCKET,
    CONF_INFLUXDB_ORG,
    CONF_INFLUXDB_REMOVE,
    CONF_INFLUXDB_TOKEN,
    CONF_INFLUXDB_URL,
    CONF_INFLUXDB_VERIFY_SSL,
    CONF_INFLUXDB_WRITE,
    CONF_SIMULATION_MODE,
    CONF_WIDTH,
    DOMAIN,
    ENTRY_TYPE_GREENHOUSE,
    ENTRY_TYPE_HEAT_SYSTEM,
    GENESIS_OPTION_KEYS,
    INFLUXDB_OPTION_KEYS,
    OPTION_MODULE_PREFIX,
)
from .core.modules import ALL_MODULES
from .ha.influx import async_test_connection, settings_from_options

_NAME_SELECTOR = selector.TextSelector()


def _number(minimum: float, maximum: float, unit: str) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step="any",
            unit_of_measurement=unit,
            mode=selector.NumberSelectorMode.BOX,
        )
    )


GREENHOUSE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): _NAME_SELECTOR,
        vol.Required(CONF_COMPASS_ANGLE, default=0.0): _number(0, 360, "°"),
        vol.Required(CONF_WIDTH): _number(0.1, 1000, "m"),
        vol.Required(CONF_DEPTH): _number(0.1, 1000, "m"),
    }
)

HEAT_SYSTEM_SCHEMA = vol.Schema({vol.Required(CONF_NAME): _NAME_SELECTOR})


def module_option_key(code: str) -> str:
    """Return the option key of the activation toggle of module ``code`` (for example ``module_b``)."""
    return f"{OPTION_MODULE_PREFIX}{code.lower()}"


def optional_module_codes() -> list[str]:
    """Codes of the modules that can be switched on and off (all except the always-active module A)."""
    return sorted(code for code, cls in ALL_MODULES.items() if not cls.info.always_active)


class HydroponicsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config flow of Hydroponics Manager."""

    VERSION = 1
    MINOR_VERSION = 2  # 1.2: module toggles are enforced; stored toggles of 1.1 had no effect (see __init__)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> "HydroponicsOptionsFlow":
        """Return the options flow."""
        return HydroponicsOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user choose which kind of entry to create."""
        return self.async_show_menu(step_id="user", menu_options=[ENTRY_TYPE_GREENHOUSE, ENTRY_TYPE_HEAT_SYSTEM])

    async def async_step_greenhouse(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Create a greenhouse entry: name, compass angle of the x axis, rectangular floor plan."""
        errors: dict[str, str] = {}
        if user_input is not None:
            name = str(user_input[CONF_NAME]).strip()
            if not name:
                errors[CONF_NAME] = "name_required"
            else:
                await self.async_set_unique_id(uuid.uuid4().hex)
                return self.async_create_entry(
                    title=name,
                    data={
                        CONF_ENTRY_TYPE: ENTRY_TYPE_GREENHOUSE,
                        CONF_COMPASS_ANGLE: float(user_input[CONF_COMPASS_ANGLE]) % 360.0,
                        CONF_WIDTH: float(user_input[CONF_WIDTH]),
                        CONF_DEPTH: float(user_input[CONF_DEPTH]),
                    },
                )
        return self.async_show_form(
            step_id=ENTRY_TYPE_GREENHOUSE,
            data_schema=self.add_suggested_values_to_schema(GREENHOUSE_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_heat_system(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Create a heat-system entry: only a name is collected here; the heat system itself is set up in the panel."""
        errors: dict[str, str] = {}
        if user_input is not None:
            name = str(user_input[CONF_NAME]).strip()
            if not name:
                errors[CONF_NAME] = "name_required"
            else:
                await self.async_set_unique_id(uuid.uuid4().hex)
                return self.async_create_entry(title=name, data={CONF_ENTRY_TYPE: ENTRY_TYPE_HEAT_SYSTEM})
        return self.async_show_form(
            step_id=ENTRY_TYPE_HEAT_SYSTEM,
            data_schema=self.add_suggested_values_to_schema(HEAT_SYSTEM_SCHEMA, user_input),
            errors=errors,
        )


class HydroponicsOptionsFlow(OptionsFlowWithReload):
    """Options: activation toggles for the modules B..M (A is always on), the simulation flag of a greenhouse and its
    InfluxDB history source. Each step keeps the options of the other one.

    A switched-off module refuses its actions with the translated error ``module_disabled``; its records are kept.
    """

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A greenhouse chooses what to change; a heat system has only the module toggles."""
        if self.config_entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_GREENHOUSE:
            return self.async_show_menu(step_id="init", menu_options=["modules", "influxdb", "price_index", "light_control", "heater_control"])
        return await self.async_step_modules(user_input)

    async def async_step_modules(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show and store the module toggles (and the simulation flag of a greenhouse)."""
        if user_input is not None:
            return self.async_create_entry(title="", data={**self.config_entry.options, **user_input})

        fields: dict[Any, Any] = {}
        if self.config_entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_GREENHOUSE:
            fields[vol.Optional(CONF_SIMULATION_MODE, default=False)] = selector.BooleanSelector()
        for code in optional_module_codes():
            fields[vol.Optional(module_option_key(code), default=True)] = selector.BooleanSelector()
        return self.async_show_form(
            step_id="modules",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), self.config_entry.options),
        )

    async def async_step_light_control(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The release switch of the light control (stage LC). Default off; switching it ON needs the confirmation tick.

        This is the only place where the release changes: the integration never switches it on by itself. With the release on,
        the executor may switch the grow lights, but only where a granted control approval covers the light zone (see
        ``core/light_control.py`` for the full list of conditions). The tick is not stored.
        """
        options = self.config_entry.options
        was_on = bool(options.get(CONF_LIGHT_CONTROL_RELEASE, False))
        errors: dict[str, str] = {}
        if user_input is not None:
            wants_on = bool(user_input.get(CONF_LIGHT_CONTROL_RELEASE, False))
            if wants_on and not was_on and not user_input.get(CONF_LIGHT_CONTROL_CONFIRM, False):
                errors["base"] = "light_control_confirm_missing"
            else:
                return self.async_create_entry(title="", data={**options, CONF_LIGHT_CONTROL_RELEASE: wants_on})
        schema = vol.Schema(
            {
                vol.Optional(CONF_LIGHT_CONTROL_RELEASE, default=False): selector.BooleanSelector(),
                vol.Optional(CONF_LIGHT_CONTROL_CONFIRM, default=False): selector.BooleanSelector(),
            }
        )
        shown = {CONF_LIGHT_CONTROL_RELEASE: was_on if user_input is None else bool(user_input.get(CONF_LIGHT_CONTROL_RELEASE, False))}
        return self.async_show_form(
            step_id="light_control", data_schema=self.add_suggested_values_to_schema(schema, shown), errors=errors
        )

    async def async_step_heater_control(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The release switch of the heater control (stage E2). Default off; switching it ON needs the confirmation tick.

        This is the only place where the release changes: the integration never switches it on by itself. With the release on,
        the executor may switch an electric heater, but only where a granted control approval of the heater covers every planting of
        the greenhouse (see ``core/heater_control.py`` for the full list of conditions). The tick is not stored.
        """
        options = self.config_entry.options
        was_on = bool(options.get(CONF_HEATER_CONTROL_RELEASE, False))
        errors: dict[str, str] = {}
        if user_input is not None:
            wants_on = bool(user_input.get(CONF_HEATER_CONTROL_RELEASE, False))
            if wants_on and not was_on and not user_input.get(CONF_HEATER_CONTROL_CONFIRM, False):
                errors["base"] = "heater_control_confirm_missing"
            else:
                return self.async_create_entry(title="", data={**options, CONF_HEATER_CONTROL_RELEASE: wants_on})
        schema = vol.Schema(
            {
                vol.Optional(CONF_HEATER_CONTROL_RELEASE, default=False): selector.BooleanSelector(),
                vol.Optional(CONF_HEATER_CONTROL_CONFIRM, default=False): selector.BooleanSelector(),
            }
        )
        shown = {CONF_HEATER_CONTROL_RELEASE: was_on if user_input is None else bool(user_input.get(CONF_HEATER_CONTROL_RELEASE, False))}
        return self.async_show_form(
            step_id="heater_control", data_schema=self.add_suggested_values_to_schema(schema, shown), errors=errors
        )

    async def async_step_price_index(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Stage FIN: the personal GENESIS-Online token (Destatis) for the consumer price index, and the table code.

        No test request on save (a fetch is only made when the user asks for it in the panel). An empty token keeps the stored
        one; the stored token is never sent back to the form. An empty table code means the unverified candidate of
        ``core/data/price_index_map.json``. ``genesis_remove`` deletes both options.
        """
        options = self.config_entry.options
        if user_input is not None:
            if user_input.get(CONF_GENESIS_REMOVE):
                return self.async_create_entry(title="", data={k: v for k, v in options.items() if k not in GENESIS_OPTION_KEYS})
            token = str(user_input.get(CONF_GENESIS_TOKEN) or "").strip() or options.get(CONF_GENESIS_TOKEN, "")
            table = str(user_input.get(CONF_GENESIS_TABLE) or "").strip()
            data = {k: v for k, v in options.items() if k not in GENESIS_OPTION_KEYS}
            if token:
                data[CONF_GENESIS_TOKEN] = token
            if table:
                data[CONF_GENESIS_TABLE] = table
            return self.async_create_entry(title="", data=data)
        schema = vol.Schema(
            {
                vol.Optional(CONF_GENESIS_TOKEN): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
                vol.Optional(CONF_GENESIS_TABLE): _NAME_SELECTOR,
                vol.Optional(CONF_GENESIS_REMOVE, default=False): selector.BooleanSelector(),
            }
        )
        suggested = {CONF_GENESIS_TABLE: options[CONF_GENESIS_TABLE]} if options.get(CONF_GENESIS_TABLE) else {}
        return self.async_show_form(step_id="price_index", data_schema=self.add_suggested_values_to_schema(schema, suggested))

    async def async_step_influxdb(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """InfluxDB 2 as history source: url, token, organization, bucket; tested once on save (no retry).

        An empty token keeps the stored one; the stored token is never sent back to the form. ``influxdb_remove``
        deletes the InfluxDB options (history then comes from the recorder only).
        """
        options = self.config_entry.options
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_INFLUXDB_REMOVE):
                return self.async_create_entry(title="", data={k: v for k, v in options.items() if k not in INFLUXDB_OPTION_KEYS})
            candidate = {
                CONF_INFLUXDB_URL: str(user_input.get(CONF_INFLUXDB_URL) or "").strip().rstrip("/"),
                CONF_INFLUXDB_TOKEN: str(user_input.get(CONF_INFLUXDB_TOKEN) or "").strip() or options.get(CONF_INFLUXDB_TOKEN, ""),
                CONF_INFLUXDB_ORG: str(user_input.get(CONF_INFLUXDB_ORG) or "").strip(),
                CONF_INFLUXDB_BUCKET: str(user_input.get(CONF_INFLUXDB_BUCKET) or "").strip(),
                CONF_INFLUXDB_VERIFY_SSL: bool(user_input.get(CONF_INFLUXDB_VERIFY_SSL, True)),
                CONF_INFLUXDB_WRITE: bool(user_input.get(CONF_INFLUXDB_WRITE, False)),  # stage IW: opt-in, default off
            }
            settings = settings_from_options(candidate)
            error = "influxdb_incomplete" if settings is None else await async_test_connection(self.hass, settings)
            if error is None:
                return self.async_create_entry(title="", data={**options, **candidate})
            errors["base"] = error
        schema = vol.Schema(
            {
                vol.Optional(CONF_INFLUXDB_URL): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.URL)),
                vol.Optional(CONF_INFLUXDB_TOKEN): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Optional(CONF_INFLUXDB_ORG): _NAME_SELECTOR,
                vol.Optional(CONF_INFLUXDB_BUCKET): _NAME_SELECTOR,
                vol.Optional(CONF_INFLUXDB_VERIFY_SSL, default=True): selector.BooleanSelector(),
                vol.Optional(CONF_INFLUXDB_WRITE, default=False): selector.BooleanSelector(),
                vol.Optional(CONF_INFLUXDB_REMOVE, default=False): selector.BooleanSelector(),
            }
        )
        shown = {**options, **(user_input or {})}
        suggested = {key: shown[key] for key in (CONF_INFLUXDB_URL, CONF_INFLUXDB_ORG, CONF_INFLUXDB_BUCKET, CONF_INFLUXDB_VERIFY_SSL, CONF_INFLUXDB_WRITE) if key in shown}
        return self.async_show_form(
            step_id="influxdb",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),  # never the token
            errors=errors,
        )

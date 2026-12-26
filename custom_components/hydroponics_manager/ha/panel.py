"""Sidebar panel: static files of the ``www`` folder, the custom panel registration and the dashboard cards module."""

from pathlib import Path

from homeassistant.components import panel_custom
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_loaded_integration

from ..const import (
    CARDS_MODULE_FILE,
    DATA_PANEL_REGISTERED,
    DOMAIN,
    LOGGER,
    PANEL_ICON,
    PANEL_MODULE_FILE,
    PANEL_TITLE,
    PANEL_URL_PATH,
    PANEL_WEBCOMPONENT,
    STATIC_URL_PATH,
)

WWW_DIR = Path(__file__).parent.parent / "www"


async def async_register_panel(hass: HomeAssistant) -> None:
    """Register the static path and the sidebar panel once (a reload must not register twice)."""
    if hass.data.get(DATA_PANEL_REGISTERED):
        return
    if hass.http is None:
        LOGGER.warning("The HTTP component is not available, the sidebar panel is not registered")
        return
    version = async_get_loaded_integration(hass, DOMAIN).version
    await hass.http.async_register_static_paths([StaticPathConfig(STATIC_URL_PATH, str(WWW_DIR), False)])
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_WEBCOMPONENT,
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        module_url=f"{STATIC_URL_PATH}/{PANEL_MODULE_FILE}?v={version}",
        require_admin=False,
    )
    # Stage DB: the dashboard cards and the strategy `custom:hydroponics` are an ES module loaded on every frontend page
    # (no manual Lovelace resource); same cache-buster as the panel, which also keeps the shared drawing module current.
    add_extra_js_url(hass, f"{STATIC_URL_PATH}/{CARDS_MODULE_FILE}?v={version}")
    hass.data[DATA_PANEL_REGISTERED] = True

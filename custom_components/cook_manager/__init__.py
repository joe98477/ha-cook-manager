"""Cook Manager: run cooks on any temperature probe in Home Assistant."""

from __future__ import annotations

from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import CARDS_FILE, CARDS_URL, DOMAIN, PLATFORMS
from .manager import CookManager
from .services import async_register as async_register_services
from .websocket import async_register as async_register_websocket

type CookManagerConfigEntry = ConfigEntry[CookManager]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services, the websocket commands and the dashboard cards."""
    async_register_services(hass)
    async_register_websocket(hass)
    await _async_register_cards(hass)
    return True


async def _async_register_cards(hass: HomeAssistant) -> None:
    """Serve the dashboard cards and load them in every browser; nothing to install."""
    path = Path(__file__).parent / "frontend" / CARDS_FILE
    if "frontend" not in hass.config.components or getattr(hass, "http", None) is None:
        return  # no web interface in this installation
    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    if not await hass.async_add_executor_job(path.is_file):
        return
    stamp = int((await hass.async_add_executor_job(path.stat)).st_mtime)
    await hass.http.async_register_static_paths([StaticPathConfig(CARDS_URL, str(path), False)])
    add_extra_js_url(hass, f"{CARDS_URL}?v={stamp}")


async def async_setup_entry(hass: HomeAssistant, entry: CookManagerConfigEntry) -> bool:
    manager = CookManager(hass, entry)
    await manager.async_setup()
    entry.runtime_data = manager
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CookManagerConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_unload()
    return unloaded


async def _async_options_updated(hass: HomeAssistant, entry: CookManagerConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)

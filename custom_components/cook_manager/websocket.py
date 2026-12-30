"""Websocket commands for the dashboard cards: the cook history, and a free slot for a new cook."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN


def _manager(hass: HomeAssistant):
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


@callback
def async_register(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_history)
    websocket_api.async_register_command(hass, ws_record)
    websocket_api.async_register_command(hass, ws_delete)
    websocket_api.async_register_command(hass, ws_new_cook)
    websocket_api.async_register_command(hass, ws_release_cook)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/history"})
@callback
def ws_history(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Finished cooks, newest first. Temperatures in degrees Celsius."""
    manager = _manager(hass)
    connection.send_result(msg["id"], {"cooks": manager.history_list() if manager else []})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/record", vol.Required("file"): str})
@websocket_api.async_response
async def ws_record(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """One cook's record: details, stages, events and the full curve."""
    manager = _manager(hass)
    record = await manager.async_read_record(msg["file"]) if manager else None
    if record is None:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "That cook's record was not found")
        return
    connection.send_result(msg["id"], record)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/delete_record", vol.Required("started_at"): vol.Coerce(float)}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Remove one cook from the history, with its record file. It cannot be brought back."""
    manager = _manager(hass)
    if manager is None or not await manager.async_delete_record(msg["started_at"]):
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "That cook is not in the history")
        return
    connection.send_result(msg["id"], {"cooks": manager.history_list()})


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/new_cook", vol.Optional("pit"): vol.Any(None, str)}
)
@websocket_api.async_response
async def ws_new_cook(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """A slot for a new cook, cleared of what the last one left in it, in the pit asked for."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "Cook Manager is not set up")
        return
    try:
        slot = await manager.async_new_cook(msg.get("pit"))
    except HomeAssistantError as err:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_ALLOWED, str(err))
        return
    connection.send_result(msg["id"], {"slot": slot.index})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/release_cook", vol.Required("slot"): int})
@websocket_api.async_response
async def ws_release_cook(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Give a slot back once its cook is over."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "Cook Manager is not set up")
        return
    try:
        await manager.async_release(manager.slot(msg["slot"]))
    except HomeAssistantError as err:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_ALLOWED, str(err))
        return
    connection.send_result(msg["id"], {})

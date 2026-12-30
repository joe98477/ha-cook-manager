"""The cook_manager services: start and stop a cook, move it a stage, set who hears about it."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from .const import (
    ALERT_GROUPS,
    DOMAIN,
    OPTION_MANUAL,
    OPTION_NONE,
    SERVICE_CONFIGURE,
    SERVICE_NEXT_STAGE,
    SERVICE_PREVIOUS_STAGE,
    SERVICE_RELOAD_RECIPES,
    SERVICE_START,
    SERVICE_STOP,
)
from .manager import CookManager
from .models import Slot

ATTR_SLOT = "slot"
ATTR_NAME = "name"
ATTR_PROBE = "probe"
ATTR_GRILL_PROBE = "grill_probe"
ATTR_CONTROLLER = "grill_controller"
ATTR_RECIPE = "recipe"
ATTR_DONENESS = "doneness"
ATTR_TARGET = "target"
ATTR_GRILL_TARGET = "grill_target"
ATTR_WEIGHT = "weight"
ATTR_PIT = "pit"
ATTR_MINUTES = "minutes"
ATTR_TURN = "turn_reminder"

_SLOT_SCHEMA = vol.Schema({vol.Required(ATTR_SLOT): vol.All(vol.Coerce(int), vol.Range(min=1))})

_START_SCHEMA = _SLOT_SCHEMA.extend(
    {
        vol.Optional(ATTR_NAME): cv.string,
        vol.Optional(ATTR_PROBE): vol.Any(None, cv.string),
        vol.Optional(ATTR_GRILL_PROBE): vol.Any(None, cv.string),
        vol.Optional(ATTR_CONTROLLER): vol.Any(None, cv.string),
        vol.Optional(ATTR_RECIPE): vol.Any(None, cv.string),
        vol.Optional(ATTR_DONENESS): cv.string,
        # Degrees Celsius. The range also keeps out "nan" and "inf", which are floats too.
        vol.Optional(ATTR_TARGET): vol.All(vol.Coerce(float), vol.Range(min=0, max=150)),
        vol.Optional(ATTR_GRILL_TARGET): vol.All(vol.Coerce(float), vol.Range(min=0, max=500)),
        vol.Optional(ATTR_WEIGHT): vol.All(vol.Coerce(float), vol.Range(min=0)),
        vol.Optional(ATTR_PIT): vol.Any(None, cv.string),
        vol.Optional(ATTR_MINUTES): vol.All(vol.Coerce(float), vol.Range(min=0, max=1440)),
        vol.Optional(ATTR_TURN): cv.boolean,
    }
)

_CONFIGURE_SCHEMA = _SLOT_SCHEMA.extend(
    {
        vol.Optional("notify"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("alerts"): vol.Any(None, vol.All(cv.ensure_list, [vol.In(list(ALERT_GROUPS))])),
        vol.Optional(ATTR_TURN): cv.boolean,
    }
)

_NO_PIT = (None, "", OPTION_NONE, OPTION_NONE.lower())
_NO_RECIPE = (None, "", OPTION_MANUAL, OPTION_MANUAL.lower())
_KEEP = object()  # the call does not say: leave the slot as it is


def _manager(hass: HomeAssistant) -> CookManager:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise HomeAssistantError("Cook Manager is not set up")
    return entries[0].runtime_data


def _check_start(manager: CookManager, slot: Slot, data: dict[str, Any]) -> tuple[Any, Any, Any]:
    """The pit, recipe and doneness a start_cook call asks for, as ids; _KEEP where it does not say.

    Raises before anything is changed, so a call with a mistake in it leaves the slot as it was.
    """
    pit: Any = _KEEP
    if ATTR_PIT in data:
        pit = None if data[ATTR_PIT] in _NO_PIT else manager.pit(data[ATTR_PIT]).id
    recipe_id: Any = _KEEP
    if ATTR_RECIPE in data:
        if data[ATTR_RECIPE] in _NO_RECIPE:
            recipe_id = None
        elif data[ATTR_RECIPE] in manager.recipes:
            recipe_id = data[ATTR_RECIPE]
        else:
            raise ServiceValidationError(f"Unknown recipe '{data[ATTR_RECIPE]}'")
    doneness_id: Any = _KEEP
    if ATTR_DONENESS in data:
        chosen = slot.recipe_id if recipe_id is _KEEP else recipe_id
        recipe = manager.recipes.get(chosen) if chosen else None
        wanted = data[ATTR_DONENESS].lower()
        match = next(
            (d for d in (recipe.doneness if recipe else ()) if wanted in (d.id.lower(), d.name.lower())),
            None,
        )
        if match is None:
            raise ServiceValidationError(f"Unknown doneness '{data[ATTR_DONENESS]}' for this recipe")
        doneness_id = match.id
    return pit, recipe_id, doneness_id


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the services. They are there whether or not the integration is set up yet."""

    async def start_cook(call: ServiceCall) -> None:
        manager = _manager(hass)
        slot = manager.slot(call.data[ATTR_SLOT])
        data = call.data
        pit, recipe_id, doneness_id = _check_start(manager, slot, data)
        if pit is not _KEEP:
            # First: the grill probe, target and controller that follow are then the pit's.
            await manager.async_set_pit(slot, pit)
        if ATTR_NAME in data:
            manager.set_name(slot, data[ATTR_NAME])
        if ATTR_PROBE in data:
            manager.set_probe(slot, manager.resolve_source(data[ATTR_PROBE]))
        if ATTR_GRILL_PROBE in data:
            manager.set_grill_probe(slot, manager.resolve_source(data[ATTR_GRILL_PROBE]))
        if ATTR_CONTROLLER in data:
            await manager.async_set_controller(slot, manager.resolve_source(data[ATTR_CONTROLLER]))
        if recipe_id is not _KEEP:
            manager.set_recipe(slot, recipe_id)
        if doneness_id is not _KEEP:
            manager.set_doneness(slot, doneness_id)
        if ATTR_TARGET in data:
            manager.set_target(slot, data[ATTR_TARGET])
        if ATTR_GRILL_TARGET in data:
            await manager.async_set_grill_target(slot, data[ATTR_GRILL_TARGET])
        if ATTR_WEIGHT in data:
            manager.set_weight(slot, data[ATTR_WEIGHT])
        if ATTR_MINUTES in data:
            manager.set_minutes(slot, data[ATTR_MINUTES])
        if ATTR_TURN in data:
            manager.configure_slot(slot, turn=data[ATTR_TURN])
        await manager.async_start(slot, call.context.user_id)

    async def stop_cook(call: ServiceCall) -> None:
        manager = _manager(hass)
        await manager.async_stop(manager.slot(call.data[ATTR_SLOT]))

    async def next_stage(call: ServiceCall) -> None:
        manager = _manager(hass)
        await manager.async_next_stage(manager.slot(call.data[ATTR_SLOT]))

    async def previous_stage(call: ServiceCall) -> None:
        manager = _manager(hass)
        await manager.async_previous_stage(manager.slot(call.data[ATTR_SLOT]))

    async def reload_recipes(call: ServiceCall) -> None:
        await _manager(hass).async_reload_recipes()

    async def configure_cook(call: ServiceCall) -> None:
        manager = _manager(hass)
        manager.configure_slot(
            manager.slot(call.data[ATTR_SLOT]),
            notify=call.data.get("notify"),
            alerts=call.data.get("alerts"),
            reset_alerts="alerts" in call.data and call.data["alerts"] is None,
            turn=call.data.get(ATTR_TURN),
        )

    hass.services.async_register(DOMAIN, SERVICE_START, start_cook, schema=_START_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_STOP, stop_cook, schema=_SLOT_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_NEXT_STAGE, next_stage, schema=_SLOT_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_PREVIOUS_STAGE, previous_stage, schema=_SLOT_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_RELOAD_RECIPES, reload_recipes)
    hass.services.async_register(DOMAIN, SERVICE_CONFIGURE, configure_cook, schema=_CONFIGURE_SCHEMA)

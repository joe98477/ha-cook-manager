"""Switches: a pit lit or not; fire it up, the fan flat out for a few minutes to light the charcoal."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import CookManagerConfigEntry
from .entity import IkamandEntity, PitEntity
from .ikamand import Ikamand
from .manager import CookManager
from .models import Pit


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CookManagerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    manager = entry.runtime_data
    entities: list[SwitchEntity] = [IkamandBoostSwitch(manager, device) for device in manager.ikamands.values()]
    entities.extend(PitLitSwitch(manager, pit) for pit in manager.pits.values())
    async_add_entities(entities)


class PitLitSwitch(PitEntity, SwitchEntity):
    """On while the pit is lit: its temperature is watched and its controller holds the target.

    Starting a cook in the pit turns it on. After its last cook it stays on, idle, until it
    is put out, has cooled or has been idle for a couple of hours.
    """

    def __init__(self, manager: CookManager, pit: Pit) -> None:
        super().__init__(manager, pit, "lit")
        self._user_id: str | None = None

    @callback
    def async_set_context(self, context: Context) -> None:
        """Remember who lit it, so the pit's alerts can go to them."""
        super().async_set_context(context)
        self._user_id = context.user_id

    @property
    def is_on(self) -> bool:
        return self.pit.active

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.manager.async_light_pit(self.pit, self._user_id)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.manager.async_stop_pit(self.pit)


class IkamandBoostSwitch(IkamandEntity, SwitchEntity):
    """On for the set number of minutes, then back to the cook's grill target, or off."""

    def __init__(self, manager: CookManager, device: Ikamand) -> None:
        super().__init__(manager, device, "boost")

    @property
    def is_on(self) -> bool:
        return self.device.boosting

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.device.async_boost()
        self.manager.async_refresh_entities()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.device.async_end_boost()
        self.manager.async_refresh_entities()

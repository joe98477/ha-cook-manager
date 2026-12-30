"""Sensors: cook status, temperatures, time remaining, progress."""

from __future__ import annotations

from datetime import datetime, timedelta
import time
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import CookManagerConfigEntry
from .const import IKAMAND_CHANNELS, PIT_OFF
from .engine import CookStatus
from .engine.pit import PIT_HEATING, PIT_HIGH, PIT_IDLE, PIT_LOW, PIT_READY
from .entity import HubEntity, IkamandEntity, PitEntity, SlotEntity
from .ikamand import Ikamand
from .manager import CookManager
from .models import Pit, Slot


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CookManagerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    manager = entry.runtime_data
    entities: list[SensorEntity] = [ActiveCooksSensor(manager), ProbesOnlineSensor(manager)]
    for slot in manager.slots:
        entities.extend(
            [
                StatusSensor(manager, slot),
                ProbeTemperatureSensor(manager, slot, "temperature", grill=False),
                ProbeTemperatureSensor(manager, slot, "grill_temperature", grill=True),
                TimeRemainingSensor(manager, slot),
                FinishTimeSensor(manager, slot),
                ProgressSensor(manager, slot),
                StageSensor(manager, slot),
            ]
        )
    for pit in manager.pits.values():
        entities.extend([PitStatusSensor(manager, pit), PitTemperatureSensor(manager, pit)])
    for device in manager.ikamands.values():
        entities.extend(IkamandTemperatureSensor(manager, device, channel) for channel in IKAMAND_CHANNELS)
        entities.append(IkamandFanSensor(manager, device))
    async_add_entities(entities)


class IkamandTemperatureSensor(IkamandEntity, SensorEntity):
    """Pit or food probe of an iKamand. Unknown while no probe is plugged in."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, manager: CookManager, device: Ikamand, channel: str) -> None:
        super().__init__(manager, device, channel)
        self._channel = channel

    @property
    def native_value(self) -> float | None:
        return self.device.temperature(self._channel)


class IkamandFanSensor(IkamandEntity, SensorEntity):
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, manager: CookManager, device: Ikamand) -> None:
        super().__init__(manager, device, "fan")

    @property
    def native_value(self) -> int | None:
        return self.device.fan


def _iso(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return dt_util.utc_from_timestamp(timestamp).isoformat()


def _user_name(manager: CookManager, user_id: str | None) -> str | None:
    """The name of the person a Home Assistant user is, for showing whose cook it is."""
    person = manager.notifier.person_for_user(user_id)
    state = manager.hass.states.get(person) if person else None
    return state.name if state is not None else None


class PitStatusSensor(PitEntity, SensorEntity):
    """off, or while the pit is lit: heating, ready, low or high, and idle once its cooks are over.

    Attributes carry the detail.
    """

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [PIT_OFF, PIT_HEATING, PIT_READY, PIT_LOW, PIT_HIGH, PIT_IDLE]
    _attr_name = None  # the main entity of the pit

    def __init__(self, manager: CookManager, pit: Pit) -> None:
        super().__init__(manager, pit, "status")

    @property
    def native_value(self) -> str:
        return self.pit.watch.state if self.pit.watch is not None else PIT_OFF

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        pit, manager = self.pit, self.manager
        watch = pit.watch
        labels = {**manager.probe_labels(), **manager.controller_labels()}
        controller = manager.controller_reading(pit.controller) if pit.active else None
        temperature = manager.reading(pit.probe)
        return {
            "pit": pit.id,
            "pit_name": pit.name,
            "order": pit.order,
            "probe": pit.probe,
            "probe_name": labels.get(pit.probe, pit.probe) if pit.probe else None,
            "controller": pit.controller,
            "controller_name": labels.get(pit.controller, pit.controller) if pit.controller else None,
            "target": pit.target,
            "tolerance": manager.grill_tolerance,  # the band round the target, for the card's graph
            "temperature": round(temperature, 1) if temperature is not None else None,
            "output": controller[1] if controller else None,
            "lid_open": watch.lid_open if watch else False,
            "falling": watch.falling if watch else False,
            "started": _iso(watch.started_at) if watch else None,
            "idle_since": _iso(watch.idle_since) if watch else None,
            "started_by_user": pit.started_by if watch else None,
            "started_by": _user_name(manager, pit.started_by) if watch else None,
            "slots": [slot.index for slot in manager.pit_slots(pit)],
        }


class PitTemperatureSensor(PitEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, manager: CookManager, pit: Pit) -> None:
        super().__init__(manager, pit, "temperature")

    @property
    def native_value(self) -> float | None:
        value = self.manager.reading(self.pit.probe)
        return round(value, 1) if value is not None else None


class StatusSensor(SlotEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [status.value for status in CookStatus]
    _attr_name = None  # the main entity of the slot: "Cook 1"
    # What the cards offer to choose from. Of no use in the history, and the recorder would write
    # these lists out again each time one of the cook's figures beside them changes.
    _unrecorded_attributes = frozenset({"notify", "notify_choices", "alerts", "pits", "stages"})

    def __init__(self, manager: CookManager, slot: Slot) -> None:
        super().__init__(manager, slot, "status")

    @property
    def native_value(self) -> str:
        return self.slot.cook.status.value if self.slot.cook else CookStatus.IDLE.value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        slot = self.slot
        cook = slot.cook
        pit = self.manager.pit_of(slot)
        attrs: dict[str, Any] = {
            "slot": slot.index,
            "cook_name": (cook.name if cook and cook.status != CookStatus.IDLE else slot.name) or None,
            "probe": slot.probe,
            "grill_probe": slot.grill_probe,
            "grill_controller": slot.controller,
            "recipe": self.manager.recipe_label(slot),
            "notify": list(slot.notify),
            "notify_summary": self.manager.notifier.notify_summary(slot),
            "notify_choices": [list(item) for item in self.manager.notifier.notify_options().items()],
            "alerts": list(self.manager.slot_alerts(slot)),
            "alerts_custom": slot.alerts is not None,
            "pit": slot.pit,
            "pit_name": pit.name if pit else None,
            "pit_probe": bool(pit and pit.probe),
            "claimed": slot.claimed_at is not None,
            "recipe_grill": self.manager.recipe_grill(slot),
            "pits": [list(item) for item in self.manager.pit_labels().items()],
            "timed": slot.minutes > 0,
            "minutes": slot.minutes or None,
            "turn_reminder": self.manager.turn_wanted(slot),
        }
        if cook is None or cook.status == CookStatus.IDLE:
            return attrs
        attrs.update(
            {
                "timed": cook.timed,
                "minutes": cook.minutes,
                "turn_reminder": cook.turn_at is not None,
                "started_by_user": slot.started_by,
                "started_by": _user_name(self.manager, slot.started_by),
            }
        )
        stage = cook.stage
        attrs.update(
            {
                "doneness": cook.doneness,
                "target": cook.target,
                "pull_temperature": cook.pull_temp,
                "grill_target": cook.grill_target,
                "grill_state": cook.grill_state,
                "stage": stage.name if stage else None,
                "stage_number": cook.stage_index + 1 if stage else None,
                "stage_count": len(cook.stages),
                "stages": [item.name for item in cook.stages],
                "started": _iso(cook.started_at),
                "finished": _iso(cook.finished_at),
                "rate_per_hour": round(cook.estimate.rate_per_hour, 1)
                if cook.estimate.rate_per_hour is not None
                else None,
                "estimate_method": cook.estimate.method,
                "stalled": cook.stalled,
                "probe_lost": cook.probe_lost,
                "lid_open": cook.lid_open,
                "awaiting_pull": cook.awaiting_pull,
                "probe_out": cook.probe_out,
                "waiting": cook.waiting,
                "off_heat": cook.off_heat,
                "ambient_covered": cook.ambient_covered,
                "meat_ambient": cook.ambient,
                "wrapped": cook.wrapped,
                "turn_at": cook.turn_at,
                "turned": cook.turned,
                "on_heat": _iso(cook.on_heat_at),
                "max_temperature": cook.max_meat,
            }
        )
        return attrs


class ProbeTemperatureSensor(SlotEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, manager: CookManager, slot: Slot, key: str, *, grill: bool) -> None:
        super().__init__(manager, slot, key)
        self._grill = grill

    @property
    def native_value(self) -> float | None:
        cook = self.slot.cook
        if not self._grill and cook is not None and cook.probe_out and cook.status != CookStatus.IDLE:
            return None  # pulled out of the meat: what it reads now is not the meat
        value = self.manager.reading(self.slot.grill_probe if self._grill else self.slot.probe)
        return round(value, 1) if value is not None else None


class TimeRemainingSensor(SlotEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_suggested_display_precision = 0

    def __init__(self, manager: CookManager, slot: Slot) -> None:
        super().__init__(manager, slot, "time_remaining")

    @property
    def native_value(self) -> int | None:
        cook = self.slot.cook
        if cook is None:
            return None
        remaining = cook.remaining_seconds(time.time())
        return round(remaining / 60) if remaining is not None else None


class FinishTimeSensor(SlotEntity, SensorEntity):
    """Clock time the current phase ends. Held steady unless it moves by over a minute."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, manager: CookManager, slot: Slot) -> None:
        super().__init__(manager, slot, "finish_time")
        self._value: datetime | None = None

    @property
    def native_value(self) -> datetime | None:
        cook = self.slot.cook
        remaining = cook.remaining_seconds(time.time()) if cook else None
        if remaining is None:
            self._value = None
            return None
        finish = (dt_util.utcnow() + timedelta(seconds=remaining)).replace(second=0, microsecond=0)
        if self._value is None or abs((finish - self._value).total_seconds()) > 60:
            self._value = finish
        return self._value


class ProgressSensor(SlotEntity, SensorEntity):
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 0

    def __init__(self, manager: CookManager, slot: Slot) -> None:
        super().__init__(manager, slot, "progress")

    @property
    def native_value(self) -> float | None:
        cook = self.slot.cook
        if cook is None or cook.status == CookStatus.IDLE:
            return None
        return cook.progress()


class StageSensor(SlotEntity, SensorEntity):
    def __init__(self, manager: CookManager, slot: Slot) -> None:
        super().__init__(manager, slot, "stage")

    @property
    def native_value(self) -> str | None:
        cook = self.slot.cook
        stage = cook.stage if cook else None
        return stage.name if stage else None


class ActiveCooksSensor(HubEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, manager: CookManager) -> None:
        super().__init__(manager, "active_cooks")

    @property
    def native_value(self) -> int:
        return len(self.manager.active_slots())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "cooks": [
                {"slot": slot.index, "name": slot.cook.name, "status": slot.cook.status.value}
                for slot in self.manager.active_slots()
                if slot.cook is not None
            ]
        }


class ProbesOnlineSensor(HubEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, manager: CookManager) -> None:
        super().__init__(manager, "probes_online")

    @property
    def native_value(self) -> int:
        return len(self.manager.online_probes())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        labels = self.manager.probe_labels()
        users = self.manager.probe_users()
        return {
            "probes": [
                {
                    "entity_id": entity_id,
                    "name": labels[entity_id],
                    "temperature": round(self.manager.reading(entity_id) or 0.0, 1),
                    "used_by": users.get(entity_id),
                }
                for entity_id in self.manager.online_probes()
            ]
        }

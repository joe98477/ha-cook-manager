"""Home Assistant side of Cook Manager: probes, slots, persistence, notifications."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import yaml

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util.unit_conversion import TemperatureConverter
from homeassistant.util import dt as dt_util, slugify

from .const import (
    CONF_CONTROLLERS,
    COOK_RECORD_DIR,
    CONF_GRILL_TOLERANCE,
    ALERT_GROUPS,
    CONF_ALERTS,
    CONF_IGNORED,
    CATEGORY_STYLE,
    CONF_NOTIFY_URL,
    DEFAULT_STYLE,
    NOTIFY_COLOR,
    DEFAULT_ALERTS,
    NOTIFY_ALL,
    NOTIFY_STARTER,
    URGENT_EVENTS,
    CONF_IKAMAND,
    CONF_LINKS,
    CONF_NOTIFY,
    CONF_PITS,
    CONF_PRE_ALERT,
    CONF_PROBES,
    CONF_SLOTS,
    CONF_STALE,
    DEFAULT_GRILL_TARGET,
    DEFAULT_GRILL_TOLERANCE,
    DEFAULT_IGNORED,
    DEFAULT_PRE_ALERT,
    DEFAULT_SLOTS,
    DEFAULT_STALE,
    DEFAULT_TARGET,
    DOMAIN,
    EVENT_COOK,
    HISTORY_LIMIT,
    IKAMAND_CHANNELS,
    IKAMAND_POLL_SECONDS,
    IKAMAND_PREFIX,
    LINK_DOCKED_CLASSES,
    LINK_GRACE_SECONDS,
    OPTION_MANUAL,
    OPTION_NONE,
    OPTION_STANDARD,
    PIT_EMOJI,
    SIGNAL_UPDATE,
    STORAGE_KEY,
    STORAGE_VERSION,
    TICK_SECONDS,
    USER_RECIPE_DIR,
)
from .engine import (
    Cook,
    CookEvent,
    CookStatus,
    PitWatch,
    Recipe,
    RecipeError,
    build_stages,
    parse_recipe,
    timed_stages,
)
from .engine.cook import EVENT_DONE, EVENT_STAGE, EVENT_STOPPED
from .ikamand import Ikamand

try:  # a difference between two temperatures: no 32 to take off for Fahrenheit
    from homeassistant.util.unit_conversion import TemperatureDeltaConverter
except ImportError:  # Home Assistant before the converter was split off
    TemperatureDeltaConverter = None  # type: ignore[assignment,misc]

NOTIFICATION_CLEARED = "mobile_app_notification_cleared"
# A cook's live notification is pushed again when what it shows has changed, at most this often...
LIVE_SECONDS = 60
# ...when the finish time has moved by this much or this share of the time left, whichever is
# more (the phone counts down to it by itself; an estimate hours out moves about)...
LIVE_FINISH_SHIFT = 120
LIVE_FINISH_SHARE = 0.1
# ...when the grill has moved this far from what was last sent, so a wavering degree is not news...
LIVE_GRILL_MOVE = 5.0
# ...and the meat by each degree in the last stretch, by every second one before it.
LIVE_MEAT_NEAR = 10.0
# The Home Assistant app allows 500 pushes a day per phone through its cloud relay (resetting at
# midnight UTC). Past this many a phone's live notifications slow down, past the second they stop;
# alerts are always sent.
LIVE_BUDGET_SLOW = 400
LIVE_BUDGET_STOP = 470
LIVE_SLOW_SECONDS = 5 * 60

_LOGGER = logging.getLogger(__name__)

_TEMP_UNITS = (UnitOfTemperature.CELSIUS, UnitOfTemperature.FAHRENHEIT, UnitOfTemperature.KELVIN)
_CLAIM_SECONDS = 300.0  # a slot taken this recently is not handed to someone else
# A finished cook leaves its slot by itself: this long after it was done once its probe is out
# of the meat (pulled, docked, switched off, or there was none), and after this long regardless.
DONE_CLEAR_SECONDS = 30 * 60
DONE_CLEAR_LIMIT = 6 * 3600
_MIN_HISTORY_SECONDS = 300
SAVE_SECONDS = 30  # a running cook is written this often, so a crash loses no more than this
SAVE_SOON_SECONDS = 1
_PROBE_NUMBER = re.compile(r"probe_?(\d+)")


@dataclass
class Slot:
    """One cook slot: what the user has chosen, and the cook when one is running."""

    index: int
    name: str = ""
    probe: str | None = None
    grill_probe: str | None = None
    controller: str | None = None
    recipe_id: str | None = None
    doneness_id: str | None = None
    target: float = DEFAULT_TARGET
    grill_target: float = DEFAULT_GRILL_TARGET
    weight_kg: float = 0.0
    pit: str | None = None  # id of the pit the cook is in; its grill probe, target and controller rule
    minutes: float = 0.0  # above zero: a cook by the clock, for this many minutes
    turn: bool | None = None  # turn reminder half-way through a cook by the clock; None = as the recipe has it
    claimed_at: float | None = None  # when someone took the slot for a cook; None = free for the next one
    # Who gets this cook's alerts: any of starter, all, and person entity ids.
    notify: list[str] = field(default_factory=lambda: [NOTIFY_STARTER])
    alerts: list[str] | None = None  # alert switches for this cook; None = the setup default
    started_by: str | None = None  # Home Assistant user id of whoever started the cook
    cook: Cook | None = None
    # The cook's live notification on the phones, kept up to date while the cook runs: event (the
    # last alert, or None), at (its time), sent (the status last sent, to compare), sent_at,
    # finish (the time the phone counts down to, or None).
    notice: dict[str, Any] | None = None
    notice_dismissed: bool = False  # swiped away: not put back until the next alert

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "probe": self.probe,
            "grill_probe": self.grill_probe,
            "controller": self.controller,
            "recipe_id": self.recipe_id,
            "doneness_id": self.doneness_id,
            "target": self.target,
            "grill_target": self.grill_target,
            "weight_kg": self.weight_kg,
            "pit": self.pit,
            "minutes": self.minutes,
            "turn": self.turn,
            "claimed_at": self.claimed_at,
            "notify": self.notify,
            "alerts": self.alerts,
            "started_by": self.started_by,
            "cook": self.cook.as_dict() if self.cook else None,
        }


@dataclass
class Pit:
    """One pit: the probe that reads it, what holds its temperature, and its target.

    The cooks in it share all three. `watch` is there while the pit is lit.
    """

    id: str
    name: str
    order: int = 0
    probe: str | None = None
    controller: str | None = None
    target: float = DEFAULT_GRILL_TARGET
    started_by: str | None = None  # Home Assistant user id of whoever lit it
    watch: PitWatch | None = None

    @property
    def active(self) -> bool:
        return self.watch is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "probe": self.probe,
            "controller": self.controller,
            "target": self.target,
            "started_by": self.started_by,
            "watch": self.watch.as_dict() if self.watch else None,
        }


def parse_pits(names: Any) -> dict[str, str]:
    """Pit names from the setup options -> {id: name}, in order, without blanks or repeats."""
    pits: dict[str, str] = {}
    for name in names or []:
        name = str(name).strip()
        pit_id = slugify(name)
        if name and pit_id and pit_id not in pits:
            pits[pit_id] = name
    return pits


def parse_ignored(text: str | None) -> list[float]:
    """'-1, 0' -> [-1.0, 0.0]; anything unparseable is skipped."""
    values: list[float] = []
    for part in (text or "").replace(";", ",").split(","):
        try:
            values.append(float(part.strip()))
        except ValueError:
            continue
    return values


def parse_hosts(text: str | None) -> list[str]:
    """'192.168.1.20, http://grill.local/' -> ['192.168.1.20', 'grill.local']."""
    hosts: list[str] = []
    for part in re.split(r"[,;\s]+", text or ""):
        host = part.strip().removeprefix("http://").strip("/")
        if host and host not in hosts:
            hosts.append(host)
    return hosts


def load_recipe_files(builtin: Path, user_dir: Path) -> tuple[dict[str, Recipe], list[str]]:
    """Read built-in and user recipes. Runs in the executor."""
    recipes: dict[str, Recipe] = {}
    problems: list[str] = []
    files: list[tuple[Path, str]] = [(builtin, "built-in")]
    if user_dir.is_dir():
        files.extend((path, "user") for path in sorted(user_dir.glob("*.yaml")))
    for path, source in files:
        try:
            # Plain YAML only: Home Assistant's own loader would follow !include, !secret and
            # !env_var in a recipe copied from someone else, into names that go out in alerts.
            content = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (yaml.YAMLError, OSError, UnicodeDecodeError) as err:
            problems.append(f"{path.name}: {err}")
            continue
        if content is None:
            continue  # an empty file
        items = content if isinstance(content, list) else [content]
        for item in items:
            try:
                recipe = parse_recipe(item, source=source)
            except RecipeError as err:
                problems.append(f"{path.name}: {err}")
                continue
            recipes[recipe.id] = recipe
    return recipes, problems


def _stored_number(value: Any, default: float) -> float:
    """A number out of the store. Anything else (a null, where a NaN was written) is the default."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return float(value)


def _write_record(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, separators=(",", ":")), encoding="utf-8")


def _read_record(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


class CookManager:
    """Owns the slots and drives the cooks."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        options = {**entry.data, **entry.options}
        self.slot_count = int(options.get(CONF_SLOTS, DEFAULT_SLOTS))
        self.probe_entities: list[str] = list(options.get(CONF_PROBES, []))
        self.controller_entities: list[str] = list(options.get(CONF_CONTROLLERS, []))
        self.notify_services: list[str] = list(options.get(CONF_NOTIFY, []))
        self.notify_url: str = (options.get(CONF_NOTIFY_URL) or "").strip()
        # Pushes sent to each phone today (UTC): service -> (date, count). For the app's daily limit.
        self._pushes: dict[str, tuple[str, int]] = {}
        self.default_alerts: list[str] = [
            key for key in options.get(CONF_ALERTS, DEFAULT_ALERTS) if key in ALERT_GROUPS
        ]
        self.pre_alert = float(options.get(CONF_PRE_ALERT, DEFAULT_PRE_ALERT))
        self.grill_tolerance = float(options.get(CONF_GRILL_TOLERANCE, DEFAULT_GRILL_TOLERANCE))
        self._ignored = parse_ignored(options.get(CONF_IGNORED, DEFAULT_IGNORED))
        # Some integrations keep showing a probe's last temperature after its link has dropped
        # instead of going unavailable. A sensor that has not reported for this long has no reading.
        self.stale_seconds = float(options.get(CONF_STALE, DEFAULT_STALE) or 0) * 60
        # Binary sensors that say whether a thermometer (or one of its probes) is really there:
        # a "connected" sensor, or a "charging" sensor for a probe sitting in its dock.
        self.link_entities: list[str] = list(options.get(CONF_LINKS, []))
        self._links: dict[str, list[str]] = {}

        # iKamands that Cook Manager talks to itself. Their pit and food probes join the
        # probe pool and each one is a grill controller, under ids like "ikamand:<host>:pit".
        self.ikamands: dict[str, Ikamand] = {
            host: Ikamand(host) for host in parse_hosts(options.get(CONF_IKAMAND))
        }
        self.probe_sources: list[str] = [
            *self.probe_entities,
            *(f"{IKAMAND_PREFIX}{host}:{channel}" for host in self.ikamands for channel in IKAMAND_CHANNELS),
        ]
        self.controller_sources: list[str] = [
            *self.controller_entities,
            *(f"{IKAMAND_PREFIX}{host}" for host in self.ikamands),
        ]
        self._polling = False
        self._ikamands_saved: dict[str, dict[str, Any]] | None = None

        self.slots: list[Slot] = []
        self.pits: dict[str, Pit] = {
            pit_id: Pit(id=pit_id, name=name, order=order)
            for order, (pit_id, name) in enumerate(parse_pits(options.get(CONF_PITS)).items())
        }
        self._ambients: set[str] | None = None
        self.recipes: dict[str, Recipe] = {}
        self.history: list[dict[str, Any]] = []
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._save_due: float | None = None  # monotonic time of the save that is on its way
        self._unsubs: list[Any] = []

    # ----- lifecycle ------------------------------------------------------

    async def async_setup(self) -> None:
        await self.async_reload_recipes()
        stored = await self._store.async_load() or {}
        self.history = list(stored.get("history", []))
        for item in stored.get("pits", []):
            pit = self.pits.get(item.get("id"))
            if pit is not None:
                self._restore_pit(pit, item)
        by_index = {item.get("index"): item for item in stored.get("slots", [])}
        for index in range(1, self.slot_count + 1):
            self.slots.append(self._restore_slot(index, by_index.get(index)))
        self._forget_removed_pits()
        for host, state in (stored.get("ikamands") or {}).items():
            if host in self.ikamands and isinstance(state, dict):
                self.ikamands[host].restore(state)
        # Home Assistant was away for a while, and the probes take a moment to come back.
        now = time.time()
        for slot in self.slots:
            if slot.cook is not None:
                slot.cook.resume(now)
        for pit in self.pits.values():
            if pit.watch is not None:
                pit.watch.resume(now)

        self._links = self._match_links()
        watched = sorted(set(self.probe_entities) | set(self.controller_entities) | set(self.link_entities))
        if watched:
            self._unsubs.append(async_track_state_change_event(self.hass, watched, self._on_source_change))
        self._unsubs.append(
            async_track_time_interval(self.hass, self._async_tick, timedelta(seconds=TICK_SECONDS))
        )
        self._unsubs.append(self.hass.bus.async_listen(NOTIFICATION_CLEARED, self._on_notification_cleared))
        if self.ikamands:
            # A cook that was running keeps its grill target on the controller.
            for slot in self.slots:
                device = self.ikamand_for(slot.controller)
                if device is not None and slot.cook is not None and slot.cook.status == CookStatus.COOKING:
                    device.want(slot.grill_target)
            for pit in self.pits.values():
                device = self.ikamand_for(pit.controller)
                if device is not None and pit.active:
                    device.want(pit.target)
            self._unsubs.append(
                async_track_time_interval(
                    self.hass, self._async_poll_ikamands, timedelta(seconds=IKAMAND_POLL_SECONDS)
                )
            )
            self.entry.async_create_background_task(
                self.hass, self._async_poll_ikamands(), "cook_manager_ikamand_first_poll"
            )

    async def async_unload(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._store.async_save(self._data_to_save())

    def _restore_slot(self, index: int, data: dict[str, Any] | None) -> Slot:
        slot = Slot(index=index)
        if not data:
            return slot
        slot.name = data.get("name") or ""
        slot.probe = data.get("probe")
        slot.grill_probe = data.get("grill_probe")
        slot.controller = data.get("controller")
        slot.recipe_id = data.get("recipe_id") if data.get("recipe_id") in self.recipes else None
        slot.doneness_id = data.get("doneness_id")
        slot.target = _stored_number(data.get("target"), DEFAULT_TARGET)
        slot.grill_target = _stored_number(data.get("grill_target"), DEFAULT_GRILL_TARGET)
        slot.weight_kg = _stored_number(data.get("weight_kg"), 0.0)
        slot.pit = data.get("pit") if data.get("pit") in self.pits else None
        slot.minutes = _stored_number(data.get("minutes"), 0.0)
        slot.turn = data.get("turn")
        slot.claimed_at = data.get("claimed_at")
        stored = data.get("notify") or [NOTIFY_STARTER]
        slot.notify = [stored] if isinstance(stored, str) else list(stored)
        slot.alerts = list(data["alerts"]) if data.get("alerts") is not None else None
        slot.started_by = data.get("started_by")
        if data.get("cook"):
            try:
                slot.cook = Cook.from_dict(
                    data["cook"], display_temp=self._display_temp, display_delta=self._display_delta
                )
            except (KeyError, TypeError, ValueError) as err:
                _LOGGER.warning("Cook %s could not be restored: %s", index, err)
        return slot

    def _restore_pit(self, pit: Pit, data: dict[str, Any]) -> None:
        pit.probe = data.get("probe")
        pit.controller = data.get("controller")
        pit.target = _stored_number(data.get("target"), DEFAULT_GRILL_TARGET)
        pit.started_by = data.get("started_by")
        if data.get("watch"):
            try:
                pit.watch = PitWatch.from_dict(
                    data["watch"], display_temp=self._display_temp, display_delta=self._display_delta
                )
                pit.watch.name = pit.name
            except (KeyError, TypeError, ValueError) as err:
                _LOGGER.warning("The watch on %s could not be restored: %s", pit.name, err)

    def _forget_removed_pits(self) -> None:
        """Take the devices of pits that are no longer in the setup options out of the registry."""
        registry = dr.async_get(self.hass)
        prefix = f"{self.entry.entry_id}_pit_"
        for device in dr.async_entries_for_config_entry(registry, self.entry.entry_id):
            for domain, identifier in device.identifiers:
                if domain == DOMAIN and identifier.startswith(prefix) and identifier[len(prefix) :] not in self.pits:
                    registry.async_remove_device(device.id)

    def _data_to_save(self) -> dict[str, Any]:
        self._save_due = None
        return {
            "slots": [slot.as_dict() for slot in self.slots],
            "pits": [pit.as_dict() for pit in self.pits.values()],
            "ikamands": {host: device.as_dict() for host, device in self.ikamands.items()},
            "history": self.history,
        }

    def _schedule_save(self, delay: float = SAVE_SECONDS) -> None:
        """Write the state within this many seconds.

        The store starts its wait again each time it is asked, and the tick asks more often
        than the wait is long. So a save that is already on its way is left alone: asked again
        before it was written, the store would never write while a cook runs.
        """
        due = time.monotonic() + delay
        if self._save_due is not None and self._save_due <= due:
            return
        self._save_due = due
        self._store.async_delay_save(self._data_to_save, delay)

    @callback
    def _notify_entities(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    @callback
    def async_refresh_entities(self) -> None:
        self._notify_entities()

    # ----- recipes --------------------------------------------------------

    async def async_reload_recipes(self) -> None:
        builtin = Path(__file__).parent / "recipes" / "builtin.yaml"
        user_dir = Path(self.hass.config.path(USER_RECIPE_DIR))
        recipes, problems = await self.hass.async_add_executor_job(load_recipe_files, builtin, user_dir)
        for problem in problems:
            _LOGGER.warning("Recipe skipped: %s", problem)
        self.recipes = recipes
        self._notify_entities()

    def recipe_labels(self) -> dict[str, str]:
        """Recipe id -> label, unique labels, sorted by category then name."""
        labels: dict[str, str] = {}
        used: set[str] = set()
        for recipe in sorted(self.recipes.values(), key=lambda r: (r.category, r.name.lower())):
            label = recipe.name if recipe.name not in used else f"{recipe.name} ({recipe.id})"
            used.add(label)
            labels[recipe.id] = label
        return labels

    # ----- probes ---------------------------------------------------------

    def _display_temp(self, celsius: float) -> float:
        return TemperatureConverter.convert(
            celsius, UnitOfTemperature.CELSIUS, self.hass.config.units.temperature_unit
        )

    def _display_delta(self, celsius: float) -> float:
        unit = self.hass.config.units.temperature_unit
        if TemperatureDeltaConverter is not None:
            return TemperatureDeltaConverter.convert(celsius, UnitOfTemperature.CELSIUS, unit)
        return TemperatureConverter.convert_interval(celsius, UnitOfTemperature.CELSIUS, unit)

    def ikamand_for(self, source: str | None) -> Ikamand | None:
        """The iKamand behind a built-in probe or controller id."""
        if not source or not source.startswith(IKAMAND_PREFIX):
            return None
        host = source[len(IKAMAND_PREFIX) :]
        if host not in self.ikamands:
            host = host.rsplit(":", 1)[0]
        return self.ikamands.get(host)

    def _ikamand_label(self, source: str) -> str:
        rest = source[len(IKAMAND_PREFIX) :]
        channel = "" if rest in self.ikamands else rest.rsplit(":", 1)[-1]
        host = rest if not channel else rest.rsplit(":", 1)[0]
        label = "iKamand" if len(self.ikamands) <= 1 else f"iKamand {host}"
        if channel == "pit":
            return f"{label} pit"
        if channel:
            return f"{label} probe {channel[1:]}"
        return label

    def resolve_source(self, value: str | None) -> str | None:
        """Accept one of Cook Manager's own iKamand entities in place of a built-in id."""
        if not value or value.startswith(IKAMAND_PREFIX) or not self.ikamands:
            return value
        entry = er.async_get(self.hass).async_get(value)
        if entry is None or entry.config_entry_id != self.entry.entry_id:
            return value
        for host in self.ikamands:
            prefix = f"{self.entry.entry_id}_ikamand_{host}_"
            if entry.unique_id.startswith(prefix):
                key = entry.unique_id[len(prefix) :]
                if key == "climate":
                    return f"{IKAMAND_PREFIX}{host}"
                if key in IKAMAND_CHANNELS:
                    return f"{IKAMAND_PREFIX}{host}:{key}"
        return value

    async def _async_poll_ikamands(self, _now: datetime | None = None) -> None:
        if self._polling:
            return
        self._polling = True
        try:
            await asyncio.gather(*(device.async_update() for device in self.ikamands.values()))
        finally:
            self._polling = False
        # A target or a boost set on the device's own entities is kept over a restart too.
        asked = {host: device.as_dict() for host, device in self.ikamands.items()}
        if asked != self._ikamands_saved:
            self._ikamands_saved = asked
            self._schedule_save(SAVE_SOON_SECONDS)
        self._notify_entities()

    def _match_links(self) -> dict[str, list[str]]:
        """Probe entity -> the link sensors that speak for it.

        A link sensor speaks for the probes on its own device. One with a probe number in its
        entity id ("..._probe_2_connected") speaks only for the probes with the same number.
        """
        registry = er.async_get(self.hass)
        links: dict[str, list[str]] = {}
        for link in self.link_entities:
            link_entry = registry.async_get(link)
            if link_entry is None or link_entry.device_id is None:
                continue
            number = _PROBE_NUMBER.search(link)
            for probe in self.probe_entities:
                probe_entry = registry.async_get(probe)
                if probe_entry is None or probe_entry.device_id != link_entry.device_id:
                    continue
                if number is not None:
                    probe_number = _PROBE_NUMBER.search(probe)
                    if probe_number is None or probe_number.group(1) != number.group(1):
                        continue
                links.setdefault(probe, []).append(link)
        return links

    def _link_down(self, entity_id: str) -> bool:
        """True when a link sensor says this probe is docked or its thermometer is gone."""
        for link in self._links.get(entity_id, ()):
            state = self.hass.states.get(link)
            if state is None:
                continue
            if state.attributes.get(ATTR_DEVICE_CLASS) in LINK_DOCKED_CLASSES:
                if state.state == "on":
                    return True
            elif (
                state.state != "on"
                and (dt_util.utcnow() - state.last_changed).total_seconds() > LINK_GRACE_SECONDS
            ):
                return True
        return False

    def reading(self, entity_id: str | None) -> float | None:
        """Current reading of a probe in Celsius, None when there is no usable reading."""
        if not entity_id:
            return None
        if entity_id.startswith(IKAMAND_PREFIX):
            device = self.ikamand_for(entity_id)
            channel = entity_id.rsplit(":", 1)[-1]
            if device is None or channel not in IKAMAND_CHANNELS:
                return None
            return device.temperature(channel)
        state = self.hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        if entity_id.startswith("climate."):
            raw: Any = state.attributes.get("current_temperature")
            unit = self.hass.config.units.temperature_unit
        else:
            if self.stale_seconds and (dt_util.utcnow() - state.last_reported).total_seconds() > self.stale_seconds:
                return None
            if self._link_down(entity_id):
                return None
            raw = state.state
            unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(value) or any(abs(value - ignored) < 0.05 for ignored in self._ignored):
            return None
        if unit not in _TEMP_UNITS:
            unit = self.hass.config.units.temperature_unit
        return TemperatureConverter.convert(value, unit, UnitOfTemperature.CELSIUS)

    def controller_reading(self, source: str | None) -> tuple[float | None, float | None] | None:
        """(target in Celsius, output in percent) of a grill controller, for the cook record.

        A built-in iKamand reports its fan output. A climate entity has no output figure, so
        heating counts as 100 and idle or off as 0.
        """
        if not source:
            return None
        device = self.ikamand_for(source)
        if device is not None:
            if not device.online:
                return (None, None)
            return (device.target, device.fan)
        state = self.hass.states.get(source)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return (None, None)
        target: float | None = None
        try:
            target = TemperatureConverter.convert(
                float(state.attributes.get("temperature")),
                self.hass.config.units.temperature_unit,
                UnitOfTemperature.CELSIUS,
            )
        except (TypeError, ValueError):
            target = None
        action = state.attributes.get("hvac_action")
        output = 100.0 if action == "heating" else 0.0 if action in ("idle", "off") else None
        return (target, output)

    def _labels(self, entity_ids: list[str]) -> dict[str, str]:
        labels: dict[str, str] = {}
        used: set[str] = set()
        for entity_id in entity_ids:
            if entity_id.startswith(IKAMAND_PREFIX):
                label = self._ikamand_label(entity_id)
            else:
                state = self.hass.states.get(entity_id)
                label = state.name if state is not None else entity_id
            if label in used or label == OPTION_NONE:
                label = f"{label} ({entity_id})"
            used.add(label)
            labels[entity_id] = label
        return labels

    def probe_labels(self) -> dict[str, str]:
        return self._labels(self.probe_sources)

    def controller_labels(self) -> dict[str, str]:
        return self._labels(self.controller_sources)

    def online_probes(self) -> list[str]:
        return [entity_id for entity_id in self.probe_sources if self.reading(entity_id) is not None]

    def probe_users(self, *, slot: Slot | None = None, pit: Pit | None = None) -> dict[str, str]:
        """Probes in use -> by what: the meat probe of a running cook, the probe of a lit pit.

        `slot` and `pit` are left out: what they use themselves is theirs to choose again.
        """
        users: dict[str, str] = {}
        for other in self.slots:
            if other is not slot and other.probe and other.cook is not None and other.cook.active:
                users[other.probe] = other.cook.name
        for other_pit in self.pits.values():
            if other_pit is not pit and other_pit.probe and other_pit.active:
                users.setdefault(other_pit.probe, other_pit.name)
        return users

    def probe_options(
        self, current: str | None, *, slot: Slot | None = None, pit: Pit | None = None, meat: bool = False
    ) -> list[str]:
        """Choices for a probe select: None, every free probe with a reading, and the current one.

        A meat probe that a running cook is using is not offered to another cook or as a grill
        probe. For a meat probe the probe of a lit pit is left out too, and so are the ambient
        sensors of wireless probes, which read the air and not the meat.
        """
        labels = self.probe_labels()
        users = self.probe_users(slot=slot, pit=pit)
        if not meat:
            meat_probes = {
                other.probe for other in self.slots if other.cook is not None and other.cook.active
            }
            users = {entity_id: by for entity_id, by in users.items() if entity_id in meat_probes}
        options = [OPTION_NONE]
        for entity_id in self.probe_sources:
            if entity_id == current:
                options.append(labels[entity_id])
            elif entity_id in users or (meat and self._is_ambient(entity_id)):
                continue
            elif self.reading(entity_id) is not None:
                options.append(labels[entity_id])
        if current and current not in labels:
            options.append(current)
        return options

    @staticmethod
    def entity_for_label(labels: dict[str, str], label: str) -> str | None:
        if label == OPTION_NONE:
            return None
        for entity_id, known in labels.items():
            if known == label:
                return entity_id
        return label if "." in label or label.startswith(IKAMAND_PREFIX) else None

    # ----- slot settings --------------------------------------------------

    def slot(self, index: int) -> Slot:
        if not 1 <= index <= len(self.slots):
            raise HomeAssistantError(f"There is no cook slot {index}")
        return self.slots[index - 1]

    def set_name(self, slot: Slot, name: str) -> None:
        slot.name = name.strip()
        if slot.cook is not None and slot.cook.active and slot.name:
            slot.cook.name = slot.name
        self._changed()

    def ambient_for(self, probe: str | None) -> str | None:
        """The ambient sensor of a wireless meat probe: same device, same probe number."""
        if not probe or probe.startswith(IKAMAND_PREFIX) or "ambient" in probe:
            return None
        registry = er.async_get(self.hass)
        entry = registry.async_get(probe)
        if entry is None or entry.device_id is None:
            return None
        number = _PROBE_NUMBER.search(probe)
        for other in self.probe_entities:
            if other == probe or "ambient" not in other:
                continue
            other_entry = registry.async_get(other)
            if other_entry is None or other_entry.device_id != entry.device_id:
                continue
            other_number = _PROBE_NUMBER.search(other)
            if (number.group(1) if number else None) == (other_number.group(1) if other_number else None):
                return other
        return None

    def _is_ambient(self, entity_id: str | None) -> bool:
        """True for a sensor that is some probe's ambient sensor."""
        if self._ambients is None:
            found = {self.ambient_for(probe) for probe in self.probe_entities}
            self._ambients = {ambient for ambient in found if ambient}
        return bool(entity_id) and entity_id in self._ambients

    def meat_ambient(self, slot: Slot) -> str | None:
        """The meat probe's own ambient sensor, when the slot's grill probe is another one.

        Beside a pit probe it shows the meat going on the grill and coming off it.
        """
        ambient = self.ambient_for(slot.probe)
        return ambient if ambient and ambient != slot.grill_probe else None

    def _sync_follows(self, slot: Slot) -> None:
        if slot.cook is not None and slot.cook.active:
            slot.cook.grill_follows_meat = bool(slot.grill_probe) and slot.grill_probe == self.ambient_for(slot.probe)
            slot.cook.has_ambient = self.meat_ambient(slot) is not None

    def set_probe(self, slot: Slot, entity_id: str | None) -> None:
        slot.probe = entity_id
        if slot.cook is not None and slot.cook.active:
            slot.cook.expects_meat = entity_id is not None
        # A wireless probe brings its own ambient sensor: use it as the grill probe, unless
        # the slot has a grill probe of another kind chosen already.
        ambient = self.ambient_for(entity_id)
        pit = self.pit_of(slot)
        if pit is not None and pit.probe:
            pass  # the pit's own probe reads the grill; the ambient is read beside it
        elif ambient and (slot.grill_probe is None or self._is_ambient(slot.grill_probe)):
            slot.grill_probe = ambient
            self._sync_grill_target(slot)
        self._sync_follows(slot)
        self._changed()

    def set_grill_probe(self, slot: Slot, entity_id: str | None) -> None:
        pit = self.pit_of(slot)
        if pit is not None:
            self.set_pit_probe(pit, entity_id)
            return
        slot.grill_probe = entity_id
        self._sync_grill_target(slot)
        self._sync_follows(slot)
        self._changed()

    async def async_set_controller(self, slot: Slot, entity_id: str | None) -> None:
        pit = self.pit_of(slot)
        if pit is not None:
            await self.async_set_pit_controller(pit, entity_id)
            return
        slot.controller = entity_id
        self._sync_grill_target(slot)
        if entity_id and slot.cook is not None and slot.cook.active:
            await self._async_set_controller_temp(slot, slot.grill_target)
        self._changed()

    def set_recipe(self, slot: Slot, recipe_id: str | None) -> None:
        slot.recipe_id = recipe_id
        recipe = self.recipes.get(recipe_id) if recipe_id else None
        if recipe is None:
            slot.doneness_id = None
        else:
            slot.doneness_id = recipe.doneness[0].id if recipe.doneness else None
            target = recipe.default_target()
            if target is not None:
                slot.target = target
            grill = recipe.stages[0].grill_temp if recipe.stages else None
            grill = grill if grill is not None else recipe.grill_temp
            pit = self.pit_of(slot)
            if grill is not None and pit is None:
                slot.grill_target = grill
            elif grill is not None and not pit.active and not self._pit_claims(pit, but=slot):
                # In a pit the target is the pit's. The recipe sets it while the pit is not
                # lit and no other cook is waiting in it; a lit pit stays as it was set.
                pit.target = grill
                self._follow_pit(slot)
        self._changed()

    def recipe_grill(self, slot: Slot) -> float | None:
        """The grill temperature the slot's recipe starts at, if it names one."""
        recipe = self.recipes.get(slot.recipe_id) if slot.recipe_id else None
        if recipe is None:
            return None
        grill = recipe.stages[0].grill_temp if recipe.stages else None
        return grill if grill is not None else recipe.grill_temp

    def set_doneness(self, slot: Slot, doneness_id: str | None) -> None:
        recipe = self.recipes.get(slot.recipe_id) if slot.recipe_id else None
        if recipe is None or not recipe.doneness:
            return
        slot.doneness_id = doneness_id
        target = recipe.target_for(doneness_id)
        if target is not None:
            self.set_target(slot, target)
        self._changed()

    def configure_slot(
        self,
        slot: Slot,
        *,
        notify: list[str] | None = None,
        alerts: list[str] | None = None,
        reset_alerts: bool = False,
        turn: bool | None = None,
    ) -> None:
        """Settings of a cook slot that are not entities: who gets its alerts, and which alerts."""
        if turn is not None:
            slot.turn = turn
            if slot.cook is not None and slot.cook.active and slot.cook.timed:
                slot.cook.turn_at = 0.5 if turn else None
        if notify is not None:
            slot.notify = list(dict.fromkeys(notify)) or [NOTIFY_STARTER]
        if reset_alerts:
            slot.alerts = None
        elif alerts is not None:
            slot.alerts = [key for key in ALERT_GROUPS if key in alerts]
        self._changed()

    def slot_alerts(self, slot: Slot) -> list[str]:
        return slot.alerts if slot.alerts is not None else self.default_alerts

    def set_weight(self, slot: Slot, weight_kg: float) -> None:
        slot.weight_kg = weight_kg
        if slot.cook is not None and slot.cook.active:
            slot.cook.weight_kg = weight_kg or None
        self._changed()

    def set_minutes(self, slot: Slot, minutes: float) -> None:
        """Minutes for a cook by the clock; 0 cooks to a temperature. A running cook follows."""
        slot.minutes = max(float(minutes), 0.0)
        if slot.minutes > 0 and slot.cook is not None and slot.cook.active and slot.cook.timed:
            slot.cook.set_minutes(slot.minutes)
        self._changed()

    def turn_wanted(self, slot: Slot) -> bool:
        """Whether a cook by the clock in this slot reminds to turn the meat half-way."""
        if slot.turn is not None:
            return slot.turn
        recipe = self.recipes.get(slot.recipe_id) if slot.recipe_id else None
        return bool(recipe and recipe.turn_at)

    def set_target(self, slot: Slot, target: float) -> None:
        slot.target = target
        if slot.cook is not None and slot.cook.active:
            slot.cook.set_target(target)
        self._changed()

    async def async_set_grill_target(self, slot: Slot, grill_target: float) -> None:
        pit = self.pit_of(slot)
        if pit is not None:
            await self.async_set_pit_target(pit, grill_target)
            return
        slot.grill_target = grill_target
        self._sync_grill_target(slot)
        if slot.controller and slot.cook is not None and slot.cook.active:
            await self._async_set_controller_temp(slot, grill_target)
        self._changed()

    def _sync_grill_target(self, slot: Slot) -> None:
        """A running cook watches the grill only when a grill probe or controller is chosen."""
        if slot.cook is None or not slot.cook.active:
            return
        wanted = slot.grill_target if (slot.grill_probe or slot.controller) else None
        slot.cook.set_grill_target(wanted, time.time())

    def doneness_options(self, slot: Slot) -> list[str]:
        recipe = self.recipes.get(slot.recipe_id) if slot.recipe_id else None
        if recipe is None or not recipe.doneness:
            return [OPTION_STANDARD]
        return [item.name for item in recipe.doneness]

    def doneness_label(self, slot: Slot) -> str:
        recipe = self.recipes.get(slot.recipe_id) if slot.recipe_id else None
        if recipe is None or not recipe.doneness:
            return OPTION_STANDARD
        for item in recipe.doneness:
            if item.id == slot.doneness_id:
                return item.name
        return recipe.doneness[0].name

    def recipe_label(self, slot: Slot) -> str:
        if slot.recipe_id and slot.recipe_id in self.recipes:
            return self.recipe_labels()[slot.recipe_id]
        return OPTION_MANUAL

    def _changed(self) -> None:
        """Something was started, stopped or set: on disk within moments, a power cut may follow."""
        self._schedule_save(SAVE_SOON_SECONDS)
        self._notify_entities()

    # ----- pits -----------------------------------------------------------

    def pit(self, value: str) -> Pit:
        """A pit by its id or its name."""
        pit = self.pits.get(value) or self.pits.get(slugify(value))
        if pit is None:
            raise HomeAssistantError(f"There is no pit '{value}'")
        return pit

    def pit_of(self, slot: Slot) -> Pit | None:
        return self.pits.get(slot.pit) if slot.pit else None

    def pit_slots(self, pit: Pit, *, cooking: bool = False) -> list[Slot]:
        """The slots in a pit; with `cooking`, only those whose meat is on the grill."""
        return [
            slot
            for slot in self.slots
            if slot.pit == pit.id
            and (not cooking or (slot.cook is not None and slot.cook.status == CookStatus.COOKING))
        ]

    def pit_labels(self) -> dict[str, str]:
        return {pit.id: pit.name for pit in self.pits.values()}

    def _pit_claims(self, pit: Pit, *, but: Slot | None = None) -> list[Slot]:
        """Slots in the pit that someone has taken for a cook, running or not."""
        return [
            slot
            for slot in self.pit_slots(pit)
            if slot is not but and (slot.claimed_at is not None or (slot.cook is not None and slot.cook.active))
        ]

    def _follow_pit(self, slot: Slot) -> None:
        """A slot in a pit takes the pit's grill probe, target and controller."""
        pit = self.pit_of(slot)
        cook = slot.cook if slot.cook is not None and slot.cook.active else None
        if pit is None:
            if cook is not None:
                cook.quiet_grill = False
            return
        slot.controller = pit.controller
        slot.grill_target = pit.target
        if pit.probe:
            slot.grill_probe = pit.probe
        self._sync_grill_target(slot)
        self._sync_follows(slot)
        if cook is not None:
            # The pit sends the grill alerts, once for all its cooks.
            cook.quiet_grill = pit.active and pit.probe is not None

    async def async_set_pit(self, slot: Slot, pit_id: str | None) -> None:
        """Put a slot in a pit, or take it out of one.

        Taken out of every pit it keeps the grill probe, target and controller it had there.
        Moved to another pit it takes that pit's, and does not go on reading the pit it left.
        """
        left = self.pit_of(slot)
        slot.pit = pit_id if pit_id in self.pits else None
        pit = self.pit_of(slot)
        if pit is not None and left is not None and left is not pit and left.probe and slot.grill_probe == left.probe:
            slot.grill_probe = self.ambient_for(slot.probe)
        if pit is not None and slot.cook is not None and slot.cook.status == CookStatus.COOKING:
            await self.async_light_pit(pit, slot.started_by)
        self._follow_pit(slot)
        self._changed()

    def set_pit_probe(self, pit: Pit, entity_id: str | None) -> None:
        old, pit.probe = pit.probe, entity_id
        for slot in self.pit_slots(pit):
            if entity_id is None and slot.grill_probe == old:
                # No pit probe: a wireless meat probe goes back to its own ambient sensor.
                slot.grill_probe = self.ambient_for(slot.probe)
            self._follow_pit(slot)
        self._changed()

    async def async_set_pit_controller(self, pit: Pit, entity_id: str | None) -> None:
        old, pit.controller = pit.controller, entity_id
        for slot in self.pit_slots(pit):
            self._follow_pit(slot)
        if pit.active and old != entity_id:
            await self._async_stop_source(old, but=pit)
            if entity_id:
                await self._async_set_source_temp(entity_id, pit.target)
        self._changed()

    async def async_set_pit_target(self, pit: Pit, target: float) -> None:
        pit.target = target
        if pit.watch is not None:
            pit.watch.set_target(target, time.time())
        for slot in self.pit_slots(pit):
            self._follow_pit(slot)
        if pit.active and pit.controller:
            await self._async_set_source_temp(pit.controller, target)
        self._changed()

    async def async_light_pit(self, pit: Pit, user_id: str | None = None) -> None:
        """Start watching a pit: its controller is handed the target and its alerts are sent.

        A pit that is lit and idle, its cooks over, is watched afresh.
        """
        if pit.watch is not None:
            if pit.watch.idle:
                pit.watch.wake(time.time())
                self._fire_pit(pit, "pit_lit", f"{pit.name}: in use again")
                self._changed()
            return
        pit.started_by = user_id
        pit.watch = PitWatch(
            name=pit.name,
            target=pit.target,
            tolerance=self.grill_tolerance,
            display_temp=self._display_temp,
            display_delta=self._display_delta,
        )
        pit.watch.start(time.time())
        for slot in self.pit_slots(pit):
            self._follow_pit(slot)
        if pit.controller:
            await self._async_set_source_temp(pit.controller, pit.target)
        self._fire_pit(pit, "pit_lit", f"{pit.name}: lit")
        self._changed()

    async def async_stop_pit(self, pit: Pit, *, force: bool = False) -> None:
        """Stop watching a pit and let its controller go. Not while meat is cooking in it."""
        if not pit.active:
            return
        if not force and self.pit_slots(pit, cooking=True):
            raise HomeAssistantError(f"A cook is still on in {pit.name}. Stop it first.")
        await self._async_clear_pit_notification(pit)
        pit.watch = None
        for slot in self.pit_slots(pit):
            self._follow_pit(slot)
        await self._async_stop_source(pit.controller, but=pit)
        self._fire_pit(pit, "pit_out", f"{pit.name}: no longer watched")
        self._changed()

    async def _async_idle_pit(self, pit: Pit) -> None:
        """The last cook on the pit's grill is over: it stays lit, and its alerts stop.

        The meat may go back on (a sear after a rest), so the fire and its controller are left
        alone. It goes out by hand, when it has cooled, or after a couple of hours.
        """
        if pit.watch is None or pit.watch.idle:
            return
        await self._async_clear_pit_notification(pit)
        pit.watch.rest(time.time())
        self._fire_pit(pit, "pit_idle", f"{pit.name}: nothing on, no more alerts")
        self._changed()

    def _fire_pit(self, pit: Pit, event_type: str, message: str, data: dict[str, Any] | None = None) -> None:
        self.hass.bus.async_fire(
            EVENT_COOK,
            {"slot": None, "pit": pit.id, "name": pit.name, "type": event_type, "message": message, **(data or {})},
        )

    async def _async_handle_pit_events(self, pit: Pit, events: list[CookEvent]) -> None:
        for event in events:
            self._fire_pit(pit, event.type, event.message, event.data)
            if event.notify and any(event.type in ALERT_GROUPS[key] for key in self.default_alerts):
                await self._async_notify_pit(pit, event)

    def _blank(self, slot: Slot) -> None:
        """Clear a slot of what the last cook left in it."""
        fresh = Slot(index=slot.index)
        for key in (
            "name", "probe", "grill_probe", "controller", "recipe_id", "doneness_id", "target", "grill_target",
            "weight_kg", "pit", "minutes", "turn", "claimed_at", "notify", "alerts", "started_by", "cook", "notice",
        ):  # fmt: skip
            setattr(slot, key, getattr(fresh, key))

    def _free_slot(self) -> Slot | None:
        """The slot for the next cook.

        One nobody holds, the longest unused first: a slot is held from "Add a cook" until its
        cook is stopped. Failing that one that was taken and never started (not in the last few
        minutes, when someone may still be setting it up); failing that the cook that finished
        longest ago.
        """
        now = time.time()

        def idle(slot: Slot) -> bool:
            return slot.cook is None or slot.cook.status == CookStatus.IDLE

        def last_used(slot: Slot) -> float:
            finished = slot.cook.finished_at if slot.cook is not None else None
            return max(slot.claimed_at or 0.0, finished or 0.0)

        free = [slot for slot in self.slots if idle(slot) and slot.claimed_at is None]
        if free:
            return min(free, key=last_used)
        stale = [slot for slot in self.slots if idle(slot) and now - last_used(slot) > _CLAIM_SECONDS]
        if stale:
            return min(stale, key=last_used)
        done = [slot for slot in self.slots if slot.cook is not None and slot.cook.status == CookStatus.DONE]
        return min(done, key=last_used) if done else None

    async def async_new_cook(self, pit_id: str | None = None) -> Slot:
        """A slot for a new cook, cleared of what the last one left in it, in the pit asked for."""
        if pit_id is not None and pit_id not in self.pits:
            raise HomeAssistantError(f"There is no pit '{pit_id}'")
        slot = self._free_slot()
        if slot is None:
            raise HomeAssistantError(
                f"All {len(self.slots)} cook slots are in use. Finish one, or raise Cook slots in the setup options."
            )
        await self.async_stop(slot)  # a finished cook leaves: its alert goes with it
        self._blank(slot)
        slot.pit = pit_id
        slot.claimed_at = time.time()
        self._follow_pit(slot)
        self._changed()
        return slot

    async def async_release(self, slot: Slot) -> None:
        """Give a slot back: the cook in it is over and its settings are not wanted again."""
        if slot.cook is not None and slot.cook.active:
            raise HomeAssistantError(f"{slot.cook.name} is still cooking. Stop it first.")
        await self.async_stop(slot)
        self._blank(slot)
        self._changed()

    # ----- cook commands --------------------------------------------------

    async def async_start(self, slot: Slot, user_id: str | None = None) -> None:
        if slot.cook is not None and slot.cook.active:
            await self.async_stop(slot)
        slot.started_by = user_id
        slot.claimed_at = slot.claimed_at or time.time()
        recipe = self.recipes.get(slot.recipe_id) if slot.recipe_id else None
        pit = self.pit_of(slot)
        if pit is not None:
            await self.async_light_pit(pit, user_id)
            self._follow_pit(slot)
        timed = slot.minutes > 0
        stages = timed_stages(slot.minutes, recipe) if timed else build_stages(recipe)
        if timed:
            turn_at = 0.5 if self.turn_wanted(slot) else None
        else:
            turn_at = recipe.turn_at / 100 if recipe and recipe.turn_at else None
        watch_grill = bool(slot.grill_probe or slot.controller)
        cook = Cook(
            name=slot.name or (recipe.name if recipe else f"Cook {slot.index}"),
            stages=stages,
            target=slot.target,
            carryover=recipe.carryover if recipe else 0.0,
            grill_target=slot.grill_target if watch_grill else None,
            recipe_id=recipe.id if recipe else None,
            recipe_name=recipe.name if recipe else None,
            doneness=self.doneness_label(slot) if recipe and recipe.doneness else None,
            expects_meat=slot.probe is not None,
            grill_follows_meat=bool(slot.grill_probe) and slot.grill_probe == self.ambient_for(slot.probe),
            has_ambient=self.meat_ambient(slot) is not None,
            turn_at=turn_at,
            timed=timed,
            quiet_grill=pit is not None and pit.probe is not None,
            weight_kg=slot.weight_kg or None,
            pre_alert=self.pre_alert,
            grill_tolerance=self.grill_tolerance,
            display_temp=self._display_temp,
            display_delta=self._display_delta,
        )
        slot.cook = cook
        slot.notice = None
        slot.notice_dismissed = False
        events = cook.start(time.time())
        await self._async_handle_events(slot, events)
        if slot.controller and stages[0].grill_temp is None and cook.grill_target is not None:
            await self._async_set_controller_temp(slot, cook.grill_target)
        self._changed()

    async def async_stop(self, slot: Slot) -> None:
        if slot.cook is None:
            return
        events = slot.cook.stop(time.time())
        await self._async_handle_events(slot, events)
        self._changed()

    async def async_next_stage(self, slot: Slot) -> None:
        if slot.cook is None or not slot.cook.active:
            return
        events = slot.cook.next_stage(time.time())
        await self._async_handle_events(slot, events)
        self._changed()

    async def async_previous_stage(self, slot: Slot) -> None:
        """Back a stage: out of a rest that began too soon, or a finished cook back to cooking."""
        if slot.cook is None:
            return
        events = slot.cook.previous_stage(time.time())
        if not events:
            return
        await self._async_handle_events(slot, events)
        self._changed()

    # ----- the tick -------------------------------------------------------

    @callback
    def _on_source_change(self, _event: Event[EventStateChangedData]) -> None:
        self._notify_entities()

    async def _async_tick(self, _now: datetime | None = None) -> None:
        now = time.time()
        any_active = False
        for slot in self.slots:
            cook = slot.cook
            if cook is None or cook.status == CookStatus.IDLE:
                continue
            events = cook.update(
                now,
                self.reading(slot.probe),
                self.reading(slot.grill_probe),
                self.controller_reading(slot.controller),
                self.reading(self.meat_ambient(slot)),
            )
            if cook.status == CookStatus.DONE and not events:
                if self._finished_with(slot, cook, now):
                    await self.async_stop(slot)  # served and cleared away: the slot is free
                continue
            any_active = True
            if events:
                await self._async_handle_events(slot, events)
            await self._async_refresh_notification(slot, now)
        for pit in self.pits.values():
            if pit.watch is None:
                continue
            any_active = True
            events = pit.watch.update(now, self.reading(pit.probe), self.controller_reading(pit.controller))
            if events:
                await self._async_handle_pit_events(pit, events)
            if pit.watch.spent(now) and not self.pit_slots(pit, cooking=True):
                await self.async_stop_pit(pit)  # cold, or left idle: the fire is over
        if any_active:
            self._schedule_save()
        self._notify_entities()

    def _finished_with(self, slot: Slot, cook: Cook, now: float) -> bool:
        """A done cook that can leave its slot: its probe is out of the meat, or it is long over."""
        since = now - (cook.finished_at if cook.finished_at is not None else now)
        if since >= DONE_CLEAR_LIMIT:
            return True
        if since < DONE_CLEAR_SECONDS:
            return False
        return slot.probe is None or cook.probe_out or self.reading(slot.probe) is None

    async def _async_handle_events(self, slot: Slot, events: list[CookEvent]) -> None:
        cook = slot.cook
        if cook is not None:
            cook.log_events(time.time(), events)
        for event in events:
            self.hass.bus.async_fire(
                EVENT_COOK,
                {
                    "slot": slot.index,
                    "name": cook.name if cook else slot.name,
                    "type": event.type,
                    "message": event.message,
                    **event.data,
                },
            )
            pit = self.pit_of(slot)
            if pit is not None and event.type == EVENT_STAGE and not event.data.get("rest"):
                await self.async_light_pit(pit, slot.started_by)  # cooking again after a rest
                self._follow_pit(slot)
            if pit is not None and event.type == EVENT_STAGE and event.data.get("grill_temp") is not None:
                # One pit, one temperature. A recipe stage moves it while this is the one cook
                # in the pit. Beside other cooks the pit stays as it was set, unless this cook
                # is moving on to a stage the others are at already and that asks for the same
                # (two fillets going on to their sear).
                wanted = float(event.data["grill_temp"])
                others = [other for other in self.pit_slots(pit, cooking=True) if other is not slot]
                agreed = bool(event.data.get("stage_index")) and all(
                    other.cook is not None and other.cook.stage is not None and other.cook.stage.grill_temp == wanted
                    for other in others
                )
                if not others or agreed:
                    await self.async_set_pit_target(pit, wanted)
                self._follow_pit(slot)
            elif event.type == EVENT_STAGE and event.data.get("grill_temp") is not None:
                slot.grill_target = float(event.data["grill_temp"])
                if slot.controller:
                    await self._async_set_controller_temp(slot, slot.grill_target)
            elif (
                event.type == EVENT_STAGE
                and event.data.get("resumed")
                and slot.controller
                and cook is not None
                and cook.grill_target is not None
            ):
                # Cooking again after a rest, which had let the controller go.
                await self._async_set_controller_temp(slot, cook.grill_target)
            ended = event.type == EVENT_DONE or (event.type == EVENT_STOPPED and event.data.get("was_active"))
            if ended or (event.type == EVENT_STAGE and event.data.get("rest")):
                await self._async_release_controller(slot)
            if cook is not None and ended:
                await self._async_record_cook(slot, cook)
            if event.type == EVENT_STOPPED:
                await self._async_clear_notification(slot)
                # The slot is free for the next cook, which may be someone else's: its alerts
                # go to whoever starts it. What was set up stays, for cooking the same again.
                slot.notify = [NOTIFY_STARTER]
                slot.claimed_at = None
            elif event.notify and any(
                event.type in ALERT_GROUPS[key] for key in self.slot_alerts(slot)
            ):
                await self._async_notify(slot, cook, event)

    async def _async_record_cook(self, slot: Slot, cook: Cook) -> None:
        """Write the finished cook to its own file and add it to the history index."""
        if cook.started_at is None or cook.finished_at is None:
            return
        if cook.finished_at - cook.started_at < _MIN_HISTORY_SECONDS:
            return
        labels = {**self.probe_labels(), **self.controller_labels()}
        record = cook.record()
        record["sources"] = {
            key: {"entity_id": entity_id, "name": labels.get(entity_id, entity_id)} if entity_id else None
            for key, entity_id in (
                ("probe", slot.probe),
                ("grill_probe", slot.grill_probe),
                ("ambient", self.meat_ambient(slot)),
                ("grill_controller", slot.controller),
            )
        }
        pit = self.pit_of(slot)
        record["pit"] = pit.name if pit else None
        if slot.controller:
            built_in = self.ikamand_for(slot.controller) is not None
            record["controller"] = {
                "kind": "ikamand" if built_in else "climate",
                "output": "fan percent" if built_in else "heating as 100, idle or off as 0",
            }
        # A cook brought back from done and finished again goes to the file it had. Any other
        # cook gets a file of its own: two of the same name started in the same minute would
        # otherwise share one, and deleting either would take the other's curve with it.
        earlier = next((item for item in self.history if item.get("started_at") == cook.started_at), None)
        filename: str | None = earlier.get("file") if earlier else None
        if filename is None:
            started = dt_util.as_local(dt_util.utc_from_timestamp(cook.started_at))
            slug = re.sub(r"[^a-z0-9]+", "_", cook.name.lower()).strip("_") or "cook"
            taken = {item.get("file") for item in self.history}
            stem = f"{started:%Y%m%d-%H%M}_{slug}"
            filename = f"{stem}.json"
            number = 1
            while filename in taken:
                number += 1
                filename = f"{stem}_{number}.json"
        folder = Path(self.hass.config.path(COOK_RECORD_DIR))
        try:
            await self.hass.async_add_executor_job(_write_record, folder / filename, record)
        except OSError as err:
            _LOGGER.warning("Cook record %s could not be written: %s", filename, err)
            filename = None
        # A cook brought back from done and finished again replaces its earlier entry.
        self.history = [item for item in self.history if item.get("started_at") != cook.started_at]
        self.history.insert(0, {**cook.summary(), "pit": pit.name if pit else None, "file": filename})
        dropped = [item["file"] for item in self.history[HISTORY_LIMIT:] if item.get("file")]
        del self.history[HISTORY_LIMIT:]
        for name in dropped:  # off the end of the list: its file goes too
            try:
                await self.hass.async_add_executor_job(partial((folder / name).unlink, missing_ok=True))
            except OSError as err:
                _LOGGER.warning("Cook record %s could not be removed: %s", name, err)

    def history_list(self) -> list[dict[str, Any]]:
        """Finished cooks, newest first, each with the icon of its recipe."""
        cooks = []
        for item in self.history:
            recipe = self.recipes.get(item.get("recipe_id") or "")
            icon = DEFAULT_STYLE[0]
            if recipe is not None:
                icon = recipe.icon or CATEGORY_STYLE.get(recipe.category, DEFAULT_STYLE)[0]
            cooks.append({**item, "icon": icon})
        return cooks

    async def async_read_record(self, filename: str) -> dict[str, Any] | None:
        """The stored record of a cook in the history, or None when its file is gone."""
        if not any(item.get("file") == filename for item in self.history):
            return None  # only files this integration wrote
        path = Path(self.hass.config.path(COOK_RECORD_DIR)) / filename
        try:
            return await self.hass.async_add_executor_job(_read_record, path)
        except (OSError, ValueError) as err:
            _LOGGER.warning("Cook record %s could not be read: %s", filename, err)
            return None

    async def async_delete_record(self, started_at: float) -> bool:
        """Take a cook out of the history and remove its file. False when it is not there."""
        item = next((item for item in self.history if item.get("started_at") == started_at), None)
        if item is None:
            return False
        self.history.remove(item)
        self._schedule_save(SAVE_SOON_SECONDS)
        if item.get("file"):
            path = Path(self.hass.config.path(COOK_RECORD_DIR)) / item["file"]
            try:
                await self.hass.async_add_executor_job(partial(path.unlink, missing_ok=True))
            except OSError as err:
                _LOGGER.warning("Cook record %s could not be removed: %s", item["file"], err)
        return True

    # ----- notifications --------------------------------------------------

    def _people(self) -> dict[str, str]:
        """Person entity id -> name, for people who have a phone with the Home Assistant app."""
        people: dict[str, str] = {}
        for state in self.hass.states.async_all("person"):
            if self._person_services(state.entity_id):
                people[state.entity_id] = state.name
        return people

    def notify_options(self) -> dict[str, str]:
        """Choices for a slot's Notify select: value -> label."""
        options = {NOTIFY_STARTER: "Whoever starts the cook", NOTIFY_ALL: "Everyone"}
        for entity_id, name in sorted(self._people().items(), key=lambda item: item[1].lower()):
            options[entity_id] = name if name not in options.values() else f"{name} ({entity_id})"
        return options

    def _person_services(self, person_id: str) -> list[str]:
        """Notify service names of the phones a person carries (Home Assistant app only)."""
        state = self.hass.states.get(person_id)
        if state is None:
            return []
        entities = er.async_get(self.hass)
        devices = dr.async_get(self.hass)
        services: list[str] = []
        for tracker in state.attributes.get("device_trackers", []):
            entry = entities.async_get(tracker)
            if entry is None or entry.platform != "mobile_app" or entry.device_id is None:
                continue
            device = devices.async_get(entry.device_id)
            if device is None:
                continue
            for name in (device.name, device.name_by_user):
                service = slugify(f"mobile_app_{name}") if name else None
                if service and self.hass.services.has_service("notify", service):
                    if service not in services:
                        services.append(service)
                    break
        return services

    def _person_for_user(self, user_id: str | None) -> str | None:
        if not user_id:
            return None
        for state in self.hass.states.async_all("person"):
            if state.attributes.get("user_id") == user_id:
                return state.entity_id
        return None

    def notify_summary(self, slot: Slot) -> str:
        """Who a slot's alerts go to, in words. Names the starter once a cook is running."""
        options = self.notify_options()
        names: list[str] = []
        for value in slot.notify:
            label = options.get(value, value)
            if value == NOTIFY_STARTER and slot.cook is not None and slot.cook.active:
                person = self._person_for_user(slot.started_by)
                state = self.hass.states.get(person) if person else None
                label = state.name if state is not None else "Everyone"
            if label not in names:
                names.append(label)
        return ", ".join(names)

    def recipients(self, slot: Slot) -> list[str]:
        """Notify service names for a slot's alerts.

        The slot lists who: whoever started the cook, everyone (the list from the setup options),
        and named people. The setup list is also the fallback when nobody on the slot's list has
        a phone that can be found (or the cook was started by an automation).
        """
        everyone = [s.split(".", 1)[1] if s.startswith("notify.") else s for s in self.notify_services]
        everyone = [name for name in everyone if self.hass.services.has_service("notify", name)]
        services: list[str] = []
        for value in slot.notify:
            if value == NOTIFY_ALL:
                found = everyone
            else:
                person = self._person_for_user(slot.started_by) if value == NOTIFY_STARTER else value
                found = self._person_services(person) if person else []
            services.extend(name for name in found if name not in services)
        return services or everyone

    def pushes_today(self, service: str) -> int:
        day, count = self._pushes.get(service, ("", 0))
        return count if day == dt_util.utcnow().date().isoformat() else 0

    async def _async_send(self, service: str, payload: dict[str, Any]) -> None:
        if service.startswith("mobile_app_") and payload.get("message") != "clear_notification":
            # Notification commands (clearing one) do not count towards the app's limit.
            self._pushes[service] = (dt_util.utcnow().date().isoformat(), self.pushes_today(service) + 1)
        try:
            await self.hass.services.async_call("notify", service, payload, blocking=False)
        except HomeAssistantError as err:
            _LOGGER.warning("Notification through notify.%s failed: %s", service, err)

    def _notify_style(self, cook: Cook | None) -> tuple[str, str]:
        """(icon, emoji) for a cook's phone notifications: the recipe's own, or its category's."""
        recipe = self.recipes.get(cook.recipe_id) if cook is not None and cook.recipe_id else None
        if recipe is None:
            return DEFAULT_STYLE
        icon, emoji = CATEGORY_STYLE.get(recipe.category, DEFAULT_STYLE)
        return recipe.icon or icon, recipe.emoji or emoji

    def _live(self, cook: Cook, now: float) -> tuple[dict[str, Any], float | None]:
        """What keeps a phone's notification live: Android's Live Update (iOS: Live Activity), a
        clock counting down to the finish on the phone itself, a progress bar, and the meat
        temperature in the status bar chip when there is nothing to count down to.

        Returns the data and the time counted down to (None when there is none).
        """
        data: dict[str, Any] = {"live_update": True, "sticky": "true"}
        if not cook.active:
            data["progress"] = -1  # done: no bar
            return data, None
        left = cook.remaining_seconds(now)
        counting = left is not None and not (cook.awaiting_pull or cook.waiting or cook.off_heat or cook.stalled)
        progress = cook.progress()
        stage = cook.stage
        if cook.status == CookStatus.RESTING and left is not None and stage is not None and stage.until_value:
            progress = 100.0 * (1.0 - left / (float(stage.until_value) * 60.0))
        if progress is not None:
            data.update({"progress": int(round(min(max(progress, 0.0), 100.0))), "progress_max": 100})
        else:
            data["progress"] = -1
        finish = None
        if counting:
            finish = float(round(now + left))
            data.update({"chronometer": True, "when": int(finish)})
        meat = cook.meat_text()
        if meat is not None:
            data["critical_text"] = meat  # the chip; the clock takes its place while it counts down
        return data, finish

    @staticmethod
    def _live_key(cook: Cook, now: float) -> str | None:
        """What a live notification says, less the time and the grill: changed, it is news."""
        far = cook.meat is not None and not cook.timed and cook.meat < cook.pull_temp - LIVE_MEAT_NEAR
        return cook.status_line(now, with_time=False, with_grill=False, meat_step=2 if far else None)

    async def _async_notify(
        self, slot: Slot, cook: Cook | None, event: CookEvent | None, *, refresh: bool = False
    ) -> None:
        """One notification per cook, live on phones and updated in place; plain text elsewhere.

        `event` is a new alert, which sounds. With `refresh` it is the cook's live notification
        brought up to date without a sound, under it the last alert (if any) with its time.
        """
        name = cook.name if cook else slot.name or f"Cook {slot.index}"
        now = time.time()
        alert = None
        if event is not None:
            alert = event.message
            if alert.startswith(f"{name}: "):
                alert = alert[len(name) + 2 :]
            alert = alert[:1].upper() + alert[1:]
        urgent = event is not None and event.type in URGENT_EVENTS and not refresh
        icon, emoji = self._notify_style(cook)
        pit = self.pit_of(slot)
        if not refresh or slot.notice is None:
            slot.notice = {"event": event, "at": now, "sent": None, "sent_at": now, "finish": None}
        if not refresh:
            slot.notice_dismissed = False
        notice = slot.notice
        live: dict[str, Any] = {}
        finish = None
        status = None
        if cook is not None:
            live, finish = self._live(cook, now)
            status = cook.status_line(now, with_time=finish is None)
            notice.update(sent=self._live_key(cook, now), grill=cook.grill, sent_at=now, finish=finish)
        last = notice["event"]
        if refresh and last is not None:
            at = dt_util.as_local(dt_util.utc_from_timestamp(notice["at"]))
            text = last.message
            text = text[len(name) + 2 :] if text.startswith(f"{name}: ") else text
            alert = f"{text[:1].upper()}{text[1:]} ({at.strftime('%I:%M %p').lstrip('0').lower()})"
        # An alert leads with itself; an update leads with where the cook stands.
        lines = [alert, status] if not refresh else [status, alert]
        phone_message = "\n".join(line for line in lines if line) or name
        for service in self.recipients(slot):
            if service.startswith("mobile_app_"):
                if refresh and self.pushes_today(service) >= LIVE_BUDGET_STOP:
                    continue
                title = f"{emoji} {name}" + (f" · {pit.name}" if pit else "")
                data = self._phone_data(f"cook_manager_{slot.index}", icon, urgent)
                data.update(live)
                if refresh or event is None:
                    # An update of what is already showing: no sound, no screen waking, and on the
                    # channel the last alert used, so Android updates it rather than posting anew.
                    kept = last is not None and last.type in URGENT_EVENTS
                    data.update(
                        {
                            "channel": "Cook alerts" if kept else "Cook updates",
                            "importance": "high" if kept else "default",
                            "alert_once": True,
                            "push": {"interruption-level": "passive"},
                        }
                    )
                await self._async_send(service, {"title": title, "message": phone_message, "data": data})
            elif alert is not None and not refresh:
                await self._async_send(service, {"title": name, "message": alert})

    def _phone_data(self, tag: str, icon: str, urgent: bool) -> dict[str, Any]:
        """What a phone with the Home Assistant app is sent besides the title and the message."""
        data: dict[str, Any] = {
            "notification_icon": icon,
            "color": NOTIFY_COLOR,
            "tag": tag,
            "group": "cook_manager",
            "channel": "Cook alerts" if urgent else "Cook updates",
            "importance": "high" if urgent else "default",
            "push": {"interruption-level": "time-sensitive" if urgent else "active"},
        }
        if urgent:
            data.update({"ttl": 0, "priority": "high"})
        if self.notify_url:
            data.update({"clickAction": self.notify_url, "url": self.notify_url})
        return data

    def pit_recipients(self, pit: Pit, *, ended: bool = False) -> list[str]:
        """Notify service names for a pit's alerts: whoever lit it and everyone cooking in it.

        With `ended`, also those whose cook in it is over: for taking the alert off their phones.
        """
        services: list[str] = []
        person = self._person_for_user(pit.started_by)
        found = self._person_services(person) if person else []
        for slot in self.pit_slots(pit):
            if slot.cook is not None and (ended or slot.cook.active):
                found = [*found, *self.recipients(slot)]
        services.extend(name for name in found if name not in services)
        if services:
            return services
        everyone = [s.split(".", 1)[1] if s.startswith("notify.") else s for s in self.notify_services]
        return [name for name in everyone if self.hass.services.has_service("notify", name)]

    async def _async_notify_pit(self, pit: Pit, event: CookEvent) -> None:
        """One alert for the pit, to everyone with a cook in it, in place of one for each cook."""
        message = event.message
        if message.startswith(f"{pit.name}: "):
            message = message[len(pit.name) + 2 :]
        message = message[:1].upper() + message[1:]
        for service in self.pit_recipients(pit):
            payload: dict[str, Any] = {"title": pit.name, "message": message}
            if service.startswith("mobile_app_"):
                payload["title"] = f"{PIT_EMOJI} {pit.name}"
                payload["data"] = self._phone_data(f"cook_manager_pit_{pit.id}", DEFAULT_STYLE[0], False)
            await self._async_send(service, payload)

    async def _async_clear_pit_notification(self, pit: Pit) -> None:
        for service in self.pit_recipients(pit, ended=True):
            if service.startswith("mobile_app_"):
                await self._async_send(
                    service, {"message": "clear_notification", "data": {"tag": f"cook_manager_pit_{pit.id}"}}
                )

    async def _async_refresh_notification(self, slot: Slot, now: float) -> None:
        """Keep the cook's live notification up to date from its start to its end.

        Pushed when what it shows has changed (the meat by a degree near the end and by two
        before it, the grill by five, the state, the finish time by two minutes or a tenth of the time left), at most once a minute. The time left needs no
        pushes: the phone counts it down. A phone near the app's daily limit is updated less
        often, then not at all, so the alerts still get through.
        """
        cook, notice = slot.cook, slot.notice
        if cook is None or not cook.active or slot.notice_dismissed:
            return
        phones = [service for service in self.recipients(slot) if service.startswith("mobile_app_")]
        if not phones:
            return
        if notice is None:  # just started, or Home Assistant has restarted
            await self._async_notify(slot, cook, None, refresh=True)
            return
        used = max(self.pushes_today(service) for service in phones)
        if used >= LIVE_BUDGET_STOP:
            return
        every = LIVE_SLOW_SECONDS if used >= LIVE_BUDGET_SLOW else LIVE_SECONDS
        if now - notice["sent_at"] < every:
            return
        _, finish = self._live(cook, now)
        before = notice.get("finish")
        moved = (finish is None) != (before is None) or (
            finish is not None
            and before is not None
            and abs(finish - before) >= max(LIVE_FINISH_SHIFT, LIVE_FINISH_SHARE * (finish - now))
        )
        grill, sent_grill = cook.grill, notice.get("grill")
        if grill is not None and sent_grill is not None:
            moved = moved or abs(grill - sent_grill) >= LIVE_GRILL_MOVE
        else:
            moved = moved or (grill is None) != (sent_grill is None)
        if not moved and self._live_key(cook, now) == notice["sent"]:
            return
        await self._async_notify(slot, cook, notice["event"], refresh=True)

    @callback
    def _on_notification_cleared(self, event: Event) -> None:
        """Swiped away on a phone: leave it away until the next alert."""
        tag = event.data.get("tag")
        for slot in self.slots:
            if tag == f"cook_manager_{slot.index}":
                slot.notice = None
                slot.notice_dismissed = True

    async def _async_clear_notification(self, slot: Slot) -> None:
        """The cook is over: take its notification off the phones."""
        slot.notice = None
        for service in self.recipients(slot):
            if service.startswith("mobile_app_"):
                await self._async_send(
                    service, {"message": "clear_notification", "data": {"tag": f"cook_manager_{slot.index}"}}
                )

    async def _async_set_controller_temp(self, slot: Slot, celsius: float) -> None:
        """Hand the grill target to the controller. The controller does its own regulation."""
        if slot.controller:
            await self._async_set_source_temp(slot.controller, celsius)

    async def _async_set_source_temp(self, source: str, celsius: float) -> None:
        device = self.ikamand_for(source)
        if device is not None:
            await device.async_set_target(celsius)
            return
        value = round(self._display_temp(celsius))
        try:
            await self.hass.services.async_call(
                "climate",
                "set_temperature",
                {"entity_id": source, "temperature": value},
                blocking=False,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Could not set %s to %s: %s", source, value, err)

    async def _async_stop_source(
        self, source: str | None, *, but: Pit | None = None, but_slot: Slot | None = None
    ) -> None:
        """Stop a built-in controller unless a cook or a lit pit other than these still needs it.

        Controllers that are climate entities are left alone; they belong to another integration.
        """
        device = self.ikamand_for(source)
        if device is None or device.wanted_target is None:
            return
        for other in self.slots:
            if (
                other is not but_slot
                and (but is None or other.pit != but.id)
                and other.controller == source
                and other.cook is not None
                and other.cook.status == CookStatus.COOKING
            ):
                return
        if any(pit is not but and pit.active and pit.controller == source for pit in self.pits.values()):
            return
        await device.async_stop()

    async def _async_release_controller(self, slot: Slot) -> None:
        """The meat is off: let the controller go unless another cook still needs it.

        In a pit the controller is the pit's, and the pit stays lit after its last cook: it
        goes idle, and out when it is put out, has cooled or has been idle for long enough.
        """
        pit = self.pit_of(slot)
        if pit is None:
            await self._async_stop_source(slot.controller, but_slot=slot)
        elif pit.active and not [other for other in self.pit_slots(pit, cooking=True) if other is not slot]:
            await self._async_idle_pit(pit)

    # ----- summaries for the hub entities ---------------------------------

    def active_slots(self) -> list[Slot]:
        return [slot for slot in self.slots if slot.cook is not None and slot.cook.active]

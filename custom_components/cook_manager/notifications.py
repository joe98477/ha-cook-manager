"""Who is told about a cook, and how: alerts, and the live notification on each phone.

The manager decides when something is worth saying. This turns it into notify service calls:
finds the phones of the people a cook's alerts go to, keeps each cook's one notification up to
date, and stays inside the Home Assistant app's daily allowance of pushes.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util, slugify

from .const import (
    CATEGORY_STYLE,
    DEFAULT_STYLE,
    NOTIFY_ALL,
    NOTIFY_COLOR,
    NOTIFY_STARTER,
    PIT_EMOJI,
    URGENT_EVENTS,
)
from .engine import Cook, CookEvent, CookStatus
from .models import Pit, Slot

if TYPE_CHECKING:
    from .manager import CookManager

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


class Notifier:
    """Sends a cook's alerts and keeps its live notification."""

    def __init__(self, hass: HomeAssistant, manager: CookManager, *, services: list[str], url: str) -> None:
        self.hass = hass
        self._manager = manager
        # The notify services for cooks set to notify everyone, and the fallback list.
        self.notify_services = services
        # Dashboard path a phone notification opens when tapped.
        self.notify_url = url
        # Pushes sent to each phone today (UTC): service -> (date, count). For the app's daily limit.
        self._pushes: dict[str, tuple[str, int]] = {}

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

    def person_for_user(self, user_id: str | None) -> str | None:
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
                person = self.person_for_user(slot.started_by)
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
                person = self.person_for_user(slot.started_by) if value == NOTIFY_STARTER else value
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
        recipe = self._manager.recipes.get(cook.recipe_id) if cook is not None and cook.recipe_id else None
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
            data.update({"progress": round(min(max(progress, 0.0), 100.0)), "progress_max": 100})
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

    async def async_notify(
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
        pit = self._manager.pit_of(slot)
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
        person = self.person_for_user(pit.started_by)
        found = self._person_services(person) if person else []
        for slot in self._manager.pit_slots(pit):
            if slot.cook is not None and (ended or slot.cook.active):
                found = [*found, *self.recipients(slot)]
        services.extend(name for name in found if name not in services)
        if services:
            return services
        everyone = [s.split(".", 1)[1] if s.startswith("notify.") else s for s in self.notify_services]
        return [name for name in everyone if self.hass.services.has_service("notify", name)]

    async def async_notify_pit(self, pit: Pit, event: CookEvent) -> None:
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

    async def async_clear_pit(self, pit: Pit) -> None:
        for service in self.pit_recipients(pit, ended=True):
            if service.startswith("mobile_app_"):
                await self._async_send(
                    service, {"message": "clear_notification", "data": {"tag": f"cook_manager_pit_{pit.id}"}}
                )

    async def async_refresh(self, slot: Slot, now: float) -> None:
        """Keep the cook's live notification up to date from its start to its end.

        Pushed when what it shows has changed (the meat by a degree near the end and by two
        before it, the grill by five, the state, the finish time by two minutes or a tenth of the
        time left), at most once a minute. The time left needs no pushes: the phone counts it
        down. A phone near the app's daily limit is updated less often, then not at all, so the
        alerts still get through.
        """
        cook, notice = slot.cook, slot.notice
        if cook is None or not cook.active or slot.notice_dismissed:
            return
        phones = [service for service in self.recipients(slot) if service.startswith("mobile_app_")]
        if not phones:
            return
        if notice is None:  # just started, or Home Assistant has restarted
            await self.async_notify(slot, cook, None, refresh=True)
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
        await self.async_notify(slot, cook, notice["event"], refresh=True)

    @callback
    def on_cleared(self, event: Event) -> None:
        """Swiped away on a phone: leave it away until the next alert."""
        tag = event.data.get("tag")
        for slot in self._manager.slots:
            if tag == f"cook_manager_{slot.index}":
                slot.notice = None
                slot.notice_dismissed = True

    async def async_clear(self, slot: Slot) -> None:
        """The cook is over: take its notification off the phones."""
        slot.notice = None
        for service in self.recipients(slot):
            if service.startswith("mobile_app_"):
                await self._async_send(
                    service, {"message": "clear_notification", "data": {"tag": f"cook_manager_{slot.index}"}}
                )

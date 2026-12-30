"""Who gets a cook's alerts, and what a phone is sent."""

import itertools
from unittest.mock import patch

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.cook_manager.const import DOMAIN

TEMP = {"unit_of_measurement": "°C", "device_class": "temperature"}


def add_person(hass: HomeAssistant, phones: MockConfigEntry, key: str, name: str, user_id: str) -> None:
    """A person with one phone that runs the Home Assistant app."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=phones.entry_id, identifiers={("mobile_app", key)}, name=f"{name} Phone"
    )
    tracker = er.async_get(hass).async_get_or_create(
        "device_tracker", "mobile_app", key, device_id=device.id, suggested_object_id=f"{key}_phone"
    )
    hass.states.async_set(
        f"person.{key}", "home", {"friendly_name": name, "user_id": user_id, "device_trackers": [tracker.entity_id]}
    )


async def setup(hass: HomeAssistant, **options) -> tuple[MockConfigEntry, dict[str, list]]:
    phones = MockConfigEntry(domain="mobile_app", title="Phones")
    phones.add_to_hass(hass)
    add_person(hass, phones, "sam", "Sam", "user-sam")
    add_person(hass, phones, "alex", "Alex", "user-alex")
    calls = {
        "sam": async_mock_service(hass, "notify", "mobile_app_sam_phone"),
        "alex": async_mock_service(hass, "notify", "mobile_app_alex_phone"),
        "house": async_mock_service(hass, "notify", "house"),
    }
    hass.states.async_set("sensor.probe_a", "20", TEMP)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Cook Manager",
        data={},
        options={
            "slots": 2,
            "probes": ["sensor.probe_a"],
            "notify_services": ["notify.house"],
            "notify_url": "/lovelace/bbq",
            "pre_alert": 5,
            "grill_tolerance": 15,
            **options,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, calls


async def reach_target(hass: HomeAssistant, manager, clock: dict) -> None:
    for _ in range(4):
        clock["now"] += 15
        hass.states.async_set("sensor.probe_a", "71", TEMP)
        await manager._async_tick()
    # At its temperature the cook waits for the meat to come off: the probe is pulled out.
    clock["now"] += 15
    hass.states.async_set("sensor.probe_a", "24", TEMP)
    await manager._async_tick()
    await hass.async_block_till_done()


async def test_alerts_go_to_whoever_started_the_cook(hass: HomeAssistant) -> None:
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    attributes = hass.states.get("sensor.cook_1").attributes
    assert attributes["notify"] == ["starter"]
    assert attributes["notify_summary"] == "Whoever starts the cook"
    assert attributes["notify_choices"] == [
        ["starter", "Whoever starts the cook"],
        ["all", "Everyone"],
        ["person.alex", "Alex"],
        ["person.sam", "Sam"],
    ]
    assert attributes["alerts"] == [
        "approaching",
        "target_reached",
        "stage_started",
        "done",
        "grill_ready",
        "grill_band",
        "probe",
    ]
    clock = {"now": 1_000_000.0}
    with patch("custom_components.cook_manager.manager.time.time", side_effect=lambda: clock["now"]):
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {"slot": 1, "name": "Chicken", "probe": "sensor.probe_a", "target": 70},
            blocking=True,
            context=Context(user_id="user-sam"),
        )
        assert hass.states.get("sensor.cook_1").attributes["notify_summary"] == "Sam"
        await reach_target(hass, manager, clock)

        assert calls["alex"] == [] and calls["house"] == []
        # No recipe, so no rest: "reached", then "done" once it is off, on the same notification.
        reached, done = (call.data for call in calls["sam"][-2:])
        assert done["message"] == "Done" and done["data"]["tag"] == "cook_manager_1"
        assert done["data"]["live_update"] is True and done["data"]["progress"] == -1
        assert reached["title"] == "🔥 Chicken"  # no recipe: the general icon
        assert reached["data"]["notification_icon"] == "mdi:grill"
        # The alert first, where the cook stands under it.
        assert reached["message"] == "Reached 71°, take it off\nMeat 71° of 70°, take it off"
        assert "alert_once" not in reached["data"] and "chronometer" not in reached["data"]
        assert reached["data"]["critical_text"] == "71°"
        assert reached["data"]["tag"] == "cook_manager_1"
        assert reached["data"]["channel"] == "Cook alerts"
        assert reached["data"]["push"] == {"interruption-level": "time-sensitive"}
        assert reached["data"]["clickAction"] == "/lovelace/bbq"

        # Stopping the cook takes the notification off the phone.
        await hass.services.async_call(DOMAIN, "stop_cook", {"slot": 1}, blocking=True)
        await hass.async_block_till_done()
        assert calls["sam"][-1].data == {"message": "clear_notification", "data": {"tag": "cook_manager_1"}}

        # The Start button knows who pressed it too.
        # Entity services check the user, so this one has to be a real user.
        alex = await hass.auth.async_create_user("Alex", group_ids=["system-admin"])
        state = hass.states.get("person.alex")
        hass.states.async_set("person.alex", "home", {**state.attributes, "user_id": alex.id})
        await hass.services.async_call(
            "button", "press", {"entity_id": "button.cook_1_start"}, blocking=True, context=Context(user_id=alex.id)
        )
        assert manager.slots[0].started_by == alex.id
        await reach_target(hass, manager, clock)
        sounding = [
            call.data["message"].split("\n")[0] for call in calls["alex"] if not call.data["data"].get("alert_once")
        ]
        assert sounding == ["Reached 71°, take it off", "Done"]


async def test_everyone_one_person_and_fallback(hass: HomeAssistant) -> None:
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    clock = {"now": 1_000_000.0}
    with patch("custom_components.cook_manager.manager.time.time", side_effect=lambda: clock["now"]):
        # Started by an automation (no user): the house list.
        await hass.services.async_call(
            DOMAIN, "start_cook", {"slot": 1, "probe": "sensor.probe_a", "target": 70}, blocking=True
        )
        await reach_target(hass, manager, clock)
        assert [call.data for call in calls["house"]] == [
            {"title": "Cook 1", "message": "Reached 71°, take it off"},
            {"title": "Cook 1", "message": "Done"},
        ]
        assert calls["sam"] == [] and calls["alex"] == []
        await hass.services.async_call(DOMAIN, "stop_cook", {"slot": 1}, blocking=True)

        # One named person, whoever starts it.
        await hass.services.async_call(DOMAIN, "configure_cook", {"slot": 1, "notify": ["person.alex"]}, blocking=True)
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {"slot": 1, "probe": "sensor.probe_a", "target": 70},
            blocking=True,
            context=Context(user_id="user-sam"),
        )
        await reach_target(hass, manager, clock)
        assert calls["alex"][-1].data["data"]["tag"] == "cook_manager_1"
        assert calls["sam"] == []
        await hass.services.async_call(DOMAIN, "stop_cook", {"slot": 1}, blocking=True)
        await hass.async_block_till_done()

        # Several at once: the starter, another person and the house list, each told once.
        for key in calls:
            calls[key].clear()
        await hass.services.async_call(
            DOMAIN, "configure_cook", {"slot": 1, "notify": ["starter", "person.alex", "all"]}, blocking=True
        )
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {"slot": 1, "probe": "sensor.probe_a", "target": 70},
            blocking=True,
            context=Context(user_id="user-sam"),
        )
        await reach_target(hass, manager, clock)
        # Phones also get the cook's live notification from its start; the house list only alerts.
        assert [len(calls[key]) for key in ("sam", "alex", "house")] == [3, 3, 2]


async def test_alert_switches_for_one_cook(hass: HomeAssistant) -> None:
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    await hass.services.async_call(DOMAIN, "configure_cook", {"slot": 1, "alerts": ["target_reached"]}, blocking=True)
    assert hass.states.get("sensor.cook_1").attributes["alerts"] == ["target_reached"]
    assert hass.states.get("sensor.cook_2").attributes["alerts_custom"] is False
    clock = {"now": 1_000_000.0}
    with patch("custom_components.cook_manager.manager.time.time", side_effect=lambda: clock["now"]):
        await hass.services.async_call(
            DOMAIN, "start_cook", {"slot": 1, "probe": "sensor.probe_a", "target": 70}, blocking=True
        )
        await reach_target(hass, manager, clock)
    assert [call.data["message"] for call in calls["house"]] == ["Reached 71°, take it off"]
    await hass.services.async_call(DOMAIN, "configure_cook", {"slot": 1, "alerts": None}, blocking=True)
    assert hass.states.get("sensor.cook_1").attributes["alerts_custom"] is False


async def test_alert_switches(hass: HomeAssistant) -> None:
    """An alert that is switched off is not sent, but still fires as an event."""
    entry, calls = await setup(hass, alerts=["done"])
    manager = entry.runtime_data
    events = []
    hass.bus.async_listen("cook_manager_event", lambda event: events.append(event.data["type"]))
    clock = {"now": 1_000_000.0}
    with patch("custom_components.cook_manager.manager.time.time", side_effect=lambda: clock["now"]):
        await hass.services.async_call(
            DOMAIN, "start_cook", {"slot": 1, "probe": "sensor.probe_a", "target": 70}, blocking=True
        )
        await reach_target(hass, manager, clock)
    assert "target_reached" in events and "done" in events
    assert [call.data["message"] for call in calls["house"]] == ["Done"]


async def test_the_notification_is_live_from_start_to_end(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.grill", "150", TEMP)
    entry, calls = await setup(hass, probes=["sensor.probe_a", "sensor.grill"])
    manager = entry.runtime_data
    clock = {"now": 1_000_000.0}

    async def run(seconds: int, meat: float, grill: float, rise: float = 0.0) -> None:
        for _ in range(seconds // 15):
            clock["now"] += 15
            meat += rise
            hass.states.async_set("sensor.probe_a", str(round(meat, 2)), TEMP)
            hass.states.async_set("sensor.grill", str(grill), TEMP)
            await manager._async_tick()
        await hass.async_block_till_done()

    with patch("custom_components.cook_manager.manager.time.time", side_effect=lambda: clock["now"]):
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {
                "slot": 1,
                "name": "Chicken",
                "probe": "sensor.probe_a",
                "grill_probe": "sensor.grill",
                "target": 70,
                "grill_target": 150,
            },
            blocking=True,
            context=Context(user_id="user-sam"),
        )
        # On the phone from the start, without a sound.
        await run(15, 30, 150)
        first = calls["sam"][-1].data
        assert first["title"] == "🔥 Chicken" and first["data"]["tag"] == "cook_manager_1"
        assert first["data"]["live_update"] is True and first["data"]["alert_once"] is True
        assert first["data"]["push"] == {"interruption-level": "passive"}
        assert first["message"].startswith("Meat 30° of 70°") and first["data"]["critical_text"] == "30°"
        assert calls["house"] == []

        # Nothing has changed: nothing more is sent.
        count = len(calls["sam"])
        await run(600, 30, 150)
        assert len(calls["sam"]) == count

        # Rising: once there is a time to the finish the phone counts down to it by itself, and
        # the line no longer says it. Each degree is news, at most once a minute.
        await run(600, 30, 150, rise=0.05)  # 1 degree in 5 minutes, 30 to 32
        assert len(calls["sam"]) - count <= 10
        live = calls["sam"][-1].data
        assert live["data"]["chronometer"] is True
        assert abs(live["data"]["when"] - clock["now"] - manager.slots[0].cook.remaining_seconds(clock["now"])) < 120
        assert "about" not in live["message"] and 0 <= live["data"]["progress"] < 10
        assert live["data"]["progress_max"] == 100

        # A grill wavering by a degree is not news.
        count = len(calls["sam"])
        meat = float(hass.states.get("sensor.probe_a").state)
        hass.states.async_set("sensor.probe_a", str(round(meat)), TEMP)
        await run(15, round(meat), 150)
        count = len(calls["sam"])
        for grill in (151, 149, 151, 150) * 3:
            await run(60, round(meat), grill)
        # What is sent is for the estimate moving with the meat held still, not for the grill.
        sent = [call.data["data"]["when"] for call in calls["sam"][count - 1 :]]
        assert len(sent) <= 3 and all(abs(b - a) > 600 for a, b in itertools.pairwise(sent))
        count = len(calls["sam"])

        # An alert sounds, on the same notification, and leads with itself.
        await run(600, round(meat), 100)  # the grill drops out of its band
        alert = next(call.data for call in calls["sam"][count:] if not call.data["data"].get("alert_once"))
        assert alert["message"].startswith("Grill low at 100°") and alert["data"]["tag"] == "cook_manager_1"
        assert alert["data"]["live_update"] is True
        # Updates after it lead with the cook, the alert under it with its time.
        await run(360, round(meat), 140)
        update = calls["sam"][-1].data
        top, under = update["message"].split("\n")
        assert top.startswith(f"Meat {round(meat)}° of 70°") and top.endswith(" · grill 140°")
        assert under.startswith("Grill low at 100°") and under.endswith("m)")
        assert update["data"]["channel"] == alert["data"]["channel"] and update["data"]["alert_once"] is True

        # Swiped away on the phone: it stays away until the next alert.
        count = len(calls["sam"])
        hass.bus.async_fire("mobile_app_notification_cleared", {"tag": "cook_manager_1"})
        await hass.async_block_till_done()
        await run(600, 50, 140)
        assert len(calls["sam"]) == count


async def test_a_phone_near_its_daily_limit_gets_fewer_updates(hass: HomeAssistant) -> None:
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    clock = {"now": 1_000_000.0}
    with patch("custom_components.cook_manager.manager.time.time", side_effect=lambda: clock["now"]):
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {"slot": 1, "probe": "sensor.probe_a", "target": 70},
            blocking=True,
            context=Context(user_id="user-sam"),
        )

        async def climb(minutes: int, meat: float) -> float:
            for _ in range(minutes * 4):
                clock["now"] += 15
                meat += 0.25  # a degree a minute: news every minute
                hass.states.async_set("sensor.probe_a", str(meat), TEMP)
                await manager._async_tick()
            await hass.async_block_till_done()
            return meat

        meat = await climb(10, 20.0)
        assert 5 <= len(calls["sam"]) <= 11  # every second degree this far from 70
        # 400 pushes already today: every five minutes.
        manager.notifier._pushes["mobile_app_sam_phone"] = (manager.notifier._pushes["mobile_app_sam_phone"][0], 400)
        count = len(calls["sam"])
        meat = await climb(10, meat)
        assert len(calls["sam"]) - count == 2
        # 470: no more updates, but the alerts still go.
        manager.notifier._pushes["mobile_app_sam_phone"] = (manager.notifier._pushes["mobile_app_sam_phone"][0], 470)
        count = len(calls["sam"])
        meat = await climb(5, meat)
        assert len(calls["sam"]) == count
        await reach_target(hass, manager, clock)
        assert [call.data["message"].split("\n")[0] for call in calls["sam"][count:]] == [
            "Reached 71°, take it off",
            "Done",
        ]

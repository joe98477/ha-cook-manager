"""Several pits at once, cooks by the clock, and who is told what."""

from unittest.mock import patch

from homeassistant.core import Context, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.cook_manager.const import DOMAIN, EVENT_COOK

from .test_notify import add_person

TEMP = {"unit_of_measurement": "°C", "device_class": "temperature"}

# Two wired six-probe thermometers and one base with wireless probes that roam between pits.
WIRED = ["sensor.bbq_1_probe_1", "sensor.bbq_1_probe_2", "sensor.bbq_2_probe_1", "sensor.bbq_2_probe_2"]
WIRELESS = [
    "sensor.int_probe_1_internal_temperature",
    "sensor.int_probe_1_ambient_temperature",
    "sensor.int_probe_2_internal_temperature",
    "sensor.int_probe_2_ambient_temperature",
]
NAMES = {
    "sensor.bbq_1_probe_1": "BBQ 1 Probe 1",
    "sensor.bbq_1_probe_2": "BBQ 1 Probe 2",
    "sensor.bbq_2_probe_1": "BBQ 2 Probe 1",
    "sensor.bbq_2_probe_2": "BBQ 2 Probe 2",
    "sensor.int_probe_1_internal_temperature": "INT Probe 1",
    "sensor.int_probe_1_ambient_temperature": "INT Probe 1 ambient",
    "sensor.int_probe_2_internal_temperature": "INT Probe 2",
    "sensor.int_probe_2_ambient_temperature": "INT Probe 2 ambient",
}
OPTIONS = {
    "slots": 4,
    "pits": ["Kamado Joe", "Barrel smoker"],
    "probes": [*WIRED, *WIRELESS],
    "grill_controllers": ["climate.fan"],
    "notify_services": ["notify.house"],
    "ignored_readings": "-1",
    "pre_alert": 5,
    "grill_tolerance": 15,
}
KAMADO = "kamado_joe"
BARREL = "barrel_smoker"


def pit_device(hass: HomeAssistant, entry: MockConfigEntry, pit_id: str) -> dr.DeviceEntry | None:
    """The device of a pit. Looked up by hand: the registry's own lookup was renamed in 2026."""
    identifier = (DOMAIN, f"{entry.entry_id}_pit_{pit_id}")
    for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id):
        if identifier in device.identifiers:
            return device
    return None


def read(hass: HomeAssistant, entity_id: str, value) -> None:
    hass.states.async_set(entity_id, str(value), {**TEMP, "friendly_name": NAMES[entity_id]})


async def setup(hass: HomeAssistant, **options):
    phones = MockConfigEntry(domain="mobile_app", title="Phones")
    phones.add_to_hass(hass)
    add_person(hass, phones, "sam", "Sam", "user-sam")
    add_person(hass, phones, "alex", "Alex", "user-alex")
    calls = {
        "sam": async_mock_service(hass, "notify", "mobile_app_sam_phone"),
        "alex": async_mock_service(hass, "notify", "mobile_app_alex_phone"),
        "house": async_mock_service(hass, "notify", "house"),
    }
    owner = MockConfigEntry(domain="test")
    owner.add_to_hass(hass)
    base = dr.async_get(hass).async_get_or_create(config_entry_id=owner.entry_id, identifiers={("test", "base")})
    for probe in WIRELESS:
        er.async_get(hass).async_get_or_create(
            "sensor", "test", probe.split(".")[1], suggested_object_id=probe.split(".")[1], device_id=base.id
        )
    for probe in (*WIRED, *WIRELESS):
        read(hass, probe, 22)
    hass.states.async_set("climate.fan", "off", {"current_temperature": 22, "friendly_name": "Fan"})
    entry = MockConfigEntry(domain=DOMAIN, title="Cook Manager", data={}, options={**OPTIONS, **options})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # After setup: the integration's own climate platform would put the real service in its place.
    calls["climate"] = async_mock_service(hass, "climate", "set_temperature")
    return entry, calls


def clocked(clock: dict):
    return (
        patch("custom_components.cook_manager.manager.time.time", side_effect=lambda: clock["now"]),
        patch("custom_components.cook_manager.sensor.time.time", side_effect=lambda: clock["now"]),
    )


async def tick(hass: HomeAssistant, manager, clock: dict, seconds: float = 15, times: int = 1) -> None:
    for _ in range(times):
        clock["now"] += seconds
        await manager._async_tick()
    await hass.async_block_till_done()


def pit_alerts(calls: list) -> list[dict]:
    return [
        call.data
        for call in calls
        if call.data.get("data", {}).get("tag", "").startswith("cook_manager_pit_")
        and call.data["message"] != "clear_notification"
    ]


def cook_alerts(calls: list, slot: int) -> list[dict]:
    """The alerts a cook sent to a phone: the pushes that sound, not its live notification's updates."""
    tag = f"cook_manager_{slot}"
    return [
        {**call.data, "message": call.data["message"].split("\n")[0]}
        for call in calls
        if call.data.get("data", {}).get("tag") == tag
        and call.data["message"] != "clear_notification"
        and not call.data["data"].get("alert_once")
    ]


async def test_pit_entities(hass: HomeAssistant) -> None:
    entry, _ = await setup(hass)
    for pit in ("kamado_joe", "barrel_smoker"):
        assert hass.states.get(f"sensor.{pit}").state == "off"
        assert hass.states.get(f"switch.{pit}_lit").state == "off"
        assert hass.states.get(f"number.{pit}_target").state == "120.0"
        assert hass.states.get(f"select.{pit}_pit_probe").state == "None"
        assert hass.states.get(f"select.{pit}_controller").attributes["options"] == ["None", "Fan"]
        assert hass.states.get(f"sensor.{pit}_temperature").state == "unknown"
    attributes = hass.states.get("sensor.kamado_joe").attributes
    assert attributes["pit"] == KAMADO and attributes["pit_name"] == "Kamado Joe" and attributes["order"] == 0
    assert hass.states.get("sensor.barrel_smoker").attributes["order"] == 1
    assert hass.states.get("select.cook_1_pit").attributes["options"] == ["None", "Kamado Joe", "Barrel smoker"]
    assert hass.states.get("select.cook_1_pit").state == "None"
    assert hass.states.get("number.cook_1_cook_time").state == "0.0"
    cook = hass.states.get("sensor.cook_1").attributes
    assert cook["pit"] is None and cook["timed"] is False and cook["claimed"] is False
    assert cook["pits"] == [[KAMADO, "Kamado Joe"], [BARREL, "Barrel smoker"]]
    # Each pit is a device of its own.
    device = pit_device(hass, entry, KAMADO)
    assert device.name == "Kamado Joe"


async def test_no_pits_is_as_before(hass: HomeAssistant) -> None:
    await setup(hass, pits=[])
    assert hass.states.get("sensor.kamado_joe") is None
    assert hass.states.get("select.cook_1_pit").attributes["options"] == ["None"]
    await hass.services.async_call(
        DOMAIN,
        "start_cook",
        {"slot": 1, "probe": WIRED[0], "grill_probe": WIRED[1], "grill_target": 150},
        blocking=True,
    )
    assert hass.states.get("sensor.cook_1").state == "cooking"
    assert hass.states.get("sensor.cook_1").attributes["pit"] is None


async def test_a_pit_is_lit_and_watched_before_any_cook(hass: HomeAssistant) -> None:
    """The smoker is lit with a thermometer in it; the meat and its probes come later."""
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    events = []
    hass.bus.async_listen(EVENT_COOK, lambda event: events.append(event.data))
    sam = await hass.auth.async_create_user("Sam", group_ids=["system-admin"])
    state = hass.states.get("person.sam")
    hass.states.async_set("person.sam", "home", {**state.attributes, "user_id": sam.id})
    clock = {"now": 1_000_000.0}
    first, second = clocked(clock)
    with first, second:
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": "select.barrel_smoker_pit_probe", "option": "BBQ 1 Probe 1"},
            blocking=True,
        )
        await hass.services.async_call(
            "number", "set_value", {"entity_id": "number.barrel_smoker_target", "value": 120}, blocking=True
        )
        await hass.services.async_call(
            "switch",
            "turn_on",
            {"entity_id": "switch.barrel_smoker_lit"},
            blocking=True,
            context=Context(user_id=sam.id),
        )
        await hass.async_block_till_done()
        assert hass.states.get("sensor.barrel_smoker").state == "heating"
        assert hass.states.get("switch.barrel_smoker_lit").state == "on"
        assert hass.states.get("sensor.barrel_smoker_temperature").state == "22.0"
        attributes = hass.states.get("sensor.barrel_smoker").attributes
        assert attributes["started_by"] == "Sam" and attributes["target"] == 120.0
        assert attributes["probe_name"] == "BBQ 1 Probe 1"
        # The other pit is untouched.
        assert hass.states.get("sensor.kamado_joe").state == "off"

        # It comes up to temperature over a quarter of an hour.
        for minute in range(1, 16):
            read(hass, WIRED[0], min(22 + minute * 8, 122))
            await tick(hass, manager, clock, 15, 4)
        assert hass.states.get("sensor.barrel_smoker").state == "ready"
        alerts = pit_alerts(calls["sam"])
        assert len(alerts) == 1
        assert alerts[0]["title"] == "🔥 Barrel smoker" and alerts[0]["message"].startswith("Grill at ")
        assert alerts[0]["data"]["tag"] == "cook_manager_pit_barrel_smoker"
        assert calls["alex"] == [] and calls["house"] == []
        assert {"pit_lit", "grill_ready"} <= {event["type"] for event in events if event.get("pit") == BARREL}
        assert all(event["slot"] is None for event in events)

        # No cook in it: it can be put out by hand, and the alert leaves the phone.
        await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.barrel_smoker_lit"}, blocking=True)
        await hass.async_block_till_done()
        assert hass.states.get("sensor.barrel_smoker").state == "off"
        assert calls["sam"][-1].data == {
            "message": "clear_notification",
            "data": {"tag": "cook_manager_pit_barrel_smoker"},
        }


async def test_two_cooks_in_one_pit_share_its_probe_target_and_alerts(hass: HomeAssistant, hass_ws_client) -> None:
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    client = await hass_ws_client(hass)
    barrel = manager.pits[BARREL]
    clock = {"now": 1_000_000.0}
    first, second = clocked(clock)
    with first, second:
        manager.set_pit_probe(barrel, WIRED[0])
        await manager.async_set_pit_target(barrel, 120.0)
        await manager.async_light_pit(barrel, "user-sam")

        # Each "Add a cook" hands out a slot of its own, already in the pit.
        await client.send_json_auto_id({"type": "cook_manager/new_cook", "pit": BARREL})
        one = (await client.receive_json())["result"]["slot"]
        await client.send_json_auto_id({"type": "cook_manager/new_cook", "pit": BARREL})
        two = (await client.receive_json())["result"]["slot"]
        assert (one, two) == (1, 2)
        await client.send_json_auto_id({"type": "cook_manager/new_cook", "pit": "nowhere"})
        assert not (await client.receive_json())["success"]
        attributes = hass.states.get("sensor.cook_1").attributes
        assert attributes["pit"] == BARREL and attributes["pit_name"] == "Barrel smoker" and attributes["claimed"]
        assert attributes["grill_probe"] == WIRED[0] and attributes["pit_probe"] is True
        assert hass.states.get("select.cook_1_pit").state == "Barrel smoker"
        assert hass.states.get("number.cook_1_grill_target").state == "120.0"
        assert hass.states.get("sensor.barrel_smoker").attributes["slots"] == [1, 2]

        # Sam puts a wireless probe in each piece of meat. The pit's probe stays the grill probe.
        for slot, probe, user in ((1, WIRELESS[0], "user-sam"), (2, WIRELESS[2], "user-alex")):
            await hass.services.async_call(
                DOMAIN,
                "start_cook",
                {"slot": slot, "name": f"Pork {slot}", "probe": probe, "target": 90},
                blocking=True,
                context=Context(user_id=user),
            )
        await hass.async_block_till_done()
        assert manager.slots[0].grill_probe == WIRED[0] and manager.slots[1].grill_probe == WIRED[0]
        assert manager.slots[0].cook.quiet_grill and manager.slots[1].cook.quiet_grill
        # The probe's own ambient sensor is still read, beside the pit probe.
        assert manager.meat_ambient(manager.slots[0]) == WIRELESS[1]

        # Up to temperature, then the fire dies.
        read(hass, WIRED[0], 121)
        await tick(hass, manager, clock, 15, 8)
        assert hass.states.get("sensor.barrel_smoker").state == "ready"
        assert hass.states.get("sensor.cook_1").attributes["grill_state"] == "ok"
        for person in ("sam", "alex"):
            calls[person].clear()
        # Slowly, as a fire does: a sudden fall would be taken for the lid being opened.
        for reading in range(118, 78, -2):
            read(hass, WIRED[0], reading)
            await tick(hass, manager, clock, 15, 4)
        await tick(hass, manager, clock, 15, 16)
        assert hass.states.get("sensor.barrel_smoker").state == "low"
        assert hass.states.get("sensor.cook_2").attributes["grill_state"] == "low"

        # One alert for the pit to each of the two cooking in it; none from either cook.
        for person in ("sam", "alex"):
            low = pit_alerts(calls[person])
            said = [alert["message"] for alert in low]
            # Low, and falling: each said once for the pit, not once for each cook in it.
            assert len(said) == len(set(said)) == 2, (person, said)
            assert said[0].startswith("Grill low at ") and said[1].startswith("Grill falling")
            assert low[0]["title"] == "🔥 Barrel smoker"
            own = cook_alerts(calls[person], 1) + cook_alerts(calls[person], 2)
            assert not [alert for alert in own if "grill" in alert["message"].lower()], person
        assert calls["house"] == []

        # One target for the pit: changing it from either cook changes it for both.
        await hass.services.async_call(
            "number", "set_value", {"entity_id": "number.cook_2_grill_target", "value": 135}, blocking=True
        )
        assert barrel.target == 135.0
        assert manager.slots[0].grill_target == 135.0 and manager.slots[0].cook.grill_target == 135.0
        assert hass.states.get("number.barrel_smoker_target").state == "135.0"

        # The pit's thermometer is swapped mid-cook: both cooks read the new one.
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": "select.barrel_smoker_pit_probe", "option": "BBQ 1 Probe 2"},
            blocking=True,
        )
        read(hass, WIRED[1], 133)
        await tick(hass, manager, clock)
        assert manager.slots[0].grill_probe == WIRED[1] and manager.slots[1].grill_probe == WIRED[1]
        assert manager.slots[0].cook.grill == 133.0 and manager.slots[1].cook.grill == 133.0
        assert hass.states.get("sensor.barrel_smoker_temperature").state == "133.0"

        # A lit pit with meat in it is not put out by hand.
        await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.barrel_smoker_lit"}, blocking=False)
        await hass.async_block_till_done()
        assert barrel.active

        # One cook comes off: the pit is watched on for the other.
        await hass.services.async_call(DOMAIN, "stop_cook", {"slot": 1}, blocking=True)
        await hass.async_block_till_done()
        assert barrel.active and hass.states.get("sensor.barrel_smoker").state not in ("off", "idle")
        # The last one comes off: the pit stays lit and goes idle. Its alert leaves the phones.
        await hass.services.async_call(DOMAIN, "stop_cook", {"slot": 2}, blocking=True)
        await hass.async_block_till_done()
        assert barrel.active and hass.states.get("sensor.barrel_smoker").state == "idle"
        assert hass.states.get("switch.barrel_smoker_lit").state == "on"
        assert hass.states.get("sensor.barrel_smoker").attributes["idle_since"] is not None
        cleared = {"message": "clear_notification", "data": {"tag": "cook_manager_pit_barrel_smoker"}}
        for person in ("sam", "alex"):
            assert cleared in [call.data for call in calls[person]], person


async def test_a_pit_stays_lit_after_its_last_cook_and_goes_out_when_it_cools(hass: HomeAssistant) -> None:
    """19 December: the barrel went out as the fillets came off to rest, then seared them at 247."""
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    barrel = manager.pits[BARREL]
    events = []
    hass.bus.async_listen(EVENT_COOK, lambda event: events.append(event.data))
    clock = {"now": 1_000_000.0}
    first, second = clocked(clock)

    def kinds() -> list[str]:
        return [event["type"] for event in events if event.get("pit") == BARREL]

    with first, second:
        manager.set_pit_probe(barrel, WIRED[0])
        await manager.async_set_pit_target(barrel, 150.0)
        read(hass, WIRED[0], 152)
        await manager.async_light_pit(barrel, "user-sam")
        await tick(hass, manager, clock, 15, 8)
        assert hass.states.get("sensor.barrel_smoker").state == "ready"
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {"slot": 1, "name": "Fillet", "pit": "Barrel smoker", "probe": WIRED[1], "recipe": "beef_roast"},
            blocking=True,
            context=Context(user_id="user-sam"),
        )
        read(hass, WIRED[1], 54)
        await tick(hass, manager, clock, 15, 4)
        assert hass.states.get("sensor.cook_1").attributes["awaiting_pull"] is True
        # At its temperature and still on: the pit is watched as before.
        assert hass.states.get("sensor.barrel_smoker").state == "ready"

        # Probe out, fillet off to rest: the pit is still lit, and quiet from here.
        read(hass, WIRED[1], 30)
        await tick(hass, manager, clock)
        assert hass.states.get("sensor.cook_1").state == "resting"
        assert barrel.active and hass.states.get("sensor.barrel_smoker").state == "idle"
        assert "pit_idle" in kinds() and "pit_out" not in kinds()
        cleared = {"message": "clear_notification", "data": {"tag": "cook_manager_pit_barrel_smoker"}}
        assert cleared in [call.data for call in calls["sam"]]
        # A lit pit with nothing cooking in it is not offered "Light the pit"; it can be put out.
        assert hass.states.get("switch.barrel_smoker_lit").state == "on"

        # The grate goes in and the vents open for the sear: 247 against a target of 150.
        calls["sam"].clear()
        read(hass, WIRED[0], 247)
        await tick(hass, manager, clock, 15, 4 * 20)
        assert hass.states.get("sensor.barrel_smoker").state == "idle"
        assert hass.states.get("sensor.barrel_smoker_temperature").state == "247.0"
        assert pit_alerts(calls["sam"]) == []
        assert "grill_high" in kinds()  # still an event, for automations
        # The resting fillet and, once it is done, the finished one have nothing to say about it.
        assert hass.states.get("sensor.cook_1").attributes["grill_state"] is None
        await tick(hass, manager, clock, 15, 4)
        assert hass.states.get("sensor.cook_1").state == "done"

        # Another cook goes on: the pit is watched afresh, heating up to its band without a
        # "low" for where the fire happens to be.
        read(hass, WIRED[0], 120)
        await tick(hass, manager, clock, 15, 4 * 4)
        assert pit_alerts(calls["sam"]) == []
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {"slot": 2, "name": "Chicken", "pit": "Barrel smoker", "minutes": 20},
            blocking=True,
            context=Context(user_id="user-sam"),
        )
        await hass.async_block_till_done()
        assert hass.states.get("sensor.barrel_smoker").state == "heating"
        assert hass.states.get("sensor.barrel_smoker").attributes["idle_since"] is None
        read(hass, WIRED[0], 151)
        await tick(hass, manager, clock, 15, 4 * 5)
        assert hass.states.get("sensor.barrel_smoker").state == "ready"
        assert [alert["message"][:9] for alert in pit_alerts(calls["sam"])] == ["Grill at "]

        # Stopped, and the fire left to die: nothing is sent as it falls...
        await hass.services.async_call(DOMAIN, "stop_cook", {"slot": 2}, blocking=True)
        calls["sam"].clear()
        for reading in range(150, 76, -2):
            read(hass, WIRED[0], reading)
            await tick(hass, manager, clock, 15, 4)
        assert hass.states.get("sensor.barrel_smoker").state == "idle"
        assert hass.states.get("sensor.barrel_smoker").attributes["falling"] is False
        # ...and under half its target for a quarter of an hour, it is out.
        read(hass, WIRED[0], 70)
        await tick(hass, manager, clock, 15, 4 * 14)
        assert barrel.active
        await tick(hass, manager, clock, 15, 4 * 2)
        assert not barrel.active and hass.states.get("sensor.barrel_smoker").state == "off"
        assert hass.states.get("switch.barrel_smoker_lit").state == "off"
        assert kinds()[-1] == "pit_out"
        assert pit_alerts(calls["sam"]) == []

        # A pit that stays hot (a controller holding it) is let go after two idle hours.
        read(hass, WIRED[0], 150)
        await hass.services.async_call(
            DOMAIN, "start_cook", {"slot": 2, "name": "Chicken", "pit": "Barrel smoker", "minutes": 5}, blocking=True
        )
        await tick(hass, manager, clock, 15, 4 * 5 + 1)
        assert hass.states.get("sensor.cook_2").state in ("resting", "done")
        assert hass.states.get("sensor.barrel_smoker").state == "idle"
        await tick(hass, manager, clock, 60, 115)
        assert barrel.active
        await tick(hass, manager, clock, 60, 6)
        assert not barrel.active

        # Idle, and wanted again with no cook: switching it on watches it afresh.
        await manager.async_light_pit(barrel, "user-sam")
        await hass.services.async_call(
            DOMAIN, "start_cook", {"slot": 2, "name": "Chicken", "pit": "Barrel smoker", "minutes": 5}, blocking=True
        )
        await hass.services.async_call(DOMAIN, "stop_cook", {"slot": 2}, blocking=True)
        assert hass.states.get("sensor.barrel_smoker").state == "idle"
        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.barrel_smoker_lit"}, blocking=True)
        await hass.async_block_till_done()
        assert hass.states.get("sensor.barrel_smoker").state == "heating"

        # Idle survives a restart of Home Assistant.
        await hass.services.async_call(
            DOMAIN, "start_cook", {"slot": 2, "name": "Chicken", "pit": "Barrel smoker", "minutes": 5}, blocking=True
        )
        await hass.services.async_call(DOMAIN, "stop_cook", {"slot": 2}, blocking=True)
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get("sensor.barrel_smoker").state == "idle"


async def test_two_fillets_in_one_pit_move_it_to_their_sear_together(hass: HomeAssistant) -> None:
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    barrel = manager.pits[BARREL]
    clock = {"now": 1_000_000.0}
    first, second = clocked(clock)
    with first, second:
        manager.set_pit_probe(barrel, WIRED[0])
        read(hass, WIRED[0], 120)
        for slot, probe in ((1, WIRED[1]), (2, WIRED[2])):
            read(hass, probe, 20)
            await hass.services.async_call(
                DOMAIN,
                "start_cook",
                {
                    "slot": slot,
                    "name": f"Fillet {slot}",
                    "pit": "Barrel smoker",
                    "probe": probe,
                    "recipe": "beef_roast_reverse_sear",
                },
                blocking=True,
            )
        # The first one's slow stage set the pit; the second, starting beside it, left it be.
        assert barrel.target == 120.0
        stages = hass.states.get("sensor.cook_1").attributes["stages"]
        assert stages == ["Slow cook", "Heat grill for sear", "Sear", "Rest"]
        # Medium rare is 57: the slow stage ends ten short of it, whatever the doneness.
        read(hass, WIRED[1], 47.5)
        await tick(hass, manager, clock, 15, 3)
        assert hass.states.get("sensor.cook_1_stage").state == "Heat grill for sear"
        said = cook_alerts(calls["house"], 1) or [call.data for call in calls["house"]]
        assert said[-1]["message"] == "Take it off and rest it while the grill heats up for the sear"
        # The other is still on its slow stage: the pit stays at 120 for it.
        assert barrel.target == 120.0 and manager.slots[0].cook.grill_target == 120.0
        read(hass, WIRED[2], 47.5)
        await tick(hass, manager, clock, 15, 3)
        # Both are waiting for the sear now: the pit is theirs to heat up.
        assert barrel.target == 250.0
        assert manager.slots[0].cook.grill_target == 250.0 and manager.slots[1].cook.grill_target == 250.0
        assert hass.states.get("sensor.barrel_smoker").state == "heating"
        # Hot enough: sear to the pull temperature, 57 less 3, then off.
        read(hass, WIRED[0], 232)
        await tick(hass, manager, clock, 15, 3)
        assert hass.states.get("sensor.cook_1_stage").state == "Sear"
        assert hass.states.get("sensor.cook_2_stage").state == "Sear"
        assert hass.states.get("sensor.cook_1").attributes["pull_temperature"] == 54.0
        read(hass, WIRED[1], 54.5)
        await tick(hass, manager, clock, 15, 3)
        assert hass.states.get("sensor.cook_1").attributes["awaiting_pull"] is True
        read(hass, WIRED[1], 33)
        await tick(hass, manager, clock)
        assert hass.states.get("sensor.cook_1").state == "resting"
        assert hass.states.get("sensor.cook_1_time_remaining").state == "10"
        # The second is still searing: the pit is not idle yet.
        assert hass.states.get("sensor.barrel_smoker").state != "idle"


async def test_cook_alerts_name_the_pit(hass: HomeAssistant) -> None:
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    clock = {"now": 1_000_000.0}
    first, second = clocked(clock)
    with first, second:
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {"slot": 1, "name": "Chicken", "pit": "Kamado Joe", "probe": WIRED[2], "target": 70},
            blocking=True,
            context=Context(user_id="user-alex"),
        )
        # Starting a cook in a pit lights it.
        assert manager.pits[KAMADO].active and manager.pits[KAMADO].started_by == "user-alex"
        read(hass, WIRED[2], 71)
        await tick(hass, manager, clock, 15, 4)
        reached = cook_alerts(calls["alex"], 1)[0]
        assert reached["title"] == "🔥 Chicken · Kamado Joe"
        assert reached["message"] == "Reached 71°, take it off"
    # The record says where it was cooked.
    assert hass.states.get("sensor.cook_1").attributes["pit_name"] == "Kamado Joe"


async def test_a_cook_by_the_clock_with_no_probe(hass: HomeAssistant) -> None:
    """Thigh fillets: too thin for a probe, twelve minutes on the grill."""
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    kamado = manager.pits[KAMADO]
    events = []
    hass.bus.async_listen(EVENT_COOK, lambda event: events.append(event.data))
    clock = {"now": 1_000_000.0}
    first, second = clocked(clock)
    with first, second:
        manager.set_pit_probe(kamado, WIRED[2])
        await manager.async_set_pit_target(kamado, 190.0)
        await manager.async_light_pit(kamado, "user-alex")
        read(hass, WIRED[2], 190)
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {"slot": 1, "pit": "kamado_joe", "recipe": "chicken_thighs", "minutes": 12},
            blocking=True,
            context=Context(user_id="user-alex"),
        )
        await hass.async_block_till_done()
        state = hass.states.get("sensor.cook_1")
        assert state.state == "cooking"
        assert state.attributes["timed"] is True and state.attributes["minutes"] == 12
        assert state.attributes["turn_reminder"] is True  # the recipe turns its meat
        assert state.attributes["probe"] is None
        assert state.attributes["started_by"] == "Alex"
        assert hass.states.get("number.cook_1_cook_time").state == "12.0"
        # The recipe's 190° did not need setting: it was the pit's already.
        assert kamado.target == 190.0

        await tick(hass, manager, clock, 15, 4 * 5)  # five minutes
        state = hass.states.get("sensor.cook_1")
        assert state.state == "cooking"
        assert hass.states.get("binary_sensor.cook_1_attention").state == "off"
        assert 6.5 <= float(hass.states.get("sensor.cook_1_time_remaining").state) <= 7.5
        assert 40 < float(hass.states.get("sensor.cook_1_progress").state) < 45

        await tick(hass, manager, clock, 15, 4 * 2)  # seven minutes: turned at six
        turn = [alert for alert in cook_alerts(calls["alex"], 1) if alert["message"].startswith("Turn it over")]
        assert len(turn) == 1 and turn[0]["title"] == "🍗 Chicken thighs or wings · Kamado Joe"

        # Three more minutes asked for from the card, mid-cook.
        await hass.services.async_call(
            "number", "set_value", {"entity_id": "number.cook_1_cook_time", "value": 15}, blocking=True
        )
        assert manager.slots[0].cook.minutes == 15
        await tick(hass, manager, clock, 15, 4 * 6)  # thirteen minutes: past the old end
        assert hass.states.get("sensor.cook_1").state == "cooking"
        await tick(hass, manager, clock, 15, 4 * 2 + 1)  # fifteen
        assert hass.states.get("sensor.cook_1").state == "resting"
        messages = [alert["message"] for alert in cook_alerts(calls["alex"], 1)]
        assert any("min to go" in message for message in messages)
        assert any(message.startswith("Time is up, take it off") for message in messages)
        # Resting, and the only cook in the pit: the pit stays lit, and goes quiet.
        assert kamado.active and hass.states.get("sensor.kamado_joe").state == "idle"

        await tick(hass, manager, clock, 15, 4 * 5 + 1)
        assert hass.states.get("sensor.cook_1").state == "done"
    kinds = [event["type"] for event in events if event["slot"] == 1]
    assert "probe_lost" not in kinds and "stalled" not in kinds
    assert manager.history.items[0]["timed"] is True and manager.history.items[0]["minutes"] == 15
    assert manager.history.items[0]["pit"] == "Kamado Joe"


async def test_a_timed_cook_outside_any_pit_and_without_a_turn(hass: HomeAssistant) -> None:
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    clock = {"now": 1_000_000.0}
    first, second = clocked(clock)
    with first, second:
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {"slot": 3, "name": "Sausages", "recipe": "chicken_thighs", "minutes": 8, "turn_reminder": False},
            blocking=True,
        )
        assert hass.states.get("sensor.cook_3").attributes["turn_reminder"] is False
        await tick(hass, manager, clock, 15, 4 * 8 + 1)
        assert hass.states.get("sensor.cook_3").state == "resting"
        messages = [call.data["message"] for call in calls["house"]]
        assert not any("turn" in message.lower() for message in messages)
        assert any("time is up" in message.lower() for message in messages)
        # Back to cooking to a temperature: the slot's next cook is an ordinary one.
        await hass.services.async_call(DOMAIN, "stop_cook", {"slot": 3}, blocking=True)
        await hass.services.async_call(
            "number", "set_value", {"entity_id": "number.cook_3_cook_time", "value": 0}, blocking=True
        )
        await hass.services.async_call(
            DOMAIN, "start_cook", {"slot": 3, "probe": WIRED[3], "target": 60}, blocking=True
        )
        assert hass.states.get("sensor.cook_3").attributes["timed"] is False
        assert not manager.slots[2].cook.timed


async def test_probes_in_use_are_not_offered_again(hass: HomeAssistant) -> None:
    entry, _ = await setup(hass)
    manager = entry.runtime_data
    meat = lambda slot: hass.states.get(f"select.cook_{slot}_probe").attributes["options"]  # noqa: E731
    grill = lambda slot: hass.states.get(f"select.cook_{slot}_grill_probe").attributes["options"]  # noqa: E731
    everything = ["None", *(NAMES[probe] for probe in (*WIRED, *WIRELESS))]
    # Meat probes: every probe but the ambient sensors, which read the air.
    assert meat(1) == ["None", *(NAMES[probe] for probe in (*WIRED, WIRELESS[0], WIRELESS[2]))]
    assert grill(1) == everything

    manager.set_pit_probe(manager.pits[KAMADO], WIRED[2])
    await manager.async_light_pit(manager.pits[KAMADO])
    await hass.services.async_call(DOMAIN, "start_cook", {"slot": 1, "probe": WIRELESS[0], "target": 70}, blocking=True)
    await hass.async_block_till_done()
    # Cook 1 keeps its own probe in its list; the others lose it, and the lit pit's probe.
    assert NAMES[WIRELESS[0]] in meat(1)
    assert NAMES[WIRELESS[0]] not in meat(2) and NAMES[WIRED[2]] not in meat(2)
    assert NAMES[WIRELESS[2]] in meat(2) and NAMES[WIRED[0]] in meat(2)
    # A probe that is in a piece of meat is not offered as a grill or pit probe either.
    assert NAMES[WIRELESS[0]] not in grill(2)
    pit_probes = hass.states.get("select.barrel_smoker_pit_probe").attributes["options"]
    assert NAMES[WIRELESS[0]] not in pit_probes and NAMES[WIRED[0]] in pit_probes
    # The same grill thermometer may read for a second pit's worth of cooks: it stays on offer.
    assert NAMES[WIRED[2]] in grill(2)
    online = hass.states.get("sensor.cook_manager_probes_online").attributes["probes"]
    used = {probe["entity_id"]: probe["used_by"] for probe in online}
    assert used[WIRELESS[0]] == "Cook 1" and used[WIRED[2]] == "Kamado Joe" and used[WIRED[0]] is None

    await hass.services.async_call(DOMAIN, "stop_cook", {"slot": 1}, blocking=True)
    await hass.async_block_till_done()
    assert NAMES[WIRELESS[0]] in meat(2)


async def test_a_wireless_probe_in_a_pit_without_a_pit_probe_uses_its_ambient(hass: HomeAssistant) -> None:
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    slot = await manager.async_new_cook(BARREL)
    manager.set_probe(slot, WIRELESS[0])
    assert slot.grill_probe == WIRELESS[1]
    await manager.async_start(slot)
    # No pit probe: the cook watches the grill itself, through its ambient sensor.
    assert not slot.cook.quiet_grill and slot.cook.grill_follows_meat
    # A thermometer goes into the pit: the cooks in it go by that from then on.
    manager.set_pit_probe(manager.pits[BARREL], WIRED[0])
    assert slot.grill_probe == WIRED[0] and slot.cook.quiet_grill and not slot.cook.grill_follows_meat
    assert manager.meat_ambient(slot) == WIRELESS[1]
    # And comes out again: back to the ambient sensor.
    manager.set_pit_probe(manager.pits[BARREL], None)
    assert slot.grill_probe == WIRELESS[1] and not slot.cook.quiet_grill and slot.cook.grill_follows_meat


async def test_the_controller_belongs_to_the_pit(hass: HomeAssistant) -> None:
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    kamado = manager.pits[KAMADO]
    climate = calls["climate"]
    # Chosen while the pit is off: nothing is sent.
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.kamado_joe_controller", "option": "Fan"}, blocking=True
    )
    assert kamado.controller == "climate.fan" and climate == []
    await manager.async_set_pit_target(kamado, 180.0)
    assert climate == []
    # Lit: the controller is handed the target, and every change after.
    await manager.async_light_pit(kamado)
    await hass.async_block_till_done()
    assert climate[-1].data == {"entity_id": "climate.fan", "temperature": 180}
    await manager.async_set_pit_target(kamado, 200.0)
    await hass.async_block_till_done()
    assert climate[-1].data == {"entity_id": "climate.fan", "temperature": 200}
    # A cook in the pit has the pit's controller, and its recipe's stages move the pit
    # while it is the only cook there.
    slot = await manager.async_new_cook(KAMADO)
    assert slot.controller == "climate.fan" and slot.grill_target == 200.0
    assert hass.states.get("select.cook_1_grill_controller").state == "Fan"
    manager.set_probe(slot, WIRED[2])
    staged = next(
        (recipe for recipe in manager.recipes.values() if recipe.stages and recipe.stages[0].grill_temp is not None),
        None,
    )
    assert staged is not None
    manager.set_recipe(slot, staged.id)
    # The pit is lit: choosing a recipe does not move a fire that is already burning.
    assert kamado.target == 200.0
    assert hass.states.get("sensor.cook_1").attributes["recipe_grill"] == staged.stages[0].grill_temp
    await manager.async_start(slot)
    await hass.async_block_till_done()
    # Starting it does: the first stage's temperature is the pit's now.
    assert kamado.target == staged.stages[0].grill_temp
    assert climate[-1].data["temperature"] == round(staged.stages[0].grill_temp)

    # A second cook starts beside it: the pit stays where it is.
    other = await manager.async_new_cook(KAMADO)
    manager.set_recipe(other, staged.id)
    await manager.async_set_pit_target(kamado, 150.0)
    await manager.async_start(other)
    await hass.async_block_till_done()
    assert kamado.target == 150.0 and other.cook.grill_target == 150.0 and slot.cook.grill_target == 150.0

    # The pit goes without a controller, mid-cook: nobody is handed anything from then on.
    sent = len(climate)
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.cook_1_grill_controller", "option": "None"}, blocking=True
    )
    assert kamado.controller is None and other.controller is None
    await manager.async_set_pit_target(kamado, 160.0)
    await hass.async_block_till_done()
    assert len(climate) == sent


async def test_a_recipe_sets_the_target_of_a_pit_that_is_not_lit(hass: HomeAssistant) -> None:
    entry, _ = await setup(hass)
    manager = entry.runtime_data
    kamado = manager.pits[KAMADO]
    slot = await manager.async_new_cook(KAMADO)
    manager.set_recipe(slot, "chicken_thighs")
    assert kamado.target == 190.0 and slot.grill_target == 190.0
    # A second cook waiting in the same pit does not move it again.
    other = await manager.async_new_cook(KAMADO)
    brisket = next(recipe for recipe in manager.recipes.values() if recipe.grill_temp and recipe.grill_temp < 150)
    manager.set_recipe(other, brisket.id)
    assert kamado.target == 190.0 and other.grill_target == 190.0
    assert hass.states.get(f"sensor.cook_{other.index}").attributes["recipe_grill"] == brisket.grill_temp


async def test_slots_are_handed_out_fairly(hass: HomeAssistant, hass_ws_client) -> None:
    entry, calls = await setup(hass, slots=2)
    manager = entry.runtime_data
    client = await hass_ws_client(hass)
    clock = {"now": 1_000_000.0}
    first, second = clocked(clock)
    with first, second:
        one = await manager.async_new_cook(KAMADO)
        manager.set_name(one, "Mine")
        two = await manager.async_new_cook(BARREL)
        assert (one.index, two.index) == (1, 2)
        # Both taken a moment ago and not started: nobody's setup is taken from under them.
        await client.send_json_auto_id({"type": "cook_manager/new_cook", "pit": KAMADO})
        answer = await client.receive_json()
        assert not answer["success"] and "cook slots are in use" in answer["error"]["message"]
        assert one.name == "Mine"

        # A cook that is stopped gives its slot up at once, for whoever cooks next.
        await manager.async_start(two, "user-sam")
        manager.configure_slot(two, notify=["all"])
        await tick(hass, manager, clock, 15, 4)
        await manager.async_stop(two)
        assert two.claimed_at is None and hass.states.get("sensor.cook_2").attributes["claimed"] is False
        # Alerts go back to whoever starts the next cook in the slot.
        assert two.notify == ["starter"]
        await client.send_json_auto_id({"type": "cook_manager/new_cook", "pit": None})
        answer = await client.receive_json()
        assert answer["success"] and answer["result"]["slot"] == 2
        assert two.pit is None and two.cook is None and two.claimed_at is not None

        # Slot 1 was taken and never started. After a while it is given to someone who asks.
        clock["now"] += 600
        await client.send_json_auto_id({"type": "cook_manager/new_cook", "pit": BARREL})
        answer = await client.receive_json()
        assert answer["success"] and answer["result"]["slot"] == 1
        assert one.name == "" and one.pit == BARREL

        # Released by hand: free at once.
        await client.send_json_auto_id({"type": "cook_manager/release_cook", "slot": 2})
        assert (await client.receive_json())["success"]
        assert two.claimed_at is None and two.pit is None
        again = await manager.async_new_cook(BARREL)
        assert again is two

        # A running cook is not released.
        await manager.async_start(again)
        await client.send_json_auto_id({"type": "cook_manager/release_cook", "slot": 2})
        assert not (await client.receive_json())["success"]
        assert again.cook.active


async def test_pits_and_cooks_come_back_after_a_restart(hass: HomeAssistant) -> None:
    entry, calls = await setup(hass)
    manager = entry.runtime_data
    clock = {"now": 1_000_000.0}
    first, second = clocked(clock)
    with first, second:
        kamado = manager.pits[KAMADO]
        manager.set_pit_probe(kamado, WIRED[2])
        await manager.async_set_pit_controller(kamado, "climate.fan")
        await manager.async_set_pit_target(kamado, 185.0)
        await manager.async_light_pit(kamado, "user-alex")
        read(hass, WIRED[2], 186)
        await tick(hass, manager, clock, 15, 8)
        slot = await manager.async_new_cook(KAMADO)
        manager.set_minutes(slot, 20)
        manager.configure_slot(slot, turn=True)
        await manager.async_start(slot, "user-alex")
        await tick(hass, manager, clock, 15, 8)
        assert hass.states.get("sensor.kamado_joe").state == "ready"

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        clock["now"] += 60
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        manager = entry.runtime_data
        kamado = manager.pits[KAMADO]
        await tick(hass, manager, clock)
        assert kamado.active and kamado.probe == WIRED[2] and kamado.controller == "climate.fan"
        assert kamado.target == 185.0 and kamado.started_by == "user-alex"
        assert hass.states.get("sensor.kamado_joe").state == "ready"
        assert hass.states.get("sensor.kamado_joe").attributes["started_by"] == "Alex"
        slot = manager.slots[0]
        assert slot.pit == KAMADO and slot.minutes == 20 and slot.turn is True and slot.claimed_at is not None
        assert slot.cook.timed and slot.cook.quiet_grill and slot.cook.turn_at == 0.5
        assert hass.states.get("sensor.cook_1").state == "cooking"
        assert hass.states.get("sensor.cook_1").attributes["timed"] is True


async def test_a_pit_taken_out_of_the_options_goes_with_its_device(hass: HomeAssistant) -> None:
    entry, _ = await setup(hass)
    manager = entry.runtime_data
    slot = await manager.async_new_cook(BARREL)
    manager.set_probe(slot, WIRED[0])
    assert pit_device(hass, entry, BARREL) is not None

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS, "pits": [" Kamado Joe ", "kamado joe", "", "Offset"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    # Blanks and repeats are dropped.
    assert entry.options["pits"] == ["Kamado Joe", "Offset"]
    manager = entry.runtime_data
    assert list(manager.pits) == [KAMADO, "offset"]
    assert pit_device(hass, entry, BARREL) is None
    assert hass.states.get("sensor.barrel_smoker") is None
    assert hass.states.get("sensor.offset").state == "off"
    # The cook that was set up in it is in no pit now, and keeps the rest of its setup.
    assert manager.slots[0].pit is None and manager.slots[0].probe == WIRED[0]
    assert hass.states.get("select.cook_1_pit").state == "None"


async def test_moving_a_running_cook_into_a_pit(hass: HomeAssistant) -> None:
    entry, _ = await setup(hass)
    manager = entry.runtime_data
    await hass.services.async_call(
        DOMAIN,
        "start_cook",
        {"slot": 1, "probe": WIRED[0], "grill_probe": WIRED[1], "grill_target": 140, "target": 70},
        blocking=True,
    )
    slot = manager.slots[0]
    assert not slot.cook.quiet_grill
    kamado = manager.pits[KAMADO]
    manager.set_pit_probe(kamado, WIRED[2])
    await manager.async_set_pit_target(kamado, 180.0)
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.cook_1_pit", "option": "Kamado Joe"}, blocking=True
    )
    # The pit is lit by the cook that is already on, and the cook goes by the pit.
    assert kamado.active and slot.pit == KAMADO
    assert slot.grill_probe == WIRED[2] and slot.cook.grill_target == 180.0 and slot.cook.quiet_grill
    # Across to the other pit, which has no probe of its own: it stops reading the pit it left.
    await manager.async_set_pit(slot, BARREL)
    assert slot.pit == BARREL and slot.grill_probe is None and manager.pits[BARREL].active
    assert not slot.cook.quiet_grill
    await manager.async_set_pit(slot, KAMADO)
    assert slot.grill_probe == WIRED[2] and slot.cook.quiet_grill
    # Out again: it keeps what it had in the pit and sends its own grill alerts.
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.cook_1_pit", "option": "None"}, blocking=True
    )
    assert slot.pit is None and slot.grill_probe == WIRED[2] and not slot.cook.quiet_grill
    assert slot.cook.grill_target == 180.0

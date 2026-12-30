"""Home Assistant side: setup screens, entities, a cook end to end."""

import json
from pathlib import Path
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.cook_manager.const import DOMAIN, EVENT_COOK

OPTIONS = {
    "slots": 2,
    "probes": ["sensor.probe_a", "sensor.probe_b", "climate.pit"],
    "grill_controllers": ["climate.pit"],
    "notify_services": ["notify.phone"],
    "ignored_readings": "-1",
    "pre_alert": 5,
    "grill_tolerance": 15,
}

TEMP = {"unit_of_measurement": "°C", "device_class": "temperature"}


def set_probes(hass: HomeAssistant, a="20", b="-1.0", pit=25) -> None:
    hass.states.async_set("sensor.probe_a", a, {**TEMP, "friendly_name": "Probe A"})
    hass.states.async_set("sensor.probe_b", b, {**TEMP, "friendly_name": "Probe B"})
    hass.states.async_set("climate.pit", "off", {"current_temperature": pit, "friendly_name": "Pit"})


async def setup(hass: HomeAssistant) -> MockConfigEntry:
    set_probes(hass)
    entry = MockConfigEntry(domain=DOMAIN, title="Cook Manager", data={}, options=OPTIONS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_config_flow(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    with patch("custom_components.cook_manager.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"slots": 3, "probes": ["sensor.probe_a"], "pre_alert": 5, "grill_tolerance": 15},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"]["slots"] == 3
    assert result["options"]["probes"] == ["sensor.probe_a"]


async def test_options_flow(hass: HomeAssistant) -> None:
    entry = await setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**OPTIONS, "slots": 1})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get("sensor.cook_1") is not None
    assert len(entry.runtime_data.slots) == 1


async def test_entities_and_probe_choices(hass: HomeAssistant) -> None:
    await setup(hass)
    assert hass.states.get("sensor.cook_1").state == "idle"
    assert hass.states.get("binary_sensor.cook_manager_cooking").state == "off"
    # Probe B reads -1.0, which means nothing is plugged in.
    assert hass.states.get("sensor.cook_manager_probes_online").state == "2"
    assert hass.states.get("select.cook_1_probe").attributes["options"] == ["None", "Probe A", "Pit"]
    recipes = hass.states.get("select.cook_1_recipe").attributes["options"]
    assert recipes[0] == "Manual"
    assert "Beef steak" in recipes

    set_probes(hass, b="22.5")
    await hass.async_block_till_done()
    assert "Probe B" in hass.states.get("select.cook_1_probe").attributes["options"]


async def test_recipe_sets_targets(hass: HomeAssistant) -> None:
    await setup(hass)
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.cook_1_recipe", "option": "Beef steak"}, blocking=True
    )
    assert hass.states.get("number.cook_1_target").state == "57.0"
    assert hass.states.get("number.cook_1_grill_target").state == "230.0"
    assert hass.states.get("select.cook_1_doneness").state == "Medium rare"
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.cook_1_doneness", "option": "Medium"}, blocking=True
    )
    assert hass.states.get("number.cook_1_target").state == "63.0"


async def test_cook_end_to_end(hass: HomeAssistant, hass_ws_client) -> None:
    entry = await setup(hass)
    manager = entry.runtime_data
    notify = async_mock_service(hass, "notify", "phone")
    climate = async_mock_service(hass, "climate", "set_temperature")
    events = []
    hass.bus.async_listen(EVENT_COOK, lambda event: events.append(event.data))

    clock = {"now": 1_000_000.0}
    with (
        patch("custom_components.cook_manager.manager.time.time", side_effect=lambda: clock["now"]),
        patch("custom_components.cook_manager.sensor.time.time", side_effect=lambda: clock["now"]),
    ):
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {
                "slot": 1,
                "name": "Roast",
                "probe": "sensor.probe_a",
                "grill_probe": "climate.pit",
                "grill_controller": "climate.pit",
                "recipe": "beef_roast",
                "doneness": "medium",
                "weight": 2.4,
            },
            blocking=True,
        )
        await hass.async_block_till_done()
        assert hass.states.get("sensor.cook_1").state == "cooking"
        assert hass.states.get("binary_sensor.cook_manager_cooking").state == "on"
        assert climate[-1].data == {"entity_id": "climate.pit", "temperature": 160}

        # Heat up: one degree a minute on the meat, grill steady at 160.
        meat = 20.0
        while meat < 58.5:
            clock["now"] += 15
            meat += 0.25
            set_probes(hass, a=str(meat), pit=160)
            await manager._async_tick()
        await hass.async_block_till_done()
        assert hass.states.get("sensor.cook_1_time_remaining").state not in ("unknown", "unavailable")
        assert hass.states.get("sensor.cook_1_temperature").state == "58.5"

        # Pull temperature is 63 - 4 = 59.
        for _ in range(4):
            clock["now"] += 15
            set_probes(hass, a="59.5", pit=160)
            await manager._async_tick()
        await hass.async_block_till_done()
        # At its temperature: it asks to come off, and waits to see that it has.
        state = hass.states.get("sensor.cook_1")
        assert state.state == "cooking" and state.attributes["awaiting_pull"] is True
        attention = hass.states.get("binary_sensor.cook_1_attention")
        assert attention.state == "on" and attention.attributes["reason"] == "take_off"

        # The probe is pulled out and the roast comes off: the rest starts.
        clock["now"] += 15
        set_probes(hass, a="31", pit=110)
        await manager._async_tick()
        await hass.async_block_till_done()
        state = hass.states.get("sensor.cook_1")
        assert state.state == "resting" and state.attributes["probe_out"] is True
        # What the probe reads on the bench is not shown as the meat.
        assert hass.states.get("sensor.cook_1_temperature").state == "unknown"
        # Resting: the grill well under its target is no longer this cook's worry.
        assert state.attributes["grill_state"] is None
        assert hass.states.get("binary_sensor.cook_1_attention").state == "off"

        clock["now"] += 20 * 60 + 15
        await manager._async_tick()
        await hass.async_block_till_done()
        assert hass.states.get("sensor.cook_1").state == "done"
        assert hass.states.get("binary_sensor.cook_1_attention").state == "on"
        assert hass.states.get("sensor.cook_1").attributes["max_temperature"] == 59.5

        await hass.services.async_call("button", "press", {"entity_id": "button.cook_1_stop"}, blocking=True)
        assert hass.states.get("sensor.cook_1").state == "idle"

    kinds = [event["type"] for event in events]
    assert "approaching" in kinds
    assert "target_reached" in kinds
    assert "done" in kinds
    messages = [call.data["message"] for call in notify]
    assert any("take it off" in message for message in messages)
    assert any("Done" in message for message in messages)
    assert len(manager.history.items) == 1
    assert manager.history.items[0]["recipe_id"] == "beef_roast"
    assert manager.history.items[0]["weight_kg"] == 2.4
    record_file = Path(hass.config.path("cook_manager/cooks")) / manager.history.items[0]["file"]
    record = json.loads(record_file.read_text(encoding="utf-8"))

    # The history card reads the list and the record over the websocket.
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "cook_manager/history"})
    listed = (await client.receive_json())["result"]["cooks"]
    assert [item["file"] for item in listed] == [record_file.name]
    assert listed[0]["icon"] == "mdi:food-steak" and listed[0]["completed"]
    await client.send_json_auto_id({"type": "cook_manager/record", "file": record_file.name})
    assert (await client.receive_json())["result"]["samples"] == record["samples"]
    await client.send_json_auto_id({"type": "cook_manager/record", "file": "../../secrets.yaml"})
    assert not (await client.receive_json())["success"]

    # Deleting takes the cook out of the list and removes its file.
    await client.send_json_auto_id({"type": "cook_manager/delete_record", "started_at": 1.0})
    assert (await client.receive_json())["error"]["code"] == "not_found"
    await client.send_json_auto_id({"type": "cook_manager/delete_record", "started_at": listed[0]["started_at"]})
    assert (await client.receive_json())["result"] == {"cooks": []}
    assert manager.history.items == [] and not record_file.exists()
    await client.send_json_auto_id({"type": "cook_manager/record", "file": record_file.name})
    assert (await client.receive_json())["error"]["code"] == "not_found"
    assert record["format"] == 3
    assert record["columns"] == ["time", "meat", "grill", "controller_target", "controller_output", "ambient"]
    assert record["controller"]["kind"] == "climate"
    assert len(record["samples"][0]) == 6
    assert record["sources"]["probe"]["entity_id"] == "sensor.probe_a"
    assert len(record["samples"]) >= 70
    assert "target_reached" in [event["type"] for event in record["events"]]


async def test_previous_stage_brings_a_finished_cook_back(hass: HomeAssistant) -> None:
    entry = await setup(hass)
    manager = entry.runtime_data
    climate = async_mock_service(hass, "climate", "set_temperature")
    clock = {"now": 1_000_000.0}
    with (
        patch("custom_components.cook_manager.manager.time.time", side_effect=lambda: clock["now"]),
        patch("custom_components.cook_manager.sensor.time.time", side_effect=lambda: clock["now"]),
    ):
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {
                "slot": 1,
                "name": "Roast",
                "probe": "sensor.probe_a",
                "grill_probe": "climate.pit",
                "grill_controller": "climate.pit",
                "recipe": "beef_roast",
                "doneness": "medium",
            },
            blocking=True,
        )

        async def tick(seconds: float, meat: str) -> None:
            clock["now"] += seconds
            set_probes(hass, a=meat, pit=160)
            await manager._async_tick()
            await hass.async_block_till_done()

        for _ in range(8):
            await tick(15, "40")
        # Moved on by hand 19 degrees short, and left until the rest ran out.
        await hass.services.async_call("button", "press", {"entity_id": "button.cook_1_next_stage"}, blocking=True)
        assert hass.states.get("sensor.cook_1").state == "resting"
        await tick(20 * 60 + 15, "41")
        assert hass.states.get("sensor.cook_1").state == "done"
        assert len(manager.history.items) == 1 and manager.history.items[0]["max_meat"] == 41.0

        calls = len(climate)
        await hass.services.async_call("button", "press", {"entity_id": "button.cook_1_previous_stage"}, blocking=True)
        await hass.async_block_till_done()
        assert hass.states.get("sensor.cook_1").state == "cooking"
        assert hass.states.get("sensor.cook_1_stage").state == "Cook"
        # The controller is given its target again.
        assert len(climate) == calls + 1 and climate[-1].data == {"entity_id": "climate.pit", "temperature": 160}

        for _ in range(4):
            await tick(15, "59.5")
        assert hass.states.get("sensor.cook_1").attributes["awaiting_pull"] is True
        # Off with the probe left in: Next stage starts the rest.
        await hass.services.async_call(DOMAIN, "next_stage", {"slot": 1}, blocking=True)
        assert hass.states.get("sensor.cook_1").state == "resting"
        # The service does the same from a rest.
        await hass.services.async_call(DOMAIN, "previous_stage", {"slot": 1}, blocking=True)
        assert hass.states.get("sensor.cook_1").state == "cooking"
        for _ in range(4):
            await tick(15, "60")
        await hass.services.async_call(DOMAIN, "next_stage", {"slot": 1}, blocking=True)
        await tick(20 * 60 + 15, "61")
        assert hass.states.get("sensor.cook_1").state == "done"

    # Finished twice, in the history once, with the whole cook.
    assert len(manager.history.items) == 1 and manager.history.items[0]["max_meat"] == 61.0


async def test_a_finished_cook_leaves_its_slot_by_itself(hass: HomeAssistant) -> None:
    """19 December: three cooks still "done", with attention on, an hour and a half after dinner."""
    entry = await setup(hass)
    manager = entry.runtime_data
    notify = async_mock_service(hass, "notify", "phone")
    events = []
    hass.bus.async_listen(EVENT_COOK, lambda event: events.append(event.data["type"]))
    clock = {"now": 1_000_000.0}

    async def tick(seconds: float, meat: str) -> None:
        clock["now"] += seconds
        set_probes(hass, a=meat, pit=160)
        await manager._async_tick()
        await hass.async_block_till_done()

    async def cook_to_done(slot: int, pulled: str) -> None:
        await hass.services.async_call(
            DOMAIN,
            "start_cook",
            {"slot": slot, "name": "Thighs", "probe": "sensor.probe_a", "target": 75},
            blocking=True,
        )
        for _ in range(24):
            await tick(15, "50")
        for _ in range(4):
            await tick(15, "76")
        await tick(15, pulled)
        if hass.states.get(f"sensor.cook_{slot}").state != "done":
            await hass.services.async_call(DOMAIN, "next_stage", {"slot": slot}, blocking=True)
        assert hass.states.get(f"sensor.cook_{slot}").state == "done"

    with (
        patch("custom_components.cook_manager.manager.time.time", side_effect=lambda: clock["now"]),
        patch("custom_components.cook_manager.sensor.time.time", side_effect=lambda: clock["now"]),
    ):
        # Probe pulled out: half an hour after it was done the cook is cleared away.
        await cook_to_done(1, "29")
        await tick(29 * 60, "27")
        assert hass.states.get("sensor.cook_1").state == "done"
        assert hass.states.get("binary_sensor.cook_1_attention").state == "on"
        sent = len(notify)
        await tick(90, "27")
        assert hass.states.get("sensor.cook_1").state == "idle"
        assert hass.states.get("binary_sensor.cook_1_attention").state == "off"
        assert events.count("stopped") == 1 and len(manager.history.items) == 1
        assert len(notify) == sent  # nothing is sent about it
        # The slot is free, with its setup kept, and the probe reads as a probe again.
        assert manager.slots[0].claimed_at is None and manager.slots[0].probe == "sensor.probe_a"
        assert hass.states.get("sensor.cook_1_temperature").state == "27.0"

        # Probe left in the meat (a brisket held in a cooler): it stays for as long as it reads...
        await cook_to_done(1, "76")
        await tick(3 * 3600, "70")
        assert hass.states.get("sensor.cook_1").state == "done"
        # ...and goes once the thermometer is switched off...
        clock["now"] += 60
        hass.states.async_set("sensor.probe_a", "unavailable", TEMP)
        await manager._async_tick()
        await hass.async_block_till_done()
        assert hass.states.get("sensor.cook_1").state == "idle"

        # ...or after six hours whatever it reads.
        await cook_to_done(1, "76")
        await tick(5 * 3600, "62")
        assert hass.states.get("sensor.cook_1").state == "done"
        await tick(3700, "60")
        assert hass.states.get("sensor.cook_1").state == "idle"


async def test_degrees_to_go_are_converted_as_a_difference(hass: HomeAssistant, caplog) -> None:
    """TemperatureConverter.convert_interval is removed in Home Assistant 2026.12."""
    from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

    entry = await setup(hass)
    manager = entry.runtime_data
    assert manager._display_delta(5.0) == 5.0
    hass.config.units = US_CUSTOMARY_SYSTEM
    assert manager._display_delta(5.0) == 9.0 and manager._display_temp(5.0) == 41.0
    notify = async_mock_service(hass, "notify", "phone")
    clock = {"now": 1_000_000.0}
    with patch("custom_components.cook_manager.manager.time.time", side_effect=lambda: clock["now"]):
        await hass.services.async_call(
            DOMAIN, "start_cook", {"slot": 1, "probe": "sensor.probe_a", "target": 70}, blocking=True
        )
        clock["now"] += 15
        set_probes(hass, a="66")  # 150.8 F against a target of 158 F (the service takes Celsius)
        await manager._async_tick()
        await hass.async_block_till_done()
    assert [call.data["message"] for call in notify] == ["151°, 7° to go"]
    assert "convert_interval" not in caplog.text


async def test_a_start_cook_with_a_mistake_changes_nothing(hass: HomeAssistant) -> None:
    """The name, probe and recipe were once set before the doneness was found to be wrong."""
    entry = await setup(hass)
    slot = entry.runtime_data.slot(1)
    for mistake in ({"doneness": "blue"}, {"recipe": "no_such_recipe"}, {"pit": "No such pit"}):
        call = {"slot": 1, "name": "Roast", "probe": "sensor.probe_a", "recipe": "beef_roast", **mistake}
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(DOMAIN, "start_cook", call, blocking=True)
        assert (slot.name, slot.probe, slot.recipe_id, slot.cook) == ("", None, None, None)


async def test_cook_survives_reload(hass: HomeAssistant) -> None:
    entry = await setup(hass)
    await hass.services.async_call(
        DOMAIN, "start_cook", {"slot": 2, "probe": "sensor.probe_a", "target": 70}, blocking=True
    )
    assert hass.states.get("sensor.cook_2").state == "cooking"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.cook_2").state == "cooking"
    assert hass.states.get("number.cook_2_target").state == "70.0"


async def test_silent_probe_has_no_reading(hass: HomeAssistant, freezer) -> None:
    """A sensor that keeps its last value but stops reporting drops out once the limit is set."""
    set_probes(hass)
    entry = MockConfigEntry(domain=DOMAIN, title="Cook Manager", data={}, options={**OPTIONS, "stale_minutes": 3})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    assert manager.reading("sensor.probe_a") == 20

    freezer.tick(200)
    assert manager.reading("sensor.probe_a") is None
    assert "sensor.probe_a" not in manager.online_probes()
    # A climate entity is not judged by its report time.
    assert manager.reading("climate.pit") == 25

    # The same value reported again counts as a fresh reading.
    hass.states.async_set("sensor.probe_a", "20", {**TEMP, "friendly_name": "Probe A"})
    assert manager.reading("sensor.probe_a") == 20


async def test_silent_probe_limit_off_by_default(hass: HomeAssistant, freezer) -> None:
    entry = await setup(hass)
    freezer.tick(3600)
    assert entry.runtime_data.reading("sensor.probe_a") == 20


def _register(hass: HomeAssistant, device_id: str, domain: str, object_id: str) -> None:
    from homeassistant.helpers import entity_registry as er

    er.async_get(hass).async_get_or_create(
        domain, "test", object_id, suggested_object_id=object_id, device_id=device_id
    )


async def test_link_sensors_hide_probes(hass: HomeAssistant, freezer) -> None:
    """A base that is gone, and a probe in its dock, have no reading."""
    from homeassistant.helpers import device_registry as dr

    owner = MockConfigEntry(domain="test")
    owner.add_to_hass(hass)
    devices = dr.async_get(hass)
    base = devices.async_get_or_create(config_entry_id=owner.entry_id, identifiers={("test", "base")})
    other = devices.async_get_or_create(config_entry_id=owner.entry_id, identifiers={("test", "other")})
    for domain, object_id in (
        ("sensor", "base_probe_1_internal"),
        ("sensor", "base_probe_1_ambient"),
        ("sensor", "base_probe_2_internal"),
        ("binary_sensor", "base_connected"),
        ("binary_sensor", "base_probe_1_charging"),
        ("binary_sensor", "base_probe_2_connected"),
    ):
        _register(hass, base.id, domain, object_id)
    _register(hass, other.id, "sensor", "other_probe_1")

    probes = [
        "sensor.base_probe_1_internal",
        "sensor.base_probe_1_ambient",
        "sensor.base_probe_2_internal",
        "sensor.other_probe_1",
    ]
    for probe in probes:
        hass.states.async_set(probe, "24", TEMP)
    link = {"device_class": "connectivity"}
    dock = {"device_class": "battery_charging"}
    hass.states.async_set("binary_sensor.base_connected", "on", link)
    hass.states.async_set("binary_sensor.base_probe_1_charging", "off", dock)
    hass.states.async_set("binary_sensor.base_probe_2_connected", "on", link)

    links = [
        "binary_sensor.base_connected",
        "binary_sensor.base_probe_1_charging",
        "binary_sensor.base_probe_2_connected",
    ]
    entry = MockConfigEntry(
        domain=DOMAIN, title="Cook Manager", data={}, options={**OPTIONS, "probes": probes, "link_sensors": links}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    assert manager.online_probes() == probes

    # Probe 1 goes into its dock: both of its temperatures drop out, probe 2 stays.
    hass.states.async_set("binary_sensor.base_probe_1_charging", "on", dock)
    assert manager.online_probes() == ["sensor.base_probe_2_internal", "sensor.other_probe_1"]
    hass.states.async_set("binary_sensor.base_probe_1_charging", "off", dock)

    # Probe 2 loses its own link; nothing happens until the grace period has passed.
    hass.states.async_set("binary_sensor.base_probe_2_connected", "off", link)
    assert "sensor.base_probe_2_internal" in manager.online_probes()
    freezer.tick(100)
    assert manager.online_probes() == [
        "sensor.base_probe_1_internal",
        "sensor.base_probe_1_ambient",
        "sensor.other_probe_1",
    ]
    hass.states.async_set("binary_sensor.base_probe_2_connected", "on", link)
    assert manager.online_probes() == probes

    # The base's link flaps between short sessions: off for 25 seconds is not "gone".
    hass.states.async_set("binary_sensor.base_connected", "off", link)
    freezer.tick(25)
    assert manager.online_probes() == probes
    # Off for good: every probe of that device goes, the other thermometer is untouched.
    freezer.tick(100)
    assert manager.online_probes() == ["sensor.other_probe_1"]


async def test_wireless_probe_brings_its_ambient(hass: HomeAssistant) -> None:
    """Choosing a wireless meat probe sets its own ambient sensor as the grill probe."""
    from homeassistant.helpers import device_registry as dr

    owner = MockConfigEntry(domain="test")
    owner.add_to_hass(hass)
    base = dr.async_get(hass).async_get_or_create(config_entry_id=owner.entry_id, identifiers={("test", "base")})
    probes = [
        "sensor.base_probe_1_internal_temperature",
        "sensor.base_probe_1_ambient_temperature",
        "sensor.base_probe_2_internal_temperature",
        "sensor.base_probe_2_ambient_temperature",
        "sensor.wired_probe_1",
    ]
    for probe in probes[:4]:
        _register(hass, base.id, "sensor", probe.split(".")[1])
    for probe in probes:
        hass.states.async_set(probe, "24", TEMP)
    entry = MockConfigEntry(domain=DOMAIN, title="Cook Manager", data={}, options={**OPTIONS, "probes": probes})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    slot = manager.slot(1)

    manager.set_probe(slot, probes[0])
    assert slot.grill_probe == probes[1]
    # Another wireless probe: the ambient follows it.
    manager.set_probe(slot, probes[2])
    assert slot.grill_probe == probes[3]
    # A grill probe of another kind, chosen by hand, is left alone.
    manager.set_grill_probe(slot, "sensor.wired_probe_1")
    manager.set_probe(slot, probes[0])
    assert slot.grill_probe == "sensor.wired_probe_1"
    # A wired probe has no ambient; nothing changes.
    manager.set_grill_probe(slot, None)
    manager.set_probe(slot, "sensor.wired_probe_1")
    assert slot.grill_probe is None

    # A cook on the pair waits for the meat to come off; on a wired grill probe it does not.
    manager.set_probe(slot, probes[2])
    await manager.async_start(slot)
    assert slot.cook.grill_follows_meat
    manager.set_grill_probe(slot, "sensor.wired_probe_1")
    assert not slot.cook.grill_follows_meat
    # Beside the wired grill probe the wireless probe's ambient is still read, as a third reading.
    assert manager.meat_ambient(slot) == probes[3] and slot.cook.has_ambient
    hass.states.async_set(probes[3], "131", TEMP)
    await manager._async_tick()
    await hass.async_block_till_done()
    assert slot.cook.ambient == 131.0
    assert hass.states.get("sensor.cook_1").attributes["meat_ambient"] == 131.0
    # Back on its own ambient as the grill probe there is no third reading.
    manager.set_grill_probe(slot, probes[3])
    assert manager.meat_ambient(slot) is None and not slot.cook.has_ambient and slot.cook.grill_follows_meat

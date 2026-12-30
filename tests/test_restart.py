"""A power cut, a crash or a restart in the middle of a cook: what is on disk, and what follows."""

import json
import math
from pathlib import Path
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
import voluptuous as vol

from custom_components.cook_manager.const import DOMAIN
from custom_components.cook_manager.engine import Cook, RecipeError, build_stages, cook as cook_mod, parse_recipe
from custom_components.cook_manager.engine.pit import PitWatch
from custom_components.cook_manager.ikamand import Ikamand
from custom_components.cook_manager.recipe_files import load_recipe_files

from .test_ikamand import HOST, FakeIkamand
from .test_integration import set_probes, setup


def types(events):
    return [event.type for event in events]


def restart(cook: Cook, now: float) -> Cook:
    """What Home Assistant does: the cook as it was written, read back and told it was away."""
    again = Cook.from_dict(json.loads(json.dumps(cook.as_dict())))
    again.resume(now)
    return again


# ----- what is on disk -----------------------------------------------------


async def test_a_running_cook_is_written_while_it_runs(hass: HomeAssistant, hass_storage, freezer) -> None:
    """Up to 0.11.0 each tick put the save off again, so nothing was written until shutdown."""
    await setup(hass)

    async def run(seconds: int, step: int) -> None:
        for _ in range(seconds // step):
            freezer.tick(step)
            async_fire_time_changed(hass, dt_util.utcnow())
            await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN, "start_cook", {"slot": 1, "probe": "sensor.probe_a", "target": 70}, blocking=True
    )
    await run(3, 1)
    # Started: on disk within moments, not at the next half minute.
    assert hass_storage[DOMAIN]["data"]["slots"][0]["cook"]["status"] == "cooking"

    await run(300, 15)  # five minutes, one tick after another
    samples = hass_storage[DOMAIN]["data"]["slots"][0]["cook"]["samples"]
    assert len(samples) >= 8  # one every 30 s; none of them lost to a power cut now

    await hass.services.async_call(DOMAIN, "stop_cook", {"slot": 1}, blocking=True)
    await run(3, 1)
    assert hass_storage[DOMAIN]["data"]["slots"][0]["cook"]["status"] == "idle"


async def test_a_damaged_store_does_not_stop_the_setup(hass: HomeAssistant, hass_storage) -> None:
    """A null where a number belongs (how a NaN is written) falls back to the default."""
    hass_storage[DOMAIN] = {
        "version": 1,
        "key": DOMAIN,
        "data": {"slots": [{"index": 1, "target": None, "grill_target": "hot", "weight_kg": None}], "history": []},
    }
    entry = await setup(hass)
    slot = entry.runtime_data.slot(1)
    assert (slot.target, slot.grill_target, slot.weight_kg) == (63.0, 120.0, 0.0)


async def test_start_cook_refuses_what_is_not_a_temperature(hass: HomeAssistant) -> None:
    entry = await setup(hass)
    for field, value in (("target", "nan"), ("target", "inf"), ("grill_target", "nan"), ("target", 900)):
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(DOMAIN, "start_cook", {"slot": 1, field: value}, blocking=True)
    assert entry.runtime_data.slot(1).cook is None
    assert math.isfinite(entry.runtime_data.slot(1).target)


# ----- alerts after a restart ----------------------------------------------


def test_probes_get_a_while_to_come_back_after_a_restart():
    cook = Cook(name="Roast", stages=build_stages(None), target=90)
    cook.start(0)
    for t in range(0, 601, 15):
        cook.update(t, 40.0, None)

    # Home Assistant is away for ten minutes; the probe's integration is not back at once.
    cook = restart(cook, 1200)
    events = []
    for t in range(1200, 1200 + 240, 15):
        events.extend(cook.update(t, None, None))
    assert cook_mod.EVENT_PROBE_LOST not in types(events)  # not four minutes in
    assert not cook.probe_lost

    # Still nothing after the grace and the usual wait: now it is missed, once.
    for t in range(1440, 1440 + 300, 15):
        events.extend(cook.update(t, None, None))
    assert types(events).count(cook_mod.EVENT_PROBE_LOST) == 1


def test_a_restart_at_temperature_does_not_start_the_rest():
    """At its target and waiting for the meat to come off: a restart is not the probe being pulled."""
    cook = Cook(name="Roast", stages=build_stages(None, rest_minutes=10), target=60)
    cook.start(0)
    t = 0
    while not cook.awaiting_pull and t < 7200:
        cook.update(t, 20.0 + t / 30.0, None)
        t += 15
    assert cook.awaiting_pull and cook.status == cook_mod.CookStatus.COOKING

    cook = restart(cook, t + 600)
    for now in range(t + 600, t + 600 + 240, 15):
        cook.update(now, None, None)
    assert cook.status == cook_mod.CookStatus.COOKING and cook.awaiting_pull


def test_what_was_said_before_a_restart_is_not_said_again():
    cook = Cook(name="Roast", stages=build_stages(None), target=90, grill_target=120)
    cook.start(0)
    events = []

    def grill(t: float) -> float:
        """At 120, then sinking to 80 over ten minutes: too slow to be the lid."""
        return 120.0 - 40.0 * min(max(t - 600, 0), 600) / 600

    for t in range(0, 1500, 15):
        events.extend(cook.update(t, 30.0 if t < 300 else None, grill(t)))
    assert types(events).count(cook_mod.EVENT_PROBE_LOST) == 1
    assert types(events).count(cook_mod.EVENT_GRILL_LOW) == 1  # said again only after 15 minutes

    cook = restart(cook, 1500)
    assert cook.probe_lost
    events = []
    for t in range(1500, 1800, 15):
        events.extend(cook.update(t, None, 80.0))
    assert cook_mod.EVENT_PROBE_LOST not in types(events)
    assert cook_mod.EVENT_GRILL_LOW not in types(events)

    # And what follows is still said: the probe and the grill coming back.
    events = cook.update(1800, 31.0, 120.0)
    assert cook_mod.EVENT_PROBE_BACK in types(events)
    assert cook_mod.EVENT_GRILL_OK in types(events)


def test_a_pit_watch_keeps_its_alert_over_a_restart():
    watch = PitWatch(name="Kamado", target=120)
    watch.start(0)
    events = []
    for t in range(0, 1200, 15):
        events.extend(watch.update(t, 120.0 if t < 600 else 80.0))
    assert types(events).count(cook_mod.EVENT_GRILL_LOW) == 1  # at 780, and again after 15 minutes

    again = PitWatch.from_dict(json.loads(json.dumps(watch.as_dict())))
    again.resume(1200)
    events = []
    for t in range(1200, 1500, 15):
        events.extend(again.update(t, 80.0))
    assert cook_mod.EVENT_GRILL_LOW not in types(events)
    assert cook_mod.EVENT_GRILL_OK in types(again.update(1500, 120.0))


# What a cook does not keep over a restart, and why it need not. Anything else a cook holds has
# to come back from as_dict and from_dict: the test below fails for a new attribute that is in
# neither, which is how alerts came to be sent twice after a restart.
REBUILT = {
    "_display_temp": "handed in again",
    "_display_delta": "handed in again",
    "grill": "read again at the next tick",
    "ambient": "read again at the next tick",
    "_near": "read again at the next tick",
    "estimate": "worked out again at the next sample",
    "eta_seconds": "worked out again at the next sample",
    "eta_at": "worked out again at the next sample",
    "_meat_recent": "the last minute of readings",
    "_back_count": "two readings in a row, counted again",
    "_quiet_stage": "set and used within one update",
    "_timed_progress": "worked out at every tick",
    "_resumed_at": "set by the restart itself",
}


def _plain(value):
    """An attribute as something that compares: a fall tracker without its last few readings."""
    if isinstance(value, cook_mod._Fall):
        return (value.open, value.ref, value.since, value.low)
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if hasattr(value, "as_dict"):
        return value.as_dict()
    return value


@pytest.mark.parametrize("kind", ["plain", "probe lost", "lid", "wireless"])
def test_what_a_cook_holds_is_kept_or_named(kind: str) -> None:
    cook = Cook(
        name="Roast",
        stages=build_stages(None, rest_minutes=10),
        target=60,
        grill_target=120,
        has_ambient=kind == "wireless",
        turn_at=0.4,
    )
    cook.start(0)
    for t in range(0, 3000, 15):
        meat = 20 + t / 60 if t < 1500 else (None if kind == "probe lost" else min(20 + t / 60, 61))
        grill = 120 if t < 1200 else (60 if kind == "lid" and t <= 1500 else 80)
        near = (110 if t < 2000 else 40) if kind == "wireless" else None
        cook.update(t, meat, grill, (120.0, 50.0), near)

    again = Cook.from_dict(json.loads(json.dumps(cook.as_dict())))
    assert set(REBUILT) <= set(vars(cook)), "REBUILT names an attribute the cook no longer has"
    lost = [
        name for name, value in vars(cook).items() if name not in REBUILT and _plain(value) != _plain(vars(again)[name])
    ]
    assert lost == [], f"not kept over a restart: add to Cook.as_dict and from_dict, or to REBUILT: {lost}"


# ----- the iKamand ----------------------------------------------------------


async def test_a_boost_found_running_ends_when_it_was_going_to() -> None:
    """Flat out with minutes left is a boost. It was once taken as a target and renewed for a day."""
    fake = FakeIkamand()
    fake.state.update({"acs": "1", "tpt": "260", "sce": str(int(fake.now()) + 300)})
    p = fake.patches()
    with p[0], p[1], p[2]:
        device = Ikamand(HOST)
        await device.async_update()
        assert device.boosting and device.wanted_target is None
        assert fake.posts == []  # left to run out its time

        fake.advance(301)
        await device.async_update()
        assert not device.boosting
        assert fake.posts[-1]["acs"] == 0


async def test_a_cook_at_the_highest_temperature_is_carried_on_with() -> None:
    """Pizza at 260 has most of a day left on the device: that is a target, not a boost."""
    fake = FakeIkamand()
    fake.state.update({"acs": "1", "tpt": "260", "sce": str(int(fake.now()) + 80000)})
    p = fake.patches()
    with p[0], p[1], p[2]:
        device = Ikamand(HOST)
        await device.async_update()
        assert device.wanted_target == 260 and not device.boosting


async def test_what_was_asked_of_the_device_is_kept() -> None:
    fake = FakeIkamand()
    p = fake.patches()
    with p[0], p[1], p[2]:
        device = Ikamand(HOST)
        await device.async_update()
        await device.async_set_target(120)
        fake.advance(30)
        await device.async_boost(10)
        kept = json.loads(json.dumps(device.as_dict()))

        # Restarted during the boost: it ends at its time and goes back to the target.
        again = Ikamand(HOST)
        again.restore(kept)
        fake.advance(30)
        await again.async_update()
        assert again.boosting and fake.posts[-1]["tpt"] == 260
        fake.advance(601)
        await again.async_update()
        assert not again.boosting and fake.posts[-1]["tpt"] == 120

        # Nothing asked of it and found running: started some other way, and left alone.
        fake.state.update({"acs": "1", "tpt": "135", "sce": str(int(fake.now()) + 80000)})
        posts = len(fake.posts)
        other = Ikamand(HOST)
        other.restore({"wanted_target": None, "last_target": 110, "boost_until": None})
        fake.advance(30)
        await other.async_update()
        assert other.wanted_target == 135 and len(fake.posts) == posts


async def test_a_reply_that_is_not_a_number_is_no_reading() -> None:
    fake = FakeIkamand()
    fake.state.update({"time": "inf", "pt": "nan", "t1": "inf", "dc": "inf", "tpt": "inf"})
    p = fake.patches()
    with p[0], p[1], p[2]:
        device = Ikamand(HOST)
        await device.async_update()  # "inf" once raised OverflowError out of every poll
        assert device.online
        assert device.temperature("pit") is None and device.temperature("p1") is None
        assert device.fan == 0


async def test_a_boost_survives_a_reload_and_still_ends(hass: HomeAssistant) -> None:
    """Changing a setup option during "Fire it up", with no cook on: the fan must not stay flat out."""
    fake = FakeIkamand()
    p = fake.patches()
    with p[0], p[1], p[2], p[3], p[4]:
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Cook Manager",
            data={},
            options={"slots": 1, "probes": [], "ikamand_hosts": HOST, "pre_alert": 5, "grill_tolerance": 15},
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        manager = entry.runtime_data
        await manager._async_poll_ikamands()
        await manager.ikamands[HOST].async_boost(10)
        assert fake.posts[-1]["tpt"] == 260
        ends = manager.ikamands[HOST].boost_until

        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)  # the first poll after setup
        device = entry.runtime_data.ikamands[HOST]
        assert device is not manager.ikamands[HOST]
        fake.advance(30)
        await entry.runtime_data._async_poll_ikamands()
        assert device.boosting and device.boost_until == ends and device.wanted_target is None

        fake.advance(601)
        await entry.runtime_data._async_poll_ikamands()
        assert not device.boosting
        assert fake.posts[-1]["acs"] == 0 and fake.state["acs"] == "0"


# ----- diagnostics ----------------------------------------------------------


async def test_diagnostics_leave_out_who_and_where(hass: HomeAssistant) -> None:
    from custom_components.cook_manager.diagnostics import async_get_config_entry_diagnostics

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Cook Manager",
        data={},
        options={
            "slots": 1,
            "probes": ["sensor.probe_a"],
            "notify_services": ["notify.mobile_app_sams_phone"],
            "ikamand_hosts": "192.0.2.10",
            "notify_url": "/lovelace/bbq",
            "pre_alert": 5,
            "grill_tolerance": 15,
        },
    )
    set_probes(hass)
    entry.add_to_hass(hass)
    with patch.object(Ikamand, "_get", return_value=None):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await hass.services.async_call(
            DOMAIN, "start_cook", {"slot": 1, "probe": "sensor.probe_a", "target": 70}, blocking=True
        )
        for _ in range(100):  # more of a curve than the report keeps
            await entry.runtime_data._async_tick()
        report = await async_get_config_entry_diagnostics(hass, entry)

    text = json.dumps(report)  # it has to be something that can be written to a file
    assert "sams_phone" not in text and "192.0.2.10" not in text and "/lovelace/bbq" not in text
    assert report["options"]["probes"] == ["sensor.probe_a"]
    assert report["probes"] == {"sensor.probe_a": True}
    cook = report["slots"][0]["cook"]
    assert cook["status"] == "cooking" and len(cook["samples"]) <= 60
    assert report["slots"][0]["started_by"] is None or report["slots"][0]["started_by"] == "**REDACTED**"


# ----- cook records and recipes --------------------------------------------


async def test_two_cooks_of_one_name_keep_their_own_records(hass: HomeAssistant) -> None:
    """Same name, started in the same minute: they once shared a file, and a delete took both."""
    entry = await setup(hass)
    manager = entry.runtime_data
    set_probes(hass, a="20", b="21")
    clock = {"now": 1_000_000.0}
    with patch("custom_components.cook_manager.manager.time.time", side_effect=lambda: clock["now"]):
        for slot, probe in ((1, "sensor.probe_a"), (2, "sensor.probe_b")):
            await hass.services.async_call(
                DOMAIN, "start_cook", {"slot": slot, "name": "Ribs", "probe": probe, "target": 90}, blocking=True
            )
            clock["now"] += 5
        for _ in range(30):
            clock["now"] += 15
            await manager._async_tick()
        for slot in (1, 2):
            await hass.services.async_call(DOMAIN, "stop_cook", {"slot": slot}, blocking=True)
        await hass.async_block_till_done()

    folder = Path(hass.config.path("cook_manager/cooks"))
    files = [item["file"] for item in manager.history.items]
    try:
        assert len(files) == 2 and len(set(files)) == 2
        assert await manager.async_delete_record(manager.history.items[0]["started_at"])
        assert not (folder / files[0]).exists()
        assert (folder / files[1]).exists()
    finally:
        for name in files:
            (folder / name).unlink(missing_ok=True)


async def test_only_an_administrator_deletes_a_cook(
    hass: HomeAssistant, hass_ws_client, hass_read_only_access_token
) -> None:
    await setup(hass)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id({"type": "cook_manager/history"})
    assert (await client.receive_json())["success"]  # anyone may look
    await client.send_json_auto_id({"type": "cook_manager/delete_record", "started_at": 1.0})
    assert (await client.receive_json())["error"]["code"] == "unauthorized"


def test_a_recipe_file_is_plain_yaml(tmp_path) -> None:
    """A recipe copied from someone else must not read this system's files or environment."""
    builtin = tmp_path / "builtin.yaml"
    builtin.write_text("- id: plain\n  name: Plain\n  target: 60\n", encoding="utf-8")
    user = tmp_path / "recipes"
    user.mkdir()
    (tmp_path / "secrets.yaml").write_text("wifi: hunter2\n", encoding="utf-8")
    (user / "env.yaml").write_text("id: env\nname: !env_var PATH\ntarget: 60\n", encoding="utf-8")
    (user / "include.yaml").write_text("id: inc\nname: !include ../secrets.yaml\ntarget: 60\n", encoding="utf-8")
    (user / "secret.yaml").write_text("id: sec\nname: !secret wifi\ntarget: 60\n", encoding="utf-8")
    (user / "empty.yaml").write_text("", encoding="utf-8")
    (user / "mine.yaml").write_text("id: mine\nname: Mine\ntarget: 65\n", encoding="utf-8")

    recipes, problems = load_recipe_files(builtin, user)
    assert sorted(recipes) == ["mine", "plain"]
    assert sorted(problem.split(":")[0] for problem in problems) == ["env.yaml", "include.yaml", "secret.yaml"]


def test_a_recipe_number_must_be_finite() -> None:
    for value in (float("nan"), float("inf")):
        with pytest.raises(RecipeError):
            parse_recipe({"id": "x", "target": value})

"""Cook engine tests."""

import json
import math
from pathlib import Path

import pytest
import yaml

from custom_components.cook_manager.engine import (
    Cook,
    CookStatus,
    RecipeError,
    build_stages,
    cook as cook_mod,
    estimate_remaining,
    parse_recipe,
)

BUILTIN = Path(__file__).parent.parent / "custom_components" / "cook_manager" / "recipes" / "builtin.yaml"


def load_builtin():
    raw = yaml.safe_load(BUILTIN.read_text(encoding="utf-8"))
    return {recipe.id: recipe for recipe in (parse_recipe(item) for item in raw)}


def run(cook, start, seconds, meat_fn, grill_fn=lambda t: None, step=15, until=None):
    """Feed readings every `step` seconds; return (events, end time)."""
    events = []
    t = start
    while t <= start + seconds and cook.active and cook.status != until:
        events.extend(cook.update(t, meat_fn(t - start), grill_fn(t - start)))
        t += step
    return events, t


def types(events):
    return [event.type for event in events]


def test_builtin_recipes_are_valid():
    recipes = load_builtin()
    assert len(recipes) >= 15
    for recipe in recipes.values():
        assert recipe.default_target() is not None
        if recipe.safe_min is not None and not recipe.doneness:
            assert recipe.default_target() >= recipe.safe_min, recipe.id
        assert build_stages(recipe)


def test_recipe_errors():
    with pytest.raises(RecipeError):
        parse_recipe({"id": "x"})
    with pytest.raises(RecipeError):
        parse_recipe({"id": "x", "target": 60, "stages": [{"until": {"bogus": 1}}]})
    with pytest.raises(RecipeError):
        parse_recipe({"id": "x", "target": 60, "stages": [{"until": {"minutes": 0}}]})
    with pytest.raises(RecipeError):
        parse_recipe({"id": "x", "target": 60, "stages": [{"until": {"meat_temp": "target + 5"}}]})


def test_a_stage_can_end_so_many_degrees_short_of_the_target():
    recipes = load_builtin()
    roast = recipes["beef_roast_reverse_sear"]
    assert [stage.id for stage in roast.stages] == ["slow", "heat_up", "sear", "rest"]
    assert roast.stages[0].until_value == "target-10"
    assert recipes["beef_steak_reverse_sear"].stages[0].until_value == "target-11"
    for doneness, slow in (("medium_rare", 47.0), ("rare", 42.0), ("medium", 53.0)):
        cook = Cook(
            name="Fillet", stages=build_stages(roast), target=roast.target_for(doneness), carryover=roast.carryover
        )
        assert cook.stage_threshold(cook.stages[0]) == slow
        assert cook.stage_threshold(cook.stages[2]) == roast.target_for(doneness) - 3
    recipe = parse_recipe(
        {"id": "x", "target": 60, "carryover": 4, "stages": [{"id": "a", "until": {"meat_temp": "Pull - 2.5"}}]}
    )
    cook = Cook(name="X", stages=build_stages(recipe), target=60, carryover=4)
    assert cook.stage_threshold(cook.stages[0]) == 53.5
    # Short of the target is a stage on the way: it does not wait for the meat to come off.
    cook.start(0)
    events, _ = run(cook, 0, 60, lambda s: 54.0)
    assert cook.status == CookStatus.DONE and not cook.awaiting_pull
    assert Cook.from_dict(json.loads(json.dumps(cook.as_dict()))).stages[0].until_value == "pull-2.5"


def test_reverse_sear_with_a_wireless_probe_follows_the_meat_off_and_back_on():
    recipe = load_builtin()["beef_roast_reverse_sear"]
    cook = _two_probe_cook(stages=build_stages(recipe), target=57, carryover=recipe.carryover, grill_target=120)
    # Slow to 47 in a pit at 120, the probe's own ambient a little under it.
    events, t = run3(cook, 0, 2400, lambda s: 20.0 + s / 80, lambda s: 120.0, lambda s: 112.0, until=None)
    slow_done = next(
        event for event in events if event.type == cook_mod.EVENT_STAGE and event.data["stage"] == "heat_up"
    )
    assert (
        slow_done.message.endswith("Take it off and rest it while the grill heats up for the sear") and slow_done.notify
    )
    assert cook.stage.id == "heat_up" and cook.grill_target == 250
    # Off to the bench while the pit climbs: the cook sees it leave and waits.
    events, t = run3(cook, t, 600, lambda s: 50.0, lambda s: min(120.0 + s / 4, 215.0), lambda s: max(30.0, 112.0 - s))
    assert cook.off_heat and cook.stage.id == "heat_up"
    # Back on at 215, short of the 230 the stage waits for: on the grill is hot enough.
    events, t = run3(cook, t, 120, lambda s: 50.0 + s / 30, lambda s: 215.0, lambda s: min(190.0, 30.0 + s * 4))
    stage = next(event for event in events if event.type == cook_mod.EVENT_STAGE)
    assert cook.stage.id == "sear" and not cook.off_heat
    assert stage.data["stage"] == "sear" and not stage.notify  # nobody needs telling they put it on
    # Seared to 54, then off: the rest, ten minutes.
    events, t = run3(cook, t, 300, lambda s: min(52.0 + s / 20, 55.0), lambda s: 240.0, lambda s: 200.0)
    assert cook.awaiting_pull and cook_mod.EVENT_TARGET in types(events)
    events, t = run3(
        cook, t, 300, lambda s: 56.0, lambda s: 240.0, lambda s: max(30.0, 200.0 - s * 2), until=CookStatus.RESTING
    )
    assert cook.status == CookStatus.RESTING
    assert 400 <= cook.remaining_seconds(t) <= 600


def test_estimate_newton_is_close():
    grill, k, start_temp, target = 120.0, 1 / 9000, 10.0, 60.0

    def meat(t):
        return grill - (grill - start_temp) * math.exp(-k * t)

    true_total = math.log((grill - start_temp) / (grill - target)) / k
    now = 3600.0
    samples = [(float(t), meat(t), grill) for t in range(0, 3601, 30)]
    estimate = estimate_remaining(samples, target, now)
    assert estimate.method == "newton"
    assert estimate.seconds == pytest.approx(true_total - now, rel=0.05)


def test_estimate_linear_without_grill():
    samples = [(float(t), 20 + t / 60.0, None) for t in range(0, 1201, 30)]
    estimate = estimate_remaining(samples, 60.0, 1200.0)
    assert estimate.method == "linear"
    assert estimate.seconds == pytest.approx(20 * 60, rel=0.02)
    assert estimate.rate_per_hour == pytest.approx(60, rel=0.02)


def test_estimate_follows_a_fast_cook_after_a_slow_start():
    """A steak started with the probe in and the grill still cold, then seared (2 degrees a minute)."""

    def meat(t):
        return 9.0 if t < 600 else 9.0 + (t - 600) / 30.0

    def grill(t):
        return 20.0 if t < 540 else 150.0

    samples = [(float(t), meat(t), grill(t)) for t in range(0, 481, 30)]
    assert estimate_remaining(samples, 60.0, 480.0).method == "grill_cold"

    # Four minutes into the sear the 25 minute window is still mostly the wait before it.
    now = 840.0
    samples = [(float(t), meat(t), grill(t)) for t in range(0, 841, 30)]
    estimate = estimate_remaining(samples, 60.0, now)
    true_left = 600 + (60.0 - 9.0) * 30 - now
    assert estimate.seconds == pytest.approx(true_left, rel=0.3)  # was over two hours

    # Taken off the heat: the grill reading falls below the target and the estimate goes.
    samples += [(float(t), 30.0, 25.0) for t in range(870, 1081, 30)]
    assert estimate_remaining(samples, 60.0, 1080.0).method == "grill_cold"


def test_cook_started_on_the_bench_waits_for_the_meat_to_go_on():
    cook = Cook(name="Steak", stages=build_stages(None), target=60.0, grill_follows_meat=True)
    cook.start(0.0)
    events, t = [], 0.0
    while t < 600:  # on the bench: the probe settles, the air around it drifts
        events += cook.update(t, 12.0 - min(t, 120) / 40.0, 26.0 - t / 100.0)
        t += 30
    assert cook.waiting and cook.on_heat_at is None
    assert cook.estimate.method == "waiting" and cook.remaining_seconds(t) is None
    while t < 900:  # on the grill
        events += cook.update(t, 9.0 + (t - 600) / 30.0, 20.0 + min(t - 570, 240) / 2.0)
        t += 30
    assert [e.type for e in events if e.type == "on_heat"] == ["on_heat"]
    assert cook.on_heat_at == 630.0 and not cook.waiting
    assert cook.start_meat == pytest.approx(10.0)
    assert 15 * 60 < cook.remaining_seconds(t - 30) < 35 * 60  # 21 minutes at this rate

    restored = Cook.from_dict(cook.as_dict())
    assert restored.on_heat_at == 630.0

    # Started with the meat already on, or with a fixed grill probe: no wait.
    hot = Cook(name="Steak", stages=build_stages(None), target=60.0, grill_follows_meat=True)
    hot.start(0.0)
    hot.update(0.0, 20.0, 150.0)
    assert hot.on_heat_at == 0.0
    fixed = Cook(name="Steak", stages=build_stages(None), target=60.0)
    fixed.start(0.0)
    fixed.update(0.0, 20.0, 25.0)
    assert not fixed.waiting


def test_shown_estimate_jumps_to_a_very_different_one():
    cook = Cook(name="Steak", stages=build_stages(None), target=60.0)
    cook.start(0.0)
    t = 0.0
    while t <= 600:  # barely moving: hours to go
        cook.update(t, 10.0 + t / 600.0, None)
        t += 30
    assert cook.remaining_seconds(t) > 5 * 3600
    while t <= 900:  # then two degrees a minute
        cook.update(t, 11.0 + (t - 600) / 30.0, None)
        t += 30
    true_left = (60.0 - cook.meat) * 30
    assert cook.remaining_seconds(t - 30) == pytest.approx(true_left, rel=0.25)


def test_estimate_needs_data_and_detects_stall():
    assert estimate_remaining([(0.0, 20.0, None)], 60.0, 0.0).seconds is None
    flat = [(float(t), 68.0 + t / 36000.0, 120.0) for t in range(0, 1501, 30)]
    estimate = estimate_remaining(flat, 93.0, 1500.0)
    assert estimate.stalled
    assert estimate.seconds is None


def test_simple_cook_runs_to_done():
    recipe = load_builtin()["beef_steak"]
    cook = Cook(
        name="Steak",
        stages=build_stages(recipe),
        target=57,
        carryover=recipe.carryover,
        grill_target=230,
    )
    events = cook.start(0)
    assert cook.status == CookStatus.COOKING
    assert cook.pull_temp == 54
    more, t = run(cook, 0, 900, lambda s: 10 + s / 20.0, lambda s: 230.0)
    events += more
    assert cook_mod.EVENT_APPROACHING in types(events)
    assert types(events).count(cook_mod.EVENT_TARGET) == 1
    # At its temperature it says so and stays put: nothing has shown the steak coming off yet.
    assert cook.status == CookStatus.COOKING and cook.awaiting_pull
    assert "take it off" in cook.status_line(t)
    # The probe is pulled out and the steak taken off: the rest starts, timed from then.
    more, t = run(cook, t, 30, lambda s: 31.0, lambda s: 230.0, until=CookStatus.RESTING)
    off = next(event for event in more if event.type == cook_mod.EVENT_OFF_HEAT)
    assert off.data["finished"] and off.data["probe_out"] and "probe out of the meat" in off.message
    assert cook.status == CookStatus.RESTING and cook.probe_out
    assert cook.remaining_seconds(t) == pytest.approx(300, abs=45)
    # What the probe reads on the bench is not the meat: it is left out of the status and the peak.
    assert "meat" not in cook.status_line(t) and 54 <= cook.max_meat <= 57
    more, _ = run(cook, t, 400, lambda s: 28.0)
    assert types(more)[-1] == cook_mod.EVENT_DONE
    assert cook.status == CookStatus.DONE
    assert cook.progress() == 100.0
    assert Cook.from_dict(json.loads(json.dumps(cook.as_dict()))).probe_out


def test_a_probe_without_an_ambient_sensor_starts_the_rest_when_it_leaves_the_meat():
    def at_temperature(**kwargs):
        cook = Cook(name="Chicken", stages=build_stages(None, rest_minutes=5), target=75, grill_target=190, **kwargs)
        cook.start(0)
        events, t = run(cook, 0, 600, lambda s: min(60.0 + s / 10, 76.0), lambda s: 190.0)
        assert cook.awaiting_pull and types(events).count(cook_mod.EVENT_TARGET) == 1
        return cook, t

    # Left on past its temperature, as the chicken of 19 December was (75 to 84 in nine minutes):
    # it is still cooking, and still asking to come off.
    cook, t = at_temperature()
    events, t = run(cook, t, 540, lambda s: 76.0 + s / 67, lambda s: 150.0)
    assert cook.status == CookStatus.COOKING and cook.awaiting_pull and cook.grill_state == "low"
    assert not {cook_mod.EVENT_OFF_HEAT, cook_mod.EVENT_STAGE, cook_mod.EVENT_TARGET} & set(types(events))
    # Probe out at 84: the rest is timed from the last reading in the meat.
    pulled = t
    events, t = run(cook, t, 60, lambda s: 84.0 - min(s, 45) * 1.2, lambda s: 150.0, until=CookStatus.RESTING)
    assert cook.status == CookStatus.RESTING and cook.probe_out and cook.max_meat == pytest.approx(84, abs=0.5)
    assert abs(cook.stage_started_at - pulled) <= 30
    assert cook.grill_state is None  # off the grill: a pit out of its band is not this cook's worry

    # Pulled out and left hanging over the fire: no meat gains ten degrees in under a minute.
    cook, t = at_temperature()
    events, t = run(cook, t, 60, lambda s: 76.0 if s < 15 else 140.0, lambda s: 190.0, until=CookStatus.RESTING)
    assert cook.status == CookStatus.RESTING and cook.probe_out and cook.max_meat == 76.0

    # Taken off with the probe left in: it rises a little, then cools. Ten under its peak and
    # it is plainly off; the rest counts from the peak.
    cook, t = at_temperature()
    start = t

    def resting(s):
        return 76.0 + s / 60 if s < 240 else 80.0 - (s - 240) / 90

    events, t = run(cook, t, 600, resting, lambda s: 190.0)
    assert cook.status == CookStatus.COOKING and cook.awaiting_pull  # five under: a probe can do that
    events, t = run(cook, t, 900, lambda s: resting(s + 615), lambda s: 190.0, until=CookStatus.RESTING)
    off = next(event for event in events if event.type == cook_mod.EVENT_OFF_HEAT)
    assert cook.status == CookStatus.RESTING and not cook.probe_out and off.data["probe_out"] is False
    assert "off the heat at 80°" in off.message
    assert start + 200 <= cook.stage_started_at <= start + 360
    assert "meat 70°" in cook.status_line(t)

    # Waiting, and its peak, come back after a restart.
    cook, t = at_temperature()
    run(cook, t, 60, lambda s: 78.0, lambda s: 190.0)
    again = Cook.from_dict(json.loads(json.dumps(cook.as_dict())))
    assert again.awaiting_pull and again._peak == 78.0
    events, _ = run(again, t + 75, 900, lambda s: 78.0 - s / 60, lambda s: 190.0, until=CookStatus.RESTING)
    assert again.status == CookStatus.RESTING

    # Raising the target at "take it off" carries on cooking to the new one.
    cook, t = at_temperature()
    cook.set_target(80)
    events, t = run(cook, t, 300, lambda s: 76.0 + s / 60, lambda s: 190.0)
    assert not cook.awaiting_pull or cook.meat >= 80.0
    assert cook_mod.EVENT_TARGET in types(events) and cook.status == CookStatus.COOKING


def test_a_cook_started_before_the_probe_is_in_the_meat_runs_from_when_it_goes_in():
    """The first chicken of 19 December: started with the wired probe lying in 32 degree air."""
    cook = Cook(name="Chicken", stages=build_stages(None, rest_minutes=5), target=75, grill_target=190, turn_at=0.4)
    cook.start(0)

    def meat(s):
        if s < 600:
            return 32.0  # on the bench by the grill
        if s < 660:
            return 32.0 - (s - 600) * 0.3  # into the chicken, straight from the fridge
        return 14.0 + (s - 660) / 27  # and on the grill: 2.2 degrees a minute

    events, t = run(cook, 0, 600, meat, lambda s: 190.0)
    assert cook.start_meat == 32.0
    events, t = run(cook, t, 1800, meat, lambda s: 190.0)
    assert cook.start_meat == pytest.approx(14.0, abs=0.5)
    # Turned at 40 % of the rise from 14, not from 32: about 38 degrees, not 49.
    turn = next(event for event in events if event.type == cook_mod.EVENT_TURN)
    assert 34.0 <= turn.data["temperature"] <= 42.0
    # The estimate is fitted to the meat's rise only.
    assert 0 < cook.remaining_seconds(t) < 20 * 60
    assert 0 < cook.progress() < 100
    again = Cook.from_dict(json.loads(json.dumps(cook.as_dict())))
    assert again._meat_low_at == cook._meat_low_at and again.start_meat == cook.start_meat


def test_time_remaining_appears_during_a_cook():
    cook = Cook(name="Roast", stages=build_stages(None), target=70, grill_target=160)
    cook.start(0)
    _, t = run(cook, 0, 1200, lambda s: 10 + s / 60.0, lambda s: 160.0)
    remaining = cook.remaining_seconds(t)
    assert remaining is not None
    assert 20 * 60 < remaining < 60 * 60


def test_staged_cook_changes_grill_target():
    recipe = load_builtin()["beef_brisket"]
    cook = Cook(name="Brisket", stages=build_stages(recipe), target=93)
    events = cook.start(0)
    assert events[-1].data["grill_temp"] == 120
    assert cook.grill_target == 120
    more, t = run(cook, 0, 600, lambda s: 71.0, lambda s: 120.0)
    stage_events = [event for event in more if event.type == cook_mod.EVENT_STAGE]
    assert stage_events[0].data["grill_temp"] == 135
    assert cook.grill_target == 135
    assert cook.stage.id == "wrapped"
    more, t = run(cook, t, 600, lambda s: 94.0, lambda s: 135.0)
    assert cook_mod.EVENT_TARGET in types(more)
    assert cook.status == CookStatus.COOKING and cook.awaiting_pull
    # Off to rest with the probe left in: nothing shows for a while, so Next stage says so.
    cook.next_stage(t)
    assert cook.status == CookStatus.RESTING and not cook.probe_out


def test_stage_notify_message_is_sent_when_the_stage_ends():
    recipe = parse_recipe(
        {
            "id": "two",
            "target": 60,
            "stages": [
                {"id": "a", "until": {"meat_temp": 40}, "notify": "Turn it over"},
                {"id": "b", "until": {"meat_temp": "pull"}},
            ],
        }
    )
    cook = Cook(name="Two", stages=build_stages(recipe), target=60)
    started = cook.start(0)
    # Nothing to do yet: the start names the stage and is not sent to a phone.
    assert started[-1].message == "Two: A" and not started[-1].notify
    events, _ = run(cook, 0, 60, lambda s: 41.0)
    stage_event = next(event for event in events if event.type == cook_mod.EVENT_STAGE)
    assert stage_event.message == "Two: Turn it over"
    assert stage_event.notify and stage_event.data["stage"] == "b"
    # The last stage's text goes out with the end of the cook.
    recipe = parse_recipe(
        {
            "id": "one",
            "target": 60,
            "stages": [{"id": "rest", "rest": True, "until": {"minutes": 1}, "notify": "Slice and serve"}],
        }
    )
    cook = Cook(name="One", stages=build_stages(recipe), target=60)
    cook.start(0)
    events, _ = run(cook, 0, 120, lambda s: 60.0)
    assert events[-1].type == cook_mod.EVENT_DONE and events[-1].message == "One: Slice and serve"


def test_grill_alerts_and_recovery():
    cook = Cook(name="Roast", stages=build_stages(None), target=90, grill_target=150, grill_tolerance=15)
    cook.start(0)
    events, t = run(cook, 0, 300, lambda s: 20.0, lambda s: 150.0)
    assert cook_mod.EVENT_GRILL_READY in types(events)
    events, t = run(cook, t, 600, lambda s: 21.0, lambda s: 100.0)
    assert types(events).count(cook_mod.EVENT_GRILL_LOW) == 1
    assert cook.grill_state == "low"
    events, t = run(cook, t, 60, lambda s: 22.0, lambda s: 150.0)
    assert cook_mod.EVENT_GRILL_OK in types(events)


def test_probe_lost_and_restored():
    cook = Cook(name="Roast", stages=build_stages(None), target=90)
    cook.start(0)
    run(cook, 0, 60, lambda s: 20.0)
    events, t = run(cook, 75, 300, lambda s: None)
    assert types(events).count(cook_mod.EVENT_PROBE_LOST) == 1
    events, _ = run(cook, t, 30, lambda s: 21.0)
    assert cook_mod.EVENT_PROBE_BACK in types(events)


def test_manual_stage_and_stop():
    recipe = parse_recipe(
        {
            "id": "m",
            "target": 60,
            "stages": [
                {"id": "a", "until": {"manual": True}},
                {"id": "b", "until": {"meat_temp": "pull"}},
            ],
        }
    )
    cook = Cook(name="M", stages=build_stages(recipe), target=60)
    cook.start(0)
    run(cook, 0, 600, lambda s: 99.0)
    assert cook.stage.id == "a"
    cook.next_stage(700)
    assert cook.stage.id == "b"
    assert types(cook.stop(800)) == [cook_mod.EVENT_STOPPED]
    assert cook.status == CookStatus.IDLE


def test_round_trip():
    cook = Cook(name="Roast", stages=build_stages(None, rest_minutes=10), target=70, grill_target=160)
    cook.start(0)
    run(cook, 0, 900, lambda s: 20 + s / 60.0, lambda s: 160.0)
    restored = Cook.from_dict(cook.as_dict())
    assert restored.status == cook.status
    assert restored.samples == cook.samples
    assert restored.stage.id == cook.stage.id
    record = restored.record()
    assert record["format"] == 3
    assert len(record["samples"]) == len(cook.samples)
    assert record["samples"][0][1] == 20


def test_messages_use_display_unit():
    cook = Cook(
        name="Roast",
        stages=build_stages(None),
        target=60,
        display_temp=lambda c: c * 9 / 5 + 32,
        display_delta=lambda c: c * 9 / 5,
    )
    cook.start(0)
    events, _ = run(cook, 0, 60, lambda s: 57.0)
    approaching = next(event for event in events if event.type == cook_mod.EVENT_APPROACHING)
    assert "135°" in approaching.message
    assert "5° to go" in approaching.message


# Ambient of a wireless probe, seconds from 21:49 on the night: steady, then the steak comes off.
def _ambient(s, off_at):
    if s < off_at:
        return 165.0 - s / 30.0
    return max(25.0, (165.0 - off_at / 30.0) - (s - off_at) * 0.3)


def test_rest_waits_for_the_meat_to_come_off():
    stages = build_stages(None, rest_minutes=5)
    cook = Cook(name="Steak", stages=stages, target=54, grill_target=160, grill_follows_meat=True)
    cook.start(0)
    # At temperature straight away: the alert goes out but the cook does not move on.
    events, t = run(cook, 0, 120, lambda s: 56.0, lambda s: _ambient(s, 9999))
    assert types(events).count(cook_mod.EVENT_TARGET) == 1
    assert cook.status == CookStatus.COOKING and cook.awaiting_pull
    # The steak comes off 30 seconds later: the ambient falls and stays down.
    off = t + 30
    events, t = run(cook, t, 300, lambda s: 57.0, lambda s: _ambient(t + s, off), until=CookStatus.RESTING)
    assert cook_mod.EVENT_LID_OPEN in types(events) and cook_mod.EVENT_OFF_HEAT in types(events)
    assert cook.status == CookStatus.RESTING and not cook.awaiting_pull and not cook.lid_open
    assert abs(cook.stage_started_at - off) <= 45  # the rest is timed from the fall, not from when it was sure
    assert t - off <= 150


def test_pulled_a_little_early_goes_to_rest():
    cook = Cook(name="Steak", stages=build_stages(None, rest_minutes=5), target=54, grill_follows_meat=True)
    cook.start(0)
    # 50 to 52 degrees when it comes off: within 5 of the target, so it is finished.
    events, t = run(cook, 0, 900, lambda s: 47.0 + s / 100, lambda s: _ambient(s, 300), until=CookStatus.RESTING)
    assert cook.status == CookStatus.RESTING
    assert cook_mod.EVENT_TARGET not in types(events)
    assert 300 + 150 <= t <= 300 + 240


def _out_fall(seconds):
    """Sharp at first, as the lid opens and the meat comes out, then slow in the open air."""
    return min(seconds * 0.15, 25.0 + seconds * 0.02)


def _wrap_ambient(s, off_at, back_at, hot=110.0, wrapped=95.0):
    """Hot, then falling while the meat is out, then back on reading lower under the wrap."""
    if s < off_at:
        return hot
    if s < back_at:
        return hot - _out_fall(s - off_at)
    low = hot - _out_fall(back_at - off_at)
    return min(wrapped, low + (s - back_at) * 0.03)


def test_taken_off_to_wrap_far_from_the_target_waits_and_carries_on():
    cook = Cook(
        name="Ribs", stages=build_stages(None, rest_minutes=30), target=95, grill_target=120, grill_follows_meat=True
    )
    cook.start(0)
    run(cook, 0, 1200, lambda s: 60.0 + s / 120, lambda s: 110.0)
    # Out at 1500 for eight minutes at about 72 degrees, 23 short of the target.
    meat = lambda s: min(60.0 + s / 120, 72.0) if s < 2100 else 72.0 + (s - 2100) / 200  # noqa: E731
    events, t = run(
        cook, 1200, 720, meat_fn=lambda s: meat(1200 + s), grill_fn=lambda s: _wrap_ambient(1200 + s, 1500, 1980)
    )
    off = next(event for event in events if event.type == cook_mod.EVENT_OFF_HEAT)
    assert off.data["finished"] is False and "waiting for it to go back on" in off.message
    assert cook.status == CookStatus.COOKING and cook.off_heat and cook.grill_state is None
    assert cook.estimate.method == "off_heat"
    again = Cook.from_dict(json.loads(json.dumps(cook.as_dict())))
    assert again.off_heat and again.off_heat_since == cook.off_heat_since
    # Back on: the ambient climbs again, still well under where it was.
    events, t = run(cook, t, 1800, meat_fn=lambda s: meat(t + s), grill_fn=lambda s: _wrap_ambient(t + s, 1500, 1980))
    back = [event for event in events if event.type == cook_mod.EVENT_ON_HEAT]
    assert len(back) == 1 and back[0].data["returned"]
    assert cook.status == CookStatus.COOKING and not cook.off_heat and cook.ambient_covered
    # Under the wrap the ambient reads 95 against a target of 120: no grill-low alert.
    assert cook_mod.EVENT_GRILL_LOW not in types(events) and cook.grill_state == "ok"
    assert cook.estimate.method == "linear" and cook.remaining_seconds(t) is not None
    assert Cook.from_dict(json.loads(json.dumps(cook.as_dict()))).ambient_covered


def test_taken_off_far_from_the_target_and_never_back_is_resting_after_half_an_hour():
    cook = Cook(name="Brisket", stages=build_stages(None, rest_minutes=60), target=93, grill_follows_meat=True)
    cook.start(0)
    events, t = run(cook, 0, 3600, lambda s: 83.0, lambda s: _ambient(s, 300), until=CookStatus.RESTING)
    assert cook.status == CookStatus.RESTING
    assert 300 + 30 * 60 <= t <= 300 + 31 * 60 + 30
    assert abs(cook.stage_started_at - 300) <= 45  # the rest is timed from when it came off
    # Next stage does the same at once.
    cook = Cook(name="Brisket", stages=build_stages(None, rest_minutes=60), target=93, grill_follows_meat=True)
    cook.start(0)
    run(cook, 0, 600, lambda s: 83.0, lambda s: _ambient(s, 300))
    assert cook.off_heat
    cook.next_stage(615)
    assert cook.status == CookStatus.RESTING and abs(cook.stage_started_at - 300) <= 45


def test_wrapping_in_an_earlier_stage_waits_and_marks_the_probe_covered():
    recipe = load_builtin()["beef_brisket"]
    assert [stage.wrapped for stage in recipe.stages] == [False, True, False]
    cook = Cook(name="Brisket", stages=build_stages(recipe), target=93, grill_follows_meat=True)
    cook.start(0)
    events, t = run(cook, 0, 1500, lambda s: 64.0, lambda s: _wrap_ambient(s, 600, 1000))
    assert [e.type for e in events if e.type in (cook_mod.EVENT_OFF_HEAT, cook_mod.EVENT_ON_HEAT)] == [
        cook_mod.EVENT_ON_HEAT,  # on the grill at the start
        cook_mod.EVENT_OFF_HEAT,
        cook_mod.EVENT_ON_HEAT,
    ]
    assert cook.stage.id == "smoke" and cook.ambient_covered
    # A wrapped stage covers the probe without the meat being seen to come off.
    cook = Cook(name="Brisket", stages=build_stages(recipe), target=93, grill_follows_meat=True)
    cook.start(0)
    run(cook, 0, 300, lambda s: 71.0, lambda s: 118.0)
    assert cook.stage.id == "wrapped" and cook.ambient_covered
    # A pit probe that stays in the grill is never covered.
    cook = Cook(name="Brisket", stages=build_stages(recipe), target=93)
    cook.start(0)
    run(cook, 0, 300, lambda s: 71.0, lambda s: 118.0)
    assert cook.stage.id == "wrapped" and not cook.ambient_covered


def test_rest_begun_too_soon_goes_back_to_cooking():
    stages = build_stages(None, rest_minutes=30)
    cook = Cook(name="Ribs", stages=stages, target=95, grill_target=120, grill_follows_meat=True)
    cook.start(0)
    run(cook, 0, 600, lambda s: 71.0, lambda s: 110.0)
    cook.next_stage(615)
    assert cook.status == CookStatus.RESTING
    # Resting on the bench: the ambient is down and stays down, so nothing changes.
    events, t = run(cook, 630, 300, lambda s: 71.0, lambda s: 45.0)
    assert cook.status == CookStatus.RESTING
    # Back in the heat, 24 degrees short: cooking again.
    events, t = run(cook, t, 300, lambda s: 71.0, lambda s: 100.0, until=CookStatus.COOKING)
    assert cook.status == CookStatus.COOKING and cook.stage.id == "cook"
    stage_event = next(event for event in events if event.type == cook_mod.EVENT_STAGE)
    assert stage_event.data["resumed"] and stage_event.notify
    # A rest at temperature stays a rest, however warm it is kept.
    cook = Cook(name="Ribs", stages=stages, target=95, grill_follows_meat=True)
    cook.start(0)
    run(cook, 0, 120, lambda s: 96.0, lambda s: 110.0)
    cook.next_stage(135)
    run(cook, 150, 300, lambda s: 96.0, lambda s: 45.0)
    run(cook, 465, 300, lambda s: 93.0, lambda s: 120.0)
    assert cook.status == CookStatus.RESTING


def test_previous_stage_brings_back_a_rest_or_a_finished_cook():
    cook = Cook(name="Ribs", stages=build_stages(None, rest_minutes=5), target=95)
    assert cook.previous_stage(0) == []  # idle
    cook.start(0)
    assert cook.previous_stage(10) == []  # nothing before the first stage
    run(cook, 0, 60, lambda s: 71.0, lambda s: 110.0)
    cook.next_stage(75)
    assert cook.status == CookStatus.RESTING
    events = cook.previous_stage(90)
    assert cook.status == CookStatus.COOKING and cook.stage.id == "cook"
    assert events[0].type == cook_mod.EVENT_STAGE and events[0].data["resumed"]
    cook.next_stage(100)
    run(cook, 100, 400, lambda s: 71.0, lambda s: 110.0)
    assert cook.status == CookStatus.DONE and cook.finished_at is not None
    cook.previous_stage(600)
    assert cook.status == CookStatus.COOKING and cook.stage.id == "cook" and cook.finished_at is None
    events, _ = run(cook, 615, 60, lambda s: 96.0, lambda s: 110.0)
    assert cook_mod.EVENT_TARGET in types(events) and cook.awaiting_pull
    # A probe that was out comes back to cooking as a probe that is in.
    run(cook, 690, 30, lambda s: 40.0, lambda s: 110.0)
    assert cook.status == CookStatus.RESTING and cook.probe_out
    cook.previous_stage(800)
    assert cook.status == CookStatus.COOKING and not cook.probe_out


def test_probe_taken_out_at_temperature_starts_the_rest():
    cook = Cook(name="Ribs", stages=build_stages(None, rest_minutes=30), target=95, grill_follows_meat=True)
    cook.start(0)
    run(cook, 0, 120, lambda s: 96.0, lambda s: 110.0)
    assert cook.awaiting_pull
    events, t = run(cook, 135, 300, lambda s: None, lambda s: None, until=CookStatus.RESTING)
    assert cook.status == CookStatus.RESTING
    assert cook.stage_started_at <= 135  # timed from the last reading


def test_grill_that_never_reaches_a_new_target_is_reported_low():
    recipe = load_builtin()["beef_brisket"]
    cook = Cook(name="Brisket", stages=build_stages(recipe), target=93)
    cook.start(0)
    run(cook, 0, 600, lambda s: 60.0, lambda s: 120.0)
    # Wrapped: the target goes to 135 and the pit sits at 112, a fixed pit probe.
    events, t = run(cook, 615, 29 * 60, lambda s: 71.0, lambda s: 112.0)
    assert cook.stage.id == "wrapped" and cook.grill_target == 135
    assert cook_mod.EVENT_GRILL_LOW not in types(events) and cook.grill_state is None
    events, t = run(cook, t, 20 * 60, lambda s: 72.0, lambda s: 112.0)
    assert types(events).count(cook_mod.EVENT_GRILL_LOW) == 2  # at half an hour, again 15 minutes on
    assert cook.grill_state == "low"
    # The half hour carries on through a restart of Home Assistant.
    cook = Cook(name="Brisket", stages=build_stages(recipe), target=93)
    cook.start(0)
    run(cook, 0, 600, lambda s: 60.0, lambda s: 120.0)
    run(cook, 615, 10 * 60, lambda s: 71.0, lambda s: 112.0)
    cook = Cook.from_dict(json.loads(json.dumps(cook.as_dict())))
    events, _ = run(cook, 1230, 25 * 60, lambda s: 72.0, lambda s: 112.0)
    assert cook_mod.EVENT_GRILL_LOW in types(events)
    # Still climbing after half an hour: no alert while it gains three degrees in ten minutes.
    cook = Cook(name="Roast", stages=build_stages(None), target=90, grill_target=150)
    cook.start(0)
    events, t = run(cook, 0, 50 * 60, lambda s: 20.0, lambda s: 40.0 + s / 40)
    assert cook_mod.EVENT_GRILL_LOW not in types(events)
    assert cook_mod.EVENT_GRILL_READY not in types(events)


def test_wireless_probe_has_more_room_under_the_grill_target():
    # 102 against a target of 120 with 15 of tolerance: low for a pit probe...
    cook = Cook(name="Brisket", stages=build_stages(None), target=93, grill_target=120)
    cook.start(0)
    run(cook, 0, 300, lambda s: 20.0, lambda s: 120.0)
    events, _ = run(cook, 315, 600, lambda s: 21.0, lambda s: 102.0)
    assert cook_mod.EVENT_GRILL_LOW in types(events)
    # ...and fine for a probe that sits by the meat and reads under the pit.
    cook = Cook(name="Brisket", stages=build_stages(None), target=93, grill_target=120, grill_follows_meat=True)
    cook.start(0)
    events, _ = run(cook, 0, 3600, lambda s: 20.0 + s / 200, lambda s: 102.0)
    assert cook_mod.EVENT_GRILL_READY in types(events)
    assert cook_mod.EVENT_GRILL_LOW not in types(events) and cook.grill_state == "ok"
    events, _ = run(cook, 3615, 600, lambda s: 40.0, lambda s: 92.0)
    assert cook_mod.EVENT_GRILL_LOW in types(events)


def test_fuel_running_out_is_reported_from_the_fall_under_a_wrap():
    recipe = load_builtin()["beef_brisket"]
    cook = Cook(name="Brisket", stages=build_stages(recipe), target=93, grill_follows_meat=True)
    cook.start(0)
    run(cook, 0, 300, lambda s: 71.0, lambda s: 118.0)
    assert cook.stage.id == "wrapped" and cook.grill_target == 135
    # Steady at 115 under the wrap, 20 under the target: nothing to report.
    events, t = run(cook, 315, 3600, lambda s: 72.0 + s / 600, lambda s: 115.0)
    assert not {cook_mod.EVENT_GRILL_LOW, cook_mod.EVENT_GRILL_FALLING} & set(types(events))
    assert cook.grill_state == "ok"
    # Nine degrees an hour down, as the charcoal goes.
    events, t = run(cook, t, 2.5 * 3600, lambda s: 78.0, lambda s: 115.0 - s / 400)
    falling = [event for event in events if event.type == cook_mod.EVENT_GRILL_FALLING]
    assert len(falling) == 2 and "Check the fuel" in falling[0].message
    assert falling[0].data["before"] == 115.0 and falling[0].data["temperature"] <= 105.0
    assert cook.grill_state == "low"
    # More charcoal: it climbs again.
    events, t = run(cook, t, 900, lambda s: 78.0, lambda s: 92.0 + s / 60)
    assert cook_mod.EVENT_GRILL_OK in types(events) and cook.grill_state == "ok"
    # A lid opening is not a slow fall.
    cook = Cook(name="Brisket", stages=build_stages(recipe), target=93, grill_follows_meat=True)
    cook.start(0)
    run(cook, 0, 300, lambda s: 71.0, lambda s: 118.0)
    events, _ = run(cook, 315, 3600, lambda s: 72.0, lambda s: 90.0 if 1800 <= s < 1890 else 118.0)
    assert cook_mod.EVENT_LID_OPEN in types(events) and cook_mod.EVENT_GRILL_FALLING not in types(events)


def test_meat_that_stops_rising_above_the_stall_band_is_stalled():
    flat = [(float(t), 83.0, 100.0) for t in range(0, 1501, 30)]
    estimate = estimate_remaining(flat, 93.0, 1500.0)
    assert estimate.stalled and estimate.seconds is None
    # Flat for ten minutes only is not yet a stall.
    assert not estimate_remaining(flat[:21], 93.0, 600.0).stalled
    cook = Cook(name="Brisket", stages=build_stages(None), target=93, grill_target=120)
    cook.start(0)
    run(cook, 0, 1200, lambda s: 70.0 + s / 90, lambda s: 120.0)
    events, _ = run(cook, 1215, 1800, lambda s: 83.0, lambda s: 120.0)
    assert types(events).count(cook_mod.EVENT_STALLED) == 1 and cook.stalled


def _two_probe_cook(**kwargs):
    """A wireless meat probe whose own ambient sensor sits beside a separate pit probe."""
    options = {"stages": build_stages(None, rest_minutes=5), "target": 73, "grill_target": 150, "has_ambient": True}
    options.update(kwargs)
    cook = Cook(name="Chicken", **options)
    cook.start(0)
    return cook


def run3(cook, start, seconds, meat_fn, grill_fn, ambient_fn, step=15, until=None):
    """As `run`, with the meat probe's own ambient as a third reading."""
    events = []
    t = start
    while t <= start + seconds and cook.active and cook.status != until:
        events.extend(cook.update(t, meat_fn(t - start), grill_fn(t - start), None, ambient_fn(t - start)))
        t += step
    return events, t


def test_pit_probe_with_the_meat_probes_ambient_waits_for_the_meat_to_go_on():
    cook = _two_probe_cook()
    # The pit is hot, the meat is on the bench with the probe in it.
    events, t = run3(cook, 0, 720, lambda s: 6.0 + s / 400, lambda s: 150.0, lambda s: 18.0)
    assert cook.waiting and cook.on_heat_at is None and cook.estimate.method == "waiting"
    assert cook.remaining_seconds(t) is None
    assert cook_mod.EVENT_GRILL_READY in types(events)  # the pit probe is watched from the start
    # On it goes: the ambient climbs past the pit.
    events, t = run3(cook, t, 600, lambda s: 8.0 + s / 35, lambda s: 150.0, lambda s: min(160.0, 18.0 + s))
    on = next(event for event in events if event.type == cook_mod.EVENT_ON_HEAT)
    assert not cook.waiting and abs(cook.on_heat_at - 750) <= 30 and cook.start_meat <= 10.0
    assert on.data["grill"] >= 38.0
    # The estimate is fitted from when it went on, so it is minutes and not hours.
    assert cook.remaining_seconds(t) is not None and cook.remaining_seconds(t) < 45 * 60
    again = Cook.from_dict(json.loads(json.dumps(cook.as_dict())))
    assert again.has_ambient and again.sees_meat and not again.grill_follows_meat
    assert cook.record()["columns"][5] == "ambient" and cook.record()["samples"][-1][5] == 160.0


def test_pit_probe_with_ambient_tells_the_lid_from_the_meat_coming_off():
    def pit(s):  # lid open from 600 to 690
        return 100.0 if 600 <= s < 690 else 150.0

    def near(s):  # the sensor by the meat feels it too, less
        return 125.0 if 600 <= s < 690 else 160.0

    cook = _two_probe_cook()
    events, t = run3(cook, 0, 1200, lambda s: 30.0, pit, near)
    assert types(events).count(cook_mod.EVENT_LID_OPEN) == 1 and types(events).count(cook_mod.EVENT_LID_CLOSED) == 1
    assert cook_mod.EVENT_OFF_HEAT not in types(events) and not cook.off_heat
    # A long look under the lid with the meat still on: both stay down together, still the lid.
    cook = _two_probe_cook()
    events, t = run3(
        cook, 0, 1200, lambda s: 30.0, lambda s: 100.0 if s >= 600 else 150.0, lambda s: 118.0 if s >= 600 else 160.0
    )
    assert cook_mod.EVENT_OFF_HEAT not in types(events) and cook.status == CookStatus.COOKING
    # At temperature: the alert, and the rest only once the ambient by the meat falls away
    # while the pit recovers from the lid.
    cook = _two_probe_cook()
    events, t = run3(cook, 0, 300, lambda s: 20.0 + s / 10, lambda s: 150.0, lambda s: 160.0)
    events, t = run3(cook, t, 120, lambda s: 74.0, lambda s: 150.0, lambda s: 160.0)
    assert cook_mod.EVENT_TARGET in types(events) and cook.awaiting_pull and cook.status == CookStatus.COOKING
    off = t + 30
    events, t = run3(
        cook,
        t,
        300,
        lambda s: 75.0,
        lambda s: 110.0 if 30 <= s < 90 else 150.0,
        lambda s: max(30.0, 160.0 - max(s - 30, 0) * 0.8),
        until=CookStatus.RESTING,
    )
    assert cook.status == CookStatus.RESTING and t - off <= 150
    assert abs(cook.stage_started_at - off) <= 45


def test_pit_probe_keeps_its_own_band_and_a_wrap_shows_on_the_ambient():
    recipe = load_builtin()["beef_brisket"]
    cook = _two_probe_cook(stages=build_stages(recipe), target=93, grill_target=120)
    # Pit at 102 against 120 with 15 of tolerance: low, with no extra room. It is a pit probe.
    events, t = run3(cook, 0, 300, lambda s: 20.0, lambda s: 120.0, lambda s: 125.0)
    events, t = run3(cook, t, 600, lambda s: 21.0, lambda s: 102.0, lambda s: 105.0)
    assert cook_mod.EVENT_GRILL_LOW in types(events) and cook.grill_state == "low"
    assert not cook.wrapped
    # Out to wrap at 64, back in: the cook waits and carries on, and the ambient now reads
    # 25 under the pit. The grill alerts still go by the pit.
    events, t = run3(cook, t, 600, lambda s: 64.0, lambda s: 120.0, lambda s: 125.0)
    events, t = run3(cook, t, 420, lambda s: 64.0, lambda s: 120.0, lambda s: 125.0 - _out_fall(s))
    assert cook.off_heat and cook.grill_state is None
    events, t = run3(cook, t, 900, lambda s: 65.0, lambda s: 120.0, lambda s: min(100.0, 92.0 + s * 0.03))
    assert not cook.off_heat and cook.wrapped and not cook.ambient_covered
    assert cook.grill_state == "ok" and cook.estimate.method != "off_heat"
    events, t = run3(cook, t, 600, lambda s: 66.0, lambda s: 100.0, lambda s: 80.0)
    assert cook_mod.EVENT_GRILL_LOW in types(events)
    # Reading under the pit is not a wrap by itself. The fillets of 19 December hung in a
    # barrel smoker with nothing round them, 15 to 50 under the pit probe from start to finish.
    cook = _two_probe_cook(target=57, grill_target=150)
    events, t = run3(cook, 0, 300, lambda s: 20.0, lambda s: 150.0, lambda s: 125.0)
    events, t = run3(cook, t, 1500, lambda s: 20.0 + s / 50, lambda s: 160.0, lambda s: 115.0)
    assert not cook.wrapped and cook.on_heat_at is not None


def test_turn_reminder_comes_at_forty_percent_of_the_rise():
    recipes = load_builtin()
    assert recipes["chicken_breast"].turn_at == 40 and recipes["beef_steak"].turn_at == 40
    assert recipes["beef_brisket"].turn_at is None
    with pytest.raises(RecipeError):
        parse_recipe({"id": "x", "target": 60, "turn_at": 95})

    def cooked(per_minute, **kwargs):
        cook = _two_probe_cook(turn_at=0.4, **kwargs)
        run3(cook, 0, 300, lambda s: 8.0, lambda s: 150.0, lambda s: 18.0)  # on the bench
        events, _ = run3(
            cook, 315, 7200, lambda s: min(8.0 + s * per_minute / 60, 72.0), lambda s: 150.0, lambda s: 160.0
        )
        turns = [event for event in events if event.type == cook_mod.EVENT_TURN]
        assert len(turns) == 1 and cook.turned and "turn it over" in turns[0].message
        return turns[0].data["temperature"], turns[0].data["fraction"]

    # 8 to 73 degrees at 1.7 a minute, a chicken breast over a medium grill: 40 % is 34 degrees.
    temperature, fraction = cooked(1.7)
    assert 32.0 <= temperature <= 36.0 and 0.37 <= fraction <= 0.43
    # Hot and fast: the centre is further behind, so earlier, but never under 30 %.
    temperature, fraction = cooked(5.0)
    assert 0.30 <= fraction <= 0.36
    # Gentle heat: nearer to half-way, never over 50 %.
    temperature, fraction = cooked(0.5)
    assert 0.44 <= fraction <= 0.50
    # No reminder without the recipe asking, in a rest, or for meat that went on nearly done.
    cook = _two_probe_cook()
    events, _ = run3(cook, 0, 3600, lambda s: 8.0 + s / 35, lambda s: 150.0, lambda s: 160.0)
    assert cook_mod.EVENT_TURN not in types(events)
    cook = _two_probe_cook(turn_at=0.4)
    events, _ = run3(cook, 0, 600, lambda s: 65.0 + s / 60, lambda s: 150.0, lambda s: 160.0)
    assert cook_mod.EVENT_TURN not in types(events)
    # A probe with nothing to see the meat go on with: the rise is counted from Start.
    cook = Cook(name="Steak", stages=build_stages(None, rest_minutes=5), target=54, turn_at=0.4)
    cook.start(0)
    events, _ = run(cook, 0, 900, lambda s: 6.0 + s / 15)
    turn = next(event for event in events if event.type == cook_mod.EVENT_TURN)
    assert 20.0 <= turn.data["temperature"] <= 30.0
    assert Cook.from_dict(json.loads(json.dumps(cook.as_dict()))).turned


RECORDED = Path(__file__).parent / "data" / "cooks_2026_12_05.json"


def _replay(recorded, key, columns, recipe_id):
    """Run one of the recorded cooks through the engine; returns [(seconds, event)] and the cook."""
    setup = recorded[key]
    rows = recorded["rows"]
    recipe = load_builtin()[recipe_id]
    cook = Cook(
        name=key,
        stages=build_stages(recipe),
        target=setup["target"],
        grill_target=setup.get("grill_target"),
        grill_follows_meat=True,
    )
    log = [(setup["start"], event) for event in cook.start(setup["start"])]
    change = setup.get("grill_target_change")
    index = 0
    t = setup["start"]
    while cook.active and t < _clock(21, 46):
        t += 15
        while index + 1 < len(rows) and rows[index + 1][0] <= t:
            index += 1
        if change and t >= change[0]:
            cook.set_grill_target(change[1], t)
            change = None
        log.extend((t, event) for event in cook.update(t, rows[index][columns[0]], rows[index][columns[1]]))
    return log, cook


def _at(log, kind, nth=0):
    return [t for t, event in log if event.type == kind][nth]


def _clock(hours, minutes):
    return (hours * 60 + minutes - (14 * 60 + 55)) * 60  # seconds after 14:55, as in the recording


def test_recorded_ribs_wrapped_part_way_carry_on_to_their_temperature():
    """Short ribs taken off at 71 to wrap at 16:48 and put back; they reached 95 at 18:04."""
    log, cook = _replay(json.loads(RECORDED.read_text(encoding="utf-8")), "ribs", (1, 2), "beef_short_ribs")
    kinds = [event.type for _, event in log]
    off = next(event for _, event in log if event.type == cook_mod.EVENT_OFF_HEAT)
    assert off.data["finished"] is False and off.data["temperature"] == 71.0
    assert _clock(16, 49) <= _at(log, cook_mod.EVENT_OFF_HEAT) <= _clock(16, 52)
    assert _clock(16, 55) <= _at(log, cook_mod.EVENT_ON_HEAT, 1) <= _clock(17, 2)  # back on, wrapped
    # No rest until the meat is at temperature.
    rest = next(t for t, event in log if event.type == cook_mod.EVENT_STAGE and event.data["rest"])
    assert _clock(18, 2) <= _at(log, cook_mod.EVENT_TARGET) <= _clock(18, 5) < rest <= _clock(18, 10)
    assert cook.max_meat == 95.0
    # The probe by the meat read 105 to 121 against a target of 120 to 125: no grill alerts.
    assert not {cook_mod.EVENT_GRILL_LOW, cook_mod.EVENT_GRILL_FALLING} & set(kinds)


def test_recorded_brisket_reports_the_fire_going_out():
    """Brisket wrapped at 18:03; the charcoal ran out from 18:20 and it came off at 83 at 20:42."""
    log, cook = _replay(json.loads(RECORDED.read_text(encoding="utf-8")), "brisket", (3, 4), "beef_brisket")
    kinds = [event.type for _, event in log]
    # Its probe read 101 to 105 against a target of 120 for two hours: not worth seven alerts.
    assert cook_mod.EVENT_GRILL_LOW not in kinds
    # Off for under three minutes to wrap: the cook waits, then carries on.
    assert _clock(18, 2) <= _at(log, cook_mod.EVENT_OFF_HEAT) <= _clock(18, 4)
    assert _at(log, cook_mod.EVENT_ON_HEAT, 1) <= _clock(18, 7)
    wrapped = next(
        (t, event) for t, event in log if event.type == cook_mod.EVENT_STAGE and event.data["stage"] == "wrapped"
    )
    assert wrapped[1].message.endswith("Wrap the brisket") and _clock(18, 36) <= wrapped[0] <= _clock(18, 39)
    # The fall from 120 to 98 over two hours is reported, twice, well before it came off.
    falling = [t for t, event in log if event.type == cook_mod.EVENT_GRILL_FALLING]
    assert len(falling) == 2 and _clock(19, 15) <= falling[0] <= _clock(19, 40) and falling[1] <= _clock(20, 35)
    assert _clock(20, 30) <= _at(log, cook_mod.EVENT_STALLED) <= _clock(20, 40)
    # Taken off ten short and not put back: resting after half an hour, timed from when it came off.
    last_off = [event for _, event in log if event.type == cook_mod.EVENT_OFF_HEAT][-1]
    assert last_off.data["finished"] is False and last_off.data["temperature"] in (81.0, 82.0, 83.0)
    rest = next(t for t, event in log if event.type == cook_mod.EVENT_STAGE and event.data["rest"])
    assert _clock(21, 10) <= rest <= _clock(21, 15)
    assert _clock(21, 40) <= _at(log, cook_mod.EVENT_DONE) <= _clock(21, 44)


def test_lid_open_recovers_and_fixed_pit_probe_never_means_off_heat():
    def grill(s):  # lid open from 300 to 390, back by about 450
        return 110.0 if 300 <= s < 390 else 150.0

    cook = Cook(
        name="Roast", stages=build_stages(None, rest_minutes=5), target=90, grill_target=150, grill_follows_meat=True
    )
    cook.start(0)
    events, t = run(cook, 0, 600, lambda s: 30.0, grill)
    assert types(events).count(cook_mod.EVENT_LID_OPEN) == 1 and types(events).count(cook_mod.EVENT_LID_CLOSED) == 1
    assert cook_mod.EVENT_GRILL_LOW not in types(events)
    assert cook.status == CookStatus.COOKING and not cook.lid_open

    # A pit probe that stays in the grill says nothing about the meat: at temperature the
    # cook waits to be told, by the meat probe leaving the meat or by Next stage...
    cook = Cook(name="Roast", stages=build_stages(None, rest_minutes=5), target=54, grill_target=150)
    cook.start(0)
    events, _ = run(cook, 0, 600, lambda s: 56.0, lambda s: 150.0, until=CookStatus.RESTING)
    assert cook.status == CookStatus.COOKING and cook.awaiting_pull
    # ...and a fall that stays down is only the lid.
    cook = Cook(name="Roast", stages=build_stages(None, rest_minutes=5), target=90, grill_target=150)
    cook.start(0)
    events, _ = run(cook, 0, 1500, lambda s: 30.0, lambda s: _ambient(s, 300))
    assert cook.status == CookStatus.COOKING and cook_mod.EVENT_OFF_HEAT not in types(events)


def test_waiting_for_the_pull_survives_a_round_trip_and_next_stage():
    cook = Cook(name="Steak", stages=build_stages(None, rest_minutes=5), target=54, grill_follows_meat=True)
    cook.start(0)
    run(cook, 0, 60, lambda s: 56.0, lambda s: 160.0)
    again = Cook.from_dict(json.loads(json.dumps(cook.as_dict())))
    assert again.awaiting_pull and again.grill_follows_meat
    again.next_stage(100)
    assert again.status == CookStatus.RESTING and not again.awaiting_pull


CHICKEN = Path(__file__).parent / "data" / "cook_2026_12_06.json"


def test_recorded_chicken_breast_with_a_pit_probe_and_the_meat_probes_ambient():
    """Chicken breast started on the bench at 20:52, on at 21:04:30, turned at 21:21, off at 21:58 at 68."""
    recorded = json.loads(CHICKEN.read_text(encoding="utf-8"))
    rows = recorded["rows"]
    setup = recorded["cook"]
    recipe = load_builtin()["chicken_breast"]

    def clock(hours, minutes):
        return (hours * 60 + minutes - (20 * 60 + 45)) * 60  # seconds after 20:45, as in the recording

    cook = Cook(
        name="chicken",
        stages=build_stages(recipe),
        target=setup["target"],
        grill_target=setup["grill_target"],
        has_ambient=True,
        turn_at=recipe.turn_at / 100,
    )
    t = setup["start"]
    log = [(t, event) for event in cook.start(t)]
    index = 0
    waited = estimates = 0
    while cook.active and t < clock(22, 5):
        t += 15
        while index + 1 < len(rows) and rows[index + 1][0] <= t:
            index += 1
        meat, pit, ambient = rows[index][1:]
        log.extend((t, event) for event in cook.update(t, meat, pit, None, ambient))
        if t < clock(21, 4):
            waited += cook.waiting
            estimates += cook.remaining_seconds(t) is not None
        if t == clock(21, 15):
            # The meat came off at 21:58; with the cold start counted the estimate was 586 minutes.
            assert 35 * 60 <= cook.remaining_seconds(t) <= 55 * 60
    kinds = [event.type for _, event in log]

    # On the bench the pit probe was already at 60 to 90: it waits, and gives no estimate.
    assert waited > 40 and estimates == 0
    assert clock(21, 4) <= _at(log, cook_mod.EVENT_ON_HEAT) <= clock(21, 6)
    # Turned by hand at 21:20 to 21:21, at 34 to 35 degrees.
    turn = next(event for _, event in log if event.type == cook_mod.EVENT_TURN)
    assert clock(21, 19) <= _at(log, cook_mod.EVENT_TURN) <= clock(21, 21) and 33 <= turn.data["temperature"] <= 35
    assert kinds.count(cook_mod.EVENT_TURN) == 1
    # The lid for the turn and again at 21:35: the sensor by the meat stayed near the pit.
    opened = [t for t, event in log if event.type == cook_mod.EVENT_LID_OPEN and t > clock(21, 6)]
    assert (
        len(opened) == 3 and clock(21, 20) <= opened[0] <= clock(21, 22) and clock(21, 34) <= opened[1] <= clock(21, 36)
    )
    assert not cook.off_heat or t > clock(21, 57)
    # Off at 68, five short of its temperature, while the pit climbed to 157: the rest starts.
    off = next(event for _, event in log if event.type == cook_mod.EVENT_OFF_HEAT)
    assert clock(21, 58) <= _at(log, cook_mod.EVENT_OFF_HEAT) <= clock(22, 1) and off.data["finished"] is True
    assert not {cook_mod.EVENT_GRILL_LOW, cook_mod.EVENT_GRILL_FALLING, cook_mod.EVENT_STALLED} & set(kinds)
    assert cook.status in (CookStatus.RESTING, CookStatus.DONE)


THIGHS = Path(__file__).parent / "data" / "cook_2026_12_19.json"


def test_recorded_chicken_thighs_with_a_wired_probe_left_on_past_their_temperature():
    """Reached 75 at 18:24 and stayed on to 84; the probe came out at about 18:33.

    On the night the rest began at 18:24:48 and the cook was "done" at 18:29:48, with the
    chicken still on the grill.
    """
    recorded = json.loads(THIGHS.read_text(encoding="utf-8"))
    setup = recorded["cook"]
    recipe = load_builtin()[setup["recipe"]]

    def clock(hours, minutes, seconds=0):
        return (hours * 60 + minutes - (17 * 60 + 55)) * 60 + seconds  # seconds after 17:55

    def latest(rows, t):
        return [value for at, value in rows if at <= t][-1]

    cook = Cook(
        name="chicken",
        stages=build_stages(recipe),
        target=setup["target"],
        grill_target=setup["grill_target"],
        turn_at=recipe.turn_at / 100,
    )
    t = setup["start"]
    log = [(t, event) for event in cook.start(t)]
    while cook.active and t < clock(18, 44):
        t += 15
        log.extend((t, event) for event in cook.update(t, latest(recorded["meat"], t), latest(recorded["pit"], t)))
        if clock(18, 25) <= t <= clock(18, 33):
            assert cook.status == CookStatus.COOKING and cook.awaiting_pull, t
    kinds = [event.type for _, event in log]

    assert clock(18, 24) <= _at(log, cook_mod.EVENT_TARGET) <= clock(18, 25) and kinds.count(cook_mod.EVENT_TARGET) == 1
    # The probe comes out: 81 to 33 between two reports. The rest starts there, not at 18:24.
    off = next(event for _, event in log if event.type == cook_mod.EVENT_OFF_HEAT)
    # (84 was read for 13 seconds, between two looks at the probe: the peak is 83 or 84.)
    assert off.data["finished"] and off.data["probe_out"] and off.data["temperature"] in (83.0, 84.0)
    rest = next(t for t, event in log if event.type == cook_mod.EVENT_STAGE and event.data["rest"])
    assert clock(18, 34) <= rest <= clock(18, 35)
    assert clock(18, 38, 30) <= _at(log, cook_mod.EVENT_DONE) <= clock(18, 40)
    assert cook.status == CookStatus.DONE and cook.probe_out and cook.max_meat in (83.0, 84.0)
    assert kinds.count(cook_mod.EVENT_TURN) == 1 and cook_mod.EVENT_STALLED not in kinds

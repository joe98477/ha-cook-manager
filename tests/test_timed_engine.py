"""Engine tests: cooks by the clock, grill alerts left to the pit, and the pit watch."""

import yaml

from custom_components.cook_manager.engine import Cook, CookStatus, PitWatch, build_stages, timed_stages
from custom_components.cook_manager.engine import cook as cook_mod

from .test_engine import load_builtin, run, types

T0 = 1_000_000.0


def timed_cook(minutes=12.0, recipe=None, **kwargs) -> Cook:
    return Cook(name="Thighs", stages=timed_stages(minutes, recipe), target=0.0, timed=True, **kwargs)


def test_timed_stages_take_the_rest_from_the_recipe():
    recipes = load_builtin()
    thighs = recipes["chicken_thighs"]
    stages = timed_stages(12, thighs)
    assert [stage.id for stage in stages][0] == "cook"
    assert stages[0].until_value == 12 and not stages[0].rest
    assert len(stages) == 2 and stages[1].rest and stages[1].until_value == thighs.rest_minutes
    # No recipe: the minutes and nothing after.
    assert [stage.id for stage in timed_stages(8)] == ["cook"]
    # Whatever stages the recipe has are left out: the clock is the whole cook.
    for recipe in recipes.values():
        assert len([stage for stage in timed_stages(10, recipe) if not stage.rest]) == 1
        assert len(timed_stages(10, recipe)) <= len(build_stages(recipe)) + 1


def test_a_timed_cook_needs_no_probe_and_ends_by_the_clock():
    cook = timed_cook(12.0, expects_meat=False)
    cook.start(T0)
    assert cook.timed and cook.minutes == 12
    events, _ = run(cook, T0, 11 * 60, lambda t: None)
    assert cook.status == CookStatus.COOKING
    # No probe is missed, nothing stalls, no estimate is made.
    assert not {"probe_lost", "stalled", "target_reached", "done"} & set(types(events))
    assert cook.eta_seconds is None
    assert 0 < cook.remaining_seconds(T0 + 11 * 60) <= 60
    assert 90 < cook.progress() < 100
    assert "left" in cook.status_line(T0 + 11 * 60)

    events, _ = run(cook, T0 + 11 * 60 + 15, 120, lambda t: None)
    assert types(events).count("done") == 1
    done = next(event for event in events if event.type == "done")
    assert done.notify and "time is up" in done.message
    assert cook.status == CookStatus.DONE
    summary = cook.summary()
    assert summary["timed"] is True and summary["minutes"] == 12


def test_a_timed_cook_says_when_it_is_nearly_time():
    cook = timed_cook(12.0, expects_meat=False)
    cook.start(T0)
    events, _ = run(cook, T0, 13 * 60, lambda t: None)
    approaching = [event for event in events if event.type == "approaching"]
    assert len(approaching) == 1  # once, not at every reading
    assert "min to go" in approaching[0].message
    at = next(i for i, event in enumerate(events) if event.type == "approaching")
    assert at < types(events).index("done")


def test_a_short_timed_cook_gives_a_shorter_warning():
    for minutes, lead in ((12.0, 120.0), (6.0, 60.0)):
        cook = timed_cook(minutes, expects_meat=False)
        cook.start(T0)
        sent_at = None
        t = T0
        while cook.active:
            if "approaching" in types(cook.update(t, None, None)) and sent_at is None:
                sent_at = t
            t += 5
        assert sent_at is not None
        assert abs((T0 + minutes * 60 - sent_at) - lead) <= 10, minutes
    # Too short to warn about: straight to the end.
    cook = timed_cook(3.0, expects_meat=False)
    cook.start(T0)
    events, _ = run(cook, T0, 5 * 60, lambda t: None)
    assert "approaching" not in types(events) and "done" in types(events)


def test_a_timed_cook_with_a_rest_alerts_once_when_time_is_up():
    recipes = load_builtin()
    cook = timed_cook(10.0, recipes["chicken_thighs"], expects_meat=False)
    cook.start(T0)
    events, end = run(cook, T0, 10 * 60 + 30, lambda t: None)
    kinds = types(events)
    assert "target_reached" in kinds
    up = next(event for event in events if event.type == "target_reached")
    assert up.notify and "time is up" in up.message
    # The rest begins in the same breath and says nothing of its own.
    rest = [event for event in events if event.type == "stage_started" and event.data.get("rest")]
    assert len(rest) == 1 and not rest[0].notify
    assert cook.status == CookStatus.RESTING
    events, _ = run(cook, end, 6 * 60, lambda t: None)
    assert "done" in types(events) and cook.status == CookStatus.DONE


def test_turn_reminder_half_way_through_a_timed_cook():
    cook = timed_cook(12.0, expects_meat=False, turn_at=0.5)
    cook.start(T0)
    events, _ = run(cook, T0, 5 * 60 + 30, lambda t: None)
    assert "turn" not in types(events)
    events, _ = run(cook, T0 + 5 * 60 + 45, 7 * 60, lambda t: None)
    assert types(events).count("turn") == 1
    turn = next(event for event in events if event.type == "turn")
    assert "turn it over" in turn.message and "6 min left" in turn.message
    # Without the reminder there is none.
    plain = timed_cook(12.0, expects_meat=False)
    plain.start(T0)
    events, _ = run(plain, T0, 13 * 60, lambda t: None)
    assert "turn" not in types(events)


def test_a_timed_cook_shows_the_probe_but_does_not_cook_to_it():
    cook = timed_cook(20.0, expects_meat=True)
    cook.start(T0)
    # The meat sails past any target: the clock still decides.
    events, _ = run(cook, T0, 10 * 60, lambda t: 40 + t / 10)
    assert cook.status == CookStatus.COOKING
    assert "target_reached" not in types(events) and "approaching" not in types(events)
    assert cook.meat is not None and "meat" in cook.status_line(T0 + 10 * 60)


def test_cook_time_can_be_changed_while_cooking():
    cook = timed_cook(10.0, expects_meat=False)
    cook.start(T0)
    run(cook, T0, 9 * 60, lambda t: None)  # the two-minute warning has gone out
    cook.set_minutes(15.0)
    assert cook.minutes == 15
    events, end = run(cook, T0 + 9 * 60 + 15, 3 * 60, lambda t: None)
    assert cook.status == CookStatus.COOKING and "done" not in types(events)
    assert 120 < cook.remaining_seconds(end) < 200
    events, _ = run(cook, end, 4 * 60, lambda t: None)
    # Warned again for the new end, then done.
    assert types(events).count("approaching") == 1 and "done" in types(events)
    # Shortened to less than has passed: it ends at the next reading.
    cook = timed_cook(10.0, expects_meat=False)
    cook.start(T0)
    run(cook, T0, 6 * 60, lambda t: None)
    cook.set_minutes(5.0)
    assert "done" in types(cook.update(T0 + 6 * 60 + 30, None, None))


def test_a_timed_cook_survives_a_restart():
    recipes = load_builtin()
    cook = timed_cook(10.0, recipes["chicken_thighs"], expects_meat=False, turn_at=0.5, quiet_grill=True)
    cook.start(T0)
    run(cook, T0, 8 * 60 + 30, lambda t: None)
    stored = yaml.safe_load(yaml.safe_dump(cook.as_dict()))
    again = Cook.from_dict(stored)
    assert again.timed and again.quiet_grill and again.minutes == 10
    events, _ = run(again, T0 + 8 * 60 + 45, 3 * 60, lambda t: None)
    kinds = types(events)
    # Neither the turn nor the warning is sent a second time.
    assert "turn" not in kinds and "approaching" not in kinds
    assert "target_reached" in kinds


def test_quiet_grill_keeps_the_events_and_drops_the_alerts():
    def cook_for(quiet):
        return Cook(
            name="Brisket",
            stages=build_stages(None),
            target=95.0,
            grill_target=110.0,
            quiet_grill=quiet,
        )

    def grill(t):
        # Up to temperature after a few minutes, then the fire dies.
        if t < 300:
            return 30 + t * 0.3
        if t < 1500:
            return 112.0
        return 70.0

    for quiet in (False, True):
        cook = cook_for(quiet)
        cook.start(T0)
        events, _ = run(cook, T0, 2400, lambda t: 20 + t / 200, grill)
        seen = [event for event in events if event.type in cook_mod.GRILL_EVENTS]
        assert {"grill_ready", "grill_low"} <= set(types(seen))
        if quiet:
            assert not any(event.notify for event in seen)
        else:
            assert any(event.notify for event in seen)
        # The cook itself still reads the grill.
        assert cook.grill == 70.0 and cook.grill_state == "low"


def test_pit_watch_follows_the_pit():
    watch = PitWatch(name="Kamado", target=180.0, tolerance=15.0)
    watch.start(T0)
    assert watch.state == "heating" and watch.target == 180.0
    events = []
    t = T0
    for step in range(0, 80):  # 20 minutes, climbing to 182
        t = T0 + step * 15
        events.extend(watch.update(t, min(20 + step * 3, 182)))
    assert types(events) == ["grill_ready"]
    assert events[0].notify and events[0].message.startswith("Kamado: ")
    assert watch.state == "ready" and watch.temperature == 182
    # Nothing but the pit's own events comes out of it: no cook start, no stage, no probe.
    assert all(event.type in ("grill_ready", "grill_low", "grill_high", "grill_recovered") for event in events)

    # The fire runs hot.
    events = []
    for step in range(1, 30):
        events.extend(watch.update(t + step * 15, 215.0))
    t += 29 * 15
    assert "grill_high" in types(events) and watch.state == "high"

    # A new target is the new band.
    watch.set_target(210.0, t)
    events = []
    for step in range(1, 6):
        events.extend(watch.update(t + step * 15, 214.0))
    t += 5 * 15
    assert watch.target == 210.0 and watch.state == "ready"

    # It goes out.
    events = []
    for step in range(1, 40):
        events.extend(watch.update(t + step * 15, 150.0))
    assert "grill_low" in types(events) and watch.state == "low"
    assert len(watch.samples) > 50 and watch.samples[-1][1] == 150.0


def test_pit_watch_with_no_probe_and_a_restart():
    watch = PitWatch(name="Barrel", target=120.0)
    watch.start(T0)
    for step in range(0, 200):
        assert watch.update(T0 + step * 15, None) == []
    assert watch.state == "heating" and watch.temperature is None

    # A probe is plugged in later; the watch is stored and restored in between.
    stored = yaml.safe_load(yaml.safe_dump(watch.as_dict()))
    again = PitWatch.from_dict(stored)
    assert again.name == "Barrel" and again.target == 120.0 and again.started_at == T0
    events = []
    for step in range(200, 260):
        events.extend(again.update(T0 + step * 15, 121.0))
    assert types(events) == ["grill_ready"] and again.state == "ready"


def test_pit_watch_sees_the_lid():
    watch = PitWatch(name="Kamado", target=180.0)
    watch.start(T0)
    t = T0
    for step in range(0, 120):
        t = T0 + step * 15
        watch.update(t, 180.0)
    events = []
    for step, reading in enumerate((178, 150, 125, 110, 105, 104), start=1):
        events.extend(watch.update(t + step * 15, float(reading)))
    assert "lid_opened" in types(events) and watch.lid_open
    assert "grill_low" not in types(events)

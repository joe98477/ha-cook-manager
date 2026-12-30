"""One cook: stages, alerts and the time-remaining estimate.

The caller feeds readings in with `update(now, meat, grill)` and acts on the
events that come back (notifications, grill setpoint changes). Nothing here
talks to Home Assistant.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from collections.abc import Callable
from typing import Any

from .eta import Estimate, Sample, estimate_remaining
from .recipes import (
    REF_PULL,
    REF_TARGET,
    UNTIL_GRILL,
    UNTIL_MANUAL,
    UNTIL_MEAT,
    UNTIL_MINUTES,
    Stage,
    relative_reference,
)

SAMPLE_SECONDS = 30
MAX_SAMPLES = 1200
REACH_COUNT = 2
PROBE_LOST_SECONDS = 120
RESUME_GRACE_SECONDS = 180  # after a restart the probes get this much longer to report again
GRILL_ALERT_DELAY = 180
GRILL_ALERT_REPEAT = 900
GRILL_READY_QUIET_SECONDS = 60
ETA_SMOOTHING = 0.3
ETA_JUMP = 1.5  # a new estimate this many times off the shown one replaces most of it
ETA_JUMP_SMOOTHING = 0.7
# Lid open / meat off the heat, read from a sharp fall of the grill temperature.
LID_WINDOW_SECONDS = 150  # the fall must happen within this long
LID_DROP_MIN = 12.0  # degrees C
LID_DROP_FRACTION = 0.12  # of the grill temperature before the fall
LID_MIN_GRILL = 50.0  # below this the grill is not hot enough to tell
LID_QUIET_SECONDS = 300  # no grill-low alert for this long after the lid opens
LID_TIMEOUT_SECONDS = 600  # a fall that never recovers becomes the new normal
# Meat on the grill, for a probe whose grill reading travels with the meat: the reading
# climbs this far above the lowest seen since Start, or is this hot outright.
ON_HEAT_RISE = 20.0
ON_HEAT_MIN = 60.0
OFF_HEAT_SECONDS = 150  # no recovery for this long: the meat is off the heat
OFF_HEAT_SECONDS_AT_TARGET = 60  # the same once the meat has reached its target
# Off the heat this close to the pull temperature is the end of the cook. Further away the
# meat is taken to be coming back (wrapped, turned, sauced) and the cook waits for it.
OFF_HEAT_NEAR = 5.0
OFF_HEAT_GIVE_UP_SECONDS = 30 * 60  # not back by now: it is resting after all
# Back on the grill: the reading climbs this far above its lowest and above the meat.
BACK_ON_RISE = 5.0
BACK_ON_ABOVE_MEAT = 5.0
BACK_ON_COUNT = 2
# The same during a rest, which takes more to undo.
RESUME_RISE = 15.0
RESUME_ABOVE_MEAT = 10.0
# A probe's own ambient sensor sits by the meat and reads under the pit: more room below.
FOLLOW_LOW_EXTRA = 10.0
# A grill that has not reached its band after this long, and is not climbing, is low.
GRILL_REACH_SECONDS = 30 * 60
GRILL_CLIMB_SECONDS = 10 * 60
GRILL_CLIMB_MIN = 3.0
# A grill that sinks this far within the window is running out of fuel, whatever it reads.
FALL_WINDOW_SECONDS = 90 * 60
FALL_MIN_SECONDS = 15 * 60
FALL_RECENT_SECONDS = 5 * 60
FALL_DROP = 10.0
FALL_BELOW_TARGET = 5.0
FALL_RECOVER = 3.0
FALL_LEVEL_SECONDS = 20 * 60  # no further fall for this long: it has settled
# A meat probe's own ambient sensor beside a separate pit probe. While that sensor is still
# about as warm as the pit, a fall of it is the lid and not the meat coming off.
NEAR_BELOW_PIT = 20.0
# The probe has left the meat, read from the meat reading itself. Meat does not change by
# degrees within a minute: a reading that does is the probe out in the air, or over the fire.
PULLED_WINDOW_SECONDS = 60
PULLED_FALL = 5.0
PULLED_JUMP = 10.0
# Once at its temperature, a reading this far under its peak is meat that is off and cooling.
# Well clear of what a probe does in meat that is still on: the thighs of 19 December read 84,
# then 80 four minutes later, on the grill throughout.
PEAK_FALL = 10.0
PEAK_NEAR = 1.0
# Turn reminder. The centre lags the surface: heat already in the first side keeps reaching
# the centre for a few minutes after the turn. So the turn comes that many minutes of rise
# before the half-way temperature, the faster the cook the earlier, and never more than this
# far either side of the recipe's fraction.
TURN_LEAD_SECONDS = 4 * 60
TURN_WINDOW = 0.10
TURN_MIN_SPAN = 15.0  # degrees still to rise when the meat went on, or there is no reminder
# A cook by the clock says it is nearly time this long before the end: two minutes for a cook
# of ten minutes or more, one minute for a cook of four or more, nothing for a shorter one.
TIMED_LEAD = ((600.0, 120.0), (240.0, 60.0))

EVENT_STARTED = "started"
EVENT_STAGE = "stage_started"
EVENT_APPROACHING = "approaching"
EVENT_TARGET = "target_reached"
EVENT_DONE = "done"
EVENT_STOPPED = "stopped"
EVENT_GRILL_READY = "grill_ready"
EVENT_GRILL_LOW = "grill_low"
EVENT_GRILL_HIGH = "grill_high"
EVENT_GRILL_FALLING = "grill_falling"
EVENT_GRILL_OK = "grill_recovered"
EVENT_PROBE_LOST = "probe_lost"
EVENT_PROBE_BACK = "probe_restored"
EVENT_STALLED = "stalled"
EVENT_LID_OPEN = "lid_opened"
EVENT_LID_CLOSED = "lid_closed"
EVENT_OFF_HEAT = "off_heat"
EVENT_ON_HEAT = "on_heat"
EVENT_TURN = "turn"
GRILL_EVENTS = (EVENT_GRILL_READY, EVENT_GRILL_LOW, EVENT_GRILL_HIGH, EVENT_GRILL_FALLING, EVENT_GRILL_OK)


class CookStatus(StrEnum):
    IDLE = "idle"
    COOKING = "cooking"
    RESTING = "resting"
    DONE = "done"


@dataclass
class CookEvent:
    type: str
    message: str
    notify: bool = True
    data: dict[str, Any] = field(default_factory=dict)


def _identity(value: float) -> float:
    return value


class _Fall:
    """A sharp fall of one temperature reading: when it began and whether it has come back."""

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.open = False
        self.ref: float | None = None
        self.since: float | None = None
        self.low: float | None = None
        self.recent: list[tuple[float, float]] = []

    def _need(self) -> float:
        return max(LID_DROP_MIN, LID_DROP_FRACTION * (self.ref or 0.0))

    def update(self, now: float, value: float) -> str | None:
        """Returns "opened" when a fall starts, "closed" when it is back, "timeout" when it stays."""
        if not self.open:
            self.recent = [item for item in self.recent if now - item[0] <= LID_WINDOW_SECONDS]
            self.recent.append((now, value))
            ref = max(item[1] for item in self.recent)
            need = max(LID_DROP_MIN, LID_DROP_FRACTION * ref)
            if ref < LID_MIN_GRILL or ref - value < need:
                return None
            steady = [item[0] for item in self.recent if item[1] >= ref - need / 4]
            self.open = True
            self.ref = ref
            self.since = steady[-1] if steady else now
            self.low = value
            return "opened"
        self.low = value if self.low is None else min(self.low, value)
        if value >= (self.ref or value) - self._need() / 2:
            self.clear()
            return "closed"
        return None

    def stays_down(self, now: float, value: float, wait: float) -> bool:
        """Down for `wait` seconds, well down, and not on its way back."""
        if not self.open or self.since is None or self.ref is None or self.low is None:
            return False
        return now - self.since >= wait and self.ref - value >= 1.5 * self._need() and value <= self.low + 3

    def timed_out(self, now: float) -> bool:
        return self.open and self.since is not None and now - self.since >= LID_TIMEOUT_SECONDS


class Cook:
    """State of one cook."""

    def __init__(
        self,
        *,
        name: str,
        stages: list[Stage],
        target: float,
        carryover: float = 0.0,
        grill_target: float | None = None,
        recipe_id: str | None = None,
        recipe_name: str | None = None,
        doneness: str | None = None,
        expects_meat: bool = True,
        grill_follows_meat: bool = False,
        has_ambient: bool = False,
        turn_at: float | None = None,
        timed: bool = False,
        quiet_grill: bool = False,
        weight_kg: float | None = None,
        pre_alert: float = 5.0,
        grill_tolerance: float = 15.0,
        display_temp: Callable[[float], float] = _identity,
        display_delta: Callable[[float], float] = _identity,
    ) -> None:
        # display_temp / display_delta convert Celsius to the unit used in messages.
        self._display_temp = display_temp
        self._display_delta = display_delta
        self.name = name
        self.stages = stages
        self.target = target
        self.carryover = carryover
        self.grill_target = grill_target
        self.recipe_id = recipe_id
        self.recipe_name = recipe_name
        self.doneness = doneness
        self.expects_meat = expects_meat
        # The grill reading comes from the meat probe's own ambient sensor, so it falls and
        # stays down when the meat is taken off. A fixed pit probe only dips while the lid is open.
        self.grill_follows_meat = grill_follows_meat
        # The meat probe has its own ambient sensor and the grill probe is another one (a pit
        # probe). The ambient shows the meat going on and coming off; the pit probe the grill.
        self.has_ambient = has_ambient
        # Fraction of the rise from going on to the pull temperature at which to turn the meat.
        # For a cook by the clock it is the fraction of the time.
        self.turn_at = turn_at
        self.turned = False
        # A cook by the clock: its cooking stage runs for a number of minutes and no meat
        # temperature ends it. A meat probe, if there is one, is only shown.
        self.timed = timed
        # The pit this cook is in sends the grill alerts, once for all its cooks.
        self.quiet_grill = quiet_grill
        self._quiet_stage = False
        self.weight_kg = weight_kg
        self.log: list[dict[str, Any]] = []
        self.pre_alert = pre_alert
        self.grill_tolerance = grill_tolerance

        self.status = CookStatus.IDLE
        self.stage_index = 0
        self.started_at: float | None = None
        self.stage_started_at: float | None = None
        self.finished_at: float | None = None

        self.meat: float | None = None
        self.grill: float | None = None
        self.ambient: float | None = None  # the meat probe's own ambient, beside a pit probe
        self.ambient_samples: list[float | None] = []  # same length as samples
        self._near: float | None = None
        self.start_meat: float | None = None
        self.max_meat: float | None = None
        self.meat_seen_at: float | None = None
        self.samples: list[Sample] = []
        # Grill controller (target, output percent) at each sample; same length as samples.
        self.controller_samples: list[tuple[float | None, float | None]] = []

        self.probe_lost = False
        self.stalled = False
        self.estimate = Estimate(None, None)
        self.eta_seconds: float | None = None
        self.eta_at: float | None = None

        self.on_heat_at: float | None = None  # when the meat went on the grill, once seen
        self._grill_min: float | None = None
        self._lid = _Fall()  # of the grill reading
        self._near_fall = _Fall()  # of the meat probe's ambient, beside a pit probe
        self.awaiting_pull = False  # at temperature, waiting to see the meat come off
        # The meat probe is out of the meat: its reading is no longer the meat's.
        self.probe_out = False
        self._meat_recent: list[tuple[float, float]] = []
        self._peak: float | None = None
        self._peak_at: float | None = None
        # When the meat reading was last at its lowest, for a probe that cannot show the meat
        # going on: started with the probe lying in the air, it fell as it went into the meat.
        self._meat_low_at: float | None = None
        # Off the grill part-way through (being wrapped): since when, and the lowest reading since.
        self.off_heat_since: float | None = None
        self._off_min: float | None = None
        self._back_count = 0
        # The probe's ambient sensor is under the wrap from here on: it no longer reads the pit.
        self.covered_since: float | None = None
        self._rest_min: float | None = None
        self._trend_since = 0.0
        self._falling_from: float | None = None

        self._approaching_sent = False
        self._reach_count = 0
        self._timed_progress = 0.0
        self._grill_ready = False
        self._grill_band_since: float | None = None
        self._grill_out_since: float | None = None
        self._grill_last_alert: float | None = None
        self._grill_alerting: str | None = None
        self._resumed_at: float | None = None  # restored after a restart at this time

    def _t(self, value: float) -> str:
        return f"{self._display_temp(value):.0f}"

    def _d(self, value: float) -> str:
        return f"{self._display_delta(value):.0f}"

    # ----- derived values -------------------------------------------------

    @property
    def pull_temp(self) -> float:
        return self.target - self.carryover

    @property
    def stage(self) -> Stage | None:
        if self.status in (CookStatus.IDLE, CookStatus.DONE):
            return None
        return self.stages[self.stage_index]

    @property
    def active(self) -> bool:
        return self.status in (CookStatus.COOKING, CookStatus.RESTING)

    @property
    def lid_open(self) -> bool:
        return self._lid.open

    @property
    def sees_meat(self) -> bool:
        """A reading travels with the meat, so it shows the meat going on and coming off."""
        return self.grill_follows_meat or self.has_ambient

    @property
    def wrapped(self) -> bool:
        """The meat probe's ambient sensor looks to be under a wrap."""
        return self.sees_meat and self.covered_since is not None

    @property
    def waiting(self) -> bool:
        """Started on the bench: the probe is in the meat and the meat is not on the grill yet."""
        return (
            self.status == CookStatus.COOKING
            and self.sees_meat
            and self._near is not None
            and self.on_heat_at is None
        )

    @property
    def off_heat(self) -> bool:
        """Taken off the grill part-way through; the cook waits for the meat to go back on."""
        return self.status == CookStatus.COOKING and self.off_heat_since is not None

    @property
    def ambient_covered(self) -> bool:
        """The grill reading comes from a probe that is wrapped up with the meat, so it reads low."""
        return self.grill_follows_meat and self.covered_since is not None

    def _grill_low_limit(self) -> float | None:
        if self.grill_target is None:
            return None
        extra = FOLLOW_LOW_EXTRA if self.grill_follows_meat else 0.0
        return self.grill_target - self.grill_tolerance - extra

    @property
    def grill_state(self) -> str | None:
        """ok / low / high once the grill has first reached its band; low while it is sinking."""
        low = self._grill_low_limit()
        if low is None or self.grill is None or self.off_heat or self.status != CookStatus.COOKING:
            return None  # resting or done, the meat is off: the grill is no longer its business
        if self._falling_from is not None:
            return "low"
        if not self._grill_ready:
            return None
        if self.grill < low and not self.ambient_covered:
            return "low"
        if self.grill > self.grill_target + self.grill_tolerance:
            return "high"
        return "ok"

    def stage_threshold(self, stage: Stage) -> float | None:
        if stage.until_kind == UNTIL_MEAT:
            if stage.until_value == REF_PULL:
                return self.pull_temp
            if stage.until_value == REF_TARGET:
                return self.target
            relative = relative_reference(stage.until_value)
            if relative is not None:  # "target-10": so far short of the target or the pull
                return (self.pull_temp if relative[0] == REF_PULL else self.target) - relative[1]
            return float(stage.until_value)  # type: ignore[arg-type]
        if stage.until_kind == UNTIL_GRILL:
            return float(stage.until_value)  # type: ignore[arg-type]
        return None

    def remaining_seconds(self, now: float) -> float | None:
        """Time to the pull temperature while cooking, rest time left while resting."""
        stage = self.stage
        if stage is None:
            return None
        if self.status == CookStatus.RESTING or self._timed_stage(stage):
            if stage.until_kind == UNTIL_MINUTES and self.stage_started_at is not None:
                return max(float(stage.until_value) * 60 - (now - self.stage_started_at), 0.0)
            return None
        if self.timed or self.eta_seconds is None or self.eta_at is None:
            return None
        return max(self.eta_seconds - (now - self.eta_at), 0.0)

    def status_line(
        self, now: float, *, with_time: bool = True, with_grill: bool = True, meat_step: int | None = None
    ) -> str | None:
        """Where the cook stands, in one line: for a notification that is kept up to date.

        Without `with_time` the time left is left out (a phone counting it down shows it).
        Without `with_grill`, and with the meat in steps of `meat_step`, it is a line to compare
        for whether there is news.
        """
        if not self.active:
            return None
        left = self.remaining_seconds(now) if with_time else None
        if left is None:
            time_left = None
        else:
            minutes = max(round(left / 60), 1)
            time_left = f"{minutes} min" if minutes < 90 else f"{minutes // 60} h {minutes % 60:02d} min"
        seen = self.meat is not None and not self.probe_lost and not self.probe_out
        meat = f"{self._t(self.meat)}°" if seen else None
        if seen and meat_step:
            meat = f"{int(float(self._t(self.meat)) // meat_step * meat_step)}°"
        if self.status == CookStatus.RESTING:
            parts = [f"Resting, {time_left} left" if time_left else "Resting"]
            if meat:
                parts.append(f"meat {meat}")
            return " · ".join(parts)
        if self.timed:
            parts = [f"{time_left} left" if time_left else "Cooking"]
            if meat:
                parts.append(f"meat {meat}")
            if self.grill is not None and with_grill:
                parts.append(f"grill {self._t(self.grill)}°")
            return " · ".join(parts)
        if meat is None:
            first = "No reading from the probe"
        else:
            first = f"Meat {meat} of {self._t(self.pull_temp)}°"
            if self.waiting:
                first += ", not on the grill yet"
            elif self.off_heat:
                first += ", off the grill"
            elif self.awaiting_pull:
                first += ", take it off"
            elif self.stalled:
                first += ", stalled"
            elif time_left:
                first += f", about {time_left}"
        parts = [first]
        if with_grill and self.grill is not None and not (self.grill_follows_meat and (self.waiting or self.off_heat)):
            parts.append(f"grill {self._t(self.grill)}°")
        return " · ".join(parts)

    def meat_text(self) -> str | None:
        """The meat temperature as shown, while the probe is in the meat."""
        if self.meat is None or self.probe_lost or self.probe_out:
            return None
        return f"{self._t(self.meat)}°"

    def _timed_stage(self, stage: Stage | None) -> bool:
        """The stage of a cook by the clock that runs for its minutes."""
        return bool(self.timed and stage is not None and stage.until_kind == UNTIL_MINUTES and not stage.rest)

    @property
    def minutes(self) -> float | None:
        """How long a cook by the clock cooks for."""
        for stage in self.stages:
            if self._timed_stage(stage):
                return float(stage.until_value)  # type: ignore[arg-type]
        return None

    def progress(self) -> float | None:
        if self.status == CookStatus.DONE:
            return 100.0
        if self.status == CookStatus.RESTING:
            return 100.0
        if self.timed:
            return self._timed_progress
        if self.meat is None or self.start_meat is None:
            return None
        span = self.pull_temp - self.start_meat
        if span <= 0:
            return 100.0
        return round(min(max((self.meat - self.start_meat) / span * 100.0, 0.0), 100.0), 1)

    # ----- commands -------------------------------------------------------

    def start(self, now: float) -> list[CookEvent]:
        self.status = CookStatus.COOKING
        self.started_at = now
        self.finished_at = None
        self.samples = []
        self.controller_samples = []
        self.ambient_samples = []
        self.turned = False
        self._quiet_stage = False
        self._timed_progress = 0.0
        self.probe_out = False
        self._meat_recent = []
        self._peak = None
        self._peak_at = None
        self._meat_low_at = None
        self.start_meat = None
        self.max_meat = None
        self.meat_seen_at = None
        self.probe_lost = False
        self.stalled = False
        self.estimate = Estimate(None, None)
        self.eta_seconds = None
        self.eta_at = None
        self.on_heat_at = None
        self._grill_min = None
        self.off_heat_since = None
        self._off_min = None
        self._back_count = 0
        self.covered_since = None
        self._rest_min = None
        self._trend_since = now
        self._falling_from = None
        events = [
            CookEvent(
                EVENT_STARTED,
                f"{self.name}: cook started",
                notify=False,
                data={"target": self.target, "pull_temp": self.pull_temp},
            )
        ]
        events.extend(self._enter_stage(0, now))
        return events

    def stop(self, now: float) -> list[CookEvent]:
        if self.status == CookStatus.IDLE:
            return []
        was_active = self.active
        if self.finished_at is None:
            self.finished_at = now
        self.status = CookStatus.IDLE
        return [CookEvent(EVENT_STOPPED, f"{self.name}: cook stopped", notify=False, data={"was_active": was_active})]

    def next_stage(self, now: float) -> list[CookEvent]:
        if not self.active:
            return []
        # Already off the grill: the next stage (the rest) began when it came off.
        since = self.off_heat_since if self.off_heat else None
        return self._advance(now, since=since)

    def previous_stage(self, now: float) -> list[CookEvent]:
        """Go back a stage: out of a rest that began too soon, or a finished cook back to cooking."""
        if self.status == CookStatus.DONE:
            index = len(self.stages) - 1
            if self.stages[index].rest and index > 0:
                index -= 1
        elif self.active and self.stage_index > 0:
            index = self.stage_index - 1
        else:
            return []
        return self._resume(index, now)

    def _resume(self, index: int, now: float) -> list[CookEvent]:
        self.finished_at = None
        self.off_heat_since = None
        self._trend_since = now
        self._falling_from = None
        self.probe_out = False
        self._meat_recent = []
        return self._enter_stage(index, now, resumed=True)

    def set_target(self, target: float) -> None:
        self.target = target
        self._approaching_sent = False
        self._reach_count = 0
        self.awaiting_pull = False

    def set_grill_target(self, grill_target: float | None, now: float) -> None:
        if grill_target == self.grill_target:
            return
        keeping_up = (
            self._falling_from is None
            and self.grill is not None
            and self.grill_target is not None
            and self.grill >= self.grill_target
        )
        self.grill_target = grill_target
        self._reset_grill_band(now)
        # A grill at or over its old target when the target moves was keeping up: what it drifted
        # before (148 down to 136 against 120, raised to 250 for a sear) is not the fuel running
        # out, so a fall is judged from here on. One already under its target, or already falling
        # (a brisket's charcoal giving out as the wrap raises it), goes on being judged as it was.
        if keeping_up:
            self._trend_since = now

    def set_minutes(self, minutes: float) -> None:
        """Change how long a cook by the clock cooks for. The time already cooked counts."""
        for index, stage in enumerate(self.stages):
            if self._timed_stage(stage):
                self.stages[index] = replace(stage, until_value=float(minutes))
                self._approaching_sent = False

    # ----- the tick -------------------------------------------------------

    def update(
        self,
        now: float,
        meat: float | None,
        grill: float | None,
        controller: tuple[float | None, float | None] | None = None,
        ambient: float | None = None,
    ) -> list[CookEvent]:
        """Feed the latest readings; returns what happened.

        `ambient` is the meat probe's own ambient sensor when the grill probe is another one.
        """
        events = self._update(now, meat, grill, controller, ambient)
        if self.quiet_grill:
            for event in events:
                if event.type in GRILL_EVENTS:
                    event.notify = False
        return events

    def _update(
        self,
        now: float,
        meat: float | None,
        grill: float | None,
        controller: tuple[float | None, float | None] | None,
        ambient: float | None,
    ) -> list[CookEvent]:
        self.grill = grill
        self.ambient = ambient if self.has_ambient and not self.grill_follows_meat else None
        # The reading that goes where the meat goes.
        near = grill if self.grill_follows_meat else self.ambient
        self._near = near
        if meat is not None:
            self.meat = meat
        # At its temperature, resting or done: watch for the probe leaving the meat.
        pulled: float | None = None
        if self.expects_meat and (self.awaiting_pull or self.status in (CookStatus.RESTING, CookStatus.DONE)):
            pulled = self._track_pulled(now, meat)
        if not self.active:
            return []

        events: list[CookEvent] = []
        events.extend(self._track_probe(now, meat))
        self._track_probe_in(now, meat)

        sampled = False
        if not self.samples or now - self.samples[-1][0] >= SAMPLE_SECONDS:
            self.samples.append((now, meat, grill))
            self.controller_samples.append(controller or (None, None))
            self.ambient_samples.append(self.ambient)
            self._trim_samples()
            sampled = True

        stage = self.stages[self.stage_index]
        if self.status == CookStatus.COOKING:
            events.extend(self._track_on_heat(now, near))
            if self.off_heat_since is not None:
                back, given_up = self._track_off_heat(now, near, stage)
                events.extend(back)
                if back and stage.until_kind == UNTIL_GRILL:
                    # Waiting for the grill to heat up, and the meat is back on it: the cook has
                    # decided it is hot enough. The stage's own text would only repeat that.
                    self._quiet_stage = True
                    events.extend(self._advance(now))
                    return events
                if given_up:
                    since = self.off_heat_since
                    events.extend(self._advance(now, since=max(since, self.stage_started_at or since)))
                    return events
            else:
                lid_events, since = self._track_falls(now, grill)
                events.extend(lid_events)
                if since is not None:
                    # Off the heat, timed from when the temperature around the meat began to fall.
                    short = None if self.meat is None else self.pull_temp - self.meat
                    finished = self._pull_stage(stage) and (
                        self.awaiting_pull or (short is not None and short <= OFF_HEAT_NEAR)
                    )
                    at = f"{self._t(self.meat)}°" if self.meat is not None else "--°"
                    message = f"{self.name}: off the heat at {at}"
                    if not finished:
                        message += ", waiting for it to go back on"
                    events.append(
                        CookEvent(
                            EVENT_OFF_HEAT,
                            message,
                            notify=False,
                            data={"temperature": self.meat, "finished": finished},
                        )
                    )
                    if finished:
                        events.extend(self._advance(now, since=max(since, self.stage_started_at or since)))
                        return events
                    self._clear_lid()
                    self.off_heat_since = since
                    self._off_min = near
                    self._back_count = 0
                    self._grill_out_since = None
        elif self.status == CookStatus.RESTING:
            resumed = self._track_rest_return(now, near)
            if resumed:
                events.extend(resumed)
                return events

        if self.awaiting_pull and pulled is not None:
            # At temperature and the meat reading has let go: the probe is out, or the meat is
            # off and cooling. Either way the cooking is over, timed from when it began.
            at = self._peak if self._peak is not None else self.meat
            what = "probe out of the meat" if self.probe_out else "off the heat"
            events.append(
                CookEvent(
                    EVENT_OFF_HEAT,
                    f"{self.name}: {what} at {self._t(at)}°" if at is not None else f"{self.name}: {what}",
                    notify=False,
                    data={"temperature": at, "finished": True, "probe_out": self.probe_out},
                )
            )
            events.extend(self._advance(now, since=max(pulled, self.stage_started_at or pulled)))
            return events

        if self.awaiting_pull and self.probe_lost and near is None:
            # At temperature and the probe has gone quiet: it came off with the probe pulled out.
            since = self.meat_seen_at if self.meat_seen_at is not None else now
            events.extend(self._advance(now, since=max(since, self.stage_started_at or since)))
            return events

        if self._stage_complete(stage, now, meat, grill, events):
            events.extend(self._advance(now))
            return events

        if self.status == CookStatus.COOKING:
            if self.off_heat_since is not None or (self.waiting and self.grill_follows_meat):
                self._grill_out_since = None  # the reading is with the meat, and the meat is not on the grill
            elif self.lid_open and now - (self._lid.since or now) < LID_QUIET_SECONDS:
                self._grill_out_since = None  # an open lid is not a grill alert, for a while
            else:
                events.extend(self._check_grill(now, grill))
                if sampled and not self.lid_open:
                    events.extend(self._check_falling(now))
            if sampled:
                events.extend(self._update_estimate(now))
            events.extend(self._check_turn(now, stage))
        return events

    # ----- internals ------------------------------------------------------

    def _track_probe(self, now: float, meat: float | None) -> list[CookEvent]:
        if not self.expects_meat:
            return []
        if meat is not None:
            self.meat_seen_at = now
            if self.start_meat is None:
                self.start_meat = meat
            if not self.probe_out and (self.max_meat is None or meat > self.max_meat):
                self.max_meat = meat
            if self.probe_lost:
                self.probe_lost = False
                return [CookEvent(EVENT_PROBE_BACK, f"{self.name}: probe reading again")]
            return []
        reference = self.meat_seen_at if self.meat_seen_at is not None else self.started_at
        if reference is not None and self._resumed_at is not None:
            # Not read while Home Assistant was away, and the probes are not back at once.
            reference = max(reference, self._resumed_at + RESUME_GRACE_SECONDS)
        if not self.probe_lost and reference is not None and now - reference >= PROBE_LOST_SECONDS:
            self.probe_lost = True
            return [CookEvent(EVENT_PROBE_LOST, f"{self.name}: no reading from the meat probe")]
        return []

    def _track_probe_in(self, now: float, meat: float | None) -> None:
        """A probe that cannot show the meat going on, started before it was in the meat.

        Meat on a grill only gets warmer. A reading under where the cook began is the probe
        going from the air into the meat: progress, the turn and the estimate run from there.
        """
        if self.sees_meat or self.awaiting_pull or self.status != CookStatus.COOKING:
            return
        if meat is None or self.start_meat is None or meat >= self.start_meat:
            return
        self.start_meat = meat
        self._meat_low_at = now

    def _track_pulled(self, now: float, meat: float | None) -> float | None:
        """Has the probe left the meat, or the meat the heat? Returns since when, or None.

        A change of degrees within a minute is the probe pulled out: `probe_out` is set, and
        the reading is not the meat's from then on. A reading that sinks well under its peak
        is meat that is off the heat and cooling with the probe still in it.
        """
        if meat is None:
            return None
        recent = [item for item in self._meat_recent if now - item[0] <= PULLED_WINDOW_SECONDS]
        since: float | None = None
        if recent and not self.probe_out:
            high = max(recent, key=lambda item: (item[1], item[0]))  # the latest of the highest
            low = min(recent, key=lambda item: (item[1], -item[0]))
            if high[1] - meat >= PULLED_FALL:
                since = high[0]
            elif meat - low[1] >= PULLED_JUMP:
                since = low[0]
        recent.append((now, meat))
        self._meat_recent = recent
        if since is not None:
            self.probe_out = True
            return since
        if self.probe_out:
            return None
        if self._peak is None or meat >= self._peak:
            self._peak, self._peak_at = meat, now
        elif meat >= self._peak - PEAK_NEAR:
            self._peak_at = now
        elif self._peak - meat >= PEAK_FALL:
            return self._peak_at
        return None

    def _track_on_heat(self, now: float, grill: float | None) -> list[CookEvent]:
        """See the meat go on the grill, from the grill reading of a probe that goes with it."""
        if self.on_heat_at is not None or not self.sees_meat or grill is None:
            return []
        self._grill_min = grill if self._grill_min is None else min(self._grill_min, grill)
        if grill < ON_HEAT_MIN and grill - self._grill_min < ON_HEAT_RISE:
            return []
        self.on_heat_at = now
        if self.grill_follows_meat:
            self._grill_band_since = now
            self._trend_since = now
        if self.meat is not None:
            self.start_meat = self.meat  # progress runs from here, not from the bench
        return [
            CookEvent(
                EVENT_ON_HEAT,
                f"{self.name}: on the grill, {self._t(grill)}° around it",
                notify=False,
                data={"temperature": self.meat, "grill": grill},
            )
        ]

    def _pull_stage(self, stage: Stage) -> bool:
        """The stage that cooks the meat to its pull or target temperature."""
        return stage.until_kind == UNTIL_MEAT and stage.until_value in (REF_PULL, REF_TARGET)

    def _clear_lid(self) -> None:
        self._lid.clear()
        self._near_fall.clear()

    def _track_off_heat(self, now: float, grill: float | None, stage: Stage) -> tuple[list[CookEvent], bool]:
        """The meat is off the grill part-way through. Returns (events, it is not coming back)."""
        since = self.off_heat_since if self.off_heat_since is not None else now
        if grill is not None:
            self._off_min = grill if self._off_min is None else min(self._off_min, grill)
            back = grill >= self._off_min + BACK_ON_RISE and (
                self.meat is None or grill >= self.meat + BACK_ON_ABOVE_MEAT
            )
            self._back_count = self._back_count + 1 if back else 0
            if self._back_count >= BACK_ON_COUNT:
                self.off_heat_since = None
                self._off_min = None
                self._back_count = 0
                # Off and back on again is nearly always a wrap, and the probe is now inside it.
                self.covered_since = now
                self._trend_since = now
                self._falling_from = None
                self._grill_out_since = None
                self._grill_alerting = None
                return [
                    CookEvent(
                        EVENT_ON_HEAT,
                        f"{self.name}: back on the grill, {self._t(grill)}° around it",
                        notify=False,
                        data={"temperature": self.meat, "grill": grill, "returned": True},
                    )
                ], False
        return [], self._pull_stage(stage) and now - since >= OFF_HEAT_GIVE_UP_SECONDS

    def _track_rest_return(self, now: float, grill: float | None) -> list[CookEvent]:
        """A rest that began too soon: the meat is short of its temperature and back in the heat."""
        if not self.sees_meat or grill is None or self.meat is None or self.stage_index == 0:
            return []
        if not self._pull_stage(self.stages[self.stage_index - 1]):
            return []
        self._rest_min = grill if self._rest_min is None else min(self._rest_min, grill)
        back = (
            self.meat < self.pull_temp - OFF_HEAT_NEAR
            and grill >= self._rest_min + RESUME_RISE
            and grill >= self.meat + RESUME_ABOVE_MEAT
        )
        self._back_count = self._back_count + 1 if back else 0
        if self._back_count < BACK_ON_COUNT:
            return []
        events = [
            CookEvent(
                EVENT_ON_HEAT,
                f"{self.name}: back on the grill at {self._t(self.meat)}°, cooking again",
                notify=False,
                data={"temperature": self.meat, "grill": grill, "returned": True},
            )
        ]
        events.extend(self._resume(self.stage_index - 1, now))
        self.covered_since = now
        return events

    def _track_falls(self, now: float, grill: float | None) -> tuple[list[CookEvent], float | None]:
        """Watch for sharp falls. Returns (lid events, when the meat came off the heat or None).

        A fall of the grill reading that comes back is the lid. A fall that stays down, of a
        reading that travels with the meat, is the meat coming off.
        """
        events: list[CookEvent] = []
        wait = OFF_HEAT_SECONDS_AT_TARGET if self.awaiting_pull else OFF_HEAT_SECONDS
        off_since: float | None = None
        if grill is not None:
            change = self._lid.update(now, grill)
            if change == "opened":
                events.append(
                    CookEvent(
                        EVENT_LID_OPEN,
                        f"{self.name}: grill fell to {self._t(grill)}°, lid open",
                        notify=False,
                        data={"temperature": grill, "before": self._lid.ref},
                    )
                )
            elif self.grill_follows_meat and self._lid.stays_down(now, grill, wait):
                return events, self._lid.since
            if change == "closed" or self._lid.timed_out(now):
                self._lid.clear()
                self._trend_since = now
                events.append(
                    CookEvent(
                        EVENT_LID_CLOSED,
                        f"{self.name}: grill back at {self._t(grill)}°, lid closed",
                        notify=False,
                        data={"temperature": grill},
                    )
                )
        ambient = self.ambient
        if ambient is not None:
            self._near_fall.update(now, ambient)
            # The sensor by the meat still about as warm as the pit: the meat is in there, and
            # the fall is the lid, however long it stays open.
            lid_only = grill is not None and ambient >= grill - NEAR_BELOW_PIT
            if self._near_fall.stays_down(now, ambient, wait) and not lid_only:
                off_since = self._near_fall.since
            elif self._near_fall.timed_out(now):
                self._near_fall.clear()
        return events, off_since

    def _check_turn(self, now: float, stage: Stage) -> list[CookEvent]:
        """Time to turn the meat over, for a recipe that asks for it.

        By temperature: the recipe's fraction of the rise from going on the grill to the pull
        temperature. How fast the meat is rising moves it within a tenth either side: the
        turn is due when the centre is `TURN_LEAD_SECONDS` of rise short of half-way.
        """
        if self.turn_at is None or self.turned:
            return []
        if self._timed_stage(stage):
            total = float(stage.until_value) * 60  # type: ignore[arg-type]
            elapsed = now - (self.stage_started_at if self.stage_started_at is not None else now)
            if elapsed < self.turn_at * total:
                return []
            self.turned = True
            left = max(round((total - elapsed) / 60), 0)
            return [
                CookEvent(
                    EVENT_TURN,
                    f"{self.name}: turn it over, {left} min left",
                    data={"temperature": self.meat, "fraction": round(elapsed / total, 2)},
                )
            ]
        if not self._pull_stage(stage):
            return []
        if self.waiting or self.off_heat_since is not None or self.meat is None or self.start_meat is None:
            return []
        span = self.pull_temp - self.start_meat
        if span < TURN_MIN_SPAN:
            self.turned = True  # went on nearly done: nothing to time a turn by
            return []
        done = (self.meat - self.start_meat) / span
        rate = self.estimate.rate_per_hour
        if rate is not None and rate > 0:
            lead = rate / 3600.0 * TURN_LEAD_SECONDS / span
            due = min(max(0.5 - lead, self.turn_at - TURN_WINDOW), self.turn_at + TURN_WINDOW)
        else:
            due = self.turn_at
        if done < due:
            return []
        self.turned = True
        return [
            CookEvent(
                EVENT_TURN,
                f"{self.name}: turn it over, {self._t(self.meat)}°",
                data={"temperature": self.meat, "fraction": round(done, 2)},
            )
        ]

    def _stage_complete(
        self,
        stage: Stage,
        now: float,
        meat: float | None,
        grill: float | None,
        events: list[CookEvent],
    ) -> bool:
        if stage.until_kind == UNTIL_MANUAL:
            return False
        if stage.until_kind == UNTIL_MINUTES:
            if self.stage_started_at is None:
                return False
            total = float(stage.until_value) * 60  # type: ignore[arg-type]
            elapsed = now - self.stage_started_at
            if not self._timed_stage(stage):
                return elapsed >= total
            self._timed_progress = round(min(max(elapsed / total * 100.0, 0.0), 100.0), 1)
            if elapsed < total:
                lead = next((lead for least, lead in TIMED_LEAD if total >= least), 0.0)
                if lead and not self._approaching_sent and total - elapsed <= lead:
                    self._approaching_sent = True
                    left = max(round((total - elapsed) / 60), 1)
                    events.append(
                        CookEvent(
                            EVENT_APPROACHING,
                            f"{self.name}: {left} min to go",
                            data={"seconds_left": round(total - elapsed), "stage": stage.id},
                        )
                    )
                return False
            if self.stage_index + 1 < len(self.stages):
                # Said once: the rest that follows starts without a second alert.
                self._quiet_stage = True
                events.append(
                    CookEvent(
                        EVENT_TARGET,
                        f"{self.name}: time is up, take it off",
                        data={"minutes": float(stage.until_value)},  # type: ignore[arg-type]
                    )
                )
            return True
        threshold = self.stage_threshold(stage)
        reading = meat if stage.until_kind == UNTIL_MEAT else grill
        if threshold is None or reading is None:
            return False
        if reading >= threshold:
            self._reach_count += 1
        else:
            self._reach_count = 0
            if (
                stage.until_kind == UNTIL_MEAT
                and not self._approaching_sent
                and reading >= threshold - self.pre_alert
            ):
                self._approaching_sent = True
                events.append(
                    CookEvent(
                        EVENT_APPROACHING,
                        f"{self.name}: {self._t(reading)}°, {self._d(threshold - reading)}° to go",
                        data={"temperature": reading, "threshold": threshold, "stage": stage.id},
                    )
                )
        if self._reach_count < REACH_COUNT:
            return False
        if self.awaiting_pull:
            return False
        if self._pull_stage(stage):
            # The next stage waits for the meat to be seen coming off (or for Next stage)
            # instead of assuming it happened the moment it was due. A probe with an ambient
            # sensor shows it there; any probe shows it when it is pulled out of the meat.
            self.awaiting_pull = True
            self._meat_recent = [(now, reading)]
            self._peak, self._peak_at = reading, now
            events.append(
                CookEvent(
                    EVENT_TARGET,
                    f"{self.name}: reached {self._t(reading)}°, take it off",
                    data={"temperature": reading, "threshold": threshold},
                )
            )
        return not self.awaiting_pull

    def _enter_stage(
        self,
        index: int,
        now: float,
        since: float | None = None,
        *,
        leaving: Stage | None = None,
        resumed: bool = False,
    ) -> list[CookEvent]:
        stage = self.stages[index]
        self.stage_index = index
        self.stage_started_at = since if since is not None else now
        self.awaiting_pull = False
        self._peak = self._peak_at = None
        self._clear_lid()
        self._rest_min = None
        self._back_count = 0
        if stage.rest:
            self.off_heat_since = None
            self._falling_from = None
        elif stage.wrapped and self.sees_meat and self.covered_since is None:
            self.covered_since = now
        self._approaching_sent = False
        self._reach_count = 0
        self.status = CookStatus.RESTING if stage.rest else CookStatus.COOKING
        if stage.grill_temp is not None and stage.grill_temp != self.grill_target:
            self.set_grill_target(stage.grill_temp, now)
        elif index == 0:
            self._reset_grill_band(now)
        if stage.rest:
            self.eta_seconds = None
            self.stalled = False
        # What to do next is said as the stage before it ends.
        said = leaving.notify if leaving is not None and leaving.notify else stage.name
        quiet, self._quiet_stage = self._quiet_stage, False
        return [
            CookEvent(
                EVENT_STAGE,
                f"{self.name}: {said}",
                notify=(index > 0 or resumed) and not quiet,
                data={
                    "stage": stage.id,
                    "stage_name": stage.name,
                    "stage_index": index,
                    "grill_temp": stage.grill_temp,
                    "rest": stage.rest,
                    "resumed": resumed,
                },
            )
        ]

    def _advance(self, now: float, since: float | None = None) -> list[CookEvent]:
        if self.stage_index + 1 < len(self.stages):
            return self._enter_stage(self.stage_index + 1, now, since, leaving=self.stages[self.stage_index])
        self.status = CookStatus.DONE
        self.awaiting_pull = False
        self.off_heat_since = None
        self._falling_from = None
        self._clear_lid()
        self.finished_at = now
        self.eta_seconds = None
        self.stalled = False
        # The last stage's own text, if it has one, says what to do now.
        last = self.stages[self.stage_index]
        said = last.notify or ("time is up, take it off" if self._timed_stage(last) else "done")
        return [CookEvent(EVENT_DONE, f"{self.name}: {said}", data={"max_meat": self.max_meat})]

    def _reset_grill_band(self, now: float) -> None:
        self._grill_ready = False
        self._grill_band_since = now
        self._grill_out_since = None
        self._grill_last_alert = None
        self._grill_alerting = None

    def _check_grill(self, now: float, grill: float | None) -> list[CookEvent]:
        if self.grill_target is None or grill is None:
            return []
        low = self._grill_low_limit()
        high = self.grill_target + self.grill_tolerance
        covered = self.ambient_covered  # under the wrap it reads low: only a fall counts
        if not self._grill_ready:
            waited = now - (self._grill_band_since if self._grill_band_since is not None else now)
            if grill < low:
                if covered or waited < GRILL_REACH_SECONDS:
                    return []
                before = self._grill_before(now, GRILL_CLIMB_SECONDS)
                if before is not None and grill - before >= GRILL_CLIMB_MIN:
                    return []  # still on its way up
                # It has had long enough: watch it as low from here.
                self._grill_ready = True
                self._grill_out_since = now - GRILL_ALERT_DELAY
            else:
                self._grill_ready = True
                return [
                    CookEvent(
                        EVENT_GRILL_READY,
                        f"{self.name}: grill at {self._t(grill)}°",
                        notify=waited >= GRILL_READY_QUIET_SECONDS,
                        data={"temperature": grill, "grill_target": self.grill_target},
                    )
                ]
        state = "low" if grill < low and not covered else "high" if grill > high else None
        if state is None:
            self._grill_out_since = None
            if self._grill_alerting is None:
                return []
            self._grill_alerting = None
            self._grill_last_alert = None
            return [
                CookEvent(
                    EVENT_GRILL_OK,
                    f"{self.name}: grill back at {self._t(grill)}°",
                    data={"temperature": grill, "grill_target": self.grill_target},
                )
            ]
        if self._grill_out_since is None:
            self._grill_out_since = now
        if now - self._grill_out_since < GRILL_ALERT_DELAY:
            return []
        if self._grill_last_alert is not None and now - self._grill_last_alert < GRILL_ALERT_REPEAT:
            return []
        self._grill_last_alert = now
        self._grill_alerting = state
        return [
            CookEvent(
                EVENT_GRILL_LOW if state == "low" else EVENT_GRILL_HIGH,
                f"{self.name}: grill {state} at {self._t(grill)}° (target {self._t(self.grill_target)}°)",
                data={"temperature": grill, "grill_target": self.grill_target},
            )
        ]

    def _grill_before(self, now: float, seconds: float) -> float | None:
        """The grill reading about this long ago, from the samples."""
        for sample in reversed(self.samples):
            if sample[0] <= now - seconds:
                return sample[2]
        return None

    def _check_falling(self, now: float) -> list[CookEvent]:
        """A slow, steady fall of the grill temperature: the fuel is running out.

        Judged on the fall alone, not on the level, so it holds for a probe that reads under
        the pit (beside the meat, or wrapped up with it) as well as for a fixed pit probe.
        """
        if self.grill_target is None:
            return []
        recent = [s[2] for s in self.samples if s[2] is not None and now - s[0] <= FALL_RECENT_SECONDS]
        if not recent:
            return []
        current = max(recent)  # the best of the last few minutes: a brief dip is not a fall
        if self._falling_from is not None and current >= self._falling_from + FALL_RECOVER:
            self._falling_from = None
            self._trend_since = now
            return [
                CookEvent(
                    EVENT_GRILL_OK,
                    f"{self.name}: grill climbing again, {self._t(current)}°",
                    data={"temperature": current, "grill_target": self.grill_target},
                )
            ]
        since = max(now - FALL_WINDOW_SECONDS, self._trend_since)
        window = [s for s in self.samples if s[2] is not None and s[0] >= since]
        if not window or now - window[0][0] < FALL_MIN_SECONDS:
            return []
        if self._falling_from is not None and now - self._trend_since >= FALL_LEVEL_SECONDS:
            lately = [s[2] for s in window if now - s[0] <= FALL_LEVEL_SECONDS]
            if max(lately) - current < FALL_RECOVER:
                self._falling_from = None  # it has settled at the lower temperature
        peak_at, _, peak = max(window, key=lambda s: s[2])
        # Inside its band a fall is the grill settling. Under a wrap the level says nothing.
        limit = self.grill_target - (FALL_BELOW_TARGET if self.ambient_covered else self.grill_tolerance)
        if current > limit or peak - current < FALL_DROP:
            return []
        self._falling_from = current
        self._trend_since = now
        minutes = max(round((now - peak_at) / 60), 1)
        return [
            CookEvent(
                EVENT_GRILL_FALLING,
                f"{self.name}: grill falling, {self._t(peak)}° to {self._t(current)}° in {minutes} min. Check the fuel",
                data={"temperature": current, "before": peak, "grill_target": self.grill_target},
            )
        ]

    def _update_estimate(self, now: float) -> list[CookEvent]:
        if not self.expects_meat or self.timed:
            return []
        if self.waiting:
            estimate = Estimate(None, None, method="waiting")
        elif self.off_heat_since is not None:
            estimate = Estimate(None, None, method="off_heat")
        elif self.ambient_covered:
            # The reading under the wrap is not the heat the meat is in: go by the meat alone.
            samples = [(s[0], s[1], None) for s in self.samples if s[0] >= self.covered_since]
            estimate = estimate_remaining(samples, self.pull_temp, now)
        else:
            since = self.on_heat_at if self.on_heat_at is not None else (self._meat_low_at or 0.0)
            samples = [s for s in self.samples if s[0] >= since] if since else self.samples
            estimate = estimate_remaining(samples, self.pull_temp, now)
        self.estimate = estimate
        events: list[CookEvent] = []
        if estimate.stalled and not self.stalled:
            events.append(
                CookEvent(
                    EVENT_STALLED,
                    f"{self.name}: stalled at {self._t(self.meat or 0)}°",
                    data={"temperature": self.meat},
                )
            )
        self.stalled = estimate.stalled
        if estimate.seconds is None:
            self.eta_seconds = None
        elif self.eta_seconds is None or self.eta_at is None:
            self.eta_seconds = estimate.seconds
        else:
            previous = max(self.eta_seconds - (now - self.eta_at), 0.0)
            low, high = sorted((previous, estimate.seconds))
            weight = ETA_JUMP_SMOOTHING if high > ETA_JUMP * low + 60 else ETA_SMOOTHING
            self.eta_seconds = (1 - weight) * previous + weight * estimate.seconds
        self.eta_at = now
        return events

    def _trim_samples(self) -> None:
        if len(self.samples) <= MAX_SAMPLES:
            return
        half = len(self.samples) // 2
        if len(self.ambient_samples) == len(self.samples):
            self.ambient_samples = self.ambient_samples[:half:2] + self.ambient_samples[half:]
        else:
            self.ambient_samples = []
        if len(self.controller_samples) == len(self.samples):
            self.controller_samples = self.controller_samples[:half:2] + self.controller_samples[half:]
        else:
            self.controller_samples = []
        self.samples = self.samples[:half:2] + self.samples[half:]

    # ----- persistence ----------------------------------------------------

    def log_events(self, now: float, events: list[CookEvent]) -> None:
        """Keep what happened and when, for the cook record."""
        for event in events:
            self.log.append({"t": round(now), "type": event.type, "message": event.message})

    def summary(self) -> dict[str, Any]:
        """Details of a finished cook, without the curve."""
        return {
            "name": self.name,
            "recipe_id": self.recipe_id,
            "recipe_name": self.recipe_name,
            "doneness": self.doneness,
            "target": self.target,
            "carryover": self.carryover,
            "grill_target": self.grill_target,
            "started_at": self.started_at,
            "on_heat_at": self.on_heat_at,
            "finished_at": self.finished_at,
            "start_meat": self.start_meat,
            "max_meat": self.max_meat,
            "weight_kg": self.weight_kg,
            "completed": self.status == CookStatus.DONE,
            "timed": self.timed,
            "minutes": self.minutes,
        }

    def record(self) -> dict[str, Any]:
        """The whole cook: details, stages, events and the full curve.

        `samples` rows follow `columns`: unix seconds, meat C, grill C, the grill
        controller's target C and output percent, then the meat probe's own ambient C when
        the grill probe is another one. Any value may be null.
        The rest stage is included, so the rise after pulling (carryover) is on record.
        Format 1 had the first three columns only, format 2 the first five.
        """
        aligned = len(self.controller_samples) == len(self.samples)
        with_ambient = len(self.ambient_samples) == len(self.samples)
        return {
            "format": 3,
            "units": {"temperature": "C", "weight": "kg", "time": "unix seconds"},
            **self.summary(),
            "pull_temp": self.pull_temp,
            "stages": [stage.as_dict() for stage in self.stages],
            "events": list(self.log),
            "sample_seconds": SAMPLE_SECONDS,
            "columns": ["time", "meat", "grill", "controller_target", "controller_output", "ambient"],
            "samples": [
                [
                    round(s[0]),
                    s[1],
                    s[2],
                    *(self.controller_samples[i] if aligned else (None, None)),
                    self.ambient_samples[i] if with_ambient else None,
                ]
                for i, s in enumerate(self.samples)
            ],
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "stages": [stage.as_dict() for stage in self.stages],
            "target": self.target,
            "carryover": self.carryover,
            "grill_target": self.grill_target,
            "recipe_id": self.recipe_id,
            "recipe_name": self.recipe_name,
            "doneness": self.doneness,
            "expects_meat": self.expects_meat,
            "grill_follows_meat": self.grill_follows_meat,
            "has_ambient": self.has_ambient,
            "turn_at": self.turn_at,
            "turned": self.turned,
            "timed": self.timed,
            "quiet_grill": self.quiet_grill,
            "approaching_sent": self._approaching_sent,
            "ambient_samples": list(self.ambient_samples),
            "weight_kg": self.weight_kg,
            "log": list(self.log),
            "pre_alert": self.pre_alert,
            "grill_tolerance": self.grill_tolerance,
            "status": self.status.value,
            "stage_index": self.stage_index,
            "started_at": self.started_at,
            "stage_started_at": self.stage_started_at,
            "finished_at": self.finished_at,
            "meat": self.meat,
            "start_meat": self.start_meat,
            "max_meat": self.max_meat,
            "meat_seen_at": self.meat_seen_at,
            "samples": [list(sample) for sample in self.samples],
            "controller_samples": [list(sample) for sample in self.controller_samples],
            "grill_ready": self._grill_ready,
            "grill_band_since": self._grill_band_since,
            "awaiting_pull": self.awaiting_pull,
            "probe_out": self.probe_out,
            "pull_peak": [self._peak, self._peak_at] if self._peak is not None else None,
            "meat_low_at": self._meat_low_at,
            "on_heat_at": self.on_heat_at,
            "grill_min": self._grill_min,
            "lid": [self._lid.ref, self._lid.since, self._lid.low] if self._lid.open else None,
            "near_fall": [self._near_fall.ref, self._near_fall.since, self._near_fall.low]
            if self._near_fall.open
            else None,
            "off_heat": [self.off_heat_since, self._off_min] if self.off_heat_since is not None else None,
            "covered_since": self.covered_since,
            "trend_since": self._trend_since,
            "falling_from": self._falling_from,
            "probe_lost": self.probe_lost,
            "stalled": self.stalled,
            "reach_count": self._reach_count,
            "grill_out_since": self._grill_out_since,
            "grill_last_alert": self._grill_last_alert,
            "grill_alerting": self._grill_alerting,
        }

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        display_temp: Callable[[float], float] = _identity,
        display_delta: Callable[[float], float] = _identity,
    ) -> Cook:
        cook = cls(
            display_temp=display_temp,
            display_delta=display_delta,
            name=data["name"],
            stages=[Stage.from_dict(item) for item in data["stages"]],
            target=data["target"],
            carryover=data.get("carryover", 0.0),
            grill_target=data.get("grill_target"),
            recipe_id=data.get("recipe_id"),
            recipe_name=data.get("recipe_name"),
            doneness=data.get("doneness"),
            expects_meat=data.get("expects_meat", True),
            grill_follows_meat=data.get("grill_follows_meat", False),
            has_ambient=data.get("has_ambient", False),
            turn_at=data.get("turn_at"),
            timed=bool(data.get("timed", False)),
            quiet_grill=bool(data.get("quiet_grill", False)),
            weight_kg=data.get("weight_kg"),
            pre_alert=data.get("pre_alert", 5.0),
            grill_tolerance=data.get("grill_tolerance", 15.0),
        )
        cook.status = CookStatus(data.get("status", "idle"))
        cook.stage_index = min(data.get("stage_index", 0), max(len(cook.stages) - 1, 0))
        cook.started_at = data.get("started_at")
        cook.stage_started_at = data.get("stage_started_at")
        cook.finished_at = data.get("finished_at")
        cook.meat = data.get("meat")
        cook.start_meat = data.get("start_meat")
        cook.max_meat = data.get("max_meat")
        cook.meat_seen_at = data.get("meat_seen_at")
        cook.samples = [(s[0], s[1], s[2]) for s in data.get("samples", [])]
        stored = [(s[0], s[1]) for s in data.get("controller_samples", [])]
        cook.controller_samples = stored if len(stored) == len(cook.samples) else [(None, None)] * len(cook.samples)
        cook.log = list(data.get("log", []))
        cook._grill_ready = bool(data.get("grill_ready", False))
        # Saved by a version that did not keep this: the stage start is close enough.
        cook._grill_band_since = data.get("grill_band_since", cook.stage_started_at)
        cook.awaiting_pull = bool(data.get("awaiting_pull", False))
        cook.probe_out = bool(data.get("probe_out", False))
        peak = data.get("pull_peak")
        if peak and len(peak) == 2:
            cook._peak, cook._peak_at = peak
        cook._meat_low_at = data.get("meat_low_at")
        # A cook saved by a version that did not watch for this is taken as already on.
        cook.on_heat_at = data["on_heat_at"] if "on_heat_at" in data else cook.started_at
        cook._grill_min = data.get("grill_min")
        for fall, key in ((cook._lid, "lid"), (cook._near_fall, "near_fall")):
            saved = data.get(key)
            if saved and len(saved) == 3:
                fall.open = True
                fall.ref, fall.since, fall.low = saved
        cook.turned = bool(data.get("turned", False))
        cook._approaching_sent = bool(data.get("approaching_sent", False))
        ambient = list(data.get("ambient_samples", []))
        cook.ambient_samples = ambient if len(ambient) == len(cook.samples) else [None] * len(cook.samples)
        off = data.get("off_heat")
        if off and len(off) == 2:
            cook.off_heat_since, cook._off_min = off
        cook.covered_since = data.get("covered_since")
        cook._trend_since = data.get("trend_since") or 0.0
        cook._falling_from = data.get("falling_from")
        # What has been said already, so that it is not said again after a restart.
        cook.probe_lost = bool(data.get("probe_lost", False))
        cook.stalled = bool(data.get("stalled", False))
        cook._reach_count = int(data.get("reach_count") or 0)
        cook._grill_out_since = data.get("grill_out_since")
        cook._grill_last_alert = data.get("grill_last_alert")
        cook._grill_alerting = data.get("grill_alerting")
        return cook

    def resume(self, now: float) -> None:
        """Restored after a restart: the probes get a while to come back before one is missed."""
        self._resumed_at = now

"""One pit: is it up to temperature, in its band, losing its fire, and is the lid open.

A pit is watched from when it is lit, with or without meat in it. The band, the slow fall and
the lid are judged exactly as a cook judges its grill, so the watch is a cook with no meat and
one stage that never ends by itself.

When the last cook on its grill is over the pit stays lit and goes idle: it is still read, and
nothing is sent about it. The meat may go back on, and a fire that is left to die needs no
alerts. An idle pit is spent, to be put out, once it has cooled or been idle for long enough.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .cook import GRILL_EVENTS, EVENT_LID_CLOSED, EVENT_LID_OPEN, Cook, CookEvent, _identity
from .recipes import UNTIL_MANUAL, Stage

PIT_HEATING = "heating"
PIT_READY = "ready"
PIT_LOW = "low"
PIT_HIGH = "high"
PIT_IDLE = "idle"
PIT_EVENTS = (*GRILL_EVENTS, EVENT_LID_OPEN, EVENT_LID_CLOSED)
# An idle pit under this share of its target (and no warmer than this) has gone cold...
PIT_COLD_FRACTION = 0.5
PIT_COLD_MIN = 60.0
# ...and is spent once it has been cold for this long, or idle for this long whatever it reads.
PIT_COLD_SECONDS = 15 * 60
PIT_IDLE_SECONDS = 2 * 3600


class PitWatch:
    """Watches one pit's temperature against its target."""

    def __init__(
        self,
        *,
        name: str,
        target: float,
        tolerance: float = 15.0,
        display_temp: Callable[[float], float] = _identity,
        display_delta: Callable[[float], float] = _identity,
    ) -> None:
        self._cook = Cook(
            name=name,
            stages=[Stage(id="fire", name="Fire", until_kind=UNTIL_MANUAL)],
            target=0.0,
            grill_target=target,
            expects_meat=False,
            grill_tolerance=tolerance,
            display_temp=display_temp,
            display_delta=display_delta,
        )
        self.idle_since: float | None = None
        self._cold_since: float | None = None

    @property
    def name(self) -> str:
        return self._cook.name

    @name.setter
    def name(self, value: str) -> None:
        self._cook.name = value

    @property
    def target(self) -> float | None:
        return self._cook.grill_target

    @property
    def temperature(self) -> float | None:
        return self._cook.grill

    @property
    def started_at(self) -> float | None:
        return self._cook.started_at

    @property
    def lid_open(self) -> bool:
        return self._cook.lid_open

    @property
    def idle(self) -> bool:
        """Lit with its cooks over: read, and nothing said about it."""
        return self.idle_since is not None

    @property
    def falling(self) -> bool:
        """Sinking slowly: the fuel is running out."""
        return self._cook._falling_from is not None and not self.idle

    @property
    def state(self) -> str:
        """heating until the pit first reaches its band, then ready, low or high; idle after its cooks."""
        if self.idle:
            return PIT_IDLE
        state = self._cook.grill_state
        if state is None:
            return PIT_HEATING
        return PIT_READY if state == "ok" else state

    @property
    def samples(self) -> list[tuple[float, float | None]]:
        """(time, pit temperature) since the pit was lit."""
        return [(sample[0], sample[2]) for sample in self._cook.samples]

    def start(self, now: float) -> None:
        self._cook.start(now)

    def set_target(self, target: float, now: float) -> None:
        self._cook.set_grill_target(target, now)

    def rest(self, now: float) -> None:
        """The last cook on the grill is over: go idle."""
        if self.idle_since is None:
            self.idle_since = now
            self._cold_since = None

    def wake(self, now: float) -> None:
        """Meat is cooking in it again: watch it afresh, from heating up to its band."""
        if self.idle_since is None:
            return
        self.idle_since = None
        self._cold_since = None
        self._cook._reset_grill_band(now)
        self._cook._trend_since = now
        self._cook._falling_from = None

    def spent(self, now: float) -> bool:
        """Idle and cold (or with no reading) for a while, or idle for long enough: the fire is over."""
        if self.idle_since is None:
            return False
        if now - self.idle_since >= PIT_IDLE_SECONDS:
            return True
        return self._cold_since is not None and now - self._cold_since >= PIT_COLD_SECONDS

    def _cold_limit(self) -> float | None:
        target = self._cook.grill_target
        if target is None:
            return None
        return min(max(PIT_COLD_MIN, PIT_COLD_FRACTION * target), target - self._cook.grill_tolerance)

    def update(
        self,
        now: float,
        temperature: float | None,
        controller: tuple[float | None, float | None] | None = None,
    ) -> list[CookEvent]:
        """Feed the pit reading; returns the grill and lid events. An idle pit's are not for sending."""
        events = [event for event in self._cook.update(now, None, temperature, controller) if event.type in PIT_EVENTS]
        if self.idle_since is None:
            return events
        # No reading counts as cold: a thermometer switched off after the cook says the fire is
        # over. Quiet probes still read (they hold their last value), so this is a probe gone.
        limit = self._cold_limit()
        if limit is None or (temperature is not None and temperature >= limit):
            self._cold_since = None
        elif self._cold_since is None:
            self._cold_since = now
        for event in events:
            event.notify = False
        return events

    def resume(self, now: float) -> None:
        """Restored after a restart."""
        self._cook.resume(now)

    def as_dict(self) -> dict[str, Any]:
        return {**self._cook.as_dict(), "idle_since": self.idle_since, "cold_since": self._cold_since}

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        display_temp: Callable[[float], float] = _identity,
        display_delta: Callable[[float], float] = _identity,
    ) -> PitWatch:
        watch = cls.__new__(cls)
        watch._cook = Cook.from_dict(data, display_temp=display_temp, display_delta=display_delta)
        watch.idle_since = data.get("idle_since")
        watch._cold_since = data.get("cold_since")
        return watch

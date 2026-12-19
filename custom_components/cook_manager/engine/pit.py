"""One pit: is it up to temperature, in its band, losing its fire, and is the lid open.

A pit is watched from when it is lit, with or without meat in it. The band, the slow fall and
the lid are judged exactly as a cook judges its grill, so the watch is a cook with no meat and
one stage that never ends by itself.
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
PIT_EVENTS = (*GRILL_EVENTS, EVENT_LID_OPEN, EVENT_LID_CLOSED)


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
    def falling(self) -> bool:
        """Sinking slowly: the fuel is running out."""
        return self._cook._falling_from is not None

    @property
    def state(self) -> str:
        """heating until the pit first reaches its band, then ready, low or high."""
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

    def update(
        self,
        now: float,
        temperature: float | None,
        controller: tuple[float | None, float | None] | None = None,
    ) -> list[CookEvent]:
        """Feed the pit reading; returns the grill and lid events."""
        events = self._cook.update(now, None, temperature, controller)
        return [event for event in events if event.type in PIT_EVENTS]

    def as_dict(self) -> dict[str, Any]:
        return self._cook.as_dict()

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
        return watch

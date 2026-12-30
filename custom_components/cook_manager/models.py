"""What the manager holds: the cook slots and the pits."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

from .const import DEFAULT_GRILL_TARGET, DEFAULT_TARGET, NOTIFY_STARTER
from .engine import Cook, PitWatch


@dataclass
class Slot:
    """One cook slot: what the user has chosen, and the cook when one is running."""

    index: int
    name: str = ""
    probe: str | None = None
    grill_probe: str | None = None
    controller: str | None = None
    recipe_id: str | None = None
    doneness_id: str | None = None
    target: float = DEFAULT_TARGET
    grill_target: float = DEFAULT_GRILL_TARGET
    weight_kg: float = 0.0
    pit: str | None = None  # id of the pit the cook is in; its grill probe, target and controller rule
    minutes: float = 0.0  # above zero: a cook by the clock, for this many minutes
    turn: bool | None = None  # turn reminder half-way through a cook by the clock; None = as the recipe has it
    claimed_at: float | None = None  # when someone took the slot for a cook; None = free for the next one
    # Who gets this cook's alerts: any of starter, all, and person entity ids.
    notify: list[str] = field(default_factory=lambda: [NOTIFY_STARTER])
    alerts: list[str] | None = None  # alert switches for this cook; None = the setup default
    started_by: str | None = None  # Home Assistant user id of whoever started the cook
    cook: Cook | None = None
    # The cook's live notification on the phones, kept up to date while the cook runs: event (the
    # last alert, or None), at (its time), sent (the status last sent, to compare), sent_at,
    # finish (the time the phone counts down to, or None).
    notice: dict[str, Any] | None = None
    notice_dismissed: bool = False  # swiped away: not put back until the next alert

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "probe": self.probe,
            "grill_probe": self.grill_probe,
            "controller": self.controller,
            "recipe_id": self.recipe_id,
            "doneness_id": self.doneness_id,
            "target": self.target,
            "grill_target": self.grill_target,
            "weight_kg": self.weight_kg,
            "pit": self.pit,
            "minutes": self.minutes,
            "turn": self.turn,
            "claimed_at": self.claimed_at,
            "notify": self.notify,
            "alerts": self.alerts,
            "started_by": self.started_by,
            "cook": self.cook.as_dict() if self.cook else None,
        }


@dataclass
class Pit:
    """One pit: the probe that reads it, what holds its temperature, and its target.

    The cooks in it share all three. `watch` is there while the pit is lit.
    """

    id: str
    name: str
    order: int = 0
    probe: str | None = None
    controller: str | None = None
    target: float = DEFAULT_GRILL_TARGET
    started_by: str | None = None  # Home Assistant user id of whoever lit it
    watch: PitWatch | None = None

    @property
    def active(self) -> bool:
        return self.watch is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "probe": self.probe,
            "controller": self.controller,
            "target": self.target,
            "started_by": self.started_by,
            "watch": self.watch.as_dict() if self.watch else None,
        }


def stored_number(value: Any, default: float) -> float:
    """A number out of the store. Anything else (a null, where a NaN was written) is the default."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return float(value)

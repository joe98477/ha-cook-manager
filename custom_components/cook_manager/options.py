"""Reading the setup options: the lists a user types in, as the lists the code works with."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.util import slugify


def parse_pits(names: Any) -> dict[str, str]:
    """Pit names from the setup options -> {id: name}, in order, without blanks or repeats."""
    pits: dict[str, str] = {}
    for name in names or []:
        name = str(name).strip()
        pit_id = slugify(name)
        if name and pit_id and pit_id not in pits:
            pits[pit_id] = name
    return pits


def parse_ignored(text: str | None) -> list[float]:
    """'-1, 0' -> [-1.0, 0.0]; anything unparseable is skipped."""
    values: list[float] = []
    for part in (text or "").replace(";", ",").split(","):
        try:
            values.append(float(part.strip()))
        except ValueError:
            continue
    return values


def parse_hosts(text: str | None) -> list[str]:
    """'192.168.1.20, http://grill.local/' -> ['192.168.1.20', 'grill.local']."""
    hosts: list[str] = []
    for part in re.split(r"[,;\s]+", text or ""):
        host = part.strip().removeprefix("http://").strip("/")
        if host and host not in hosts:
            hosts.append(host)
    return hosts

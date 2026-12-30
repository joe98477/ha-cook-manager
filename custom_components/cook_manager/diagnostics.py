"""Diagnostics: the setup options and the state of the cooks, to attach to a bug report.

Downloaded from the integration's page. Addresses, notify services (which carry people's names)
and user ids are taken out; probe entity ids are left in, since they say which thermometer it is.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_IKAMAND, CONF_NOTIFY, CONF_NOTIFY_URL
from .manager import CookManager

TO_REDACT = {CONF_IKAMAND, CONF_NOTIFY, CONF_NOTIFY_URL, "started_by", "notify", "host", "mac", "MAC"}
_KEEP_SAMPLES = 60  # half an hour: enough to see what a cook was doing, without the whole curve
_KEEP_HISTORY = 5


def _trimmed(cook: dict[str, Any] | None) -> dict[str, Any] | None:
    """A cook's saved state with only the end of its curve."""
    if not cook:
        return cook
    trimmed = dict(cook)
    for key in ("samples", "controller_samples", "ambient_samples"):
        rows = trimmed.get(key) or []
        trimmed[key] = rows[-_KEEP_SAMPLES:]
    trimmed["sample_count"] = len(cook.get("samples") or [])
    return trimmed


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry[CookManager]) -> dict[str, Any]:
    manager = entry.runtime_data
    state = manager.snapshot()
    slots = [{**slot, "cook": _trimmed(slot.get("cook"))} for slot in state["slots"]]
    pits = [{**pit, "watch": _trimmed(pit.get("watch"))} for pit in state["pits"]]
    return {
        "options": async_redact_data({**entry.data, **entry.options}, TO_REDACT),
        "slots": async_redact_data(slots, TO_REDACT),
        "pits": async_redact_data(pits, TO_REDACT),
        "ikamands": [
            {"online": device.online, "firmware": device.firmware, **device.as_dict()}
            for device in manager.ikamands.values()
        ],
        "probes": {
            entity_id: manager.reading(entity_id) is not None
            for entity_id in manager.probe_sources
            if ":" not in entity_id
        },
        "recipes": sorted(manager.recipes),
        "history_count": len(manager.history.items),
        "history": manager.history.items[:_KEEP_HISTORY],
    }

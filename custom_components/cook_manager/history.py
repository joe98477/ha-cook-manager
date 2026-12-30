"""The finished cooks: a list of summaries, newest first, and one record file for each.

The list is kept in the integration's store by the manager. The files are plain JSON under the
configuration directory, so they outlive the recorder's purge and can be read by anything.
"""

from __future__ import annotations

from functools import partial
import json
import logging
from pathlib import Path
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import COOK_RECORD_DIR, HISTORY_LIMIT
from .engine import Cook

_LOGGER = logging.getLogger(__name__)

MIN_SECONDS = 300  # a cook shorter than this was a trial: it is not kept


def _write_record(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, separators=(",", ":")), encoding="utf-8")


def _read_record(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


class CookHistory:
    """The list of finished cooks and their record files."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.items: list[dict[str, Any]] = []
        self._folder = Path(hass.config.path(COOK_RECORD_DIR))

    def _filename(self, cook: Cook) -> str:
        """The file for a cook's record.

        A cook brought back from done and finished again goes to the file it had. Any other
        cook gets a file of its own: two of the same name started in the same minute would
        otherwise share one, and deleting either would take the other's curve with it.
        """
        earlier = next((item for item in self.items if item.get("started_at") == cook.started_at), None)
        if earlier is not None and earlier.get("file"):
            return earlier["file"]
        started = dt_util.as_local(dt_util.utc_from_timestamp(cook.started_at or 0.0))
        slug = re.sub(r"[^a-z0-9]+", "_", cook.name.lower()).strip("_") or "cook"
        taken = {item.get("file") for item in self.items}
        stem = f"{started:%Y%m%d-%H%M}_{slug}"
        filename = f"{stem}.json"
        number = 1
        while filename in taken:
            number += 1
            filename = f"{stem}_{number}.json"
        return filename

    async def _async_remove_file(self, name: str) -> None:
        try:
            await self.hass.async_add_executor_job(partial((self._folder / name).unlink, missing_ok=True))
        except OSError as err:
            _LOGGER.warning("Cook record %s could not be removed: %s", name, err)

    async def async_add(self, cook: Cook, record: dict[str, Any], pit_name: str | None) -> bool:
        """Write the finished cook to its own file and put it first in the list.

        False for a cook that is not kept: one that never finished, or was over within minutes.
        """
        if cook.started_at is None or cook.finished_at is None:
            return False
        if cook.finished_at - cook.started_at < MIN_SECONDS:
            return False
        filename: str | None = self._filename(cook)
        try:
            await self.hass.async_add_executor_job(_write_record, self._folder / filename, record)
        except OSError as err:
            _LOGGER.warning("Cook record %s could not be written: %s", filename, err)
            filename = None
        # A cook brought back from done and finished again replaces its earlier entry.
        self.items = [item for item in self.items if item.get("started_at") != cook.started_at]
        self.items.insert(0, {**cook.summary(), "pit": pit_name, "file": filename})
        dropped = [item["file"] for item in self.items[HISTORY_LIMIT:] if item.get("file")]
        del self.items[HISTORY_LIMIT:]
        for name in dropped:  # off the end of the list: its file goes too
            await self._async_remove_file(name)
        return True

    async def async_read(self, filename: str) -> dict[str, Any] | None:
        """The stored record of a cook in the list, or None when its file is gone."""
        if not any(item.get("file") == filename for item in self.items):
            return None  # only files this integration wrote
        try:
            return await self.hass.async_add_executor_job(_read_record, self._folder / filename)
        except (OSError, ValueError) as err:
            _LOGGER.warning("Cook record %s could not be read: %s", filename, err)
            return None

    async def async_delete(self, started_at: float) -> bool:
        """Take a cook out of the list and remove its file. False when it is not there."""
        item = next((item for item in self.items if item.get("started_at") == started_at), None)
        if item is None:
            return False
        self.items.remove(item)
        if item.get("file"):
            await self._async_remove_file(item["file"])
        return True

"""Persisted per-heater runtime state: auto-off deadlines and activation watches.

One domain-wide store keyed by config entry id, rather than RestoreEntity: a
config entry reload (an options edit, a YAML re-import, or the core restart
``deploy/push.sh`` performs) must not reset a running heater's deadline, and
``restore_state`` only dumps every 15 minutes — so a heater turned on a minute
before an unclean shutdown would come back with no record of it.

The same reasoning covers the failure watch: ``push.sh`` restarts HA core on any
component change, and a watch held only in memory would vanish mid-preheat and
quietly never report.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import STORAGE_KEY, STORAGE_VERSION
from .logic import AutoOff, Watch, dump_auto_off, dump_watch, load_auto_off, load_watch

SAVE_DELAY = 1


class HeaterStore:
    """Reads and writes the ``{entry_id: {…deadline…, watch}}`` store.

    Both halves live in one entry dict, so each setter merges rather than
    replaces — writing a deadline must not drop a watch, or the other way round.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._data: dict[str, Any] = {}

    async def async_load(self) -> None:
        self._data = await self._store.async_load() or {}

    def get(self, entry_id: str) -> AutoOff:
        return load_auto_off(self._data.get(entry_id))

    def set(self, entry_id: str, state: AutoOff) -> None:
        self._merge(entry_id, dump_auto_off(state))

    def get_watch(self, entry_id: str) -> Watch:
        return load_watch((self._data.get(entry_id) or {}).get("watch"))

    def set_watch(self, entry_id: str, state: Watch) -> None:
        self._merge(entry_id, {"watch": dump_watch(state)})

    def remove(self, entry_id: str) -> None:
        if self._data.pop(entry_id, None) is not None:
            self._save()

    def _merge(self, entry_id: str, fields: dict[str, Any]) -> None:
        self._data[entry_id] = {**(self._data.get(entry_id) or {}), **fields}
        self._save()

    def _save(self) -> None:
        # Delayed rather than immediate so a burst of transitions coalesces; HA
        # flushes pending delayed saves on final write.
        self._store.async_delay_save(lambda: self._data, SAVE_DELAY)

"""Write PGE events when both the calendar service and target entity are ready."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_RESTORED,
    EVENT_SERVICE_REGISTERED,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.storage import Store

from .const import STORAGE_KEY, STORAGE_VERSION

if TYPE_CHECKING:
    from .coordinator import Outage

_LOGGER = logging.getLogger(__name__)
_RETRY_DELAYS = (30, 120, 600)


class CalendarSync:
    """Keep the latest successful feed for one entry while HA starts up."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, entity_id: str) -> None:
        self.hass = hass
        self.entry = entry
        self.entity_id = entity_id
        self._store = Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}_{entry.entry_id}")
        self._pushed_ids: set[str] | None = None
        self._pending: list[Outage] = []
        self._lock = asyncio.Lock()
        self._cancel: CALLBACK_TYPE | None = None
        self._retries = 0
        self._closed = False
        entry.async_on_unload(self._close)

    @callback
    def _cancel_wait(self) -> None:
        if self._cancel is not None:
            self._cancel()
            self._cancel = None

    @callback
    def _close(self) -> None:
        self._closed = True
        self._cancel_wait()

    @callback
    def _on_service(self, event: Event) -> None:
        if (
            event.data.get("domain") == "calendar"
            and event.data.get("service") == "create_event"
        ):
            self._resume(event)

    @callback
    def _resume(self, _trigger: Event | datetime) -> None:
        """Retry from the cached feed without issuing a new request to PGE."""
        if self._closed or self._cancel is None:
            return
        self._cancel_wait()
        self.entry.async_create_task(
            self.hass, self.async_sync(), "PGE calendar sync", eager_start=False
        )

    def _ready_or_listen(self) -> bool:
        """Check the target as well as the service. Missing targets can be a no-op."""
        if not self.hass.services.has_service("calendar", "create_event"):
            self._cancel = self.hass.bus.async_listen(
                EVENT_SERVICE_REGISTERED, self._on_service
            )
            return False
        state = self.hass.states.get(self.entity_id)
        if (
            state is None
            or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            or state.attributes.get(ATTR_RESTORED)
        ):
            self._cancel = async_track_state_change_event(
                self.hass, self.entity_id, self._resume
            )
            return False
        return True

    async def async_sync(self, outages: list[Outage] | None = None) -> None:
        """Serialize polls and callbacks. An empty feed also cancels stale work."""
        async with self._lock:
            if self._closed:
                return
            self._cancel_wait()
            if outages is not None:
                self._pending = outages
                self._retries = 0
            if not self._pending:
                return
            if self._pushed_ids is None:
                data = await self._store.async_load()
                self._pushed_ids = (
                    set(data.get("ids", [])) if isinstance(data, dict) else set()
                )

            changed = failed = False
            for outage in self._pending:
                item = outage.raw
                oid = str(item.get("id") or item.get("uuid") or "")
                if not outage.end or not oid or oid in self._pushed_ids:
                    continue
                # Preserve the ID format used by earlier releases.
                if outage.split:
                    oid = f"{oid}@{int(outage.start.timestamp())}"
                    if oid in self._pushed_ids:
                        continue
                if self._closed or not self._ready_or_listen():
                    break
                try:
                    await self._async_create(outage)
                except Exception as err:  # noqa: BLE001 - calendar errors must not disable the sensor
                    _LOGGER.warning(
                        "Failed to create calendar event for %s: %s", oid, err
                    )
                    failed = True
                    continue
                self._pushed_ids.add(oid)
                changed = True

            # A ready signal can arrive during the save and queue another sync.
            waiting = self._cancel is not None
            if changed:
                await self._store.async_save({"ids": sorted(self._pushed_ids)})
            if self._closed or waiting:
                return
            if failed and self._retries < len(_RETRY_DELAYS):
                self._cancel = async_call_later(
                    self.hass, _RETRY_DELAYS[self._retries], self._resume
                )
                self._retries += 1
            else:
                self._pending = []

    async def _async_create(self, outage: Outage) -> None:
        assert outage.end is not None
        item = outage.raw
        summary = "Awaria" if item.get("type") == 1 else "Planowane"
        data = {
            "entity_id": self.entity_id,
            "summary": f"PGE Wyłączenie: {summary}",
            "description": item.get("description") or "",
            "start_date_time": outage.start.isoformat(),
            "end_date_time": outage.end.isoformat(),
        }
        location = ", ".join(
            filter(None, (item.get("cityName"), item.get("streetName")))
        )
        if location:
            data["location"] = location
        await self.hass.services.async_call(
            "calendar", "create_event", data, blocking=True
        )

"""Fetch outages and add new events to the configured calendar."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from aiohttp import ClientError
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import PGEApi
from .const import (
    ATTR_ITEMS,
    ATTR_MATCHED,
    CONF_CALENDAR_ENTITY,
    CONF_CITY_SYM,
    CONF_STREET_SYM,
    DOMAIN,
    STORAGE_KEY,
    STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)
PGE_TZ = ZoneInfo("Europe/Warsaw")


def _parse_dt_aware(value: str | None) -> datetime | None:
    """PGE reports local Polish time unless it supplies an explicit offset."""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=PGE_TZ)


@dataclass(frozen=True)
class Outage:
    raw: dict[str, Any]
    start: datetime
    end: datetime | None
    split: bool = False

    def active(self, now: datetime) -> bool:
        return self.end is not None and self.start <= now < self.end


def _intervals(item: dict[str, Any]) -> Iterator[Outage]:
    """Some PGE notices contain separate windows with power restored in between."""
    ranges = item.get("dateRanges")
    if not isinstance(ranges, list) or not ranges:
        ranges = [item]
    for window in ranges:
        if not isinstance(window, dict):
            continue
        start = _parse_dt_aware(window.get("startAt"))
        end = _parse_dt_aware(window.get("stopAt"))
        if start is None or (end is not None and end.timestamp() <= start.timestamp()):
            continue
        raw = {**item, "startAt": window["startAt"], "stopAt": window.get("stopAt")}
        yield Outage(raw, start, end, split=len(ranges) > 1)


def current_or_next(outages: list[Outage], now: datetime) -> Outage | None:
    """Prefer a current outage over the next scheduled one. End is exclusive."""
    return min(
        (o for o in outages if o.active(now) or o.start > now),
        key=lambda o: o.start.timestamp(),
        default=None,
    )


class PGEOutageCoordinator(DataUpdateCoordinator[dict]):
    def __init__(
        self, hass: HomeAssistant, *, entry: ConfigEntry, scan_interval: timedelta
    ):
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=scan_interval,
        )
        self.entry = entry
        self.api = PGEApi(async_get_clientsession(hass))
        self._store = Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}_{entry.entry_id}")
        self._pushed_ids: set[str] = set()
        self._calendar_entity = entry.data.get(CONF_CALENDAR_ENTITY)

    async def _async_update_data(self) -> dict:
        try:
            items = await self.api.fetch(
                city_sym=self.entry.data.get(CONF_CITY_SYM),
                street_sym=self.entry.data.get(CONF_STREET_SYM),
            )
        except TimeoutError as err:
            raise UpdateFailed("PGE API timeout (TimeoutError)") from err
        except (ClientError, ValueError) as err:
            raise UpdateFailed(f"PGE API {type(err).__name__}: {err}") from err

        matched = [
            it for it in items if not it.get("revoked") and not it.get("deleted")
        ]
        outages = [window for item in matched for window in _intervals(item)]

        if self._calendar_entity:
            await self._async_add_events(outages)

        now = dt_util.utcnow()
        selected = current_or_next(outages, now)
        return {
            "updated_at": now.isoformat(),
            ATTR_MATCHED: matched,
            ATTR_ITEMS: matched,
            "outages": outages,
            "next_start": selected.start.isoformat() if selected else None,
            "next_end": selected.end.isoformat() if selected and selected.end else None,
            "next_city": selected.raw.get("cityName") if selected else None,
            "next_street": selected.raw.get("streetName") if selected else None,
            "count": len(matched),
        }

    async def _async_add_events(self, outages: list[Outage]) -> None:
        if not self._pushed_ids:
            data = await self._store.async_load()
            if isinstance(data, dict):
                self._pushed_ids = set(data.get("ids", []))

        changed = False
        for outage in outages:
            it = outage.raw
            oid = str(it.get("id") or it.get("uuid") or "")
            if not outage.end or not oid or oid in self._pushed_ids:
                continue
            # Older versions stored the parent ID for the entire notice.
            if outage.split:
                oid = f"{oid}@{int(outage.start.timestamp())}"
                if oid in self._pushed_ids:
                    continue
            summary = "Awaria" if it.get("type") == 1 else "Planowane"
            svc_data = {
                "entity_id": self._calendar_entity,
                "summary": f"PGE Wyłączenie: {summary}",
                "description": it.get("description") or "",
                "start_date_time": outage.start.isoformat(),
                "end_date_time": outage.end.isoformat(),
            }
            location = ", ".join(
                filter(None, (it.get("cityName"), it.get("streetName")))
            )
            if location:
                svc_data["location"] = location

            try:
                # A failed write must remain eligible for the next refresh.
                await self.hass.services.async_call(
                    "calendar", "create_event", svc_data, blocking=True
                )
            except Exception as err:  # noqa: BLE001 - calendar failures must not hide outages
                _LOGGER.warning("Failed to create calendar event for %s: %s", oid, err)
                continue
            self._pushed_ids.add(oid)
            changed = True

        if changed:
            await self._store.async_save({"ids": sorted(self._pushed_ids)})

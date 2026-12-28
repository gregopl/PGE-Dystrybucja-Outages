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
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .address import matches_address
from .api import PGEApi
from .calendar_sync import CalendarSync
from .const import (
    ATTR_ITEMS,
    ATTR_MATCHED,
    CONF_CALENDAR_ENTITY,
    CONF_CITY_SYM,
    CONF_HOUSE_NUMBER,
    CONF_STREET_LABEL,
    CONF_STREET_SYM,
    DOMAIN,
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
        calendar_entity = entry.data.get(CONF_CALENDAR_ENTITY)
        self._calendar = (
            CalendarSync(hass, entry, calendar_entity) if calendar_entity else None
        )

    async def _async_update_data(self) -> dict:
        city = self.entry.data[CONF_CITY_SYM]
        street = self.entry.data.get(CONF_STREET_SYM)
        house = self.entry.data.get(CONF_HOUSE_NUMBER)
        try:
            items = await self.api.fetch(city_sym=city, street_sym=street)
        except TimeoutError as err:
            raise UpdateFailed("PGE API timeout (TimeoutError)") from err
        except (ClientError, ValueError) as err:
            raise UpdateFailed(f"PGE API {type(err).__name__}: {err}") from err

        matched = [
            it
            for it in items
            if not it.get("revoked")
            and not it.get("deleted")
            and matches_address(
                it,
                city,
                street,
                house,
                street_label=self.entry.data.get(CONF_STREET_LABEL),
            )
        ]
        outages = [window for item in matched for window in _intervals(item)]

        if self._calendar:
            await self._calendar.async_sync(outages)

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

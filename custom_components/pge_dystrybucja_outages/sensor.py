"""Home Assistant sensor for active and upcoming PGE outages."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CITY_LABEL,
    CONF_CITY_SYM,
    CONF_HOUSE_NUMBER,
    CONF_STREET_LABEL,
    CONF_STREET_SYM,
    DOMAIN,
)
from .coordinator import PGEOutageCoordinator, current_or_next


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
):
    coord: PGEOutageCoordinator = hass.data[DOMAIN][entry.entry_id]
    city_label = entry.data.get(CONF_CITY_LABEL) or entry.data.get(CONF_CITY_SYM) or ""
    street_label = (
        entry.data.get(CONF_STREET_LABEL) or entry.data.get(CONF_STREET_SYM) or ""
    )
    location = ", ".join(filter(None, (city_label, street_label)))
    if house := entry.data.get(CONF_HOUSE_NUMBER):
        location = f"{location} {house}"
    suffix = f" – {location}" if location else ""
    async_add_entities([PGEOutageNextHoursSensor(coord, entry, suffix)])


class PGEOutageNextHoursSensor(CoordinatorEntity[PGEOutageCoordinator], SensorEntity):
    _attr_icon = "mdi:calendar-clock"
    _attr_native_unit_of_measurement = "h"

    def __init__(
        self, coordinator: PGEOutageCoordinator, entry: ConfigEntry, name_suffix: str
    ):
        super().__init__(coordinator)
        city_sym = entry.data.get(CONF_CITY_SYM) or "city"
        street_sym = entry.data.get(CONF_STREET_SYM) or "street"
        city_label = (entry.data.get(CONF_CITY_LABEL) or "").replace(" ", "_").lower()
        street_label = (
            (entry.data.get(CONF_STREET_LABEL) or "").replace(" ", "_").lower()
        )
        self._attr_name = f"Wyłączenia PGE Dystrybucja{name_suffix}"
        # A filter can change. Keep pre-0.2 registry IDs and give each new
        # address its own stable ID, including multiple houses on one street.
        key = (
            entry.entry_id
            if entry.minor_version >= 2
            else (f"{city_sym}_{street_sym}_{city_label}_{street_label}")
        )
        self._attr_unique_id = f"pgedystrybucja_next_hours_{key}"
        self._cancel_timer: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._clear_timer)
        self._update_state()

    @callback
    def _clear_timer(self) -> None:
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_state()
        self.async_write_ha_state()

    @callback
    def _handle_timer(self, _now: datetime) -> None:
        self._cancel_timer = None
        self._handle_coordinator_update()

    @callback
    def _update_state(self) -> None:
        """Refresh from cached data, including transitions between API polls."""
        self._clear_timer()
        if not self.coordinator.last_update_success:
            return

        now = dt_util.utcnow()
        event = current_or_next(self.coordinator.data["outages"], now)
        if event is None:
            self._attr_native_value = 0
            self._attr_extra_state_attributes = {
                "type": "none",
                "active": False,
                "description": "No upcoming outages",
                "start": None,
                "stop": None,
                "confirmed_by_pge": None,
            }
            return

        item = event.raw
        active = event.active(now)
        start = dt_util.as_utc(event.start)
        hours = max(0, (start - now) // timedelta(hours=1))
        self._attr_native_value = hours
        kind = item.get("type")
        self._attr_extra_state_attributes = {
            "type": {1: "outage", 2: "planned", None: "planned"}.get(kind, kind),
            "active": active,
            "description": item.get("description"),
            "start": item.get("startAt"),
            "stop": item.get("stopAt"),
            "confirmed_by_pge": item.get("confirmedAt"),
        }

        # Update when the displayed hour changes or the event starts/ends.
        if active and event.end:
            next_change = dt_util.as_utc(event.end)
        elif hours:
            next_change = start - timedelta(hours=hours) + timedelta(seconds=1)
        else:
            next_change = start
        self._cancel_timer = async_track_point_in_utc_time(
            self.hass, self._handle_timer, next_change
        )

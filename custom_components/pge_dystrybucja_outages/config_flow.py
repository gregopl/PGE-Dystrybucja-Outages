from __future__ import annotations

import json
import logging

import voluptuous as vol
from aiohttp import ClientError, ClientTimeout
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import selector

from .address import normalize_house_number
from .const import (
    CONF_CALENDAR_ENTITY,
    CONF_CITY,
    CONF_CITY_LABEL,
    CONF_CITY_SYM,
    CONF_HOUSE_NUMBER,
    CONF_SCAN_INTERVAL,
    CONF_STREET,
    CONF_STREET_LABEL,
    CONF_STREET_SYM,
    DEFAULT_HEADERS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    FALCON_BASE,
)

_LOGGER = logging.getLogger(__name__)
TIMEOUT = ClientTimeout(total=10, connect=5)

OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): int,
    }
)

SKIP_STREET_TOKEN = "__SKIP__"
SKIP_LABEL_BILINGUAL = "Pomiń / Skip"


def _strip_sym(label: str) -> str:
    pos = label.rfind(" [")
    return label[:pos] if pos != -1 and label.endswith("]") else label


def _address_id(city: str, street: str | None, house: str) -> str:
    key = f"{city}_{street or 'ALL'}"
    return f"{key}_{house}" if house else key


def _address_title(city: str, street: str | None, house: str) -> str:
    location = ", ".join(filter(None, (city, street)))
    return f"{location} {house}".strip()


def _valid_streets(data: list) -> list[dict]:
    """Discard blank placeholders so an address without a street stays selectable."""
    return [
        row
        for row in data
        if isinstance(row, dict) and row.get("name") and row.get("symUl") is not None
    ]


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    MINOR_VERSION = 2

    def __init__(self):
        self._city_sym: str | None = None
        self._street_sym: str | None = None
        self._city_label: str | None = None
        self._street_label: str | None = None
        self._cand_cities: list[tuple[str, str]] = []  # (label, sym)
        self._cand_streets: list[tuple[str, str]] = []  # (label, sym)
        self._small_street_list: list[tuple[str, str]] | None = None  # for <=5 streets
        self._small_schema = None

    async def _get_json(self, url: str, params: dict):
        session = async_get_clientsession(self.hass)
        async with session.get(url, params=params, headers=DEFAULT_HEADERS, timeout=TIMEOUT) as resp:
            resp.raise_for_status()
            return await resp.json(content_type=None)

    async def _tr(self, key_suffix: str, default: str) -> str:
        try:
            from homeassistant.helpers.translation import async_get_translations
            lang = (self.hass.config.language or "en").lower()
            tr = await async_get_translations(self.hass, lang, category="component", integrations=[DOMAIN])
            key = f"component.{DOMAIN}.{key_suffix}"
            return tr.get(key, default)
        except (KeyError, ValueError, OSError):
            return default

    async def _list_city_streets(self, city_sym: str):
        try:
            data = await self._get_json(f"{FALCON_BASE}/street", {"citySym": city_sym, "name": ""})
            if isinstance(data, list):
                return _valid_streets(data)
        except (TimeoutError, ClientError, ValueError) as err:
            _LOGGER.debug("Could not retrieve the street list: %s", type(err).__name__)
        return None

    async def _street_or_calendar(self):
        """Use a single Falcon response to decide which step to show."""
        streets = await self._list_city_streets(self._city_sym)
        if streets == []:
            self._street_sym = None
            self._street_label = ""
            return await self.async_step_calendar()
        if streets is not None and len(streets) <= 5:
            self._small_street_list = [(s.get("name"), str(s.get("symUl"))) for s in streets]

            # Build selector options with streets first, then 'Pomiń / Skip' at the bottom
            options = [{"label": name, "value": sym} for (name, sym) in self._small_street_list]
            options.append({"label": SKIP_LABEL_BILINGUAL, "value": SKIP_STREET_TOKEN})

            field_label = await self._tr("config.step.pick_street_small.data.street_sym", "Streets")
            street_selector = selector({"select": {"options": options, "mode": "list"}})
            self._small_schema = vol.Schema({
                vol.Required(CONF_STREET_SYM, description={"name": field_label}): street_selector
            })
            return self.async_show_form(step_id="pick_street_small", data_schema=self._small_schema)
        return await self.async_step_street()

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            city = (user_input.get(CONF_CITY) or "").strip()
            if city:
                try:
                    data = await self._get_json(f"{FALCON_BASE}/teryt-city", {"cityName": city})
                    if isinstance(data, list) and data:
                        if len(data) == 1:
                            c = data[0]
                            self._city_sym = str(c.get("citySym"))
                            self._city_label = f"{c.get('voivodeshipName')} / {c.get('countyName')} / {c.get('cityName')}"
                            return await self._street_or_calendar()
                        else:
                            self._cand_cities = [
                                (f"{c.get('voivodeshipName')} / {c.get('countyName')} / {c.get('cityName')} [{c.get('citySym')}]", str(c.get('citySym')))
                                for c in data
                            ]
                            options = {sym: label for (label, sym) in self._cand_cities}
                            label_name = await self._tr("config.step.pick_city.data.city_sym", "Cities")
                            schema = vol.Schema({vol.Required(CONF_CITY_SYM, description={"name": label_name}): vol.In(options)})
                            return self.async_show_form(step_id="pick_city", data_schema=schema)
                    else:
                        errors[CONF_CITY] = "city_not_found"
                except (TimeoutError, ClientError, json.JSONDecodeError):
                    errors["base"] = "cannot_connect"
                except Exception:
                    _LOGGER.exception("Unexpected error during city lookup")
                    errors["base"] = "unknown"
            else:
                errors[CONF_CITY] = "city_required"

        schema = vol.Schema({vol.Required(CONF_CITY): str})
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_pick_city(self, user_input=None):
        if user_input is not None:
            sym = user_input.get(CONF_CITY_SYM)
            for (label, s) in self._cand_cities:
                if s == sym:
                    self._city_sym = s
                    self._city_label = _strip_sym(label)
                    return await self._street_or_calendar()
        return self.async_abort(reason="city_required")

    async def async_step_pick_street_small(self, user_input=None):
        if user_input is not None:
            choice = user_input.get(CONF_STREET_SYM)
            if choice == SKIP_STREET_TOKEN:
                self._street_sym = None
                self._street_label = ""
                return await self.async_step_calendar()
            else:
                for (name, sym) in (self._small_street_list or []):
                    if sym == choice:
                        self._street_sym = sym
                        self._street_label = name
                        return await self.async_step_calendar()

        return self.async_show_form(step_id="pick_street_small", data_schema=self._small_schema)

    async def async_step_street(self, user_input=None):
        errors = {}
        if user_input is not None:
            street = (user_input.get(CONF_STREET) or "").strip()
            if street:
                try:
                    data = await self._get_json(f"{FALCON_BASE}/street", {"citySym": self._city_sym, "name": street})
                    data = _valid_streets(data) if isinstance(data, list) else []
                    if data:
                        if len(data) == 1:
                            s = data[0]
                            self._street_sym = str(s.get("symUl"))
                            self._street_label = s.get("name")
                            return await self.async_step_calendar()
                        else:
                            self._cand_streets = [(f"{s.get('name')} [{s.get('symUl')}]", str(s.get('symUl'))) for s in data]
                            options = {sym: label for (label, sym) in self._cand_streets}
                            schema = vol.Schema({vol.Required(CONF_STREET_SYM): vol.In(options)})
                            return self.async_show_form(step_id="pick_street", data_schema=schema)
                    else:
                        errors[CONF_STREET] = "street_not_found"
                except (TimeoutError, ClientError, json.JSONDecodeError):
                    errors["base"] = "cannot_connect"
                except Exception:
                    _LOGGER.exception("Unexpected error during street lookup")
                    errors["base"] = "unknown"
            else:
                self._street_sym = None
                self._street_label = ""
                return await self.async_step_calendar()

        schema = vol.Schema({vol.Optional(CONF_STREET): str})
        return self.async_show_form(step_id="street", data_schema=schema, errors=errors)

    async def async_step_pick_street(self, user_input=None):
        if user_input is not None:
            sym = user_input.get(CONF_STREET_SYM)
            for (label, s) in self._cand_streets:
                if s == sym:
                    self._street_sym = s
                    self._street_label = _strip_sym(label)
                    return await self.async_step_calendar()
        return self.async_abort(reason="street_required")

    async def async_step_calendar(self, user_input=None):
        errors = {}
        if user_input is not None:
            cal = user_input.get(CONF_CALENDAR_ENTITY)
            if not cal:
                errors[CONF_CALENDAR_ENTITY] = "calendar_required"
            try:
                house = normalize_house_number(user_input.get(CONF_HOUSE_NUMBER, ""))
            except ValueError:
                errors[CONF_HOUSE_NUMBER] = "invalid_house_number"
            if not errors:
                unique_id = _address_id(self._city_sym, self._street_sym, house)
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured()

                data = {
                    CONF_CITY_SYM: self._city_sym,
                    CONF_STREET_SYM: self._street_sym,
                    CONF_HOUSE_NUMBER: house,
                    CONF_CALENDAR_ENTITY: cal,
                    CONF_CITY_LABEL: self._city_label or "",
                    CONF_STREET_LABEL: self._street_label or "",
                }
                title = _address_title(self._city_label, self._street_label, house)
                return self.async_create_entry(title=title, data=data)

        schema = vol.Schema(
            {
                vol.Optional(CONF_HOUSE_NUMBER): str,
                vol.Required(CONF_CALENDAR_ENTITY): selector(
                    {"entity": {"domain": "calendar"}}
                ),
            }
        )
        if user_input:
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(
            step_id="calendar", data_schema=schema, errors=errors
        )

    async def async_step_reconfigure(self, user_input=None):
        """Change or clear the number while keeping the sensor and calendar history."""
        entry = self._get_reconfigure_entry()
        data = entry.data
        errors = {}
        if user_input is not None:
            try:
                house = normalize_house_number(user_input.get(CONF_HOUSE_NUMBER, ""))
            except ValueError:
                errors[CONF_HOUSE_NUMBER] = "invalid_house_number"
            else:
                key = _address_id(data[CONF_CITY_SYM], data.get(CONF_STREET_SYM), house)
                if key != entry.unique_id:
                    await self.async_set_unique_id(key)
                    self._abort_if_unique_id_configured()
                city = data.get(CONF_CITY_LABEL) or data[CONF_CITY_SYM]
                street = data.get(CONF_STREET_LABEL) or data.get(CONF_STREET_SYM)
                title = entry.title
                if title == _address_title(
                    city, street, data.get(CONF_HOUSE_NUMBER, "")
                ):
                    title = _address_title(city, street, house)
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=key,
                    title=title,
                    data_updates={CONF_HOUSE_NUMBER: house},
                    reload_even_if_entry_is_unchanged=False,
                )
        schema = vol.Schema({vol.Optional(CONF_HOUSE_NUMBER): str})
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or data),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return OptionsFlowHandler(config_entry)


class OptionsFlowHandler(config_entries.OptionsFlow):
    def __init__(self, config_entry):
        self._config_entry = config_entry

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="Options", data=user_input)
        return self.async_show_form(step_id="init", data_schema=OPTIONS_SCHEMA)

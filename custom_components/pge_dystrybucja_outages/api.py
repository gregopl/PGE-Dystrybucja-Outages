"""Client for the public PGE outage feed."""

from __future__ import annotations

from typing import Any

import aiohttp

from .const import API_BASE, DEFAULT_HEADERS


class PGEApi:
    def __init__(self, session: aiohttp.ClientSession):
        self._session = session

    async def fetch(
        self,
        *,
        page: int = 0,
        size: int = 500,
        city_sym: str | None = None,
        street_sym: str | None = None,
        **query: Any,
    ) -> list[dict[str, Any]]:
        """Return outages for a city and optional street. Propagate fetch failures."""
        if not city_sym:
            raise ValueError("Missing citySym")

        params = {"page": page, "size": size, "type": "teryt", "citySym": city_sym}
        if street_sym:
            params["streetSym"] = street_sym
        params.update({k: v for k, v in query.items() if v})

        timeout = aiohttp.ClientTimeout(total=15, connect=5)
        async with self._session.get(
            API_BASE, params=params, headers=DEFAULT_HEADERS, timeout=timeout
        ) as resp:
            resp.raise_for_status()
            data = await resp.json(content_type=None)

        if isinstance(data, dict):
            if "error" in data:
                raise ValueError("PGE returned an error")
            data = data.get("items", data.get("content"))
        if not isinstance(data, list) or not all(
            isinstance(item, dict) for item in data
        ):
            raise ValueError("Unexpected PGE outage response")
        return data

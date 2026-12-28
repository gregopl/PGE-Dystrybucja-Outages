"""Regression tests for the PGE integration. Network requests stay local to the test."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
import pytest_asyncio
from homeassistant import bootstrap, config_entries, loader
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.pge_dystrybucja_outages import config_flow
from custom_components.pge_dystrybucja_outages.api import PGEApi
from custom_components.pge_dystrybucja_outages.const import DEFAULT_HEADERS, DOMAIN
from custom_components.pge_dystrybucja_outages.coordinator import _parse_dt_aware

COMPONENTS = Path(__file__).resolve().parents[1] / "custom_components"
COORD = f"custom_components.{DOMAIN}.coordinator"
SENSOR = f"custom_components.{DOMAIN}.sensor"
ACTIVE = {
    "id": 1,
    "type": 1,
    "startAt": "2026-12-05 22:20:16",
    "stopAt": "2026-12-06 06:30:00",
}
PLANNED = {
    "id": 2,
    "type": 2,
    "startAt": "2026-12-06 08:00:00",
    "stopAt": "2026-12-06 10:00:00",
}
# 00:40 in Warsaw in the example from issue #12.
NOW = datetime(2026, 12, 5, 23, 40, tzinfo=UTC)


def make_entry(calendar=False, city_sym="123"):
    data = {"city_sym": city_sym, "street_sym": "456"}
    if calendar:
        data["calendar_entity"] = "calendar.local"
    return config_entries.ConfigEntry(
        data=data,
        domain=DOMAIN,
        title="Test",
        version=1,
        minor_version=1,
        discovery_keys=MappingProxyType({}),
        options={},
        source="user",
        unique_id=f"{city_sym}_456",
        subentries_data=[],
    )


@pytest_asyncio.fixture
async def hass(tmp_path):
    (tmp_path / ".storage").mkdir()
    (tmp_path / "custom_components").symlink_to(COMPONENTS, target_is_directory=True)
    instance = HomeAssistant(str(tmp_path))
    instance.config.skip_pip = True
    loader.async_setup(instance)
    instance.config_entries = config_entries.ConfigEntries(instance, {})
    await loader.async_get_custom_components(instance)
    await bootstrap.async_load_base_functionality(instance)
    try:
        with patch(f"{COORD}.async_get_clientsession"):
            yield instance
    finally:
        for entry in instance.config_entries.async_entries(DOMAIN):
            await instance.config_entries.async_unload(entry.entry_id)
        await instance.async_block_till_done()
        await instance.async_stop(force=True)


def state(hass):
    (entity,) = hass.states.async_all("sensor")
    return entity


@pytest.mark.asyncio
async def test_active_outage_and_recovery(hass):
    entry = make_entry()
    with (
        patch.object(
            PGEApi, "fetch", side_effect=[[PLANNED, ACTIVE], TimeoutError(), []]
        ),
        patch.object(dt_util, "utcnow", return_value=NOW),
        patch(f"{SENSOR}.async_track_point_in_utc_time") as timer,
    ):
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        assert entry.state == config_entries.ConfigEntryState.LOADED
        coord = hass.data[DOMAIN][entry.entry_id]
        assert coord.data["next_start"] == "2026-12-05T22:20:16+01:00"
        assert state(hass).state == "0"
        assert state(hass).attributes["active"] is True
        assert state(hass).attributes["type"] == "outage"
        assert timer.call_args.args[2] == datetime(2026, 12, 6, 5, 30, tzinfo=UTC)
        await coord.async_refresh()
        assert state(hass).state == STATE_UNAVAILABLE
        assert "TimeoutError" in str(coord.last_exception)
        timer.return_value.assert_called_once()
        await coord.async_refresh()
        assert state(hass).state == "0"
        assert state(hass).attributes["active"] is False
        assert state(hass).attributes["type"] == "none"


@pytest.mark.asyncio
async def test_timeout_during_setup(hass):
    entry = make_entry()
    with patch.object(PGEApi, "fetch", side_effect=TimeoutError()):
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        assert entry.state == config_entries.ConfigEntryState.SETUP_RETRY
        assert hass.states.async_all("sensor") == []


@pytest.mark.asyncio
async def test_scheduled_start_and_end_without_polling(hass):
    entry = make_entry()
    with (
        patch.object(
            PGEApi,
            "fetch",
            return_value=[
                dict(ACTIVE, deleted=True),
                dict(ACTIVE, revoked=True),
                dict(ACTIVE, startAt="invalid"),
                dict(ACTIVE, stopAt="2026-12-05 23:00:00"),
                PLANNED,
            ],
        ) as fetch,
        patch.object(dt_util, "utcnow", return_value=NOW) as clock,
        patch(f"{SENSOR}.async_track_point_in_utc_time") as timer,
    ):
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        assert state(hass).state == "7"
        assert state(hass).attributes["active"] is False
        assert state(hass).attributes["type"] == "planned"
        # Replay every registered timer until the outage begins.
        start = datetime(2026, 12, 6, 7, 0, tzinfo=UTC)
        for hours in range(6, -1, -1):
            _, callback, due = timer.call_args.args
            assert clock.return_value < due < start
            clock.return_value = due
            callback(due)
            assert state(hass).state == str(hours)
            assert state(hass).attributes["active"] is False
        for expected, active, kind in [
            (start, True, "planned"),
            (start + timedelta(hours=2), False, "none"),
        ]:
            _, callback, due = timer.call_args.args
            assert due == expected
            clock.return_value = due
            callback(due)
            assert state(hass).state == "0"
            assert state(hass).attributes["active"] is active
            assert state(hass).attributes["type"] == kind
        fetch.assert_awaited_once()


@pytest.mark.asyncio
async def test_failed_calendar_write_is_retried_and_success_persists(hass):
    calls = []

    async def create(call):
        calls.append(call.data)
        if len(calls) == 1:
            raise HomeAssistantError("Temporary failure")

    hass.services.async_register("calendar", "create_event", create)
    hass.states.async_set("calendar.local", "off")
    entry = make_entry(calendar=True)
    with patch.object(PGEApi, "fetch", return_value=[ACTIVE]):
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        coord = hass.data[DOMAIN][entry.entry_id]
        assert len(calls) == 1
        await coord.async_refresh()
        assert len(calls) == 2
        assert calls[-1]["summary"] == "PGE Wyłączenie: Awaria"
        assert calls[-1]["start_date_time"] == "2026-12-05T22:20:16+01:00"
        await coord.async_refresh()
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state == config_entries.ConfigEntryState.LOADED
        assert len(calls) == 2


def fake_session(data):
    session = MagicMock()
    response = session.get.return_value.__aenter__.return_value
    response.raise_for_status = MagicMock()
    response.json = AsyncMock(return_value=data)
    return session


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data", [[], {"items": []}, {"content": []}, [ACTIVE], {"content": [ACTIVE]}]
)
async def test_wrappers_and_headers(data):
    session = fake_session(data)
    result = await PGEApi(session).fetch(city_sym="0123", street_sym="00002")
    assert result == (data if isinstance(data, list) else next(iter(data.values())))
    args = session.get.call_args.kwargs
    assert args["params"] == {
        "type": "teryt",
        "page": 0,
        "size": 500,
        "citySym": "0123",
        "streetSym": "00002",
    }
    assert args["headers"] == config_flow.DEFAULT_HEADERS == DEFAULT_HEADERS
    manifest = json.loads((COMPONENTS / DOMAIN / "manifest.json").read_text())
    assert (
        args["headers"]["User-Agent"]
        == f"HA-PGEDystrybucjaOutages/{manifest['version']}"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_data", [None, {}, {"items": None}, {"error": "error", "items": []}, ["bad"]]
)
async def test_invalid_data_is_not_an_empty_list(bad_data):
    with pytest.raises(ValueError):
        await PGEApi(fake_session(bad_data)).fetch(city_sym="123")


@pytest.mark.asyncio
async def test_city_only_and_http_failure():
    session = fake_session([])
    session.get.return_value.__aenter__.return_value.raise_for_status.side_effect = (
        aiohttp.ClientError("503")
    )
    with pytest.raises(aiohttp.ClientError, match="503"):
        await PGEApi(session).fetch(city_sym="123")
    assert "streetSym" not in session.get.call_args.kwargs["params"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-07-01 09:00:00", "2026-07-01T07:00:00+00:00"),
        ("2026-12-01 09:00:00", "2026-12-01T08:00:00+00:00"),
        ("2026-12-01T09:00:00Z", "2026-12-01T09:00:00+00:00"),
        ("2026-12-01T09:00:00+02:00", "2026-12-01T07:00:00+00:00"),
    ],
)
def test_warsaw_and_explicit_offsets(raw, expected):
    assert _parse_dt_aware(raw).astimezone(UTC).isoformat() == expected


async def setup_local_calendar(hass):
    """Use HA's calendar service and ICS storage without starting a web server."""
    hass.http = MagicMock()
    hass.config.components.update({"http", "file_upload"})
    with (
        patch("homeassistant.components.frontend.async_register_built_in_panel"),
        patch("homeassistant.components.websocket_api.async_register_command"),
    ):
        calendar = config_entries.ConfigEntry(
            data={"calendar_name": "Local"},
            domain="local_calendar",
            title="Local",
            version=1,
            minor_version=1,
            discovery_keys=MappingProxyType({}),
            options={},
            source="user",
            unique_id=None,
            subentries_data=[],
        )
        await hass.config_entries.async_add(calendar)
        await hass.async_block_till_done()
        assert calendar.state == config_entries.ConfigEntryState.LOADED
        assert hass.states.get("calendar.local") is not None
        return calendar


async def get_local_events(hass):
    events = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": "calendar.local",
            "start_date_time": "2026-12-05T00:00:00Z",
            "end_date_time": "2026-12-07T00:00:00Z",
        },
        blocking=True,
        return_response=True,
    )
    return [e["summary"] for e in events["calendar.local"]["events"]]


@pytest.mark.asyncio
async def test_real_local_calendar(hass):
    calendar = await setup_local_calendar(hass)
    entry = make_entry(calendar=True)
    with patch.object(PGEApi, "fetch", return_value=[ACTIVE, PLANNED]):
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        assert entry.state == config_entries.ConfigEntryState.LOADED
        await hass.data[DOMAIN][entry.entry_id].async_refresh()
        assert await get_local_events(hass) == [
            "PGE Wyłączenie: Awaria",
            "PGE Wyłączenie: Planowane",
        ]
    await hass.config_entries.async_unload(calendar.entry_id)


@pytest.mark.asyncio
async def test_two_addresses_before_local_calendar(hass):
    """An early PGE setup must not require a reload or another PGE request."""
    entry1 = make_entry(calendar=True, city_sym="123")
    entry2 = make_entry(calendar=True, city_sym="789")
    with patch.object(PGEApi, "fetch", side_effect=[[ACTIVE], [PLANNED]]) as fetch:
        await hass.config_entries.async_add(entry1)
        await hass.config_entries.async_add(entry2)
        await hass.async_block_till_done()
        assert len(hass.states.async_all("sensor")) == 2
        assert not hass.services.has_service("calendar", "create_event")
        calendar = await setup_local_calendar(hass)
        try:
            assert await get_local_events(hass) == [
                "PGE Wyłączenie: Awaria",
                "PGE Wyłączenie: Planowane",
            ]
            assert fetch.await_count == 2
        finally:
            await hass.config_entries.async_unload(calendar.entry_id)


@pytest.mark.asyncio
async def test_two_windows_on_one_notice(hass):
    entry = make_entry(calendar=True)
    windows = [
        {"startAt": "2026-12-29 08:00:00", "stopAt": "2026-12-29 09:00:00"},
        {"startAt": "2026-12-29 17:00:00", "stopAt": "2026-12-29 18:30:00"},
    ]
    feed = [
        dict(
            PLANNED,
            startAt=windows[0]["startAt"],
            stopAt=windows[1]["stopAt"],
            dateRanges=windows,
        )
    ]
    calendar_calls = []

    async def create(call):
        calendar_calls.append(call.data)

    hass.services.async_register("calendar", "create_event", create)
    hass.states.async_set("calendar.local", "off")
    with (
        patch.object(PGEApi, "fetch", return_value=feed),
        patch.object(
            dt_util, "utcnow", return_value=datetime(2026, 12, 29, 7, 30, tzinfo=UTC)
        ) as clock,
        patch(f"{SENSOR}.async_track_point_in_utc_time") as timer,
    ):
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        assert state(hass).attributes["active"] is True
        assert state(hass).attributes["stop"] == windows[0]["stopAt"]
        _, callback, due = timer.call_args.args
        clock.return_value = due
        callback(due)
        assert state(hass).attributes["active"] is False
        assert state(hass).attributes["start"] == windows[1]["startAt"]
        assert state(hass).state == "8"
        await hass.data[DOMAIN][entry.entry_id].async_refresh()
        assert [
            (c["start_date_time"][11:16], c["end_date_time"][11:16])
            for c in calendar_calls
        ] == [("08:00", "09:00"), ("17:00", "18:30")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("streets", "expected"),
    [
        ([], "calendar"),
        ([{"name": None, "symUl": None}], "calendar"),
        ([{"name": "ul. Testowa", "symUl": "01"}], "pick_street_small"),
    ],
)
async def test_city_without_streets_or_with_short_list(hass, streets, expected):
    city = {
        "citySym": "123",
        "voivodeshipName": "Test",
        "countyName": "Test",
        "cityName": "Test",
    }
    with patch.object(
        config_flow.ConfigFlow, "_get_json", side_effect=[[city], streets]
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}, data={"city": "Test"}
        )
        assert result["step_id"] == expected
        if expected == "pick_street_small":
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"street_sym": "__SKIP__"}
            )
            assert result["step_id"] == "calendar"
        with patch.object(PGEApi, "fetch", return_value=[]) as fetch:
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"calendar_entity": "calendar.local"}
            )
            await hass.async_block_till_done()
            assert result["data"]["street_sym"] is None
            fetch.assert_awaited_once_with(city_sym="123", street_sym=None)


@pytest.mark.asyncio
async def test_street_selection_and_no_timer_after_unload(hass):
    city = {
        "citySym": "123",
        "voivodeshipName": "Test",
        "countyName": "Test",
        "cityName": "Test",
    }
    streets = [{"name": f"ul. Testowa {i}", "symUl": str(i)} for i in range(6)]
    with (
        patch.object(
            config_flow.ConfigFlow,
            "_get_json",
            side_effect=[[city], streets, [streets[-1]]],
        ) as lookup,
        patch.object(PGEApi, "fetch", return_value=[PLANNED]) as fetch,
        patch.object(dt_util, "utcnow", return_value=NOW),
        patch(f"{SENSOR}.async_track_point_in_utc_time") as timer,
    ):
        flow = hass.config_entries.flow
        result = await flow.async_init(
            DOMAIN, context={"source": "user"}, data={"city": "Test"}
        )
        assert result["step_id"] == "street"
        result = await flow.async_configure(result["flow_id"], {"street": "Testowa 5"})
        assert result["step_id"] == "calendar"
        result = await flow.async_configure(
            result["flow_id"], {"calendar_entity": "calendar.local"}
        )
        await hass.async_block_till_done()
        assert lookup.await_count == 3
        fetch.assert_awaited_once_with(city_sym="123", street_sym="5")
        assert state(hass).attributes["active"] is False
        await hass.config_entries.async_unload(result["result"].entry_id)
        timer.return_value.assert_called_once()


@pytest.mark.asyncio
async def test_api_timeout_is_reported_by_ha(hass):
    entry = make_entry()
    session = fake_session([PLANNED])
    with patch(f"{COORD}.async_get_clientsession", return_value=session):
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        coord = hass.data[DOMAIN][entry.entry_id]
        session.get.return_value.__aenter__.side_effect = TimeoutError()
        await coord.async_refresh()
        assert state(hass).state == STATE_UNAVAILABLE
        assert "TimeoutError" in str(coord.last_exception)
        assert coord.data["count"] == 1
        session.get.return_value.__aenter__.side_effect = None
        session.get.return_value.__aenter__.return_value.json.return_value = []
        await coord.async_refresh()
        assert state(hass).attributes["type"] == "none"


@pytest.mark.asyncio
async def test_live_calendar_entity_required(hass):
    """The service may exist before the chosen calendar finishes loading."""
    calls = []

    async def create(call):
        calls.append(call.data["summary"])

    hass.services.async_register("calendar", "create_event", create)
    entry = make_entry(calendar=True)
    with patch.object(PGEApi, "fetch", return_value=[PLANNED]) as fetch:
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        assert not calls
        hass.states.async_set("calendar.other", "off")
        for value, attrs in [
            ("unavailable", {}),
            ("unknown", {}),
            ("off", {"restored": True}),
        ]:
            hass.states.async_set("calendar.local", value, attrs)
            await hass.async_block_till_done()
            assert not calls
        hass.states.async_set("calendar.local", "off")
        await hass.async_block_till_done()
        assert calls == ["PGE Wyłączenie: Planowane"]
        fetch.assert_awaited_once()
        hass.states.async_set("calendar.local", "on")
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["revoked", "cleared", "unloaded"])
async def test_pending_work_is_cancelled(hass, reason):
    calls = []

    async def create(call):
        calls.append(call.data)

    hass.services.async_register("calendar", "create_event", create)
    entry = make_entry(calendar=True)
    with patch.object(PGEApi, "fetch", return_value=[PLANNED]) as fetch:
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        if reason == "unloaded":
            await hass.config_entries.async_unload(entry.entry_id)
        else:
            fetch.return_value = (
                [dict(PLANNED, revoked=True)] if reason == "revoked" else []
            )
            await hass.data[DOMAIN][entry.entry_id].async_refresh()
        hass.states.async_set("calendar.local", "off")
        await hass.async_block_till_done()
        assert not calls


@pytest.mark.asyncio
async def test_retry_only_failed_event_without_api_request(hass):
    attempts = []

    async def create(call):
        attempts.append(call.data["summary"])
        if len(attempts) == 1:
            raise HomeAssistantError("Temporary failure")

    hass.states.async_set("calendar.local", "off")
    hass.services.async_register("calendar", "create_event", create)
    entry = make_entry(calendar=True)
    with (
        patch.object(PGEApi, "fetch", return_value=[ACTIVE, PLANNED]) as fetch,
        patch(f"custom_components.{DOMAIN}.calendar_sync.async_call_later") as later,
    ):
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        assert attempts == ["PGE Wyłączenie: Awaria", "PGE Wyłączenie: Planowane"]
        _, delay, wake = later.call_args.args
        assert delay == 30
        wake(NOW)
        await hass.async_block_till_done()
        assert attempts[2:] == ["PGE Wyłączenie: Awaria"]
        fetch.assert_awaited_once()
        later.assert_called_once()
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert len(attempts) == 3


@pytest.mark.asyncio
async def test_service_late_and_refresh_racing_readiness(hass):
    calls = []

    async def create(call):
        calls.append(call.data)

    entry = make_entry(calendar=True)
    hass.states.async_set("calendar.local", "off")
    with patch.object(PGEApi, "fetch", return_value=[PLANNED]):
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        hass.services.async_register("calendar", "other", create)
        await hass.async_block_till_done()
        assert not calls
        hass.services.async_register("calendar", "create_event", create)
        await hass.data[DOMAIN][entry.entry_id].async_refresh()
        await hass.async_block_till_done()
        assert len(calls) == 1


TEST_CITY = {
    "citySym": "123",
    "voivodeshipName": "Test",
    "countyName": "Test",
    "cityName": "Test",
}
TEST_STREETS = [{"name": f"ul. Testowa {i}", "symUl": str(i)} for i in range(6)]


def addressed(outage, street, numbers):
    return dict(
        outage,
        addresses=[
            {
                "teryt": {"citySym": "123", "streetSymUl": street},
                "numbers": numbers,
            }
        ],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "streets", [TEST_STREETS, TimeoutError(), aiohttp.ClientError()]
)
async def test_optional_street_after_long_list_or_lookup_error(hass, streets):
    """Issue #11: no street search should be required, even if Falcon failed."""
    flow = hass.config_entries.flow
    with (
        patch.object(
            config_flow.ConfigFlow, "_get_json", side_effect=[[TEST_CITY], streets]
        ) as lookup,
        patch.object(
            PGEApi,
            "fetch",
            return_value=[
                addressed(ACTIVE, "1", "20"),
                addressed(PLANNED, None, "20, 21"),
            ],
        ) as fetch,
        patch.object(dt_util, "utcnow", return_value=NOW),
        patch(f"{SENSOR}.async_track_point_in_utc_time"),
    ):
        result = await flow.async_init(
            DOMAIN, context={"source": "user"}, data={"city": "Test"}
        )
        assert result["step_id"] == "street"
        result = await flow.async_configure(result["flow_id"], {})
        assert result["step_id"] == "calendar"
        result = await flow.async_configure(
            result["flow_id"],
            {"house_number": "20", "calendar_entity": "calendar.local"},
        )
        await hass.async_block_till_done()
        assert result["result"].unique_id == "123_ALL_20"
        assert result["title"].endswith("Test 20")
        assert lookup.await_count == 2
        fetch.assert_awaited_once_with(city_sym="123", street_sym=None)
        assert state(hass).attributes["type"] == "planned"


async def add_house(hass, house):
    flow = hass.config_entries.flow
    with patch.object(
        config_flow.ConfigFlow,
        "_get_json",
        side_effect=[[TEST_CITY], [TEST_STREETS[1]]],
    ):
        result = await flow.async_init(
            DOMAIN, context={"source": "user"}, data={"city": "Test"}
        )
        result = await flow.async_configure(result["flow_id"], {"street_sym": "1"})
        result = await flow.async_configure(
            result["flow_id"],
            {"house_number": house, "calendar_entity": "calendar.local"},
        )
        await hass.async_block_till_done()
        return result


async def change_house(hass, entry, house):
    flow = hass.config_entries.flow
    result = await flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    assert result["step_id"] == "reconfigure"
    result = await flow.async_configure(
        result["flow_id"], {"house_number": house} if house else {}
    )
    await hass.async_block_till_done()
    return result


@pytest.mark.asyncio
async def test_filter_in_sensor_and_calendar(hass):
    calendar = await setup_local_calendar(hass)
    with (
        patch.object(
            PGEApi,
            "fetch",
            return_value=[
                addressed(ACTIVE, "1", "15, 151"),
                addressed(PLANNED, "1", "15 A, 3/2"),
            ],
        ) as fetch,
        patch.object(dt_util, "utcnow", return_value=NOW),
        patch(f"{SENSOR}.async_track_point_in_utc_time"),
    ):
        bad = await add_house(hass, "1, 2")
        assert bad["errors"] == {"house_number": "invalid_house_number"}
        hass.config_entries.flow.async_abort(bad["flow_id"])
        missing = (await add_house(hass, "1"))["result"]
        assert state(hass).attributes["type"] == "none"
        assert await get_local_events(hass) == []
        matched = (await add_house(hass, " 15 a "))["result"]
        assert matched.unique_id == "123_1_15A"
        assert await get_local_events(hass) == ["PGE Wyłączenie: Planowane"]
        assert (await add_house(hass, "15A"))["reason"] == "already_configured"
        assert (await change_house(hass, missing, "15a"))[
            "reason"
        ] == "already_configured"
        assert missing.unique_id == "123_1_1"
        assert len(hass.states.async_all("sensor")) == 2
        sensors = {
            s.name.split()[-1]: s.attributes["type"]
            for s in hass.states.async_all("sensor")
        }
        assert sensors == {"1": "none", "15A": "planned"}
        assert fetch.await_count == 2
        for call in fetch.await_args_list:
            assert call.kwargs == {"city_sym": "123", "street_sym": "1"}
        # Reconfiguring the same entry adds newly included events only.
        assert (await change_house(hass, matched, "15"))[
            "reason"
        ] == "reconfigure_successful"
        assert (await change_house(hass, matched, "15A"))[
            "reason"
        ] == "reconfigure_successful"
        assert await get_local_events(hass) == [
            "PGE Wyłączenie: Awaria",
            "PGE Wyłączenie: Planowane",
        ]
    await hass.config_entries.async_unload(calendar.entry_id)


@pytest.mark.asyncio
async def test_existing_entry_keeps_its_sensor_when_changing_filter(hass):
    """Upgrade an existing pre-0.2 entry, enable a filter and clear it again."""
    entry = make_entry()
    with (
        patch.object(PGEApi, "fetch", return_value=[addressed(ACTIVE, "456", "22")]),
        patch.object(dt_util, "utcnow", return_value=NOW),
        patch(f"{SENSOR}.async_track_point_in_utc_time"),
    ):
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        original = state(hass).entity_id
        assert state(hass).attributes["active"]
        bad = await change_house(hass, entry, "invalid")
        assert bad["errors"] == {"house_number": "invalid_house_number"}
        hass.config_entries.flow.async_abort(bad["flow_id"])
        assert (await change_house(hass, entry, "2"))[
            "reason"
        ] == "reconfigure_successful"
        assert entry.unique_id == "123_456_2"
        assert entry.title == "Test"  # Keep a custom title.
        assert state(hass).entity_id == original
        assert state(hass).attributes["type"] == "none"
        assert (await change_house(hass, entry, ""))[
            "reason"
        ] == "reconfigure_successful"
        assert entry.unique_id == "123_456"
        assert state(hass).entity_id == original
        assert state(hass).attributes["active"]

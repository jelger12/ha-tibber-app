"""Tests for the Tibber app API client: token reuse and error handling."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.tibber_app.api import (
    TibberAppAuthError,
    TibberAppClient,
    TibberAppConnectionError,
    TibberAppGraphQLError,
    TibberAppRateLimitError,
    token_expiry,
)
from custom_components.tibber_app.const import TOKEN_FALLBACK_LIFETIME

from .conftest import CHARGER_ID, E208_ID, HOME_ID, ZOE_ID, FakeTibber, make_jwt


class Clock:
    """A clock the test can move forward."""

    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now


def make_client(hass: HomeAssistant, clock: Clock | None = None) -> TibberAppClient:
    return TibberAppClient(
        async_get_clientsession(hass), "user@example.com", "secret", now=clock
    )


async def get_status(client: TibberAppClient):
    return await client.async_get_status(HOME_ID, [CHARGER_ID], [ZOE_ID, E208_ID])


def test_token_expiry_reads_exp() -> None:
    exp = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
    assert token_expiry(make_jwt(exp), datetime.now(UTC)) == exp


@pytest.mark.parametrize("token", ["", "abc", "a.!!!.c", "a.e30.c"])
def test_token_expiry_falls_back(token: str) -> None:
    now = datetime(2026, 12, 3, tzinfo=UTC)
    assert token_expiry(token, now) == now + TOKEN_FALLBACK_LIFETIME


async def test_token_is_reused(hass: HomeAssistant, fake_tibber: FakeTibber) -> None:
    client = make_client(hass)
    for _ in range(5):
        await get_status(client)
    assert fake_tibber.logins == 1
    assert fake_tibber.gql_calls == 5


async def test_relogin_before_expiry(hass: HomeAssistant, fake_tibber: FakeTibber) -> None:
    clock = Clock()
    client = make_client(hass, clock)
    await get_status(client)
    clock.now += timedelta(hours=2, minutes=50)
    await get_status(client)
    assert fake_tibber.logins == 1
    clock.now += timedelta(minutes=6)  # within the 5 minute margin
    await get_status(client)
    assert fake_tibber.logins == 2


@pytest.mark.parametrize("style", ["http", "graphql"])
async def test_relogin_when_token_rejected(
    hass: HomeAssistant, fake_tibber: FakeTibber, style: str
) -> None:
    fake_tibber.auth_error_style = style
    client = make_client(hass)
    await get_status(client)
    fake_tibber.revoke_tokens()
    status, _, _ = await get_status(client)
    assert fake_tibber.logins == 2
    assert status.chargers[CHARGER_ID].preferred_vehicle.id == E208_ID


async def test_wrong_password(hass: HomeAssistant, fake_tibber: FakeTibber) -> None:
    fake_tibber.reject_password = True
    with pytest.raises(TibberAppAuthError):
        await get_status(make_client(hass))


async def test_non_auth_graphql_error_is_not_retried(
    hass: HomeAssistant, fake_tibber: FakeTibber
) -> None:
    client = make_client(hass)
    await get_status(client)
    fake_tibber.gql_errors = [
        {"message": "Field missing", "extensions": {"code": "GRAPHQL_VALIDATION_FAILED"}}
    ]
    with pytest.raises(TibberAppGraphQLError, match="Field missing"):
        await get_status(client)
    assert fake_tibber.logins == 1


async def test_rate_limit(hass: HomeAssistant, fake_tibber: FakeTibber) -> None:
    client = make_client(hass)
    await get_status(client)
    fake_tibber.gql_status = 429
    fake_tibber.gql_headers = {"Retry-After": "120"}
    with pytest.raises(TibberAppRateLimitError) as err:
        await get_status(client)
    assert err.value.retry_after == 120
    assert fake_tibber.logins == 1


async def test_server_error(hass: HomeAssistant, fake_tibber: FakeTibber) -> None:
    client = make_client(hass)
    await get_status(client)
    fake_tibber.gql_status = 503
    with pytest.raises(TibberAppConnectionError):
        await get_status(client)


async def test_status_parsing(hass: HomeAssistant, fake_tibber: FakeTibber) -> None:
    status, chargers, vehicles = await get_status(make_client(hass))
    assert chargers == {CHARGER_ID}
    assert vehicles == {ZOE_ID, E208_ID}
    charger = status.chargers[CHARGER_ID]
    assert charger.name == "Laadpunt"
    assert [v.name for v in charger.vehicles] == ["Zoe", "e-208"]
    assert status.vehicles[ZOE_ID].name == "Zoe"
    assert status.vehicles[ZOE_ID].battery_level == 25


async def test_discovery_without_known_ids(
    hass: HomeAssistant, fake_tibber: FakeTibber
) -> None:
    status, chargers, vehicles = await make_client(hass).async_get_status(
        HOME_ID, [], []
    )
    assert status.chargers == {}
    assert chargers == {CHARGER_ID}
    assert vehicles == {ZOE_ID, E208_ID}


async def test_mutations(hass: HomeAssistant, fake_tibber: FakeTibber) -> None:
    client = make_client(hass)
    await client.async_set_preferred_vehicle(HOME_ID, CHARGER_ID, ZOE_ID)
    await client.async_set_battery_level(HOME_ID, ZOE_ID, 40)
    assert fake_tibber.mutations == [
        {
            "homeId": HOME_ID,
            "chargerId": CHARGER_ID,
            "settings": [{"key": "preferredVehicleId", "value": ZOE_ID}],
        },
        {
            "vehicleId": ZOE_ID,
            "homeId": HOME_ID,
            "settings": [{"key": "offline.vehicle.batteryLevel", "value": 40}],
        },
    ]
    assert fake_tibber.logins == 1


async def test_preferred_vehicle_read_from_user_settings(
    hass: HomeAssistant, fake_tibber: FakeTibber
) -> None:
    """The setting counts, also while isPreferred is false (no car connected)."""
    fake_tibber.car_connected = False
    status, _, _ = await get_status(make_client(hass))
    charger = status.chargers[CHARGER_ID]
    assert not any(v.is_preferred for v in charger.vehicles)
    assert charger.preferred_vehicle.id == E208_ID


async def test_no_preferred_vehicle(hass: HomeAssistant, fake_tibber: FakeTibber) -> None:
    fake_tibber.preferred = None
    status, _, _ = await get_status(make_client(hass))
    assert status.chargers[CHARGER_ID].preferred_vehicle is None


async def test_session_state_and_actions(
    hass: HomeAssistant, fake_tibber: FakeTibber
) -> None:
    fake_tibber.connect(ZOE_ID)
    status, _, _ = await get_status(make_client(hass))
    charger = status.chargers[CHARGER_ID]
    assert charger.charging_status == "charging"
    assert charger.session_vehicle.id == ZOE_ID
    assert charger.can_change_session_vehicle
    assert charger.actions == {
        "startCharging": "grpc.vehicle.startCharging:charger-internal:session-1"
    }


async def test_no_session_without_car(
    hass: HomeAssistant, fake_tibber: FakeTibber
) -> None:
    status, _, _ = await get_status(make_client(hass))
    charger = status.chargers[CHARGER_ID]
    assert charger.session_vehicle is None
    assert charger.actions == {}
    assert not charger.can_change_session_vehicle

"""Fixtures and a fake Tibber app backend."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
import json
import re
from typing import Any

import pytest

from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.tibber_app.const import (
    CONF_HOME_ID,
    DOMAIN,
    GQL_URL,
    LOGIN_URL,
)

pytest_plugins = "pytest_homeassistant_custom_component"

HOME_ID = "00000000-0000-4000-8000-000000000001"
CHARGER_ID = "00000000-0000-4000-8000-0000000000c1"
ZOE_ID = "00000000-0000-4000-8000-0000000000a1"
E208_ID = "00000000-0000-4000-8000-0000000000a2"
AUTO_ID = "00000000-0000-0000-0000-000000000000"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading custom integrations in all tests."""
    return


def make_jwt(exp: datetime) -> str:
    """Make an unsigned JWT with an exp claim."""

    def enc(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{enc({'alg': 'RS256'})}.{enc({'exp': int(exp.timestamp())})}.sig"


class FakeTibber:
    """In-memory stand-in for the Tibber app API."""

    def __init__(self, mocker: AiohttpClientMocker) -> None:
        self.mocker = mocker
        self.logins = 0
        self.token_lifetime = timedelta(hours=3)
        self.valid_tokens: set[str] = set()
        self.reject_password = False
        self.login_status: int | None = None
        self.gql_status: int | None = None
        self.gql_headers: dict[str, str] = {}
        self.gql_errors: list[dict[str, Any]] | None = None
        self.auth_error_style = "http"
        self.preferred: str | None = E208_ID
        self.car_connected = False
        # The car of the running session (isPreferred), while connected.
        self.session_vehicle: str | None = None
        self.session_id = 1
        self.smart_session = True
        self.levels = {ZOE_ID: 25, E208_ID: 49}
        self.vehicles = {ZOE_ID: "Zoe", E208_ID: "e-208"}
        self.mutations: list[dict[str, Any]] = []
        self.gql_calls = 0
        mocker.post(LOGIN_URL, side_effect=self._login)
        mocker.post(GQL_URL, side_effect=self._gql)

    def revoke_tokens(self) -> None:
        self.valid_tokens.clear()

    async def _login(self, method, url, data):
        if self.login_status:
            return AiohttpClientMockResponse(method, url, status=self.login_status)
        if self.reject_password or data.get("password") != "secret":
            return AiohttpClientMockResponse(method, url, status=400, json={})
        self.logins += 1
        token = make_jwt(datetime.now(UTC) + self.token_lifetime)
        token += str(self.logins)
        self.valid_tokens.add(token)
        return AiohttpClientMockResponse(
            method, url, json={"token": token, "refreshToken": "r"}
        )

    async def _gql(self, method, url, data):
        self.gql_calls += 1
        headers = self.mocker.mock_calls[-1][3] or {}
        token = headers.get("Authorization", "").removeprefix("Bearer ")
        if token not in self.valid_tokens:
            if self.auth_error_style == "http":
                return AiohttpClientMockResponse(method, url, status=401, json={})
            return AiohttpClientMockResponse(
                method,
                url,
                json={
                    "errors": [
                        {"message": "nope", "extensions": {"code": "UNAUTHENTICATED"}}
                    ]
                },
            )
        if self.gql_status:
            return AiohttpClientMockResponse(
                method, url, status=self.gql_status, headers=self.gql_headers
            )
        if self.gql_errors:
            return AiohttpClientMockResponse(
                method, url, json={"errors": self.gql_errors}
            )
        query: str = data["query"]
        variables: dict[str, Any] = data.get("variables") or {}
        if "homes { id }" in query:
            return self._ok(method, url, {"me": {"homes": [{"id": HOME_ID}]}})
        if "SetVehicleChargerSettings" in query:
            key = variables["settings"][0]["key"]
            value = variables["settings"][0]["value"]
            if key == "selectPreferredVehicle" and self.car_connected:
                self.mutations.append(variables)
                self.session_vehicle = value
                self.session_id += 1
                return self._ok(method, url, {"me": {"home": {}}})
            if key == "action" and self.car_connected and value in self._actions():
                self.mutations.append(variables)
                if "enableSmartCharging" in value:
                    self.smart_session = True
                elif "startCharging" in value:
                    self.smart_session = False
                self.session_id += 1
                return self._ok(method, url, {"me": {"home": {}}})
            if key != "preferredVehicleId":
                # What the real API answers for an unknown setting key.
                return AiohttpClientMockResponse(
                    method,
                    url,
                    json={
                        "errors": [
                            {
                                "message": 'Unexpected error in "mutateVehicleChargerSettings"',
                                "extensions": {"code": "INTERNAL_SERVER_ERROR"},
                            }
                        ]
                    },
                )
            self.mutations.append(variables)
            self.preferred = variables["settings"][0]["value"]
            return self._ok(
                method,
                url,
                {"me": {"home": {"setVehicleChargerSettings": {"__typename": "VehicleCharger"}}}},
            )
        if "SetVehicleSettings" in query:
            self.mutations.append(variables)
            self.levels[variables["vehicleId"]] = variables["settings"][0]["value"]
            return self._ok(
                method, url, {"me": {"setVehicleSettings": {"__typename": "Vehicle"}}}
            )
        if "query Status" in query:
            return self._ok(method, url, self._status(query))
        raise AssertionError(f"Unexpected query: {query}")

    def _status(self, query: str) -> dict[str, Any]:
        gizmos = [
            {"id": "price", "title": "", "type": "PRICE"},
            {"id": CHARGER_ID, "title": "Laadpunt", "type": "EV_CHARGER"},
        ] + [
            {"id": vid, "title": name, "type": "ELECTRIC_VEHICLE"}
            for vid, name in self.vehicles.items()
        ]
        home: dict[str, Any] = {"gizmos": gizmos}
        me: dict[str, Any] = {"home": home}
        for alias, cid in re.findall(r'(c\d+): vehicleCharger\(id: "([^"]+)"\)', query):
            assert cid == CHARGER_ID
            home[alias] = {
                # Like the real API: isPreferred only follows the setting
                # while a car is connected; the setting itself is in
                # userSettings.
                "chargingStatus": "charging" if self.car_connected else "disconnected",
                "actionButtons": [{"action": a} for a in self._actions()],
                "vehicles": [
                    {
                        "id": vid,
                        "name": name,
                        "isPreferred": self.car_connected
                        and vid == self.session_vehicle,
                    }
                    for vid, name in self.vehicles.items()
                ],
                "userSettings": [
                    {"key": "isCableLockPermanent", "value": True},
                    {"key": "preferredVehicleId", "value": self.preferred},
                    {"key": "maxCurrentCharger", "value": 16},
                ],
            }
        for alias, vid in re.findall(r'(v\d+): vehicle\(id: "([^"]+)"\)', query):
            me[alias] = {"battery": {"level": self.levels.get(vid)}}
        return {"me": me}

    def connect(self, vehicle_id: str) -> None:
        """Plug a car in: Tibber puts the session on that car."""
        self.car_connected = True
        self.session_vehicle = vehicle_id

    def _actions(self) -> list[str]:
        if not self.car_connected:
            return []
        suffix = f":charger-internal:session-{self.session_id}"
        names = ["startCharging"] if self.smart_session else [
            "stopCharging",
            "enableSmartCharging",
        ]
        return [f"grpc.vehicle.{n}{suffix}" for n in names] + ["selectPreferredVehicle"]

    @staticmethod
    def _ok(method, url, data):
        return AiohttpClientMockResponse(method, url, json={"data": data})


@pytest.fixture
def fake_tibber(aioclient_mock: AiohttpClientMocker) -> FakeTibber:
    """Return the fake Tibber backend."""
    return FakeTibber(aioclient_mock)


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """Return a config entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Tibber app",
        unique_id=HOME_ID,
        data={
            CONF_EMAIL: "user@example.com",
            CONF_PASSWORD: "secret",
            CONF_HOME_ID: HOME_ID,
        },
    )

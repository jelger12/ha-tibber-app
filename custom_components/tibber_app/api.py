"""Client for the (unofficial) GraphQL API behind the Tibber app.

This is the API the Tibber mobile app and app.tibber.com use. It is not
documented by Tibber and may change without notice. The client keeps one
access token in memory and reuses it until shortly before it expires,
so it logs in with the password only every few hours.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
from dataclasses import dataclass, field
from collections.abc import Callable
from datetime import UTC, datetime
import json
import logging
from typing import Any

import aiohttp

from .const import (
    ACTION_PREFIX,
    ACTION_SELECT_SESSION_VEHICLE,
    AUTO_SELECT_VEHICLE_ID,
    CHARGING_STATUS_DISCONNECTED,
    GIZMO_ELECTRIC_VEHICLE,
    GIZMO_EV_CHARGER,
    GQL_URL,
    LOGIN_URL,
    SETTING_BATTERY_LEVEL,
    SETTING_ACTION,
    SETTING_PREFERRED_VEHICLE,
    SETTING_SELECT_SESSION_VEHICLE,
    TOKEN_EXPIRY_MARGIN,
    TOKEN_FALLBACK_LIFETIME,
)

_LOGGER = logging.getLogger(__name__)

USER_AGENT = "HomeAssistant-tibber_app/0.2.0"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)
AUTH_ERROR_CODES = {"UNAUTHENTICATED", "UNAUTHORIZED", "FORBIDDEN"}


class TibberAppError(Exception):
    """Base error for the Tibber app API."""


class TibberAppConnectionError(TibberAppError):
    """The API could not be reached or answered with a server error."""


class TibberAppRateLimitError(TibberAppError):
    """The API answered 429 Too Many Requests."""

    def __init__(self, retry_after: float | None) -> None:
        super().__init__(
            "Rate limited by Tibber"
            + (f", retry after {retry_after:.0f} s" if retry_after else "")
        )
        self.retry_after = retry_after


class TibberAppAuthError(TibberAppError):
    """The credentials were rejected."""


class TibberAppGraphQLError(TibberAppError):
    """The API answered with GraphQL errors."""

    def __init__(self, errors: list[dict[str, Any]]) -> None:
        messages = "; ".join(str(e.get("message", e)) for e in errors)
        super().__init__(messages or "GraphQL error")
        self.errors = errors

    @property
    def is_auth_error(self) -> bool:
        """Return True if any of the errors is an authentication error."""
        return any(
            (e.get("extensions") or {}).get("code") in AUTH_ERROR_CODES
            for e in self.errors
        )


@dataclass(frozen=True, slots=True)
class ChargerVehicle:
    """A vehicle as listed on a charger."""

    id: str
    name: str
    is_preferred: bool


@dataclass(slots=True)
class Charger:
    """An EV charger known to Tibber."""

    id: str
    name: str
    vehicles: list[ChargerVehicle] = field(default_factory=list)
    preferred_vehicle_id: str | None = None
    charging_status: str | None = None
    # Session actions Tibber offers now, by name ("startCharging"), with
    # the full action text to send back.
    actions: dict[str, str] = field(default_factory=dict)
    can_change_session_vehicle: bool = False

    @property
    def session_vehicle(self) -> ChargerVehicle | None:
        """Return the car of the running charging session, if any.

        Tibber marks it with isPreferred. It can differ from the
        preferredVehicleId setting, which only applies to new sessions.
        """
        if self.charging_status in (None, CHARGING_STATUS_DISCONNECTED):
            return None
        return next((v for v in self.vehicles if v.is_preferred), None)

    @property
    def preferred_vehicle(self) -> ChargerVehicle | None:
        """Return the vehicle set as "car to charge" on this charger.

        This is the stored preferredVehicleId user setting. The per-vehicle
        isPreferred flag is not used: it stays false while no car is
        connected, even when a vehicle is set.
        """
        return next(
            (v for v in self.vehicles if v.id == self.preferred_vehicle_id), None
        )

    @property
    def auto_select(self) -> bool:
        """Return True if Tibber detects the car itself on this charger."""
        return self.preferred_vehicle_id == AUTO_SELECT_VEHICLE_ID


@dataclass(slots=True)
class Vehicle:
    """An electric vehicle known to Tibber."""

    id: str
    name: str
    battery_level: int | None = None


@dataclass(slots=True)
class HomeStatus:
    """Chargers and vehicles of one home."""

    chargers: dict[str, Charger] = field(default_factory=dict)
    vehicles: dict[str, Vehicle] = field(default_factory=dict)


def token_expiry(token: str, now: datetime) -> datetime:
    """Return when a JWT access token expires, read from its exp claim.

    The signature is not verified: the token is only used as a bearer
    token, and exp only decides when to log in again.
    """
    try:
        payload_b64 = token.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        return datetime.fromtimestamp(int(payload["exp"]), UTC)
    except (IndexError, KeyError, TypeError, ValueError, binascii.Error):
        return now + TOKEN_FALLBACK_LIFETIME


def _retry_after(response: aiohttp.ClientResponse) -> float | None:
    try:
        return float(response.headers["Retry-After"])
    except (KeyError, ValueError):
        return None


def _quote(value: str) -> str:
    """Quote a string for use as a GraphQL literal."""
    return json.dumps(value)


class TibberAppClient:
    """Talks to the Tibber app API with one reusable access token."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        """Initialise the client."""
        self._session = session
        self._email = email
        self._password = password
        self._token: str | None = None
        self._token_expires: datetime | None = None
        self._lock = asyncio.Lock()
        self._now = now or (lambda: datetime.now(UTC))
        self.login_count = 0

    @property
    def token_valid(self) -> bool:
        """Return True if a token is held and not about to expire."""
        return (
            self._token is not None
            and self._token_expires is not None
            and self._now() < self._token_expires - TOKEN_EXPIRY_MARGIN
        )

    def invalidate_token(self) -> None:
        """Forget the current token, so the next call logs in again."""
        self._token = None
        self._token_expires = None

    async def _login(self) -> str:
        """Log in with e-mail and password and store the access token."""
        _LOGGER.debug("Logging in to the Tibber app API")
        try:
            async with self._session.post(
                LOGIN_URL,
                json={"email": self._email, "password": self._password},
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                timeout=REQUEST_TIMEOUT,
            ) as response:
                if response.status in (400, 401, 403):
                    raise TibberAppAuthError("Tibber rejected the e-mail or password")
                if response.status == 429:
                    raise TibberAppRateLimitError(_retry_after(response))
                if response.status >= 400:
                    raise TibberAppConnectionError(
                        f"Login failed with HTTP {response.status}"
                    )
                body = await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise TibberAppConnectionError(f"Login failed: {err}") from err

        token = body.get("token") if isinstance(body, dict) else None
        if not token:
            raise TibberAppAuthError("Tibber returned no token")
        self._token = token
        self._token_expires = token_expiry(token, self._now())
        self.login_count += 1
        _LOGGER.debug("Logged in, token valid until %s", self._token_expires)
        return token

    async def _get_token(self) -> str:
        async with self._lock:
            if self.token_valid:
                assert self._token is not None
                return self._token
            return await self._login()

    async def _post(self, token: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Send one GraphQL request. Raises TibberAppAuthError on HTTP 401."""
        try:
            async with self._session.post(
                GQL_URL,
                json=payload,
                headers={
                    "Authorization": f"Bearer {token}",
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json",
                },
                timeout=REQUEST_TIMEOUT,
            ) as response:
                if response.status == 401:
                    raise TibberAppAuthError("Access token rejected")
                if response.status == 429:
                    raise TibberAppRateLimitError(_retry_after(response))
                if response.status >= 500:
                    raise TibberAppConnectionError(
                        f"Tibber answered HTTP {response.status}"
                    )
                body = await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise TibberAppConnectionError(f"Request failed: {err}") from err

        if not isinstance(body, dict):
            raise TibberAppConnectionError("Unexpected response from Tibber")
        if body.get("errors"):
            raise TibberAppGraphQLError(body["errors"])
        if response.status >= 400:
            raise TibberAppConnectionError(f"Tibber answered HTTP {response.status}")
        return body.get("data") or {}

    async def query(
        self, query: str, variables: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Run a GraphQL query or mutation, logging in again once if needed."""
        payload: dict[str, Any] = {"query": query, "variables": variables or {}}
        token = await self._get_token()
        try:
            return await self._post(token, payload)
        except (TibberAppAuthError, TibberAppGraphQLError) as err:
            if isinstance(err, TibberAppGraphQLError) and not err.is_auth_error:
                raise
            _LOGGER.debug("Token rejected, logging in again")
            async with self._lock:
                if self._token == token:
                    self.invalidate_token()
            token = await self._get_token()
            return await self._post(token, payload)

    async def async_validate(self) -> list[str]:
        """Log in and return the ids of the homes on the account."""
        data = await self.query("{ me { homes { id } } }")
        homes = (data.get("me") or {}).get("homes") or []
        return [home["id"] for home in homes if home.get("id")]

    async def async_get_status(
        self,
        home_id: str,
        charger_ids: list[str],
        vehicle_ids: list[str],
    ) -> tuple[HomeStatus, set[str], set[str]]:
        """Read chargers, vehicles and their settings in one request.

        Returns the status for the given ids plus the charger and vehicle
        ids Tibber currently lists for the home, so the caller can notice
        added or removed devices.
        """
        charger_parts = " ".join(
            f"c{i}: vehicleCharger(id: {_quote(cid)}) "
            "{ chargingStatus actionButtons { action } "
            "vehicles { id name isPreferred } userSettings { key value } }"
            for i, cid in enumerate(charger_ids)
        )
        vehicle_parts = " ".join(
            f"v{i}: vehicle(id: {_quote(vid)}) {{ battery {{ level }} }}"
            for i, vid in enumerate(vehicle_ids)
        )
        query = (
            "query Status($homeId: String!) { me { "
            "home(id: $homeId) { gizmos { ... on Gizmo { id title type } } "
            f"{charger_parts} }} {vehicle_parts} }} }}"
        )
        data = await self.query(query, {"homeId": home_id})
        me = data.get("me") or {}
        home = me.get("home") or {}

        names: dict[str, str] = {}
        listed_chargers: set[str] = set()
        listed_vehicles: set[str] = set()
        for gizmo in home.get("gizmos") or []:
            if not gizmo or not gizmo.get("id"):
                continue
            if gizmo.get("type") == GIZMO_EV_CHARGER:
                listed_chargers.add(gizmo["id"])
            elif gizmo.get("type") == GIZMO_ELECTRIC_VEHICLE:
                listed_vehicles.add(gizmo["id"])
            else:
                continue
            names[gizmo["id"]] = gizmo.get("title") or gizmo["id"]

        status = HomeStatus()
        for i, cid in enumerate(charger_ids):
            node = home.get(f"c{i}")
            if node is None:
                continue
            settings = {
                s["key"]: s.get("value")
                for s in node.get("userSettings") or []
                if s and s.get("key")
            }
            preferred = settings.get(SETTING_PREFERRED_VEHICLE)
            actions: dict[str, str] = {}
            can_change = False
            for button in node.get("actionButtons") or []:
                action = (button or {}).get("action")
                if not isinstance(action, str):
                    continue
                if action == ACTION_SELECT_SESSION_VEHICLE:
                    can_change = True
                elif action.startswith(ACTION_PREFIX):
                    name = action.removeprefix(ACTION_PREFIX).split(":", 1)[0]
                    actions[name] = action
            status.chargers[cid] = Charger(
                id=cid,
                name=names.get(cid, cid),
                preferred_vehicle_id=preferred if isinstance(preferred, str) else None,
                charging_status=node.get("chargingStatus"),
                actions=actions,
                can_change_session_vehicle=can_change,
                vehicles=[
                    ChargerVehicle(
                        id=v["id"],
                        name=v.get("name") or names.get(v["id"], v["id"]),
                        is_preferred=bool(v.get("isPreferred")),
                    )
                    for v in node.get("vehicles") or []
                    if v and v.get("id")
                ],
            )
        for i, vid in enumerate(vehicle_ids):
            node = me.get(f"v{i}")
            if node is None:
                continue
            level = (node.get("battery") or {}).get("level")
            status.vehicles[vid] = Vehicle(
                id=vid,
                name=names.get(vid, vid),
                battery_level=int(level) if isinstance(level, (int, float)) else None,
            )
        return status, listed_chargers, listed_vehicles

    async def _set_charger_setting(
        self, home_id: str, charger_id: str, key: str, value: Any
    ) -> None:
        await self.query(
            "mutation SetVehicleChargerSettings($homeId: String!, "
            "$chargerId: String!, $settings: [SettingsItemInput!]) { me { "
            "home(id: $homeId) { setVehicleChargerSettings(id: $chargerId, "
            "homeId: $homeId, settings: $settings) { __typename } } } }",
            {
                "homeId": home_id,
                "chargerId": charger_id,
                "settings": [{"key": key, "value": value}],
            },
        )

    async def async_set_preferred_vehicle(
        self,
        home_id: str,
        charger_id: str,
        vehicle_id: str,
        *,
        switch_session: bool = False,
    ) -> None:
        """Set which vehicle Tibber charges on a charger.

        Pass AUTO_SELECT_VEHICLE_ID to let Tibber detect the car itself.
        preferredVehicleId only applies from the next session. With
        switch_session, the running session is moved to the car as well,
        the way the app's "Change car" does it; Tibber then starts a new
        session for that car. Only do that while Tibber offers "Change car",
        it rejects the key without a session.
        """
        await self._set_charger_setting(
            home_id, charger_id, SETTING_PREFERRED_VEHICLE, vehicle_id
        )
        if switch_session and vehicle_id != AUTO_SELECT_VEHICLE_ID:
            await self._set_charger_setting(
                home_id, charger_id, SETTING_SELECT_SESSION_VEHICLE, vehicle_id
            )

    async def async_run_charger_action(
        self, home_id: str, charger_id: str, action: str
    ) -> None:
        """Run a session action Tibber offered, like "Charge right away"."""
        await self._set_charger_setting(home_id, charger_id, SETTING_ACTION, action)

    async def async_set_battery_level(
        self, home_id: str, vehicle_id: str, level: int
    ) -> None:
        """Set the battery level Tibber assumes for a vehicle."""
        await self.query(
            "mutation SetVehicleSettings($vehicleId: String!, $homeId: String!, "
            "$settings: [SettingsItemInput!]) { me { "
            "setVehicleSettings(id: $vehicleId, homeId: $homeId, "
            "settings: $settings) { __typename } } }",
            {
                "vehicleId": vehicle_id,
                "homeId": home_id,
                "settings": [{"key": SETTING_BATTERY_LEVEL, "value": level}],
            },
        )


__all__ = [
    "Charger",
    "ChargerVehicle",
    "HomeStatus",
    "TibberAppAuthError",
    "TibberAppClient",
    "TibberAppConnectionError",
    "TibberAppError",
    "TibberAppGraphQLError",
    "TibberAppRateLimitError",
    "Vehicle",
    "token_expiry",
]

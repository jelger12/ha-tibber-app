"""Tibber app: smart-charging settings from the (unofficial) Tibber app API."""

from __future__ import annotations

import re

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.typing import ConfigType

from .api import TibberAppClient, TibberAppError, TibberAppGraphQLError
from .const import DOMAIN
from .coordinator import TibberAppConfigEntry, TibberAppCoordinator

PLATFORMS: list[Platform] = [
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_DEBUG_QUERY = "debug_query"
ATTR_CONFIG_ENTRY = "config_entry"
ATTR_QUERY = "query"
ATTR_VARIABLES = "variables"

# Read-only: the debug action refuses anything that is not a query.
_MUTATION_RE = re.compile(r"(^|[\s{}])mutation[\s({]", re.IGNORECASE)

DEBUG_QUERY_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
        vol.Required(ATTR_QUERY): cv.string,
        vol.Optional(ATTR_VARIABLES, default={}): dict,
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the debug action."""

    async def _debug_query(call: ServiceCall) -> ServiceResponse:
        query: str = call.data[ATTR_QUERY]
        if _MUTATION_RE.search(query):
            raise ServiceValidationError(
                "Deze diagnose-actie voert alleen queries uit, geen mutaties."
            )
        entries = [
            e
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.state is ConfigEntryState.LOADED
            and call.data.get(ATTR_CONFIG_ENTRY) in (None, e.entry_id)
        ]
        if not entries:
            raise ServiceValidationError("Geen geladen Tibber app-integratie gevonden.")
        coordinator: TibberAppCoordinator = entries[0].runtime_data
        try:
            data = await coordinator.client.query(query, call.data[ATTR_VARIABLES])
        except TibberAppGraphQLError as err:
            return {"errors": err.errors}
        except TibberAppError as err:
            raise HomeAssistantError(f"Tibber: {err}") from err
        return {"data": data}

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_DEBUG_QUERY,
        _debug_query,
        schema=DEBUG_QUERY_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: TibberAppConfigEntry) -> bool:
    """Set up Tibber app from a config entry."""
    client = TibberAppClient(
        async_get_clientsession(hass),
        entry.data[CONF_EMAIL],
        entry.data[CONF_PASSWORD],
    )
    coordinator = TibberAppCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: TibberAppConfigEntry) -> None:
    """Reload after the options changed."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: TibberAppConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

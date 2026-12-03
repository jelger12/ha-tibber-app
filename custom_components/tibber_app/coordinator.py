"""Coordinator that polls the Tibber app API."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    HomeStatus,
    TibberAppAuthError,
    TibberAppClient,
    TibberAppError,
    TibberAppRateLimitError,
)
from .const import (
    CONF_HOME_ID,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

type TibberAppConfigEntry = ConfigEntry[TibberAppCoordinator]


class TibberAppCoordinator(DataUpdateCoordinator[HomeStatus]):
    """Reads the selected vehicle per charger and the battery level per vehicle."""

    config_entry: TibberAppConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TibberAppConfigEntry,
        client: TibberAppClient,
    ) -> None:
        """Initialise the coordinator."""
        minutes = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=minutes),
        )
        self.client = client
        self.home_id: str = entry.data[CONF_HOME_ID]
        self._charger_ids: list[str] = []
        self._vehicle_ids: list[str] = []

    async def _async_update_data(self) -> HomeStatus:
        try:
            status, chargers, vehicles = await self.client.async_get_status(
                self.home_id, self._charger_ids, self._vehicle_ids
            )
            if chargers != set(self._charger_ids) or vehicles != set(
                self._vehicle_ids
            ):
                # First run, or devices were added or removed in the app:
                # ask again for the ids Tibber lists now.
                self._charger_ids = sorted(chargers)
                self._vehicle_ids = sorted(vehicles)
                status, _, _ = await self.client.async_get_status(
                    self.home_id, self._charger_ids, self._vehicle_ids
                )
        except TibberAppAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except TibberAppRateLimitError as err:
            raise UpdateFailed(
                str(err), retry_after=err.retry_after
            ) from err
        except TibberAppError as err:
            raise UpdateFailed(str(err)) from err
        return status

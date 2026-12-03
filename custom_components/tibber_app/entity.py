"""Base entity for Tibber app."""

from __future__ import annotations

from collections.abc import Awaitable
import logging

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import TibberAppError, TibberAppGraphQLError
from .const import DOMAIN
from .coordinator import TibberAppCoordinator

_LOGGER = logging.getLogger(__name__)


class TibberAppEntity(CoordinatorEntity[TibberAppCoordinator]):
    """An entity for one Tibber device (a charger or a vehicle)."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: TibberAppCoordinator,
        device_id: str,
        device_name: str,
        model: str,
        key: str,
    ) -> None:
        """Initialise the entity."""
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=device_name,
            manufacturer="Tibber",
            model=model,
        )

    async def _async_call(self, call: Awaitable[None], action: str) -> None:
        """Run a write call, then read the state back from Tibber."""
        try:
            await call
        except TibberAppError as err:
            if isinstance(err, TibberAppGraphQLError):
                # Keep the full GraphQL errors (path, extensions) for diagnosis.
                _LOGGER.warning("Tibber: %s mislukt: %s", action, err.errors)
            raise HomeAssistantError(f"Tibber: {action} mislukt: {err}") from err
        finally:
            await self.coordinator.async_request_refresh()

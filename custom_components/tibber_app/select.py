"""Select entity: the vehicle Tibber charges on a charger."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Charger
from .coordinator import TibberAppConfigEntry, TibberAppCoordinator
from .entity import TibberAppEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TibberAppConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a select per charger, also for chargers added later."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        new = [
            TibberPreferredVehicleSelect(coordinator, charger)
            for charger in coordinator.data.chargers.values()
            if charger.id not in known
        ]
        known.update(entity.charger_id for entity in new)
        if new:
            async_add_entities(new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class TibberPreferredVehicleSelect(TibberAppEntity, SelectEntity):
    """The "Op te laden auto" setting of a charger."""

    def __init__(self, coordinator: TibberAppCoordinator, charger: Charger) -> None:
        """Initialise the select."""
        super().__init__(
            coordinator, charger.id, charger.name, "Laadpunt", "preferred_vehicle"
        )
        self.charger_id = charger.id

    @property
    def _charger(self) -> Charger | None:
        return self.coordinator.data.chargers.get(self.charger_id)

    @property
    def available(self) -> bool:
        """Return True if Tibber still lists the charger."""
        return super().available and self._charger is not None

    @property
    def options(self) -> list[str]:
        """Return the names of the vehicles on this charger."""
        charger = self._charger
        return [v.name for v in charger.vehicles] if charger else []

    @property
    def current_option(self) -> str | None:
        """Return the vehicle Tibber charges on this charger."""
        charger = self._charger
        preferred = charger.preferred_vehicle if charger else None
        return preferred.name if preferred else None

    async def async_select_option(self, option: str) -> None:
        """Make Tibber charge another vehicle on this charger."""
        charger = self._charger
        vehicle = next(
            (v for v in charger.vehicles if v.name == option), None
        ) if charger else None
        if vehicle is None:
            raise ServiceValidationError(f"Onbekende auto: {option}")
        await self._async_call(
            self.coordinator.client.async_set_preferred_vehicle(
                self.coordinator.home_id, self.charger_id, vehicle.id
            ),
            "auto kiezen",
        )

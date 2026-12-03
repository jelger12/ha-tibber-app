"""Number entity: the battery level Tibber assumes for a vehicle."""

from __future__ import annotations

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberMode,
)
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Vehicle
from .coordinator import TibberAppConfigEntry, TibberAppCoordinator
from .entity import TibberAppEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TibberAppConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a number per vehicle, also for vehicles added later."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        new = [
            TibberBatteryLevelNumber(coordinator, vehicle)
            for vehicle in coordinator.data.vehicles.values()
            if vehicle.id not in known
        ]
        known.update(entity.vehicle_id for entity in new)
        if new:
            async_add_entities(new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class TibberBatteryLevelNumber(TibberAppEntity, NumberEntity):
    """The battery level Tibber plans smart charging with.

    Every change makes Tibber build a new charging plan, so it is only
    written when the user or an automation sets it.
    """

    _attr_device_class = NumberDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: TibberAppCoordinator, vehicle: Vehicle) -> None:
        """Initialise the number."""
        super().__init__(coordinator, vehicle.id, vehicle.name, "Auto", "battery_level")
        self.vehicle_id = vehicle.id

    @property
    def _vehicle(self) -> Vehicle | None:
        return self.coordinator.data.vehicles.get(self.vehicle_id)

    @property
    def available(self) -> bool:
        """Return True if Tibber still lists the vehicle."""
        return super().available and self._vehicle is not None

    @property
    def native_value(self) -> int | None:
        """Return the battery level Tibber has for the vehicle."""
        vehicle = self._vehicle
        return vehicle.battery_level if vehicle else None

    async def async_set_native_value(self, value: float) -> None:
        """Send a new battery level to Tibber."""
        await self._async_call(
            self.coordinator.client.async_set_battery_level(
                self.coordinator.home_id, self.vehicle_id, round(value)
            ),
            "accustand zetten",
        )

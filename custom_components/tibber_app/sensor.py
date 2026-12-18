"""Sensor entity: the car of the running charging session."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Charger
from .coordinator import TibberAppConfigEntry, TibberAppCoordinator
from .entity import TibberAppEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TibberAppConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a sensor per charger, also for chargers added later."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        new = [
            TibberSessionVehicleSensor(coordinator, charger)
            for charger in coordinator.data.chargers.values()
            if charger.id not in known
        ]
        known.update(entity.charger_id for entity in new)
        if new:
            async_add_entities(new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class TibberSessionVehicleSensor(TibberAppEntity, SensorEntity):
    """The car Tibber has on the running session of a charger.

    This is what Tibber charges now. The select is what it will pick for
    the next session; the two can differ until Tibber switches the session.
    """

    def __init__(self, coordinator: TibberAppCoordinator, charger: Charger) -> None:
        """Initialise the sensor."""
        super().__init__(
            coordinator, charger.id, charger.name, "Laadpunt", "session_vehicle"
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
    def native_value(self) -> str | None:
        """Return the car of the session, or None without a session."""
        charger = self._charger
        vehicle = charger.session_vehicle if charger else None
        return vehicle.name if vehicle else None

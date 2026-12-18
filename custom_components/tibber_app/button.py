"""Button entities: the session buttons Tibber offers on a charger."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Charger
from .const import (
    ACTION_ENABLE_SMART_CHARGING,
    ACTION_START_CHARGING,
    ACTION_STOP_CHARGING,
)
from .coordinator import TibberAppConfigEntry, TibberAppCoordinator
from .entity import TibberAppEntity

PARALLEL_UPDATES = 1

# Translation key per Tibber action name.
BUTTONS: dict[str, str] = {
    ACTION_START_CHARGING: "start_charging",
    ACTION_ENABLE_SMART_CHARGING: "enable_smart_charging",
    ACTION_STOP_CHARGING: "stop_charging",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TibberAppConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the session buttons per charger, also for chargers added later."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        new = [
            TibberChargerActionButton(coordinator, charger, action, key)
            for charger in coordinator.data.chargers.values()
            if charger.id not in known
            for action, key in BUTTONS.items()
        ]
        known.update(entity.charger_id for entity in new)
        if new:
            async_add_entities(new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class TibberChargerActionButton(TibberAppEntity, ButtonEntity):
    """A session button, available only while Tibber offers it.

    Tibber sends the buttons with the charger state, each with an action
    text tied to the running session; pressing sends that text back.
    """

    def __init__(
        self,
        coordinator: TibberAppCoordinator,
        charger: Charger,
        action: str,
        key: str,
    ) -> None:
        """Initialise the button."""
        super().__init__(coordinator, charger.id, charger.name, "Laadpunt", key)
        self.charger_id = charger.id
        self._action = action

    @property
    def _action_text(self) -> str | None:
        charger = self.coordinator.data.chargers.get(self.charger_id)
        return charger.actions.get(self._action) if charger else None

    @property
    def available(self) -> bool:
        """Return True while Tibber offers this action."""
        return super().available and self._action_text is not None

    async def async_press(self) -> None:
        """Send the action to Tibber."""
        action = self._action_text
        if action is None:
            raise ServiceValidationError("Tibber biedt deze knop nu niet aan.")
        await self._async_call(
            self.coordinator.client.async_run_charger_action(
                self.coordinator.home_id, self.charger_id, action
            ),
            "knop uitvoeren",
        )

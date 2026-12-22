"""Tests for setup, the entities and the coordinator."""

from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.tibber_app.const import CONF_SCAN_INTERVAL

from .conftest import AUTO_ID, CHARGER_ID, E208_ID, ZOE_ID, FakeTibber

SELECT = "select.laadpunt_vehicle_to_charge"
ZOE_NUMBER = "number.zoe_smart_charging_battery_level"
E208_NUMBER = "number.e_208_smart_charging_battery_level"


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_setup_creates_entities(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED

    state = hass.states.get(SELECT)
    assert state.state == "e-208"
    assert state.attributes["options"] == ["Zoe", "e-208", "Automatische selectie"]
    assert hass.states.get(ZOE_NUMBER).state == "25"
    assert hass.states.get(E208_NUMBER).state == "49"

    registry = er.async_get(hass)
    assert registry.async_get(SELECT).unique_id == f"{CHARGER_ID}_preferred_vehicle"
    assert registry.async_get(ZOE_NUMBER).unique_id == f"{ZOE_ID}_battery_level"
    assert fake_tibber.logins == 1


async def test_select_option(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    await hass.services.async_call(
        "select", "select_option", {"entity_id": SELECT, "option": "Zoe"}, blocking=True
    )
    await hass.async_block_till_done()
    assert fake_tibber.mutations[-1]["settings"] == [
        {"key": "preferredVehicleId", "value": ZOE_ID}
    ]
    assert hass.states.get(SELECT).state == "Zoe"


async def test_select_unknown_option(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    entity = hass.data["entity_components"]["select"].get_entity(SELECT)
    with pytest.raises(ServiceValidationError):
        await entity.async_select_option("Tesla")
    assert fake_tibber.mutations == []


async def test_select_auto_selection(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": SELECT, "option": "Automatische selectie"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert fake_tibber.mutations[-1]["settings"] == [
        {"key": "preferredVehicleId", "value": AUTO_ID}
    ]
    assert hass.states.get(SELECT).state == "Automatische selectie"


async def test_auto_selection_set_in_app(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    fake_tibber.preferred = AUTO_ID
    await setup(hass, config_entry)
    assert hass.states.get(SELECT).state == "Automatische selectie"


async def test_outside_change_is_logged(
    hass: HomeAssistant,
    fake_tibber: FakeTibber,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await setup(hass, config_entry)
    fake_tibber.preferred = AUTO_ID
    freezer.tick(timedelta(minutes=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert "buiten Home Assistant gewijzigd: e-208 -> Automatische selectie" in caplog.text


async def test_own_change_is_not_logged(
    hass: HomeAssistant,
    fake_tibber: FakeTibber,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await setup(hass, config_entry)
    await hass.services.async_call(
        "select", "select_option", {"entity_id": SELECT, "option": "Zoe"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(SELECT).state == "Zoe"
    assert "buiten Home Assistant" not in caplog.text


async def test_set_battery_level(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    await hass.services.async_call(
        "number", "set_value", {"entity_id": ZOE_NUMBER, "value": 40}, blocking=True
    )
    await hass.async_block_till_done()
    assert fake_tibber.mutations[-1] == {
        "vehicleId": ZOE_ID,
        "homeId": config_entry.data["home_id"],
        "settings": [{"key": "offline.vehicle.batteryLevel", "value": 40}],
    }
    assert hass.states.get(ZOE_NUMBER).state == "40"
    assert fake_tibber.logins == 1


async def test_failed_write_raises(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    fake_tibber.gql_errors = [{"message": "boom", "extensions": {"code": "X"}}]
    with pytest.raises(HomeAssistantError, match="boom"):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": ZOE_NUMBER, "value": 40}, blocking=True
        )


async def test_readback_picks_up_app_changes(
    hass: HomeAssistant,
    fake_tibber: FakeTibber,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, config_entry)
    fake_tibber.preferred = ZOE_ID
    fake_tibber.levels[ZOE_ID] = 60
    freezer.tick(timedelta(minutes=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(SELECT).state == "Zoe"
    assert hass.states.get(ZOE_NUMBER).state == "60"
    assert fake_tibber.logins == 1


async def test_new_vehicle_is_added(
    hass: HomeAssistant,
    fake_tibber: FakeTibber,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, config_entry)
    fake_tibber.vehicles["11111111-2222-3333-4444-555555555555"] = "Leaf"
    freezer.tick(timedelta(minutes=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("number.leaf_smart_charging_battery_level") is not None
    assert "Leaf" in hass.states.get(SELECT).attributes["options"]


async def test_password_change_starts_reauth(
    hass: HomeAssistant,
    fake_tibber: FakeTibber,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, config_entry)
    fake_tibber.revoke_tokens()
    fake_tibber.reject_password = True
    freezer.tick(timedelta(minutes=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == "reauth" for f in flows)


async def test_scan_interval_option(
    hass: HomeAssistant,
    fake_tibber: FakeTibber,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = MockConfigEntry(
        domain="tibber_app",
        unique_id="x",
        data={"email": "user@example.com", "password": "secret", "home_id": "h"},
        options={CONF_SCAN_INTERVAL: 60},
    )
    await setup(hass, entry)
    calls = fake_tibber.gql_calls
    freezer.tick(timedelta(minutes=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert fake_tibber.gql_calls == calls
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert fake_tibber.gql_calls == calls + 1


async def test_unload(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_retries_when_tibber_is_down(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    fake_tibber.login_status = 503
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


SESSION_SENSOR = "sensor.laadpunt_vehicle_in_session"
START_BUTTON = "button.laadpunt_charge_right_away"
SMART_BUTTON = "button.laadpunt_turn_on_smart_charging"
STOP_BUTTON = "button.laadpunt_stop_charging"


async def test_session_vehicle_sensor(
    hass: HomeAssistant,
    fake_tibber: FakeTibber,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, config_entry)
    assert hass.states.get(SESSION_SENSOR).state == "unknown"
    fake_tibber.connect(ZOE_ID)
    freezer.tick(timedelta(minutes=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    # The session can be on another car than the select (e-208).
    assert hass.states.get(SESSION_SENSOR).state == "Zoe"
    assert hass.states.get(SELECT).state == "e-208"


async def test_select_without_session_sets_preference_only(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    await hass.services.async_call(
        "select", "select_option", {"entity_id": SELECT, "option": "Zoe"}, blocking=True
    )
    keys = [m["settings"][0]["key"] for m in fake_tibber.mutations]
    assert keys == ["preferredVehicleId"]


async def test_select_during_session_switches_session(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    fake_tibber.connect(E208_ID)
    await setup(hass, config_entry)
    assert hass.states.get(SESSION_SENSOR).state == "e-208"
    await hass.services.async_call(
        "select", "select_option", {"entity_id": SELECT, "option": "Zoe"}, blocking=True
    )
    await hass.async_block_till_done()
    assert [m["settings"][0] for m in fake_tibber.mutations] == [
        {"key": "preferredVehicleId", "value": ZOE_ID},
        {"key": "selectPreferredVehicle", "value": ZOE_ID},
    ]
    assert hass.states.get(SESSION_SENSOR).state == "Zoe"
    assert hass.states.get(SELECT).state == "Zoe"


async def test_select_right_after_plug_in_switches_session(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    # Plugged in after the last poll: HA still thinks nothing is connected.
    fake_tibber.connect(E208_ID)
    await hass.services.async_call(
        "select", "select_option", {"entity_id": SELECT, "option": "Zoe"}, blocking=True
    )
    await hass.async_block_till_done()
    keys = [m["settings"][0]["key"] for m in fake_tibber.mutations]
    assert keys == ["preferredVehicleId", "selectPreferredVehicle"]
    assert hass.states.get(SESSION_SENSOR).state == "Zoe"


async def test_auto_selection_does_not_switch_session(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    fake_tibber.connect(E208_ID)
    await setup(hass, config_entry)
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": SELECT, "option": "Automatische selectie"},
        blocking=True,
    )
    keys = [m["settings"][0]["key"] for m in fake_tibber.mutations]
    assert keys == ["preferredVehicleId"]


async def test_buttons_follow_what_tibber_offers(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    for button in (START_BUTTON, SMART_BUTTON, STOP_BUTTON):
        assert hass.states.get(button).state == "unavailable"

    fake_tibber.connect(ZOE_ID)
    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    # A smart session offers only "Charge right away".
    assert hass.states.get(START_BUTTON).state != "unavailable"
    assert hass.states.get(SMART_BUTTON).state == "unavailable"

    await hass.services.async_call(
        "button", "press", {"entity_id": START_BUTTON}, blocking=True
    )
    await hass.async_block_till_done()
    assert fake_tibber.mutations[-1]["settings"] == [
        {"key": "action", "value": "grpc.vehicle.startCharging:charger-internal:session-1"}
    ]
    # Now charging without optimisation: smart charging can be turned back on.
    assert hass.states.get(START_BUTTON).state == "unavailable"
    assert hass.states.get(SMART_BUTTON).state != "unavailable"
    assert hass.states.get(STOP_BUTTON).state != "unavailable"


async def test_unavailable_button_press_is_refused(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    entity = hass.data["entity_components"]["button"].get_entity(START_BUTTON)
    with pytest.raises(ServiceValidationError):
        await entity.async_press()
    assert fake_tibber.mutations == []

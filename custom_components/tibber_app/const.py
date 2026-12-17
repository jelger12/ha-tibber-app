"""Constants for the Tibber app integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "tibber_app"

CONF_HOME_ID: Final = "home_id"
CONF_SCAN_INTERVAL: Final = "scan_interval"

DEFAULT_SCAN_INTERVAL_MINUTES: Final = 15
MIN_SCAN_INTERVAL_MINUTES: Final = 5
MAX_SCAN_INTERVAL_MINUTES: Final = 240

LOGIN_URL: Final = "https://app.tibber.com/login.credentials"
GQL_URL: Final = "https://app.tibber.com/v4/gql"

# Re-login this long before the access token expires.
TOKEN_EXPIRY_MARGIN: Final = timedelta(minutes=5)
# Fallback token lifetime when the JWT carries no readable exp claim.
TOKEN_FALLBACK_LIFETIME: Final = timedelta(hours=1)

GIZMO_EV_CHARGER: Final = "EV_CHARGER"
GIZMO_ELECTRIC_VEHICLE: Final = "ELECTRIC_VEHICLE"

SETTING_PREFERRED_VEHICLE: Final = "preferredVehicleId"
SETTING_BATTERY_LEVEL: Final = "offline.vehicle.batteryLevel"

# preferredVehicleId holds this nil UUID when "Automatische selectie" is
# chosen in the app: Tibber then detects the car itself.
AUTO_SELECT_VEHICLE_ID: Final = "00000000-0000-0000-0000-000000000000"
AUTO_SELECT_OPTION: Final = "Automatische selectie"

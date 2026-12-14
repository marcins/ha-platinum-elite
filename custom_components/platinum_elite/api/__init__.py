"""Protocol client for Platinum Elite controllers (no Home Assistant imports)."""

from __future__ import annotations

from .auth import (
    AwsCredentials,
    authorize_device,
    create_user,
    get_aws_credentials,
    login,
)
from .client import Credentials, PlatinumEliteClient
from .connection import PlatinumEliteConnection, is_terminal_auth_error
from .exceptions import (
    AuthError,
    CannotConnect,
    PairingError,
    PlatinumEliteError,
    SubscriptionRefused,
)
from .models import AirCon, Favourite, System, Zone
from .mqtt import build_mqtt_client, presign_iot_url
from .state import ShadowState

__all__ = [
    "AirCon",
    "Favourite",
    "PlatinumEliteConnection",
    "ShadowState",
    "System",
    "Zone",
    "is_terminal_auth_error",
    "AuthError",
    "AwsCredentials",
    "CannotConnect",
    "Credentials",
    "PairingError",
    "PlatinumEliteClient",
    "PlatinumEliteError",
    "SubscriptionRefused",
    "authorize_device",
    "build_mqtt_client",
    "create_user",
    "get_aws_credentials",
    "login",
    "presign_iot_url",
]

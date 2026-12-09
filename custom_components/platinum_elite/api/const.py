"""Identifiers, endpoints and topic helpers for the Platinum Elite cloud."""

from __future__ import annotations

REGION = "ap-southeast-2"
USER_POOL_ID = "ap-southeast-2_aER3nWWfc"
USER_POOL_CLIENT_ID = "14hn3i7d3f8pdrm88fj45op5d7"  # public client, no secret
IDENTITY_POOL_ID = "ap-southeast-2:dd5ce0f5-183e-4db2-8233-f6b7940a3f5b"
IDENTITY_LOGINS_KEY = f"cognito-idp.{REGION}.amazonaws.com/{USER_POOL_ID}"

COGNITO_IDENTITY_URL = f"https://cognito-identity.{REGION}.amazonaws.com/"
COGNITO_IDENTITY_CONTENT_TYPE = "application/x-amz-json-1.1"
TARGET_GET_ID = "AWSCognitoIdentityService.GetId"
TARGET_GET_CREDENTIALS = "AWSCognitoIdentityService.GetCredentialsForIdentity"

AUTHORIZE_URL = f"https://f8q3pdb1gb.execute-api.{REGION}.amazonaws.com/dev/auth"
AUTHORIZE_SERVICE = "execute-api"

MQTT_HOST = f"a2bfe64qqwklvp-ats.iot.{REGION}.amazonaws.com"
MQTT_PATH = "/mqtt"
MQTT_PORT = 443
MQTT_SERVICE = "iotdevicegateway"

PAIR_TIMEOUT = 30.0
REQUEST_TIMEOUT = 15.0

SHADOW_NAMES = ("system", "zones", "ac", "timers")

TOPIC_PAIR = "ada/mobile/pair"
TOPIC_TABLET = "ada/mobile/tablet"

DEVICE_INFO = {
    "name": "Home Assistant",
    "manufacturer": "Home Assistant",
    "os": "Home Assistant",
    "model": "Home Assistant",
    "version": "1.0",
}


def mqtt_client_id(username: str) -> str:
    """MQTT client identifier for a Cognito username."""
    return f"mobile_{username}"


def pair_response_topic(username: str, code: str) -> str:
    return f"ada/mobile/pair/{username}/{code}/res"


def tablet_response_topic(username: str) -> str:
    return f"ada/mobile/{mqtt_client_id(username)}/tablet/res"


def unpair_topic(username: str) -> str:
    return f"ada/mobile/{mqtt_client_id(username)}/device/unpair"


def mobile_wildcard_topic(username: str) -> str:
    return f"ada/mobile/{mqtt_client_id(username)}/#"


def shadow_topic(thing: str, name: str, suffix: str) -> str:
    """Topic for a named shadow, e.g. suffix ``get`` or ``update/accepted``."""
    return f"$aws/things/{thing}/shadow/name/{name}/{suffix}"


def shadow_topics(thing: str, name: str) -> list[str]:
    """The response/notification topics we subscribe to for one shadow."""
    return [
        shadow_topic(thing, name, suffix)
        for suffix in (
            "get/accepted",
            "get/rejected",
            "update/accepted",
            "update/documents",
        )
    ]

"""Identifiers, endpoints and topic helpers for the Platinum Elite cloud."""

from __future__ import annotations

import hashlib
import re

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
TOPIC_UNPAIR = "ada/mobile/device/unpair"

DEVICE_INFO = {
    "name": "Home Assistant",
    "manufacturer": "Home Assistant",
    "os": "Home Assistant",
    "model": "Home Assistant",
    "version": "1.0",
}


# Values that end up inside MQTT topics. Anything with a topic separator or
# wildcard would address a different topic, so it is refused outright.
_USERNAME_RE = re.compile(r"[^/+#\s\x00]{1,128}")
# AWS IoT thing names: https://docs.aws.amazon.com/iot/latest/apireference/API_CreateThing.html
_THING_NAME_RE = re.compile(r"[a-zA-Z0-9:_-]{1,128}")
_SERIAL_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_CODE_RE = re.compile(r"\d{6}")


def is_legacy_identity(username: str, password: str) -> bool:
    """True for identities whose username starts with half the password.

    Versions before 0.2.0 generated identities this way. The username
    appears in topics and on the tablet, so such identities are replaced
    when the integration pairs again.
    """
    return len(password) >= 16 and username.startswith(password[:16])


def log_username(username: str) -> str:
    """A stable stand-in for a username in logs.

    Usernames made by older versions (and by the vendor app) start with
    the first half of the password, so they never go into logs as-is.
    """
    digest = hashlib.sha256(username.encode()).hexdigest()[:8]
    return f"<user:{digest}>"


def is_valid_username(value: object) -> bool:
    return isinstance(value, str) and _USERNAME_RE.fullmatch(value) is not None


def is_valid_thing_name(value: object) -> bool:
    return isinstance(value, str) and _THING_NAME_RE.fullmatch(value) is not None


def is_valid_serial(value: object) -> bool:
    return isinstance(value, str) and _SERIAL_RE.fullmatch(value) is not None


def is_valid_code(value: object) -> bool:
    return isinstance(value, str) and _CODE_RE.fullmatch(value) is not None


def _username(value: str) -> str:
    if not is_valid_username(value):
        raise ValueError("Username is not safe to use in an MQTT topic")
    return value


def _thing(value: str) -> str:
    if not is_valid_thing_name(value):
        raise ValueError("Thing name is not a valid AWS IoT thing name")
    return value


def mqtt_client_id(username: str) -> str:
    """MQTT client identifier for a Cognito username."""
    return f"mobile_{_username(username)}"


def pair_response_topic(username: str, code: str) -> str:
    if not is_valid_code(code):
        raise ValueError("Pairing code must be 6 digits")
    return f"ada/mobile/pair/{_username(username)}/{code}/res"


def tablet_response_topic(username: str) -> str:
    return f"ada/mobile/{mqtt_client_id(username)}/tablet/res"


def unpair_topic(username: str) -> str:
    return f"ada/mobile/{mqtt_client_id(username)}/device/unpair"


def mobile_wildcard_topic(username: str) -> str:
    return f"ada/mobile/{mqtt_client_id(username)}/#"


def shadow_topic(thing: str, name: str, suffix: str) -> str:
    """Topic for a named shadow, e.g. suffix ``get`` or ``update/accepted``."""
    return f"$aws/things/{_thing(thing)}/shadow/name/{name}/{suffix}"


def shadow_topics(
    thing: str, name: str, *, include_documents: bool = False
) -> list[str]:
    """The response/notification topics we subscribe to for one shadow.

    ``update/documents`` (full before/after documents) is only useful for
    inspecting traffic, so the integration leaves it out.
    """
    suffixes = ["get/accepted", "get/rejected", "update/accepted"]
    if include_documents:
        suffixes.append("update/documents")
    return [shadow_topic(thing, name, suffix) for suffix in suffixes]

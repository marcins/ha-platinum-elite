"""Cognito sign-up/login, identity credentials and device authorisation."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import aiohttp
from botocore import UNSIGNED
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.config import Config
from botocore.credentials import Credentials
from botocore.exceptions import BotoCoreError, ClientError
from pycognito import Cognito

from .const import (
    AUTHORIZE_SERVICE,
    AUTHORIZE_URL,
    COGNITO_IDENTITY_CONTENT_TYPE,
    COGNITO_IDENTITY_URL,
    IDENTITY_LOGINS_KEY,
    IDENTITY_POOL_ID,
    REGION,
    TARGET_GET_CREDENTIALS,
    TARGET_GET_ID,
    USER_POOL_CLIENT_ID,
    USER_POOL_ID,
    log_username,
)
from .exceptions import AuthError, CannotConnect

_LOGGER = logging.getLogger(__name__)

# The user pool and app client need no AWS credentials for sign-up / SRP login.
_UNSIGNED_CONFIG = Config(signature_version=UNSIGNED)

# Fixed AWS endpoints: never follow redirects (they would carry the token or
# signature elsewhere), and bound each call.
_HTTP_TIMEOUT = aiohttp.ClientTimeout(total=30)


def _is_transient(status: int) -> bool:
    return status == 429 or status >= 500


async def _error_type(resp: aiohttp.ClientResponse) -> str:
    """The AWS ``__type`` of an error response, without echoing the body."""
    try:
        body = await resp.json(content_type=None)
    except ValueError, aiohttp.ClientError:
        return "unknown"
    err_type = body.get("__type") if isinstance(body, dict) else None
    # e.g. "com.amazon...#NotAuthorizedException" -> "NotAuthorizedException"
    return str(err_type).rsplit("#", 1)[-1][:100] if err_type else "unknown"


@dataclass(slots=True)
class AwsCredentials:
    """Temporary AWS credentials from the Cognito identity pool."""

    access_key_id: str
    secret_key: str
    session_token: str
    expiration: datetime
    identity_id: str

    def to_botocore(self) -> Credentials:
        return Credentials(self.access_key_id, self.secret_key, self.session_token)

    @property
    def expired(self) -> bool:
        return datetime.now(UTC) >= self.expiration


def _cognito(username: str | None = None) -> Cognito:
    return Cognito(
        USER_POOL_ID,
        USER_POOL_CLIENT_ID,
        user_pool_region=REGION,
        username=username,
        botocore_config=_UNSIGNED_CONFIG,
    )


def _generate_credentials() -> tuple[str, str]:
    """Random throwaway identity in the original app's format.

    The app derives both from one MD5 of the time and a weak PRNG, and puts
    half of the password in the username. Here they are independent values
    from ``secrets``, keeping the same shapes the user pool already accepts:
    ``<16 hex>_<epoch ms>`` and 32 lowercase hex characters.
    """
    username = f"{secrets.token_hex(8)}_{int(time.time() * 1000)}"
    password = secrets.token_hex(16)
    return username, password


def _register(username: str, password: str) -> None:
    # No attributes. The pool auto-confirms, so no confirmation step is needed.
    _cognito().register(username, password)


def _authenticate(username: str, password: str) -> str:
    user = _cognito(username)
    user.authenticate(password=password)  # USER_SRP_AUTH
    return str(user.id_token)


async def create_user() -> tuple[str, str]:
    """Sign up a new random user; returns ``(username, password)``."""
    username, password = _generate_credentials()
    _LOGGER.debug("Creating Cognito user %s", log_username(username))
    try:
        await asyncio.to_thread(_register, username, password)
    except (ClientError, BotoCoreError) as err:
        raise AuthError(f"Sign-up failed: {err}") from err
    return username, password


async def login(username: str, password: str) -> str:
    """SRP login; returns the Cognito ID token."""
    _LOGGER.debug("Logging in as %s", log_username(username))
    try:
        return await asyncio.to_thread(_authenticate, username, password)
    except (ClientError, BotoCoreError, ValueError) as err:
        raise AuthError(f"Login failed: {err}") from err
    except Exception as err:  # pycognito raises various exception types
        raise AuthError(f"Login failed: {err}") from err


async def _identity_call(
    session: aiohttp.ClientSession, target: str, body: dict
) -> dict:
    headers = {"Content-Type": COGNITO_IDENTITY_CONTENT_TYPE, "X-Amz-Target": target}
    try:
        async with session.post(
            COGNITO_IDENTITY_URL,
            json=body,
            headers=headers,
            allow_redirects=False,
            timeout=_HTTP_TIMEOUT,
        ) as resp:
            if resp.status != 200:
                msg = f"{target} failed: HTTP {resp.status} ({await _error_type(resp)})"
                if _is_transient(resp.status):
                    raise CannotConnect(msg)
                raise AuthError(msg)
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CannotConnect(f"{target} request error: {err!r}") from err
    except ValueError as err:
        raise AuthError(f"{target} returned invalid JSON") from err
    if not isinstance(data, dict):
        raise AuthError(f"{target} returned an unexpected response")
    return data


async def get_aws_credentials(
    session: aiohttp.ClientSession, id_token: str
) -> AwsCredentials:
    """Exchange the ID token for identity id + temporary AWS credentials."""
    logins = {IDENTITY_LOGINS_KEY: id_token}
    got_id = await _identity_call(
        session, TARGET_GET_ID, {"IdentityPoolId": IDENTITY_POOL_ID, "Logins": logins}
    )
    identity_id = got_id["IdentityId"]
    _LOGGER.debug("Got identity id %s", identity_id)
    got = await _identity_call(
        session,
        TARGET_GET_CREDENTIALS,
        {"IdentityId": identity_id, "Logins": logins},
    )
    creds = got.get("Credentials")
    if not creds:
        raise AuthError("Missing Credentials in GetCredentialsForIdentity response")
    return AwsCredentials(
        access_key_id=creds["AccessKeyId"],
        secret_key=creds["SecretKey"],
        session_token=creds["SessionToken"],
        # Expiration is epoch seconds (float) in the JSON protocol.
        expiration=datetime.fromtimestamp(float(creds["Expiration"]), UTC),
        identity_id=got.get("IdentityId", identity_id),
    )


async def authorize_device(
    session: aiohttp.ClientSession, creds: AwsCredentials
) -> None:
    """Call the vendor API (SigV4, execute-api) that authorises this identity."""
    request = AWSRequest(method="GET", url=AUTHORIZE_URL)
    SigV4Auth(creds.to_botocore(), AUTHORIZE_SERVICE, REGION).add_auth(request)
    headers = dict(request.headers.items())
    try:
        async with session.get(
            AUTHORIZE_URL,
            headers=headers,
            allow_redirects=False,
            timeout=_HTTP_TIMEOUT,
        ) as resp:
            _LOGGER.debug("authorize_device: HTTP %s", resp.status)
            if 200 <= resp.status < 300:
                return
            msg = f"Device authorisation failed: HTTP {resp.status}"
            if _is_transient(resp.status):
                raise CannotConnect(msg)
            raise AuthError(msg)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CannotConnect(f"Device authorisation request error: {err!r}") from err

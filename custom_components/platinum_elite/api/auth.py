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
)
from .exceptions import AuthError

_LOGGER = logging.getLogger(__name__)

# The user pool and app client need no AWS credentials for sign-up / SRP login.
_UNSIGNED_CONFIG = Config(signature_version=UNSIGNED)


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
    _LOGGER.debug("Creating Cognito user %s", username)
    try:
        await asyncio.to_thread(_register, username, password)
    except (ClientError, BotoCoreError) as err:
        raise AuthError(f"Sign-up failed: {err}") from err
    return username, password


async def login(username: str, password: str) -> str:
    """SRP login; returns the Cognito ID token."""
    _LOGGER.debug("Logging in as %s", username)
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
            COGNITO_IDENTITY_URL, json=body, headers=headers
        ) as resp:
            text = await resp.text()
            if resp.status != 200:
                raise AuthError(f"{target} failed: HTTP {resp.status}: {text}")
            return await resp.json(content_type=None)
    except aiohttp.ClientError as err:
        raise AuthError(f"{target} request error: {err}") from err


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
        async with session.get(AUTHORIZE_URL, headers=headers) as resp:
            body = await resp.text()
            _LOGGER.debug("authorize_device: HTTP %s: %s", resp.status, body)
            if resp.status in (401, 403):
                raise AuthError(f"Device authorisation rejected: HTTP {resp.status}")
    except aiohttp.ClientError as err:
        raise AuthError(f"Device authorisation request error: {err}") from err

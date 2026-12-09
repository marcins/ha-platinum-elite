"""Long-running connection manager: connect, subscribe, reconnect with backoff."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import ssl
import time
from collections.abc import Callable
from typing import Any

import aiohttp
from botocore.exceptions import ClientError

from .client import Credentials, PlatinumEliteClient
from .exceptions import AuthError, CannotConnect
from .state import ShadowState

_LOGGER = logging.getLogger(__name__)

BACKOFF_INITIAL = 5.0
BACKOFF_MAX = 300.0
STABLE_AFTER = 60.0

# Cognito error codes that mean the stored credentials are no good any more.
_TERMINAL_COGNITO_CODES = frozenset(
    {
        "NotAuthorizedException",
        "UserNotFoundException",
        "UserNotConfirmedException",
        "PasswordResetRequiredException",
    }
)


def is_terminal_auth_error(err: AuthError) -> bool:
    """True when retrying cannot help (bad password, user deleted).

    ``AuthError`` also wraps transient failures such as network errors during
    login, which must be retried instead.
    """
    cause = err.__cause__
    if isinstance(cause, ClientError):
        return cause.response.get("Error", {}).get("Code") in _TERMINAL_COGNITO_CODES
    return False


class PlatinumEliteConnection:
    """Keeps one MQTT connection alive and a cache of the shadow state."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        credentials: Credentials,
        *,
        ssl_context: ssl.SSLContext | None = None,
        on_state: Callable[[str], None] | None = None,
        on_available: Callable[[bool], None] | None = None,
        on_unpair: Callable[[], None] | None = None,
        on_auth_error: Callable[[AuthError], None] | None = None,
    ) -> None:
        self._session = session
        self.credentials = credentials
        self._ssl_context = ssl_context
        self.on_state = on_state
        self.on_available = on_available
        self.on_unpair = on_unpair
        self.on_auth_error = on_auth_error
        self.state = ShadowState()
        self.available = False
        self._client: PlatinumEliteClient | None = None
        self._task: asyncio.Task[None] | None = None
        self._unpaired = asyncio.Event()
        self._connected_at: float | None = None

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        """Start the reconnect loop (no-op if already running)."""
        if self._task is None or self._task.done():
            self._unpaired.clear()
            self._task = asyncio.create_task(self._run(), name="platinum_elite_conn")

    async def stop(self) -> None:
        """Stop the loop and close the connection."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._set_available(False)

    # -- commands ----------------------------------------------------------

    def _require_client(self) -> PlatinumEliteClient:
        if self._client is None or not self.available:
            raise CannotConnect("Not connected to the Platinum Elite cloud")
        return self._client

    async def set_system(self, **fields: Any) -> None:
        await self._require_client().set_system(**fields)

    async def set_ac(self, **fields: Any) -> None:
        await self._require_client().set_ac(**fields)

    async def set_zone(self, zone_id: int, **fields: Any) -> None:
        await self._require_client().set_zone(zone_id, **fields)

    async def refresh(self) -> None:
        await self._require_client().refresh()

    # -- internals ---------------------------------------------------------

    def _set_available(self, available: bool) -> None:
        if self.available == available:
            return
        self.available = available
        if self.on_available is not None:
            self.on_available(available)

    def _handle_message(self, topic: str, payload: Any) -> None:
        name = self.state.apply(topic, payload)
        if name is not None and self.on_state is not None:
            self.on_state(name)

    def _handle_unpair(self, payload: Any) -> None:
        thing = self.credentials.thing_name
        if isinstance(payload, dict):
            target = payload.get("tabletName") or payload.get("tabletThing")
            if target and thing and target != thing:
                return
        _LOGGER.warning("Tablet %s removed this integration", thing)
        self._unpaired.set()

    async def _session_once(self) -> None:
        """One connection attempt; returns when the connection ends."""
        client = PlatinumEliteClient(
            self._session, self.credentials, ssl_context=self._ssl_context
        )
        client.on_unpair = self._handle_unpair
        try:
            await client.connect()
            await client.subscribe_shadows(self._handle_message, request_initial=False)
            await client.refresh()
            self._connected_at = time.monotonic()
            self._client = client
            self._set_available(True)
            closed = asyncio.ensure_future(client.wait_closed())
            unpaired = asyncio.ensure_future(self._unpaired.wait())
            try:
                await asyncio.wait(
                    {closed, unpaired}, return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                closed.cancel()
                unpaired.cancel()
        finally:
            self._client = None
            self._set_available(False)
            with contextlib.suppress(Exception):
                await client.disconnect()

    async def _run(self) -> None:
        backoff = BACKOFF_INITIAL
        while True:
            self._connected_at = None
            try:
                await self._session_once()
            except asyncio.CancelledError:
                raise
            except AuthError as err:
                if is_terminal_auth_error(err):
                    _LOGGER.error("Authentication failed: %s", err)
                    if self.on_auth_error is not None:
                        self.on_auth_error(err)
                    return
                _LOGGER.warning("Login problem, will retry: %s", err)
            except Exception as err:
                _LOGGER.warning("Connection error, will retry: %s", err)
            else:
                _LOGGER.warning("Connection closed, will retry")

            if self._unpaired.is_set():
                if self.on_unpair is not None:
                    self.on_unpair()
                return

            if (
                self._connected_at is not None
                and time.monotonic() - self._connected_at > STABLE_AFTER
            ):
                backoff = BACKOFF_INITIAL
            _LOGGER.debug("Reconnecting in %.0f s", backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX)

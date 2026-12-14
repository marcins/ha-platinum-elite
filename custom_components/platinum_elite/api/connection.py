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
import aiomqtt
from botocore.exceptions import ClientError

from .client import Credentials, PlatinumEliteClient
from .const import REQUEST_TIMEOUT, SHADOW_NAMES
from .exceptions import (
    AuthError,
    CannotConnect,
    InvalidShadow,
    PlatinumEliteError,
    StaleShadow,
)
from .models import validate_reported
from .state import ShadowState, parse_shadow_topic

_LOGGER = logging.getLogger(__name__)

BACKOFF_INITIAL = 5.0
BACKOFF_MAX = 300.0
STABLE_AFTER = 60.0
# How long a new session may take to receive every shadow before giving up.
FRESH_TIMEOUT = REQUEST_TIMEOUT
# The pairing check on connect is advisory, so it must not hold up setup.
TABLET_LIST_TIMEOUT = 5.0
# Re-fetching one shadow after invalid data: each attempt waits this long
# for a valid reply, and after RECOVERY_ATTEMPTS the session is dropped so
# the reconnect loop (with its backoff) takes over.
RECOVERY_TIMEOUT = REQUEST_TIMEOUT
RECOVERY_ATTEMPTS = 3
RECOVERY_DELAY = 2.0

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


def _rejected_shadow(topic: str) -> str | None:
    """The shadow name for a ``get/rejected`` topic, else ``None``."""
    parts = topic.split("/")
    if len(parts) >= 3 and parts[-2:] == ["get", "rejected"]:
        name = parts[-3]
        if name in SHADOW_NAMES:
            return name
    return None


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
        # Shadows received and validated in full during the current session.
        # The connection is only available while this covers every shadow.
        self._fresh: set[str] = set()
        self._fresh_ready = asyncio.Event()
        self._established = False
        # One recovery task per shadow, and the reply each one is waiting for.
        self._recovering: dict[str, asyncio.Task[None]] = {}
        self._pending: dict[str, asyncio.Future[bool]] = {}
        self._session_failed = asyncio.Event()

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

    def _handler_for(self, client: PlatinumEliteClient) -> Callable[[str, Any], None]:
        """Message handler that ignores anything from an earlier session."""

        def handle(topic: str, payload: Any) -> None:
            if client is self._client:
                self._handle_message(topic, payload)

        return handle

    def _handle_message(self, topic: str, payload: Any) -> None:
        rejected = _rejected_shadow(topic)
        if rejected is not None:
            _LOGGER.debug("The tablet's %s shadow could not be fetched", rejected)
            self._resolve(rejected, ok=False)
            return
        parsed = parse_shadow_topic(topic)
        is_get = parsed is not None and parsed[1] == "get/accepted"
        try:
            name = self.state.apply(topic, payload, validate=validate_reported)
        except StaleShadow as err:
            # A snapshot taken before an update we already applied. If we
            # still need a full copy of this shadow, ask for a newer one.
            _LOGGER.debug("Ignoring outdated %s snapshot", err.name)
            self._resolve(err.name, ok=False)
            if err.name not in self._fresh:
                self._mark_stale(err.name)
            return
        except InvalidShadow as err:
            _LOGGER.warning(
                "Ignoring invalid %s data from the tablet (%s); re-fetching it",
                err.name,
                type(err.__cause__).__name__,
            )
            if is_get:
                self._resolve(err.name, ok=False)
            self._mark_stale(err.name)
            return
        if name is None:
            return
        if is_get:
            self._fresh.add(name)
            self._resolve(name, ok=True)
            self._promote_if_fresh()
        if self.on_state is not None:
            self.on_state(name)

    def _promote_if_fresh(self) -> None:
        """Available once every shadow is fresh in an established session."""
        if self._fresh.issuperset(SHADOW_NAMES):
            self._fresh_ready.set()
            if self._established and self._client is not None:
                self._set_available(True)

    def _resolve(self, name: str, *, ok: bool) -> None:
        fut = self._pending.get(name)
        if fut is not None and not fut.done():
            fut.set_result(ok)

    def _mark_stale(self, name: str) -> None:
        """Our copy of ``name`` missed an update: go unavailable and re-fetch."""
        self._fresh.discard(name)
        self._fresh_ready.clear()
        self._set_available(False)
        client = self._client
        if client is None or name in self._recovering:
            # An existing recovery keeps going; invalid replies to it count
            # as failed attempts instead of starting more requests.
            return
        task = asyncio.create_task(self._recover(client, name))
        self._recovering[name] = task
        task.add_done_callback(lambda _: self._recovering.pop(name, None))

    async def _recover(self, client: PlatinumEliteClient, name: str) -> None:
        """Re-fetch ``name`` a bounded number of times, then give up the session."""
        for attempt in range(RECOVERY_ATTEMPTS):
            if attempt:
                await asyncio.sleep(RECOVERY_DELAY * attempt)
            fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
            self._pending[name] = fut
            try:
                await client.request_shadow(name)
                async with asyncio.timeout(RECOVERY_TIMEOUT):
                    if await fut:
                        return
            except TimeoutError:
                pass
            except (PlatinumEliteError, aiomqtt.MqttError) as err:
                # The connection itself failed; the session loop handles it.
                _LOGGER.debug("Could not re-fetch %s: %s", name, err)
                return
            finally:
                if self._pending.get(name) is fut:
                    del self._pending[name]
            _LOGGER.debug("Re-fetching %s failed (attempt %d)", name, attempt + 1)
        _LOGGER.warning(
            "Could not get valid %s data from the tablet; reconnecting", name
        )
        self._session_failed.set()

    def _report_removed(self) -> None:
        _LOGGER.warning("The tablet no longer lists this integration as paired")
        self._unpaired.set()

    async def _tablet_not_listed(self, client: PlatinumEliteClient) -> bool:
        """True only when the vendor answers and our tablet is not listed."""
        try:
            tablets = await client.list_tablets(wait=TABLET_LIST_TIMEOUT)
        except PlatinumEliteError as err:
            _LOGGER.debug("Could not list paired tablets: %s", err)
            return False
        return self.credentials.thing_name not in tablets

    def _handle_unpair(self, payload: Any) -> None:
        """Stop only for a removal that names our tablet exactly.

        The tablet's message carries ``tabletName`` (``docs/protocol.md`` §5),
        so a malformed or targetless message is ignored rather than treated as
        removal.
        """
        thing = self.credentials.thing_name
        target = (
            payload.get("tabletName") or payload.get("tabletThing")
            if isinstance(payload, dict)
            else None
        )
        if not thing or not isinstance(target, str) or target != thing:
            _LOGGER.debug("Ignoring unpair message that does not name our tablet")
            return
        _LOGGER.warning("The tablet removed this integration")
        self._unpaired.set()

    async def _session_once(self) -> None:
        """One connection attempt; returns when the connection ends."""
        client = PlatinumEliteClient(
            self._session, self.credentials, ssl_context=self._ssl_context
        )
        client.on_unpair = self._handle_unpair
        # Each session starts unavailable, whatever is cached from the last
        # one, and is promoted only once every shadow has arrived fresh.
        self._fresh.clear()
        self._fresh_ready.clear()
        self._established = False
        self._session_failed.clear()
        self.state.reset_versions()
        try:
            await client.connect()
            self._client = client
            # The tablet's unpair message only reaches a running connection.
            # If it removed us while we were offline, login still works but
            # the broker drops the connection on the first shadow request.
            # The vendor's tablet list tells us before that happens.
            not_listed = await self._tablet_not_listed(client)
            try:
                await client.subscribe_shadows(
                    self._handler_for(client), request_initial=False
                )
                await client.refresh()
            except CannotConnect, aiomqtt.MqttError:
                # A refused shadow subscription, or a drop while asking for
                # the tablet's state, is the same second signal as below.
                if not_listed:
                    self._report_removed()
                    return
                raise
            closed = asyncio.ensure_future(client.wait_closed())
            unpaired = asyncio.ensure_future(self._unpaired.wait())
            fresh = asyncio.ensure_future(self._fresh_ready.wait())
            failed = asyncio.ensure_future(self._session_failed.wait())
            ends = {closed, unpaired, failed}
            try:
                done, _ = await asyncio.wait(
                    {closed, unpaired, fresh, failed},
                    timeout=FRESH_TIMEOUT,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not_listed and not fresh.done() and not unpaired.done():
                    # Missing from the list and refused the tablet's state:
                    # treat as removed. Either signal alone could be a lag
                    # just after pairing or an ordinary dropout.
                    self._report_removed()
                    return
                if not done:
                    raise CannotConnect(
                        "Timed out waiting for current state from the tablet"
                    )
                if fresh in done and not any(f.done() for f in ends):
                    self._connected_at = time.monotonic()
                    self._established = True
                    # A shadow may have gone stale after the event fired;
                    # it then promotes itself once it is fresh again.
                    self._promote_if_fresh()
                    await asyncio.wait(ends, return_when=asyncio.FIRST_COMPLETED)
                if failed.done() and not unpaired.done():
                    raise CannotConnect("Could not recover the tablet's state")
            finally:
                for waiter in (closed, unpaired, fresh, failed):
                    waiter.cancel()
        finally:
            self._client = None
            self._established = False
            self._set_available(False)
            recovering = list(self._recovering.values())
            for task in recovering:
                task.cancel()
            await asyncio.gather(*recovering, return_exceptions=True)
            self._pending.clear()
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
                if not self._unpaired.is_set():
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

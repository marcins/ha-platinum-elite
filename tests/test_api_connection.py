"""Reconnect loop behaviour with a fake protocol client."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from custom_components.platinum_elite.api import (
    AuthError,
    CannotConnect,
    Credentials,
    PlatinumEliteConnection,
)
from custom_components.platinum_elite.api.const import shadow_topic

from .conftest import THING, load_shadow


class FakeClient:
    """Each constructed instance pops one scripted outcome from ``script``."""

    script: list[Any] = []
    instances: list[FakeClient] = []

    def __init__(self, session: Any, credentials: Any, ssl_context: Any = None):
        self.on_unpair = None
        self.handler = None
        self.closed = asyncio.Event()
        self.outcome = FakeClient.script.pop(0) if FakeClient.script else None
        self.disconnected = False
        self.set_ac = AsyncMock()
        self.refresh = AsyncMock()
        FakeClient.instances.append(self)

    async def connect(self) -> None:
        if isinstance(self.outcome, Exception):
            raise self.outcome

    async def subscribe_shadows(self, handler: Any, **kwargs: Any) -> None:
        self.handler = handler

    async def wait_closed(self) -> None:
        await self.closed.wait()

    async def disconnect(self) -> None:
        self.disconnected = True


@pytest.fixture(autouse=True)
def fake_client():
    FakeClient.script = []
    FakeClient.instances = []
    with (
        patch(
            "custom_components.platinum_elite.api.connection.PlatinumEliteClient",
            FakeClient,
        ),
        patch("custom_components.platinum_elite.api.connection.BACKOFF_INITIAL", 0.01),
    ):
        yield


def make() -> tuple[PlatinumEliteConnection, MagicMock]:
    cb = MagicMock()
    conn = PlatinumEliteConnection(
        MagicMock(),
        Credentials("u", "p", thing_name=THING, serial="1"),
        on_state=cb.state,
        on_available=cb.available,
        on_unpair=cb.unpair,
        on_auth_error=cb.auth,
    )
    return conn, cb


async def wait_for(predicate) -> None:
    async with asyncio.timeout(2):
        while not predicate():  # noqa: ASYNC110
            await asyncio.sleep(0.005)


async def test_connects_delivers_state_and_reconnects() -> None:
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    client = FakeClient.instances[0]
    cb.available.assert_called_once_with(True)
    client.refresh.assert_awaited_once()

    client.handler(shadow_topic(THING, "ac", "get/accepted"), load_shadow("ac"))
    cb.state.assert_called_once_with("ac")
    assert conn.state.get("ac")["setPoint"] == 22

    await conn.set_ac(setPoint=20)
    client.set_ac.assert_awaited_once_with(setPoint=20)

    client.closed.set()
    await wait_for(lambda: len(FakeClient.instances) == 2 and conn.available)
    assert client.disconnected
    assert [c.args[0] for c in cb.available.call_args_list] == [True, False, True]
    await conn.stop()
    assert not conn.available
    assert FakeClient.instances[1].disconnected


async def test_retries_after_connect_errors() -> None:
    FakeClient.script = [CannotConnect("nope"), AuthError("network blip")]
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    assert len(FakeClient.instances) == 3
    cb.auth.assert_not_called()
    await conn.stop()


async def test_terminal_auth_error_stops_loop() -> None:
    cause = ClientError({"Error": {"Code": "NotAuthorizedException"}}, "InitiateAuth")
    err = AuthError("Login failed")
    err.__cause__ = cause
    FakeClient.script = [err]
    conn, cb = make()
    conn.start()
    await wait_for(lambda: cb.auth.called)
    await asyncio.sleep(0.05)
    assert len(FakeClient.instances) == 1
    assert not conn.available
    await conn.stop()


async def test_unpair_is_terminal() -> None:
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    client = FakeClient.instances[0]
    client.on_unpair({"tabletName": "someone_else"})
    await asyncio.sleep(0.02)
    assert conn.available
    client.on_unpair({"tabletName": THING})
    await wait_for(lambda: cb.unpair.called)
    assert client.disconnected
    await asyncio.sleep(0.05)
    assert len(FakeClient.instances) == 1
    await conn.stop()


async def test_commands_raise_when_not_connected() -> None:
    conn, _ = make()
    with pytest.raises(CannotConnect):
        await conn.set_zone(1, isOn=True)

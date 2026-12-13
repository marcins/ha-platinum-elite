"""Client setup cleanup and log redaction."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiomqtt
import pytest

from custom_components.platinum_elite.api import (
    CannotConnect,
    Credentials,
    PairingError,
    PlatinumEliteClient,
)
from custom_components.platinum_elite.api.client import _loggable
from custom_components.platinum_elite.api.const import TOPIC_PAIR, pair_response_topic

CODE = "135790"


class FakeMqtt:
    """aiomqtt.Client stand-in whose Nth subscribe fails."""

    def __init__(self, fail_on: int, error: BaseException) -> None:
        self.fail_on = fail_on
        self.error = error
        self.subscribes = 0
        self.exited = False
        self.reader_started = asyncio.Event()

    async def __aenter__(self) -> FakeMqtt:
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.exited = True

    @property
    def messages(self) -> Any:
        async def gen():
            self.reader_started.set()
            await asyncio.Event().wait()
            yield  # pragma: no cover

        return gen()

    async def subscribe(self, topic: str) -> None:
        self.subscribes += 1
        await asyncio.sleep(0)
        if self.subscribes == self.fail_on:
            raise self.error


def patched(mqtt: FakeMqtt):
    base = "custom_components.platinum_elite.api.client"
    aws = MagicMock(identity_id="ap-southeast-2:abc")
    return (
        patch(f"{base}.auth.login", AsyncMock(return_value="tok")),
        patch(f"{base}.auth.get_aws_credentials", AsyncMock(return_value=aws)),
        patch(f"{base}.auth.authorize_device", AsyncMock()),
        patch(f"{base}.build_mqtt_client", return_value=mqtt),
    )


@pytest.mark.parametrize("fail_on", [1, 2])
async def test_failed_subscribe_unwinds_client(fail_on: int) -> None:
    mqtt = FakeMqtt(fail_on, aiomqtt.MqttError("nope"))
    client = PlatinumEliteClient(MagicMock(), Credentials("u", "p"))
    p1, p2, p3, p4 = patched(mqtt)
    with p1, p2, p3, p4, pytest.raises(CannotConnect):
        async with client:
            pytest.fail("should not enter")  # pragma: no cover
    assert mqtt.exited
    assert client._mqtt is None
    assert client._reader is None
    assert client._handlers == []


async def test_cancelled_setup_unwinds_client() -> None:
    mqtt = FakeMqtt(2, asyncio.CancelledError())
    client = PlatinumEliteClient(MagicMock(), Credentials("u", "p"))
    p1, p2, p3, p4 = patched(mqtt)
    with p1, p2, p3, p4, pytest.raises(asyncio.CancelledError):
        await client.connect()
    await asyncio.sleep(0)
    assert mqtt.exited
    assert client._mqtt is None
    assert client._reader is None


def test_loggable_hides_pairing_code_and_bodies() -> None:
    topic, body = _loggable(TOPIC_PAIR, f'{{"code": "{CODE}"}}')
    assert CODE not in body
    topic, body = _loggable(pair_response_topic("u", CODE), f'{{"code": "{CODE}"}}')
    assert CODE not in topic
    assert CODE not in body
    assert topic == "ada/mobile/pair/u/<code>/res"


def test_loggable_keeps_other_topics() -> None:
    assert _loggable("$aws/things/t/shadow/name/ac/get", "{}") == (
        "$aws/things/t/shadow/name/ac/get",
        "{}",
    )


async def test_pair_does_not_log_code(caplog) -> None:
    caplog.set_level("DEBUG")
    client = PlatinumEliteClient(
        MagicMock(), Credentials("u", "p", identity_id="ap-southeast-2:abc")
    )
    client._mqtt = AsyncMock()
    with (
        patch("custom_components.platinum_elite.api.client.PAIR_TIMEOUT", 0.01),
        pytest.raises(PairingError),  # no reply arrives
    ):
        await client.pair(CODE)
    assert caplog.text  # something was logged
    assert CODE not in caplog.text

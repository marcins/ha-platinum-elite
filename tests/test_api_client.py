"""Client setup cleanup and log redaction."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiomqtt
import pytest
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from custom_components.platinum_elite.api import (
    CannotConnect,
    Credentials,
    PairingError,
    PlatinumEliteClient,
    PlatinumEliteError,
    SubscriptionRefused,
    auth,
)
from custom_components.platinum_elite.api.client import _loggable
from custom_components.platinum_elite.api.const import (
    TOPIC_PAIR,
    pair_response_topic,
    shadow_topic,
    shadow_topics,
    tablet_response_topic,
    unpair_topic,
)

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

    async def publish(self, topic: str, payload: Any) -> None:
        return None

    async def subscribe(self, topic: str) -> tuple[int, ...]:
        self.subscribes += 1
        await asyncio.sleep(0)
        if self.subscribes == self.fail_on:
            raise self.error
        return (1,)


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


def pairing_client(reply: Any) -> PlatinumEliteClient:
    client = PlatinumEliteClient(
        MagicMock(), Credentials("u", "p", identity_id="ap-southeast-2:abc")
    )
    client._mqtt = AsyncMock()

    async def fake_request(*args: Any, **kwargs: Any) -> tuple[str, Any]:
        return "topic", reply

    client._request = fake_request  # type: ignore[method-assign]
    return client


GOOD_REPLY = {
    "code": CODE,
    "success": True,
    "error": False,
    "errorMsg": None,
    "tabletThingName": "tablet_12345_1700000000000",
    "serialNumberId": "12345",
}


async def test_pair_accepts_documented_reply() -> None:
    creds = await pairing_client(GOOD_REPLY).pair(CODE)
    assert creds.thing_name == "tablet_12345_1700000000000"
    assert creds.serial == "12345"


async def test_pair_accepts_integer_serial() -> None:
    creds = await pairing_client({**GOOD_REPLY, "serialNumberId": 12345}).pair(CODE)
    assert creds.serial == "12345"


@pytest.mark.parametrize(
    "reply",
    [
        "not a dict",
        {k: v for k, v in GOOD_REPLY.items() if k != "success"},
        {**GOOD_REPLY, "success": "true"},
        {**GOOD_REPLY, "success": False},
        {**GOOD_REPLY, "error": True},
        {**GOOD_REPLY, "code": "000000"},
        {k: v for k, v in GOOD_REPLY.items() if k != "tabletThingName"},
        {**GOOD_REPLY, "tabletThingName": "tablet/#"},
        {**GOOD_REPLY, "tabletThingName": ""},
        {**GOOD_REPLY, "serialNumberId": None},
        {**GOOD_REPLY, "serialNumberId": True},
        {**GOOD_REPLY, "serialNumberId": "12/345"},
    ],
)
async def test_pair_rejects_bad_replies(reply: Any) -> None:
    client = pairing_client(reply)
    with pytest.raises(PairingError):
        await client.pair(CODE)
    assert client.credentials.thing_name is None
    assert client.credentials.serial is None


@pytest.mark.parametrize(
    "build",
    [
        lambda: tablet_response_topic("a/b"),
        lambda: unpair_topic("a+"),
        lambda: pair_response_topic("u", "12345#"),
        lambda: shadow_topic("tablet/+", "ac", "get"),
        lambda: shadow_topic("", "ac", "get"),
    ],
)
def test_topic_builders_refuse_unsafe_values(build: Any) -> None:
    with pytest.raises(ValueError):
        build()


@pytest.mark.parametrize(
    "reply",
    [
        "text",
        {},
        {"tablets": "x"},
        {"other": []},
        {"tablets": [{"thingName": "tablet_1_2"}]},
        {"tablets": ["tablet_1_2", None]},
        {"tablets": ["tablet/#"]},
    ],
)
async def test_list_tablets_rejects_malformed_reply(reply: Any) -> None:
    client = pairing_client(reply)
    with pytest.raises(PlatinumEliteError):
        await client.list_tablets()


async def test_list_tablets_returns_names() -> None:
    client = pairing_client({"tablets": ["tablet_1_2"]})
    assert await client.list_tablets() == ["tablet_1_2"]


async def test_reply_topic_held_for_connection_is_not_resubscribed() -> None:
    client = PlatinumEliteClient(MagicMock(), Credentials("u", "p"))
    mqtt = AsyncMock()
    client._mqtt = mqtt
    await client.subscribe(tablet_response_topic("u"))  # as connect() does

    async def reply() -> None:
        await asyncio.sleep(0)
        for _, cb in list(client._handlers):
            cb(tablet_response_topic("u"), {"tablets": []})

    task = asyncio.create_task(reply())
    assert await client.list_tablets() == []
    await task
    subscribed = [c.args[0] for c in mqtt.subscribe.await_args_list]
    assert subscribed == [tablet_response_topic("u")]


async def test_subscriptions_reset_after_disconnect() -> None:
    client = PlatinumEliteClient(MagicMock(), Credentials("u", "p"))
    first = AsyncMock()
    client._mqtt = first
    await client.subscribe("a/b")
    await client.subscribe("a/b")
    await client.disconnect()
    second = AsyncMock()
    client._mqtt = second
    await client.subscribe("a/b")
    assert first.subscribe.await_count == 1
    assert second.subscribe.await_count == 1


async def test_failed_subscribe_is_retried() -> None:
    client = PlatinumEliteClient(MagicMock(), Credentials("u", "p"))
    mqtt = AsyncMock()
    mqtt.subscribe.side_effect = [aiomqtt.MqttError("x"), (1,)]
    client._mqtt = mqtt
    with pytest.raises(aiomqtt.MqttError):
        await client.subscribe("a/b")
    await client.subscribe("a/b")
    assert mqtt.subscribe.await_count == 2


@pytest.mark.parametrize(
    "refusal",
    [(0x80,), (), None, [ReasonCode(PacketTypes.SUBACK, "Not authorized")]],
)
async def test_refused_subscription_raises_and_is_not_cached(refusal: Any) -> None:
    client = PlatinumEliteClient(MagicMock(), Credentials("u", "p"))
    mqtt = AsyncMock()
    mqtt.subscribe.side_effect = [refusal, (1,)]
    client._mqtt = mqtt
    with pytest.raises(SubscriptionRefused) as exc:
        await client.subscribe("$aws/things/t/shadow/name/ac/update/accepted")
    assert "Not authorized" not in str(exc.value)
    # Not recorded as subscribed, so a later attempt goes to the broker again.
    await client.subscribe("$aws/things/t/shadow/name/ac/update/accepted")
    await client.subscribe("$aws/things/t/shadow/name/ac/update/accepted")
    assert mqtt.subscribe.await_count == 2


async def test_mqtt5_granted_reason_code_is_accepted() -> None:
    client = PlatinumEliteClient(MagicMock(), Credentials("u", "p"))
    mqtt = AsyncMock()
    mqtt.subscribe.return_value = [ReasonCode(PacketTypes.SUBACK, "Granted QoS 1")]
    client._mqtt = mqtt
    await client.subscribe("a/b")
    assert "a/b" in client._subscribed


async def test_refused_subscription_during_setup_unwinds_client() -> None:
    mqtt = FakeMqtt(0, aiomqtt.MqttError("unused"))

    async def refuse(topic: str) -> tuple[int, ...]:
        return (0x80,)

    mqtt.subscribe = refuse  # type: ignore[method-assign]
    client = PlatinumEliteClient(MagicMock(), Credentials("u", "p"))
    p1, p2, p3, p4 = patched(mqtt)
    with p1, p2, p3, p4, pytest.raises(SubscriptionRefused):
        await client.connect()
    assert mqtt.exited
    assert client._mqtt is None


def test_integration_leaves_out_update_documents() -> None:
    assert not any(t.endswith("update/documents") for t in shadow_topics("t", "ac"))
    assert any(
        t.endswith("update/documents")
        for t in shadow_topics("t", "ac", include_documents=True)
    )


LEGACY_PASSWORD = "0123456789abcdeffedcba9876543210"
LEGACY_USERNAME = f"{LEGACY_PASSWORD[:16]}_1700000000000"


async def test_logs_never_contain_username_or_password(caplog) -> None:
    caplog.set_level("DEBUG")
    creds = Credentials(LEGACY_USERNAME, LEGACY_PASSWORD, identity_id="ap:x")
    mqtt = FakeMqtt(0, aiomqtt.MqttError("unused"))
    client = PlatinumEliteClient(MagicMock(), creds)
    p1, p2, p3, p4 = patched(mqtt)
    with (
        p1,
        p2,
        p3,
        p4,
        patch("custom_components.platinum_elite.api.client.PAIR_TIMEOUT", 0.01),
    ):
        await client.connect()
        try:
            await client.publish(tablet_response_topic(LEGACY_USERNAME), {})
            with pytest.raises(PairingError):
                await client.pair(CODE)
        finally:
            await client.disconnect()
    with patch(
        "custom_components.platinum_elite.api.auth._authenticate", return_value="t"
    ):
        await auth.login(LEGACY_USERNAME, LEGACY_PASSWORD)
    assert "Subscribe" in caplog.text and "Logging in as" in caplog.text
    assert LEGACY_PASSWORD[:16] not in caplog.text
    assert CODE not in caplog.text

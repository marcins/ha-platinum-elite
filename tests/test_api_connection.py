"""Reconnect loop behaviour with a fake protocol client."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiomqtt
import pytest
from botocore.exceptions import ClientError

from custom_components.platinum_elite.api import (
    AuthError,
    CannotConnect,
    Credentials,
    PlatinumEliteConnection,
    PlatinumEliteError,
    SubscriptionRefused,
)
from custom_components.platinum_elite.api.const import SHADOW_NAMES, shadow_topic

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
        self.refresh = AsyncMock(side_effect=self._reply_with_snapshots)
        self.request_shadow = AsyncMock()
        # Script "removed": not listed, and the broker drops us on the first
        # shadow request. "dropped": listed, but dropped the same way.
        # "unlisted": not listed, yet the tablet answers normally.
        if self.outcome in (
            "removed",
            "unlisted",
            "refused_removed",
            "refresh_raises_removed",
        ):
            self.list_tablets = AsyncMock(return_value=[])
        elif self.outcome == "removed_other_kept":
            # The identity is still paired to a different tablet.
            self.list_tablets = AsyncMock(return_value=["tablet_99999_1"])
        elif self.outcome == "dropped_with_others":
            self.list_tablets = AsyncMock(return_value=["tablet_99999_1", THING])
        elif self.outcome == "list_fails":
            self.list_tablets = AsyncMock(side_effect=PlatinumEliteError("timeout"))
        else:
            self.list_tablets = AsyncMock(return_value=[THING])
        # Script "silent": refresh() gets no reply. "partial": only the ac shadow.
        self.answers = self.outcome
        FakeClient.instances.append(self)

    async def _reply_with_snapshots(self) -> None:
        if self.answers == "refresh_raises_removed":
            raise aiomqtt.MqttError("Disconnected during publish")
        if self.answers in (
            "removed",
            "removed_other_kept",
            "dropped",
            "dropped_with_others",
            "list_fails",
        ):
            self.closed.set()
            return
        if self.answers == "silent":
            return
        names = ("ac",) if self.answers == "partial" else SHADOW_NAMES
        if True:
            for name in names:
                self.handler(
                    shadow_topic(THING, name, "get/accepted"), load_shadow(name)
                )

    async def connect(self) -> None:
        if isinstance(self.outcome, Exception):
            raise self.outcome

    async def subscribe_shadows(self, handler: Any, **kwargs: Any) -> None:
        self.handler = handler
        if self.outcome in ("refused_removed", "refused_listed"):
            raise SubscriptionRefused("refused")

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
        patch("custom_components.platinum_elite.api.connection.RECOVERY_DELAY", 0),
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
    assert {c.args[0] for c in cb.state.call_args_list} == set(SHADOW_NAMES)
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


async def test_session_stays_unavailable_until_every_shadow_is_fresh() -> None:
    FakeClient.script = ["silent"]
    conn, cb = make()
    with patch("custom_components.platinum_elite.api.connection.FRESH_TIMEOUT", 0.05):
        conn.start()
        # No snapshots: the first session never becomes available and is retried.
        await wait_for(lambda: conn.available)
    assert len(FakeClient.instances) == 2
    assert FakeClient.instances[0].disconnected
    assert [c.args[0] for c in cb.available.call_args_list] == [True]
    await conn.stop()


async def test_reconnect_waits_for_fresh_state_despite_cache() -> None:
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    assert conn.state.complete

    # The next session gets only part of the state: still unavailable.
    FakeClient.script = ["partial"]
    FakeClient.instances[0].closed.set()
    await wait_for(lambda: len(FakeClient.instances) == 2)
    await asyncio.sleep(0.05)
    assert not conn.available

    second = FakeClient.instances[1]
    for name in SHADOW_NAMES:
        second.handler(shadow_topic(THING, name, "get/accepted"), load_shadow(name))
    await wait_for(lambda: conn.available)
    await conn.stop()


async def test_invalid_update_is_rejected_and_refetched() -> None:
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    client = FakeClient.instances[0]
    before = conn.state.get("zones")
    cb.state.reset_mock()

    bad = {"state": {"reported": {"zone-1": {"id": "not-a-number"}}}}
    client.handler(shadow_topic(THING, "zones", "update/accepted"), bad)
    assert conn.state.get("zones") == before
    cb.state.assert_not_called()
    assert not conn.available
    await wait_for(lambda: client.request_shadow.await_count == 1)
    client.request_shadow.assert_awaited_once_with("zones")

    # A valid full document restores availability.
    client.handler(shadow_topic(THING, "zones", "get/accepted"), load_shadow("zones"))
    assert conn.available
    cb.state.assert_called_once_with("zones")
    await conn.stop()


async def test_valid_update_is_applied() -> None:
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    client = FakeClient.instances[0]
    update = {"state": {"reported": {"setPoint": 19}}}
    client.handler(shadow_topic(THING, "ac", "update/accepted"), update)
    assert conn.state.get("ac")["setPoint"] == 19
    assert conn.available
    await conn.stop()


@pytest.mark.parametrize(
    "payload",
    [None, "garbage", {}, {"tabletName": ""}, {"tabletName": 1}, {"other": THING}],
)
async def test_malformed_unpair_is_ignored(payload: Any) -> None:
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    FakeClient.instances[0].on_unpair(payload)
    await asyncio.sleep(0.02)
    assert conn.available
    cb.unpair.assert_not_called()
    await conn.stop()


async def test_unpair_accepts_tablet_thing_key() -> None:
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    FakeClient.instances[0].on_unpair({"tabletThing": THING})
    await wait_for(lambda: cb.unpair.called)
    await conn.stop()


async def test_removed_while_offline_is_treated_as_unpair() -> None:
    FakeClient.script = ["removed"]
    conn, cb = make()
    conn.start()
    await wait_for(lambda: cb.unpair.called)
    await asyncio.sleep(0.05)
    assert len(FakeClient.instances) == 1
    assert FakeClient.instances[0].disconnected
    cb.available.assert_not_called()
    await conn.stop()


async def test_unlisted_but_answering_tablet_is_kept() -> None:
    # Just after pairing the vendor list may lag; the tablet answering wins.
    FakeClient.script = ["unlisted"]
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    cb.unpair.assert_not_called()
    await conn.stop()


@pytest.mark.parametrize("outcome", ["dropped", "list_fails"])
async def test_drop_without_unlisting_is_retried(outcome: str) -> None:
    FakeClient.script = [outcome]
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    assert len(FakeClient.instances) == 2
    cb.unpair.assert_not_called()
    await conn.stop()


async def test_removed_from_this_tablet_but_paired_to_another() -> None:
    FakeClient.script = ["removed_other_kept"]
    conn, cb = make()
    conn.start()
    await wait_for(lambda: cb.unpair.called)
    assert len(FakeClient.instances) == 1
    await conn.stop()


async def test_listed_among_several_tablets_is_kept() -> None:
    FakeClient.script = ["dropped_with_others"]
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    assert len(FakeClient.instances) == 2
    cb.unpair.assert_not_called()
    await conn.stop()


async def test_unpair_of_another_tablet_on_shared_identity_is_ignored() -> None:
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    FakeClient.instances[0].on_unpair({"tabletName": "tablet_99999_1"})
    await asyncio.sleep(0.02)
    assert conn.available
    cb.unpair.assert_not_called()
    await conn.stop()


@pytest.mark.parametrize("outcome", ["refused_removed", "refresh_raises_removed"])
async def test_unlisted_and_failing_during_setup_is_removal(outcome: str) -> None:
    FakeClient.script = [outcome]
    conn, cb = make()
    conn.start()
    await wait_for(lambda: cb.unpair.called)
    await asyncio.sleep(0.05)
    assert len(FakeClient.instances) == 1
    assert FakeClient.instances[0].disconnected
    cb.available.assert_not_called()
    await conn.stop()


async def test_refused_subscription_while_listed_is_retried() -> None:
    FakeClient.script = ["refused_listed"]
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    assert len(FakeClient.instances) == 2
    cb.unpair.assert_not_called()
    await conn.stop()


# -- bounded recovery (finding 2) ---------------------------------------------

BAD_ZONES = {"state": {"reported": {"zone-1": {"id": "not-a-number"}}}}


def bad_zones_snapshot() -> dict[str, Any]:
    doc = load_shadow("zones")
    reported = doc["state"]["reported"]
    reported[f"zone-{reported['zoneIds'][0]}"]["id"] = "not-a-number"
    return doc


def zones(suffix: str) -> str:
    return shadow_topic(THING, "zones", suffix)


async def connected() -> tuple[PlatinumEliteConnection, MagicMock, FakeClient]:
    conn, cb = make()
    conn.start()
    await wait_for(lambda: conn.available)
    return conn, cb, FakeClient.instances[0]


async def test_repeated_invalid_replies_are_bounded() -> None:
    conn, _, client = await connected()
    client.handler(zones("update/accepted"), BAD_ZONES)
    for attempt in range(1, 4):
        await wait_for(lambda a=attempt: client.request_shadow.await_count == a)
        # Each invalid reply to our own request is a failed attempt, not a
        # trigger for another parallel request.
        client.handler(zones("get/accepted"), bad_zones_snapshot())
        client.handler(zones("update/accepted"), BAD_ZONES)
        assert not conn.available
    # After the last attempt the session ends and the loop reconnects.
    await wait_for(lambda: len(FakeClient.instances) == 2)
    await wait_for(lambda: conn.available)
    assert client.request_shadow.await_count == 3
    assert client.disconnected
    await conn.stop()


async def test_missing_reply_is_retried() -> None:
    conn, _, client = await connected()
    with patch(
        "custom_components.platinum_elite.api.connection.RECOVERY_TIMEOUT", 0.05
    ):
        client.handler(zones("update/accepted"), BAD_ZONES)
        await wait_for(lambda: client.request_shadow.await_count == 2)
        client.handler(zones("get/accepted"), load_shadow("zones"))
        await wait_for(lambda: conn.available)
    assert len(FakeClient.instances) == 1
    await conn.stop()


async def test_rejected_fetch_is_retried() -> None:
    conn, cb, client = await connected()
    client.handler(zones("update/accepted"), BAD_ZONES)
    await wait_for(lambda: client.request_shadow.await_count == 1)
    client.handler(zones("get/rejected"), {"code": 404, "message": "No shadow"})
    await wait_for(lambda: client.request_shadow.await_count == 2)
    assert not conn.available
    client.handler(zones("get/accepted"), load_shadow("zones"))
    assert conn.available
    await conn.stop()


async def test_late_message_from_previous_session_is_ignored() -> None:
    conn, cb, first = await connected()
    first.closed.set()
    await wait_for(lambda: len(FakeClient.instances) == 2 and conn.available)
    second = FakeClient.instances[1]
    second.handler(zones("update/accepted"), BAD_ZONES)
    assert not conn.available
    # A reply on the old connection must not count for the new session.
    first.handler(zones("get/accepted"), load_shadow("zones"))
    assert not conn.available
    second.handler(zones("get/accepted"), load_shadow("zones"))
    assert conn.available
    await conn.stop()


async def test_recovery_is_cancelled_when_session_ends() -> None:
    conn, _, client = await connected()
    client.handler(zones("update/accepted"), BAD_ZONES)
    await wait_for(lambda: client.request_shadow.await_count == 1)
    task = conn._recovering["zones"]
    await conn.stop()
    assert task.cancelled()
    assert not conn._recovering and not conn._pending


# -- versions (finding 4) -----------------------------------------------------


async def test_update_overtaking_initial_snapshot_triggers_refetch() -> None:
    """An update newer than the initial snapshot makes us fetch it again."""
    FakeClient.script = ["silent"]
    conn, cb = make()
    conn.start()
    await wait_for(lambda: FakeClient.instances and FakeClient.instances[0].handler)
    client = FakeClient.instances[0]
    for name in SHADOW_NAMES:
        if name != "ac":
            client.handler(shadow_topic(THING, name, "get/accepted"), load_shadow(name))
    ac = load_shadow("ac")
    update = {"state": {"reported": {"setPoint": 19}}, "version": ac["version"] + 1}
    client.handler(shadow_topic(THING, "ac", "update/accepted"), update)
    # The snapshot was taken before that update.
    client.handler(shadow_topic(THING, "ac", "get/accepted"), ac)
    await wait_for(lambda: client.request_shadow.await_count == 1)
    client.request_shadow.assert_awaited_once_with("ac")
    assert not conn.available
    assert conn.state.get("ac")["setPoint"] == 19

    newer = load_shadow("ac")
    newer["version"] = ac["version"] + 1
    newer["state"]["reported"]["setPoint"] = 19
    client.handler(shadow_topic(THING, "ac", "get/accepted"), newer)
    await wait_for(lambda: conn.available)
    assert conn.state.get("ac")["setPoint"] == 19
    await conn.stop()


async def test_versions_reset_on_reconnect() -> None:
    """A shadow recreated in the cloud starts at version 1 again."""
    FakeClient.script = [None, "silent"]
    conn, cb, first = await connected()
    first.closed.set()
    await wait_for(lambda: len(FakeClient.instances) == 2)
    second = FakeClient.instances[1]
    await wait_for(lambda: second.handler is not None)
    for name in SHADOW_NAMES:
        doc = load_shadow(name)
        if name == "ac":
            doc["version"] = 1
            doc["state"]["reported"]["setPoint"] = 18
        second.handler(shadow_topic(THING, name, "get/accepted"), doc)
    await wait_for(lambda: conn.available)
    assert conn.state.get("ac")["setPoint"] == 18
    second.request_shadow.assert_not_awaited()
    await conn.stop()

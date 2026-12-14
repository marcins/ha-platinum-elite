"""Async client for the Platinum Elite cloud (Cognito + AWS IoT MQTT)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import ssl
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any, Self

import aiohttp
import aiomqtt

from . import auth
from .const import (
    DEVICE_INFO,
    PAIR_TIMEOUT,
    REQUEST_TIMEOUT,
    SHADOW_NAMES,
    TOPIC_PAIR,
    TOPIC_TABLET,
    TOPIC_UNPAIR,
    is_valid_serial,
    is_valid_thing_name,
    log_username,
    pair_response_topic,
    shadow_topic,
    shadow_topics,
    tablet_response_topic,
    unpair_topic,
)
from .exceptions import (
    CannotConnect,
    PairingError,
    PlatinumEliteError,
    SubscriptionRefused,
)
from .mqtt import build_mqtt_client

_LOGGER = logging.getLogger(__name__)

MessageCallback = Callable[[str, Any], None]

_PAIR_PREFIX = f"{TOPIC_PAIR}/"


def _is_refusal(code: Any) -> bool:
    if isinstance(code, int):
        return code >= 0x80
    is_failure = getattr(code, "is_failure", None)
    if isinstance(is_failure, bool):
        return is_failure
    value = getattr(code, "value", None)
    return not isinstance(value, int) or value >= 0x80


def _loggable(
    topic: str, body: str | bytes, username: str | None = None
) -> tuple[str, str | bytes]:
    """Topic and body for debug logs, without pairing codes or usernames.

    Pair topics carry the one-time code (``ada/mobile/pair/<user>/<code>/res``)
    and so do the request and reply bodies. Mobile topics carry the username,
    which is masked (see ``log_username``).
    """
    if topic == TOPIC_PAIR:
        return topic, "<pairing request>"
    if topic.startswith(_PAIR_PREFIX):
        parts = topic.split("/")
        if len(parts) >= 5:
            parts[4] = "<code>"
        topic, body = "/".join(parts), "<pairing reply>"
    if username:
        topic = topic.replace(username, log_username(username))
    return topic, body


@dataclass(slots=True)
class Credentials:
    """Persisted identity. Fields after the first two are set during pairing."""

    username: str
    password: str
    identity_id: str | None = None
    thing_name: str | None = None
    serial: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Credentials:
        return cls(
            username=data["username"],
            password=data["password"],
            identity_id=data.get("identity_id"),
            thing_name=data.get("thing_name"),
            serial=data.get("serial"),
        )


class PlatinumEliteClient:
    """Cloud protocol client. Use ``async with client:`` or connect/disconnect."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        credentials: Credentials,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self._session = session
        self.credentials = credentials
        self._ssl_context = ssl_context
        self._closed = asyncio.Event()
        # Called with the decoded payload when the tablet unpairs this identity.
        self.on_unpair: Callable[[Any], None] | None = None
        self._mqtt: aiomqtt.Client | None = None
        self._reader: asyncio.Task[None] | None = None
        self._handlers: list[tuple[str, MessageCallback]] = []
        # Topic filters subscribed on the current connection.
        self._subscribed: set[str] = set()
        self.aws_credentials: auth.AwsCredentials | None = None

    # -- lifecycle ---------------------------------------------------------

    async def connect(self) -> None:
        """Log in, obtain AWS credentials, authorise, and connect MQTT."""
        if self._mqtt is not None:
            return
        creds = self.credentials
        id_token = await auth.login(creds.username, creds.password)
        aws = await auth.get_aws_credentials(self._session, id_token)
        await auth.authorize_device(self._session, aws)
        self.aws_credentials = aws
        creds.identity_id = aws.identity_id

        client = build_mqtt_client(aws, creds.username, self._ssl_context)
        try:
            await client.__aenter__()
        except (aiomqtt.MqttError, OSError) as err:
            raise CannotConnect(f"MQTT connect failed: {err}") from err
        self._mqtt = client
        self._closed.clear()
        try:
            self.add_handler(unpair_topic(creds.username), self._handle_unpair)
            self._reader = asyncio.create_task(self._read_loop(client))
            await self.subscribe(tablet_response_topic(creds.username))
            await self.subscribe(unpair_topic(creds.username))
        except BaseException as err:
            # ``async with`` never calls __aexit__ when __aenter__ fails, so
            # unwind the reader and the socket here, including on cancel.
            with contextlib.suppress(Exception):
                await asyncio.shield(self.disconnect())
            if isinstance(err, aiomqtt.MqttError):
                raise CannotConnect(f"MQTT subscribe failed: {err}") from err
            raise

    async def disconnect(self) -> None:
        reader, self._reader = self._reader, None
        client, self._mqtt = self._mqtt, None
        if reader:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        if client:
            try:
                await client.__aexit__(None, None, None)
            except aiomqtt.MqttError as err:
                _LOGGER.debug("Ignoring error while disconnecting: %s", err)
        self._handlers.clear()
        self._subscribed.clear()

    async def __aenter__(self) -> Self:
        await self.connect()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.disconnect()

    # -- message plumbing --------------------------------------------------

    def _loggable(self, topic: str, body: str | bytes) -> tuple[str, str | bytes]:
        return _loggable(topic, body, self.credentials.username)

    @property
    def _client(self) -> aiomqtt.Client:
        if self._mqtt is None:
            raise CannotConnect("Not connected")
        return self._mqtt

    def _handle_unpair(self, topic: str, payload: Any) -> None:
        if self.on_unpair is not None:
            self.on_unpair(payload)

    async def wait_closed(self) -> None:
        """Return once the read loop has ended, for any reason."""
        await self._closed.wait()

    async def _read_loop(self, client: aiomqtt.Client) -> None:
        try:
            async for message in client.messages:
                topic = str(message.topic)
                raw = message.payload
                text = (
                    raw.decode(errors="replace")
                    if isinstance(raw, (bytes, bytearray))
                    else str(raw)
                )
                try:
                    payload: Any = json.loads(text)
                except ValueError:
                    payload = text
                _LOGGER.debug("MQTT %s: %s", *self._loggable(topic, text))
                for flt, cb in list(self._handlers):
                    if message.topic.matches(flt):
                        try:
                            cb(topic, payload)
                        except Exception:
                            _LOGGER.exception(
                                "Handler for %s failed", self._loggable(flt, "")[0]
                            )
        except aiomqtt.MqttError as err:
            _LOGGER.warning("MQTT connection lost: %s", err)
        finally:
            self._closed.set()

    async def subscribe(self, topic: str) -> None:
        """Subscribe to a raw topic filter (use add_handler to receive).

        A filter already subscribed on this connection is skipped: requests
        such as ``list_tablets`` and ``get_shadow`` subscribe to their reply
        topics, which may already be held for the whole connection.
        """
        if topic in self._subscribed:
            return
        _LOGGER.debug("Subscribe %s", self._loggable(topic, "")[0])
        granted = await self._client.subscribe(topic)
        # aiomqtt reports a refusal in the SUBACK instead of raising: 0x80
        # under MQTT 3.1.1, or a failure reason code under MQTT 5.
        if not granted or any(_is_refusal(code) for code in granted):
            raise SubscriptionRefused(
                f"Broker refused subscription to {self._loggable(topic, '')[0]}"
            )
        self._subscribed.add(topic)

    def add_handler(
        self, topic_filter: str, callback: MessageCallback
    ) -> Callable[[], None]:
        """Register a callback; returns a function that removes it."""
        entry = (topic_filter, callback)
        self._handlers.append(entry)

        def remove() -> None:
            if entry in self._handlers:
                self._handlers.remove(entry)

        return remove

    async def publish(self, topic: str, payload: Any) -> None:
        """Publish JSON (dict/list) or a str/bytes payload as-is."""
        data = payload if isinstance(payload, (str, bytes)) else json.dumps(payload)
        _LOGGER.debug("Publish %s: %s", *self._loggable(topic, data))
        await self._client.publish(topic, data)

    async def _request(
        self,
        publish_topic: str,
        payload: Any,
        response_topics: list[str],
        wait: float,
    ) -> tuple[str, Any]:
        """Subscribe to responses, publish, and wait for the first reply."""
        loop = asyncio.get_running_loop()
        future: asyncio.Future[tuple[str, Any]] = loop.create_future()

        def on_msg(topic: str, data: Any) -> None:
            if not future.done():
                future.set_result((topic, data))

        removers = [self.add_handler(t, on_msg) for t in response_topics]
        try:
            for topic in response_topics:
                await self.subscribe(topic)
            await self.publish(publish_topic, payload)
            async with asyncio.timeout(wait):
                return await future
        finally:
            for remove in removers:
                remove()

    # -- operations --------------------------------------------------------

    async def pair(self, code: str) -> Credentials:
        """Pair with the tablet using its on-screen code; updates credentials."""
        creds = self.credentials
        if not creds.identity_id:
            raise PairingError("Not connected (no identity id)")
        request = {
            "code": code,
            "identityId": creds.identity_id,
            "device": {"id": creds.username, **DEVICE_INFO},
        }
        try:
            _, reply = await self._request(
                TOPIC_PAIR,
                request,
                [pair_response_topic(creds.username, code)],
                PAIR_TIMEOUT,
            )
        except TimeoutError as err:
            raise PairingError("Timed out waiting for pairing reply") from err
        if not isinstance(reply, dict):
            raise PairingError("Unexpected pairing reply")
        # Require an explicit success; a reply without it is not a pairing.
        if reply.get("error") or reply.get("success") is not True:
            raise PairingError(str(reply.get("errorMsg") or "Pairing failed")[:200])
        if "code" in reply and str(reply["code"]) != code:
            raise PairingError("Pairing reply is for a different code")
        thing = reply.get("tabletThingName")
        serial = reply.get("serialNumberId")
        if isinstance(serial, int) and not isinstance(serial, bool):
            serial = str(serial)
        if not is_valid_thing_name(thing) or not is_valid_serial(serial):
            raise PairingError("Pairing reply has a malformed tablet identity")
        creds.thing_name = thing
        creds.serial = serial
        return creds

    async def list_tablets(self, wait: float = REQUEST_TIMEOUT) -> list[str]:
        """Return the thing names of the tablets paired to this identity."""
        try:
            _, reply = await self._request(
                TOPIC_TABLET,
                {},
                [tablet_response_topic(self.credentials.username)],
                wait,
            )
        except TimeoutError as err:
            raise PlatinumEliteError("Timed out listing tablets") from err
        # A malformed reply must not read as "paired to nothing", so every
        # entry has to be a thing name (docs/protocol.md: {"tablets": [...]}).
        tablets = reply.get("tablets") if isinstance(reply, dict) else None
        if not isinstance(tablets, list) or not all(
            is_valid_thing_name(t) for t in tablets
        ):
            raise PlatinumEliteError("Unexpected tablet list reply")
        return tablets

    async def unpair(self, thing_name: str) -> None:
        """Remove this identity's pairing with a tablet (docs/protocol.md §5).

        The vendor sends no reply, so this only confirms the request was sent.
        """
        if not is_valid_thing_name(thing_name):
            raise PlatinumEliteError("Not a valid tablet thing name")
        await self.publish(TOPIC_UNPAIR, {"tabletThing": thing_name})

    def _thing(self) -> str:
        if not self.credentials.thing_name:
            raise PlatinumEliteError("Not paired (no thing name)")
        return self.credentials.thing_name

    async def get_shadow(self, name: str) -> dict[str, Any]:
        """Fetch a named shadow document (raises on rejection or timeout)."""
        thing = self._thing()
        accepted = shadow_topic(thing, name, "get/accepted")
        rejected = shadow_topic(thing, name, "get/rejected")
        try:
            topic, reply = await self._request(
                shadow_topic(thing, name, "get"),
                {},
                [accepted, rejected],
                REQUEST_TIMEOUT,
            )
        except TimeoutError as err:
            raise PlatinumEliteError(f"Timed out getting shadow {name}") from err
        if topic == rejected:
            raise PlatinumEliteError(f"Shadow {name} get rejected: {reply}")
        return reply

    async def subscribe_shadows(
        self,
        callback: MessageCallback,
        names: tuple[str, ...] = SHADOW_NAMES,
        *,
        request_initial: bool = True,
        include_documents: bool = False,
    ) -> Callable[[], None]:
        """Subscribe to all shadow topics; callback(topic, payload) per message.

        Returns a function that removes the callback.
        """
        thing = self._thing()
        removers = []
        for name in names:
            for topic in shadow_topics(
                thing, name, include_documents=include_documents
            ):
                removers.append(self.add_handler(topic, callback))
                await self.subscribe(topic)
        if request_initial:
            for name in names:
                await self.publish(shadow_topic(thing, name, "get"), {})

        def remove() -> None:
            for r in removers:
                r()

        return remove

    # -- commands ----------------------------------------------------------

    async def _update_shadow(self, name: str, desired: dict[str, Any]) -> None:
        await self.publish(
            shadow_topic(self._thing(), name, "update"),
            {"state": {"desired": desired}},
        )

    async def set_system(self, **fields: Any) -> None:
        """Publish changed fields to the ``system`` shadow."""
        await self._update_shadow("system", fields)

    async def set_ac(self, **fields: Any) -> None:
        """Publish changed fields to the ``ac`` shadow."""
        await self._update_shadow("ac", fields)

    async def set_zone(self, zone_id: int, **fields: Any) -> None:
        """Publish changed fields for one zone (adds ``id`` and ``isLoaded``)."""
        await self._update_shadow(
            "zones",
            {f"zone-{zone_id}": {**fields, "id": zone_id, "isLoaded": True}},
        )

    async def request_shadow(self, name: str) -> None:
        """Ask the tablet for one shadow's full document (reply via handlers)."""
        await self.publish(shadow_topic(self._thing(), name, "get"), {})

    async def refresh(self) -> None:
        """Ask the tablet for the full document of every shadow."""
        thing = self._thing()
        for name in SHADOW_NAMES:
            await self.publish(shadow_topic(thing, name, "get"), {})

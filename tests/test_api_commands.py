"""Command payload shapes on the protocol client."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.platinum_elite.api import Credentials, PlatinumEliteClient
from custom_components.platinum_elite.api.exceptions import PlatinumEliteError

from .conftest import THING


@pytest.fixture
def client() -> tuple[PlatinumEliteClient, AsyncMock]:
    client = PlatinumEliteClient(
        MagicMock(), Credentials("u", "p", thing_name=THING, serial="12345")
    )
    mqtt = AsyncMock()
    client._mqtt = mqtt
    return client, mqtt


def published(mqtt: AsyncMock) -> list[tuple[str, str]]:
    return [(c.args[0], c.args[1]) for c in mqtt.publish.await_args_list]


async def test_set_ac(client) -> None:
    c, mqtt = client
    await c.set_ac(setPoint=23)
    assert published(mqtt) == [
        (
            f"$aws/things/{THING}/shadow/name/ac/update",
            '{"state": {"desired": {"setPoint": 23}}}',
        )
    ]


async def test_set_system(client) -> None:
    c, mqtt = client
    await c.set_system(isOn=False)
    topic, payload = published(mqtt)[0]
    assert topic == f"$aws/things/{THING}/shadow/name/system/update"
    assert json.loads(payload) == {"state": {"desired": {"isOn": False}}}


async def test_set_zone_adds_id_and_is_loaded(client) -> None:
    c, mqtt = client
    await c.set_zone(0, autoTemperature=23)
    assert published(mqtt) == [
        (
            f"$aws/things/{THING}/shadow/name/zones/update",
            '{"state": {"desired": {"zone-0": '
            '{"autoTemperature": 23, "id": 0, "isLoaded": true}}}}',
        )
    ]


async def test_refresh_gets_all_shadows(client) -> None:
    c, mqtt = client
    await c.refresh()
    assert published(mqtt) == [
        (f"$aws/things/{THING}/shadow/name/{name}/get", "{}")
        for name in ("system", "zones", "ac", "timers")
    ]


async def test_commands_need_thing() -> None:
    c = PlatinumEliteClient(MagicMock(), Credentials("u", "p"))
    c._mqtt = AsyncMock()
    with pytest.raises(PlatinumEliteError):
        await c.set_ac(mode=1)

"""Shared pytest fixtures and fakes."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.platinum_elite.api import AuthError, ShadowState
from custom_components.platinum_elite.api.const import SHADOW_NAMES, shadow_topic
from custom_components.platinum_elite.const import DOMAIN

FIXTURES = Path(__file__).parent / "fixtures"
THING = "tablet_12345_1"
SERIAL = "12345"


def load_shadow(name: str) -> dict[str, Any]:
    """The full ``get/accepted`` document for a shadow."""
    return json.loads((FIXTURES / f"{name}.json").read_text())


def load_reported(name: str) -> dict[str, Any]:
    return load_shadow(name)["state"]["reported"]


@pytest.fixture
def mock_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Platinum Elite",
        unique_id=SERIAL,
        data={
            "username": "user_1",
            "password": "secret",
            "identity_id": "ap-southeast-2:abc",
            "thing_name": THING,
            "serial": SERIAL,
        },
    )


class FakeConnection:
    """Stand-in for PlatinumEliteConnection that replays the fixture shadows."""

    instance: FakeConnection | None = None
    # "ok" feeds the fixtures, "silent" never delivers state, "auth" fails
    # login, "unpaired" reports removal before any state arrives,
    # "zones_late" sends a partial zone update before the zones snapshot.
    mode = "ok"

    def __init__(self, session: Any, credentials: Any, **kwargs: Any) -> None:
        FakeConnection.instance = self
        self.credentials = credentials
        self.state = ShadowState()
        self.available = False
        self.on_state: Callable[[str], None] | None = None
        self.on_available: Callable[[bool], None] | None = None
        self.on_unpair: Callable[[], None] | None = None
        self.on_auth_error: Callable[[AuthError], None] | None = None
        self.set_system = AsyncMock()
        self.set_ac = AsyncMock()
        self.set_zone = AsyncMock()
        self.refresh = AsyncMock()
        self.stopped = False

    def start(self) -> None:
        if self.mode == "silent":
            return
        if self.mode == "auth":
            assert self.on_auth_error
            self.on_auth_error(AuthError("bad password"))
            return
        if self.mode == "unpaired":
            # The tablet removed us while Home Assistant was offline.
            assert self.on_unpair
            self.on_unpair()
            return
        if self.mode == "zones_late":
            # A partial zone update arrives before the zones snapshot, which
            # only comes once setup is already waiting.
            for name in SHADOW_NAMES:
                if name != "zones":
                    self.push(name, load_reported(name), topic_suffix="get/accepted")
            self.push("zones", {"zone-1": {"temperature": 21.5}})

            def late() -> None:
                self.push("zones", load_reported("zones"), topic_suffix="get/accepted")
                self.set_available(True)

            asyncio.get_running_loop().call_later(0.05, late)
            return
        for name in SHADOW_NAMES:
            self.push(name, load_reported(name), topic_suffix="get/accepted")
        self.set_available(True)

    async def stop(self) -> None:
        self.stopped = True
        self.available = False

    def set_available(self, available: bool) -> None:
        self.available = available
        assert self.on_available
        self.on_available(available)

    def push(
        self,
        shadow: str,
        reported: dict[str, Any],
        topic_suffix: str = "update/accepted",
    ) -> None:
        topic = shadow_topic(THING, shadow, topic_suffix)
        assert self.state.apply(topic, {"state": {"reported": reported}}) == shadow
        assert self.on_state
        self.on_state(shadow)


@pytest.fixture
def fake_connection() -> Generator[type[FakeConnection]]:
    FakeConnection.instance = None
    FakeConnection.mode = "ok"
    with patch(
        "custom_components.platinum_elite.PlatinumEliteConnection", FakeConnection
    ):
        yield FakeConnection

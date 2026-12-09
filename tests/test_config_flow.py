"""Config flow tests."""

import json
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.platinum_elite.api import (
    AuthError,
    CannotConnect,
    PairingError,
)
from custom_components.platinum_elite.const import DOMAIN

from .conftest import SERIAL, THING


class FakeClient:
    """Replacement for PlatinumEliteClient used inside the config flow."""

    pair_error: Exception | None = None
    connect_error: Exception | None = None
    tablets: list[Any] = [THING]
    instances: list[FakeClient] = []

    def __init__(self, session: Any, credentials: Any, **kwargs: Any) -> None:
        self.credentials = credentials
        FakeClient.instances.append(self)

    async def __aenter__(self) -> FakeClient:
        if FakeClient.connect_error:
            raise FakeClient.connect_error
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def pair(self, code: str) -> Any:
        if FakeClient.pair_error:
            raise FakeClient.pair_error
        self.credentials.thing_name = THING
        self.credentials.serial = SERIAL
        self.credentials.identity_id = "ap-southeast-2:new"
        return self.credentials

    async def list_tablets(self) -> list[Any]:
        return FakeClient.tablets


@pytest.fixture(autouse=True)
def patches():
    FakeClient.pair_error = None
    FakeClient.connect_error = None
    FakeClient.tablets = [THING]
    FakeClient.instances = []
    with (
        patch(
            "custom_components.platinum_elite.config_flow.PlatinumEliteClient",
            FakeClient,
        ),
        patch(
            "custom_components.platinum_elite.config_flow.create_user",
            return_value=("user_new", "pw_new"),
        ) as create_user,
        patch("custom_components.platinum_elite.async_setup_entry", return_value=True),
    ):
        yield create_user


async def start(hass: HomeAssistant, step: str) -> str:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["pair", "import"]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": step}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == step
    return result["flow_id"]


async def test_pair_success(hass: HomeAssistant, patches) -> None:
    flow_id = await start(hass, "pair")
    result = await hass.config_entries.flow.async_configure(flow_id, {"code": "123456"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Platinum Elite"
    assert result["data"] == {
        "username": "user_new",
        "password": "pw_new",
        "identity_id": "ap-southeast-2:new",
        "thing_name": THING,
        "serial": SERIAL,
    }
    assert result["result"].unique_id == SERIAL
    patches.assert_awaited_once()


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (PairingError("bad"), "invalid_code"),
        (CannotConnect("x"), "cannot_connect"),
        (AuthError("x"), "cannot_connect"),
        (RuntimeError("boom"), "unknown"),
    ],
)
async def test_pair_errors_then_retry(
    hass: HomeAssistant, patches, error: Exception, key: str
) -> None:
    flow_id = await start(hass, "pair")
    FakeClient.pair_error = error
    result = await hass.config_entries.flow.async_configure(flow_id, {"code": "123456"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}

    FakeClient.pair_error = None
    result = await hass.config_entries.flow.async_configure(flow_id, {"code": "123456"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # The Cognito user is created once per flow and reused for retries.
    patches.assert_awaited_once()


async def test_pair_malformed_code(hass: HomeAssistant) -> None:
    flow_id = await start(hass, "pair")
    result = await hass.config_entries.flow.async_configure(flow_id, {"code": "12ab"})
    assert result["errors"] == {"base": "invalid_code"}
    assert not FakeClient.instances


async def test_pair_already_configured(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    flow_id = await start(hass, "pair")
    result = await hass.config_entries.flow.async_configure(flow_id, {"code": "123456"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


CREDS = {
    "username": "u1",
    "password": "p1",
    "thing_name": THING,
    "serial": SERIAL,
}


async def test_import_success(hass: HomeAssistant) -> None:
    flow_id = await start(hass, "import")
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"credentials": json.dumps({**CREDS, "identity_id": "id-1"})}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {**CREDS, "identity_id": "id-1"}
    assert result["result"].unique_id == SERIAL


async def test_import_without_identity_id(hass: HomeAssistant) -> None:
    flow_id = await start(hass, "import")
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"credentials": json.dumps(CREDS)}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["identity_id"] is None


@pytest.mark.parametrize(
    "text",
    [
        json.dumps({k: v for k, v in CREDS.items() if k != "password"}),
        "not json",
        "[]",
    ],
)
async def test_import_invalid_credentials(hass: HomeAssistant, text: str) -> None:
    flow_id = await start(hass, "import")
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"credentials": text}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_credentials"}
    assert not FakeClient.instances


async def test_import_tablet_not_listed(hass: HomeAssistant) -> None:
    FakeClient.tablets = ["tablet_other"]
    flow_id = await start(hass, "import")
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"credentials": json.dumps(CREDS)}
    )
    assert result["errors"] == {"base": "tablet_not_found"}


@pytest.mark.parametrize(
    ("error", "key"),
    [(AuthError("x"), "invalid_auth"), (CannotConnect("x"), "cannot_connect")],
)
async def test_import_connection_errors(
    hass: HomeAssistant, error: Exception, key: str
) -> None:
    FakeClient.connect_error = error
    flow_id = await start(hass, "import")
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"credentials": json.dumps(CREDS)}
    )
    assert result["errors"] == {"base": key}


async def test_reauth(hass: HomeAssistant, mock_entry: MockConfigEntry) -> None:
    mock_entry.add_to_hass(hass)
    result = await mock_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    FakeClient.pair_error = PairingError("bad")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": "654321"}
    )
    assert result["errors"] == {"base": "invalid_code"}

    FakeClient.pair_error = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": "654321"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    # Existing user is reused; identity id is refreshed.
    assert FakeClient.instances[-1].credentials.username == "user_1"
    assert mock_entry.data["username"] == "user_1"
    assert mock_entry.data["identity_id"] == "ap-southeast-2:new"

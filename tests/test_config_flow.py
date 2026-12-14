"""Config flow tests."""

import json
from typing import Any
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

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
    rejected_users: set[str] = set()
    tablets: list[Any] = [THING]
    system_serial: Any = int(SERIAL)
    instances: list[FakeClient] = []

    def __init__(self, session: Any, credentials: Any, **kwargs: Any) -> None:
        self.credentials = credentials
        FakeClient.instances.append(self)

    async def __aenter__(self) -> FakeClient:
        if FakeClient.connect_error:
            raise FakeClient.connect_error
        if self.credentials.username in FakeClient.rejected_users:
            raise rejected_login()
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

    async def get_shadow(self, name: str) -> dict[str, Any]:
        assert name == "system"
        return {"state": {"reported": {"serialNumberId": FakeClient.system_serial}}}


def rejected_login() -> AuthError:
    """The AuthError login() raises when Cognito rejects the user."""
    cause = ClientError(
        {"Error": {"Code": "UserNotFoundException", "Message": "gone"}},
        "InitiateAuth",
    )
    err = AuthError("Login failed")
    err.__cause__ = cause
    return err


@pytest.fixture(autouse=True)
def patches():
    FakeClient.pair_error = None
    FakeClient.connect_error = None
    FakeClient.rejected_users = set()
    FakeClient.tablets = [THING]
    FakeClient.system_serial = int(SERIAL)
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
    # The submitted text is not echoed back as a suggested value.
    for key in result["data_schema"].schema:
        assert "suggested_value" not in (key.description or {})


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


async def test_reauth_rejected_identity_pairs_new_one(
    hass: HomeAssistant, mock_entry: MockConfigEntry, patches
) -> None:
    mock_entry.add_to_hass(hass)
    FakeClient.rejected_users = {"user_1"}
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": "654321"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    patches.assert_called_once()
    # The entry moves to the new identity and keeps its device.
    assert [c.credentials.username for c in FakeClient.instances] == [
        "user_1",
        "user_new",
    ]
    assert mock_entry.data["username"] == "user_new"
    assert mock_entry.data["password"] == "pw_new"
    assert mock_entry.data["identity_id"] == "ap-southeast-2:new"
    assert mock_entry.unique_id == SERIAL


async def test_reauth_rejected_identity_wrong_device(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    old_data = dict(mock_entry.data)
    FakeClient.rejected_users = {"user_1"}
    result = await mock_entry.start_reauth_flow(hass)
    with patch.object(FakeClient, "pair", wrong_tablet_pair):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"code": "654321"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    assert dict(mock_entry.data) == old_data


async def test_reauth_transient_login_error_keeps_identity(
    hass: HomeAssistant, mock_entry: MockConfigEntry, patches
) -> None:
    mock_entry.add_to_hass(hass)
    FakeClient.connect_error = AuthError("network down")
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": "654321"}
    )
    assert result["errors"] == {"base": "cannot_connect"}
    patches.assert_not_called()
    assert mock_entry.data["username"] == "user_1"


async def wrong_tablet_pair(self: FakeClient, code: str) -> Any:
    self.credentials.thing_name = "tablet_99999_1"
    self.credentials.serial = "99999"
    self.credentials.identity_id = "ap-southeast-2:other"
    return self.credentials


@pytest.mark.parametrize("system_serial", [99999, None])
async def test_import_serial_must_match_tablet(
    hass: HomeAssistant, system_serial: Any
) -> None:
    FakeClient.system_serial = system_serial
    flow_id = await start(hass, "import")
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"credentials": json.dumps(CREDS)}
    )
    assert result["errors"] == {"base": "tablet_not_found"}


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("username", "user/1"),
        ("username", "user+"),
        ("username", "user#"),
        ("thing_name", "tablet/../x"),
        ("thing_name", "tablet_#"),
        ("serial", "12 345"),
    ],
)
async def test_import_rejects_unsafe_identifiers(
    hass: HomeAssistant, key: str, value: str
) -> None:
    flow_id = await start(hass, "import")
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"credentials": json.dumps({**CREDS, key: value})}
    )
    assert result["errors"] == {"base": "invalid_credentials"}
    assert not FakeClient.instances


async def test_import_refuses_identity_used_by_another_entry(
    hass: HomeAssistant,
) -> None:
    # The same identity paired to a second tablet: sharing it would make the
    # two entries' MQTT connections (same client ID) knock each other off.
    MockConfigEntry(
        domain=DOMAIN,
        unique_id="99999",
        data={**CREDS, "thing_name": "tablet_99999_1", "serial": "99999"},
    ).add_to_hass(hass)
    flow_id = await start(hass, "import")
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"credentials": json.dumps(CREDS)}
    )
    assert result["errors"] == {"base": "identity_in_use"}
    assert not FakeClient.instances


async def test_second_tablet_paired_with_its_own_identity(
    hass: HomeAssistant, patches
) -> None:
    MockConfigEntry(
        domain=DOMAIN,
        unique_id="99999",
        data={**CREDS, "thing_name": "tablet_99999_1", "serial": "99999"},
    ).add_to_hass(hass)
    flow_id = await start(hass, "pair")
    result = await hass.config_entries.flow.async_configure(flow_id, {"code": "123456"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["username"] == "user_new"
    assert result["data"]["serial"] == SERIAL
    patches.assert_called_once()

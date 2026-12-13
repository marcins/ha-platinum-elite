"""HTTP handling for the identity and device authorisation calls."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import aiohttp
import pytest

from custom_components.platinum_elite.api import AuthError, CannotConnect
from custom_components.platinum_elite.api.auth import (
    AwsCredentials,
    authorize_device,
    get_aws_credentials,
)

SECRET = "sentinel-secret-token"


class FakeResponse:
    def __init__(self, status: int, body: Any = None) -> None:
        self.status = status
        self._text = body if isinstance(body, str) else json.dumps(body or {})

    async def __aenter__(self) -> FakeResponse:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def text(self) -> str:
        return self._text

    async def json(self, content_type: str | None = None) -> Any:
        return json.loads(self._text)


class FakeSession:
    """Returns queued responses (or raises queued errors) in order."""

    def __init__(self, *responses: FakeResponse | Exception) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def _next(self, **kwargs: Any) -> FakeResponse:
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        return self._next(**kwargs)

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        return self._next(**kwargs)


AWS = AwsCredentials(
    access_key_id="AKIDEXAMPLE",
    secret_key="secret",
    session_token="token",
    expiration=datetime(2030, 1, 1, tzinfo=UTC),
    identity_id="ap-southeast-2:abc",
)


async def test_authorize_success_disables_redirects() -> None:
    session = FakeSession(FakeResponse(200, {"principal": "x"}))
    await authorize_device(session, AWS)  # type: ignore[arg-type]
    assert session.calls[0]["allow_redirects"] is False
    assert session.calls[0]["timeout"] is not None


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, AuthError),
        (403, AuthError),
        (404, AuthError),
        (302, AuthError),
        (429, CannotConnect),
        (500, CannotConnect),
        (503, CannotConnect),
    ],
)
async def test_authorize_rejects_non_success(
    status: int, error: type[Exception]
) -> None:
    session = FakeSession(FakeResponse(status, {"message": SECRET}))
    with pytest.raises(error) as exc:
        await authorize_device(session, AWS)  # type: ignore[arg-type]
    assert SECRET not in str(exc.value)


async def test_authorize_network_error_is_transient() -> None:
    session = FakeSession(aiohttp.ClientConnectionError("down"))
    with pytest.raises(CannotConnect):
        await authorize_device(session, AWS)  # type: ignore[arg-type]


async def test_authorize_debug_log_omits_body(caplog) -> None:
    caplog.set_level("DEBUG")
    session = FakeSession(FakeResponse(200, {"secret": SECRET}))
    await authorize_device(session, AWS)  # type: ignore[arg-type]
    assert SECRET not in caplog.text


async def test_identity_error_reports_type_not_body() -> None:
    body = {"__type": "NotAuthorizedException", "message": SECRET}
    session = FakeSession(FakeResponse(400, body))
    with pytest.raises(AuthError) as exc:
        await get_aws_credentials(session, "id-token")  # type: ignore[arg-type]
    assert "NotAuthorizedException" in str(exc.value)
    assert SECRET not in str(exc.value)
    assert session.calls[0]["allow_redirects"] is False


async def test_identity_server_error_is_transient() -> None:
    session = FakeSession(FakeResponse(503, "<html>busy</html>"))
    with pytest.raises(CannotConnect):
        await get_aws_credentials(session, "id-token")  # type: ignore[arg-type]


async def test_identity_success() -> None:
    session = FakeSession(
        FakeResponse(200, {"IdentityId": "ap-southeast-2:abc"}),
        FakeResponse(
            200,
            {
                "IdentityId": "ap-southeast-2:abc",
                "Credentials": {
                    "AccessKeyId": "AK",
                    "SecretKey": "SK",
                    "SessionToken": "ST",
                    "Expiration": 1900000000,
                },
            },
        ),
    )
    creds = await get_aws_credentials(session, "id-token")  # type: ignore[arg-type]
    assert creds.identity_id == "ap-southeast-2:abc"
    assert creds.session_token == "ST"

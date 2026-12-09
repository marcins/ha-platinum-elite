"""AWS IoT MQTT-over-WebSocket helpers (SigV4 presigned URL)."""

from __future__ import annotations

import hashlib
import hmac
import ssl
from datetime import UTC, datetime
from urllib.parse import quote

import aiomqtt

from .auth import AwsCredentials
from .const import MQTT_HOST, MQTT_PATH, MQTT_PORT, MQTT_SERVICE, REGION, mqtt_client_id


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def presign_iot_url(
    creds: AwsCredentials,
    *,
    host: str = MQTT_HOST,
    path: str = MQTT_PATH,
    now: datetime | None = None,
    expires: int = 300,
) -> tuple[str, str]:
    """Presign the AWS IoT WebSocket endpoint; returns ``(host, path_with_query)``.

    What IS signed (the canonical request):
      * method ``GET`` and the path ``/mqtt``
      * query params X-Amz-Algorithm, X-Amz-Credential, X-Amz-Date,
        X-Amz-Expires and X-Amz-SignedHeaders (sorted, URI-encoded)
      * header ``host`` only (SignedHeaders=host)
      * payload hash of the empty string

    What is NOT signed: X-Amz-Security-Token. AWS IoT requires it appended to
    the query string AFTER the signature, so it is deliberately left out of
    the canonical query and added last. X-Amz-Signature is also appended after
    signing, as the penultimate parameter.
    """
    now = now or datetime.now(UTC)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date = now.strftime("%Y%m%d")
    scope = f"{date}/{REGION}/{MQTT_SERVICE}/aws4_request"

    params = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{creds.access_key_id}/{scope}",
        "X-Amz-Date": amz_date,
        "X-Amz-Expires": str(expires),
        "X-Amz-SignedHeaders": "host",
    }
    canonical_query = "&".join(
        f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in sorted(params.items())
    )
    canonical_request = "\n".join(
        [
            "GET",
            path,
            canonical_query,
            f"host:{host}\n",  # canonical headers block ends with a blank line
            "host",
            hashlib.sha256(b"").hexdigest(),
        ]
    )
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode()).hexdigest(),
        ]
    )
    key = _hmac(f"AWS4{creds.secret_key}".encode(), date)
    for part in (REGION, MQTT_SERVICE, "aws4_request"):
        key = _hmac(key, part)
    signature = hmac.new(key, string_to_sign.encode(), hashlib.sha256).hexdigest()

    query = (
        f"{canonical_query}&X-Amz-Signature={signature}"
        f"&X-Amz-Security-Token={quote(creds.session_token, safe='')}"
    )
    return host, f"{path}?{query}"


def build_mqtt_client(
    creds: AwsCredentials,
    username: str,
    ssl_context: ssl.SSLContext | None = None,
) -> aiomqtt.Client:
    """Build an (unconnected) aiomqtt client for the IoT WebSocket endpoint.

    No MQTT username/password: auth is entirely in the presigned URL. Pass
    ``ssl_context`` to avoid ``ssl.create_default_context()`` blocking the
    event loop.
    """
    host, path_with_query = presign_iot_url(creds)
    return aiomqtt.Client(
        hostname=host,
        port=MQTT_PORT,
        identifier=mqtt_client_id(username),
        clean_session=False,
        protocol=aiomqtt.ProtocolVersion.V311,
        transport="websockets",
        websocket_path=path_with_query,
        tls_context=ssl_context or ssl.create_default_context(),
        keepalive=60,
    )

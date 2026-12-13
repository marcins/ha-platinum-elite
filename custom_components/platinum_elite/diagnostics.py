"""Diagnostics for Platinum Elite."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.core import HomeAssistant

from .coordinator import PlatinumEliteConfigEntry

# Entry credentials, plus identifiers that tie an export to one household's
# hardware (the thing name embeds the serial). Applied to shadows as well.
TO_REDACT = {
    "password",
    "username",
    "identity_id",
    "thing_name",
    "serial",
    "serialNumberId",
}


def _scrub(value: Any, secrets: list[str]) -> Any:
    """Replace known identifiers inside free-text values such as lastError."""
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, REDACTED)
        return value
    if isinstance(value, dict):
        return {k: _scrub(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v, secrets) for v in value]
    return value


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PlatinumEliteConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    # Longest first, so the thing name (which contains the serial) goes whole.
    secrets = sorted(
        {str(entry.data[k]) for k in TO_REDACT if entry.data.get(k)},
        key=len,
        reverse=True,
    )
    shadows = async_redact_data(coordinator.connection.state.snapshot(), TO_REDACT)
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "connected": coordinator.connected,
        "shadows": _scrub(shadows, secrets),
    }

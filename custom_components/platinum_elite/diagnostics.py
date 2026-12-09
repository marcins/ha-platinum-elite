"""Diagnostics for Platinum Elite."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .coordinator import PlatinumEliteConfigEntry

TO_REDACT = {"password", "username", "identity_id"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PlatinumEliteConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "connected": coordinator.connected,
        "shadows": coordinator.connection.state.snapshot(),
    }

"""The Platinum Elite air conditioning integration."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util.ssl import get_default_context

from .api import Credentials, PlatinumEliteConnection
from .coordinator import PlatinumEliteConfigEntry, PlatinumEliteCoordinator
from .entity import main_device_info

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.CLIMATE,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
]

__all__ = [
    "PlatinumEliteConfigEntry",
    "async_migrate_entry",
    "async_setup_entry",
    "async_unload_entry",
]


async def async_migrate_entry(
    hass: HomeAssistant, entry: PlatinumEliteConfigEntry
) -> bool:
    """Migrate an older config entry."""
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        # 1.2: zones can now be switched to percentage control from Home
        # Assistant, so the damper position is no longer hidden. Re-enable
        # it where the integration disabled it; a user's own choice stays.
        registry = er.async_get(hass)
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
            if (
                entity.unique_id.endswith("_damper_position")
                and entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            ):
                registry.async_update_entity(entity.entity_id, disabled_by=None)
        hass.config_entries.async_update_entry(entry, minor_version=2)
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: PlatinumEliteConfigEntry
) -> bool:
    """Set up Platinum Elite from a config entry."""
    connection = PlatinumEliteConnection(
        async_get_clientsession(hass),
        Credentials.from_dict(dict(entry.data)),
        ssl_context=get_default_context(),
    )
    coordinator = PlatinumEliteCoordinator(hass, entry, connection)
    await coordinator.async_start()
    entry.runtime_data = coordinator

    # Zone sub-devices point at the main device, so register that first.
    device = dr.async_get(hass).async_get_or_create_from_info(
        config_entry_id=entry.entry_id, device_info=main_device_info(coordinator)
    )
    coordinator.main_device_id = device.id
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: PlatinumEliteConfigEntry
) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded

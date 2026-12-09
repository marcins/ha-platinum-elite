"""Push-based coordinator wrapping the cloud connection."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import aiomqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import (
    AirCon,
    AuthError,
    PlatinumEliteConnection,
    PlatinumEliteError,
    System,
    Zone,
)
from .const import CONNECT_TIMEOUT, DOMAIN

_LOGGER = logging.getLogger(__name__)

type PlatinumEliteConfigEntry = ConfigEntry[PlatinumEliteCoordinator]


@dataclass(frozen=True, slots=True)
class PlatinumEliteData:
    """Parsed view of the cached shadows."""

    system: System
    ac: AirCon
    zones: dict[int, Zone]


class PlatinumEliteCoordinator(DataUpdateCoordinator[PlatinumEliteData]):
    """Receives pushed shadow updates; there is no polling."""

    config_entry: PlatinumEliteConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: PlatinumEliteConfigEntry,
        connection: PlatinumEliteConnection,
    ) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=None
        )
        self.connection = connection
        self.serial: str = entry.data["serial"]
        self.connected = False
        # Set by async_setup_entry once the main device is registered.
        self.main_device_id: str | None = None
        self._ready: asyncio.Future[None] | None = None
        connection.on_state = self._handle_state
        connection.on_available = self._handle_available
        connection.on_unpair = self._handle_unpair
        connection.on_auth_error = self._handle_auth_error

    # -- lifecycle ---------------------------------------------------------

    async def async_start(self) -> None:
        """Start the connection and wait for the first complete state."""
        self._ready = self.hass.loop.create_future()
        self.connection.start()
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT):
                await self._ready
        except TimeoutError as err:
            await self.connection.stop()
            raise ConfigEntryNotReady(
                "Timed out waiting for the Platinum Elite tablet"
            ) from err
        except AuthError as err:
            await self.connection.stop()
            raise ConfigEntryAuthFailed(str(err)) from err

    async def async_stop(self) -> None:
        await self.connection.stop()

    # -- connection callbacks ---------------------------------------------

    def _handle_state(self, shadow: str) -> None:
        state = self.connection.state
        if not state.complete:
            return
        self.async_set_updated_data(
            PlatinumEliteData(
                system=System.from_reported(state.get("system")),
                ac=AirCon.from_reported(state.get("ac")),
                zones=Zone.all_from_reported(state.get("zones")),
            )
        )
        if self._ready is not None and not self._ready.done():
            self._ready.set_result(None)

    def _handle_available(self, available: bool) -> None:
        self.connected = available
        self.async_update_listeners()

    def _handle_auth_error(self, err: AuthError) -> None:
        self.connected = False
        if self._ready is not None and not self._ready.done():
            self._ready.set_exception(err)
            return
        self.async_update_listeners()
        self.config_entry.async_start_reauth(self.hass)

    def _handle_unpair(self) -> None:
        self._handle_auth_error(AuthError("Tablet removed this integration"))

    # -- commands ----------------------------------------------------------

    async def _command(self, name: str, *args: int, **fields: object) -> None:
        try:
            await getattr(self.connection, name)(*args, **fields)
        except (PlatinumEliteError, aiomqtt.MqttError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def async_set_system(self, **fields: object) -> None:
        await self._command("set_system", **fields)

    async def async_set_ac(self, **fields: object) -> None:
        await self._command("set_ac", **fields)

    async def async_set_zone(self, zone_id: int, **fields: object) -> None:
        await self._command("set_zone", zone_id, **fields)

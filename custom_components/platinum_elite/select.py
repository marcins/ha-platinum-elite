"""Favourite (scene) select."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import PlatinumEliteConfigEntry, PlatinumEliteCoordinator
from .entity import PlatinumEliteEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PlatinumEliteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    if coordinator.data.system.has_favourites:
        async_add_entities([FavouriteSelect(coordinator)])


class FavouriteSelect(PlatinumEliteEntity, SelectEntity):
    _attr_translation_key = "favourite"

    def __init__(self, coordinator: PlatinumEliteCoordinator) -> None:
        super().__init__(coordinator, "favourite")

    @property
    def options(self) -> list[str]:
        return [fav.name for fav in self.data.system.favourites]

    @property
    def current_option(self) -> str | None:
        fav = self.data.system.active_favourite
        return fav.name if fav else None

    async def async_select_option(self, option: str) -> None:
        for fav in self.data.system.favourites:
            if fav.name == option:
                await self.coordinator.async_set_system(currentFavourite=fav.id)
                return
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="unknown_favourite",
            translation_placeholders={"favourite": option},
        )

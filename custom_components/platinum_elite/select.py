"""Favourite (scene) and zone control mode selects."""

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
    entities: list[SelectEntity] = [
        ZoneControlSelect(coordinator, zid) for zid in coordinator.data.zones
    ]
    if coordinator.data.system.has_favourites:
        entities.append(FavouriteSelect(coordinator))
    async_add_entities(entities)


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


CONTROL_TEMPERATURE = "temperature"
CONTROL_PERCENTAGE = "percentage"


class ZoneControlSelect(PlatinumEliteEntity, SelectEntity):
    """Whether a zone is controlled by target temperature or damper percentage.

    The zone's climate entity offers a target temperature only in temperature
    mode, and its damper position number only in percentage mode; both follow
    the mode as soon as the tablet reports it.
    """

    _attr_translation_key = "zone_control"

    def __init__(self, coordinator: PlatinumEliteCoordinator, zone_id: int) -> None:
        super().__init__(coordinator, "control_mode", zone_id)

    @property
    def _has_sensor(self) -> bool:
        return self.zone.has_rf_sensor or self.zone.has_wired_sensor

    @property
    def options(self) -> list[str]:
        # Temperature control needs the zone's own sensor. Keep the current
        # mode listed so the state stays valid if a sensor is removed.
        if self._has_sensor or self.zone.set_mode:
            return [CONTROL_TEMPERATURE, CONTROL_PERCENTAGE]
        return [CONTROL_PERCENTAGE]

    @property
    def current_option(self) -> str:
        return CONTROL_TEMPERATURE if self.zone.set_mode else CONTROL_PERCENTAGE

    async def async_select_option(self, option: str) -> None:
        if option == CONTROL_TEMPERATURE and not self._has_sensor:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="zone_without_sensor",
                translation_placeholders={"zone": self.zone.name},
            )
        await self.coordinator.async_set_zone(
            self._zone_id, mode=option == CONTROL_TEMPERATURE
        )

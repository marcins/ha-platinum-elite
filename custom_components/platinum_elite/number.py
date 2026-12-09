"""Zone damper position."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PlatinumEliteConfigEntry, PlatinumEliteCoordinator
from .entity import PlatinumEliteEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PlatinumEliteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        ZoneDamperNumber(coordinator, zid) for zid in coordinator.data.zones
    )


class ZoneDamperNumber(PlatinumEliteEntity, NumberEntity):
    _attr_translation_key = "damper_position"
    _attr_entity_registry_enabled_default = False
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, coordinator: PlatinumEliteCoordinator, zone_id: int) -> None:
        super().__init__(coordinator, "damper_position", zone_id)

    @property
    def available(self) -> bool:
        # Only meaningful in manual damper mode.
        return super().available and not self.zone.set_mode

    @property
    def native_value(self) -> float:
        return self.zone.manual_position

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_zone(self._zone_id, manualPosition=int(value))

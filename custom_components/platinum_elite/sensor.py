"""Sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .coordinator import (
    PlatinumEliteConfigEntry,
    PlatinumEliteCoordinator,
    PlatinumEliteData,
)
from .entity import PlatinumEliteEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class PlatinumEliteSensorDescription(SensorEntityDescription):
    value_fn: Callable[[PlatinumEliteData], StateType]


_TEMPERATURE = {
    "device_class": SensorDeviceClass.TEMPERATURE,
    "state_class": SensorStateClass.MEASUREMENT,
    "native_unit_of_measurement": UnitOfTemperature.CELSIUS,
}

SYSTEM_SENSORS: tuple[PlatinumEliteSensorDescription, ...] = (
    PlatinumEliteSensorDescription(
        key="ac_reference_temperature",
        translation_key="ac_reference_temperature",
        value_fn=lambda d: d.ac.reference_temp,
        **_TEMPERATURE,
    ),
    PlatinumEliteSensorDescription(
        key="duct_temperature",
        translation_key="duct_temperature",
        value_fn=lambda d: d.system.duct_temperature,
        **_TEMPERATURE,
    ),
    PlatinumEliteSensorDescription(
        key="system_status",
        translation_key="system_status",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.system.status,
    ),
)

ZONE_TEMPERATURE = SensorEntityDescription(
    key="temperature", translation_key="zone_temperature", **_TEMPERATURE
)

ZONE_DAMPER_OPENING = SensorEntityDescription(
    key="damper_opening",
    translation_key="damper_opening",
    native_unit_of_measurement=PERCENTAGE,
    state_class=SensorStateClass.MEASUREMENT,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PlatinumEliteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        PlatinumEliteSensor(coordinator, desc) for desc in SYSTEM_SENSORS
    ]
    entities.extend(
        ZoneTemperatureSensor(coordinator, zid) for zid in coordinator.data.zones
    )
    entities.extend(
        ZoneDamperOpeningSensor(coordinator, zid) for zid in coordinator.data.zones
    )
    async_add_entities(entities)


class PlatinumEliteSensor(PlatinumEliteEntity, SensorEntity):
    entity_description: PlatinumEliteSensorDescription

    def __init__(
        self,
        coordinator: PlatinumEliteCoordinator,
        description: PlatinumEliteSensorDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> StateType:
        return self.entity_description.value_fn(self.data)


class ZoneTemperatureSensor(PlatinumEliteEntity, SensorEntity):
    entity_description = ZONE_TEMPERATURE

    def __init__(self, coordinator: PlatinumEliteCoordinator, zone_id: int) -> None:
        super().__init__(coordinator, ZONE_TEMPERATURE.key, zone_id)

    @property
    def native_value(self) -> float | None:
        return self.zone.temperature


class ZoneDamperOpeningSensor(PlatinumEliteEntity, SensorEntity):
    """Actual damper position reported by the controller (moves gradually)."""

    entity_description = ZONE_DAMPER_OPENING

    def __init__(self, coordinator: PlatinumEliteCoordinator, zone_id: int) -> None:
        super().__init__(coordinator, ZONE_DAMPER_OPENING.key, zone_id)

    @property
    def native_value(self) -> int | None:
        level = self.zone.position_level
        return None if level is None else level * 10

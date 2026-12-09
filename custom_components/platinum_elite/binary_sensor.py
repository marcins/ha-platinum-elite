"""Binary sensors."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Zone
from .coordinator import (
    PlatinumEliteConfigEntry,
    PlatinumEliteCoordinator,
    PlatinumEliteData,
)
from .entity import PlatinumEliteEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class SystemBinarySensorDescription(BinarySensorEntityDescription):
    value_fn: Callable[[PlatinumEliteData], bool]
    attrs_fn: Callable[[PlatinumEliteData], dict[str, Any]] | None = None


@dataclass(frozen=True, kw_only=True)
class ZoneBinarySensorDescription(BinarySensorEntityDescription):
    value_fn: Callable[[Zone], bool]
    # Only create the entity for zones where this returns True.
    applies_fn: Callable[[Zone], bool] = lambda zone: True


SYSTEM_SENSORS: tuple[SystemBinarySensorDescription, ...] = (
    SystemBinarySensorDescription(
        key="cloud_connected",
        translation_key="cloud_connected",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.system.connected,
    ),
    SystemBinarySensorDescription(
        key="ac_fault",
        translation_key="ac_fault",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda d: d.ac.has_fault,
        attrs_fn=lambda d: {
            "error_code": d.ac.error_code,
            "error_message": d.ac.error_msg,
        },
    ),
    # The controller reaches the AC through a Modbus (Intesis) gateway; this
    # drops out briefly now and then, which the app shows as INTESIS_FAULT.
    SystemBinarySensorDescription(
        key="ac_connection",
        translation_key="ac_connection",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.ac.is_available,
    ),
    SystemBinarySensorDescription(
        key="system_fault",
        translation_key="system_fault",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.system.has_error,
    ),
    SystemBinarySensorDescription(
        key="duct_sensor_fault",
        translation_key="duct_sensor_fault",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.system.duct_sensor_fault,
    ),
)

ZONE_SENSORS: tuple[ZoneBinarySensorDescription, ...] = (
    ZoneBinarySensorDescription(
        key="fault",
        translation_key="zone_fault",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda z: z.has_fault,
    ),
    ZoneBinarySensorDescription(
        key="battery_low",
        translation_key="zone_battery_low",
        device_class=BinarySensorDeviceClass.BATTERY,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda z: z.low_battery,
        applies_fn=lambda z: z.has_rf_sensor,
    ),
    # The controller picks a relief (spill) zone on its own to protect the
    # ducting; this shows which zone it is currently dumping air into.
    ZoneBinarySensorDescription(
        key="relief_active",
        translation_key="zone_relief_active",
        value_fn=lambda z: z.is_relief_active,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PlatinumEliteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        SystemBinarySensor(coordinator, desc) for desc in SYSTEM_SENSORS
    ]
    for zid, zone in coordinator.data.zones.items():
        entities.extend(
            ZoneBinarySensor(coordinator, desc, zid)
            for desc in ZONE_SENSORS
            if desc.applies_fn(zone)
        )
    async_add_entities(entities)


class SystemBinarySensor(PlatinumEliteEntity, BinarySensorEntity):
    entity_description: SystemBinarySensorDescription

    def __init__(
        self,
        coordinator: PlatinumEliteCoordinator,
        description: SystemBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        return self.entity_description.value_fn(self.data)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.data)


class ZoneBinarySensor(PlatinumEliteEntity, BinarySensorEntity):
    entity_description: ZoneBinarySensorDescription

    def __init__(
        self,
        coordinator: PlatinumEliteCoordinator,
        description: ZoneBinarySensorDescription,
        zone_id: int,
    ) -> None:
        super().__init__(coordinator, description.key, zone_id)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        return self.entity_description.value_fn(self.zone)

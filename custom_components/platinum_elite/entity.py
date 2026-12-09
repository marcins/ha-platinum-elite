"""Shared entity base."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import Zone
from .const import DOMAIN
from .coordinator import PlatinumEliteCoordinator, PlatinumEliteData


def main_device_info(coordinator: PlatinumEliteCoordinator) -> DeviceInfo:
    data = coordinator.data
    return DeviceInfo(
        identifiers={(DOMAIN, coordinator.serial)},
        name="Platinum Elite",
        manufacturer="Platinum Elite",
        model=data.ac.model,
        sw_version=data.system.version_name,
    )


class PlatinumEliteEntity(CoordinatorEntity[PlatinumEliteCoordinator]):
    """Entity on the main device, or on a zone sub-device when ``zone_id`` is set."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: PlatinumEliteCoordinator,
        key: str,
        zone_id: int | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._zone_id = zone_id
        serial = coordinator.serial
        suffix = key if zone_id is None else f"zone_{zone_id}_{key}"
        self._attr_unique_id = f"{serial}_{suffix}"
        if zone_id is None:
            self._attr_device_info = main_device_info(coordinator)
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, f"{serial}_zone_{zone_id}")},
                name=coordinator.data.zones[zone_id].name,
                via_device_id=coordinator.main_device_id,
            )

    @property
    def data(self) -> PlatinumEliteData:
        return self.coordinator.data

    @property
    def zone(self) -> Zone:
        """The zone this entity belongs to (only valid for zone entities)."""
        assert self._zone_id is not None
        return self.data.zones[self._zone_id]

    @property
    def available(self) -> bool:
        if not (self.coordinator.connected and self.coordinator.data is not None):
            return False
        return self._zone_id is None or self._zone_id in self.coordinator.data.zones

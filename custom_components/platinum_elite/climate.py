"""Climate entities: the main air conditioner and one per zone."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    FAN_AUTO,
    FAN_HIGH,
    FAN_LOW,
    FAN_MEDIUM,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import models
from .coordinator import PlatinumEliteConfigEntry, PlatinumEliteCoordinator
from .entity import PlatinumEliteEntity

PARALLEL_UPDATES = 0

FAN_TURBO = "turbo"

MODE_TO_HVAC: dict[int, HVACMode] = {
    models.MODE_AUTO: HVACMode.HEAT_COOL,
    models.MODE_HEAT: HVACMode.HEAT,
    models.MODE_DRY: HVACMode.DRY,
    models.MODE_FAN: HVACMode.FAN_ONLY,
    models.MODE_COOL: HVACMode.COOL,
}
HVAC_TO_MODE = {v: k for k, v in MODE_TO_HVAC.items()}

SPEED_TO_FAN: dict[int, str] = {
    models.FAN_AUTO: FAN_AUTO,
    models.FAN_LOW: FAN_LOW,
    models.FAN_MEDIUM: FAN_MEDIUM,
    models.FAN_HIGH: FAN_HIGH,
    models.FAN_TURBO: FAN_TURBO,
}
FAN_TO_SPEED = {v: k for k, v in SPEED_TO_FAN.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PlatinumEliteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[ClimateEntity] = [AirConClimate(coordinator)]
    entities.extend(ZoneClimate(coordinator, zid) for zid in coordinator.data.zones)
    async_add_entities(entities)


class AirConClimate(PlatinumEliteEntity, ClimateEntity):
    """The air conditioner itself."""

    _attr_name = None
    _attr_translation_key = "air_conditioner"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 1

    def __init__(self, coordinator: PlatinumEliteCoordinator) -> None:
        super().__init__(coordinator, "climate")

    @property
    def hvac_modes(self) -> list[HVACMode]:
        modes = [HVACMode.OFF]
        for mode in self.data.ac.configured_modes:
            hvac = MODE_TO_HVAC.get(mode)
            if hvac is not None and hvac not in modes:
                modes.append(hvac)
        return modes

    @property
    def hvac_mode(self) -> HVACMode | None:
        data = self.data
        if not (data.system.is_on and data.ac.is_on):
            return HVACMode.OFF
        return MODE_TO_HVAC.get(data.ac.mode)

    @property
    def supported_features(self) -> ClimateEntityFeature:
        features = ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        if self.data.ac.configured_speeds:
            features |= ClimateEntityFeature.FAN_MODE
        if self.data.ac.mode not in (models.MODE_DRY, models.MODE_FAN):
            features |= ClimateEntityFeature.TARGET_TEMPERATURE
        return features

    @property
    def native_current_temperature(self) -> float | None:
        return self.data.ac.reference_temp

    @property
    def native_target_temperature(self) -> float | None:
        return self.data.ac.set_point

    @property
    def min_temp(self) -> float:
        return self.data.ac.min_setpoint

    @property
    def max_temp(self) -> float:
        return self.data.ac.max_setpoint

    @property
    def fan_modes(self) -> list[str]:
        return [
            SPEED_TO_FAN[s] for s in self.data.ac.configured_speeds if s in SPEED_TO_FAN
        ]

    @property
    def fan_mode(self) -> str | None:
        return SPEED_TO_FAN.get(self.data.ac.fan_speed)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is not None:
            await self.coordinator.async_set_ac(setPoint=round(temperature))

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        await self.coordinator.async_set_ac(fanSpeed=FAN_TO_SPEED[fan_mode])

    async def _async_power_on(self) -> None:
        if not self.data.system.is_on:
            await self.coordinator.async_set_system(isOn=True)
        if not self.data.ac.is_on:
            await self.coordinator.async_set_ac(isOn=True)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.async_set_system(isOn=False)
            return
        await self._async_power_on()
        mode = HVAC_TO_MODE[hvac_mode]
        if self.data.ac.mode != mode:
            await self.coordinator.async_set_ac(mode=mode)

    async def async_turn_on(self) -> None:
        await self._async_power_on()

    async def async_turn_off(self) -> None:
        await self.coordinator.async_set_system(isOn=False)


class ZoneClimate(PlatinumEliteEntity, ClimateEntity):
    """One damper zone."""

    _attr_name = None
    _attr_translation_key = "zone"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 1

    def __init__(self, coordinator: PlatinumEliteCoordinator, zone_id: int) -> None:
        super().__init__(coordinator, "climate", zone_id)

    @property
    def _active_mode(self) -> HVACMode:
        """The AC's mode, or fan only while the AC is off."""
        data = self.data
        if data.system.is_on and data.ac.is_on:
            return MODE_TO_HVAC.get(data.ac.mode, HVACMode.FAN_ONLY)
        return HVACMode.FAN_ONLY

    @property
    def hvac_modes(self) -> list[HVACMode]:
        return [HVACMode.OFF, self._active_mode]

    @property
    def hvac_mode(self) -> HVACMode | None:
        return self._active_mode if self.zone.is_on else HVACMode.OFF

    @property
    def supported_features(self) -> ClimateEntityFeature:
        features = ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        if self.zone.set_mode:
            features |= ClimateEntityFeature.TARGET_TEMPERATURE
        return features

    @property
    def native_current_temperature(self) -> float | None:
        return self.zone.temperature

    @property
    def native_target_temperature(self) -> float | None:
        return self.zone.auto_temperature

    @property
    def min_temp(self) -> float:
        return self.data.ac.min_setpoint

    @property
    def max_temp(self) -> float:
        return self.data.ac.max_setpoint

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is not None:
            await self.coordinator.async_set_zone(
                self._zone_id, autoTemperature=round(temperature)
            )

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self.coordinator.async_set_zone(
            self._zone_id, isOn=hvac_mode != HVACMode.OFF
        )

    async def async_turn_on(self) -> None:
        await self.coordinator.async_set_zone(self._zone_id, isOn=True)

    async def async_turn_off(self) -> None:
        await self.coordinator.async_set_zone(self._zone_id, isOn=False)

"""Typed, tolerant views over the reported shadow documents."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MODE_AUTO = 0
MODE_HEAT = 1
MODE_DRY = 2
MODE_FAN = 3
MODE_COOL = 4

FAN_AUTO = 0
FAN_LOW = 1
FAN_MEDIUM = 2
FAN_HIGH = 3
FAN_TURBO = 4

NO_FAVOURITE = 4294967295


def _ints(value: Any) -> tuple[int, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(v for v in value if isinstance(v, int) and not isinstance(v, bool))


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


@dataclass(frozen=True, slots=True)
class Favourite:
    id: int
    name: str
    selected: bool = False

    @classmethod
    def from_reported(cls, data: Mapping[str, Any]) -> Favourite:
        return cls(
            id=int(data.get("id", NO_FAVOURITE)),
            name=str(data.get("name", "")),
            selected=bool(data.get("selected", False)),
        )


@dataclass(frozen=True, slots=True)
class System:
    is_on: bool = False
    connected: bool = False
    status: str | None = None
    system_mode: str | None = None
    duct_temperature: float | None = None
    has_error: bool = False
    duct_sensor_fault: bool = False
    serial: str | None = None
    version_name: str | None = None
    current_favourite: int = NO_FAVOURITE
    favourites: tuple[Favourite, ...] = ()
    has_favourites: bool = False

    @classmethod
    def from_reported(cls, data: Mapping[str, Any]) -> System:
        raw_favs = data.get("favourites")
        favs = tuple(
            Favourite.from_reported(f)
            for f in (raw_favs if isinstance(raw_favs, list) else [])
            if isinstance(f, dict) and "id" in f
        )
        features = data.get("features")
        serial = data.get("serialNumberId")
        return cls(
            is_on=bool(data.get("isOn", False)),
            connected=bool(data.get("connected", False)),
            status=data.get("status"),
            system_mode=data.get("systemMode"),
            duct_temperature=_num(data.get("ductTemperature")),
            has_error=bool(data.get("hasError", False)),
            duct_sensor_fault=bool(data.get("ductSensorFault", False)),
            serial=None if serial is None else str(serial),
            version_name=data.get("versionName"),
            current_favourite=int(data.get("currentFavourite", NO_FAVOURITE)),
            favourites=favs,
            has_favourites=bool(
                isinstance(features, dict) and features.get("favourites")
            ),
        )

    @property
    def active_favourite(self) -> Favourite | None:
        for fav in self.favourites:
            if fav.id == self.current_favourite:
                return fav
        return None


@dataclass(frozen=True, slots=True)
class AirCon:
    is_on: bool = False
    mode: int = MODE_COOL
    fan_speed: int = FAN_AUTO
    set_point: float | None = None
    reference_temp: float | None = None
    name: str = "Air Conditioner"
    model: str | None = None
    configured_modes: tuple[int, ...] = ()
    configured_speeds: tuple[int, ...] = ()
    cooling_min: float = 16
    cooling_max: float = 30
    heating_min: float = 16
    heating_max: float = 30
    auto_min: float | None = None
    auto_max: float | None = None
    error_code: int = 0
    error_msg: str | None = None
    alarm: bool = False
    is_available: bool = True

    @classmethod
    def from_reported(cls, data: Mapping[str, Any]) -> AirCon:
        def limit(key: str, default: float) -> float:
            value = _num(data.get(key))
            return default if value is None else value

        return cls(
            is_on=bool(data.get("isOn", False)),
            mode=int(data.get("mode", MODE_COOL)),
            fan_speed=int(data.get("fanSpeed", FAN_AUTO)),
            set_point=_num(data.get("setPoint")),
            reference_temp=_num(data.get("referenceTemp")),
            name=str(data.get("name", "Air Conditioner")),
            model=data.get("model"),
            configured_modes=_ints(data.get("configuredModes")),
            configured_speeds=_ints(data.get("configuredSpeeds")),
            cooling_min=limit("coolingMin", 16),
            cooling_max=limit("coolingMax", 30),
            heating_min=limit("heatingMin", 16),
            heating_max=limit("heatingMax", 30),
            auto_min=_num(data.get("autoMin")),
            auto_max=_num(data.get("autoMax")),
            error_code=int(data.get("errorCode", 0) or 0),
            error_msg=data.get("errorMsg"),
            alarm=bool(data.get("alarm", False)),
            is_available=bool(data.get("isAvailable", True)),
        )

    @property
    def min_setpoint(self) -> float:
        return self.setpoint_limits(self.mode)[0]

    @property
    def max_setpoint(self) -> float:
        return self.setpoint_limits(self.mode)[1]

    def setpoint_limits(self, mode: int) -> tuple[float, float]:
        """Heat uses heating limits, auto uses auto (or cooling), else cooling."""
        if mode == MODE_HEAT:
            return self.heating_min, self.heating_max
        if (
            mode == MODE_AUTO
            and self.auto_min is not None
            and self.auto_max is not None
        ):
            return self.auto_min, self.auto_max
        return self.cooling_min, self.cooling_max

    @property
    def has_fault(self) -> bool:
        # Unit faults only. Gateway dropouts (isAvailable false) are reported
        # separately, because they are usually brief and recover on their own.
        return self.error_code > 0 or self.alarm


@dataclass(frozen=True, slots=True)
class Zone:
    id: int
    name: str = ""
    is_on: bool = False
    set_mode: bool = False
    manual_position: int = 0
    position_level: int | None = None  # actual damper position, tenths (0-10)
    auto_temperature: float | None = None
    temperature: float | None = None
    has_rf_sensor: bool = False
    has_wired_sensor: bool = False
    has_error: bool = False
    in_error: bool = False
    has_wired_sensor_error: bool = False
    has_rf_sensor_error: bool = False
    has_low_battery_error: bool = False
    is_relief_active: bool = False

    @classmethod
    def from_reported(cls, data: Mapping[str, Any], zone_id: int | None = None) -> Zone:
        zid = (
            int(data["id"]) if "id" in data else (zone_id if zone_id is not None else 0)
        )
        return cls(
            id=zid,
            name=str(data.get("name") or f"Zone {zid}"),
            is_on=bool(data.get("isOn", False)),
            set_mode=bool(data.get("mode", False)),
            manual_position=int(data.get("manualPosition", 0) or 0),
            position_level=(
                int(data["positionLevel"])
                if data.get("positionLevel") is not None
                else None
            ),
            auto_temperature=_num(data.get("autoTemperature")),
            temperature=_num(data.get("temperature")),
            has_rf_sensor=bool(data.get("hasRFSensor", False)),
            has_wired_sensor=bool(data.get("hasWiredSensor", False)),
            has_error=bool(data.get("hasError", False)),
            in_error=bool(data.get("inError", False)),
            has_wired_sensor_error=bool(data.get("hasWiredSensorError", False)),
            has_rf_sensor_error=bool(data.get("hasRFSensorError", False)),
            has_low_battery_error=bool(data.get("hasLowBatteryError", False)),
            is_relief_active=bool(data.get("isReliefActive", False)),
        )

    @classmethod
    def all_from_reported(cls, data: Mapping[str, Any]) -> dict[int, Zone]:
        zones: dict[int, Zone] = {}
        ids = data.get("zoneIds")
        for zid in _ints(ids):
            raw = data.get(f"zone-{zid}")
            if isinstance(raw, dict):
                zones[zid] = cls.from_reported(raw, zid)
        return zones

    @property
    def has_fault(self) -> bool:
        return (
            self.has_error
            or self.in_error
            or self.has_wired_sensor_error
            or self.has_rf_sensor_error
        )

    @property
    def low_battery(self) -> bool:
        return self.has_rf_sensor and self.has_low_battery_error


def validate_reported(name: str, reported: Mapping[str, Any]) -> None:
    """Raise if a shadow's reported state would not parse into its model.

    Used before a message is committed to the cache, so a bad field cannot
    break parsing later or leave stale values behind a working connection.
    """
    if name == "system":
        System.from_reported(reported)
    elif name == "ac":
        AirCon.from_reported(reported)
    elif name == "zones":
        Zone.all_from_reported(reported)

"""ShadowState and model parsing."""

from custom_components.platinum_elite.api import AirCon, ShadowState, System, Zone
from custom_components.platinum_elite.api.const import shadow_topic
from custom_components.platinum_elite.api.models import NO_FAVOURITE

from .conftest import THING, load_reported, load_shadow


def topic(name: str, suffix: str) -> str:
    return shadow_topic(THING, name, suffix)


def loaded() -> ShadowState:
    state = ShadowState()
    for name in ("system", "zones", "ac", "timers"):
        assert state.apply(topic(name, "get/accepted"), load_shadow(name)) == name
    return state


def test_get_accepted_replaces() -> None:
    state = loaded()
    assert state.complete
    assert state.get("ac")["setPoint"] == 22
    state.apply(topic("ac", "get/accepted"), {"state": {"reported": {"mode": 1}}})
    assert state.get("ac") == {"mode": 1}


def test_update_deep_merges_partial_zone() -> None:
    state = loaded()
    before = state.get("zones")["zone-1"]
    assert (
        state.apply(
            topic("zones", "update/accepted"),
            {"state": {"reported": {"zone-1": {"autoTemperature": 25}}}},
        )
        == "zones"
    )
    zone = state.get("zones")["zone-1"]
    assert zone["autoTemperature"] == 25
    assert zone["name"] == before["name"]
    assert zone["isOn"] is True
    assert state.get("zones")["zone-2"]["name"] == "Zone 2"
    assert state.get("zones")["zoneIds"] == [0, 1, 2, 3, 4, 5]


def test_desired_only_update_ignored() -> None:
    state = loaded()
    snapshot = state.snapshot()
    assert (
        state.apply(
            topic("ac", "update/accepted"),
            {"state": {"desired": {"setPoint": 30}}},
        )
        is None
    )
    assert state.snapshot() == snapshot


def test_other_topics_ignored() -> None:
    state = ShadowState()
    payload = {"state": {"reported": {"a": 1}}}
    assert state.apply(topic("ac", "get/rejected"), payload) is None
    assert state.apply(topic("ac", "update/documents"), payload) is None
    assert state.apply(topic("bogus", "get/accepted"), payload) is None
    assert state.apply("ada/mobile/x/tablet/res", payload) is None
    assert state.apply(topic("ac", "get/accepted"), "not json") is None
    assert not state.complete


def test_snapshot_is_a_copy() -> None:
    state = loaded()
    state.snapshot()["ac"]["setPoint"] = 99
    assert state.get("ac")["setPoint"] == 22


def test_system_model() -> None:
    system = System.from_reported(load_reported("system"))
    assert system.is_on
    assert system.serial == "12345"
    assert system.version_name == "1.7.1"
    assert system.has_favourites
    assert [f.name for f in system.favourites] == ["Favourite 1", "Favourite 2"]
    assert system.active_favourite is not None
    assert system.active_favourite.id == 2
    assert system.duct_temperature == 8.0
    assert (
        System.from_reported({"currentFavourite": 4294967295}).active_favourite is None
    )


def test_ac_model() -> None:
    ac = AirCon.from_reported(load_reported("ac"))
    assert ac.mode == 4
    assert ac.configured_modes == (0, 1, 2, 3, 4)
    assert ac.configured_speeds == (0, 1, 2, 3)
    assert ac.set_point == 22
    assert ac.reference_temp == 23
    assert (ac.min_setpoint, ac.max_setpoint) == (16, 31)
    assert not ac.has_fault


def test_ac_limits_per_mode() -> None:
    ac = AirCon.from_reported(
        {
            "coolingMin": 18,
            "coolingMax": 28,
            "heatingMin": 10,
            "heatingMax": 25,
            "autoMin": 12,
            "autoMax": 26,
        }
    )
    assert ac.setpoint_limits(1) == (10, 25)
    assert ac.setpoint_limits(0) == (12, 26)
    assert ac.setpoint_limits(4) == (18, 28)
    assert ac.setpoint_limits(2) == (18, 28)
    no_auto = AirCon.from_reported({"coolingMin": 18, "coolingMax": 28})
    assert no_auto.setpoint_limits(0) == (18, 28)


def test_ac_fault_flags() -> None:
    assert AirCon.from_reported({"errorCode": 3}).has_fault
    assert AirCon.from_reported({"alarm": True}).has_fault
    # A gateway dropout is not a unit fault; it shows on the connection sensor.
    unreachable = AirCon.from_reported({"isAvailable": False})
    assert not unreachable.has_fault
    assert not unreachable.is_available
    assert not AirCon.from_reported({}).has_fault


def test_zone_models() -> None:
    zones = Zone.all_from_reported(load_reported("zones"))
    assert sorted(zones) == [0, 1, 2, 3, 4, 5]
    assert zones[1].is_on
    assert not zones[0].is_on
    assert zones[1].name == "Zone 1"
    assert zones[1].set_mode
    assert zones[1].auto_temperature == 22
    assert zones[1].temperature == 22.0
    assert not zones[1].has_fault
    assert not zones[1].low_battery


def test_zone_flags_and_tolerance() -> None:
    zone = Zone.from_reported({"hasRFSensor": True, "hasLowBatteryError": True}, 7)
    assert zone.id == 7
    assert zone.name == "Zone 7"
    assert zone.low_battery
    assert not Zone.from_reported({"hasLowBatteryError": True}, 1).low_battery
    assert Zone.from_reported({"hasWiredSensorError": True}, 1).has_fault
    assert Zone.from_reported({"inError": True}, 1).has_fault
    assert Zone.from_reported({"hasRFSensorError": True}, 1).has_fault
    assert Zone.from_reported({"temperature": None}, 1).temperature is None
    assert Zone.all_from_reported({}) == {}
    assert Zone.all_from_reported({"zoneIds": [0]}) == {}
    assert System.from_reported({}).current_favourite == NO_FAVOURITE

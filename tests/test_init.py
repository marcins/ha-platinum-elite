"""Integration setup, entities and services with a fake connection."""

import json
from unittest.mock import patch

import pytest
from homeassistant.components.climate import (
    ATTR_FAN_MODES,
    ATTR_HVAC_MODES,
    ATTR_MAX_TEMP,
    ATTR_MIN_TEMP,
    SERVICE_SET_FAN_MODE,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_TEMPERATURE,
    HVACMode,
)
from homeassistant.components.climate import (
    DOMAIN as CLIMATE_DOMAIN,
)
from homeassistant.components.number import (
    ATTR_VALUE,
    SERVICE_SET_VALUE,
)
from homeassistant.components.number import (
    DOMAIN as NUMBER_DOMAIN,
)
from homeassistant.components.select import (
    ATTR_OPTION,
    ATTR_OPTIONS,
    SERVICE_SELECT_OPTION,
)
from homeassistant.components.select import (
    DOMAIN as SELECT_DOMAIN,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.platinum_elite.const import DOMAIN

from .conftest import SERIAL, FakeConnection, load_reported


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> FakeConnection:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert FakeConnection.instance is not None
    return FakeConnection.instance


def entity_id(hass: HomeAssistant, platform: str, unique_suffix: str) -> str:
    found = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{SERIAL}_{unique_suffix}"
    )
    assert found is not None, unique_suffix
    return found


async def test_setup_entities(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    await setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED

    main = hass.states.get(entity_id(hass, "climate", "climate"))
    assert main is not None
    assert main.state == HVACMode.COOL
    assert main.attributes[ATTR_TEMPERATURE] == 22
    assert main.attributes["current_temperature"] == 23
    assert main.attributes[ATTR_MIN_TEMP] == 16
    assert main.attributes[ATTR_MAX_TEMP] == 31
    assert main.attributes[ATTR_HVAC_MODES] == [
        HVACMode.OFF,
        HVACMode.HEAT_COOL,
        HVACMode.HEAT,
        HVACMode.DRY,
        HVACMode.FAN_ONLY,
        HVACMode.COOL,
    ]
    assert main.attributes[ATTR_FAN_MODES] == ["auto", "low", "medium", "high"]
    assert main.attributes["fan_mode"] == "low"

    zone_states = {}
    for zid in range(6):
        state = hass.states.get(entity_id(hass, "climate", f"zone_{zid}_climate"))
        assert state is not None
        zone_states[zid] = state
        assert state.attributes["friendly_name"] == f"Zone {zid}"
    assert zone_states[1].state == HVACMode.COOL
    assert zone_states[1].attributes[ATTR_TEMPERATURE] == 22
    assert zone_states[1].attributes["current_temperature"] == 22.0
    assert zone_states[0].state == HVACMode.OFF
    assert zone_states[1].attributes[ATTR_HVAC_MODES] == [HVACMode.OFF, HVACMode.COOL]

    reported = load_reported("zones")
    for zid in range(6):
        sensor = hass.states.get(entity_id(hass, "sensor", f"zone_{zid}_temperature"))
        assert sensor is not None
        expected = reported[f"zone-{zid}"]["temperature"]
        assert float(sensor.state) == expected
        damper = hass.states.get(
            entity_id(hass, "sensor", f"zone_{zid}_damper_opening")
        )
        assert damper is not None
        assert int(damper.state) == reported[f"zone-{zid}"]["positionLevel"] * 10

    ref = hass.states.get(entity_id(hass, "sensor", "ac_reference_temperature"))
    assert ref is not None
    assert float(ref.state) == 23
    duct = hass.states.get(entity_id(hass, "sensor", "duct_temperature"))
    assert duct is not None
    assert float(duct.state) == 8.0
    status = hass.states.get(entity_id(hass, "sensor", "system_status"))
    assert status is not None
    assert status.state == "RUNNING"

    select = hass.states.get(entity_id(hass, "select", "favourite"))
    assert select is not None
    assert select.state == "Favourite 2"
    assert select.attributes["options"] == ["Favourite 1", "Favourite 2"]

    cloud = hass.states.get(entity_id(hass, "binary_sensor", "cloud_connected"))
    assert cloud is not None
    assert cloud.state == "on"
    fault = hass.states.get(entity_id(hass, "binary_sensor", "ac_fault"))
    assert fault is not None
    assert fault.state == "off"
    assert fault.attributes["error_code"] == 0
    zone_fault = hass.states.get(entity_id(hass, "binary_sensor", "zone_1_fault"))
    assert zone_fault is not None
    assert zone_fault.state == "off"
    battery = hass.states.get(entity_id(hass, "binary_sensor", "zone_1_battery_low"))
    assert battery is not None
    assert battery.state == "off"
    # The fixture has zone 0 as the active relief zone.
    relief = {
        zid: hass.states.get(
            entity_id(hass, "binary_sensor", f"zone_{zid}_relief_active")
        )
        for zid in range(6)
    }
    assert all(state is not None for state in relief.values())
    assert [zid for zid, state in relief.items() if state.state == "on"] == [0]


async def test_devices(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    await setup(hass, mock_entry)
    registry = dr.async_get(hass)
    main = registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL), mock_entry.entry_id
    )
    assert main is not None
    assert main.name == "Platinum Elite"
    assert main.manufacturer == "Platinum Elite"
    assert main.model == "Daikin VRV/Sky"
    assert main.sw_version == "1.7.1"
    zone = registry.async_get_device_by_identifier(
        (DOMAIN, f"{SERIAL}_zone_2"), mock_entry.entry_id
    )
    assert zone is not None
    assert zone.name == "Zone 2"
    assert zone.via_device_id == main.id


async def test_damper_number_enabled_by_default(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    await setup(hass, mock_entry)
    eid = entity_id(hass, "number", "zone_1_damper_position")
    assert er.async_get(hass).async_get(eid).disabled_by is None
    assert hass.states.get(eid) is not None


@pytest.mark.parametrize(
    ("disabled_by", "expected"),
    [
        (er.RegistryEntryDisabler.INTEGRATION, None),
        (er.RegistryEntryDisabler.USER, er.RegistryEntryDisabler.USER),
    ],
)
async def test_migration_enables_damper_number(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    fake_connection,
    disabled_by: er.RegistryEntryDisabler,
    expected: er.RegistryEntryDisabler | None,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SERIAL,
        data=dict(mock_entry.data),
        version=1,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    damper = registry.async_get_or_create(
        "number",
        DOMAIN,
        f"{SERIAL}_zone_1_damper_position",
        config_entry=entry,
        disabled_by=disabled_by,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.minor_version == 2
    assert registry.async_get(damper.entity_id).disabled_by is expected


async def test_damper_number_manual_mode(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    registry = er.async_get(hass)
    mock_entry.add_to_hass(hass)
    registry.async_get_or_create(
        "number",
        DOMAIN,
        f"{SERIAL}_zone_1_damper_position",
        config_entry=mock_entry,
        disabled_by=None,
    )
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    conn = FakeConnection.instance
    eid = entity_id(hass, "number", "zone_1_damper_position")
    # Zone 1 is in set-temperature mode, so the damper is not controllable.
    assert hass.states.get(eid).state == STATE_UNAVAILABLE

    conn.push("zones", {"zone-1": {"mode": False, "manualPosition": 40}})
    await hass.async_block_till_done()
    assert float(hass.states.get(eid).state) == 40
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: eid, ATTR_VALUE: 60},
        blocking=True,
    )
    conn.set_zone.assert_awaited_once_with(1, manualPosition=60)


async def test_set_temperature(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    conn = await setup(hass, mock_entry)
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {
            ATTR_ENTITY_ID: entity_id(hass, "climate", "climate"),
            ATTR_TEMPERATURE: 24,
        },
        blocking=True,
    )
    conn.set_ac.assert_awaited_once_with(setPoint=24)
    # No optimistic update.
    state = hass.states.get(entity_id(hass, "climate", "climate"))
    assert state.attributes[ATTR_TEMPERATURE] == 22


async def test_set_fan_mode(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    conn = await setup(hass, mock_entry)
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_FAN_MODE,
        {ATTR_ENTITY_ID: entity_id(hass, "climate", "climate"), "fan_mode": "high"},
        blocking=True,
    )
    conn.set_ac.assert_awaited_once_with(fanSpeed=3)


async def test_zone_off_and_on(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    conn = await setup(hass, mock_entry)
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_HVAC_MODE,
        {
            ATTR_ENTITY_ID: entity_id(hass, "climate", "zone_1_climate"),
            "hvac_mode": HVACMode.OFF,
        },
        blocking=True,
    )
    conn.set_zone.assert_awaited_once_with(1, isOn=False)
    conn.set_zone.reset_mock()
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_HVAC_MODE,
        {
            ATTR_ENTITY_ID: entity_id(hass, "climate", "zone_0_climate"),
            "hvac_mode": HVACMode.COOL,
        },
        blocking=True,
    )
    conn.set_zone.assert_awaited_once_with(0, isOn=True)
    conn.set_zone.reset_mock()
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {
            ATTR_ENTITY_ID: entity_id(hass, "climate", "zone_1_climate"),
            ATTR_TEMPERATURE: 20,
        },
        blocking=True,
    )
    conn.set_zone.assert_awaited_once_with(1, autoTemperature=20)


async def test_main_power_sequences(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    conn = await setup(hass, mock_entry)
    eid = entity_id(hass, "climate", "climate")

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_HVAC_MODE,
        {ATTR_ENTITY_ID: eid, "hvac_mode": HVACMode.OFF},
        blocking=True,
    )
    conn.set_system.assert_awaited_once_with(isOn=False)
    conn.set_system.reset_mock()

    # Everything off: heat needs system on, ac on, then the mode.
    conn.push("system", {"isOn": False})
    conn.push("ac", {"isOn": False})
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == HVACMode.OFF
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_HVAC_MODE,
        {ATTR_ENTITY_ID: eid, "hvac_mode": HVACMode.HEAT},
        blocking=True,
    )
    conn.set_system.assert_awaited_once_with(isOn=True)
    assert [c.kwargs for c in conn.set_ac.await_args_list] == [
        {"isOn": True},
        {"mode": 1},
    ]

    # Only the AC is off: no system command, and an unchanged mode isn't resent.
    conn.set_system.reset_mock()
    conn.set_ac.reset_mock()
    conn.push("system", {"isOn": True})
    conn.push("ac", {"isOn": False, "mode": 4})
    await hass.async_block_till_done()
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        "turn_on",
        {ATTR_ENTITY_ID: eid},
        blocking=True,
    )
    conn.set_system.assert_not_awaited()
    conn.set_ac.assert_awaited_once_with(isOn=True)


async def test_hide_target_temperature_in_dry_mode(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    conn = await setup(hass, mock_entry)
    eid = entity_id(hass, "climate", "climate")
    assert hass.states.get(eid).attributes["supported_features"] & 1
    conn.push("ac", {"mode": 2})
    await hass.async_block_till_done()
    state = hass.states.get(eid)
    assert state.state == HVACMode.DRY
    assert not state.attributes["supported_features"] & 1


async def test_select_favourite(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    conn = await setup(hass, mock_entry)
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {
            ATTR_ENTITY_ID: entity_id(hass, "select", "favourite"),
            ATTR_OPTION: "Favourite 1",
        },
        blocking=True,
    )
    conn.set_system.assert_awaited_once_with(currentFavourite=1)


async def test_partial_updates_change_state(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    conn = await setup(hass, mock_entry)
    main = entity_id(hass, "climate", "climate")
    zone = entity_id(hass, "climate", "zone_1_climate")
    sensor = entity_id(hass, "sensor", "zone_1_temperature")

    conn.push("ac", {"setPoint": 25, "mode": 1})
    conn.push("zones", {"zone-1": {"isOn": False, "temperature": 19.5}})
    conn.push("system", {"currentFavourite": 4294967295})
    await hass.async_block_till_done()

    state = hass.states.get(main)
    assert state.state == HVACMode.HEAT
    assert state.attributes[ATTR_TEMPERATURE] == 25
    assert hass.states.get(zone).state == HVACMode.OFF
    assert float(hass.states.get(sensor).state) == 19.5
    # Untouched fields survive the merge.
    assert hass.states.get(zone).attributes["friendly_name"] == "Zone 1"
    assert hass.states.get(entity_id(hass, "select", "favourite")).state == "unknown"


async def test_gateway_dropout_is_not_a_fault(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    """An Intesis dropout shows on the connection sensor, not as an AC fault."""
    conn = await setup(hass, mock_entry)
    connection = entity_id(hass, "binary_sensor", "ac_connection")
    fault = entity_id(hass, "binary_sensor", "ac_fault")
    assert hass.states.get(connection).state == "on"

    # The sequence the tablet reported live: unreachable, then back ~11 s later.
    conn.push("ac", {"isAvailable": False})
    await hass.async_block_till_done()
    assert hass.states.get(connection).state == "off"
    assert hass.states.get(fault).state == "off"

    conn.push("ac", {"fanSpeed": 1, "isAvailable": True})
    await hass.async_block_till_done()
    assert hass.states.get(connection).state == "on"

    conn.push("ac", {"errorCode": 7, "errorMsg": "Outdoor unit"})
    await hass.async_block_till_done()
    state = hass.states.get(fault)
    assert state.state == "on"
    assert state.attributes["error_code"] == 7


async def test_availability(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    conn = await setup(hass, mock_entry)
    eid = entity_id(hass, "climate", "climate")
    conn.set_available(False)
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == STATE_UNAVAILABLE
    conn.set_available(True)
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == HVACMode.COOL


async def test_unload(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    conn = await setup(hass, mock_entry)
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.NOT_LOADED
    assert conn.stopped
    assert hass.states.get(entity_id(hass, "climate", "climate")).state == (
        STATE_UNAVAILABLE
    )


async def test_setup_timeout_retries(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    FakeConnection.mode = "silent"
    mock_entry.add_to_hass(hass)
    with patch("custom_components.platinum_elite.coordinator.CONNECT_TIMEOUT", 0.05):
        assert not await hass.config_entries.async_setup(mock_entry.entry_id)
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY
    assert FakeConnection.instance.stopped


async def test_setup_auth_failure_starts_reauth(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    FakeConnection.mode = "auth"
    mock_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(mock_entry.entry_id)
    assert mock_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_removed_while_offline_starts_reauth_at_setup(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    FakeConnection.mode = "unpaired"
    mock_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(mock_entry.entry_id)
    assert mock_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_unpair_after_setup_starts_reauth(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    conn = await setup(hass, mock_entry)
    conn.on_unpair()
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


@pytest.mark.parametrize("fixture", ["system", "zones"])
async def test_diagnostics(
    hass: HomeAssistant,
    hass_client,
    mock_entry: MockConfigEntry,
    fake_connection,
    fixture: str,
) -> None:
    from custom_components.platinum_elite.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    await setup(hass, mock_entry)
    result = await async_get_config_entry_diagnostics(hass, mock_entry)
    assert result["entry"]["password"] == "**REDACTED**"
    assert result["entry"]["username"] == "**REDACTED**"
    assert result["entry"]["identity_id"] == "**REDACTED**"
    assert result["entry"]["serial"] == "**REDACTED**"
    assert result["entry"]["thing_name"] == "**REDACTED**"
    expected = load_reported(fixture)
    if "serialNumberId" in expected:
        expected["serialNumberId"] = "**REDACTED**"
    if "lastError" in expected:
        expected["lastError"] = expected["lastError"].replace(SERIAL, "**REDACTED**")
    assert result["shadows"][fixture] == expected
    assert SERIAL not in json.dumps(result)
    assert set(result["shadows"]) == {"system", "zones", "ac", "timers"}


async def test_setup_reports_no_deprecations(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    fake_connection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Home Assistant logs a warning when an integration uses an API it plans
    # to remove. Failing here flags them when Dependabot bumps Home Assistant.
    caplog.set_level("WARNING")
    await setup(hass, mock_entry)
    reports = [
        r.getMessage()
        for r in caplog.records
        if "platinum_elite" in r.getMessage()
        and ("deprecated" in r.getMessage() or "stop working" in r.getMessage())
    ]
    assert reports == []


async def test_setup_waits_for_full_zones_snapshot(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    FakeConnection.mode = "zones_late"
    await setup(hass, mock_entry)
    zones = load_reported("zones")["zoneIds"]
    assert zones
    climates = [
        e.entity_id
        for e in er.async_entries_for_config_entry(
            er.async_get(hass), mock_entry.entry_id
        )
        if e.domain == "climate"
    ]
    assert len(climates) == 1 + len(zones)


# -- zone control mode (issue #7) ---------------------------------------------


async def select_control(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {
            ATTR_ENTITY_ID: entity_id(hass, "select", "zone_1_control_mode"),
            ATTR_OPTION: option,
        },
        blocking=True,
    )


@pytest.mark.parametrize(
    ("option", "mode"), [("percentage", False), ("temperature", True)]
)
async def test_set_zone_control_mode(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection, option, mode
) -> None:
    conn = await setup(hass, mock_entry)
    await select_control(hass, option)
    conn.set_zone.assert_awaited_once_with(1, mode=mode)


async def test_entities_follow_reported_control_mode(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    conn = await setup(hass, mock_entry)
    select = entity_id(hass, "select", "zone_1_control_mode")
    climate = entity_id(hass, "climate", "zone_1_climate")
    damper = entity_id(hass, "number", "zone_1_damper_position")
    target = load_reported("zones")["zone-1"]["autoTemperature"]

    assert hass.states.get(select).state == "temperature"
    assert hass.states.get(climate).attributes[ATTR_TEMPERATURE] == target
    assert hass.states.get(damper).state == STATE_UNAVAILABLE

    conn.push("zones", {"zone-1": {"mode": False, "manualPosition": 40}})
    await hass.async_block_till_done()
    assert hass.states.get(select).state == "percentage"
    assert hass.states.get(climate).attributes.get(ATTR_TEMPERATURE) is None
    assert hass.states.get(damper).state == "40"

    # Switching back keeps the zone's target temperature.
    conn.push("zones", {"zone-1": {"mode": True}})
    await hass.async_block_till_done()
    assert hass.states.get(select).state == "temperature"
    assert hass.states.get(climate).attributes[ATTR_TEMPERATURE] == target
    assert hass.states.get(damper).state == STATE_UNAVAILABLE


async def test_temperature_mode_needs_a_sensor(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_connection
) -> None:
    conn = await setup(hass, mock_entry)
    select = entity_id(hass, "select", "zone_1_control_mode")
    conn.push(
        "zones",
        {"zone-1": {"mode": False, "hasRFSensor": False, "hasWiredSensor": False}},
    )
    await hass.async_block_till_done()
    assert hass.states.get(select).attributes[ATTR_OPTIONS] == ["percentage"]
    with pytest.raises(ServiceValidationError):
        await select_control(hass, "temperature")
    conn.set_zone.assert_not_awaited()

"""LC controls for nodes with separate controller and sensor elements."""

from __future__ import annotations

import asyncio
import importlib
import sys
import types
from unittest.mock import AsyncMock, Mock

import pytest
from test_import_setup import integration as integration


@pytest.fixture
def controls(integration, monkeypatch):
    class Entity:
        _attr_native_value = None
        _attr_is_on = None

        async def async_added_to_hass(self):
            pass

        def async_on_remove(self, callback):
            self.remove_callback = callback

        def async_write_ha_state(self):
            pass

    modules = {}
    for name in (
        "homeassistant.components.number",
        "homeassistant.components.switch",
        "homeassistant.components.select",
        "homeassistant.components.light",
        "homeassistant.components.button",
        "homeassistant.helpers.entity",
        "homeassistant.helpers.entity_registry",
        "homeassistant.helpers.entity_platform",
        "homeassistant.helpers.restore_state",
    ):
        module = modules[name] = types.ModuleType(name)
        monkeypatch.setitem(sys.modules, name, module)
        parent, attr = name.rsplit(".", 1)
        monkeypatch.setattr(sys.modules[parent], attr, module, raising=False)

    class RestoreEntity:
        async def async_get_last_state(self):
            return None

    modules["homeassistant.helpers.restore_state"].RestoreEntity = RestoreEntity
    modules["homeassistant.components.number"].NumberEntity = Entity
    modules["homeassistant.components.number"].NumberMode = types.SimpleNamespace(
        BOX="box", SLIDER="slider"
    )
    modules["homeassistant.components.switch"].SwitchEntity = Entity
    modules["homeassistant.components.select"].SelectEntity = Entity
    modules["homeassistant.components.button"].ButtonEntity = Entity
    lights = modules["homeassistant.components.light"]
    lights.LightEntity = Entity
    lights.ColorMode = types.SimpleNamespace(
        HS="hs", COLOR_TEMP="color_temp", BRIGHTNESS="brightness", ONOFF="onoff"
    )
    for key in ("BRIGHTNESS", "COLOR_TEMP_KELVIN", "HS_COLOR"):
        setattr(lights, f"ATTR_{key}", key.lower())
    sys.modules["homeassistant.const"].STATE_ON = "on"
    modules["homeassistant.helpers.entity"].EntityCategory = types.SimpleNamespace(
        CONFIG="config", DIAGNOSTIC="diagnostic"
    )
    modules[
        "homeassistant.helpers.entity_platform"
    ].AddConfigEntryEntitiesCallback = object
    sys.modules["homeassistant.const"].PERCENTAGE = "%"
    sys.modules["homeassistant.const"].UnitOfTime = types.SimpleNamespace(SECONDS="s")
    registry = types.SimpleNamespace(
        async_get_entity_id=Mock(return_value=None), async_remove=Mock()
    )
    modules["homeassistant.helpers.entity_registry"].async_get = lambda _: registry
    package = sys.modules[integration.coordinator.__package__]
    package.SteinelConfigEntry = types.SimpleNamespace
    number = importlib.import_module(f"{package.__name__}.number")
    switch = importlib.import_module(f"{package.__name__}.switch")
    select = importlib.import_module(f"{package.__name__}.select")
    light = importlib.import_module(f"{package.__name__}.light")

    hass = types.SimpleNamespace(data={})
    entry = types.SimpleNamespace(
        title="Test lamp",
        options={},
        data={
            "address": "AA:BB:CC:DD:EE:FF",
            "unicast_address": 10,
            "sensor_properties": {"12": ["motion"], "13": ["illuminance"]},
        },
    )
    coordinator = integration.coordinator.SteinelCoordinator(hass, entry)
    coordinator.elements = [
        types.SimpleNamespace(
            address=10, sig_models={0x1000, 0x1300}, vendor_models=set()
        ),
        types.SimpleNamespace(
            address=11, sig_models={0x130F, 0x1310}, vendor_models={(0x0563, 0x1001)}
        ),
        types.SimpleNamespace(
            address=12, sig_models={0x1100}, vendor_models={(0x0563, 0x1003)}
        ),
        types.SimpleNamespace(address=13, sig_models={0x1100}, vendor_models=set()),
    ]
    coordinator.available = True
    coordinator.transport = types.SimpleNamespace(
        client=types.SimpleNamespace(is_connected=True)
    )
    coordinator._schedule_state_persist = Mock()
    coordinator._arm_idle_disconnect = Mock()
    values = {
        0x002E: b"\xff\xff",
        0x002F: round(10 * 65535 / 100).to_bytes(2, "little"),
        0x003C: (60000).to_bytes(3, "little"),
        0x003B: (120000).to_bytes(3, "little"),
        0x002B: (2000).to_bytes(3, "little"),
    }
    counters = {"active": 0, "maximum": 0}

    async def reply(address, opcode, parameters, _expected):
        assert address == 11
        counters["active"] += 1
        counters["maximum"] = max(counters["maximum"], counters["active"])
        try:
            await asyncio.sleep(0)
            if opcode in (0x829D, 0x62):
                prop = int.from_bytes(parameters[:2], "little")
                if opcode == 0x62:
                    values[prop] = parameters[2:]
                return address, parameters[:2] + values[prop]
            if opcode in (0x8291, 0x8295):
                return address, b"\x01"
            return address, parameters
        finally:
            counters["active"] -= 1

    node = types.SimpleNamespace(request=AsyncMock(side_effect=reply))
    coordinator.node = node
    coordinator.async_ensure_connected = AsyncMock(return_value=node)
    entry.runtime_data = coordinator
    return types.SimpleNamespace(
        coordinator=coordinator,
        number=number,
        switch=switch,
        select=select,
        light=light,
        entry=entry,
        hass=hass,
        registry=registry,
        node=node,
        counters=counters,
        error=integration.coordinator.HomeAssistantError,
    )


def test_normal_off_does_not_enable_automation(controls):
    coordinator = controls.coordinator
    coordinator.lc_modes[(11, False)] = False
    coordinator.async_set_light = AsyncMock()
    coordinator.async_set_lc_mode = AsyncMock()
    entity = controls.light.SteinelMeshLight(coordinator, coordinator.elements[0])
    asyncio.run(entity.async_turn_off())
    coordinator.async_set_light.assert_awaited_once_with(10, on=False, use_lc=False)
    coordinator.async_set_lc_mode.assert_not_awaited()
    assert coordinator.lc_modes[(11, False)] is False


def test_group_control_is_assumed_and_does_not_change_lc_settings(controls):
    coordinator = controls.coordinator
    coordinator.async_set_group = AsyncMock()
    coordinator.async_set_permanent_light = AsyncMock()
    coordinator.group_is_on[0xC000] = True
    coordinator.lc_modes[(11, False)] = True
    entity = controls.light.SteinelGroupLight(coordinator, 0xC000)
    assert entity.is_on is True  # Automatic mode is not the group's light state.
    assert entity._attr_assumed_state is True
    asyncio.run(entity.async_turn_off())
    coordinator.async_set_group.assert_awaited_once_with(0xC000, on=False)
    coordinator.async_set_permanent_light.assert_not_awaited()


def test_permanent_light_does_not_restore_an_unconfirmed_switch_state(controls):
    coordinator = controls.coordinator
    coordinator.async_set_permanent_light = AsyncMock(
        side_effect=controls.error("timeout")
    )
    entity = controls.switch.SteinelPermanentLightSwitch(coordinator)
    with pytest.raises(controls.error):
        asyncio.run(entity.async_turn_on())
    assert entity.is_on is None


def test_deferred_sensor_discovery_preserves_registry_entries(controls):
    coordinator = controls.coordinator
    coordinator._setup_pending = True
    coordinator.entry.data.pop("sensor_properties")
    controls.registry.async_get_entity_id.return_value = "existing.entity"
    _entities(controls)
    controls.registry.async_remove.assert_not_called()


def _entities(controls):
    numbers, switches = [], []
    asyncio.run(
        controls.number.async_setup_entry(controls.hass, controls.entry, numbers.extend)
    )
    asyncio.run(
        controls.switch.async_setup_entry(
            controls.hass, controls.entry, switches.extend
        )
    )
    switches = [
        entity
        for entity in switches
        if isinstance(entity, controls.switch.SteinelLCSwitch)
    ]
    return numbers, switches


def test_separate_sensor_elements_expose_five_numbers_and_two_switches(controls):
    numbers, switches = _entities(controls)
    assert len(numbers) == 5
    assert len(switches) == 2
    assert {entity.address for entity in numbers + switches} == {11}
    assert not controls.coordinator.supports_sensor_lighting(12)
    controls.node.request.assert_not_awaited()


def test_l810_adds_sensor_settings_without_adding_them_to_other_models(controls):
    controls.entry.data["product_id"] = 7801
    numbers, _ = _entities(controls)
    assert len(numbers) == 10
    assert (
        sum(isinstance(n, controls.number.SteinelSensorSettingNumber) for n in numbers)
        == 3
    )


def test_l810_restores_confirmed_threshold_on_firmware_placeholder(controls):
    controls.entry.data["product_id"] = 7801
    description = next(
        d for d in controls.number.DESCRIPTIONS if d.key == "light_threshold"
    )
    entity = controls.number.SteinelLCNumber(controls.coordinator, 11, description)
    entity.async_get_last_state = AsyncMock(
        return_value=types.SimpleNamespace(state="82")
    )
    controls.coordinator.async_get_lc_property = AsyncMock(
        return_value=(6553500).to_bytes(3, "little")
    )
    controls.coordinator.async_set_lc_property = AsyncMock(
        return_value=(8200).to_bytes(3, "little")
    )
    asyncio.run(entity.async_added_to_hass())
    controls.coordinator.async_set_lc_property.assert_awaited_once_with(
        11, 0x002B, (8200).to_bytes(3, "little")
    )
    assert entity._attr_native_value == 82


def test_imported_l810_does_not_write_threshold_during_setup(controls):
    controls.entry.data.update(product_id=7801, existing_mesh=True)
    description = next(
        d for d in controls.number.DESCRIPTIONS if d.key == "light_threshold"
    )
    entity = controls.number.SteinelLCNumber(controls.coordinator, 11, description)
    entity.async_get_last_state = AsyncMock(
        return_value=types.SimpleNamespace(state="82")
    )
    controls.coordinator.async_get_lc_property = AsyncMock(
        return_value=(6553500).to_bytes(3, "little")
    )
    controls.coordinator.async_set_lc_property = AsyncMock()
    asyncio.run(entity.async_added_to_hass())
    controls.coordinator.async_set_lc_property.assert_not_awaited()

    assert entity._attr_native_value is None


def test_l810_sensor_settings_require_bound_vendor_model(controls):
    controls.entry.data["product_id"] = 7801
    controls.coordinator.elements[2].vendor_models.clear()
    numbers, _ = _entities(controls)
    assert len(numbers) == 7


def test_sensor_setting_uses_acknowledged_value_and_updates_both_zones(controls):
    coordinator = controls.coordinator
    entities = [
        controls.number.SteinelSensorSettingNumber(coordinator, 12, desc)
        for desc in controls.number.SENSOR_SETTING_DESCRIPTIONS[:2]
    ]
    coordinator.async_get_sensor_setting = AsyncMock(
        return_value=bytes.fromhex("c800007a")
    )

    async def write(*args):
        raw = bytes.fromhex("6400007a")
        coordinator.sensor_settings[(12, 0xFFF5)] = raw
        coordinator._notify()
        return raw

    coordinator.async_set_sensor_range = AsyncMock(side_effect=write)

    async def run():
        for entity in entities:
            await entity.async_added_to_hass()
        await entities[0].async_set_native_value(80)

    asyncio.run(run())
    assert entities[0]._attr_native_value == 50  # Lamp clamped requested 80%.
    assert entities[1]._attr_native_value == 61
    assert all(entity.available for entity in entities)
    coordinator.available = False
    assert not any(entity.available for entity in entities)


def test_operating_mode_does_not_change_optimistically_on_timeout(controls):
    coordinator = controls.coordinator
    coordinator.async_get_operating_profile = AsyncMock(return_value=4)
    coordinator.async_set_operating_profile = AsyncMock(side_effect=TimeoutError())
    entity = controls.select.SteinelProfileSelect(
        coordinator, coordinator.primary_address, controls.select.PROFILE_OPTIONS
    )

    async def run():
        await entity.async_added_to_hass()
        assert entity._attr_current_option == "semi_automatic"
        with pytest.raises(controls.error, match="No operating mode response"):
            await entity.async_select_option("automatic")
        assert entity._attr_current_option == "semi_automatic"
        coordinator.l810_profile = 6
        coordinator._notify()
        assert entity._attr_current_option == "nightmatic"

    asyncio.run(run())


@pytest.mark.parametrize("sensors", [{"12": ["motion"]}, {"12": ["presence"]}])
def test_lux_publication_is_not_required_for_lc_settings(controls, sensors):
    controls.entry.data["sensor_properties"] = sensors
    assert controls.coordinator.supports_sensor_lighting(11)


@pytest.mark.parametrize("sensors", [{}, {"12": ["temperature"]}, {"99": ["motion"]}])
def test_nodes_without_own_occupancy_sensing_do_not_expose_controls(controls, sensors):
    controls.entry.data["sensor_properties"] = sensors
    assert _entities(controls) == ([], [])


def test_numbers_require_bound_setup_server_but_modes_do_not(controls):
    controls.coordinator.elements[1].sig_models = {0x130F}
    numbers, switches = _entities(controls)
    assert not numbers
    assert len(switches) == 2


def test_initial_queries_are_serialized_and_never_change_settings(controls):
    numbers, switches = _entities(controls)

    async def run():
        await asyncio.gather(
            *(entity.async_added_to_hass() for entity in numbers + switches)
        )

    asyncio.run(run())
    assert controls.counters["maximum"] == 1
    assert {
        entity.description.key: entity._attr_native_value for entity in numbers
    } == {
        "main_light": 100,
        "basic_light": 10,
        "main_light_time": 60,
        "basic_light_time": 120,
        "light_threshold": 20,
    }
    assert all(entity._attr_is_on for entity in switches)
    assert {call.args[1] for call in controls.node.request.await_args_list} == {
        0x829D,
        0x8291,
        0x8295,
    }


def test_full_lightness_is_a_valid_value_and_unknown_lux_is_none(controls):
    numbers, _switches = _entities(controls)
    main, _basic, _main_time, _basic_time, lux = numbers
    assert main._decode(b"\xff\xff") == 100
    assert main._encode(100) == b"\xff\xff"
    assert lux._decode(b"\xff\xff\xff") is None
    with pytest.raises(ValueError):
        main._decode(b"\xff")


def test_wrong_property_status_is_not_misinterpreted(controls):
    controls.node.request.side_effect = None
    controls.node.request.return_value = (11, b"\x2f\x00\x01\x00")
    with pytest.raises(controls.error, match="Unexpected Light LC property"):
        asyncio.run(controls.coordinator.async_get_lc_property(11, 0x002E))
    assert not controls.coordinator.lc_properties
    controls.coordinator._arm_idle_disconnect.assert_called_once()


def test_number_uses_acknowledged_value_instead_of_requested_value(controls):
    main = _entities(controls)[0][0]
    controls.node.request.side_effect = None
    acknowledged = round(30 * 65535 / 100).to_bytes(2, "little")
    controls.node.request.return_value = (11, b"\x2e\x00" + acknowledged)
    asyncio.run(main.async_set_native_value(35))
    assert main._attr_native_value == 30
    assert controls.node.request.await_args.args[1] == 0x62


def test_switch_uses_acknowledged_state(controls):
    automatic = _entities(controls)[1][0]
    controls.node.request.side_effect = None
    controls.node.request.return_value = (11, b"\x00")
    asyncio.run(automatic.async_turn_on())
    assert automatic._attr_is_on is False
    controls.node.request.assert_awaited_once_with(11, 0x8292, b"\x01", 0x8294)


def test_config_entities_follow_connection_state_and_live_status(controls):
    numbers, switches = _entities(controls)

    async def run():
        await asyncio.gather(
            *(entity.async_added_to_hass() for entity in numbers + switches)
        )

    asyncio.run(run())
    controls.coordinator.available = False
    controls.coordinator._notify()
    assert not any(entity.available for entity in numbers + switches)
    controls.coordinator.available = True
    controls.coordinator._access_received(11, 0x8294, b"\x00")
    controls.coordinator._access_received(11, 0x64, b"\x2e\x00\x00\x80")
    assert all(entity.available for entity in numbers + switches)
    assert switches[0]._attr_is_on is False
    assert numbers[0]._attr_native_value == 50


def test_timeout_does_not_optimistically_change_a_setting(controls):
    main = _entities(controls)[0][0]
    asyncio.run(main.async_added_to_hass())
    assert main._attr_native_value == 100
    controls.node.request.side_effect = TimeoutError()
    with pytest.raises(controls.error, match="status response"):
        asyncio.run(main.async_set_native_value(50))
    assert main._attr_native_value == 100
    assert controls.coordinator.available


def test_live_property_status_recovers_an_initially_unavailable_control(controls):
    main = _entities(controls)[0][0]
    controls.node.request.side_effect = TimeoutError()
    asyncio.run(main.async_added_to_hass())
    assert not main.available
    controls.coordinator._access_received(11, 0x64, b"\x2e\x00\xff\xff")
    assert main.available
    assert main._attr_native_value == 100


def test_invalid_mode_status_does_not_enable_automation(controls):
    controls.node.request.side_effect = None
    controls.node.request.return_value = (11, b"\x02")
    with pytest.raises(controls.error, match="Invalid Light LC mode"):
        asyncio.run(controls.coordinator.async_get_lc_mode(11, False))
    assert not controls.coordinator.lc_modes


@pytest.mark.parametrize("value", [-1, 0, 101, float("nan")])
def test_invalid_main_light_value_does_not_send_a_write(controls, value):
    main = _entities(controls)[0][0]
    with pytest.raises(ValueError):
        asyncio.run(main.async_set_native_value(value))
    controls.node.request.assert_not_awaited()


def test_unsupported_property_does_not_mark_whole_device_unavailable(controls):
    main = _entities(controls)[0][0]
    controls.node.request.side_effect = None
    controls.node.request.return_value = (11, b"\x2e\x00")
    asyncio.run(main.async_added_to_hass())
    assert not main.available
    assert controls.coordinator.available

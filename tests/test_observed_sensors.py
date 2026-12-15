"""Discover reports from authenticated Mesh data without adding radio traffic."""

from __future__ import annotations

import asyncio
import copy
import importlib
import sys
import types
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from tests.test_import_setup import integration as integration  # noqa: F401
from tests.test_sensor_updates import sensors as sensors  # noqa: F401


@pytest.fixture
def platforms(sensors, monkeypatch):
    class Entity:
        def async_on_remove(self, remove):
            self.remove_callback = remove

        def async_write_ha_state(self):
            pass

    module = types.ModuleType("homeassistant.components.sensor")
    module.SensorEntity = Entity
    module.SensorDeviceClass = types.SimpleNamespace(
        **{
            name: name.lower()
            for name in (
                "ILLUMINANCE",
                "TEMPERATURE",
                "HUMIDITY",
                "CO2",
                "PRESSURE",
                "DURATION",
                "SIGNAL_STRENGTH",
            )
        }
    )
    module.SensorStateClass = types.SimpleNamespace(MEASUREMENT="measurement")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    const = sys.modules["homeassistant.const"]
    const.PERCENTAGE = "%"
    const.SIGNAL_STRENGTH_DECIBELS_MILLIWATT = "dBm"
    const.UnitOfPressure = types.SimpleNamespace(PA="Pa")
    const.UnitOfRatio = types.SimpleNamespace(PARTS_PER_MILLION="ppm")
    const.UnitOfTemperature = types.SimpleNamespace(CELSIUS="°C")
    const.UnitOfTime = types.SimpleNamespace(SECONDS="s")
    entity = types.ModuleType("homeassistant.helpers.entity")
    entity.EntityCategory = types.SimpleNamespace(DIAGNOSTIC="diagnostic")
    monkeypatch.setitem(sys.modules, entity.__name__, entity)
    event = types.ModuleType("homeassistant.helpers.event")
    event.async_track_time_interval = Mock(return_value=Mock())
    monkeypatch.setitem(sys.modules, event.__name__, event)
    coordinator = sensors.coordinator
    coordinator.entry.data["sensor_properties"] = {}
    coordinator.elements = [
        types.SimpleNamespace(address=address, sig_models={0x1100}, vendor_models=set())
        for address in (12, 13)
    ]
    name = type(coordinator).__module__.rsplit(".", 1)[0]
    binary = importlib.import_module(f"{name}.binary_sensor")
    numeric = importlib.import_module(f"{name}.sensor")
    protocol = importlib.import_module(f"{name}.sensor_protocol")
    binary_entities, numeric_entities, signal_entities, removers = [], [], [], []
    entry = types.SimpleNamespace(
        runtime_data=coordinator, async_on_unload=removers.append
    )

    async def setup():
        await binary.async_setup_entry(None, entry, binary_entities.extend)

        def add_numeric(entities):
            for entity in entities:
                if isinstance(entity, numeric.SteinelAdvertisementSignal):
                    signal_entities.append(entity)
                else:
                    numeric_entities.append(entity)

        await numeric.async_setup_entry(None, entry, add_numeric)

    return types.SimpleNamespace(
        coordinator=coordinator,
        binary=binary_entities,
        numeric=numeric_entities,
        signal=signal_entities,
        sensor_platform=numeric,
        removers=removers,
        setup=setup,
        protocol=protocol,
        deliver=sensors.deliver,
        node=sensors.node,
    )


def test_advertisement_signal_ages_cached_samples_independently_of_mesh(
    platforms, monkeypatch
):
    p = platforms
    module = p.sensor_platform
    asyncio.run(p.setup())
    (entity,) = p.signal
    assert entity._attr_entity_registry_enabled_default is False
    assert entity._attr_entity_category == "diagnostic"
    entity.hass = object()
    entity.async_write_ha_state = Mock()
    clock = Mock(return_value=200)
    timestamp = datetime(2026, 12, 15, 13, tzinfo=UTC)
    monkeypatch.setattr(module, "monotonic", clock)
    monkeypatch.setattr(module, "datetime", Mock(now=Mock(return_value=timestamp)))
    cache = Mock(return_value=None)
    monkeypatch.setattr(
        module.bluetooth, "async_last_service_info", cache, raising=False
    )

    asyncio.run(entity.async_added_to_hass())
    entity.async_write_ha_state.assert_not_called()
    hass, check_cache, interval = module.async_track_time_interval.call_args.args
    assert hass is entity.hass and interval == timedelta(seconds=30)

    cache.return_value = types.SimpleNamespace(time=190, rssi=-49, source="scanner 1")
    check_cache(timestamp)
    measured = (timestamp - timedelta(seconds=10)).isoformat()
    assert entity._attr_native_value == -49
    assert entity._attr_extra_state_attributes == {
        "source": "scanner 1",
        "measured_at": measured,
        "stale": False,
    }
    cache.assert_called_with(entity.hass, p.coordinator.address, connectable=True)

    p.coordinator.available = False
    clock.return_value = 369
    check_cache(timestamp)
    entity.async_write_ha_state.assert_called_once()
    assert entity._attr_extra_state_attributes["stale"] is False

    cache.return_value = None
    p.coordinator.available = True
    clock.return_value = 370
    check_cache(timestamp)
    assert entity._attr_native_value == -49
    assert entity._attr_extra_state_attributes["stale"] is True
    assert entity._attr_extra_state_attributes["measured_at"] == measured

    cache.return_value = types.SimpleNamespace(time=185, rssi=-70, source="scanner 2")
    check_cache(timestamp)
    assert entity.async_write_ha_state.call_count == 2
    assert entity._attr_native_value == -49

    cache.return_value = types.SimpleNamespace(
        time=370, rssi=module.NO_RSSI_VALUE, source="scanner 2"
    )
    check_cache(timestamp)
    assert entity.async_write_ha_state.call_count == 2

    cache.return_value = types.SimpleNamespace(time=370, rssi=-49, source="scanner 2")
    check_cache(timestamp)
    assert entity._attr_native_value == -49
    assert entity._attr_extra_state_attributes == {
        "source": "scanner 2",
        "measured_at": timestamp.isoformat(),
        "stale": False,
    }
    entity.remove_callback()
    module.async_track_time_interval.return_value.assert_called_once()
    p.coordinator.async_ensure_connected.assert_not_awaited()


def test_late_false_motion_and_zero_lux_create_entities_without_requests(platforms):
    p = platforms
    original = copy.deepcopy(p.coordinator.entry.data)

    async def run():
        await p.setup()
        assert not p.binary and not p.numeric
        await p.deliver(bytes.fromhex("400800"), src=12)
        await p.deliver(bytes.fromhex("c409000000"), opcode=0x52, src=13)
        assert len(p.binary) == len(p.numeric) == 1
        await p.binary[0].async_added_to_hass()
        await p.numeric[0].async_added_to_hass()
        assert p.binary[0]._attr_is_on is False
        assert p.numeric[0]._attr_native_value == 0
        assert p.binary[0]._attr_available and p.numeric[0]._attr_available
        assert p.binary[0]._attr_unique_id.endswith("_000c_motion")
        assert p.numeric[0]._attr_unique_id.endswith("_000d_illuminance")
        await p.deliver(bytes.fromhex("4008c8"), src=12)
        await p.deliver(bytes.fromhex("c409241300"), opcode=0x52, src=13)
        assert p.binary[0]._attr_is_on is True
        assert p.numeric[0]._attr_native_value == 49
        await p.deliver(bytes.fromhex("400800"), src=12)
        assert p.binary[0]._attr_is_on is False
        assert len(p.binary) == len(p.numeric) == 1

    asyncio.run(run())
    assert p.coordinator.entry.data == original
    assert p.coordinator.sensor_properties == {}
    p.coordinator.async_ensure_connected.assert_not_awaited()
    p.node.send_access.assert_not_awaited()


def test_valid_values_already_in_memory_are_discovered_at_setup(platforms):
    p = platforms

    async def run():
        await p.deliver(bytes.fromhex("400800"))
        await p.deliver(bytes.fromhex("c409d80e00"), opcode=0x52, src=13)
        await p.setup()
        assert len(p.binary) == len(p.numeric) == 1
        await p.numeric[0].async_added_to_hass()
        assert p.numeric[0]._attr_native_value == 38

    asyncio.run(run())


def test_declared_and_observed_properties_do_not_create_duplicates(platforms):
    p = platforms
    p.coordinator.entry.data["sensor_properties"] = {
        "12": ["motion", "presence"],
        "13": ["illuminance"],
    }

    async def run():
        await p.setup()
        assert len(p.binary) == 2 and len(p.numeric) == 1
        await p.deliver(bytes.fromhex("4008c8"))
        await p.deliver(bytes.fromhex("c409241300"), opcode=0x52, src=13)
        p.coordinator._notify()
        assert len(p.binary) == 2 and len(p.numeric) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "data,opcode,src",
    [
        ("4008ff", 0xD16305, 12),  # Unknown motion.
        ("4008c9", 0xD16305, 12),  # Prohibited motion encoding.
        ("c409ffffff", 0x52, 13),  # Unknown illuminance.
        ("4008c801", 0xD16305, 12),  # Truncated trailing record.
        ("4008c8", 0xD16305, 99),  # Source outside known elements.
        ("4008c8", 0xDC6305, 12),  # Unrelated vendor opcode.
    ],
)
def test_unknown_or_unrelated_reports_do_not_create_entities(
    platforms, data, opcode, src
):
    async def run():
        await platforms.setup()
        await platforms.deliver(bytes.fromhex(data), opcode=opcode, src=src)
        assert not platforms.binary and not platforms.numeric

    asyncio.run(run())


@pytest.mark.parametrize("vendor", [False, True])
def test_observed_properties_require_a_supported_sensor_model(platforms, vendor):
    p = platforms
    p.coordinator.elements[0].sig_models.clear()
    if vendor:
        p.coordinator.elements[0].vendor_models.add((0x0563, 0x1003))

    async def run():
        await p.setup()
        await p.deliver(bytes.fromhex("400800"))
        assert len(p.binary) == int(vendor)

    asyncio.run(run())


def test_missing_values_clear_state_and_advertisements_do_not_keep_sensors_available(
    platforms,
):
    p = platforms

    async def run():
        await p.setup()
        await p.deliver(bytes.fromhex("4008c8"))
        await p.deliver(bytes.fromhex("c409241300"), opcode=0x52, src=13)
        for entity in p.binary + p.numeric:
            await entity.async_added_to_hass()
        p.coordinator.available = False
        assert p.coordinator.reachable
        p.coordinator._notify()
        assert not any(e._attr_available for e in p.binary + p.numeric)
        p.coordinator.available = True
        p.coordinator.sensor_values.clear()
        p.coordinator._notify()
        assert p.binary[0]._attr_is_on is None
        assert p.numeric[0]._attr_native_value is None
        assert not any(e._attr_available for e in p.binary + p.numeric)
        assert p.numeric[0]._attr_extra_state_attributes == {}

    asyncio.run(run())


def test_discovery_listeners_are_removed_on_unload(platforms):
    p = platforms

    async def run():
        await p.setup()
        assert len(p.coordinator._listeners) == 2
        for remove in p.removers:
            remove()
        assert not p.coordinator._listeners
        await p.deliver(bytes.fromhex("4008c8"))
        assert not p.binary

    asyncio.run(run())


def test_addition_is_safe_when_it_causes_a_nested_coordinator_update(platforms):
    p = platforms
    package = type(p.coordinator).__module__.rsplit(".", 1)[0]
    module = importlib.import_module(f"{package}.binary_sensor")

    def add(entities):
        p.binary.extend(entities)
        p.coordinator._notify()

    entry = types.SimpleNamespace(
        runtime_data=p.coordinator, async_on_unload=p.removers.append
    )

    async def run():
        await module.async_setup_entry(None, entry, add)
        await p.deliver(bytes.fromhex("400800"))
        assert len(p.binary) == 1

    asyncio.run(run())

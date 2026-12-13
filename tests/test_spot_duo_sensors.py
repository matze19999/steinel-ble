"""Discover the Spot DUO SC's sensor models without guessing element offsets."""

import asyncio
import types
from unittest.mock import AsyncMock, Mock

import pytest

from tests.test_import_setup import integration as integration  # noqa: F401


@pytest.fixture
def lamp(integration):
    module = integration.coordinator
    entry = types.SimpleNamespace(
        options={},
        data={
            "address": "AA:BB:CC:DD:EE:FF",
            "unicast_address": 0x100,
            "product_id": 6994,
        },
    )
    coordinator = module.SteinelCoordinator(types.SimpleNamespace(data={}), entry)
    coordinator.elements = [
        module.ElementComposition(0x100, {0x1300}, set()),
        module.ElementComposition(0x101, {0x130F}, set()),
        module.ElementComposition(0x102, set(), set()),
        module.ElementComposition(0x103, set(), set()),
    ]
    coordinator._schedule_state_persist = Mock()
    coordinator._update_entry = Mock(side_effect=entry.data.update)
    # The test composition places the sensor on the last element. The code
    # must consult the model list rather than assume the usual +2/+3 layout.
    page = bytes(11) + bytes.fromhex("000001000013000001000f1300000000000001000011")

    async def reply(address, opcode, data, expected, **kwargs):
        if opcode == 0x8008:
            assert (address, data, expected, kwargs["device_key"]) == (
                0x100,
                b"\x00",
                0x02,
                True,
            )
            status = page
        elif opcode == 0x803D:
            assert (address, data, expected, kwargs["device_key"]) == (
                0x100,
                bytes.fromhex("030100000011"),
                0x803E,
                True,
            )
            status = b"\x00" + data
        else:
            assert (address, opcode, data, expected) == (0x103, 0x8231, b"", 0x52)
            assert not kwargs.get("device_key")
            status = bytes.fromhex("4008c8c409000000")
            coordinator._access_received(address, expected, status)
        assert kwargs["response_matcher"](status)
        return address, status

    coordinator.node = types.SimpleNamespace(request=AsyncMock(side_effect=reply))
    return coordinator


def test_setup_binds_only_the_reported_model_and_reads_valid_values(lamp):
    asyncio.run(lamp._async_setup_spot_duo_sensors())
    assert lamp.elements[2].sig_models == set()
    assert lamp.entry.data["elements"][3]["sig_models"] == [0x1100]
    assert lamp.sensor_values[(0x103, "motion")].value is True
    assert lamp.sensor_values[(0x103, "illuminance")].value == 0
    assert lamp.sensor_reads["0103"]["confirmed"]
    assert lamp.polled_sensor_properties == {}


@pytest.mark.parametrize(
    "reply", [(0x101, bytes(11)), (0x100, bytes(15)), TimeoutError()]
)
def test_failed_model_lookup_never_writes_or_prevents_lamp_setup(lamp, reply):
    lamp.node.request.side_effect = [reply]
    asyncio.run(lamp._async_setup_spot_duo_sensors())
    lamp.node.request.assert_awaited_once()
    lamp._update_entry.assert_not_called()
    assert lamp.sensor_model_discovery["error"]


def test_imported_devices_keep_existing_bindings(lamp):
    lamp.entry.data["existing_mesh"] = True
    asyncio.run(lamp._async_setup_spot_duo_sensors())
    lamp.node.request.assert_not_awaited()


def test_rejected_binding_keeps_model_out_of_cache(lamp):
    reply = lamp.node.request.side_effect

    async def reject(address, opcode, data, expected, **kwargs):
        if opcode == 0x803D:
            return address, b"\x02" + data
        return await reply(address, opcode, data, expected, **kwargs)

    lamp.node.request.side_effect = reject
    asyncio.run(lamp._async_setup_spot_duo_sensors())
    assert lamp.elements[3].sig_models == set()
    assert "0103" in lamp.sensor_model_discovery["sensor_errors"]
    assert lamp.node.request.await_count == 2

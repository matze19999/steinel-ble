"""Tests for a second lamp reached through the Mesh and the permanent light."""
# ruff: noqa: F811  (pytest fixture imported from test_import_setup)

from __future__ import annotations

import asyncio
import importlib
from unittest.mock import AsyncMock, Mock

import pytest

from tests.test_import_setup import _command_coordinator
from tests.test_import_setup import integration as integration  # noqa: F401

LIGHT = [2, 4096, 4098, 4100, 4102, 4103, 4608, 4609, 4864, 4865]
LC = [4096, 4097, 4613, 4879, 4880]


def _element(integration, address, sig, vendor=()):
    mesh = importlib.import_module(f"{integration.coordinator.__package__}.mesh")
    return mesh.ElementComposition(address, set(sig), set(vendor))


def _l830(integration, remote="0002"):
    coordinator = _command_coordinator(integration)
    coordinator.entry.data.update(
        {
            "unicast_address": 10,
            "product_id": 6939,
            "sensor_properties": {"12": ["motion"]},
        }
    )
    coordinator.elements = [
        _element(integration, 10, LIGHT),
        _element(integration, 11, LC, {(0x0563, 0x1001)}),
        _element(integration, 12, [0x1100, 0x1101], {(0x0563, 0x1003)}),
        _element(integration, 13, [0x1100, 0x1101]),
    ]
    coordinator.loaded_options = {"remote_node": remote} if remote else {}
    coordinator.lc_modes = {}
    coordinator.group_is_on = {}
    coordinator.group_brightness = {}
    coordinator.node.send_access = AsyncMock()
    coordinator._lc_lock = asyncio.Lock()
    return coordinator


def test_remote_node_mirrors_the_element_layout(integration):
    coordinator = _l830(integration)
    assert coordinator.remote_primary == 2
    assert [e.address for e in coordinator.remote_elements] == [2, 3, 4, 5]
    assert coordinator.node_primaries == [10, 2]
    assert coordinator.node_primary(4) == 2
    assert coordinator.node_primary(12) == 10
    assert coordinator.is_remote(3)
    assert not coordinator.is_remote(11)


def test_sensor_properties_add_l830_lux_and_remote_sensors(integration):
    coordinator = _l830(integration)
    assert coordinator.sensor_properties == {
        "12": ["motion"],
        "13": ["illuminance"],
        "4": ["motion"],
        "5": ["illuminance"],
    }
    assert coordinator.lc_controllers == [11, 3]
    assert coordinator.supports_sensor_lighting(3)


@pytest.mark.parametrize("remote", ["", "000B", "000C", "8000", "xyz"])
def test_invalid_or_overlapping_remote_nodes_are_ignored(integration, remote):
    coordinator = _l830(integration, remote)
    assert coordinator.remote_primary is None
    assert coordinator.remote_elements == []
    assert coordinator.lc_controllers == [11]


def test_remote_device_hangs_off_the_connected_lamp(integration):
    coordinator = _l830(integration)
    coordinator.entry.title = "Rechts"
    info = coordinator.device_info_for(4)
    assert info["identifiers"] == {("steinel_ble", "AA:BB:CC:DD:EE:FF_mesh_0002")}


def test_plain_sig_lux_element_is_read_with_sig_sensor_get(integration):
    coordinator = _l830(integration)
    coordinator._sensor_request_lock = asyncio.Lock()
    coordinator.loaded_options = {}
    coordinator._option = Mock(return_value=15)
    coordinator.node.request = AsyncMock(return_value=(13, bytes.fromhex("c409f8d301")))
    coordinator.node.request_vendor = AsyncMock()
    assert asyncio.run(coordinator.async_get_sensor(13, 0x004E)) == bytes.fromhex(
        "f8d301"
    )
    assert coordinator.node.request.await_args.args[1] == 0x8231
    coordinator.node.request_vendor.assert_not_awaited()


def test_permanent_light_on_and_back_to_automatic(integration, monkeypatch):
    monkeypatch.setattr(integration.coordinator.asyncio, "sleep", AsyncMock())
    coordinator = _l830(integration)
    calls = []

    async def set_mode(address, occupancy, state):
        calls.append((address, occupancy, state))
        coordinator.lc_modes[(address, occupancy)] = state
        return state

    coordinator.async_set_lc_mode = set_mode
    asyncio.run(coordinator.async_set_permanent_light(0xC000, True))
    coordinator.node.send_access.assert_awaited_with(0xC000, 0x824D, b"\xff\xff\x00")
    assert calls == [(11, False, False), (3, False, False)]
    assert coordinator.permanent_light is True

    calls.clear()
    coordinator.node.send_access.reset_mock()
    asyncio.run(coordinator.async_set_permanent_light(0xC000, False))
    sent = [call.args for call in coordinator.node.send_access.await_args_list]
    assert (0xC000, 0x8203, b"\x00\x00") in sent
    assert (0xC000, 0x8293, b"\x01") in sent
    assert calls == [
        (11, False, True),
        (11, True, True),
        (3, False, True),
        (3, True, True),
    ]
    assert coordinator.permanent_light is False


def test_unreachable_remote_controller_does_not_fail_permanent_light(
    integration, monkeypatch
):
    monkeypatch.setattr(integration.coordinator.asyncio, "sleep", AsyncMock())
    coordinator = _l830(integration)
    errors = importlib.import_module("homeassistant.exceptions")

    async def set_mode(address, occupancy, state):
        if address == 3:
            raise errors.HomeAssistantError("timeout")
        coordinator.lc_modes[(address, occupancy)] = state
        return state

    coordinator.async_set_lc_mode = set_mode
    asyncio.run(coordinator.async_set_permanent_light(0xC000, False))
    assert coordinator.lc_modes[(11, False)] is True
    # The unconfirmed remote lamp shows the mode the group message requested.
    assert coordinator.lc_modes[(3, False)] is True


def test_missed_remote_confirmation_is_retried(integration, monkeypatch):
    monkeypatch.setattr(integration.coordinator.asyncio, "sleep", AsyncMock())
    coordinator = _l830(integration)
    errors = importlib.import_module("homeassistant.exceptions")
    attempts = []

    async def set_mode(address, occupancy, state):
        attempts.append(address)
        if address == 3 and attempts.count(3) == 1:
            raise errors.HomeAssistantError("timeout")
        coordinator.lc_modes[(address, occupancy)] = state
        return state

    coordinator.async_set_lc_mode = set_mode
    asyncio.run(coordinator.async_set_permanent_light(0xC000, True))
    assert attempts == [11, 3, 3]
    assert coordinator.permanent_light is True


def test_on_power_up_is_read_and_set_per_node(integration):
    coordinator = _l830(integration)
    coordinator.on_power_up = {}
    coordinator.node.request = AsyncMock(return_value=(2, b"\x02"))
    assert asyncio.run(coordinator.async_set_on_power_up(2, 2)) == 2
    assert coordinator.node.request.await_args.args == (2, 0x8213, b"\x02", 0x8212)
    assert coordinator.on_power_up == {2: 2}
    assert coordinator.supports_on_power_up(10)
    assert coordinator.supports_on_power_up(2)
    with pytest.raises(ValueError):
        asyncio.run(coordinator.async_set_on_power_up(2, 5))


def test_operating_profile_of_remote_node_uses_its_own_elements(integration):
    coordinator = _l830(integration)
    coordinator.operating_profiles = {}
    coordinator.l810_profile = None
    coordinator.node.request = AsyncMock(return_value=(2, b"\x00\x07\x00"))
    coordinator.node.request_vendor = AsyncMock(
        return_value=(3, 0xC76305, b"\x1f\x00\x07\x00")
    )
    asyncio.run(coordinator.async_set_operating_profile(2, 7))
    assert coordinator.node.request.await_args.args[0] == 2
    assert coordinator.node.request_vendor.await_args.args[:3] == (
        3,
        0xC5,
        b"\x1f\x00\x07\x00",
    )
    assert coordinator.operating_profiles == {2: 7}
    assert coordinator.l810_profile is None

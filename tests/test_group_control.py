"""Tests for switching a native Mesh group through one connected node."""
# ruff: noqa: F811  (pytest fixture imported from test_import_setup)

from __future__ import annotations

import asyncio
import types
from unittest.mock import AsyncMock, Mock

import pytest

from tests.test_import_setup import _command_coordinator
from tests.test_import_setup import integration as integration  # noqa: F401


def _group_module(integration):
    import importlib

    return importlib.import_module(f"{integration.coordinator.__package__}.mesh_group")


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, None), ("", None), ("  ", None), ("c000", 0xC000), ("0xC001", 0xC001)],
)
def test_parse_group_address(integration, value, expected):
    assert _group_module(integration).parse_group_address(value) == expected


@pytest.mark.parametrize("value", ["000A", "FFFF", "BFFF", "xyz"])
def test_parse_group_address_rejects_non_groups(integration, value):
    with pytest.raises(ValueError):
        _group_module(integration).parse_group_address(value)


def _group_coordinator(integration):
    coordinator = _command_coordinator(integration)
    coordinator.group_is_on = {}
    coordinator.group_brightness = {}
    coordinator.node.send_access = AsyncMock()
    coordinator.node.next_tid = Mock(return_value=7)
    coordinator._arm_idle_disconnect = Mock()
    return coordinator


def test_group_on_off_uses_unacknowledged_generic_onoff(integration, monkeypatch):
    monkeypatch.setattr(integration.coordinator.asyncio, "sleep", AsyncMock())
    coordinator = _group_coordinator(integration)
    asyncio.run(coordinator.async_set_group(0xC000, on=True))
    assert coordinator.node.send_access.await_count == 2
    coordinator.node.send_access.assert_awaited_with(0xC000, 0x8203, b"\x01\x07")
    assert coordinator.group_is_on == {0xC000: True}
    coordinator.node.request.assert_not_awaited()

    asyncio.run(coordinator.async_set_group(0xC000, on=False, repeats=1))
    coordinator.node.send_access.assert_awaited_with(0xC000, 0x8203, b"\x00\x07")
    assert coordinator.group_is_on == {0xC000: False}


def test_group_brightness_uses_unacknowledged_lightness(integration, monkeypatch):
    monkeypatch.setattr(integration.coordinator.asyncio, "sleep", AsyncMock())
    coordinator = _group_coordinator(integration)
    asyncio.run(coordinator.async_set_group(0xC000, on=True, brightness=255))
    coordinator.node.send_access.assert_awaited_with(0xC000, 0x824D, b"\xff\xff\x07")
    assert coordinator.group_brightness == {0xC000: 255}


def test_group_retransmission_keeps_the_same_tid(integration, monkeypatch):
    monkeypatch.setattr(integration.coordinator.asyncio, "sleep", AsyncMock())
    coordinator = _group_coordinator(integration)
    asyncio.run(coordinator.async_set_group(0xC000, on=True, repeats=3))
    coordinator.node.next_tid.assert_called_once()
    assert {c.args for c in coordinator.node.send_access.await_args_list} == {
        (0xC000, 0x8203, b"\x01\x07")
    }


def test_group_transport_error_is_reported(integration):
    coordinator = _group_coordinator(integration)
    coordinator.node.send_access.side_effect = ConnectionError("lost")
    with pytest.raises(integration.coordinator.HomeAssistantError):
        asyncio.run(coordinator.async_set_group(0xC000, on=True, repeats=1))
    assert coordinator.group_is_on == {}
    assert coordinator._light_commands == 0


@pytest.mark.parametrize(
    "group,brightness", [(0xFFFF, None), (0x0001, None), (0xC000, 256), (0xC000, -1)]
)
def test_invalid_group_commands_do_not_send(integration, group, brightness):
    coordinator = _group_coordinator(integration)
    with pytest.raises(ValueError):
        asyncio.run(coordinator.async_set_group(group, on=True, brightness=brightness))
    coordinator.node.send_access.assert_not_awaited()
    assert coordinator._light_commands == 0


def test_options_flow_normalises_group_address(integration):
    flow = integration.flow.SteinelOptionsFlow()
    flow.config_entry = types.SimpleNamespace(data={}, options={})
    result = asyncio.run(flow.async_step_init({"group_address": "c000"}))
    assert result["data"] == {"group_address": "C000"}


def test_options_flow_rejects_unicast_group_address(integration):
    flow = integration.flow.SteinelOptionsFlow()
    flow.config_entry = types.SimpleNamespace(data={}, options={})
    result = asyncio.run(flow.async_step_init({"group_address": "000A"}))
    assert result["errors"] == {"group_address": "invalid_group_address"}

"""Explicit native LC actions must work without guessed motion capabilities."""

from __future__ import annotations

import asyncio
import copy
import importlib
from unittest.mock import AsyncMock, Mock

import pytest

from tests.test_import_setup import integration as integration  # noqa: F401
from tests.test_lc_controls import controls as controls  # noqa: F401


@pytest.fixture
def lamp(controls):
    c = controls.coordinator
    c.entry.data.update(product_id=7509, existing_mesh=True, sensor_properties={})
    c._update_entry = Mock(side_effect=lambda values: c.entry.data.update(values))
    states = {False: False, True: False}
    c.node.next_tid = Mock(return_value=7)
    c.node.send_access = AsyncMock()
    c.node.configure = AsyncMock()

    async def reply(address, opcode, parameters, expected, **kwargs):
        assert address == 11
        assert not kwargs.get("device_key", False)
        if opcode in (0x8291, 0x8295):
            data = bytes([states[opcode == 0x8295]])
        elif opcode in (0x8292, 0x8296):
            assert parameters == b"\x01"
            states[opcode == 0x8296] = True
            data = b"\x01"
        else:
            assert opcode == 0x829A and parameters == b"\x01\x07"
            data = b"\x00\x01\x01"  # Fading on; present state is still off.
        assert kwargs["response_matcher"](data)
        c._access_received(address, expected, data)
        return address, data

    c.node.request = AsyncMock(side_effect=reply)
    return c, controls, states


def test_resume_without_discovered_motion_only_enables_confirmed_modes(lamp):
    c, _, states = lamp
    original = copy.deepcopy(c.entry.data)
    assert not c.sensor_properties and not c.lc_controllers
    asyncio.run(c.async_lc_action(11))
    assert states == {False: True, True: True}
    assert [call.args[1] for call in c.node.request.await_args_list] == [
        0x8291,
        0x8295,
        0x8292,
        0x8296,
    ]
    assert c.lc_actions["000b"]["before"] == {"mode": False, "occupancy": False}
    assert c.lc_actions["000b"]["confirmed"]
    assert c.entry.data == original
    c.node.send_access.assert_not_awaited()
    c.node.configure.assert_not_awaited()


def test_native_cycle_uses_lc_light_on_and_retains_current_transition_state(lamp):
    c, _, _ = lamp
    asyncio.run(c.async_lc_action(11, start_cycle=True))
    assert c.lc_actions["000b"]["confirmed"]
    assert c.lc_actions["000b"]["light_status"] == "000101"
    assert c.is_on[11] is False  # The target is on; do not invent present on.
    assert c.node.request.await_args.args[:4] == (11, 0x829A, b"\x01\x07", 0x829C)
    assert c._light_commands == 0


@pytest.mark.parametrize("bad", [b"", b"\x02", b"\x00\x00", b"\x00\x00\x01"])
def test_cycle_rejects_malformed_or_off_ack(lamp, bad):
    c, controls, _ = lamp
    reply = c.node.request.side_effect

    async def wrong(address, opcode, *args, **kwargs):
        if opcode == 0x829A:
            return address, bad
        return await reply(address, opcode, *args, **kwargs)

    c.node.request.side_effect = wrong
    with pytest.raises(controls.error, match="not acknowledged"):
        asyncio.run(c.async_lc_action(11, start_cycle=True))
    assert not c.lc_actions["000b"]["confirmed"]
    assert c.lc_actions["000b"]["phase"] == "request_light_on"
    assert c._light_commands == 0


@pytest.mark.parametrize("failed_opcode", [0x8291, 0x8295, 0x8292, 0x8296])
def test_mode_timeout_prevents_cycle_and_records_partial_failure(lamp, failed_opcode):
    c, controls, _ = lamp
    reply = c.node.request.side_effect

    async def fail(address, opcode, *args, **kwargs):
        if opcode == failed_opcode:
            raise TimeoutError("no mode response")
        return await reply(address, opcode, *args, **kwargs)

    c.node.request.side_effect = fail
    with pytest.raises(controls.error):
        asyncio.run(c.async_lc_action(11, start_cycle=True))
    assert not c.lc_actions["000b"]["confirmed"]
    assert "error" in c.lc_actions["000b"]
    assert all(call.args[1] != 0x829A for call in c.node.request.await_args_list)
    assert c._light_commands == 0


def test_negative_mode_confirmation_is_not_success(lamp):
    c, controls, _ = lamp
    reply = c.node.request.side_effect

    async def refuse(address, opcode, *args, **kwargs):
        if opcode == 0x8292:
            return address, b"\x00"
        return await reply(address, opcode, *args, **kwargs)

    c.node.request.side_effect = refuse
    with pytest.raises(controls.error, match="not accepted"):
        asyncio.run(c.async_lc_action(11))
    assert not c.lc_modes[(11, False)]
    assert not c.lc_actions["000b"]["confirmed"]


def test_actions_reject_an_unbound_lc_address_before_network_access(lamp):
    c, controls, _ = lamp
    with pytest.raises(controls.error, match="No bound"):
        asyncio.run(c.async_lc_action(10))
    c.async_ensure_connected.assert_not_awaited()
    c.node.request.assert_not_awaited()


@pytest.mark.parametrize("source,data", [(12, b"\x01"), (11, b""), (11, b"\x02")])
def test_invalid_mode_get_does_not_change_settings(lamp, source, data):
    c, controls, _ = lamp
    c.node.request.side_effect = None
    c.node.request.return_value = (source, data)
    with pytest.raises(controls.error):
        asyncio.run(c.async_lc_action(11))
    assert c.node.request.await_count == 1
    assert not c.lc_actions["000b"]["confirmed"]


def test_buttons_exist_without_a_motion_entity_and_follow_availability(lamp):
    c, controls, _ = lamp
    module = importlib.import_module(f"{type(c).__module__.rsplit('.', 1)[0]}.button")
    buttons = []

    async def run():
        await module.async_setup_entry(None, controls.entry, buttons.extend)
        assert [b._attr_translation_key for b in buttons] == [
            "resume_automation",
            "start_light_cycle",
            "read_sensor_values",
        ]
        await buttons[0].async_added_to_hass()
        c.async_lc_action = AsyncMock()
        await buttons[0].async_press()
        await buttons[1].async_press()
        assert c.async_lc_action.await_args_list[0].args == (11,)
        assert c.async_lc_action.await_args_list[0].kwargs == {"start_cycle": False}
        assert c.async_lc_action.await_args_list[1].kwargs == {"start_cycle": True}
        c.available = False
        c._notify()
        assert not buttons[0].available
        c.available = True
        c._setup_pending = True
        assert not buttons[0].available
        buttons[0].remove_callback()
        assert not c._listeners

    asyncio.run(run())


def test_read_sensor_values_is_read_only_and_decodes_real_properties(lamp):
    c, _, _ = lamp
    original = copy.deepcopy(c.entry.data)

    async def reply(address, opcode, parameters, expected, **kwargs):
        assert opcode == 0x8231 and parameters == b"" and expected == 0x52
        assert not kwargs.get("device_key", False)
        data = bytes.fromhex("400800") if address == 12 else bytes.fromhex("c409241300")
        assert kwargs["response_matcher"](data)
        c._access_received(address, expected, data)
        return address, data

    c.node.request.side_effect = reply
    asyncio.run(c.async_read_sensor_values(10))
    assert c.sensor_values[(12, "motion")].value is False
    assert c.sensor_values[(13, "illuminance")].value == 49
    assert c.sensor_reads["000c"]["properties"] == ["0042"]
    assert c.entry.data["sig_sensor_properties"] == {
        "12": ["motion"],
        "13": ["illuminance"],
    }
    assert {
        key: value
        for key, value in c.entry.data.items()
        if key != "sig_sensor_properties"
    } == original
    c.node.configure.assert_not_awaited()
    c.node.send_access.assert_not_awaited()


def test_one_missing_sensor_does_not_prevent_other_sensor_diagnostics(lamp):
    c, controls, _ = lamp

    async def reply(address, *args, **kwargs):
        if address == 12:
            raise TimeoutError()
        return address, b""  # A valid empty Sensor Status is not fake motion.

    c.node.request.side_effect = reply
    with pytest.raises(controls.error, match="incomplete"):
        asyncio.run(c.async_read_sensor_values(10))
    assert not c.sensor_reads["000c"]["confirmed"]
    assert c.sensor_reads["000d"]["confirmed"]
    assert not c.sensor_values


def test_sensor_read_requires_a_known_bound_server(lamp):
    c, controls, _ = lamp
    c.elements = c.elements[:2]
    with pytest.raises(controls.error, match="No bound"):
        asyncio.run(c.async_read_sensor_values(10))
    c.node.request.assert_not_awaited()

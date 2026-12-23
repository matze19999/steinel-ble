"""Physical light state must refresh without sensor discovery or Mesh changes."""

from __future__ import annotations

import asyncio
import copy
from unittest.mock import AsyncMock, Mock

import pytest

from tests.test_import_setup import integration as integration  # noqa: F401
from tests.test_lc_controls import controls as controls  # noqa: F401


@pytest.fixture
def lamp(controls):
    coordinator = controls.coordinator
    coordinator.entry.data.update(
        product_id=7509, existing_mesh=True, sensor_properties={}
    )
    coordinator.node.next_tid = Mock(return_value=0)
    coordinator.node.send_access = AsyncMock()
    coordinator.node.configure = AsyncMock()
    coordinator.is_on.update({10: True, 11: True})
    coordinator.brightness[10] = 255
    physical = {"level": 65535}

    async def reply(address, opcode, parameters, expected, **kwargs):
        assert parameters == b""  # Every refresh is a read, not a Set.
        assert not kwargs.get("device_key", False)
        if opcode == 0x824B:
            data = physical["level"].to_bytes(2, "little")
        else:
            data = bytes([int(physical["level"] > 0)])
        assert kwargs["response_matcher"](data)
        # MeshNode delivers authenticated replies through this callback.
        coordinator._access_received(address, expected, data)
        return address, data

    coordinator.node.request = AsyncMock(side_effect=reply)
    return coordinator, physical, controls


def test_imported_light_tracks_dimming_and_off_without_sensors(lamp):
    coordinator, physical, _ = lamp
    original = copy.deepcopy(coordinator.entry.data)

    async def run():
        physical["level"] = 16384
        await coordinator._async_poll_light_states()
        assert coordinator.is_on == {10: True, 11: True}
        assert coordinator.brightness[10] == 64
        physical["level"] = 0
        await coordinator._async_poll_light_states()
        assert coordinator.is_on == {10: False, 11: False}
        assert coordinator.brightness[10] == 0

    asyncio.run(run())
    coordinator.async_ensure_connected.assert_not_awaited()
    coordinator.node.send_access.assert_not_awaited()
    coordinator.node.configure.assert_not_awaited()
    assert coordinator.entry.data == original
    assert coordinator.light_state_reads["000a"]["last_success"]
    assert coordinator.light_state_reads["000b"]["reason"] == "poll"


def test_lc_poll_does_not_mix_generic_control_and_lc_state(lamp):
    coordinator, _, _ = lamp
    coordinator.elements[1].sig_models.add(0x1000)
    seen = []
    coordinator.async_add_listener(lambda: seen.append(coordinator.is_on[11]))
    reply = coordinator.node.request.side_effect

    async def different_states(address, opcode, *args, **kwargs):
        if address == 11 and opcode == 0x8201:
            coordinator._access_received(11, 0x8204, b"\x00")
            return 11, b"\x00"
        return await reply(address, opcode, *args, **kwargs)

    coordinator.node.request.side_effect = different_states
    asyncio.run(coordinator._async_poll_light_states())
    assert False not in seen
    assert not any(
        c.args[:2] == (11, 0x8201) for c in coordinator.node.request.await_args_list
    )
    assert any(
        c.args[:2] == (11, 0x8299) for c in coordinator.node.request.await_args_list
    )


def test_unsolicited_generic_status_cannot_overwrite_lc_state(lamp):
    coordinator, _, _ = lamp
    coordinator.elements[1].sig_models.add(0x1000)
    coordinator._access_received(11, 0x8204, b"\x00")
    assert coordinator.is_on[11] is True
    coordinator._access_received(11, 0x829C, b"\x00")
    assert coordinator.is_on[11] is False
    coordinator._access_received(10, 0x8204, b"\x00")
    assert coordinator.is_on[10] is False


def test_lc_poll_opt_out_keeps_primary_polling_and_explicit_lc_reads(lamp):
    coordinator, physical, _ = lamp
    coordinator.elements[1].sig_models.add(0x1000)
    coordinator.entry.options["poll_light_lc"] = False
    physical["level"] = 0

    async def run():
        await coordinator._async_poll_light_states()
        assert coordinator.is_on == {10: False, 11: True}
        assert {call.args[0] for call in coordinator.node.request.await_args_list} == {
            10
        }
        assert coordinator.light_state_reads["000a"]["completed"]
        assert "000b" not in coordinator.light_state_reads

        await coordinator._async_refresh_light_states(11)
        assert coordinator.light_state_reads["000b"]["reason"] == "startup"
        await coordinator.async_refresh_light_states(11)
        assert coordinator.light_state_reads["000b"]["reason"] == "manual"
        assert coordinator.is_on[11] is False

    asyncio.run(run())
    lc_calls = [
        c.args for c in coordinator.node.request.await_args_list if c.args[0] == 11
    ]
    assert lc_calls == [(11, 0x8299, b"", 0x829C)] * 2


@pytest.mark.parametrize(
    "condition",
    [
        "shutdown",
        "pending",
        "command",
        "failed",
        "unavailable",
        "no_node",
        "disconnected",
        "no_transport",
    ],
)
def test_polling_never_reconnects_or_competes_with_pending_work(lamp, condition):
    coordinator, _, _ = lamp
    node = coordinator.node
    if condition == "shutdown":
        coordinator._shutting_down = True
    elif condition == "pending":
        coordinator._setup_pending = True
    elif condition == "command":
        coordinator._light_commands = 1
    elif condition == "failed":
        coordinator._connection_failed = True
    elif condition == "unavailable":
        coordinator.available = False
    elif condition == "no_node":
        coordinator.node = None
    elif condition == "disconnected":
        coordinator.transport.client.is_connected = False
    elif condition == "no_transport":
        coordinator.transport = None
    asyncio.run(coordinator._async_poll_light_states())
    node.request.assert_not_awaited()
    coordinator.async_ensure_connected.assert_not_awaited()


def test_entity_update_reads_only_the_requested_light(lamp):
    coordinator, physical, controls = lamp
    physical["level"] = 0
    entity = controls.light.SteinelMeshLight(coordinator, coordinator.elements[0])
    asyncio.run(entity.async_update())
    assert entity.is_on is False and entity.brightness == 0
    assert {call.args[0] for call in coordinator.node.request.await_args_list} == {10}
    assert coordinator.is_on[11] is True
    assert entity._attr_should_poll is False
    assert coordinator.light_state_reads["000a"]["reason"] == "manual"
    coordinator.async_ensure_connected.assert_awaited_once()


def test_manual_timeout_is_reported_without_inventing_state(lamp):
    coordinator, _, controls = lamp
    coordinator.node.request.side_effect = TimeoutError("no status")
    entity = controls.light.SteinelMeshLight(coordinator, coordinator.elements[0])
    with pytest.raises(controls.error, match="refresh incomplete"):
        asyncio.run(entity.async_update())
    assert entity.is_on is True and entity.brightness == 255
    assert "last_success" not in coordinator.light_state_reads["000a"]
    assert coordinator.light_state_reads["000a"]["errors"]


def test_one_missing_reply_does_not_stop_other_reads(lamp):
    coordinator, physical, _ = lamp
    physical["level"] = 0
    reply = coordinator.node.request.side_effect

    async def sometimes_missing(address, opcode, *args, **kwargs):
        if opcode == 0x8201:
            raise TimeoutError("no OnOff reply")
        return await reply(address, opcode, *args, **kwargs)

    coordinator.node.request.side_effect = sometimes_missing
    asyncio.run(coordinator._async_poll_light_states())
    assert coordinator.is_on == {10: False, 11: False}
    assert coordinator.available
    assert coordinator.light_state_reads["000a"]["errors"]["8201"]
    assert coordinator.light_state_reads["000b"]["errors"] == {}


def test_disabled_polling_does_not_create_a_task(lamp):
    coordinator, _, _ = lamp
    coordinator.entry.options["light_poll_interval"] = 0
    coordinator.entry.async_create_background_task = Mock()
    coordinator._start_light_polling()
    coordinator.entry.async_create_background_task.assert_not_called()


def test_polling_task_starts_without_sensors_and_is_cancelled_on_unload(lamp):
    coordinator, _, controls = lamp
    coordinator._persist_light_states = Mock()
    coordinator.transport.disconnect = AsyncMock()

    async def run():
        coordinator.entry.async_create_background_task = Mock(
            side_effect=lambda hass, coro, name: asyncio.create_task(coro)
        )
        coordinator._start_light_polling()
        task = coordinator._light_poll_task
        coordinator._start_light_polling()
        coordinator.entry.async_create_background_task.assert_called_once()
        await asyncio.sleep(0)
        await coordinator.async_shutdown()
        assert task.cancelled()
        assert coordinator._light_poll_task is None

    asyncio.run(run())


def test_read_in_flight_cannot_steal_a_command_ack_and_yields_afterward(lamp):
    coordinator, _, _ = lamp
    entered, release = asyncio.Event(), asyncio.Event()
    opcodes = []

    async def reply(address, opcode, parameters, expected, **kwargs):
        opcodes.append(opcode)
        if opcode == 0x8201:
            entered.set()
            await release.wait()
            data = b"\x01"
        else:
            assert opcode == 0x8202
            data = b"\x00"
        coordinator._access_received(address, expected, data)
        return address, data

    coordinator.node.request.side_effect = reply

    async def run():
        poll = asyncio.create_task(coordinator._async_poll_light_states())
        await entered.wait()
        assert not coordinator.light_state_reads["000a"]["completed"]
        command = asyncio.create_task(coordinator.async_set_light(10, on=False))
        await asyncio.sleep(0)
        assert opcodes == [0x8201]
        release.set()
        await asyncio.gather(poll, command)

    asyncio.run(run())
    assert opcodes == [0x8201, 0x8202]
    assert coordinator.is_on[10] is False

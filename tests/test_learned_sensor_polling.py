"""Opt-in polling of late SIG properties must stay bounded and read-only."""

from __future__ import annotations

import asyncio
import copy
from unittest.mock import AsyncMock, Mock

import pytest

from tests.test_import_setup import integration as integration  # noqa: F401
from tests.test_lc_controls import controls as controls  # noqa: F401


@pytest.fixture
def lamp(controls):
    c = controls.coordinator
    c.entry.data.update(product_id=7509, existing_mesh=True, sensor_properties={})
    c._update_entry = Mock(side_effect=lambda values: c.entry.data.update(values))
    physical = {"motion": False, "lux": 0}
    c.node.send_access = AsyncMock()
    c.node.configure = AsyncMock()

    async def reply(address, opcode, parameters, expected, **kwargs):
        assert opcode == 0x8231 and parameters == b"" and expected == 0x52
        assert not kwargs.get("device_key", False)
        data = bytes.fromhex("4008") + bytes([200 if physical["motion"] else 0])
        data += bytes.fromhex("c409") + physical["lux"].to_bytes(3, "little")
        assert kwargs["response_matcher"](data)
        c._access_received(address, expected, data)
        return address, data

    c.node.request = AsyncMock(side_effect=reply)
    return c, physical, controls


def learn(lamp):
    c, _, _ = lamp
    # One successful, user-requested read can learn properties before opting in.
    c.elements = [c.elements[2]]
    asyncio.run(c.async_read_sensor_values(10))
    c.node.request.reset_mock()


def test_learning_does_not_enable_polling_by_default(lamp):
    c, _, _ = lamp
    original = copy.deepcopy(c.entry.data)
    learn(lamp)
    assert c.sensor_properties == {} and c.polled_sensor_properties == {}
    assert c.entry.data["sig_sensor_properties"] == {"12": ["illuminance", "motion"]}
    assert all(c.entry.data[key] == value for key, value in original.items())
    asyncio.run(c._async_poll_sensors())
    c.node.request.assert_not_awaited()


def test_one_unfiltered_read_updates_motion_and_clear_without_manual_button(lamp):
    c, physical, _ = lamp
    learn(lamp)
    c.entry.options["poll_observed_sensors"] = True

    async def run():
        physical["motion"] = True
        physical["lux"] = 4900
        await c._async_poll_sensors()
        assert c.sensor_values[(12, "motion")].value is True
        assert c.sensor_values[(12, "illuminance")].value == 49
        physical["motion"] = False
        await c._async_poll_sensors()
        assert c.sensor_values[(12, "motion")].value is False

    asyncio.run(run())
    assert c.node.request.await_count == 2  # Not one Get for each property.
    assert c.sensor_reads["000c"]["reason"] == "poll"
    assert c.sensor_properties == {}
    c.node.send_access.assert_not_awaited()
    c.node.configure.assert_not_awaited()
    # Background learned reads never own reconnection or reset the idle timer.
    assert c.async_ensure_connected.await_count == 1  # The original manual read.


def test_learned_properties_are_used_after_runtime_values_are_lost(lamp):
    c, _, _ = lamp
    learn(lamp)
    c.entry.options["poll_observed_sensors"] = True
    c.sensor_values.clear()
    assert c.polled_sensor_properties == {"12": ["illuminance", "motion"]}
    asyncio.run(c._async_poll_sensors())
    assert c.sensor_values[(12, "motion")].value is False


@pytest.mark.parametrize(
    "condition", ["command", "offline", "pending", "idle", "failed"]
)
def test_learned_poll_does_not_compete_or_wake_an_idle_connection(lamp, condition):
    c, _, _ = lamp
    learn(lamp)
    c.entry.options["poll_observed_sensors"] = True
    if condition == "command":
        c._light_commands = 1
    elif condition == "offline":
        c.available = False
    elif condition == "pending":
        c._setup_pending = True
    elif condition == "idle":
        c.transport = None
    elif condition == "failed":
        c._connection_failed = True
    asyncio.run(c._async_poll_sensors())
    c.node.request.assert_not_awaited()
    assert c.async_ensure_connected.await_count == 1


def test_unknown_values_do_not_erase_learned_capabilities_or_fake_motion_clear(lamp):
    c, physical, _ = lamp
    learn(lamp)
    c.entry.options["poll_observed_sensors"] = True
    physical["motion"] = True
    asyncio.run(c._async_poll_sensors())
    c.node.request.side_effect = TimeoutError("missed reply")
    asyncio.run(c._async_poll_sensors())
    assert c.sensor_values[(12, "motion")].value is True
    assert c.sensor_reads["000c"]["error"] == "missed reply"
    assert c.entry.data["sig_sensor_properties"]["12"] == ["illuminance", "motion"]


def test_opted_in_sig_reports_can_be_learned_after_startup(lamp):
    c, _, _ = lamp
    c.entry.options["poll_observed_sensors"] = True
    c._access_received(12, 0x52, bytes.fromhex("400800"))
    assert c.polled_sensor_properties == {"12": ["motion"]}
    assert c.sensor_properties == {}
    c.node.request.assert_not_awaited()


def test_passive_fallback_remains_non_polling_and_does_not_persist_a_plan(lamp):
    c, _, _ = lamp
    c._access_received(12, 0x52, bytes.fromhex("400800"))
    assert c.sensor_values[(12, "motion")].value is False
    assert "sig_sensor_properties" not in c.entry.data
    assert c.polled_sensor_properties == {}
    c._update_entry.assert_not_called()


def test_unbound_cached_addresses_are_not_polled(lamp):
    c, _, _ = lamp
    c.entry.options["poll_observed_sensors"] = True
    c.entry.data["sig_sensor_properties"] = {"99": ["motion"], "10": ["motion"]}
    assert c.polled_sensor_properties == {}
    asyncio.run(c._async_poll_sensors())
    c.node.request.assert_not_awaited()


def test_enabled_loop_can_learn_later_without_reloading_or_starting_duplicate_tasks(
    lamp,
):
    c, _, _ = lamp
    c.entry.options["poll_observed_sensors"] = True

    async def run():
        c.entry.async_create_background_task = Mock(
            side_effect=lambda hass, coro, name: asyncio.create_task(coro)
        )
        c._start_sensor_polling()
        task = c._sensor_task
        assert task is not None
        c._start_sensor_polling()
        c.entry.async_create_background_task.assert_called_once()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())


def test_unfiltered_property_reads_use_the_confirmed_route_even_with_vendor_model(lamp):
    c, _, _ = lamp
    learn(lamp)
    c.entry.options["poll_observed_sensors"] = True
    # The fixture has both SIG 0x1100 and the STEINEL extension on element 12.
    raw = asyncio.run(c.async_get_sensor(12, 0x0042))
    assert raw == b"\x00"
    assert c.node.request.await_args.args[2] == b""


def test_learning_does_not_replace_other_declared_vendor_properties(lamp):
    c, _, _ = lamp
    learn(lamp)
    c.entry.options["poll_observed_sensors"] = True
    c.entry.data["sensor_properties"] = {"12": ["temperature"]}
    c.node.request_vendor = AsyncMock(
        return_value=(12, 0xD16305, bytes.fromhex("e00914"))
    )
    asyncio.run(c._async_poll_sensors())
    assert c.node.request.await_count == 1
    c.node.request_vendor.assert_awaited_once()
    assert c.sensor_values[(12, "temperature")].value == 10


@pytest.mark.parametrize("seconds", [0, 2, 5, 90])
def test_polling_cycle_uses_the_configured_interval_without_overlap(
    lamp, monkeypatch, seconds
):
    c, _, _ = lamp
    c.entry.options["sensor_interval"] = seconds
    polls = 0

    async def poll():
        nonlocal polls
        polls += 1
        if polls == 2:
            c._shutting_down = True

    sleeper = AsyncMock()
    c._async_poll_sensors = poll
    module = __import__(type(c).__module__, fromlist=["asyncio"])
    monkeypatch.setattr(module.asyncio, "sleep", sleeper)
    asyncio.run(c._async_sensor_poll_loop())
    assert polls == 2
    sleeper.assert_awaited_once_with(max(2, seconds))


@pytest.mark.parametrize(
    "source,payload", [(12, "4008ff"), (12, "4008c801"), (99, "400800")]
)
def test_unknown_or_malformed_reports_cannot_create_a_poll_plan(lamp, source, payload):
    c, _, _ = lamp
    c.entry.options["poll_observed_sensors"] = True
    c._access_received(source, 0x52, bytes.fromhex(payload))
    assert c.polled_sensor_properties == {}
    assert "sig_sensor_properties" not in c.entry.data
    c.node.request.assert_not_awaited()

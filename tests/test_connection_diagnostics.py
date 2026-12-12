"""Connection failures must remain observable while setup is still running."""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
import types
from unittest.mock import AsyncMock, Mock

import pytest

from tests.test_import_setup import (
    _beacon_connection,
    _command_coordinator,
    _entry_data,
)
from tests.test_import_setup import integration as integration  # noqa: F401


@pytest.fixture
def diagnostics(integration, monkeypatch):
    package = sys.modules[integration.coordinator.__package__]
    package.SteinelConfigEntry = types.SimpleNamespace
    module = types.ModuleType("homeassistant.components.diagnostics")
    module.async_redact_data = lambda data, keys: {
        key: "**REDACTED**" if key in keys else value for key, value in data.items()
    }
    monkeypatch.setitem(sys.modules, module.__name__, module)
    bluetooth = integration.bluetooth
    bluetooth.async_last_service_info = Mock(
        return_value=types.SimpleNamespace(
            source="hci0", rssi=-78, service_uuids=["1828"], connectable=True
        )
    )
    bluetooth.async_ble_device_from_address = Mock(return_value=object())
    bluetooth.BluetoothReachabilityIntent = types.SimpleNamespace(
        CONNECTION="connection"
    )
    bluetooth.async_address_reachability_diagnostics = Mock(
        return_value=(
            "in connectable history; no scanner currently has it "
            "in its discovered devices"
        )
    )
    return importlib.import_module(f"{package.__name__}.diagnostics")


def _live_coordinator(integration):
    hass = types.SimpleNamespace(data={})
    entry = types.SimpleNamespace(
        data=_entry_data(),
        options={},
        title="RS5100",
        entry_id="test",
        state=types.SimpleNamespace(value="setup_in_progress"),
    )
    coordinator = integration.coordinator.SteinelCoordinator(hass, entry)
    return hass, entry, coordinator


def test_diagnostics_show_live_progress_during_setup(integration, diagnostics):
    hass, entry, coordinator = _live_coordinator(integration)
    entry.runtime_data = coordinator
    coordinator._set_connection_phase("establishing_connection")
    result = asyncio.run(diagnostics.async_get_config_entry_diagnostics(hass, entry))
    assert result["runtime"]["setup_in_progress"]
    assert result["runtime"]["connection"]["phase"] == "establishing_connection"
    assert not result["runtime"]["gatt_connected"]
    assert result["bluetooth"]["device_in_connectable_history"]
    assert "no scanner" in result["bluetooth"]["connection_reachability"]
    assert result["bluetooth"]["passive_advertisement"]["rssi"] == -78
    for key in ("net_key", "app_key", "device_key"):
        assert entry.data[key] not in json.dumps(result, default=str)
    integration.bluetooth.async_address_reachability_diagnostics.assert_called_once_with(
        hass, entry.data["address"], "connection"
    )


def test_diagnostics_include_bluetooth_before_runtime_exists(integration, diagnostics):
    hass, entry, _ = _live_coordinator(integration)
    result = asyncio.run(diagnostics.async_get_config_entry_diagnostics(hass, entry))
    assert result["runtime"]["setup_in_progress"]
    assert result["bluetooth"]["source"] == "hci0"


def test_incomplete_entry_can_still_export_diagnostics(integration, diagnostics):
    hass, entry, _ = _live_coordinator(integration)
    entry.data.pop("address")
    result = asyncio.run(diagnostics.async_get_config_entry_diagnostics(hass, entry))
    assert result["bluetooth"]["source"] is None
    assert result["entry"]["net_key"] == "**REDACTED**"


@pytest.mark.parametrize("missing", [False, True])
def test_optional_ha_diagnostics_cannot_break_export(integration, diagnostics, missing):
    hass, entry, _ = _live_coordinator(integration)
    if missing:
        del integration.bluetooth.async_address_reachability_diagnostics
    else:
        integration.bluetooth.async_address_reachability_diagnostics.side_effect = (
            RuntimeError("manager unavailable")
        )
    result = asyncio.run(diagnostics.async_get_config_entry_diagnostics(hass, entry))
    assert result["bluetooth"]["source"] == "hci0"
    assert "connection_reachability" not in result["bluetooth"]
    if not missing:
        assert result["bluetooth"]["reachability_diagnostics_error"] == "RuntimeError"


def test_runtime_is_published_before_setup_await_and_cancelled_cleanly(
    integration, monkeypatch
):
    lifecycle = importlib.import_module(
        f"{integration.coordinator.__package__}.__init__"
    )
    hass, entry, coordinator = _live_coordinator(integration)
    coordinator.async_shutdown = AsyncMock()
    entered = asyncio.Event()

    async def setup():
        entered.set()
        await asyncio.Future()

    coordinator.async_setup = setup
    monkeypatch.setattr(lifecycle, "SteinelCoordinator", lambda *_: coordinator)

    async def run():
        task = asyncio.create_task(lifecycle.async_setup_entry(hass, entry))
        await entered.wait()
        assert entry.runtime_data is coordinator
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    coordinator.async_shutdown.assert_awaited_once()


def test_slot_exhaustion_does_not_multiply_connector_retries(integration):
    coordinator = _command_coordinator(integration)
    coordinator._proxy_lock = asyncio.Lock()
    coordinator._option = Mock(return_value=6)
    coordinator._async_connect_proxy_attempt = AsyncMock(
        side_effect=integration.coordinator.BleakOutOfConnectionSlotsError(
            "No backend with an available connection slot that can reach address"
        )
    )
    with pytest.raises(integration.coordinator.SteinelConnectionError):
        asyncio.run(
            integration.coordinator.SteinelCoordinator._async_connect_proxy(coordinator)
        )
    coordinator._async_connect_proxy_attempt.assert_awaited_once()
    state = coordinator.connection_diagnostics
    assert state["attempt"] == 1 and state["attempt_limit"] == 6
    assert state["last_failure"]["phase"] == "backend_selection"


@pytest.mark.parametrize(
    "operation,phase",
    [
        ("connect", "establishing_connection"),
        ("subscribe", "subscribing"),
    ],
)
def test_failed_connection_is_cleaned_up_and_records_its_phase(
    integration, monkeypatch, operation, phase
):
    coordinator, transport, _ = _beacon_connection(integration, monkeypatch)
    getattr(transport, operation).side_effect = integration.coordinator.BleakError(
        "test failure"
    )
    with pytest.raises(integration.coordinator.BleakError):
        asyncio.run(coordinator._async_connect_proxy_attempt())
    transport.disconnect.assert_awaited_once()
    assert coordinator.transport is None and coordinator.node is None
    assert coordinator.connection_diagnostics["last_failure"]["phase"] == phase


def test_missing_device_is_distinguished_from_gatt_error(integration):
    coordinator = _command_coordinator(integration)
    coordinator._async_ble_device = AsyncMock(
        side_effect=integration.coordinator.SteinelConnectionError("No adapter")
    )
    coordinator.transport = None
    with pytest.raises(integration.coordinator.SteinelConnectionError):
        asyncio.run(coordinator._async_connect_proxy_attempt())
    assert (
        coordinator.connection_diagnostics["last_failure"]["phase"]
        == "selecting_device"
    )


def test_transient_gatt_failures_still_retry(integration, monkeypatch):
    coordinator = _command_coordinator(integration)
    coordinator._proxy_lock = asyncio.Lock()
    coordinator._option = Mock(return_value=3)
    coordinator._async_connect_proxy_attempt = AsyncMock(
        side_effect=[TimeoutError("GATT timeout"), None]
    )
    monkeypatch.setattr(integration.coordinator.asyncio, "sleep", AsyncMock())
    asyncio.run(
        integration.coordinator.SteinelCoordinator._async_connect_proxy(coordinator)
    )
    assert coordinator._async_connect_proxy_attempt.await_count == 2
    assert coordinator.connection_diagnostics["attempt"] == 2


def test_cleanup_failure_does_not_hide_connect_failure(integration, monkeypatch):
    coordinator, transport, _ = _beacon_connection(integration, monkeypatch)
    transport.connect.side_effect = integration.coordinator.BleakError(
        "original failure"
    )
    transport.disconnect.side_effect = RuntimeError("cleanup failure")
    with pytest.raises(integration.coordinator.BleakError, match="original failure"):
        asyncio.run(coordinator._async_connect_proxy_attempt())
    assert (
        coordinator.connection_diagnostics["last_failure"]["message"]
        == "original failure"
    )


def test_cancelled_gatt_connection_is_released(integration, monkeypatch):
    coordinator, transport, _ = _beacon_connection(integration, monkeypatch)
    entered = asyncio.Event()

    async def connect(**kwargs):
        entered.set()
        await asyncio.Future()

    transport.connect.side_effect = connect

    async def run():
        task = asyncio.create_task(coordinator._async_connect_proxy_attempt())
        await entered.wait()
        assert coordinator.transport is transport
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    transport.disconnect.assert_awaited_once()
    assert coordinator.transport is None and coordinator.node is None


def test_missing_proxy_service_is_distinguished_from_connect_failure(
    integration, monkeypatch
):
    coordinator, transport, _ = _beacon_connection(integration, monkeypatch)
    transport.has_service = Mock(return_value=False)
    transport.clear_cache = AsyncMock(return_value=False)
    with pytest.raises(integration.coordinator.SteinelConnectionError):
        asyncio.run(coordinator._async_connect_proxy_attempt())
    assert (
        coordinator.connection_diagnostics["last_failure"]["phase"]
        == "checking_proxy_service"
    )
    transport.subscribe.assert_not_awaited()
    transport.disconnect.assert_awaited_once()

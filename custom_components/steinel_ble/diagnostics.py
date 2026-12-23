"""Diagnostics support for Steinel Connect Bluetooth Mesh."""

from __future__ import annotations

from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import SteinelConfigEntry
from .const import CONF_APP_KEY, CONF_DEVICE_KEY, CONF_NET_KEY, CONF_STATIC_OOB

_REDACT = {CONF_APP_KEY, CONF_DEVICE_KEY, CONF_NET_KEY, CONF_STATIC_OOB}


def _advertisement(info) -> dict[str, Any]:
    """Describe a sighting without treating it as proof of GATT reachability."""
    return {
        "source": getattr(info, "source", None),
        "rssi": getattr(info, "rssi", None),
        "service_uuids": list(getattr(info, "service_uuids", [])),
        "connectable": getattr(info, "connectable", None),
    }


def _bluetooth_diagnostics(hass: HomeAssistant, address: str | None) -> dict[str, Any]:
    if not address:
        return _advertisement(None)
    result = _advertisement(
        bluetooth.async_last_service_info(hass, address, connectable=True)
    )
    result["passive_advertisement"] = _advertisement(
        bluetooth.async_last_service_info(hass, address, connectable=False)
    )
    result["device_in_connectable_history"] = (
        bluetooth.async_ble_device_from_address(hass, address, connectable=True)
        is not None
    )
    # These are HA public APIs; keep basic diagnostics working if an older
    # installation lacks the optional reachability explanation.
    explain = getattr(bluetooth, "async_address_reachability_diagnostics", None)
    intent = getattr(
        getattr(bluetooth, "BluetoothReachabilityIntent", None), "CONNECTION", None
    )
    if explain is not None and intent is not None:
        try:
            result["connection_reachability"] = explain(hass, address, intent)
        except Exception as err:
            result["reachability_diagnostics_error"] = type(err).__name__
    return result


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SteinelConfigEntry
) -> dict[str, Any]:
    """Return credential-free diagnostics for a config entry."""
    bluetooth_info = _bluetooth_diagnostics(hass, entry.data.get("address"))
    coordinator = getattr(entry, "runtime_data", None)
    if coordinator is None:
        return {
            "entry": async_redact_data(dict(entry.data), _REDACT),
            "options": dict(entry.options),
            "runtime": {"available": False, "setup_in_progress": True},
            "bluetooth": bluetooth_info,
        }
    return {
        "entry": async_redact_data(dict(entry.data), _REDACT),
        "options": dict(entry.options),
        "runtime": {
            "available": coordinator.available,
            "setup_in_progress": getattr(getattr(entry, "state", None), "value", None)
            == "setup_in_progress",
            "setup_pending": coordinator._setup_pending,
            "connection": dict(coordinator.connection_diagnostics),
            "light_state_reads": dict(coordinator.light_state_reads),
            "lc_actions": dict(coordinator.lc_actions),
            "sensor_reads": dict(coordinator.sensor_reads),
            "sensor_property_reads": dict(coordinator.sensor_property_reads),
            "sensor_model_discovery": dict(coordinator.sensor_model_discovery),
            "sensor_polling_properties": coordinator.polled_sensor_properties,
            "reachable": coordinator.reachable,
            "advertisement_available": coordinator.advertisement_available,
            "last_advertisement": coordinator.last_advertisement,
            "gatt_connected": bool(
                coordinator.transport
                and coordinator.transport.client
                and coordinator.transport.client.is_connected
            ),
            "last_connected": coordinator.last_connected,
            "last_error": coordinator.last_error,
            "reconnect_count": coordinator.reconnect_count,
            "mesh_receive_counts": (
                dict(coordinator.node.rx_stats) if coordinator.node else {}
            ),
            "mesh_iv_state": (
                {
                    "iv_index": coordinator.node.iv_index,
                    "transmit_iv_index": coordinator.node.transmit_iv_index,
                    "iv_update": coordinator.node.iv_update,
                    "iv_state_verified": coordinator.node.iv_state_verified,
                    "authenticated_beacon": (
                        {
                            "iv_index": coordinator.node.beacon.iv_index,
                            "iv_update": coordinator.node.beacon.iv_update,
                            "key_refresh": coordinator.node.beacon.key_refresh,
                        }
                        if coordinator.node.beacon
                        else None
                    ),
                }
                if coordinator.node
                else None
            ),
            "sensor_values": {
                f"{address:04x}_{name}": value.value
                for (address, name), value in coordinator.sensor_values.items()
            },
            "sensor_raw_values": {
                f"{address:04x}_{name}": value.raw.hex()
                for (address, name), value in coordinator.sensor_values.items()
            },
            "model_publications": dict(coordinator.model_publications),
            "lc_properties": {
                f"{address:04x}_{property_id:04x}": value.hex()
                for (address, property_id), value in coordinator.lc_properties.items()
            },
            "lc_modes": {
                f"{address:04x}_{'occupancy' if occupancy else 'automatic'}": value
                for (address, occupancy), value in coordinator.lc_modes.items()
            },
            "elements": coordinator._serialize_elements(coordinator.elements),
        },
        "bluetooth": bluetooth_info,
    }

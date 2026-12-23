"""Lifecycle and state management for a Steinel Mesh node."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from bleak.exc import BleakError
from bleak_retry_connector import BleakOutOfConnectionSlotsError
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryError,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.device_registry import DeviceInfo

from .advertisement import parse_steinel_advertisement
from .const import (
    CONF_ADDRESS,
    CONF_ADVERTISEMENT_TIMEOUT,
    CONF_APP_KEY,
    CONF_APP_KEY_INDEX,
    CONF_BOOTLOADER,
    CONF_BRIGHTNESS_DELAY,
    CONF_COMMAND_TIMEOUT,
    CONF_CONNECT_ATTEMPTS,
    CONF_DEVICE_KEY,
    CONF_DIRECT_LIGHT_PUBLICATION,
    CONF_DISCONNECT_WHEN_IDLE,
    CONF_ELEMENT_COUNT,
    CONF_ELEMENTS,
    CONF_EXISTING_MESH,
    CONF_FIRMWARE,
    CONF_HARDWARE,
    CONF_HASH_ID,
    CONF_IDLE_DISCONNECT_DELAY,
    CONF_IMPORTED_ELEMENTS,
    CONF_IV_INDEX,
    CONF_IV_UPDATE,
    CONF_LIGHT_POLL_INTERVAL,
    CONF_LIGHT_STATES,
    CONF_MANAGED_LIGHT_PUBLICATION,
    CONF_MODEL_SCHEMA_VERSION,
    CONF_NET_KEY,
    CONF_NODE_STATE,
    CONF_POLL_LIGHT_LC,
    CONF_POLL_OBSERVED_SENSORS,
    CONF_PRODUCT_ID,
    CONF_PROVISION_ATTEMPTS,
    CONF_PUBLICATION_APP_KEY_INDEX,
    CONF_REMOTE_NODE,
    CONF_RESTORE_BRIGHTNESS,
    CONF_SENSOR_INTERVAL,
    CONF_SENSOR_PROPERTIES,
    CONF_SENSOR_SCHEMA_VERSION,
    CONF_SEQUENCE,
    CONF_SIG_SENSOR_PROPERTIES,
    CONF_SOURCE_ADDRESS,
    CONF_STATIC_OOB,
    CONF_UNICAST_ADDRESS,
    DEFAULT_ADVERTISEMENT_TIMEOUT,
    DEFAULT_BRIGHTNESS_DELAY,
    DEFAULT_COMMAND_TIMEOUT,
    DEFAULT_CONNECT_ATTEMPTS,
    DEFAULT_DISCONNECT_WHEN_IDLE,
    DEFAULT_IDLE_DISCONNECT_DELAY,
    DEFAULT_LIGHT_POLL_INTERVAL,
    DEFAULT_PROVISION_ATTEMPTS,
    DEFAULT_RESTORE_BRIGHTNESS,
    DEFAULT_SENSOR_INTERVAL,
    DEFAULT_UNICAST_ADDRESS,
    DOMAIN,
    L830_PRODUCT_ID,
    MESH_PROVISIONING_DATA_IN,
    MESH_PROVISIONING_DATA_OUT,
    MESH_PROVISIONING_SERVICE,
    MESH_PROXY_DATA_IN,
    MESH_PROXY_DATA_OUT,
    MESH_PROXY_SERVICE,
    MODEL_GENERIC_ONOFF_SERVER,
    MODEL_GENERIC_POWER_ONOFF_SERVER,
    MODEL_LIGHT_CTL_SERVER,
    MODEL_LIGHT_HSL_SERVER,
    MODEL_LIGHT_LC_SERVER,
    MODEL_LIGHT_LIGHTNESS_SERVER,
    MODEL_SCHEMA_VERSION,
    MODEL_SENSOR_SERVER,
    MODEL_STEINEL_SENSOR_EXTENSION,
    NODE_COMPLETE,
    NODE_PENDING,
    OP_CONFIG_COMPOSITION_DATA_GET,
    OP_CONFIG_COMPOSITION_DATA_STATUS,
    OP_CONFIG_MODEL_PUBLICATION_GET,
    OP_CONFIG_MODEL_PUBLICATION_SET,
    OP_CONFIG_MODEL_PUBLICATION_STATUS,
    OP_GENERIC_ONOFF_GET,
    OP_GENERIC_ONOFF_SET,
    OP_GENERIC_ONOFF_SET_UNACK,
    OP_GENERIC_ONOFF_STATUS,
    OP_GENERIC_ONPOWERUP_GET,
    OP_GENERIC_ONPOWERUP_SET,
    OP_GENERIC_ONPOWERUP_STATUS,
    OP_LIGHT_CTL_GET,
    OP_LIGHT_CTL_SET,
    OP_LIGHT_CTL_STATUS,
    OP_LIGHT_HSL_GET,
    OP_LIGHT_HSL_SET,
    OP_LIGHT_HSL_STATUS,
    OP_LIGHT_LC_MODE_GET,
    OP_LIGHT_LC_MODE_SET,
    OP_LIGHT_LC_MODE_STATUS,
    OP_LIGHT_LC_OCCUPANCY_GET,
    OP_LIGHT_LC_OCCUPANCY_SET,
    OP_LIGHT_LC_OCCUPANCY_STATUS,
    OP_LIGHT_LC_ONOFF_GET,
    OP_LIGHT_LC_ONOFF_SET,
    OP_LIGHT_LC_ONOFF_STATUS,
    OP_LIGHT_LC_PROPERTY_GET,
    OP_LIGHT_LC_PROPERTY_SET,
    OP_LIGHT_LC_PROPERTY_STATUS,
    OP_LIGHT_LIGHTNESS_GET,
    OP_LIGHT_LIGHTNESS_SET,
    OP_LIGHT_LIGHTNESS_SET_UNACK,
    OP_LIGHT_LIGHTNESS_STATUS,
    OP_SENSOR_GET,
    OP_SENSOR_STATUS,
    OP_STEINEL_SENSOR_DATA_STATUS,
    OPERATING_PROFILES,
    SENSOR_SCHEMA_VERSION,
    SPOT_DUO_SC_PRODUCT_ID,
    STEINEL_COMPANY_ID,
)
from .direct import DirectResetClient
from .gatt import MeshGattTransport
from .mesh import ElementComposition, MeshNode, parse_composition_data
from .mesh_group import validate_remote_address
from .provisioning import Provisioner, ProvisioningError
from .sensor_protocol import (
    SENSOR_PROPERTIES,
    decode_sensor_status,
    decode_sensor_value,
)
from .sequence_store import SequenceStore
from .state_store import restore_light_states, serialize_light_states

_LOGGER = logging.getLogger(__name__)


class SteinelConnectionError(HomeAssistantError):
    """Raised when no suitable Mesh GATT role is reachable."""


class SteinelCoordinator:
    """Coordinate one BLE address and its provisioned Mesh node."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.address: str = entry.data[CONF_ADDRESS]
        self.transport: MeshGattTransport | None = None
        self.node: MeshNode | None = None
        self.elements: list[ElementComposition] = []
        self.available = False
        restored = restore_light_states(entry.data.get(CONF_LIGHT_STATES))
        self.is_on, self.brightness, self.color_temperature, self.hs_color = restored
        self.sensor_values: dict[tuple[int, str], Any] = {}
        self.lc_properties: dict[tuple[int, int], bytes] = {}
        self.lc_modes: dict[tuple[int, bool], bool] = {}
        self.lc_actions: dict[str, dict[str, Any]] = {}
        self.sensor_reads: dict[str, dict[str, Any]] = {}
        self.sensor_property_reads: dict[str, dict[str, dict[str, Any]]] = {}
        self.sensor_model_discovery: dict[str, Any] = {}
        self.sensor_settings: dict[tuple[int, int], bytes] = {}
        self.l810_profile: int | None = None
        self.operating_profiles: dict[int, int] = {}
        self.on_power_up: dict[int, int] = {}
        self._lc_lock = asyncio.Lock()
        self._light_request_lock = asyncio.Lock()
        self.light_state_reads: dict[str, dict[str, Any]] = {}
        self._listeners: list[Callable[[], None]] = []
        self._sensor_request_lock = asyncio.Lock()
        self._publication_lock = asyncio.Lock()
        self.model_publications: dict[str, dict[str, Any]] = {}
        self._motion_task: asyncio.Task[None] | None = None
        self._l810_forwarded_motion: bytes | None = None
        self._sequence_store: SequenceStore | None = None
        if str(entry.data.get(CONF_PRODUCT_ID)) == "7801":
            self._sequence_store = SequenceStore(
                hass, entry.entry_id, entry.data.get(CONF_SEQUENCE, 0)
            )
        self._connect_lock = asyncio.Lock()
        self._disconnect_event = asyncio.Event()
        self._reconnect_task: asyncio.Task[None] | None = None
        self._idle_task: asyncio.Task[None] | None = None
        self._sensor_task: asyncio.Task[None] | None = None
        self._light_poll_task: asyncio.Task[None] | None = None
        self._state_task: asyncio.Task[None] | None = None
        self._advertisement_task: asyncio.Task[None] | None = None
        self._cancel_advertisement: Callable[[], None] | None = None
        self.last_advertisement: datetime | None = None
        self.advertisement_available = False
        self._light_commands = 0
        self.group_is_on: dict[int, bool] = {}
        self.group_brightness: dict[int, int] = {}
        self._suppress_disconnect = False
        self._connection_failed = False
        self._shutting_down = False
        self._setup_pending = False
        self.reconnect_count = 0
        self.last_connected: datetime | None = None
        self.last_error: str | None = None
        self.connection_diagnostics: dict[str, Any] = {
            "phase": "idle",
            "attempt": 0,
            "attempt_limit": 0,
            "last_failure": None,
        }
        self.loaded_options = dict(entry.options)
        domain_data = hass.data.setdefault(DOMAIN, {})
        self._proxy_lock: asyncio.Lock = domain_data.setdefault(
            "proxy_connection_lock", asyncio.Lock()
        )

    @property
    def device_info(self) -> DeviceInfo:
        """Return Home Assistant device registry information."""
        product_id = self.entry.data.get(CONF_PRODUCT_ID)
        model = (
            f"Connect product {product_id}"
            if product_id is not None
            else "Connect Bluetooth Mesh"
        )
        return DeviceInfo(
            identifiers={(DOMAIN, self.address)},
            manufacturer="Steinel",
            model=model,
            name=self.entry.title,
            sw_version=self.entry.data.get(CONF_FIRMWARE),
            hw_version=(
                str(self.entry.data[CONF_HARDWARE])
                if CONF_HARDWARE in self.entry.data
                else None
            ),
            serial_number=(
                str(self.entry.data[CONF_HASH_ID])
                if CONF_HASH_ID in self.entry.data
                else None
            ),
        )

    @property
    def primary_address(self) -> int:
        """Return the primary element address of the connected node."""
        return int(self.entry.data.get(CONF_UNICAST_ADDRESS, DEFAULT_UNICAST_ADDRESS))

    @property
    def remote_primary(self) -> int | None:
        """Return the configured remote node reached through the Mesh.

        The remote node is another lamp of the same Mesh that Home Assistant
        does not connect to directly. It is assumed to have the same element
        layout as the connected node, which holds for two lamps of one model.
        """
        value = getattr(self, "loaded_options", {}).get(CONF_REMOTE_NODE)
        if not value:
            return None
        try:
            config_entries = getattr(
                getattr(self, "hass", None), "config_entries", None
            )
            others = (
                [
                    entry
                    for entry in config_entries.async_entries(DOMAIN)
                    if entry.entry_id != self.entry.entry_id
                ]
                if config_entries is not None
                else []
            )
            remote = validate_remote_address(
                value,
                self.entry.data,
                element_count=len(self.elements),
                other_entries=others,
            )
        except ValueError:
            return None
        if remote is None or not self.elements:
            return None
        return remote

    @property
    def remote_elements(self) -> list[ElementComposition]:
        """Return the remote node's elements, mirrored from this node."""
        remote = self.remote_primary
        if remote is None:
            return []
        offset = remote - self.primary_address
        return [
            ElementComposition(
                element.address + offset,
                set(element.sig_models),
                set(element.vendor_models),
            )
            for element in self.elements
        ]

    @property
    def all_elements(self) -> list[ElementComposition]:
        """Return the connected node's and the remote node's elements."""
        return [*self.elements, *self.remote_elements]

    @property
    def node_primaries(self) -> list[int]:
        """Return the primary address of every node handled by this entry."""
        remote = self.remote_primary
        return [self.primary_address] + ([remote] if remote is not None else [])

    def node_primary(self, address: int) -> int:
        """Return the primary address of the node that owns an element."""
        remote = self.remote_primary
        if remote is not None and remote <= address < remote + len(self.elements):
            return remote
        return self.primary_address

    def is_remote(self, address: int) -> bool:
        """Return whether an element belongs to the remote node."""
        return self.node_primary(address) != self.primary_address

    def device_info_for(self, address: int) -> DeviceInfo:
        """Return the device that an element's entities belong to."""
        if not self.is_remote(address):
            return self.device_info
        remote = self.node_primary(address)
        product_id = self.entry.data.get(CONF_PRODUCT_ID)
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.address}_mesh_{remote:04x}")},
            manufacturer="Steinel",
            model=(
                f"Connect product {product_id} (via Mesh)"
                if product_id is not None
                else "Connect Bluetooth Mesh (via Mesh)"
            ),
            name=f"{self.entry.title} Mesh 0x{remote:04X}",
        )

    @property
    def sensor_properties(self) -> dict[str, list[str]]:
        """Return the sensor properties of every handled element.

        The L 830 SC exposes its daylight sensor on the fourth element as a
        plain SIG Sensor Server without the STEINEL extension, which the
        vendor probe does not find; it is added from the known layout.
        """
        own: dict[str, list[str]] = {
            key: list(value)
            for key, value in self.entry.data.get(CONF_SENSOR_PROPERTIES, {}).items()
        }
        if str(self.entry.data.get(CONF_PRODUCT_ID)) == L830_PRODUCT_ID:
            lux = self.primary_address + 3
            if any(
                element.address == lux and MODEL_SENSOR_SERVER in element.sig_models
                for element in self.elements
            ):
                names = own.setdefault(str(lux), [])
                if "illuminance" not in names:
                    names.append("illuminance")
        remote = self.remote_primary
        if remote is None:
            return own
        offset = remote - self.primary_address
        result = dict(own)
        for key, names in own.items():
            result[str(int(key) + offset)] = list(names)
        return result

    @property
    def reachable(self) -> bool:
        """Return reachability from an active proxy or recent advertising."""
        connected = bool(
            self.transport
            and self.transport.client
            and self.transport.client.is_connected
        )
        return connected or self.advertisement_available

    def supports_sensor_lighting(self, address: int) -> bool:
        """Find an LC controller with occupancy sensing anywhere on its node."""
        elements = self.all_elements
        if not any(
            element.address == address and MODEL_LIGHT_LC_SERVER in element.sig_models
            for element in elements
        ):
            return False
        detected = self.sensor_properties
        node = self.node_primary(address)
        return any(
            {"motion", "presence"}.intersection(detected.get(str(element.address), []))
            for element in elements
            if self.node_primary(element.address) == node
        )

    async def async_setup(self) -> None:
        """Provision when needed, then connect and configure the node."""
        imported = self.entry.data.get(CONF_EXISTING_MESH, False)
        if imported and not all(
            self.entry.data.get(key)
            for key in (
                CONF_NET_KEY,
                CONF_APP_KEY,
                CONF_DEVICE_KEY,
                CONF_IMPORTED_ELEMENTS,
            )
        ):
            raise ConfigEntryError(
                "Imported Mesh credentials or composition are missing"
            )
        self._start_advertisement_monitor()
        if CONF_NET_KEY not in self.entry.data:
            self._update_entry(
                {
                    CONF_NET_KEY: os.urandom(16).hex(),
                    CONF_APP_KEY: os.urandom(16).hex(),
                    CONF_IV_INDEX: 0,
                    CONF_SEQUENCE: 0,
                    CONF_UNICAST_ADDRESS: DEFAULT_UNICAST_ADDRESS,
                }
            )
        hass_state = getattr(getattr(self, "hass", None), "state", CoreState.running)
        if hass_state != CoreState.running and self._cached_elements() is not None:
            # During Home Assistant startup a slow or weak BLE link would hold
            # up the whole bootstrap ("Waiting on integrations") for minutes.
            # A node with a known composition can load its entities offline
            # and finish the connection in the background instead.
            _LOGGER.info(
                "Deferring the connection to %s until Home Assistant has started",
                self.address,
            )
            self._defer_setup()
            return
        try:
            if not imported and (
                CONF_DEVICE_KEY in self.entry.data
                and self.entry.data.get(CONF_NODE_STATE) == NODE_PENDING
                and self._advertises(MESH_PROVISIONING_SERVICE)
            ):
                self._remove_entry_keys(CONF_DEVICE_KEY, CONF_ELEMENT_COUNT)
            if not imported and CONF_DEVICE_KEY not in self.entry.data:
                await self._async_provision()
            await self._async_connect_proxy()
            await self._async_complete_setup()
            self._start_reconnect_monitor()
        except (
            BleakError,
            TimeoutError,
            ConnectionError,
            ProvisioningError,
            SteinelConnectionError,
        ) as err:
            self.last_error = str(err)
            cached = self._cached_elements()
            if cached is None:
                await self.async_shutdown()
                raise ConfigEntryNotReady(str(err)) from err
            # A provisioned node with a known composition does not need a live
            # connection to create its entities. Load them as unavailable and
            # reload the entry once a proxy reaches the node, instead of
            # failing the whole entry on a weak first connection attempt.
            _LOGGER.warning(
                "Initial connection to %s failed (%s); entities stay unavailable "
                "and the connection is retried in the background",
                self.address,
                err,
            )
            if self.transport:
                await self.transport.disconnect()
            self._defer_setup()

    def _defer_setup(self) -> None:
        """Load entities from the stored composition and connect later."""
        cached = self._cached_elements()
        assert cached is not None
        self.transport = self.node = None
        self.elements = cached
        self.available = False
        self._setup_pending = True
        self._start_reconnect_monitor()
        self._disconnect_event.set()

    def _cached_elements(self) -> list[ElementComposition] | None:
        """Return a stored composition that lets entities load offline."""
        if CONF_DEVICE_KEY not in self.entry.data:
            return None
        if self.entry.data.get(CONF_EXISTING_MESH):
            if not self.entry.data.get(CONF_IMPORTED_ELEMENTS):
                return None
            return self._deserialize_elements(self.entry.data[CONF_IMPORTED_ELEMENTS])
        if self.entry.data.get(CONF_NODE_STATE) != NODE_COMPLETE or (
            not self.entry.data.get(CONF_ELEMENTS)
            or self.entry.data.get(CONF_MODEL_SCHEMA_VERSION, 0) < MODEL_SCHEMA_VERSION
        ):
            return None
        return self._deserialize_elements(self.entry.data[CONF_ELEMENTS])

    async def _async_complete_setup(self) -> None:
        """Configure the connected node and start the periodic tasks."""
        imported = self.entry.data.get(CONF_EXISTING_MESH, False)
        if imported or (
            not self.entry.data.get(CONF_ELEMENTS)
            or self.entry.data.get(CONF_MODEL_SCHEMA_VERSION, 0) < MODEL_SCHEMA_VERSION
        ):
            await self._async_configure()
        else:
            self.elements = self._deserialize_elements(self.entry.data[CONF_ELEMENTS])
        if self.entry.data.get(CONF_SENSOR_SCHEMA_VERSION, 0) < SENSOR_SCHEMA_VERSION:
            await self._async_detect_sensor_properties()
        await self._async_setup_l810_sensors()
        await self._async_setup_spot_duo_sensors()
        await self._async_setup_imported_light_publication()
        await self._async_refresh_light_states()
        self.available = True
        self.last_connected = datetime.now(UTC)
        self._start_sensor_polling()
        self._start_light_polling()
        self._arm_idle_disconnect()

    async def async_shutdown(self) -> None:
        """Disconnect and release the proxy slot."""
        self.available = False
        self._shutting_down = True
        if self._reconnect_task:
            self._reconnect_task.cancel()
            await asyncio.gather(self._reconnect_task, return_exceptions=True)
            self._reconnect_task = None
        if self._idle_task:
            self._idle_task.cancel()
            await asyncio.gather(self._idle_task, return_exceptions=True)
            self._idle_task = None
        for task_name in (
            "_sensor_task",
            "_light_poll_task",
            "_motion_task",
            "_state_task",
            "_advertisement_task",
        ):
            task = getattr(self, task_name)
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                setattr(self, task_name, None)
        if self._cancel_advertisement:
            self._cancel_advertisement()
            self._cancel_advertisement = None
        self._persist_light_states()
        if self.transport:
            await self.transport.disconnect()
        self.transport = None
        self.node = None
        self._notify()

    def _start_advertisement_monitor(self) -> None:
        """Listen for passive advertisements from this address."""
        if self._cancel_advertisement is not None:
            return
        self._cancel_advertisement = bluetooth.async_register_callback(
            self.hass,
            self._advertisement_received,
            {"address": self.address},
            bluetooth.BluetoothScanningMode.ACTIVE,
        )
        info = bluetooth.async_last_service_info(
            self.hass, self.address, connectable=False
        )
        if info:
            self._advertisement_received(info, None)

    @callback
    def _advertisement_received(self, info, _change) -> None:
        """Record passive reachability and advertised device metadata."""
        self.last_advertisement = datetime.now(UTC)
        self.advertisement_available = True
        data = parse_steinel_advertisement(
            info.manufacturer_data.get(STEINEL_COMPANY_ID, b""), info.name
        )
        allowed = {
            "product_id": CONF_PRODUCT_ID,
            "firmware": CONF_FIRMWARE,
            "bootloader": CONF_BOOTLOADER,
            "hardware": CONF_HARDWARE,
            "hash_id": CONF_HASH_ID,
        }
        updates = {
            target: data[source]
            for source, target in allowed.items()
            if source in data and self.entry.data.get(target) != data[source]
        }
        if updates:
            self._update_entry(updates)
        if self._advertisement_task:
            self._advertisement_task.cancel()
        self._advertisement_task = self.entry.async_create_background_task(
            self.hass,
            self._async_expire_advertisement(),
            f"steinel_ble advertisement timeout {self.address}",
        )
        self._notify()

    async def _async_expire_advertisement(self) -> None:
        await asyncio.sleep(
            float(
                self._option(CONF_ADVERTISEMENT_TIMEOUT, DEFAULT_ADVERTISEMENT_TIMEOUT)
            )
        )
        self.advertisement_available = False
        self._notify()

    def _option(self, key: str, default: Any) -> Any:
        """Return one typed config-entry option with a stable default."""
        return self.entry.options.get(key, default)

    @callback
    def _transport_disconnected(self) -> None:
        """Mark the node unavailable and wake the reconnect monitor."""
        if self._shutting_down or self._suppress_disconnect:
            return
        self._connection_failed = True
        self.available = False
        self._disconnect_event.set()
        self._notify()

    def _start_reconnect_monitor(self) -> None:
        if self._reconnect_task is None or self._reconnect_task.done():
            self._shutting_down = False
            self._reconnect_task = self.entry.async_create_background_task(
                self.hass,
                self._async_reconnect_monitor(),
                f"steinel_ble reconnect {self.address}",
            )

    async def _async_reconnect_monitor(self) -> None:
        """Reconnect in the background after an unexpected BLE disconnect."""
        while not self._shutting_down:
            await self._disconnect_event.wait()
            self._disconnect_event.clear()
            delay = 2
            while not self._shutting_down and not self.available:
                await asyncio.sleep(delay)
                try:
                    async with self._connect_lock:
                        if self.available:
                            break
                        if self.transport:
                            await self.transport.disconnect()
                        await self._async_connect_proxy()
                    if self._setup_pending:
                        # Reloading before startup has finished would defer
                        # the connection again, so wait for Home Assistant.
                        while (
                            not self._shutting_down
                            and getattr(self.hass, "state", CoreState.running)
                            != CoreState.running
                        ):
                            await asyncio.sleep(2)
                        # Entities read their initial state while being added,
                        # and sensor entities depend on detected properties:
                        # a regular setup now that the node is reachable
                        # covers both.
                        _LOGGER.info(
                            "%s is reachable again; reloading to finish setup",
                            self.address,
                        )
                        self.hass.config_entries.async_schedule_reload(
                            self.entry.entry_id
                        )
                        return
                    await self._async_setup_l270_publications()
                    await self._async_setup_imported_light_publication()
                    self.available = True
                    self.last_connected = datetime.now(UTC)
                    self.last_error = None
                    self.reconnect_count += 1
                    self._notify()
                except Exception as err:  # keep retrying while the entry is loaded
                    self.last_error = str(err)
                    delay = min(delay * 2, 60)

    def _cancel_idle_disconnect(self) -> None:
        if self._idle_task:
            self._idle_task.cancel()
            self._idle_task = None

    def _arm_idle_disconnect(self) -> None:
        """Release the BLE slot after inactivity when explicitly enabled."""
        self._cancel_idle_disconnect()
        if not self._option(CONF_DISCONNECT_WHEN_IDLE, DEFAULT_DISCONNECT_WHEN_IDLE):
            return
        self._idle_task = self.entry.async_create_background_task(
            self.hass,
            self._async_idle_disconnect(),
            f"steinel_ble idle disconnect {self.address}",
        )

    async def _async_idle_disconnect(self) -> None:
        await asyncio.sleep(
            float(
                self._option(CONF_IDLE_DISCONNECT_DELAY, DEFAULT_IDLE_DISCONNECT_DELAY)
            )
        )
        async with self._connect_lock:
            if not self.transport:
                return
            self._suppress_disconnect = True
            try:
                await self.transport.disconnect()
            finally:
                self._suppress_disconnect = False
            self.transport = None
            self.node = None

    async def _async_ble_device(self):
        device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if device is None:
            raise SteinelConnectionError(
                f"{self.address} is not reachable through a connectable "
                "Bluetooth adapter"
            )
        return device

    def _advertises(self, service_uuid: str) -> bool:
        """Return whether the latest connectable advertisement has a service."""
        info = bluetooth.async_last_service_info(
            self.hass, self.address, connectable=True
        )
        return bool(
            info
            and service_uuid
            in {uuid.lower() for uuid in getattr(info, "service_uuids", [])}
        )

    async def _async_provision(self) -> None:
        device = await self._async_ble_device()
        transport = MeshGattTransport(
            device,
            self.entry.title,
            MESH_PROVISIONING_DATA_IN,
            MESH_PROVISIONING_DATA_OUT,
            lambda _type, _payload: asyncio.sleep(0),
        )
        provisioner = Provisioner(transport)
        transport.handler = provisioner.handle_pdu
        await transport.connect(subscribe=False)
        try:
            if not transport.has_service(MESH_PROVISIONING_SERVICE):
                stale_proxy_role = transport.has_service(MESH_PROXY_SERVICE)
                cache_cleared = await transport.clear_cache()
                _LOGGER.debug(
                    "Provisioning service missing for %s; stale proxy role=%s, "
                    "backend cache cleared=%s",
                    self.address,
                    stale_proxy_role,
                    cache_cleared,
                )
                await transport.disconnect()
                await transport.connect(subscribe=False)
                if not transport.has_service(MESH_PROVISIONING_SERVICE):
                    if transport.has_service(MESH_PROXY_SERVICE):
                        await transport.disconnect()
                        await self._async_reset_foreign_mesh()
                        transport.device = await self._async_ble_device()
                        await transport.connect(subscribe=False)
                        if not transport.has_service(MESH_PROVISIONING_SERVICE):
                            raise ConfigEntryError(
                                "Device remained provisioned after Global Reset"
                            )
                    else:
                        raise SteinelConnectionError(
                            "Mesh Provisioning GATT service is unavailable"
                        )
            await transport.subscribe()

            async def persist_pending(device_key: bytes, elements: int) -> None:
                self._update_entry(
                    {
                        CONF_DEVICE_KEY: device_key.hex(),
                        CONF_ELEMENT_COUNT: elements,
                        CONF_NODE_STATE: NODE_PENDING,
                    }
                )

            static_hex = self.entry.data.get(CONF_STATIC_OOB, "")
            result = await provisioner.provision(
                bytes.fromhex(self.entry.data[CONF_NET_KEY]),
                0,
                self.entry.data[CONF_IV_INDEX],
                self.entry.data[CONF_UNICAST_ADDRESS],
                bytes.fromhex(static_hex) if static_hex else None,
                persist_pending,
                invite_attempts=int(
                    self._option(CONF_PROVISION_ATTEMPTS, DEFAULT_PROVISION_ATTEMPTS)
                ),
            )
            self._update_entry(
                {
                    CONF_DEVICE_KEY: result.device_key.hex(),
                    CONF_ELEMENT_COUNT: result.element_count,
                    CONF_NODE_STATE: NODE_COMPLETE,
                }
            )
            ir.async_delete_issue(self.hass, DOMAIN, f"reset_{self.entry.entry_id}")
        finally:
            await transport.disconnect()

    async def _async_reset_foreign_mesh(self) -> None:
        """Erase an unknown Mesh and verify the fresh PB-GATT role."""
        last_error: Exception | None = None
        for attempt in range(5):
            direct: DirectResetClient | None = None
            try:
                device = await self._async_ble_device()
                direct = DirectResetClient(device, self.entry.title)
                await direct.connect()
                await direct.reset()
            except Exception as err:
                last_error = err
                _LOGGER.debug(
                    "Global Reset attempt %s failed or rebooted without a response",
                    attempt + 1,
                    exc_info=True,
                )
            finally:
                if direct is not None:
                    await direct.disconnect()

            verify_deadline = asyncio.get_running_loop().time() + (
                40 if attempt == 4 else 12
            )
            while asyncio.get_running_loop().time() < verify_deadline:
                await asyncio.sleep(2)
                probe: MeshGattTransport | None = None
                try:
                    device = await self._async_ble_device()
                    probe = MeshGattTransport(
                        device,
                        self.entry.title,
                        MESH_PROVISIONING_DATA_IN,
                        MESH_PROVISIONING_DATA_OUT,
                        lambda _type, _payload: asyncio.sleep(0),
                    )
                    await probe.connect(subscribe=False)
                    if probe.has_service(MESH_PROVISIONING_SERVICE):
                        await asyncio.sleep(2)
                        return
                    await probe.clear_cache()
                except Exception as err:
                    last_error = err
                finally:
                    if probe is not None:
                        await probe.disconnect()
            if attempt < 4:
                await asyncio.sleep(2)
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            f"reset_{self.entry.entry_id}",
            is_fixable=True,
            severity=ir.IssueSeverity.ERROR,
            translation_key="reset_failed",
            translation_placeholders={"name": self.entry.title},
        )
        raise SteinelConnectionError(
            "Global Reset did not expose the Mesh Provisioning service: "
            f"{last_error or 'verification timed out'}"
        )

    async def _async_connect_proxy(self) -> None:
        """Queue proxy connection establishment across integration entries."""
        last_error: Exception | None = None
        attempts = int(self._option(CONF_CONNECT_ATTEMPTS, DEFAULT_CONNECT_ATTEMPTS))
        for attempt in range(attempts):
            self._set_connection_phase(
                "waiting_retry" if attempt else "waiting_proxy_lock"
            )
            self.connection_diagnostics.update(
                attempt=attempt + 1, attempt_limit=attempts
            )
            if attempt:
                await asyncio.sleep(min(5 * attempt, 15))
            try:
                self._set_connection_phase("waiting_proxy_lock")
                async with self._proxy_lock:
                    await self._async_connect_proxy_attempt()
                return
            except (
                BleakError,
                TimeoutError,
                ConnectionError,
                SteinelConnectionError,
            ) as err:
                last_error = err
                self._record_connection_failure(err)
                _LOGGER.debug(
                    "Proxy connection attempt %s failed", attempt + 1, exc_info=True
                )
                if isinstance(err, BleakOutOfConnectionSlotsError):
                    # The connector already retried backend selection. Do not
                    # multiply its retries while no usable path/slot exists;
                    # a cached entry can load and retry in the background.
                    break
        raise SteinelConnectionError(str(last_error or "Mesh Proxy was not discovered"))

    @callback
    def _set_connection_phase(self, phase: str) -> None:
        if not hasattr(self, "connection_diagnostics"):
            self.connection_diagnostics = {
                "attempt": 0,
                "attempt_limit": 0,
                "last_failure": None,
            }
        self.connection_diagnostics.update(phase=phase, updated_at=datetime.now(UTC))
        _LOGGER.debug("Mesh connection %s: phase=%s", self.address, phase)

    @callback
    def _record_connection_failure(self, err: Exception) -> None:
        if self.connection_diagnostics.get("phase") == "failed":
            return
        phase = self.connection_diagnostics["phase"]
        if "No backend with an available connection slot" in str(err):
            phase = "backend_selection"
        self.connection_diagnostics["last_failure"] = {
            "phase": phase,
            "error_type": type(err).__name__,
            "message": str(err),
            "at": datetime.now(UTC),
        }
        self.last_error = str(err)
        self._set_connection_phase("failed")

    async def _async_connect_proxy_attempt(self) -> None:
        """Perform one connection attempt in the shared proxy slot."""
        try:
            await self._async_open_proxy()
        except BaseException as err:
            if isinstance(err, Exception):
                self._record_connection_failure(err)
            else:
                self._set_connection_phase("cancelled")
            if self.transport:
                try:
                    await self.transport.disconnect()
                except Exception:
                    _LOGGER.debug("Proxy cleanup failed", exc_info=True)
            self.transport = self.node = None
            raise

    async def _async_open_proxy(self) -> None:
        """Select a device, open GATT and initialize the authenticated Mesh bearer."""
        self._set_connection_phase("selecting_device")
        device = await self._async_ble_device()
        transport = MeshGattTransport(
            device,
            self.entry.title,
            MESH_PROXY_DATA_IN,
            MESH_PROXY_DATA_OUT,
            lambda _type, _payload: asyncio.sleep(0),
            self._transport_disconnected,
        )
        self.transport, self.node = transport, None
        self._set_connection_phase("establishing_connection")
        await transport.connect(subscribe=False)
        self._set_connection_phase("checking_proxy_service")
        if (
            not transport.has_service(MESH_PROXY_SERVICE)
            and await transport.clear_cache()
        ):
            await transport.disconnect()
            self._set_connection_phase("establishing_connection")
            await transport.connect(subscribe=False)
            self._set_connection_phase("checking_proxy_service")
        if not transport.has_service(MESH_PROXY_SERVICE):
            raise SteinelConnectionError("Mesh Proxy GATT service is unavailable")
        node = MeshNode(
            transport,
            bytes.fromhex(self.entry.data[CONF_NET_KEY]),
            bytes.fromhex(self.entry.data[CONF_APP_KEY]),
            bytes.fromhex(self.entry.data[CONF_DEVICE_KEY]),
            self.entry.data[CONF_IV_INDEX],
            self.entry.data.get(CONF_SEQUENCE, 0),
            self.entry.data[CONF_UNICAST_ADDRESS],
            self._sequence_changed,
            self._access_received,
            float(self._option(CONF_COMMAND_TIMEOUT, DEFAULT_COMMAND_TIMEOUT)),
            sequence_allocator=self._sequence_store.async_next
            if getattr(self, "_sequence_store", None)
            else None,
        )
        transport.handler = node.handle_pdu
        node.src = self.entry.data.get(CONF_SOURCE_ADDRESS, 0x0001)
        node.iv_update = bool(self.entry.data.get(CONF_IV_UPDATE, False))
        node.iv_state_verified = CONF_IV_UPDATE in self.entry.data
        node.iv_sync_pending = bool(self.entry.data.get(CONF_EXISTING_MESH))
        self.transport, self.node = transport, node
        # Attach the handler before subscribing: proxies may send their
        # first authenticated beacon as soon as notifications are enabled.
        self._set_connection_phase("subscribing")
        await transport.subscribe()
        if self.entry.data.get(CONF_EXISTING_MESH):
            self._set_connection_phase("synchronizing_iv")
            if await node.synchronize_iv_index():
                self._update_entry(
                    {CONF_IV_INDEX: node.iv_index, CONF_IV_UPDATE: node.iv_update}
                )
                _LOGGER.info(
                    "Authenticated Mesh IV Index %s (IV Update=%s) for %s",
                    node.iv_index,
                    node.iv_update,
                    self.address,
                )
            elif node.rx_stats["network_iv_mismatch"]:
                raise SteinelConnectionError(
                    "Received Mesh traffic has an IVI mismatch with the IV Index, "
                    "and no valid network beacon was received. Check the exported "
                    "NetKey and current IV Index, and Bluetooth signal strength."
                )
            else:
                _LOGGER.debug(
                    "No authenticated Mesh beacon received for %s; "
                    "using configured IV Index %s",
                    self.address,
                    node.iv_index,
                )
        self._set_connection_phase("initializing_proxy_filter")
        await node.initialize_proxy_filter()
        self._connection_failed = False
        self.last_connected = datetime.now(UTC)
        self.last_error = None
        self._set_connection_phase("connected")

    async def _async_configure(self) -> None:
        assert self.node is not None
        if self.entry.data.get(CONF_EXISTING_MESH):
            self.elements = self._deserialize_elements(
                self.entry.data[CONF_IMPORTED_ELEMENTS]
            )
        else:
            self.elements = await self.node.configure(
                self.entry.data.get(CONF_ELEMENT_COUNT, 1)
            )
        self._update_entry(
            {
                CONF_ELEMENTS: self._serialize_elements(self.elements),
                CONF_MODEL_SCHEMA_VERSION: MODEL_SCHEMA_VERSION,
                CONF_NODE_STATE: NODE_COMPLETE,
            }
        )

    async def _async_light_request(self, node: MeshNode, *args, **kwargs):
        """Serialize reads and writes that can receive the same light status."""
        async with self._light_request_lock:
            return await node.request(*args, **kwargs)

    def _is_lc_only_light(self, address: int) -> bool:
        """Use LC status for a separate controller, not its Generic control point."""
        return any(
            element.address == address
            and MODEL_LIGHT_LC_SERVER in element.sig_models
            and not element.sig_models
            & {
                MODEL_LIGHT_LIGHTNESS_SERVER,
                MODEL_LIGHT_CTL_SERVER,
                MODEL_LIGHT_HSL_SERVER,
            }
            for element in self.all_elements
        )

    async def async_refresh_light_states(self, address: int) -> None:
        """Read one light on demand, reconnecting only for this explicit request."""
        try:
            await self.async_ensure_connected()
            await self._async_refresh_light_states(
                address, reason="manual", strict=True
            )
        finally:
            self._arm_idle_disconnect()

    async def _async_refresh_light_states(
        self,
        address: int | None = None,
        *,
        reason: str = "startup",
        strict: bool = False,
    ) -> None:
        """Read supported light states without changing Mesh configuration."""
        if self.node is None:
            return
        node = self.node
        errors: list[str] = []
        primaries = set(self.node_primaries)
        read_lc = reason != "poll" or self._option(CONF_POLL_LIGHT_LC, True)
        for element in self.all_elements:
            if address is not None and element.address != address:
                continue
            is_light = (
                element.address in primaries
                and MODEL_GENERIC_ONOFF_SERVER in element.sig_models
            ) or bool(
                element.sig_models
                & {
                    MODEL_LIGHT_LIGHTNESS_SERVER,
                    MODEL_LIGHT_CTL_SERVER,
                    MODEL_LIGHT_HSL_SERVER,
                    MODEL_LIGHT_LC_SERVER,
                }
            )
            if not is_light:
                continue
            queries = []
            if (
                MODEL_GENERIC_ONOFF_SERVER in element.sig_models
                and not self._is_lc_only_light(element.address)
            ):
                queries.append((OP_GENERIC_ONOFF_GET, OP_GENERIC_ONOFF_STATUS))
            if MODEL_LIGHT_LIGHTNESS_SERVER in element.sig_models:
                queries.append((OP_LIGHT_LIGHTNESS_GET, OP_LIGHT_LIGHTNESS_STATUS))
            if MODEL_LIGHT_CTL_SERVER in element.sig_models:
                queries.append((OP_LIGHT_CTL_GET, OP_LIGHT_CTL_STATUS))
            if MODEL_LIGHT_HSL_SERVER in element.sig_models:
                queries.append((OP_LIGHT_HSL_GET, OP_LIGHT_HSL_STATUS))
            if read_lc and MODEL_LIGHT_LC_SERVER in element.sig_models:
                queries.append((OP_LIGHT_LC_ONOFF_GET, OP_LIGHT_LC_ONOFF_STATUS))
            if not queries:
                continue
            key = f"{element.address:04x}"
            record = {
                **self.light_state_reads.get(key, {}),
                "last_attempt": datetime.now(UTC),
                "reason": reason,
                "errors": {},
                "completed": False,
            }
            self.light_state_reads[key] = record
            for opcode, response in queries:
                if reason == "poll" and (
                    self._light_commands
                    or self.node is not node
                    or self._shutting_down
                    or self._connection_failed
                ):
                    return
                lengths = {
                    OP_GENERIC_ONOFF_STATUS: (1, 3),
                    OP_LIGHT_LC_ONOFF_STATUS: (1, 3),
                    OP_LIGHT_LIGHTNESS_STATUS: (2, 5),
                    OP_LIGHT_CTL_STATUS: (4, 9),
                    OP_LIGHT_HSL_STATUS: (6, 7),
                }[response]

                def matches(data, lengths=lengths, response=response):
                    return len(data) in lengths and (
                        response
                        not in (OP_GENERIC_ONOFF_STATUS, OP_LIGHT_LC_ONOFF_STATUS)
                        or data[0] in (0, 1)
                    )

                try:
                    await self._async_light_request(
                        node,
                        element.address,
                        opcode,
                        b"",
                        response,
                        timeout=5,
                        response_matcher=matches,
                    )
                    record["last_success"] = datetime.now(UTC)
                    _LOGGER.debug(
                        "Light state read: element=0x%04X opcode=0x%04X reason=%s",
                        element.address,
                        opcode,
                        reason,
                    )
                except Exception as err:
                    record["errors"][f"{opcode:04x}"] = str(err) or type(err).__name__
                    errors.append(
                        f"0x{element.address:04X}/0x{opcode:04X}: "
                        f"{err or type(err).__name__}"
                    )
                    _LOGGER.debug(
                        "Light state query 0x%04X failed for element 0x%04X",
                        opcode,
                        element.address,
                        exc_info=True,
                    )
            record["completed"] = True
        if strict and errors:
            raise HomeAssistantError(
                "Light state refresh incomplete: " + "; ".join(errors)
            )

    def _start_light_polling(self) -> None:
        """Poll lights independently of sensor discovery, once per config entry."""
        interval = float(
            self._option(CONF_LIGHT_POLL_INTERVAL, DEFAULT_LIGHT_POLL_INTERVAL)
        )
        if interval > 0 and (
            self._light_poll_task is None or self._light_poll_task.done()
        ):
            self._light_poll_task = self.entry.async_create_background_task(
                self.hass,
                self._async_light_poll_loop(),
                f"steinel_ble light polling {self.address}",
            )

    async def _async_light_poll_loop(self) -> None:
        while not self._shutting_down:
            await asyncio.sleep(
                float(
                    self._option(CONF_LIGHT_POLL_INTERVAL, DEFAULT_LIGHT_POLL_INTERVAL)
                )
            )
            await self._async_poll_light_states()

    async def _async_poll_light_states(self) -> None:
        """Use an existing healthy connection; leave reconnects to its monitor."""
        if (
            self._shutting_down
            or self._setup_pending
            or self._light_commands
            or self._connection_failed
            or not self.available
            or self.node is None
            or not self.transport
            or not self.transport.client
            or not self.transport.client.is_connected
        ):
            return
        await self._async_refresh_light_states(reason="poll")

    async def _async_setup_l810_sensors(self) -> None:
        """Discover the separate L 810 SC and L 270 SC sensor elements."""
        product_id = str(self.entry.data.get(CONF_PRODUCT_ID))
        if product_id not in ("7801", "7643"):
            return
        assert self.node is not None
        primary = self.entry.data[CONF_UNICAST_ADDRESS]
        expected = (
            ((primary + 3, "illuminance"),)
            if product_id == "7643"
            else ((primary + 2, "motion"), (primary + 3, "illuminance"))
        )
        elements = {element.address: element for element in self.elements}
        models_changed = False
        for address, _name in expected:
            element = elements.get(address)
            if element is None or MODEL_SENSOR_SERVER in element.sig_models:
                continue
            try:
                bound = await self._async_bind_sensor_server(element)
            except (TimeoutError, BleakError, ConnectionError, ValueError):
                _LOGGER.debug(
                    "Sensor Server bind failed on 0x%04X", address, exc_info=True
                )
                continue
            if bound:
                models_changed = True
        if models_changed:
            self._update_entry({CONF_ELEMENTS: self._serialize_elements(self.elements)})
        properties = dict(self.entry.data.get(CONF_SENSOR_PROPERTIES, {}))
        changed = False
        for address, name in expected:
            element = elements.get(address)
            if element is None or MODEL_SENSOR_SERVER not in element.sig_models:
                continue
            names = list(properties.get(str(address), []))
            if name in names:
                continue
            try:
                raw = await self.async_get_sensor(
                    address, SENSOR_PROPERTIES[name], timeout=2
                )
            except Exception:
                _LOGGER.debug("L 810 %s discovery failed", name, exc_info=True)
                continue
            self.sensor_values[address, name] = decode_sensor_value(name, raw)
            properties[str(address)] = [*names, name]
            changed = True
        if changed:
            self._update_entry({CONF_SENSOR_PROPERTIES: properties})
        await self._async_setup_l270_publications()

    async def _async_setup_spot_duo_sensors(self) -> None:
        """Discover and read SIG sensor servers on a locally provisioned Spot DUO SC."""
        if (
            str(self.entry.data.get(CONF_PRODUCT_ID)) != SPOT_DUO_SC_PRODUCT_ID
            or self.entry.data.get(CONF_EXISTING_MESH)
            or self.node is None
        ):
            return

        node = self.node
        primary = self.primary_address
        record: dict[str, Any] = {}
        self.sensor_model_discovery = record
        try:
            source, data = await node.request(
                primary,
                OP_CONFIG_COMPOSITION_DATA_GET,
                b"\x00",
                OP_CONFIG_COMPOSITION_DATA_STATUS,
                device_key=True,
                timeout=5,
                response_matcher=lambda data: len(data) >= 11 and data[0] == 0,
            )
            if source != primary:
                raise ValueError("Composition Data came from a different node")
            reported = parse_composition_data(data, primary)
            if not reported or len(reported) != len(self.elements):
                raise ValueError("Composition Data element count does not match setup")
        except (TimeoutError, BleakError, ConnectionError, ValueError) as err:
            record["error"] = str(err) or type(err).__name__
            _LOGGER.debug("Spot DUO SC model discovery failed: %s", record["error"])
            if not isinstance(err, TimeoutError):
                return
            # Some Spot DUO SC firmware answers model binds even when the
            # composition request times out. Test only the known local elements.
            record["fallback"] = "sensor_bind"
            candidates = self.elements
        else:
            record["reported_elements"] = self._serialize_elements(reported)
            sensor_addresses = {
                element.address
                for element in reported
                if MODEL_SENSOR_SERVER in element.sig_models
            }
            candidates = [e for e in self.elements if e.address in sensor_addresses]

        for element in candidates:
            try:
                if MODEL_SENSOR_SERVER not in element.sig_models:
                    if not await self._async_bind_sensor_server(element):
                        continue
                    self._update_entry(
                        {CONF_ELEMENTS: self._serialize_elements(self.elements)}
                    )
                await self._async_read_sig_sensor_element(
                    node, element.address, reason="startup"
                )
            except (TimeoutError, BleakError, ConnectionError, ValueError) as err:
                record.setdefault("sensor_errors", {})[f"{element.address:04x}"] = (
                    str(err) or type(err).__name__
                )
                _LOGGER.debug(
                    "Spot DUO SC sensor setup failed for 0x%04X: %s",
                    element.address,
                    err,
                )

    async def _async_bind_sensor_server(self, element: ElementComposition) -> bool:
        """Bind a standard sensor model only on a node provisioned by HA."""
        if MODEL_SENSOR_SERVER in element.sig_models:
            return True
        if self.entry.data.get(CONF_EXISTING_MESH):
            return False
        if self.node is None:
            raise ConnectionError("Mesh Proxy is not connected")
        primary = self.entry.data[CONF_UNICAST_ADDRESS]
        bind = (
            element.address.to_bytes(2, "little")
            + b"\x00\x00"
            + MODEL_SENSOR_SERVER.to_bytes(2, "little")
        )
        src, status = await self.node.request(
            primary,
            0x803D,
            bind,
            0x803E,
            device_key=True,
            timeout=2,
            response_matcher=lambda data: len(data) == 7 and data[1:] == bind,
        )
        if src != primary or len(status) != 7 or status != b"\x00" + bind:
            raise ValueError(
                f"Sensor Server binding was not acknowledged: {status.hex()}"
            )
        element.sig_models.add(MODEL_SENSOR_SERVER)
        return True

    async def _async_setup_l270_publications(self) -> None:
        """Verify native sensor routing and light feedback after each connection."""
        if str(self.entry.data.get(CONF_PRODUCT_ID)) != "7643" or self.entry.data.get(
            CONF_EXISTING_MESH
        ):
            return
        if self.node is None:
            return
        async with self._publication_lock:
            primary = self.entry.data[CONF_UNICAST_ADDRESS]
            elements = {element.address: element for element in self.elements}
            controller = elements.get(primary + 1)
            if controller and MODEL_LIGHT_LC_SERVER in controller.sig_models:
                for address, period in ((primary + 2, 0x44), (primary + 3, 0x4A)):
                    element = elements.get(address)
                    if element is None:
                        continue
                    known = MODEL_SENSOR_SERVER in element.sig_models
                    try:
                        await self._async_bind_sensor_server(element)
                    except (
                        TimeoutError,
                        BleakError,
                        ConnectionError,
                        ValueError,
                    ) as err:
                        self.model_publications[f"{address:04x}_1100"] = {
                            "verified": False,
                            "error": str(err) or type(err).__name__,
                        }
                        _LOGGER.warning("L 270 sensor binding failed: %s", err)
                        continue
                    if not known:
                        self._update_entry(
                            {CONF_ELEMENTS: self._serialize_elements(self.elements)}
                        )
                    await self._async_ensure_l270_publication(
                        address, MODEL_SENSOR_SERVER, primary + 1, period
                    )
            light = elements.get(primary)
            if light and MODEL_LIGHT_LIGHTNESS_SERVER in light.sig_models:
                await self._async_ensure_l270_publication(
                    primary,
                    MODEL_LIGHT_LIGHTNESS_SERVER,
                    self.entry.data.get(CONF_SOURCE_ADDRESS, 0x0001),
                    0,
                )

    async def _async_setup_imported_light_publication(self) -> None:
        """Opt in to an empty primary Lightness publication, preserving other owners."""
        if not self.entry.data.get(CONF_EXISTING_MESH) or self.node is None:
            return
        enabled = self._option(CONF_DIRECT_LIGHT_PUBLICATION, False)
        managed = self.entry.data.get(CONF_MANAGED_LIGHT_PUBLICATION)
        if not enabled and not managed:
            return
        primary = self.primary_address
        model = MODEL_LIGHT_LIGHTNESS_SERVER
        if not any(
            e.address == primary and model in e.sig_models for e in self.elements
        ):
            return
        element, model_id = primary.to_bytes(2, "little"), model.to_bytes(2, "little")
        record: dict[str, Any] = {
            "enabled": enabled,
            "verified": False,
            "updated": False,
        }
        self.model_publications[f"{primary:04x}_{model:04x}"] = record
        node = self.node

        def matches(data):
            return len(data) == 12 and data[1:3] == element and data[-2:] == model_id

        async def write(payload, *, clearing=False):
            def acknowledged(data):
                return matches(data) and (
                    data[0] != 0
                    or data[1:] == payload
                    or (clearing and data[3:5] == b"\x00\x00")
                )

            src, status = await node.request(
                primary,
                OP_CONFIG_MODEL_PUBLICATION_SET,
                payload,
                OP_CONFIG_MODEL_PUBLICATION_STATUS,
                device_key=True,
                timeout=5,
                response_matcher=acknowledged,
            )
            if src != primary or not acknowledged(status) or status[0] != 0:
                raise ValueError("Direct publication change was not acknowledged")

        try:
            async with self._publication_lock:
                src, status = await node.request(
                    primary,
                    OP_CONFIG_MODEL_PUBLICATION_GET,
                    element + model_id,
                    OP_CONFIG_MODEL_PUBLICATION_STATUS,
                    device_key=True,
                    timeout=5,
                    response_matcher=matches,
                )
                if src != primary or not matches(status) or status[0] != 0:
                    raise ValueError("Invalid direct publication Get response")
                current = status[1:]
                managed = self.entry.data.get(CONF_MANAGED_LIGHT_PUBLICATION)
                target = int.from_bytes(status[3:5], "little")
                record.update(
                    target=target,
                    app_key_index=int.from_bytes(status[5:7], "little") & 0xFFF,
                    period=status[8],
                )
                owned = bool(managed and managed.get("expected") == current.hex())
                if not enabled:
                    if owned:
                        # The previous target was unassigned. Other publication
                        # fields are ignored by Mesh when clearing the target.
                        await write(element + bytes(7) + model_id, clearing=True)
                        record.update(
                            target=0, updated=True, action="restored_unassigned"
                        )
                    else:
                        record["action"] = "preserved_external_change"
                    self._remove_entry_keys(CONF_MANAGED_LIGHT_PUBLICATION)
                elif target:
                    record["action"] = (
                        "already_managed" if owned else "preserved_existing"
                    )
                    if managed and not owned:
                        self._remove_entry_keys(CONF_MANAGED_LIGHT_PUBLICATION)
                else:
                    index = self._option(
                        CONF_PUBLICATION_APP_KEY_INDEX,
                        self.entry.data.get(CONF_APP_KEY_INDEX),
                    )
                    if type(index) is not int or not 0 <= index <= 0xFFF:
                        raise ValueError(
                            "Specify the AppKey index selected during import"
                        )
                    known = self.entry.data.get(CONF_APP_KEY_INDEX)
                    if known is not None and index != known:
                        raise ValueError(
                            "Publication AppKey index differs from the imported AppKey"
                        )
                    source = self.entry.data.get(CONF_SOURCE_ADDRESS)
                    if type(source) is not int or not 1 <= source <= 0x7FFF:
                        raise ValueError(
                            "Imported HA sender address is missing or invalid"
                        )
                    desired = (
                        element
                        + source.to_bytes(2, "little")
                        + index.to_bytes(2, "little")
                        + b"\xff\x00\x00"
                        + model_id
                    )
                    # Save ownership before sending: a lost ACK must not prevent
                    # a later safe restoration when the option is disabled.
                    self._update_entry(
                        {
                            CONF_MANAGED_LIGHT_PUBLICATION: {
                                "original": current.hex(),
                                "expected": desired.hex(),
                            }
                        }
                    )
                    await write(desired)
                    record.update(
                        target=source,
                        app_key_index=index,
                        period=0,
                        updated=True,
                        action="configured_empty",
                    )
                record["verified"] = True
        except (TimeoutError, BleakError, ConnectionError, ValueError) as err:
            record["error"] = str(err) or type(err).__name__
            _LOGGER.warning("Direct light publication failed: %s", record["error"])

    async def _async_ensure_l270_publication(
        self, address: int, model: int, target: int, period: int
    ) -> None:
        """Read before writing, then validate the complete SIG publication status."""
        node = self.node
        if node is None:
            return
        primary = self.entry.data[CONF_UNICAST_ADDRESS]
        element = address.to_bytes(2, "little")
        model_id = model.to_bytes(2, "little")
        desired = (
            element
            + target.to_bytes(2, "little")
            + b"\x00\x00"  # HA-provisioned AppKey index 0, credential flag 0.
            + bytes((0xFF, period, 0))
            + model_id
        )
        record: dict[str, Any] = {
            "target": target,
            "period": period,
            "verified": False,
        }
        self.model_publications[f"{address:04x}_{model:04x}"] = record

        def matches(status: bytes) -> bool:
            return (
                len(status) == 12 and status[1:3] == element and status[-2:] == model_id
            )

        try:
            src, status = await node.request(
                primary,
                OP_CONFIG_MODEL_PUBLICATION_GET,
                element + model_id,
                OP_CONFIG_MODEL_PUBLICATION_STATUS,
                device_key=True,
                timeout=5,
                response_matcher=matches,
            )
            if src != primary or not matches(status) or status[0] != 0:
                raise ValueError(
                    f"Invalid Model Publication Get response: {status.hex()}"
                )
            changed = status[1:] != desired
            if changed:
                src, status = await node.request(
                    primary,
                    OP_CONFIG_MODEL_PUBLICATION_SET,
                    desired,
                    OP_CONFIG_MODEL_PUBLICATION_STATUS,
                    device_key=True,
                    timeout=5,
                    response_matcher=lambda data: (
                        matches(data) and (data[0] != 0 or data[1:] == desired)
                    ),
                )
                if src != primary or status != b"\x00" + desired:
                    raise ValueError(
                        f"Model Publication Set was not acknowledged: {status.hex()}"
                    )
            record.update(verified=True, updated=changed)
        except (TimeoutError, BleakError, ConnectionError, ValueError) as err:
            record["error"] = str(err) or type(err).__name__
            _LOGGER.warning(
                "L 270 publication setup failed on 0x%04X model 0x%04X: %s",
                address,
                model,
                record["error"],
            )

    async def _async_detect_sensor_properties(self) -> None:
        """Probe vendor sensor properties once and persist only valid replies."""
        if str(self.entry.data.get(CONF_PRODUCT_ID)) == "7801":
            await self._async_setup_l810_sensors()
            self._update_entry({CONF_SENSOR_SCHEMA_VERSION: SENSOR_SCHEMA_VERSION})
            return
        detected: dict[str, list[str]] = {}
        for element in self.elements:
            if (
                STEINEL_COMPANY_ID,
                MODEL_STEINEL_SENSOR_EXTENSION,
            ) not in element.vendor_models:
                continue
            names: list[str] = []
            for name, property_id in SENSOR_PROPERTIES.items():
                try:
                    raw = await self.async_get_sensor(
                        element.address, property_id, timeout=2
                    )
                except Exception:
                    continue
                if decode_sensor_value(name, raw).value is not None:
                    names.append(name)
            detected[str(element.address)] = names
        self._update_entry(
            {
                CONF_SENSOR_PROPERTIES: detected,
                CONF_SENSOR_SCHEMA_VERSION: SENSOR_SCHEMA_VERSION,
            }
        )

    async def async_get_lc_property(self, address: int, property_id: int) -> bytes:
        """Read a standard Light LC property."""
        parameters = await self._async_lc_request(
            address,
            OP_LIGHT_LC_PROPERTY_GET,
            property_id.to_bytes(2, "little"),
            OP_LIGHT_LC_PROPERTY_STATUS,
        )
        return self._store_lc_property(address, property_id, parameters)

    async def async_set_lc_property(
        self, address: int, property_id: int, value: bytes
    ) -> bytes:
        """Set a standard Light LC property and wait for confirmation."""
        parameters = await self._async_lc_request(
            address,
            OP_LIGHT_LC_PROPERTY_SET,
            property_id.to_bytes(2, "little") + value,
            OP_LIGHT_LC_PROPERTY_STATUS,
        )
        return self._store_lc_property(address, property_id, parameters)

    def _store_lc_property(
        self, address: int, property_id: int, parameters: bytes
    ) -> bytes:
        if (
            len(parameters) < 2
            or int.from_bytes(parameters[:2], "little") != property_id
        ):
            raise HomeAssistantError("Unexpected Light LC property response")
        value = parameters[2:]
        self.lc_properties[(address, property_id)] = value
        self._notify()
        return value

    async def _async_lc_request(
        self, address: int, opcode: int, parameters: bytes, response: int
    ) -> bytes:
        # Property Status has no transaction ID: concurrent property requests
        # to one controller must not consume each other's status replies.
        async with self._lc_lock:
            try:
                node = await self.async_ensure_connected()
                _src, data = await node.request(address, opcode, parameters, response)
                return data
            except (TimeoutError, BleakError, ConnectionError) as err:
                raise self._command_error(err, address) from err
            finally:
                self._arm_idle_disconnect()

    async def async_get_lc_mode(self, address: int, occupancy: bool) -> bool:
        data = await self._async_lc_request(
            address,
            OP_LIGHT_LC_OCCUPANCY_GET if occupancy else OP_LIGHT_LC_MODE_GET,
            b"",
            OP_LIGHT_LC_OCCUPANCY_STATUS if occupancy else OP_LIGHT_LC_MODE_STATUS,
        )
        return self._store_lc_mode(address, occupancy, data)

    async def async_set_lc_mode(
        self, address: int, occupancy: bool, state: bool
    ) -> bool:
        data = await self._async_lc_request(
            address,
            OP_LIGHT_LC_OCCUPANCY_SET if occupancy else OP_LIGHT_LC_MODE_SET,
            bytes([int(state)]),
            OP_LIGHT_LC_OCCUPANCY_STATUS if occupancy else OP_LIGHT_LC_MODE_STATUS,
        )
        return self._store_lc_mode(address, occupancy, data)

    async def async_lc_action(self, address: int, *, start_cycle: bool = False) -> None:
        """Enable native automation, optionally generating a Light On event."""
        if not any(
            e.address == address and MODEL_LIGHT_LC_SERVER in e.sig_models
            for e in self.all_elements
        ):
            raise HomeAssistantError("No bound Light LC Server at this address")
        record: dict[str, Any] = {
            "action": "start_light_cycle" if start_cycle else "resume_automation",
            "started_at": datetime.now(UTC),
            "phase": "connecting",
            "confirmed": False,
        }
        self.lc_actions[f"{address:04x}"] = record
        self._light_commands += 1
        try:
            node = await self.async_ensure_connected()
            async with self._lc_lock:

                async def mode(occupancy, *, write=False):
                    opcode, response = (
                        (
                            OP_LIGHT_LC_OCCUPANCY_SET
                            if write
                            else OP_LIGHT_LC_OCCUPANCY_GET,
                            OP_LIGHT_LC_OCCUPANCY_STATUS,
                        )
                        if occupancy
                        else (
                            OP_LIGHT_LC_MODE_SET if write else OP_LIGHT_LC_MODE_GET,
                            OP_LIGHT_LC_MODE_STATUS,
                        )
                    )
                    if write:
                        self.lc_modes.pop((address, occupancy), None)
                    src, data = await node.request(
                        address,
                        opcode,
                        b"\x01" if write else b"",
                        response,
                        response_matcher=lambda data: (
                            len(data) == 1 and data[0] in (0, 1)
                        ),
                    )
                    if src != address:
                        raise HomeAssistantError("Unexpected LC mode response source")
                    value = self._store_lc_mode(address, occupancy, data)
                    if write and not value:
                        raise HomeAssistantError("Requested LC mode was not accepted")
                    return value

                record["phase"] = "read_modes"
                record["before"] = {
                    "mode": await mode(False),
                    "occupancy": await mode(True),
                }
                record["phase"] = "enable_lc"
                await mode(False, write=True)
                record["phase"] = "enable_occupancy"
                await mode(True, write=True)
                record["after"] = {"mode": True, "occupancy": True}
                if start_cycle:
                    record["phase"] = "request_light_on"

                    def matches(data):
                        return (
                            len(data) == 1
                            and data[0] == 1
                            or len(data) == 3
                            and data[0] in (0, 1)
                            and data[1] == 1
                        )

                    src, status = await self._async_light_request(
                        node,
                        address,
                        OP_LIGHT_LC_ONOFF_SET,
                        bytes((1, node.next_tid())),
                        OP_LIGHT_LC_ONOFF_STATUS,
                        response_matcher=matches,
                    )
                    if src != address or not matches(status):
                        raise HomeAssistantError("LC Light On was not acknowledged")
                    record["light_status"] = status.hex()
                record.update(
                    phase="complete", confirmed=True, completed_at=datetime.now(UTC)
                )
        except (TimeoutError, BleakError, ConnectionError) as err:
            record["error"] = str(err) or type(err).__name__
            raise self._command_error(err, address) from err
        except HomeAssistantError as err:
            record["error"] = str(err)
            raise
        finally:
            self._light_commands -= 1
            self._arm_idle_disconnect()
            self._notify()

    @property
    def polled_sensor_properties(self) -> dict[str, list[str]]:
        """Keep optional learned SIG properties separate from declared discovery."""
        properties = {key: list(names) for key, names in self.sensor_properties.items()}
        if self._option(CONF_POLL_OBSERVED_SENSORS, False):
            for element in self.all_elements:
                names = self._learned_sig_properties(element.address)
                if names:
                    key = str(element.address)
                    properties[key] = sorted(set(properties.get(key, [])) | set(names))
        return properties

    def _learned_sig_properties(self, address: int) -> list[str]:
        if not any(
            e.address == address and MODEL_SENSOR_SERVER in e.sig_models
            for e in self.all_elements
        ):
            return []
        return [
            name
            for name in self.entry.data.get(CONF_SIG_SENSOR_PROPERTIES, {}).get(
                str(address), []
            )
            if name in SENSOR_PROPERTIES
        ]

    def _remember_sig_sensor_properties(
        self, address: int, values: dict[int, bytes]
    ) -> None:
        if self._shutting_down:
            return
        if not any(
            e.address == address and MODEL_SENSOR_SERVER in e.sig_models
            for e in self.all_elements
        ):
            return
        names = {
            name
            for name, property_id in SENSOR_PROPERTIES.items()
            if property_id in values
            and decode_sensor_value(name, values[property_id]).value is not None
        }
        if not names:
            return
        stored = dict(self.entry.data.get(CONF_SIG_SENSOR_PROPERTIES, {}))
        known = set(stored.get(str(address), []))
        if names - known:
            stored[str(address)] = sorted(known | names)
            self._update_entry({CONF_SIG_SENSOR_PROPERTIES: stored})

    async def _async_read_sig_sensor_element(
        self, node: MeshNode, address: int, *, reason: str
    ) -> None:
        """One unfiltered, serialized Get for all properties of a known element."""
        record: dict[str, Any] = {
            "attempted_at": datetime.now(UTC),
            "confirmed": False,
            "reason": reason,
        }
        self.sensor_reads[f"{address:04x}"] = record

        def matches(data):
            try:
                decode_sensor_status(data)
            except ValueError:
                return False
            return True

        try:
            async with self._sensor_request_lock:
                src, data = await node.request(
                    address,
                    OP_SENSOR_GET,
                    b"",
                    OP_SENSOR_STATUS,
                    timeout=5,
                    response_matcher=matches,
                )
            if src != address or not matches(data):
                raise ValueError("Invalid Sensor Status response")
            properties = decode_sensor_status(data)
            self._remember_sig_sensor_properties(address, properties)
            record.update(
                confirmed=True,
                raw=data.hex(),
                properties=[f"{p:04x}" for p in properties],
                received_at=datetime.now(UTC),
            )
        except (TimeoutError, BleakError, ConnectionError, ValueError) as err:
            record["error"] = str(err) or type(err).__name__
            raise

    async def async_read_sensor_values(self, primary: int) -> None:
        """Read exposed SIG properties without binding or publishing models."""
        elements = [
            e
            for e in self.all_elements
            if self.node_primary(e.address) == primary
            and MODEL_SENSOR_SERVER in e.sig_models
        ]
        if primary not in self.node_primaries or not elements:
            raise HomeAssistantError("No bound SIG Sensor Server on this node")
        errors: list[str] = []

        try:
            node = await self.async_ensure_connected()
            for element in elements:
                try:
                    await self._async_read_sig_sensor_element(
                        node, element.address, reason="manual"
                    )
                except (TimeoutError, BleakError, ConnectionError, ValueError) as err:
                    errors.append(
                        f"0x{element.address:04X}: {err or type(err).__name__}"
                    )
            if errors:
                raise HomeAssistantError(
                    "Sensor reads incomplete: " + "; ".join(errors)
                )
        finally:
            self._arm_idle_disconnect()
            self._notify()

    def _store_lc_mode(self, address: int, occupancy: bool, data: bytes) -> bool:
        if len(data) != 1 or data[0] not in (0, 1):
            raise HomeAssistantError("Invalid Light LC mode response")
        value = bool(data[0])
        self.lc_modes[(address, occupancy)] = value
        self._notify()
        return value

    async def async_ensure_connected(self) -> MeshNode:
        """Reconnect the proxy before a command if necessary."""
        self._cancel_idle_disconnect()
        if self._setup_pending:
            # Fail fast: the reconnect monitor owns connecting until the
            # deferred setup has run, so entities must not queue retries.
            raise SteinelConnectionError(
                f"{self.address} has not been reached since startup"
            )
        async with self._connect_lock:
            if (
                self.transport
                and self.transport.client
                and self.transport.client.is_connected
                and self.node
                and not self._connection_failed
            ):
                return self.node
            if self.transport:
                await self.transport.disconnect()
            await self._async_connect_proxy()
            self.available = True
            self._notify()
            assert self.node is not None
            return self.node

    def _command_error(self, err: Exception, address: int) -> HomeAssistantError:
        """Keep a missed model reply separate from a lost BLE connection."""
        self.last_error = (
            "Timed out waiting for a Bluetooth Mesh status response "
            f"from element 0x{address:04X}"
            if isinstance(err, TimeoutError)
            else str(err)
        )
        connected = bool(
            self.transport
            and self.transport.client
            and self.transport.client.is_connected
        )
        if not isinstance(err, TimeoutError) or not connected:
            self._transport_disconnected()
        _LOGGER.warning("Mesh command failed for %s: %s", self.address, self.last_error)
        return HomeAssistantError(self.last_error)

    async def async_set_light(
        self,
        address: int,
        *,
        on: bool,
        brightness: int | None = None,
        use_lc: bool = False,
    ) -> None:
        """Set Generic/LC OnOff and optional Light Lightness Actual."""
        self._light_commands += 1
        try:
            node = await self.async_ensure_connected()
            remembered_brightness = self.brightness.get(address)
            if brightness is not None:
                level = round(brightness * 65535 / 255)
                await self._async_light_request(
                    node,
                    address,
                    OP_LIGHT_LIGHTNESS_SET,
                    level.to_bytes(2, "little") + bytes((node.next_tid(),)),
                    OP_LIGHT_LIGHTNESS_STATUS,
                )
            # A non-zero Light Lightness Actual Set also turns the light on
            # through the model's state bindings. Sending an OnOff Set after
            # it makes some Steinel firmware restore its configured OnPowerUp
            # lightness, which is commonly 100 percent.
            if brightness is None or not on:
                opcode = OP_LIGHT_LC_ONOFF_SET if use_lc else OP_GENERIC_ONOFF_SET
                response = (
                    OP_LIGHT_LC_ONOFF_STATUS if use_lc else OP_GENERIC_ONOFF_STATUS
                )
                await self._async_light_request(
                    node, address, opcode, bytes((int(on), node.next_tid())), response
                )
            if (
                brightness is None
                and on
                and remembered_brightness
                and any(
                    element.address == address
                    and MODEL_LIGHT_LIGHTNESS_SERVER in element.sig_models
                    for element in self.all_elements
                )
                and self._option(CONF_RESTORE_BRIGHTNESS, DEFAULT_RESTORE_BRIGHTNESS)
            ):
                # The L 845 C first applies its configured LC/OnPowerUp level
                # after OnOff Set. Restore Home Assistant's last acknowledged
                # lightness after that internal state transition has settled.
                await asyncio.sleep(
                    float(self._option(CONF_BRIGHTNESS_DELAY, DEFAULT_BRIGHTNESS_DELAY))
                )
                level = round(remembered_brightness * 65535 / 255)
                await self._async_light_request(
                    node,
                    address,
                    OP_LIGHT_LIGHTNESS_SET,
                    level.to_bytes(2, "little") + bytes((node.next_tid(),)),
                    OP_LIGHT_LIGHTNESS_STATUS,
                )
            self.is_on[address] = on
            if brightness is not None:
                self.brightness[address] = brightness
            self.available = True
            self.last_error = None
        except (TimeoutError, BleakError, ConnectionError) as err:
            raise self._command_error(err, address) from err
        finally:
            self._light_commands -= 1
            self._schedule_state_persist()
            self._arm_idle_disconnect()
            self._notify()

    async def async_set_group(
        self,
        group: int,
        *,
        on: bool,
        brightness: int | None = None,
        repeats: int = 2,
    ) -> None:
        """Send Generic OnOff or Light Lightness to a Mesh group address.

        The connected node relays the message through the native Mesh, so
        every lamp subscribed to the group switches, including lamps that
        Home Assistant cannot reach directly. Group messages have no single
        replying element, so unacknowledged opcodes are used. The message
        is repeated with the same TID, which receivers treat as a
        retransmission rather than a second command.
        """
        if not 0xC000 <= group <= 0xFEFF:
            raise ValueError("Not a configurable Mesh group address")
        if brightness is not None and not 1 <= brightness <= 255:
            raise ValueError("Group brightness must be between 1 and 255")
        self._light_commands += 1
        try:
            node = await self.async_ensure_connected()
            tid = node.next_tid()
            if on and brightness is not None:
                level = max(1, round(brightness * 65535 / 255))
                opcode = OP_LIGHT_LIGHTNESS_SET_UNACK
                parameters = level.to_bytes(2, "little") + bytes((tid,))
            else:
                opcode = OP_GENERIC_ONOFF_SET_UNACK
                parameters = bytes((int(on), tid))
            for attempt in range(max(1, repeats)):
                if attempt:
                    await asyncio.sleep(0.2)
                await node.send_access(group, opcode, parameters)
            self.group_is_on[group] = on
            if on and brightness is not None:
                self.group_brightness[group] = brightness
            self.available = True
            self.last_error = None
        except (TimeoutError, BleakError, ConnectionError) as err:
            raise self._command_error(err, group) from err
        finally:
            self._light_commands -= 1
            self._arm_idle_disconnect()
            self._notify()

    async def async_set_ctl(
        self, address: int, brightness: int, temperature_kelvin: int
    ) -> None:
        """Set Light CTL lightness and color temperature."""
        self._light_commands += 1
        try:
            node = await self.async_ensure_connected()
            lightness = round(brightness * 65535 / 255)
            parameters = (
                lightness.to_bytes(2, "little")
                + temperature_kelvin.to_bytes(2, "little")
                + b"\x00\x00"
                + bytes((node.next_tid(),))
            )
            await self._async_light_request(
                node,
                address,
                OP_LIGHT_CTL_SET,
                parameters,
                OP_LIGHT_CTL_STATUS,
            )
            self.brightness[address] = brightness
            self.is_on[address] = lightness > 0
            self.available = True
            self.last_error = None
        except (TimeoutError, BleakError, ConnectionError) as err:
            raise self._command_error(err, address) from err
        finally:
            self._light_commands -= 1
            self._schedule_state_persist()
            self._arm_idle_disconnect()
            self._notify()

    async def async_set_hsl(
        self, address: int, brightness: int, hue: float, saturation: float
    ) -> None:
        """Set Light HSL lightness, hue, and saturation."""
        self._light_commands += 1
        try:
            node = await self.async_ensure_connected()
            lightness = round(brightness * 65535 / 255)
            hue_raw = round((hue % 360) * 65535 / 360)
            saturation_raw = round(max(0, min(100, saturation)) * 65535 / 100)
            parameters = (
                lightness.to_bytes(2, "little")
                + hue_raw.to_bytes(2, "little")
                + saturation_raw.to_bytes(2, "little")
                + bytes((node.next_tid(),))
            )
            await self._async_light_request(
                node,
                address,
                OP_LIGHT_HSL_SET,
                parameters,
                OP_LIGHT_HSL_STATUS,
            )
            self.brightness[address] = brightness
            self.is_on[address] = lightness > 0
            self.available = True
            self.last_error = None
        except (TimeoutError, BleakError, ConnectionError) as err:
            raise self._command_error(err, address) from err
        finally:
            self._light_commands -= 1
            self._schedule_state_persist()
            self._arm_idle_disconnect()
            self._notify()

    async def async_get_sensor(
        self, address: int, property_id: int, timeout: float | None = None
    ) -> bytes:
        """Read one property from a Steinel Sensor Extension server."""

        def matches(parameters: bytes) -> bool:
            try:
                return property_id in decode_sensor_status(parameters)
            except ValueError:
                return False

        try:
            node = await self.async_ensure_connected()
            product_id = str(self.entry.data.get(CONF_PRODUCT_ID))
            learned_sig = bool(
                self._option(CONF_POLL_OBSERVED_SENSORS, False)
                and property_id
                in {
                    SENSOR_PROPERTIES[name]
                    for name in self._learned_sig_properties(address)
                }
            )
            # A known element with a SIG Sensor Server but without the STEINEL
            # extension (the L 830 SC daylight sensor) only answers SIG Gets.
            plain_sig = any(
                element.address == address
                and MODEL_SENSOR_SERVER in getattr(element, "sig_models", ())
                and (STEINEL_COMPANY_ID, MODEL_STEINEL_SENSOR_EXTENSION)
                not in getattr(element, "vendor_models", ())
                for element in getattr(self, "elements", [])
                + (self.remote_elements if hasattr(self, "elements") else [])
            )
            if (
                product_id == "7801"
                or (
                    product_id == "7643"
                    and property_id == SENSOR_PROPERTIES["illuminance"]
                )
                or plain_sig
                or learned_sig
            ):
                # These split illuminance elements require unfiltered SIG queries.
                async with self._sensor_request_lock:
                    _, parameters = await node.request(
                        address,
                        OP_SENSOR_GET,
                        b""
                        if property_id == SENSOR_PROPERTIES["illuminance"]
                        or learned_sig
                        else property_id.to_bytes(2, "little"),
                        OP_SENSOR_STATUS,
                        timeout=timeout
                        or float(
                            self._option(CONF_COMMAND_TIMEOUT, DEFAULT_COMMAND_TIMEOUT)
                        ),
                        response_matcher=matches,
                    )
                values = decode_sensor_status(parameters)
                if property_id not in values:
                    raise ValueError(
                        f"Sensor Status does not contain 0x{property_id:04X}"
                    )
                return values[property_id]
            _src, _opcode, parameters = await node.request_vendor(
                address,
                0xD0,
                property_id.to_bytes(2, "little"),
                timeout=timeout
                or float(self._option(CONF_COMMAND_TIMEOUT, DEFAULT_COMMAND_TIMEOUT)),
                response_opcode=OP_STEINEL_SENSOR_DATA_STATUS,
                response_matcher=matches,
            )
            return decode_sensor_status(parameters)[property_id]
        finally:
            self._arm_idle_disconnect()

    async def _async_sensor_setting_request(
        self,
        node: MeshNode,
        address: int,
        opcode: int,
        setting_id: int,
        value: bytes = b"",
    ) -> bytes:
        """Request one authenticated STEINEL sensor setting."""
        prefix = SENSOR_PROPERTIES["motion"].to_bytes(
            2, "little"
        ) + setting_id.to_bytes(2, "little")
        src, response_opcode, parameters = await node.request_vendor(
            address,
            opcode,
            prefix + value,
            timeout=float(self._option(CONF_COMMAND_TIMEOUT, DEFAULT_COMMAND_TIMEOUT)),
            response_opcode=0xD76305,
            response_matcher=lambda parameters: parameters.startswith(prefix),
        )
        if src != address or response_opcode != 0xD76305:
            raise ValueError("Unexpected STEINEL sensor setting response")
        if len(parameters) < 5 or not parameters.startswith(prefix):
            raise ValueError("Malformed STEINEL sensor setting response")
        if parameters[4] not in (1, 3) or (opcode == 0xD5 and parameters[4] != 3):
            raise ValueError("STEINEL sensor setting access denied")
        raw = parameters[5:]
        self.sensor_settings[(address, setting_id)] = raw
        self._notify()
        return raw

    async def async_get_sensor_setting(self, address: int, setting_id: int) -> bytes:
        """Read an L 810 sensor setting."""
        try:
            node = await self.async_ensure_connected()
            async with self._sensor_request_lock:
                return await self._async_sensor_setting_request(
                    node, address, 0xD4, setting_id
                )
        except (TimeoutError, BleakError, ConnectionError) as err:
            raise self._command_error(err, address) from err
        finally:
            self._arm_idle_disconnect()

    async def async_set_sensor_setting(
        self, address: int, setting_id: int, value: bytes
    ) -> bytes:
        """Write an L 810 sensor setting."""
        try:
            node = await self.async_ensure_connected()
            async with self._sensor_request_lock:
                return await self._async_sensor_setting_request(
                    node, address, 0xD5, setting_id, value
                )
        except (TimeoutError, BleakError, ConnectionError) as err:
            raise self._command_error(err, address) from err
        finally:
            self._arm_idle_disconnect()

    async def async_set_sensor_range(
        self, address: int, range_index: int, percentage: float
    ) -> bytes:
        """Change one L 810 range while preserving the other range."""
        if range_index not in (0, 1) or not 0 <= percentage <= 100:
            raise ValueError("STEINEL range value outside the supported range")
        try:
            node = await self.async_ensure_connected()
            async with self._sensor_request_lock:
                current = bytearray(
                    await self._async_sensor_setting_request(
                        node, address, 0xD4, 0xFFF5
                    )
                )
                if len(current) != 4 or range_index not in (0, 1):
                    raise ValueError("Malformed STEINEL range setting")
                current[0 if range_index == 0 else 3] = round(percentage * 2)
                return await self._async_sensor_setting_request(
                    node, address, 0xD5, 0xFFF5, bytes(current)
                )
        except (TimeoutError, BleakError, ConnectionError) as err:
            raise self._command_error(err, address) from err
        finally:
            self._arm_idle_disconnect()

    async def async_get_l810_profile(self) -> int:
        """Read the active L 810 operating profile."""
        return await self.async_get_operating_profile(self.primary_address)

    async def async_set_l810_profile(self, profile: int) -> None:
        """Activate and remember a built-in L 810 operating profile."""
        await self.async_set_operating_profile(self.primary_address, profile)

    async def async_get_operating_profile(self, primary: int) -> int:
        """Read the active STEINEL operating profile of one node."""
        try:
            node = await self.async_ensure_connected()
            controller = primary + 1
            async with self._lc_lock:
                src, opcode, parameters = await node.request_vendor(
                    controller,
                    0xC4,
                    b"\x1f\x00",
                    response_opcode=0xC76305,
                    response_matcher=lambda parameters: parameters.startswith(
                        b"\x1f\x00"
                    ),
                )
            if src != controller or opcode != 0xC76305:
                raise ValueError("Unexpected STEINEL profile response")
            if len(parameters) != 4 or not parameters.startswith(b"\x1f\x00"):
                raise ValueError("Malformed STEINEL profile response")
            profile = int.from_bytes(parameters[2:4], "little")
            self._store_operating_profile(primary, profile)
            return profile
        except (TimeoutError, BleakError, ConnectionError) as err:
            raise self._command_error(err, primary + 1) from err
        finally:
            self._arm_idle_disconnect()

    @callback
    def _store_operating_profile(self, primary: int, profile: int) -> None:
        if not hasattr(self, "operating_profiles"):
            self.operating_profiles = {}
        self.operating_profiles[primary] = profile
        if primary == self.primary_address:
            self.l810_profile = profile
        self._notify()

    async def async_set_operating_profile(self, primary: int, profile: int) -> None:
        """Activate a built-in STEINEL operating profile on one node."""
        if profile not in OPERATING_PROFILES:
            raise ValueError("Unsupported STEINEL operating profile")
        try:
            node = await self.async_ensure_connected()
            controller = primary + 1
            scene = profile.to_bytes(2, "little")
            async with self._lc_lock:
                _, scene_status = await node.request(
                    primary, 0x8242, scene + bytes((node.next_tid(),)), 0x5E
                )
                if (
                    len(scene_status) < 3
                    or scene_status[0] != 0
                    or (
                        scene_status[1:3] != scene
                        and (len(scene_status) < 6 or scene_status[3:5] != scene)
                    )
                ):
                    raise ValueError("STEINEL operating scene was not acknowledged")
                _, _, parameters = await node.request_vendor(
                    controller,
                    0xC5,
                    b"\x1f\x00" + scene,
                    response_opcode=0xC76305,
                    response_matcher=lambda parameters: parameters.startswith(
                        b"\x1f\x00"
                    ),
                )
                if parameters != b"\x1f\x00" + scene:
                    raise ValueError("STEINEL operating profile was not acknowledged")
                if profile == 3:
                    _, status = await node.request(
                        controller,
                        OP_LIGHT_LC_MODE_SET,
                        b"\x01",
                        OP_LIGHT_LC_MODE_STATUS,
                    )
                    if not self._store_lc_mode(controller, False, status):
                        raise ValueError(
                            "STEINEL automatic light control was not enabled"
                        )
                    _, status = await node.request(
                        controller,
                        OP_LIGHT_LC_OCCUPANCY_SET,
                        b"\x01",
                        OP_LIGHT_LC_OCCUPANCY_STATUS,
                    )
                    if not self._store_lc_mode(controller, True, status):
                        raise ValueError("STEINEL motion automation was not enabled")
                self._store_operating_profile(primary, profile)
        except (TimeoutError, BleakError, ConnectionError) as err:
            raise self._command_error(err, primary + 1) from err
        finally:
            self._arm_idle_disconnect()

    async def async_get_on_power_up(self, primary: int) -> int:
        """Read the Generic OnPowerUp state (0 off, 1 default, 2 restore)."""
        try:
            node = await self.async_ensure_connected()
            async with self._lc_lock:
                _, data = await node.request(
                    primary, OP_GENERIC_ONPOWERUP_GET, b"", OP_GENERIC_ONPOWERUP_STATUS
                )
            return self._store_on_power_up(primary, data)
        except (TimeoutError, BleakError, ConnectionError) as err:
            raise self._command_error(err, primary) from err
        finally:
            self._arm_idle_disconnect()

    async def async_set_on_power_up(self, primary: int, value: int) -> int:
        """Set what the lamp does when mains power returns."""
        if value not in (0, 1, 2):
            raise ValueError("Unsupported OnPowerUp value")
        try:
            node = await self.async_ensure_connected()
            async with self._lc_lock:
                _, data = await node.request(
                    primary,
                    OP_GENERIC_ONPOWERUP_SET,
                    bytes((value,)),
                    OP_GENERIC_ONPOWERUP_STATUS,
                )
            return self._store_on_power_up(primary, data)
        except (TimeoutError, BleakError, ConnectionError) as err:
            raise self._command_error(err, primary) from err
        finally:
            self._arm_idle_disconnect()

    def _store_on_power_up(self, primary: int, data: bytes) -> int:
        if len(data) != 1 or data[0] > 2:
            raise HomeAssistantError("Invalid OnPowerUp response")
        self.on_power_up[primary] = data[0]
        self._notify()
        return data[0]

    def supports_on_power_up(self, primary: int) -> bool:
        """Return whether a node's primary element has a Power OnOff Server."""
        return any(
            element.address == primary
            and MODEL_GENERIC_POWER_ONOFF_SERVER in element.sig_models
            for element in self.all_elements
        )

    @property
    def lc_controllers(self) -> list[int]:
        """Return the Light LC controller of every handled node with sensors."""
        return [
            element.address
            for element in self.all_elements
            if MODEL_LIGHT_LC_SERVER in element.sig_models
            and self.supports_sensor_lighting(element.address)
        ]

    @property
    def permanent_light(self) -> bool | None:
        """Return a shared confirmed mode; incomplete or mixed states are unknown."""
        modes = [self.lc_modes.get((address, False)) for address in self.lc_controllers]
        if not modes or any(mode is None for mode in modes):
            return None
        if all(modes):
            return False
        if any(modes):
            return None
        lights = [self.is_on.get(primary) for primary in self.node_primaries]
        return True if all(light is True for light in lights) else None

    async def async_set_permanent_light(
        self, on: bool, brightness: int | None = None
    ) -> None:
        """Switch the configured lamps to permanent light or sensor automatic.

        On: the lamps are set to a fixed lightness, which also leaves the
        automatic light control, and the LC controllers are switched off.
        Off: the lamps are switched off and every LC controller is switched
        back to automatic mode, so motion switches the light again.
        Every configured lamp and controller must confirm its change.
        """
        # A group can contain more lamps than this entry knows. Do not write
        # their LC settings or infer their state from another lamp's reply.
        # Permanent light targets the explicitly configured nodes only.
        controllers = self.lc_controllers
        for controller in controllers:
            # Direct light commands can themselves change LC mode through
            # model state bindings. Old mode replies no longer confirm it.
            self.lc_modes.pop((controller, False), None)
        self._notify()
        for primary in self.node_primaries:
            await self.async_set_light(
                primary,
                on=on,
                brightness=(brightness or 255) if on else None,
            )
        errors: list[str] = []
        for controller in controllers:
            # A lamp reached through the Mesh can miss single messages, so a
            # missing confirmation is retried once before giving up.
            for attempt in range(2):
                try:
                    confirmed = await self.async_set_lc_mode(controller, False, not on)
                    if confirmed != (not on):
                        raise HomeAssistantError("Requested LC mode was not accepted")
                    if not on:
                        confirmed = await self.async_set_lc_mode(controller, True, True)
                        if not confirmed:
                            raise HomeAssistantError(
                                "Motion automation was not enabled"
                            )
                except HomeAssistantError as err:
                    if attempt:
                        errors.append(f"0x{controller:04X}: {err}")
                        self.lc_modes.pop((controller, False), None)
                        if not on:
                            self.lc_modes.pop((controller, True), None)
                        self._notify()
                else:
                    break
        if errors:
            raise HomeAssistantError(
                "Light control mode was not confirmed: " + "; ".join(errors)
            )

    async def _async_l810_motion_poll_loop(self) -> None:
        """Poll L 810 motion after startup without monopolizing Bluetooth."""
        await asyncio.sleep(5)
        address = self.entry.data[CONF_UNICAST_ADDRESS] + 2
        while not self._shutting_down:
            if not self._light_commands:
                try:
                    raw = await self.async_get_sensor(
                        address, SENSOR_PROPERTIES["motion"], timeout=2
                    )
                except Exception:
                    _LOGGER.debug("L 810 motion polling failed", exc_info=True)
                else:
                    value = decode_sensor_value("motion", raw)
                    self.sensor_values[address, "motion"] = value
                    if value.value is not None and raw != self._l810_forwarded_motion:
                        try:
                            await self._async_forward_l810_motion(raw)
                            self._l810_forwarded_motion = raw
                        except Exception:
                            _LOGGER.debug(
                                "Forwarding L 810 motion to LC failed", exc_info=True
                            )
                    self._notify()
            # Motion pulses are shorter than the shared sensor polling interval.
            await asyncio.sleep(0.25)

    async def _async_forward_l810_motion(self, raw: bytes) -> None:
        """Forward the L 810 sensor state to its separate Light LC element."""
        if decode_sensor_value("motion", raw).value is None:
            return
        node = await self.async_ensure_connected()
        controller = self.entry.data[CONF_UNICAST_ADDRESS] + 1
        parameters = b"@\x08" + raw[:1]
        await node.send_access(controller, OP_SENSOR_STATUS, parameters)

    async def _async_forward_l810_illuminance(self, raw: bytes) -> None:
        """Forward measured daylight to the separate L 810 Light LC element."""
        if len(raw) != 3 or raw == b"\xff\xff\xff":
            return
        node = await self.async_ensure_connected()
        controller = self.entry.data[CONF_UNICAST_ADDRESS] + 1
        parameters = b"\xc4\t" + raw
        await node.send_access(controller, OP_SENSOR_STATUS, parameters)

    def _start_sensor_polling(self) -> None:
        """Start one polling loop for all properties of this node."""
        properties = self.sensor_properties
        if (properties or self._option(CONF_POLL_OBSERVED_SENSORS, False)) and (
            self._sensor_task is None or self._sensor_task.done()
        ):
            self._sensor_task = self.entry.async_create_background_task(
                self.hass,
                self._async_sensor_poll_loop(),
                f"steinel_ble sensor polling {self.address}",
            )

        if (
            str(self.entry.data.get(CONF_PRODUCT_ID)) == "7801"
            and any("motion" in names for names in properties.values())
            and (self._motion_task is None or self._motion_task.done())
        ):
            self._motion_task = self.entry.async_create_background_task(
                self.hass,
                self._async_l810_motion_poll_loop(),
                "steinel_ble L 810 motion polling",
            )

    async def _async_sensor_poll_loop(self) -> None:
        await self._async_poll_sensors()
        while not self._shutting_down:
            await asyncio.sleep(
                max(
                    2,
                    float(self._option(CONF_SENSOR_INTERVAL, DEFAULT_SENSOR_INTERVAL)),
                )
            )
            await self._async_poll_sensors()

    async def _async_poll_sensors(self) -> None:
        """Refresh all properties in one low-priority connection session."""
        if self._light_commands:
            return
        properties = self.polled_sensor_properties
        changed = False
        for address_text, names in properties.items():
            address = int(address_text)
            if self._light_commands:
                break
            if (
                self._option(CONF_POLL_OBSERVED_SENSORS, False)
                and self._learned_sig_properties(address)
                and str(self.entry.data.get(CONF_PRODUCT_ID)) != "7801"
            ):
                # One Get per element, including when both motion and lux
                # were learned. Do not reconnect or defeat idle disconnect.
                if not (
                    self._shutting_down
                    or self._setup_pending
                    or not self.available
                    or self._connection_failed
                    or self.node is None
                    or not self.transport
                    or not self.transport.client
                    or not self.transport.client.is_connected
                ):
                    try:
                        await self._async_read_sig_sensor_element(
                            self.node, address, reason="poll"
                        )
                    except (TimeoutError, BleakError, ConnectionError, ValueError):
                        _LOGGER.debug(
                            "Learned SIG sensor read failed for 0x%04X",
                            address,
                            exc_info=True,
                        )
                # Preserve other declared vendor properties on this element.
                names = [
                    name
                    for name in names
                    if name not in self._learned_sig_properties(address)
                ]
            for name in names:
                if self._light_commands:
                    break
                property_id = SENSOR_PROPERTIES.get(name)
                if property_id is None:
                    continue
                # The dedicated L 810 loop owns motion reads and forwarding.
                if (
                    str(self.entry.data.get(CONF_PRODUCT_ID)) == "7801"
                    and name == "motion"
                    and name in self.sensor_properties.get(address_text, [])
                ):
                    continue
                record: dict[str, Any] = {
                    "attempted_at": datetime.now(UTC),
                    "confirmed": False,
                }
                element_reads = self.sensor_property_reads.setdefault(
                    f"{address:04x}", {}
                )
                element_reads[name] = record
                try:
                    raw = await self.async_get_sensor(address, property_id)
                except Exception as err:
                    record["error"] = str(err) or type(err).__name__
                    _LOGGER.debug(
                        "Sensor property 0x%04X read failed for element 0x%04X",
                        property_id,
                        address,
                        exc_info=True,
                    )
                    continue
                record.update(confirmed=True, received_at=datetime.now(UTC))
                value = decode_sensor_value(name, raw)
                self.sensor_values[address, name] = value
                if (
                    name == "illuminance"
                    and value.value is not None
                    and (str(self.entry.data.get(CONF_PRODUCT_ID)) == "7801")
                    and (address == self.entry.data[CONF_UNICAST_ADDRESS] + 3)
                    and (not self._light_commands)
                ):
                    try:
                        await self._async_forward_l810_illuminance(raw)
                    except Exception:
                        _LOGGER.debug(
                            "Forwarding L 810 illuminance to LC failed", exc_info=True
                        )
                changed = True
        if changed:
            self._notify()

    @callback
    def _schedule_state_persist(self) -> None:
        """Persist acknowledged light state with a short write debounce."""
        if self._shutting_down:
            return
        if self._state_task:
            self._state_task.cancel()
        self._state_task = self.entry.async_create_background_task(
            self.hass,
            self._async_persist_light_states(),
            f"steinel_ble persist state {self.address}",
        )

    async def _async_persist_light_states(self) -> None:
        await asyncio.sleep(2)
        self._persist_light_states()

    @callback
    def _persist_light_states(self) -> None:
        states = serialize_light_states(
            self.is_on, self.brightness, self.color_temperature, self.hs_color
        )
        if self.entry.data.get(CONF_LIGHT_STATES) != states:
            self._update_entry({CONF_LIGHT_STATES: states})

    @callback
    def _sequence_changed(self, sequence: int) -> None:
        self._update_entry({CONF_SEQUENCE: sequence})

    @callback
    def _access_received(self, src: int, opcode: int, parameters: bytes) -> None:
        if opcode in (
            OP_GENERIC_ONOFF_STATUS,
            OP_LIGHT_LC_ONOFF_STATUS,
            OP_LIGHT_LIGHTNESS_STATUS,
        ):
            _LOGGER.debug(
                "Light status: element=0x%04X opcode=0x%04X payload=%s",
                src,
                opcode,
                parameters.hex(),
            )
        if opcode == OP_LIGHT_LC_PROPERTY_STATUS and len(parameters) >= 2:
            property_id = int.from_bytes(parameters[:2], "little")
            self.lc_properties[(src, property_id)] = parameters[2:]
        elif (
            opcode in (OP_LIGHT_LC_MODE_STATUS, OP_LIGHT_LC_OCCUPANCY_STATUS)
            and len(parameters) == 1
            and parameters[0] in (0, 1)
        ):
            self.lc_modes[(src, opcode == OP_LIGHT_LC_OCCUPANCY_STATUS)] = bool(
                parameters[0]
            )
        if opcode in (OP_SENSOR_STATUS, OP_STEINEL_SENSOR_DATA_STATUS):
            self._sensor_extension_received(src, opcode, parameters)
        if (
            opcode == 0xC76305
            and src - 1 in self.node_primaries
            and len(parameters) == 4
            and parameters[:2] == b"\x1f\x00"
        ):
            profile = int.from_bytes(parameters[2:], "little")
            self.operating_profiles = getattr(self, "operating_profiles", {})
            self.operating_profiles[src - 1] = profile
            if src - 1 == self.primary_address:
                self.l810_profile = profile
        if (
            opcode == OP_GENERIC_ONPOWERUP_STATUS
            and len(parameters) == 1
            and parameters[0] <= 2
        ):
            self.on_power_up = getattr(self, "on_power_up", {})
            self.on_power_up[src] = parameters[0]
        if opcode in (OP_GENERIC_ONOFF_STATUS, OP_LIGHT_LC_ONOFF_STATUS) and parameters:
            if opcode != OP_GENERIC_ONOFF_STATUS or not self._is_lc_only_light(src):
                self.is_on[src] = bool(parameters[0])
        elif opcode == OP_LIGHT_LIGHTNESS_STATUS and len(parameters) >= 2:
            level = int.from_bytes(parameters[:2], "little")
            self.brightness[src] = round(level * 255 / 65535)
            self.is_on[src] = level > 0
        elif opcode == OP_LIGHT_CTL_STATUS and len(parameters) >= 4:
            level = int.from_bytes(parameters[:2], "little")
            self.brightness[src] = round(level * 255 / 65535)
            self.color_temperature[src] = int.from_bytes(parameters[2:4], "little")
            self.is_on[src] = level > 0
        elif opcode == OP_LIGHT_HSL_STATUS and len(parameters) >= 6:
            level = int.from_bytes(parameters[:2], "little")
            hue = int.from_bytes(parameters[2:4], "little") * 360 / 65535
            saturation = int.from_bytes(parameters[4:6], "little") * 100 / 65535
            self.brightness[src] = round(level * 255 / 65535)
            self.hs_color[src] = (hue, saturation)
            self.is_on[src] = level > 0
        self._schedule_state_persist()
        self._notify()

    @callback
    def _sensor_extension_received(
        self, src: int, opcode: int, parameters: bytes
    ) -> None:
        """Apply all properties in a SIG or STEINEL sensor data report."""
        try:
            values = decode_sensor_status(parameters)
        except ValueError:
            _LOGGER.debug(
                "Malformed sensor status 0x%X from element 0x%04X: %s",
                opcode,
                src,
                parameters.hex(),
            )
            return
        for name, known_id in SENSOR_PROPERTIES.items():
            if known_id in values:
                self.sensor_values[(src, name)] = decode_sensor_value(
                    name, values[known_id]
                )
        if opcode == OP_SENSOR_STATUS and self._option(
            CONF_POLL_OBSERVED_SENSORS, False
        ):
            self._remember_sig_sensor_properties(src, values)

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Subscribe an entity to coordinator changes."""
        self._listeners.append(listener)

        def remove() -> None:
            self._listeners.remove(listener)

        return remove

    @callback
    def _notify(self) -> None:
        for listener in tuple(self._listeners):
            listener()

    @callback
    def _update_entry(self, updates: dict[str, Any]) -> None:
        data = {**self.entry.data, **updates}
        self.hass.config_entries.async_update_entry(self.entry, data=data)

    @callback
    def _remove_entry_keys(self, *keys: str) -> None:
        data = dict(self.entry.data)
        for key in keys:
            data.pop(key, None)
        self.hass.config_entries.async_update_entry(self.entry, data=data)

    @staticmethod
    def _serialize_elements(elements: list[ElementComposition]) -> list[dict[str, Any]]:
        return [
            {
                "address": item.address,
                "sig_models": sorted(item.sig_models),
                "vendor_models": [list(model) for model in sorted(item.vendor_models)],
            }
            for item in elements
        ]

    @staticmethod
    def _deserialize_elements(data: list[dict[str, Any]]) -> list[ElementComposition]:
        return [
            ElementComposition(
                item["address"],
                set(item["sig_models"]),
                {tuple(model) for model in item["vendor_models"]},
            )
            for item in data
        ]

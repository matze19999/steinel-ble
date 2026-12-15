"""STEINEL Mesh environmental sensors and Bluetooth signal diagnostics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Any

from bleak_retry_connector import NO_RSSI_VALUE
from homeassistant.components import bluetooth
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    UnitOfPressure,
    UnitOfRatio,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import callback
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval

from . import SteinelConfigEntry
from .coordinator import SteinelCoordinator
from .mesh import ElementComposition
from .sensor_discovery import async_register_sensor_discovery, valid_sensor_value
from .sensor_protocol import SENSOR_PROPERTIES

_RSSI_CACHE_INTERVAL = timedelta(seconds=30)
_RSSI_STALE_AFTER = 180

_META: dict[str, tuple[str | None, str | None]] = {
    "illuminance": (SensorDeviceClass.ILLUMINANCE, "lx"),
    "people_count": (None, None),
    "temperature": (SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS),
    "precise_temperature": (SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS),
    "dew_point": (SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS),
    "humidity": (SensorDeviceClass.HUMIDITY, PERCENTAGE),
    "co2": (SensorDeviceClass.CO2, UnitOfRatio.PARTS_PER_MILLION),
    "voc": (None, UnitOfRatio.PARTS_PER_MILLION),
    "noise": (None, "dB"),
    "air_pressure": (SensorDeviceClass.PRESSURE, UnitOfPressure.PA),
    "time_since_motion": (SensorDeviceClass.DURATION, UnitOfTime.SECONDS),
    "time_since_presence": (SensorDeviceClass.DURATION, UnitOfTime.SECONDS),
}


async def async_setup_entry(
    hass,
    entry: SteinelConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the signal diagnostic and discover supported Mesh sensors."""
    coordinator = entry.runtime_data
    async_add_entities([SteinelAdvertisementSignal(coordinator)])
    async_register_sensor_discovery(
        coordinator,
        entry,
        async_add_entities,
        (name for name in SENSOR_PROPERTIES if name not in ("motion", "presence")),
        lambda element, name: SteinelPropertySensor(
            coordinator, element, name, SENSOR_PROPERTIES[name]
        ),
    )


class SteinelAdvertisementSignal(SensorEntity):
    """Expose the last cached connectable advertisement's signal strength."""

    _attr_has_entity_name = True
    _attr_translation_key = "advertisement_signal"
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT

    def __init__(self, coordinator: SteinelCoordinator) -> None:
        self._address = coordinator.address
        self._attr_unique_id = f"{self._address}_advertisement_signal"
        self._attr_device_info = coordinator.device_info
        self._sample_time: float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_added_to_hass(self) -> None:
        """Read the HA Bluetooth cache when enabled, without scheduling a scan."""
        self._async_read_cache()
        self.async_on_remove(
            async_track_time_interval(
                self.hass, self._async_read_cache, _RSSI_CACHE_INTERVAL
            )
        )

    @callback
    def _async_read_cache(self, _now: datetime | None = None) -> None:
        info = bluetooth.async_last_service_info(
            self.hass, self._address, connectable=True
        )
        now = monotonic()
        if (
            info is not None
            and info.rssi not in (None, NO_RSSI_VALUE)
            and (self._sample_time is None or info.time > self._sample_time)
        ):
            age = max(0, now - info.time)
            self._sample_time = info.time
            self._attr_native_value = info.rssi
            self._attr_extra_state_attributes = {
                "source": info.source,
                "measured_at": (datetime.now(UTC) - timedelta(seconds=age)).isoformat(),
                "stale": age >= _RSSI_STALE_AFTER,
            }
        elif (
            self._sample_time is not None
            and now - self._sample_time >= _RSSI_STALE_AFTER
            and not self._attr_extra_state_attributes["stale"]
        ):
            self._attr_extra_state_attributes = {
                **self._attr_extra_state_attributes,
                "stale": True,
            }
        else:
            return
        self.async_write_ha_state()


class SteinelPropertySensor(SensorEntity):
    """A decoded SIG property received from a supported Mesh sensor model."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: SteinelCoordinator,
        element: ElementComposition,
        name: str,
        property_id: int,
    ) -> None:
        self.coordinator = coordinator
        self.element = element
        self.name_key = name
        self.property_id = property_id
        self._attr_name = name.replace("_", " ").title()
        self._attr_unique_id = f"{coordinator.address}_{element.address:04x}_{name}"
        self._attr_device_info = coordinator.device_info_for(element.address)
        device_class, unit = _META.get(name, (None, None))
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_native_value: Any = None
        self._attr_available = False

    async def async_added_to_hass(self) -> None:
        """Subscribe to the coordinator's shared polling result."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )
        self._handle_coordinator_update()

    @callback
    def _handle_coordinator_update(self) -> None:
        value = self.coordinator.sensor_values.get(
            (self.element.address, self.name_key)
        )
        valid = valid_sensor_value(self.name_key, value)
        self._attr_native_value = value.value if valid else None
        self._attr_available = valid and self.coordinator.available
        self._attr_extra_state_attributes = (
            {"raw": value.raw.hex(" ").upper()} if value is not None else {}
        )
        self.async_write_ha_state()

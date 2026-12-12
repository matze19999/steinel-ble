"""Environmental sensors reported by supported STEINEL Mesh sensor models."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    UnitOfPressure,
    UnitOfRatio,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SteinelConfigEntry
from .coordinator import SteinelCoordinator
from .mesh import ElementComposition
from .sensor_discovery import async_register_sensor_discovery, valid_sensor_value
from .sensor_protocol import SENSOR_PROPERTIES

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
    """Create declared sensors and discover valid values received later."""
    coordinator = entry.runtime_data
    async_register_sensor_discovery(
        coordinator,
        entry,
        async_add_entities,
        (name for name in SENSOR_PROPERTIES if name not in ("motion", "presence")),
        lambda element, name: SteinelPropertySensor(
            coordinator, element, name, SENSOR_PROPERTIES[name]
        ),
    )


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

"""Motion and presence entities reported by supported STEINEL Mesh sensors."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SteinelConfigEntry
from .coordinator import SteinelCoordinator
from .mesh import ElementComposition
from .sensor_discovery import async_register_sensor_discovery, valid_sensor_value


async def async_setup_entry(
    hass,
    entry: SteinelConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create declared binary sensors and discover valid reports received later."""
    coordinator = entry.runtime_data
    async_register_sensor_discovery(
        coordinator,
        entry,
        async_add_entities,
        ("motion", "presence"),
        lambda element, name: SteinelMotionSensor(coordinator, element, name),
    )


class SteinelMotionSensor(BinarySensorEntity):
    """A motion or presence state reported by the sensor extension."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, coordinator: SteinelCoordinator, element: ElementComposition, name: str
    ) -> None:
        self.coordinator = coordinator
        self.element = element
        self.name_key = name
        self._attr_name = name.title()
        self._attr_device_class = (
            BinarySensorDeviceClass.MOTION
            if name == "motion"
            else BinarySensorDeviceClass.OCCUPANCY
        )
        self._attr_unique_id = f"{coordinator.address}_{element.address:04x}_{name}"
        self._attr_device_info = coordinator.device_info_for(element.address)
        self._attr_is_on = None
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
        self._attr_is_on = (
            value.value if valid_sensor_value(self.name_key, value) else None
        )
        self._attr_available = (
            self._attr_is_on is not None and self.coordinator.available
        )
        self._attr_extra_state_attributes = (
            {"raw": value.raw.hex(" ").upper()} if value is not None else {}
        )
        self.async_write_ha_state()

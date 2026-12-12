"""Explicit native LC actions and read-only sensor diagnostics."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import callback
from homeassistant.helpers.entity import EntityCategory

from . import SteinelConfigEntry
from .const import MODEL_LIGHT_LC_SERVER, MODEL_SENSOR_SERVER


async def async_setup_entry(
    hass, entry: SteinelConfigEntry, async_add_entities
) -> None:
    coordinator = entry.runtime_data
    entities = [
        SteinelLCActionButton(coordinator, element.address, start_cycle)
        for element in coordinator.all_elements
        if MODEL_LIGHT_LC_SERVER in element.sig_models
        for start_cycle in (False, True)
    ]
    entities.extend(
        SteinelReadSensorsButton(coordinator, primary)
        for primary in coordinator.node_primaries
        if any(
            coordinator.node_primary(element.address) == primary
            and MODEL_SENSOR_SERVER in element.sig_models
            for element in coordinator.all_elements
        )
    )
    async_add_entities(entities)


class SteinelActionButton(ButtonEntity):
    """Follow proxy availability for explicitly invoked operations."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    @property
    def available(self) -> bool:
        return self.coordinator.available and not self.coordinator._setup_pending

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()


class SteinelLCActionButton(SteinelActionButton):
    """Use a bound LC server without requiring a separately discovered sensor."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, address: int, start_cycle: bool) -> None:
        self.coordinator = coordinator
        self.address = address
        self.start_cycle = start_cycle
        key = "start_light_cycle" if start_cycle else "resume_automation"
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.address}_{address:04x}_{key}"
        self._attr_device_info = coordinator.device_info_for(address)

    async def async_press(self) -> None:
        await self.coordinator.async_lc_action(
            self.address, start_cycle=self.start_cycle
        )


class SteinelReadSensorsButton(SteinelActionButton):
    """Read bound SIG sensor servers once, without configuring their reports."""

    _attr_has_entity_name = True
    _attr_translation_key = "read_sensor_values"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, primary: int) -> None:
        self.coordinator = coordinator
        self.primary = primary
        self._attr_unique_id = f"{coordinator.address}_{primary:04x}_read_sensor_values"
        self._attr_device_info = coordinator.device_info_for(primary)

    async def async_press(self) -> None:
        await self.coordinator.async_read_sensor_values(self.primary)

"""Light LC automation switches."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import SteinelConfigEntry
from .const import CONF_GROUP_ADDRESS
from .mesh_group import parse_group_address


async def async_setup_entry(
    hass,
    entry: SteinelConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    registry = er.async_get(hass)
    for element in coordinator.all_elements:
        if coordinator.supports_sensor_lighting(element.address):
            continue
        for key in ("automatic_light_control", "occupancy_automation"):
            unique_id = f"{coordinator.address}_{element.address:04x}_{key}"
            if entity_id := registry.async_get_entity_id(
                "switch", "steinel_ble", unique_id
            ):
                registry.async_remove(entity_id)
    entities: list[SwitchEntity] = [
        SteinelLCSwitch(coordinator, element.address, occupancy)
        for element in coordinator.all_elements
        if coordinator.supports_sensor_lighting(element.address)
        for occupancy in (False, True)
    ]
    if coordinator.lc_controllers:
        try:
            group = parse_group_address(entry.options.get(CONF_GROUP_ADDRESS))
        except ValueError:
            group = None
        entities.append(SteinelPermanentLightSwitch(coordinator, group))
    async_add_entities(entities)


class SteinelLCSwitch(SwitchEntity):
    """Enable the LC controller or its occupancy input."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG
    _attr_available = True

    def __init__(self, coordinator, address: int, occupancy: bool) -> None:
        self.coordinator = coordinator
        self.address = address
        self.occupancy = occupancy
        key = "occupancy_automation" if occupancy else "automatic_light_control"
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.address}_{address:04x}_{key}"
        self._attr_device_info = coordinator.device_info_for(address)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )
        try:
            self._attr_is_on = await self.coordinator.async_get_lc_mode(
                self.address, self.occupancy
            )
            self._attr_available = True
        except HomeAssistantError:
            self._attr_available = False

    @property
    def available(self) -> bool:
        return self.coordinator.available and self._attr_available

    @callback
    def _handle_coordinator_update(self) -> None:
        value = self.coordinator.lc_modes.get((self.address, self.occupancy))
        if value is not None:
            self._attr_is_on = value
            self._attr_available = True
        self.async_write_ha_state()

    async def _async_set(self, state: bool) -> None:
        self._attr_is_on = await self.coordinator.async_set_lc_mode(
            self.address, self.occupancy, state
        )
        self._attr_available = True
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._async_set(False)


class SteinelPermanentLightSwitch(SwitchEntity, RestoreEntity):
    """Permanent light for all lamps, or back to sensor automatic.

    On switches the lamps on with a fixed lightness, which leaves the
    automatic light control. Off switches them off and re-enables the
    automatic light control and motion input of every known controller.
    With a group address the command reaches every lamp of the group.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "permanent_light"

    def __init__(self, coordinator, group: int | None) -> None:
        self.coordinator = coordinator
        self.group_address = group
        self._assumed: bool | None = None
        suffix = f"group_{group:04x}" if group is not None else "node"
        self._attr_unique_id = f"{coordinator.address}_permanent_light_{suffix}"
        self._attr_device_info = coordinator.device_info

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            self._assumed = last.state == "on"
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    @property
    def available(self) -> bool:
        return self.coordinator.available

    @property
    def is_on(self) -> bool | None:
        actual = self.coordinator.permanent_light
        return actual if actual is not None else self._assumed

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        return {
            "group_address": (
                f"{self.group_address:04X}" if self.group_address is not None else None
            ),
            "controllers": [
                f"{address:04X}" for address in self.coordinator.lc_controllers
            ],
        }

    @callback
    def _handle_coordinator_update(self) -> None:
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_permanent_light(self.group_address, True)
        self._assumed = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_permanent_light(self.group_address, False)
        self._assumed = False
        self.async_write_ha_state()

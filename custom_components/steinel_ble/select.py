"""Operating-mode and power-on controls for STEINEL lamps."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SteinelConfigEntry
from .const import (
    CONF_PRODUCT_ID,
    L830_PRODUCT_ID,
    MODEL_STEINEL_LIGHT_LC_EXTENSION,
    STEINEL_COMPANY_ID,
)

PROFILE_OPTIONS = {
    "automatic": 3,
    "semi_automatic": 4,
    "switch": 5,
    "nightmatic": 6,
}
# The L 830 SC additionally offers sensor-controlled Nightmatic.
L830_PROFILE_OPTIONS = {**PROFILE_OPTIONS, "sensor_nightmatic": 7}
PROFILE_PRODUCTS = {"7801": PROFILE_OPTIONS, L830_PRODUCT_ID: L830_PROFILE_OPTIONS}

POWER_UP_OPTIONS = {"off": 0, "default": 1, "restore": 2}
POWER_UP_NAMES = {value: name for name, value in POWER_UP_OPTIONS.items()}

_READ_ERRORS = (HomeAssistantError, ValueError, TimeoutError, ConnectionError)


async def async_setup_entry(
    hass,
    entry: SteinelConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create operating-mode and power-on selectors for every handled node."""
    coordinator = entry.runtime_data
    entities: list[SelectEntity] = []
    options = PROFILE_PRODUCTS.get(str(entry.data.get(CONF_PRODUCT_ID)))
    for primary in coordinator.node_primaries:
        if options is not None and any(
            element.address == primary + 1
            and (STEINEL_COMPANY_ID, MODEL_STEINEL_LIGHT_LC_EXTENSION)
            in element.vendor_models
            for element in coordinator.all_elements
        ):
            entities.append(SteinelProfileSelect(coordinator, primary, options))
        if coordinator.supports_on_power_up(primary):
            entities.append(SteinelPowerUpSelect(coordinator, primary))
    async_add_entities(entities)


class SteinelProfileSelect(SelectEntity):
    """Select one of the built-in STEINEL operating modes of one lamp."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "operating_profile"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_available = False

    def __init__(self, coordinator, primary: int, options: dict[str, int]) -> None:
        self.coordinator = coordinator
        self.primary = primary
        self._profiles = options
        self._names = {value: name for name, value in options.items()}
        self._attr_options = list(options)
        # Keep the original unique ID for the connected node.
        self._attr_unique_id = (
            f"{coordinator.address}_operating_profile"
            if primary == coordinator.primary_address
            else f"{coordinator.address}_{primary:04x}_operating_profile"
        )
        self._attr_device_info = coordinator.device_info_for(primary)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )
        try:
            profile = await self.coordinator.async_get_operating_profile(self.primary)
        except _READ_ERRORS:
            self._attr_available = False
        else:
            self._apply_profile(profile)

    @property
    def available(self) -> bool:
        return self.coordinator.available and self._attr_available

    def _apply_profile(self, profile: int) -> None:
        self._attr_current_option = self._names.get(profile)
        self._attr_available = self._attr_current_option is not None

    @callback
    def _handle_coordinator_update(self) -> None:
        profile = getattr(self.coordinator, "operating_profiles", {}).get(self.primary)
        if profile is None and self.primary == self.coordinator.primary_address:
            profile = self.coordinator.l810_profile
        if profile is not None:
            self._apply_profile(profile)
        self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        if option not in self._profiles:
            raise HomeAssistantError("Unsupported STEINEL operating mode")
        try:
            await self.coordinator.async_set_operating_profile(
                self.primary, self._profiles[option]
            )
        except (ValueError, TimeoutError, ConnectionError) as err:
            raise HomeAssistantError(str(err) or "No operating mode response") from err
        self._apply_profile(self._profiles[option])
        self.async_write_ha_state()


class SteinelPowerUpSelect(SelectEntity):
    """Choose what a lamp does when mains power returns."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "power_on_behavior"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_available = False
    _attr_options = list(POWER_UP_OPTIONS)

    def __init__(self, coordinator, primary: int) -> None:
        self.coordinator = coordinator
        self.primary = primary
        self._attr_unique_id = f"{coordinator.address}_{primary:04x}_power_on_behavior"
        self._attr_device_info = coordinator.device_info_for(primary)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )
        try:
            value = await self.coordinator.async_get_on_power_up(self.primary)
        except _READ_ERRORS:
            self._attr_available = False
        else:
            self._apply(value)

    @property
    def available(self) -> bool:
        return self.coordinator.available and self._attr_available

    def _apply(self, value: int) -> None:
        self._attr_current_option = POWER_UP_NAMES.get(value)
        self._attr_available = self._attr_current_option is not None

    @callback
    def _handle_coordinator_update(self) -> None:
        value = getattr(self.coordinator, "on_power_up", {}).get(self.primary)
        if value is not None:
            self._apply(value)
        self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        if option not in POWER_UP_OPTIONS:
            raise HomeAssistantError("Unsupported power-on behaviour")
        try:
            value = await self.coordinator.async_set_on_power_up(
                self.primary, POWER_UP_OPTIONS[option]
            )
        except (ValueError, TimeoutError, ConnectionError) as err:
            raise HomeAssistantError(str(err) or "No power-on response") from err
        self._apply(value)
        self.async_write_ha_state()

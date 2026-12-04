"""Light entities for Steinel Connect Mesh devices."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_HS_COLOR,
    ColorMode,
    LightEntity,
)
from homeassistant.const import STATE_ON
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import SteinelConfigEntry
from .const import (
    CONF_GROUP_ADDRESS,
    CTL_TEMP_MAX_KELVIN,
    CTL_TEMP_MIN_KELVIN,
    MODEL_GENERIC_ONOFF_SERVER,
    MODEL_LIGHT_CTL_SERVER,
    MODEL_LIGHT_HSL_SERVER,
    MODEL_LIGHT_LC_SERVER,
    MODEL_LIGHT_LIGHTNESS_SERVER,
)
from .coordinator import SteinelCoordinator
from .mesh import ElementComposition
from .mesh_group import parse_group_address


async def async_setup_entry(
    hass,
    entry: SteinelConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one entity for each element exposing a light server."""
    coordinator = entry.runtime_data
    entities = [
        SteinelMeshLight(coordinator, element)
        for element in coordinator.all_elements
        if (
            element.address in coordinator.node_primaries
            and MODEL_GENERIC_ONOFF_SERVER in element.sig_models
        )
        or element.sig_models
        & {
            MODEL_LIGHT_LIGHTNESS_SERVER,
            MODEL_LIGHT_CTL_SERVER,
            MODEL_LIGHT_HSL_SERVER,
            MODEL_LIGHT_LC_SERVER,
        }
    ]
    try:
        group = parse_group_address(entry.options.get(CONF_GROUP_ADDRESS))
    except ValueError:
        group = None
    if group is not None:
        entities.append(SteinelGroupLight(coordinator, group))
    async_add_entities(entities)


class SteinelMeshLight(LightEntity):
    """A light element controlled through the Mesh Proxy service."""

    _attr_has_entity_name = True
    _attr_translation_key = "light"

    def __init__(
        self, coordinator: SteinelCoordinator, element: ElementComposition
    ) -> None:
        self.coordinator = coordinator
        self.element = element
        self._attr_unique_id = f"{coordinator.address}_{element.address:04x}_light"
        self._attr_device_info = coordinator.device_info_for(element.address)
        if MODEL_LIGHT_LC_SERVER in element.sig_models and not element.sig_models & {
            MODEL_LIGHT_LIGHTNESS_SERVER,
            MODEL_LIGHT_CTL_SERVER,
            MODEL_LIGHT_HSL_SERVER,
        }:
            self._attr_translation_key = "light_control"
            self._attr_translation_placeholders = {"address": f"{element.address:04X}"}
        if MODEL_LIGHT_HSL_SERVER in element.sig_models:
            self._attr_color_mode = ColorMode.HS
            self._attr_supported_color_modes = {ColorMode.HS}
        elif MODEL_LIGHT_CTL_SERVER in element.sig_models:
            self._attr_color_mode = ColorMode.COLOR_TEMP
            self._attr_supported_color_modes = {ColorMode.COLOR_TEMP}
            self._attr_min_color_temp_kelvin = CTL_TEMP_MIN_KELVIN
            self._attr_max_color_temp_kelvin = CTL_TEMP_MAX_KELVIN
        elif MODEL_LIGHT_LIGHTNESS_SERVER in element.sig_models:
            self._attr_color_mode = ColorMode.BRIGHTNESS
            self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}
        else:
            self._attr_color_mode = ColorMode.ONOFF
            self._attr_supported_color_modes = {ColorMode.ONOFF}

    @property
    def available(self) -> bool:
        """Return whether the node has a usable proxy connection."""
        return self.coordinator.available

    @property
    def is_on(self) -> bool | None:
        """Return the last acknowledged on/off state."""
        return self.coordinator.is_on.get(self.element.address)

    @property
    def brightness(self) -> int | None:
        """Return the last acknowledged lightness."""
        return self.coordinator.brightness.get(self.element.address)

    @property
    def color_temp_kelvin(self) -> int | None:
        """Return the last acknowledged CTL temperature."""
        return self.coordinator.color_temperature.get(self.element.address)

    @property
    def hs_color(self) -> tuple[float, float] | None:
        """Return the last acknowledged HSL hue and saturation."""
        return self.coordinator.hs_color.get(self.element.address)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on this element and optionally set brightness."""
        brightness = kwargs.get(
            ATTR_BRIGHTNESS,
            self.coordinator.brightness.get(self.element.address, 255),
        )
        if ATTR_HS_COLOR in kwargs:
            hue, saturation = kwargs[ATTR_HS_COLOR]
            await self.coordinator.async_set_hsl(
                self.element.address, brightness, hue, saturation
            )
            return
        if ATTR_COLOR_TEMP_KELVIN in kwargs:
            kelvin = max(
                CTL_TEMP_MIN_KELVIN,
                min(CTL_TEMP_MAX_KELVIN, kwargs[ATTR_COLOR_TEMP_KELVIN]),
            )
            await self.coordinator.async_set_ctl(
                self.element.address, brightness, kelvin
            )
            return
        await self.coordinator.async_set_light(
            self.element.address,
            on=True,
            brightness=kwargs.get(ATTR_BRIGHTNESS),
            use_lc=MODEL_LIGHT_LC_SERVER in self.element.sig_models,
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off this element and hand the lamp back to its sensor."""
        await self.coordinator.async_set_light(
            self.element.address,
            on=False,
            use_lc=MODEL_LIGHT_LC_SERVER in self.element.sig_models,
        )
        if MODEL_LIGHT_LC_SERVER not in self.element.sig_models:
            await self.coordinator.async_restore_automatic(
                self.coordinator.node_primary(self.element.address)
            )

    async def async_added_to_hass(self) -> None:
        """Subscribe to acknowledged Mesh state updates."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        self.async_write_ha_state()


class SteinelGroupLight(LightEntity, RestoreEntity):
    """All lamps of a native Mesh group as dimmable permanent light.

    The command goes to the group address and the lamps relay it among
    themselves, so a lamp that Home Assistant cannot reach directly still
    follows. On sets a fixed lightness and leaves the sensor automatic, off
    switches the lamps off and back to sensor automatic. The state follows
    the Light LC mode reported by the known lamps, so it is on exactly while
    the lamps run as permanent light; without a report it is assumed.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "group_light"
    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}

    def __init__(self, coordinator: SteinelCoordinator, group: int) -> None:
        self.coordinator = coordinator
        self.group_address = group
        self._attr_unique_id = f"{coordinator.address}_group_{group:04x}"
        self._attr_device_info = coordinator.device_info
        self._attr_translation_placeholders = {"address": f"{group:04X}"}

    @property
    def available(self) -> bool:
        """Return whether the relaying node has a usable proxy connection."""
        return self.coordinator.available

    @property
    def is_on(self) -> bool | None:
        """Return whether the lamps run as permanent light."""
        actual = self.coordinator.permanent_light
        if actual is not None:
            return actual
        return self.coordinator.group_is_on.get(self.group_address)

    @property
    def brightness(self) -> int | None:
        """Return the last brightness sent to the group."""
        return self.coordinator.group_brightness.get(self.group_address)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch every lamp of the group to permanent light."""
        brightness = kwargs.get(ATTR_BRIGHTNESS) or self.brightness or 255
        await self.coordinator.async_set_permanent_light(
            self.group_address, True, brightness
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch every lamp of the group off and back to sensor automatic."""
        await self.coordinator.async_set_permanent_light(self.group_address, False)

    async def async_added_to_hass(self) -> None:
        """Restore the assumed state and follow coordinator updates."""
        await super().async_added_to_hass()
        if (
            self.group_address not in self.coordinator.group_is_on
            and (last := await self.async_get_last_state()) is not None
        ):
            self.coordinator.group_is_on[self.group_address] = last.state == STATE_ON
            if (level := last.attributes.get(ATTR_BRIGHTNESS)) is not None:
                self.coordinator.group_brightness[self.group_address] = int(level)
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        self.async_write_ha_state()

"""Discover declared properties and valid reports without changing Mesh setup."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from math import isfinite
from typing import Any

from homeassistant.core import callback

from .const import (
    MODEL_SENSOR_SERVER,
    MODEL_STEINEL_SENSOR_EXTENSION,
    STEINEL_COMPANY_ID,
)
from .coordinator import SteinelCoordinator
from .mesh import ElementComposition
from .sensor_protocol import SensorValue


def valid_sensor_value(name: str, value: SensorValue | None) -> bool:
    """Accept real values, including False and zero, but never unknown data."""
    if value is None:
        return False
    decoded = value.value
    if name in ("motion", "presence"):
        return isinstance(decoded, bool)
    return type(decoded) in (int, float) and isfinite(decoded)


def async_register_sensor_discovery(
    coordinator: SteinelCoordinator,
    entry,
    async_add_entities: Callable,
    names: Iterable[str],
    factory: Callable[[ElementComposition, str], Any],
) -> None:
    """Share platform discovery; received reports do not become polled properties."""
    created: set[tuple[int, str]] = set()
    names = tuple(names)

    @callback
    def discover() -> None:
        entities = []
        declared = coordinator.sensor_properties
        for element in coordinator.all_elements:
            if not (
                MODEL_SENSOR_SERVER in element.sig_models
                or (STEINEL_COMPANY_ID, MODEL_STEINEL_SENSOR_EXTENSION)
                in element.vendor_models
            ):
                continue
            for name in names:
                key = (element.address, name)
                if key in created:
                    continue
                if name not in declared.get(
                    str(element.address), []
                ) and not valid_sensor_value(name, coordinator.sensor_values.get(key)):
                    continue
                created.add(key)
                entities.append(factory(element, name))
        if entities:
            async_add_entities(entities)

    entry.async_on_unload(coordinator.async_add_listener(discover))
    discover()

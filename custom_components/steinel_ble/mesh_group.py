"""Helpers for sending commands to a Bluetooth Mesh group address."""

from __future__ import annotations

from .const import (
    GROUP_ADDRESS_MAX,
    GROUP_ADDRESS_MIN,
    UNICAST_ADDRESS_MAX,
    UNICAST_ADDRESS_MIN,
)


def parse_group_address(value: object) -> int | None:
    """Return a group address from hex text such as ``C000``.

    An empty value disables group control. A value outside the group
    address range (0xC000-0xFEFF) raises ``ValueError``.
    """
    if value is None:
        return None
    text = str(value).strip().upper().removeprefix("0X")
    if not text:
        return None
    address = int(text, 16)
    if not GROUP_ADDRESS_MIN <= address <= GROUP_ADDRESS_MAX:
        raise ValueError(f"0x{address:04X} is not a Bluetooth Mesh group address")
    return address


def parse_unicast_address(value: object) -> int | None:
    """Return a unicast element address from hex text such as ``0002``.

    An empty value disables the option. A value outside the unicast range
    (0x0001-0x7FFF) raises ``ValueError``.
    """
    if value is None:
        return None
    text = str(value).strip().upper().removeprefix("0X")
    if not text:
        return None
    address = int(text, 16)
    if not UNICAST_ADDRESS_MIN <= address <= UNICAST_ADDRESS_MAX:
        raise ValueError(f"0x{address:04X} is not a Bluetooth Mesh unicast address")
    return address

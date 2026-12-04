"""Helpers for sending commands to a Bluetooth Mesh group address."""

from __future__ import annotations

from .const import (
    CONF_ELEMENT_COUNT,
    CONF_ELEMENTS,
    CONF_IMPORTED_ELEMENTS,
    CONF_NET_KEY,
    CONF_PRODUCT_ID,
    CONF_REMOTE_NODE,
    CONF_SOURCE_ADDRESS,
    CONF_UNICAST_ADDRESS,
    DEFAULT_UNICAST_ADDRESS,
    GROUP_ADDRESS_MAX,
    GROUP_ADDRESS_MIN,
    L830_PRODUCT_ID,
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


def validate_remote_address(
    value: object, data: dict, *, element_count: int | None = None, other_entries=()
) -> int | None:
    """Validate the entire mirrored element range against known Mesh addresses."""
    remote = parse_unicast_address(value)
    if remote is None:
        return None
    if str(data.get(CONF_PRODUCT_ID)) != L830_PRODUCT_ID:
        raise ValueError("Remote-node mirroring currently supports L 830 SC only")
    count = (
        element_count
        or len(data.get(CONF_ELEMENTS) or data.get(CONF_IMPORTED_ELEMENTS) or [])
        or data.get(CONF_ELEMENT_COUNT, 0)
    )
    if count < 1:
        raise ValueError(
            "Discover this lamp's elements before configuring a remote node"
        )
    end = remote + count - 1
    if end > UNICAST_ADDRESS_MAX:
        raise ValueError("Remote elements exceed the unicast address range")

    def check(entry_data, entry_options):
        source = entry_data.get(CONF_SOURCE_ADDRESS, 1)
        if remote <= source <= end:
            raise ValueError("Remote elements overlap a Home Assistant sender address")
        primary = entry_data.get(CONF_UNICAST_ADDRESS, DEFAULT_UNICAST_ADDRESS)
        size = len(
            entry_data.get(CONF_ELEMENTS)
            or entry_data.get(CONF_IMPORTED_ELEMENTS)
            or []
        ) or entry_data.get(CONF_ELEMENT_COUNT, 1)
        if entry_data is data:
            size = count
        starts = [primary]
        if entry_options.get(CONF_REMOTE_NODE):
            try:
                other_remote = parse_unicast_address(entry_options[CONF_REMOTE_NODE])
            except ValueError:
                other_remote = None
            if other_remote is not None:
                starts.append(other_remote)
        if any(start <= end and remote < start + size for start in starts):
            raise ValueError("Remote elements overlap an already configured lamp")

    check(data, {})
    for entry in other_entries:
        if (
            data.get(CONF_NET_KEY)
            and entry.data.get(CONF_NET_KEY) == data[CONF_NET_KEY]
        ):
            check(entry.data, entry.options)
    return remote

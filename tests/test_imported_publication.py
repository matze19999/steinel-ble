"""Direct publications are opt-in, empty-only, acknowledged and reversible."""

from __future__ import annotations

import asyncio
import importlib
import types
from unittest.mock import AsyncMock, Mock

import pytest

from tests.test_import_setup import integration as integration  # noqa: F401


@pytest.fixture
def lamp(integration):
    mesh = importlib.import_module(f"{integration.coordinator.__package__}.mesh")
    entry = types.SimpleNamespace(
        entry_id="test",
        title="RS5100",
        options={},
        data={
            "address": "AA:BB:CC:DD:EE:FF",
            "existing_mesh": True,
            "unicast_address": 256,
            "source_address": 0x7FFE,
            "app_key_index": 9,
        },
    )
    coordinator = integration.coordinator.SteinelCoordinator(
        types.SimpleNamespace(data={}), entry
    )
    coordinator.elements = [mesh.ElementComposition(256, {0x1300}, set())]
    coordinator._update_entry = Mock(
        side_effect=lambda values: entry.data.update(values)
    )
    coordinator._remove_entry_keys = Mock(
        side_effect=lambda *keys: [entry.data.pop(key, None) for key in keys]
    )
    publication = {"payload": bytes.fromhex("000100000000ff00000013")}

    async def reply(dst, opcode, parameters, expected, **kwargs):
        assert dst == 256 and expected == 0x8019
        assert kwargs["device_key"] is True
        if opcode == 0x03:
            assert entry.data.get("managed_light_publication")
            publication["payload"] = parameters
        else:
            assert opcode == 0x8018 and parameters == bytes.fromhex("00010013")
        status = b"\x00" + publication["payload"]
        assert kwargs["response_matcher"](status)
        return dst, status

    coordinator.node = types.SimpleNamespace(request=AsyncMock(side_effect=reply))
    return types.SimpleNamespace(
        coordinator=coordinator, entry=entry, publication=publication
    )


def enable(lamp):
    lamp.entry.options["direct_light_publication"] = True


def record(lamp):
    return lamp.coordinator.model_publications["0100_1300"]


def test_import_remains_read_only_by_default(lamp):
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    lamp.coordinator.node.request.assert_not_awaited()
    assert not lamp.coordinator.model_publications


def test_empty_target_uses_selected_appkey_and_saves_original_before_write(lamp):
    original = lamp.publication["payload"]
    enable(lamp)
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert lamp.publication["payload"] == bytes.fromhex("0001fe7f0900ff00000013")
    assert lamp.entry.data["managed_light_publication"]["original"] == original.hex()
    assert record(lamp)["verified"] and record(lamp)["updated"]
    assert record(lamp)["action"] == "configured_empty"


@pytest.mark.parametrize("target", [0xC000, 0x0123, 0x7FFE])
def test_nonempty_target_is_preserved_even_if_it_already_points_to_ha(lamp, target):
    enable(lamp)
    payload = bytearray(lamp.publication["payload"])
    payload[2:4] = target.to_bytes(2, "little")
    lamp.publication["payload"] = bytes(payload)
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert lamp.coordinator.node.request.await_count == 1
    assert lamp.publication["payload"] == payload
    assert "managed_light_publication" not in lamp.entry.data
    assert record(lamp)["action"] == "preserved_existing"


def test_reconnection_reads_but_does_not_rewrite_a_managed_target(lamp):
    enable(lamp)
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    lamp.coordinator.node.request.reset_mock()
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert lamp.coordinator.node.request.await_count == 1
    assert record(lamp)["action"] == "already_managed"


def test_disabling_restores_only_the_publication_created_by_this_entry(lamp):
    enable(lamp)
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    lamp.entry.options["direct_light_publication"] = False
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert lamp.publication["payload"][2:4] == b"\x00\x00"
    assert "managed_light_publication" not in lamp.entry.data
    assert record(lamp)["action"] == "restored_unassigned"


@pytest.mark.parametrize("disable", [False, True])
def test_external_change_is_preserved_and_ownership_is_relinquished(lamp, disable):
    enable(lamp)
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    changed = bytearray(lamp.publication["payload"])
    changed[7] = 0x4A  # Another client changed the publication period.
    lamp.publication["payload"] = bytes(changed)
    lamp.entry.options["direct_light_publication"] = not disable
    lamp.coordinator.node.request.reset_mock()
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert lamp.publication["payload"] == changed
    assert lamp.coordinator.node.request.await_count == 1
    assert "managed_light_publication" not in lamp.entry.data


def test_lost_set_ack_can_be_safely_undone_after_restart(lamp):
    enable(lamp)
    reply = lamp.coordinator.node.request.side_effect

    async def lose_ack(dst, opcode, *args, **kwargs):
        result = await reply(dst, opcode, *args, **kwargs)
        if opcode == 0x03:
            raise TimeoutError("ack lost")
        return result

    lamp.coordinator.node.request.side_effect = lose_ack
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert not record(lamp)["verified"]
    assert "managed_light_publication" in lamp.entry.data
    lamp.entry.options["direct_light_publication"] = False
    lamp.coordinator.node.request.side_effect = reply
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert record(lamp)["verified"] and record(lamp)["target"] == 0


@pytest.mark.parametrize("known,selected", [(None, None), (9, 8), (9, 4096)])
def test_unknown_or_wrong_appkey_is_never_guessed(lamp, known, selected):
    enable(lamp)
    lamp.entry.data.pop("app_key_index")
    if known is not None:
        lamp.entry.data["app_key_index"] = known
    if selected is not None:
        lamp.entry.options["publication_app_key_index"] = selected
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert lamp.coordinator.node.request.await_count == 1
    assert "error" in record(lamp)
    assert "managed_light_publication" not in lamp.entry.data


def test_old_entry_accepts_explicitly_supplied_original_appkey_index(lamp):
    enable(lamp)
    lamp.entry.data.pop("app_key_index")
    lamp.entry.options["publication_app_key_index"] = 291
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert record(lamp)["app_key_index"] == 291
    assert lamp.publication["payload"][4:6] == b"\x23\x01"


@pytest.mark.parametrize(
    "status",
    [
        b"\x00",
        b"\x00" + b"\xff" * 11,
        b"\x02" + bytes.fromhex("000100000000ff00000013"),
    ],
)
def test_invalid_get_never_causes_a_set(lamp, status):
    enable(lamp)
    lamp.coordinator.node.request.side_effect = None
    lamp.coordinator.node.request.return_value = (256, status)
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert lamp.coordinator.node.request.await_count == 1
    assert not record(lamp)["verified"]


@pytest.mark.parametrize("offset", [0, 3, 5, 7, 8, 9, 11])
def test_incomplete_or_wrong_set_ack_is_not_success(lamp, offset):
    enable(lamp)
    reply = lamp.coordinator.node.request.side_effect

    async def wrong_ack(dst, opcode, *args, **kwargs):
        src, status = await reply(dst, opcode, *args, **kwargs)
        if opcode == 0x03:
            bad = bytearray(status)
            bad[offset] ^= 1
            status = bytes(bad)
        return src, status

    lamp.coordinator.node.request.side_effect = wrong_ack
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert not record(lamp)["verified"]
    assert not record(lamp)["updated"]


@pytest.mark.parametrize("value", [None, -1, 4096, 1.5, True])
def test_options_require_the_imported_appkey_index(integration, value):
    flow = integration.flow.SteinelOptionsFlow()
    flow.config_entry = types.SimpleNamespace(data={"existing_mesh": True}, options={})
    result = asyncio.run(
        flow.async_step_init(
            {"direct_light_publication": True, "publication_app_key_index": value}
        )
    )
    assert result["errors"] == {
        "publication_app_key_index": "invalid_publication_app_key_index"
    }


def test_options_reuse_saved_import_index(integration):
    flow = integration.flow.SteinelOptionsFlow()
    flow.config_entry = types.SimpleNamespace(
        data={"existing_mesh": True, "app_key_index": 9}, options={}
    )
    result = asyncio.run(flow.async_step_init({"direct_light_publication": True}))
    assert result["data"]["publication_app_key_index"] == 9


@pytest.mark.parametrize("imported,bound", [(False, True), (True, False)])
def test_owned_or_unbound_models_are_not_configured(lamp, imported, bound):
    enable(lamp)
    lamp.entry.data["existing_mesh"] = imported
    if not bound:
        lamp.coordinator.elements[0].sig_models.clear()
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    lamp.coordinator.node.request.assert_not_awaited()


def test_wrong_get_source_prevents_write(lamp):
    enable(lamp)
    lamp.coordinator.node.request.side_effect = None
    lamp.coordinator.node.request.return_value = (
        257,
        b"\x00" + lamp.publication["payload"],
    )
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert lamp.coordinator.node.request.await_count == 1
    assert not record(lamp)["verified"]


def test_restore_accepts_normalized_fields_for_unassigned_address(lamp):
    enable(lamp)
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    reply = lamp.coordinator.node.request.side_effect

    async def normalized(dst, opcode, *args, **kwargs):
        src, status = await reply(dst, opcode, *args, **kwargs)
        if opcode == 0x03:
            data = bytearray(status)
            data[7] = 0xFF
            status = bytes(data)
        return src, status

    lamp.coordinator.node.request.side_effect = normalized
    lamp.entry.options["direct_light_publication"] = False
    asyncio.run(lamp.coordinator._async_setup_imported_light_publication())
    assert record(lamp)["verified"]
    assert "managed_light_publication" not in lamp.entry.data


def test_concurrent_checks_do_not_duplicate_writes_or_lose_ownership(lamp):
    enable(lamp)
    reply = lamp.coordinator.node.request.side_effect

    async def yielding(*args, **kwargs):
        await asyncio.sleep(0)
        return await reply(*args, **kwargs)

    lamp.coordinator.node.request.side_effect = yielding

    async def run():
        await asyncio.gather(
            *[
                lamp.coordinator._async_setup_imported_light_publication()
                for _ in range(2)
            ]
        )

    asyncio.run(run())
    assert (
        sum(c.args[1] == 0x03 for c in lamp.coordinator.node.request.await_args_list)
        == 1
    )
    assert record(lamp)["action"] == "already_managed"


def test_options_reject_a_different_known_import_index(integration):
    flow = integration.flow.SteinelOptionsFlow()
    flow.config_entry = types.SimpleNamespace(
        data={"existing_mesh": True, "app_key_index": 9}, options={}
    )
    result = asyncio.run(
        flow.async_step_init(
            {"direct_light_publication": True, "publication_app_key_index": 8}
        )
    )
    assert result["errors"] == {
        "publication_app_key_index": "invalid_publication_app_key_index"
    }

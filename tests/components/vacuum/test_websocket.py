"""Tests for vacuum websocket API."""

from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    MockEntity,
    MockModule,
    mock_integration,
    setup_test_component_platform,
)
from pytest_homeassistant.typing import WebSocketGenerator

from homeassistant.components.vacuum import (
    DOMAIN,
    Segment,
    StateVacuumEntity,
    VacuumActivity,
    VacuumEntityFeature,
)
from homeassistant.components.vacuum.const import DATA_COMPONENT
from homeassistant.components.websocket_api import ERR_NOT_FOUND, ERR_NOT_SUPPORTED
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from . import (
    MockVacuumWithCleanArea,
    help_async_setup_entry_init,
    help_async_unload_entry,
)


@pytest.mark.usefixtures("config_flow_fixture")
async def test_get_segments(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """Test vacuum/get_segments websocket command."""
    segments = [
        Segment(id="seg_1", name="Kitchen"),
        Segment(id="seg_2", name="Living Room"),
        Segment(id="seg_3", name="Bedroom", group="Upstairs"),
    ]
    entity = MockVacuumWithCleanArea(
        name="Testing",
        entity_id="vacuum.testing",
        segments=segments,
    )
    config_entry = MockConfigEntry(domain="test")
    config_entry.add_to_hass(hass)

    mock_integration(
        hass,
        MockModule(
            "test",
            async_setup_entry=help_async_setup_entry_init,
            async_unload_entry=help_async_unload_entry,
        ),
    )
    setup_test_component_platform(hass, DOMAIN, [entity], from_config_entry=True)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "vacuum/get_segments", "entity_id": entity.entity_id}
    )
    msg = await client.receive_json()
    assert msg["success"]
    assert msg["result"] == {"segments": [asdict(seg) for seg in segments]}


async def test_get_segments_entity_not_found(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """Test vacuum/get_segments with unknown entity."""
    assert await async_setup_component(hass, DOMAIN, {})

    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "vacuum/get_segments", "entity_id": "vacuum.unknown"}
    )
    msg = await client.receive_json()
    assert not msg["success"]
    assert msg["error"]["code"] == ERR_NOT_FOUND


@pytest.mark.usefixtures("config_flow_fixture")
async def test_get_segments_not_supported(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """Test vacuum/get_segments with entity not supporting CLEAN_AREA."""

    class MockVacuumNoCleanArea(MockEntity, StateVacuumEntity):
        _attr_supported_features = VacuumEntityFeature.STATE | VacuumEntityFeature.START
        _attr_activity = VacuumActivity.DOCKED

    entity = MockVacuumNoCleanArea(name="Testing", entity_id="vacuum.testing")
    config_entry = MockConfigEntry(domain="test")
    config_entry.add_to_hass(hass)

    mock_integration(
        hass,
        MockModule(
            "test",
            async_setup_entry=help_async_setup_entry_init,
            async_unload_entry=help_async_unload_entry,
        ),
    )
    setup_test_component_platform(hass, DOMAIN, [entity], from_config_entry=True)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "vacuum/get_segments", "entity_id": entity.entity_id}
    )
    msg = await client.receive_json()
    assert not msg["success"]
    assert msg["error"]["code"] == ERR_NOT_SUPPORTED


async def test_set_room_settings_validates_revision_and_mapping(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject stale revisions and room mappings before calling the integration."""
    assert await async_setup_component(hass, DOMAIN, {})
    profile = {
        "name": "Kitchen",
        "revision": "current",
        "settings": {
            "passes": {"value": 1, "writable": True, "minimum": 1, "maximum": 3}
        },
    }
    updated = {
        **profile,
        "revision": "updated",
        "settings": {"passes": {**profile["settings"]["passes"], "value": 2}},
    }
    entity = SimpleNamespace(
        available=True,
        supported_features=VacuumEntityFeature.ROOM_SETTINGS,
        registry_entry=SimpleNamespace(
            options={DOMAIN: {"area_mapping": {"kitchen": ["1"]}}}
        ),
        async_get_room_settings=AsyncMock(return_value={"1": profile}),
        async_set_room_settings=AsyncMock(return_value=updated),
    )
    monkeypatch.setattr(hass.data[DATA_COMPONENT], "get_entity", lambda _: entity)
    client = await hass_ws_client(hass)
    request = {
        "type": "vacuum/set_room_settings",
        "entity_id": "vacuum.testing",
        "scope": "saved",
        "segment_id": "1",
        "area_id": "kitchen",
        "revision": "current",
        "settings": {"passes": 2},
    }
    for change, error in (
        ({"revision": "stale"}, "conflict"),
        ({"area_id": "living_room"}, "conflict"),
        ({"settings": {"passes": 4}}, "invalid_format"),
    ):
        await client.send_json_auto_id(request | change)
        assert (await client.receive_json())["error"]["code"] == error
    entity.async_set_room_settings.assert_not_awaited()
    await client.send_json_auto_id(request)
    assert (await client.receive_json())["result"] == updated
    entity.async_set_room_settings.assert_awaited_once_with(
        "saved", "1", "kitchen", "current", {"passes": 2}
    )

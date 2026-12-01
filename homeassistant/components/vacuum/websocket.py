"""Websocket commands for the Vacuum integration."""

from collections.abc import Mapping
from typing import Any

import probatio

from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import ERR_NOT_FOUND, ERR_NOT_SUPPORTED
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar, entity_registry as er
import homeassistant.helpers.config_validation as cv

from .const import DATA_COMPONENT, DOMAIN, VacuumEntityFeature
from .entity import StateVacuumEntity
from .room_settings import RoomSetting, RoomSettingValue


def _accepts_room_setting(setting: RoomSetting | None, value: RoomSettingValue) -> bool:
    """Check whether a room setting accepts the proposed value."""
    if setting is None or not setting["writable"] or isinstance(value, bool):
        return False
    if isinstance(value, int) and abs(value) > 2**53 - 1:
        return False
    if "options" in setting:
        return (
            "minimum" not in setting
            and "maximum" not in setting
            and any(value == option["value"] for option in setting["options"])
        )
    return (
        isinstance(value, int)
        and not isinstance(setting["value"], str)
        and ("minimum" not in setting or value >= setting["minimum"])
        and ("maximum" not in setting or value <= setting["maximum"])
    )


@callback
def async_register_websocket_handlers(hass: HomeAssistant) -> None:
    """Register websocket commands."""
    websocket_api.async_register_command(hass, handle_get_segments)
    websocket_api.async_register_command(hass, handle_get_room_settings)
    websocket_api.async_register_command(hass, handle_set_room_settings)


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        probatio.Required("type"): "vacuum/get_segments",
        probatio.Required("entity_id"): cv.strict_entity_id,
    }
)
@websocket_api.async_response
async def handle_get_segments(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Get segments for a vacuum."""
    entity_id = msg["entity_id"]
    entity = hass.data[DATA_COMPONENT].get_entity(entity_id)
    if entity is None:
        connection.send_error(msg["id"], ERR_NOT_FOUND, f"Entity {entity_id} not found")
        return

    if VacuumEntityFeature.CLEAN_AREA not in entity.supported_features:
        connection.send_error(
            msg["id"], ERR_NOT_SUPPORTED, f"Entity {entity_id} not supported"
        )
        return

    segments = await entity.async_get_segments()

    connection.send_result(msg["id"], {"segments": segments})


_ROOM_SETTINGS_SCHEMA = {
    probatio.Required("entity_id"): cv.strict_entity_id,
    probatio.Required("registry_entry_id"): cv.string,
}


def _room_settings_entity(
    hass: HomeAssistant, msg: dict[str, Any]
) -> StateVacuumEntity:
    """Resolve and check the vacuum addressed by a room settings editor."""
    entity = hass.data[DATA_COMPONENT].get_entity(msg["entity_id"])
    if entity is None:
        raise HomeAssistantError("Vacuum entity not found")
    if VacuumEntityFeature.ROOM_SETTINGS not in entity.supported_features:
        raise HomeAssistantError("Room settings not supported")
    if not entity.available:
        raise HomeAssistantError("Vacuum unavailable")
    if (
        entity.registry_entry is None
        or entity.registry_entry.id != msg["registry_entry_id"]
    ):
        raise HomeAssistantError("Vacuum entity changed")
    return entity


@websocket_api.require_admin
@websocket_api.websocket_command(
    {probatio.Required("type"): "vacuum/get_room_settings", **_ROOM_SETTINGS_SCHEMA}
)
@websocket_api.async_response
async def handle_get_room_settings(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return saved room settings for a vacuum."""
    entity = _room_settings_entity(hass, msg)
    async with entity.room_settings_lock:
        result = await entity.async_request_call(entity.async_get_room_settings())
    connection.send_result(msg["id"], result)


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        probatio.Required("type"): "vacuum/set_room_settings",
        **_ROOM_SETTINGS_SCHEMA,
        probatio.Required("segment_id"): cv.string,
        probatio.Required("area_id"): cv.string,
        probatio.Required("revision"): cv.string,
        probatio.Required("settings"): {cv.string: probatio.Any(str, int)},
    }
)
@websocket_api.async_response
async def handle_set_room_settings(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Save a validated update for one vacuum segment."""
    entity = _room_settings_entity(hass, msg)
    segment_id = msg["segment_id"]
    area_id = msg["area_id"]

    async def save() -> None:
        profile = (await entity.async_get_room_settings()).get(segment_id)
        entry = er.async_get(hass).async_get(msg["entity_id"])
        if (
            _room_settings_entity(hass, msg) is not entity
            or entry is None
            or entry.id != msg["registry_entry_id"]
        ):
            raise HomeAssistantError("Vacuum entity changed")
        mapping = entry.options.get(DOMAIN, {}).get("area_mapping")
        segments = mapping.get(area_id) if isinstance(mapping, Mapping) else None
        if (
            not isinstance(segments, list)
            or segment_id not in segments
            or ar.async_get(hass).async_get_area(area_id) is None
        ):
            raise HomeAssistantError("Room mapping changed. Reload and try again.")
        if profile is None or profile["revision"] != msg["revision"]:
            raise HomeAssistantError("Room settings changed. Reload and try again.")

        changes = msg["settings"]
        if not changes or any(
            not _accepts_room_setting(profile["settings"].get(key), value)
            for key, value in changes.items()
        ):
            connection.send_error(
                msg["id"], "invalid_format", "Invalid or unavailable room setting"
            )
            return
        result = await entity.async_set_room_settings(
            segment_id, area_id, msg["revision"], changes
        )
        connection.send_result(msg["id"], result)

    async with entity.room_settings_lock:
        await entity.async_request_call(save())

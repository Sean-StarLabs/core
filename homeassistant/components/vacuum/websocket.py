"""Websocket commands for the Vacuum integration."""

from typing import Any, cast

import probatio

from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import ERR_NOT_FOUND, ERR_NOT_SUPPORTED
from homeassistant.core import HomeAssistant, callback
import homeassistant.helpers.config_validation as cv

from .const import DATA_COMPONENT, DOMAIN, VacuumEntityFeature
from .room_settings import RoomSetting, RoomSettingScope, RoomSettingValue


def _accepts_room_setting(setting: RoomSetting | None, value: RoomSettingValue) -> bool:
    """Check whether a room setting accepts the proposed value."""
    if setting is None or not setting["writable"] or isinstance(value, bool):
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

    if not entity.supported_features & (
        VacuumEntityFeature.CLEAN_AREA | VacuumEntityFeature.ROOM_SETTINGS
    ):
        connection.send_error(
            msg["id"], ERR_NOT_SUPPORTED, f"Entity {entity_id} not supported"
        )
        return

    segments = await entity.async_get_segments()

    connection.send_result(msg["id"], {"segments": segments})


_ROOM_SETTINGS_SCHEMA = {
    probatio.Required("entity_id"): cv.strict_entity_id,
    probatio.Required("scope"): probatio.In(("saved", "runtime")),
}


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
    """Return room settings for a vacuum."""
    entity = hass.data[DATA_COMPONENT].get_entity(msg["entity_id"])
    if entity is None:
        connection.send_error(msg["id"], ERR_NOT_FOUND, "Vacuum entity not found")
        return
    if VacuumEntityFeature.ROOM_SETTINGS not in entity.supported_features:
        connection.send_error(
            msg["id"], ERR_NOT_SUPPORTED, "Room settings not supported"
        )
        return
    if not entity.available:
        connection.send_error(msg["id"], ERR_NOT_SUPPORTED, "Vacuum unavailable")
        return

    result = await entity.async_get_room_settings(cast(RoomSettingScope, msg["scope"]))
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
    entity = hass.data[DATA_COMPONENT].get_entity(msg["entity_id"])
    if entity is None:
        connection.send_error(msg["id"], ERR_NOT_FOUND, "Vacuum entity not found")
        return
    if VacuumEntityFeature.ROOM_SETTINGS not in entity.supported_features:
        connection.send_error(
            msg["id"], ERR_NOT_SUPPORTED, "Room settings not supported"
        )
        return
    if not entity.available:
        connection.send_error(msg["id"], ERR_NOT_SUPPORTED, "Vacuum unavailable")
        return

    scope = cast(RoomSettingScope, msg["scope"])
    profile = (await entity.async_get_room_settings(scope)).get(msg["segment_id"])
    if profile is None:
        connection.send_error(
            msg["id"], ERR_NOT_SUPPORTED, "Room settings not available"
        )
        return
    if profile["revision"] != msg["revision"]:
        connection.send_error(
            msg["id"], "conflict", "Room settings changed. Reload and try again."
        )
        return

    entry = entity.registry_entry
    mapping = entry.options.get(DOMAIN, {}).get("area_mapping", {}) if entry else {}
    if msg["segment_id"] not in mapping.get(msg["area_id"], ()):
        connection.send_error(
            msg["id"], "conflict", "Room mapping changed. Reload and try again."
        )
        return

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
        scope, msg["segment_id"], msg["area_id"], msg["revision"], changes
    )
    connection.send_result(msg["id"], result)

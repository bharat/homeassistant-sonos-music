"""
WebSocket commands for Sonos Music.

Every command needs an authenticated user (Home Assistant's WebSocket API
only dispatches commands on an authenticated connection) but not an admin.
All soco calls run in the executor.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from soco.exceptions import MusicServiceAuthException

from .client import SERVICE_ERRORS, SonosMusicClient, play
from .const import (
    DEFAULT_COUNT,
    DOMAIN,
    ERR_AUTH_FAILED,
    ERR_INVALID_CATEGORY,
    ERR_NOT_FOUND,
    ERR_NOT_LOADED,
    ERR_PLAY_FAILED,
    ERR_PLAYER_NOT_FOUND,
    ERR_SERVICE_ERROR,
    ITEM_TYPE_TRACK,
    MAX_COUNT,
    MODE_PLAY_NOW,
    PLAY_MODES,
    ROOT_ITEM_ID,
)
from .player import PlayerNotFoundError, async_resolve_soco

if TYPE_CHECKING:
    from homeassistant.components.websocket_api import ActiveConnection

_LOGGER = logging.getLogger(__name__)

_PAGING = {
    vol.Optional("index", default=0): vol.All(int, vol.Range(min=0)),
    vol.Optional("count", default=DEFAULT_COUNT): vol.All(
        int, vol.Range(min=1, max=MAX_COUNT)
    ),
}


@callback
def async_register_commands(hass: HomeAssistant) -> None:
    """Register the WebSocket commands."""
    websocket_api.async_register_command(hass, ws_info)
    websocket_api.async_register_command(hass, ws_search)
    websocket_api.async_register_command(hass, ws_browse)
    websocket_api.async_register_command(hass, ws_play)


@callback
def _async_get_client(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> SonosMusicClient | None:
    """Return the client of the entry in a message, or send an error."""
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(
            msg["id"], ERR_NOT_FOUND, f"No Sonos Music entry {msg['entry_id']}"
        )
        return None
    if entry.state is not ConfigEntryState.LOADED:
        connection.send_error(
            msg["id"], ERR_NOT_LOADED, f"Sonos Music entry {entry.title} is not loaded"
        )
        return None
    return entry.runtime_data


@callback
def _async_send_service_error(
    connection: ActiveConnection, msg: dict[str, Any], err: Exception
) -> None:
    """Translate a soco or transport error into a WebSocket error."""
    if isinstance(err, MusicServiceAuthException):
        connection.send_error(
            msg["id"],
            ERR_AUTH_FAILED,
            f"The music service rejected the stored login. Link it again. ({err})",
        )
        return
    _LOGGER.debug("Music service call failed", exc_info=err)
    connection.send_error(msg["id"], ERR_SERVICE_ERROR, f"{type(err).__name__}: {err}")


@websocket_api.websocket_command(
    {vol.Required("type"): "sonos_music/info", vol.Required("entry_id"): str}
)
@websocket_api.async_response
async def ws_info(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the linked service, its search categories and the link status."""
    if (client := _async_get_client(hass, connection, msg)) is None:
        return
    try:
        categories = await hass.async_add_executor_job(client.search_categories)
    except SERVICE_ERRORS as err:
        _LOGGER.debug("Could not fetch search categories", exc_info=err)
        categories = []
    linked = client.linked
    connection.send_result(
        msg["id"],
        {
            "entry_id": msg["entry_id"],
            "service_name": client.service.service_name,
            "service_id": str(client.service.service_id),
            "service_type": str(client.service.service_type),
            "auth_type": client.service.auth_type,
            "sn": client.sn,
            "linked": linked,
            "link_status": "linked" if linked else "not_linked",
            "search_categories": categories,
            "play_modes": list(PLAY_MODES),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "sonos_music/search",
        vol.Required("entry_id"): str,
        vol.Required("query"): str,
        vol.Optional("category", default="tracks"): str,
        **_PAGING,
    }
)
@websocket_api.async_response
async def ws_search(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Search the music service."""
    if (client := _async_get_client(hass, connection, msg)) is None:
        return
    category = msg["category"]
    try:
        categories = await hass.async_add_executor_job(client.search_categories)
        if category not in categories:
            connection.send_error(
                msg["id"],
                ERR_INVALID_CATEGORY,
                f"Unknown category {category}. Available: {', '.join(categories)}",
            )
            return
        items = await hass.async_add_executor_job(
            client.search, category, msg["query"], msg["index"], msg["count"]
        )
    except SERVICE_ERRORS as err:
        _async_send_service_error(connection, msg, err)
        return
    connection.send_result(
        msg["id"],
        {
            "category": category,
            "query": msg["query"],
            "index": msg["index"],
            "count": len(items),
            "items": items,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "sonos_music/browse",
        vol.Required("entry_id"): str,
        vol.Optional("item_id", default=ROOT_ITEM_ID): str,
        **_PAGING,
    }
)
@websocket_api.async_response
async def ws_browse(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Browse a container of the music service, by default its root."""
    if (client := _async_get_client(hass, connection, msg)) is None:
        return
    try:
        items = await hass.async_add_executor_job(
            client.browse, msg["item_id"], msg["index"], msg["count"]
        )
    except SERVICE_ERRORS as err:
        _async_send_service_error(connection, msg, err)
        return
    connection.send_result(
        msg["id"],
        {
            "item_id": msg["item_id"],
            "index": msg["index"],
            "count": len(items),
            "items": items,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "sonos_music/play",
        vol.Required("entry_id"): str,
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("item_id"): str,
        vol.Optional("item_type", default=ITEM_TYPE_TRACK): str,
        vol.Inclusive("uri", "didl"): str,
        vol.Inclusive("metadata", "didl"): str,
        vol.Optional("mode", default=MODE_PLAY_NOW): vol.In(PLAY_MODES),
    }
)
@websocket_api.async_response
async def ws_play(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Play or enqueue an item on a Sonos media player. Never changes volume."""
    if (client := _async_get_client(hass, connection, msg)) is None:
        return
    try:
        soco = async_resolve_soco(hass, msg["entity_id"])
    except PlayerNotFoundError as err:
        connection.send_error(msg["id"], ERR_PLAYER_NOT_FOUND, str(err))
        return
    # The card normally passes back the uri and metadata it got from search
    # or browse. Without them, both are rebuilt from the item id and type.
    uri = msg.get("uri") or client.uri_for(msg["item_id"], msg["item_type"])
    metadata = msg.get("metadata") or client.metadata_for(
        msg["item_id"], msg["item_type"]
    )
    try:
        result = await hass.async_add_executor_job(
            play, soco, uri, metadata, msg["mode"]
        )
    except SERVICE_ERRORS as err:
        _LOGGER.debug("Play failed", exc_info=err)
        connection.send_error(
            msg["id"], ERR_PLAY_FAILED, f"{type(err).__name__}: {err}"
        )
        return
    connection.send_result(
        msg["id"],
        {
            "entity_id": msg["entity_id"],
            "item_id": msg["item_id"],
            "mode": msg["mode"],
            **result,
        },
    )

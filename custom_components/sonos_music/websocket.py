"""
WebSocket commands for Sonos Music.

Every command needs an authenticated user (Home Assistant's WebSocket API
only dispatches commands on an authenticated connection) but not an admin.
SoundCloud calls are async; all soco calls run in the executor.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv

from .api import (
    InvalidItemError,
    SoundCloudAuthError,
    SoundCloudError,
    numeric_id,
    parse_item_id,
    track_artist,
    unplayable_reason,
)
from .client import SPEAKER_ERRORS, play
from .const import (
    CATEGORY_TRACKS,
    CONF_PERMALINK_URL,
    CONF_USER_ID,
    CONF_USERNAME,
    DEFAULT_LIMIT,
    DOMAIN,
    ERR_AUTH_FAILED,
    ERR_INVALID_ITEM,
    ERR_NOT_FOUND,
    ERR_NOT_LOADED,
    ERR_NOT_PLAYABLE,
    ERR_PLAY_FAILED,
    ERR_PLAYER_NOT_FOUND,
    ERR_SERVICE_ERROR,
    ITEM_TYPE_PLAYLIST,
    ITEM_TYPE_TRACK,
    MAX_LIMIT,
    MAX_PLAYLIST_TRACKS,
    MODE_PLAY_NOW,
    PLAY_MODES,
    ROOT_ITEM_ID,
    SEARCH_CATEGORIES,
    SERVICE_NAME,
)
from .metadata import PlayableTrack, playable_track
from .player import PlayerNotFoundError, async_resolve_soco

if TYPE_CHECKING:
    from homeassistant.components.websocket_api import ActiveConnection

    from . import SonosMusicData

_LOGGER = logging.getLogger(__name__)

_LIMIT = {
    vol.Optional("limit", default=DEFAULT_LIMIT): vol.All(
        int, vol.Range(min=1, max=MAX_LIMIT)
    ),
    vol.Optional("next_href"): str,
}


@callback
def async_register_commands(hass: HomeAssistant) -> None:
    """Register the WebSocket commands."""
    websocket_api.async_register_command(hass, ws_info)
    websocket_api.async_register_command(hass, ws_search)
    websocket_api.async_register_command(hass, ws_browse)
    websocket_api.async_register_command(hass, ws_play)


@callback
def _async_get_data(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> SonosMusicData | None:
    """Return the runtime data of the entry in a message, or send an error."""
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
def _async_send_api_error(
    connection: ActiveConnection, msg: dict[str, Any], err: SoundCloudError
) -> None:
    """Translate a SoundCloud error into a WebSocket error."""
    if isinstance(err, SoundCloudAuthError):
        code = ERR_AUTH_FAILED
    elif isinstance(err, InvalidItemError):
        code = ERR_INVALID_ITEM
    else:
        code = ERR_SERVICE_ERROR
        _LOGGER.debug("SoundCloud call failed", exc_info=err)
    connection.send_error(msg["id"], code, str(err))


@websocket_api.websocket_command(
    {vol.Required("type"): "sonos_music/info", vol.Required("entry_id"): str}
)
@callback
def ws_info(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return who is signed in and how playback is addressed. No network I/O."""
    if (data := _async_get_data(hass, connection, msg)) is None:
        return
    entry_data = data.entry.data
    connection.send_result(
        msg["id"],
        {
            "entry_id": msg["entry_id"],
            "service_name": SERVICE_NAME,
            "user": {
                "id": entry_data.get(CONF_USER_ID),
                "username": entry_data.get(CONF_USERNAME),
                "permalink_url": entry_data.get(CONF_PERMALINK_URL),
            },
            "sn": data.sn,
            "sn_source": data.sn_source,
            "account_id": data.account_id,
            "account_id_source": data.account_id_source,
            "categories": list(SEARCH_CATEGORIES),
            "play_modes": list(PLAY_MODES),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "sonos_music/search",
        vol.Required("entry_id"): str,
        vol.Required("query"): str,
        vol.Optional("category", default=CATEGORY_TRACKS): vol.In(SEARCH_CATEGORIES),
        vol.Optional("offset", default=0): vol.All(int, vol.Range(min=0)),
        **_LIMIT,
    }
)
@websocket_api.async_response
async def ws_search(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Search SoundCloud for tracks, playlists or users."""
    if (data := _async_get_data(hass, connection, msg)) is None:
        return
    try:
        page = await data.api.async_search(
            msg["category"],
            msg["query"],
            msg["limit"],
            msg["offset"],
            msg.get("next_href"),
        )
    except SoundCloudError as err:
        _async_send_api_error(connection, msg, err)
        return
    connection.send_result(
        msg["id"],
        {
            "category": msg["category"],
            "query": msg["query"],
            "count": len(page.items),
            "items": page.items,
            "next_href": page.next_href,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "sonos_music/browse",
        vol.Required("entry_id"): str,
        vol.Optional("item_id", default=ROOT_ITEM_ID): str,
        **_LIMIT,
    }
)
@websocket_api.async_response
async def ws_browse(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Browse the signed-in user's library, a playlist or a user's tracks."""
    if (data := _async_get_data(hass, connection, msg)) is None:
        return
    try:
        page = await data.api.async_browse(
            msg["item_id"], msg["limit"], msg.get("next_href")
        )
    except SoundCloudError as err:
        _async_send_api_error(connection, msg, err)
        return
    connection.send_result(
        msg["id"],
        {
            "item_id": msg["item_id"],
            "count": len(page.items),
            "items": page.items,
            "next_href": page.next_href,
        },
    )


def _playable(
    data: SonosMusicData, raw: dict[str, Any], track_id: str
) -> PlayableTrack:
    """Return the URI and metadata of an API track for this household."""
    title = raw.get("title")
    return playable_track(
        track_id,
        title if isinstance(title, str) else None,
        track_artist(raw),
        data.sn,
        data.account_id,
    )


async def _async_tracks_to_play(
    data: SonosMusicData, item_id: str
) -> tuple[list[PlayableTrack], int, bool]:
    """
    Resolve an item id to the tracks to enqueue.

    Returns the playable tracks, how many were left out because they cannot
    be played in full, and whether a playlist was cut off at the cap.
    """
    kind, numeric = parse_item_id(item_id, ITEM_TYPE_TRACK, ITEM_TYPE_PLAYLIST)
    if kind == ITEM_TYPE_TRACK:
        raw = await data.api.async_track(numeric)
        if unplayable_reason(raw) is not None:
            return [], 1, False
        return [_playable(data, raw, numeric)], 0, False

    raws, truncated = await data.api.async_playlist_tracks(numeric, MAX_PLAYLIST_TRACKS)
    tracks: list[PlayableTrack] = []
    for raw in raws:
        track_id = numeric_id(raw, "tracks")
        if track_id is not None and unplayable_reason(raw) is None:
            tracks.append(_playable(data, raw, track_id))
    return tracks, len(raws) - len(tracks), truncated


@websocket_api.websocket_command(
    {
        vol.Required("type"): "sonos_music/play",
        vol.Required("entry_id"): str,
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("item_id"): str,
        vol.Optional("mode", default=MODE_PLAY_NOW): vol.In(PLAY_MODES),
    }
)
@websocket_api.async_response
async def ws_play(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Play or enqueue a track or playlist on a Sonos player. No volume change."""
    if (data := _async_get_data(hass, connection, msg)) is None:
        return
    try:
        soco = async_resolve_soco(hass, msg["entity_id"])
    except PlayerNotFoundError as err:
        connection.send_error(msg["id"], ERR_PLAYER_NOT_FOUND, str(err))
        return
    try:
        tracks, skipped, truncated = await _async_tracks_to_play(data, msg["item_id"])
    except SoundCloudError as err:
        _async_send_api_error(connection, msg, err)
        return
    if not tracks:
        connection.send_error(
            msg["id"],
            ERR_NOT_PLAYABLE,
            f"{msg['item_id']} has nothing this SoundCloud account can play in full",
        )
        return
    try:
        result = await hass.async_add_executor_job(play, soco, tracks, msg["mode"])
    except SPEAKER_ERRORS as err:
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
            "queue_position": result["queue_position"],
            "queued": result["queued"],
            "skipped": skipped + len(result["failed"]),
            "truncated": truncated,
        },
    )

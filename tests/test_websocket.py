"""Tests for the Sonos Music WebSocket commands."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from soco.exceptions import (
    MusicServiceAuthException,
    MusicServiceException,
    SoCoUPnPException,
)

from custom_components.sonos_music.const import PLAY_MODES

from .conftest import HOST, PLAYER_ENTITY_ID, SERVICE_ID, SERVICE_TYPE

DESC = f"SA_RINCON{SERVICE_TYPE}_X_#Svc{SERVICE_TYPE}-0-Token"
TRACK_URI = "soco://0ffffffftrack%253A111?sid=160&sn=25"
PLAYLIST_URI = "x-rincon-cpcontainer:0fffffffplaylist%3A9"


async def _call(hass, hass_ws_client, msg_type, **params):
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"sonos_music/{msg_type}", **params})
    return await client.receive_json()


def _volume_calls(*mocks):
    return [
        str(call)
        for mock in mocks
        for call in mock.mock_calls
        if "volume" in str(call).lower() or "mute" in str(call).lower()
    ]


async def test_info(hass, hass_ws_client, loaded_entry, smapi):
    """Info reports the service, its search categories and the link status."""
    response = await _call(hass, hass_ws_client, "info", entry_id=loaded_entry.entry_id)
    assert response["success"]
    assert response["result"] == {
        "entry_id": loaded_entry.entry_id,
        "service_name": "SoundCloud",
        "service_id": SERVICE_ID,
        "service_type": SERVICE_TYPE,
        "auth_type": "AppLink",
        "sn": 25,
        "linked": True,
        "link_status": "linked",
        "search_categories": ["tracks", "artists", "playlists", "albums"],
        "play_modes": list(PLAY_MODES),
    }


async def test_info_not_linked(hass, hass_ws_client, config_entry):
    """Without a stored token the link status says so."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    response = await _call(hass, hass_ws_client, "info", entry_id=config_entry.entry_id)
    assert response["result"]["linked"] is False
    assert response["result"]["link_status"] == "not_linked"


async def test_info_survives_category_fetch_failure(hass, hass_ws_client, loaded_entry):
    """Info still answers when the presentation map cannot be fetched."""
    with patch(
        "soco.music_services.music_service.requests.get",
        side_effect=OSError("offline"),
    ):
        response = await _call(
            hass, hass_ws_client, "info", entry_id=loaded_entry.entry_id
        )
    assert response["success"]
    assert response["result"]["search_categories"] == []


async def test_commands_work_for_non_admin_users(
    hass, hass_ws_client, hass_read_only_access_token, loaded_entry
):
    """The commands need a signed-in user, not an admin."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id(
        {"type": "sonos_music/info", "entry_id": loaded_entry.entry_id}
    )
    response = await client.receive_json()
    assert response["success"]


async def test_search(hass, hass_ws_client, loaded_entry, smapi):
    """Search returns the stable item shape, tracks and collections alike."""
    response = await _call(
        hass,
        hass_ws_client,
        "search",
        entry_id=loaded_entry.entry_id,
        query="daft punk",
        category="tracks",
    )
    assert response["success"]
    result = response["result"]
    assert result["category"] == "tracks"
    assert result["query"] == "daft punk"
    assert result["index"] == 0
    assert result["count"] == 2

    # soco lists collections before single items.
    playlist, track = result["items"]
    assert {k: v for k, v in track.items() if k != "metadata"} == {
        "id": "track:111",
        "title": "Song One",
        "artist": "Artist A",
        "album": "Album A",
        "album_art_uri": "https://img.example/1.jpg",
        "duration": 200,
        "item_type": "track",
        "can_play": True,
        "can_browse": False,
        "uri": TRACK_URI,
    }
    assert f">{DESC}</desc>" in track["metadata"]
    assert 'id="0ffffffftrack%3A111"' in track["metadata"]
    assert {k: v for k, v in playlist.items() if k != "metadata"} == {
        "id": "playlist:9",
        "title": "Mix",
        "artist": "DJ B",
        "album": None,
        "album_art_uri": "https://img.example/p.jpg",
        "duration": None,
        "item_type": "playlist",
        "can_play": True,
        "can_browse": True,
        "uri": PLAYLIST_URI,
    }

    assert smapi.calls == [
        (
            "search",
            {"id": "search:tracks", "term": "daft punk", "index": 0, "count": 50},
        )
    ]
    # The blocking soco call ran in the executor.
    assert smapi.on_event_loop == [False]


async def test_search_paging_and_default_category(
    hass, hass_ws_client, loaded_entry, smapi
):
    """Index and count are passed through; the category defaults to tracks."""
    response = await _call(
        hass,
        hass_ws_client,
        "search",
        entry_id=loaded_entry.entry_id,
        query="x",
        index=50,
        count=10,
    )
    assert response["success"]
    assert smapi.calls[-1] == (
        "search",
        {"id": "search:tracks", "term": "x", "index": 50, "count": 10},
    )


async def test_search_invalid_category(hass, hass_ws_client, loaded_entry, smapi):
    """A category the service does not have is rejected before any search."""
    response = await _call(
        hass,
        hass_ws_client,
        "search",
        entry_id=loaded_entry.entry_id,
        query="x",
        category="podcasts",
    )
    assert not response["success"]
    assert response["error"]["code"] == "invalid_category"
    assert "tracks, artists, playlists, albums" in response["error"]["message"]
    assert smapi.calls == []


async def test_search_auth_error(hass, hass_ws_client, loaded_entry, smapi):
    """An expired or rejected token is reported as auth_failed."""
    smapi.errors["search"] = MusicServiceAuthException("token expired")
    response = await _call(
        hass, hass_ws_client, "search", entry_id=loaded_entry.entry_id, query="x"
    )
    assert not response["success"]
    assert response["error"]["code"] == "auth_failed"
    assert "Link it again" in response["error"]["message"]


@pytest.mark.parametrize(
    "error",
    [MusicServiceException("boom"), OSError("timed out"), KeyError("searchResult")],
)
async def test_search_service_error(hass, hass_ws_client, loaded_entry, smapi, error):
    """Service, transport and parse errors are reported as service_error."""
    smapi.errors["search"] = error
    response = await _call(
        hass, hass_ws_client, "search", entry_id=loaded_entry.entry_id, query="x"
    )
    assert not response["success"]
    assert response["error"]["code"] == "service_error"


async def test_browse_root_by_default(hass, hass_ws_client, loaded_entry, smapi):
    """Browse lists the root container when no item id is given."""
    response = await _call(
        hass, hass_ws_client, "browse", entry_id=loaded_entry.entry_id
    )
    assert response["success"]
    result = response["result"]
    assert result["item_id"] == "root"
    assert result["count"] == 2
    likes, playlist = result["items"]
    assert likes["id"] == "likes"
    assert likes["title"] == "Likes"
    assert likes["item_type"] == "container"
    assert likes["can_play"] is False
    assert likes["can_browse"] is True
    assert likes["artist"] is None
    assert playlist["can_play"] is True

    assert smapi.calls == [
        ("getMetadata", {"id": "root", "index": 0, "count": 50, "recursive": 0})
    ]
    assert smapi.on_event_loop == [False]


async def test_browse_item(hass, hass_ws_client, loaded_entry, smapi):
    """Browse passes the item id and paging to the service."""
    response = await _call(
        hass,
        hass_ws_client,
        "browse",
        entry_id=loaded_entry.entry_id,
        item_id="likes",
        index=100,
        count=25,
    )
    assert response["success"]
    assert response["result"]["item_id"] == "likes"
    assert smapi.calls[-1][1] == {
        "id": "likes",
        "index": 100,
        "count": 25,
        "recursive": 0,
    }


async def test_browse_auth_error(hass, hass_ws_client, loaded_entry, smapi):
    """Browse reports a rejected token as auth_failed."""
    smapi.errors["getMetadata"] = MusicServiceAuthException("not linked")
    response = await _call(
        hass, hass_ws_client, "browse", entry_id=loaded_entry.entry_id
    )
    assert response["error"]["code"] == "auth_failed"


@pytest.mark.parametrize("command", ["info", "search", "browse", "play"])
async def test_unknown_entry(hass, hass_ws_client, loaded_entry, command):
    """Every command rejects an entry id that is not a Sonos Music entry."""
    params = {
        "info": {},
        "search": {"query": "x"},
        "browse": {},
        "play": {"entity_id": PLAYER_ENTITY_ID, "item_id": "track:111"},
    }[command]
    response = await _call(hass, hass_ws_client, command, entry_id="nope", **params)
    assert not response["success"]
    assert response["error"]["code"] == "not_found"


async def test_entry_not_loaded(hass, hass_ws_client, loaded_entry):
    """A command on an unloaded entry is rejected."""
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    response = await _call(hass, hass_ws_client, "info", entry_id=loaded_entry.entry_id)
    assert response["error"]["code"] == "not_loaded"


@pytest.mark.parametrize(
    ("mode", "position", "as_next", "plays_index"),
    [
        ("play_now", 4, 1, 3),
        ("play_next", 4, 1, None),
        ("add_to_queue", 0, 0, None),
    ],
)
async def test_play_modes(
    hass,
    hass_ws_client,
    loaded_entry,
    sonos_player,
    speaker,
    coordinator,
    mode,
    position,
    as_next,
    plays_index,
):
    """Each mode enqueues at the right place, on the group coordinator."""
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
        uri="uri-from-search",
        metadata="<DIDL-Lite>from search</DIDL-Lite>",
        mode=mode,
    )
    assert response["success"]
    queue_position = position or 11
    assert response["result"] == {
        "entity_id": PLAYER_ENTITY_ID,
        "item_id": "track:111",
        "mode": mode,
        "queue_position": queue_position,
    }

    coordinator.avTransport.AddURIToQueue.assert_called_once_with(
        [
            ("InstanceID", 0),
            ("EnqueuedURI", "uri-from-search"),
            ("EnqueuedURIMetaData", "<DIDL-Lite>from search</DIDL-Lite>"),
            ("DesiredFirstTrackNumberEnqueued", position),
            ("EnqueueAsNext", as_next),
        ],
        timeout=30,
    )
    if plays_index is None:
        coordinator.play_from_queue.assert_not_called()
    else:
        coordinator.play_from_queue.assert_called_once_with(plays_index)
    # Queue and transport calls only happen on the coordinator.
    speaker.avTransport.AddURIToQueue.assert_not_called()
    speaker.play_from_queue.assert_not_called()
    # The blocking soco calls ran in the executor.
    assert coordinator.on_event_loop == [False]
    # Volume is never touched.
    assert _volume_calls(speaker, coordinator) == []


async def test_play_default_mode_is_play_now(
    hass, hass_ws_client, loaded_entry, sonos_player, coordinator
):
    """Without a mode the item plays now."""
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
    )
    assert response["result"]["mode"] == "play_now"
    coordinator.play_from_queue.assert_called_once_with(3)


@pytest.mark.parametrize(
    ("item_id", "item_type", "uri"),
    [("track:111", "track", TRACK_URI), ("playlist:9", "playlist", PLAYLIST_URI)],
)
async def test_play_builds_uri_and_metadata_from_item(
    hass,
    hass_ws_client,
    loaded_entry,
    sonos_player,
    coordinator,
    item_id,
    item_type,
    uri,
):
    """Without uri and metadata both are built from the item id and type."""
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id=item_id,
        item_type=item_type,
        mode="add_to_queue",
    )
    assert response["success"]
    args = dict(coordinator.avTransport.AddURIToQueue.call_args.args[0])
    assert args["EnqueuedURI"] == uri
    assert f">{DESC}</desc>" in args["EnqueuedURIMetaData"]
    assert "<upnp:class>object.item</upnp:class>" in args["EnqueuedURIMetaData"]


async def test_play_search_result_round_trip(
    hass, hass_ws_client, loaded_entry, sonos_player, coordinator
):
    """What search returns can be handed to play unchanged."""
    search = await _call(
        hass, hass_ws_client, "search", entry_id=loaded_entry.entry_id, query="x"
    )
    track = search["result"]["items"][1]
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id=track["id"],
        item_type=track["item_type"],
        uri=track["uri"],
        metadata=track["metadata"],
    )
    assert response["success"]
    args = dict(coordinator.avTransport.AddURIToQueue.call_args.args[0])
    assert args["EnqueuedURI"] == track["uri"]
    assert args["EnqueuedURIMetaData"] == track["metadata"]


async def test_play_requires_uri_and_metadata_together(
    hass, hass_ws_client, loaded_entry, sonos_player
):
    """A uri without metadata is a malformed request."""
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
        uri="only-a-uri",
    )
    assert not response["success"]
    assert response["error"]["code"] == "invalid_format"


async def test_play_invalid_mode(hass, hass_ws_client, loaded_entry, sonos_player):
    """An unknown mode is a malformed request."""
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
        mode="replace",
    )
    assert response["error"]["code"] == "invalid_format"


async def test_play_ungrouped_speaker(
    hass, hass_ws_client, loaded_entry, sonos_player, speaker
):
    """A speaker without group information is used directly."""
    speaker.group = None
    speaker.get_current_track_info.return_value = {"playlist_position": "1"}
    speaker.queue_size = 1
    speaker.avTransport.AddURIToQueue.return_value = {"FirstTrackNumberEnqueued": "2"}
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
    )
    assert response["result"]["queue_position"] == 2
    speaker.play_from_queue.assert_called_once_with(1)


async def test_play_falls_back_to_speaker_ip(
    hass, hass_ws_client, loaded_entry, sonos_player, speaker, coordinator, soco_seams
):
    """Without the Sonos integration's mapping the device's IP is used."""
    sonos_player.runtime_data = None
    with patch(
        "custom_components.sonos_music.player.SoCo", return_value=speaker
    ) as soco:
        response = await _call(
            hass,
            hass_ws_client,
            "play",
            entry_id=loaded_entry.entry_id,
            entity_id=PLAYER_ENTITY_ID,
            item_id="track:111",
        )
    assert response["success"]
    soco.assert_called_once_with(HOST)
    coordinator.play_from_queue.assert_called_once_with(3)


async def test_play_unknown_player(hass, hass_ws_client, loaded_entry):
    """An entity that does not exist is reported as player_not_found."""
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id="media_player.nowhere",
        item_id="track:111",
    )
    assert not response["success"]
    assert response["error"]["code"] == "player_not_found"


async def test_play_non_sonos_player(hass, hass_ws_client, loaded_entry):
    """A media player of another integration is reported as player_not_found."""
    er.async_get(hass).async_get_or_create(
        "media_player", "cast", "abc", suggested_object_id="tv"
    )
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id="media_player.tv",
        item_id="track:111",
    )
    assert response["error"]["code"] == "player_not_found"


@pytest.mark.parametrize(
    "error", [SoCoUPnPException("UPnP Error 800", "800", ""), OSError("timed out")]
)
async def test_play_failure(
    hass, hass_ws_client, loaded_entry, sonos_player, coordinator, error
):
    """A speaker that rejects the item is reported as play_failed."""
    coordinator.avTransport.AddURIToQueue.side_effect = error
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
    )
    assert not response["success"]
    assert response["error"]["code"] == "play_failed"
    coordinator.play_from_queue.assert_not_called()

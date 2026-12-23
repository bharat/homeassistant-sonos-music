"""Tests for the recently played list: recording, storing and browsing it."""

from __future__ import annotations

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er

from custom_components.sonos_music.history import (
    RecentlyPlayed,
    soundcloud_track_id,
    storage_key,
)

from .conftest import PLAYER_ENTITY_ID
from .test_websocket import (
    API,
    API_PLAYLIST,
    PLAYLIST_ITEM,
    TRACK_ITEM,
    _call,
    _requests,
    api_track,
)

PLAYLIST_URL = f"{API}/playlists/soundcloud:playlists:9"


def track_item(track_id, title="Song One"):
    """Return the item a track from ``api_track`` maps to."""
    return {
        **TRACK_ITEM,
        "id": f"track:{track_id}",
        "title": title,
        "album_art_uri": f"https://i1.sndcdn.com/artworks-{track_id}-t500x500.jpg",
        "permalink_url": f"https://soundcloud.com/artist-a/{track_id}",
    }


def playing_uri(track_id, sn=8):
    """Return the URI a speaker reports while it plays a SoundCloud track."""
    return (
        f"x-sonosapi-hls-static:track-%3esoundcloud%3atracks%3a{track_id}"
        f"?sid=160&flags=8232&sn={sn}"
    )


def mock_track(aioclient_mock, track_id, title="Song One"):
    """Make SoundCloud describe a track."""
    aioclient_mock.get(
        f"{API}/tracks/soundcloud:tracks:{track_id}", json=api_track(track_id, title)
    )


async def play(hass, hass_ws_client, entry, item_id, mode="play_now"):
    """Send a play command and return the response."""
    return await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id=item_id,
        mode=mode,
    )


async def recent(hass, hass_ws_client, entry, **params):
    """Return the result of browsing the recently played node."""
    response = await _call(
        hass,
        hass_ws_client,
        "browse",
        entry_id=entry.entry_id,
        item_id="recent",
        **params,
    )
    assert response["success"], response
    return response["result"]


async def set_player(hass, state, uri, entity_id=PLAYER_ENTITY_ID, **attributes):
    """Set what a media player reports and let the listener finish."""
    hass.states.async_set(entity_id, state, {"media_content_id": uri, **attributes})
    await hass.async_block_till_done(wait_background_tasks=True)


def stored_items(hass_storage, entry):
    """Return the items written to the entry's store."""
    return hass_storage[storage_key(entry.entry_id)]["data"]["items"]


# --- the play command -----------------------------------------------------


async def test_recent_is_empty_at_first(hass, hass_ws_client, loaded_entry):
    """Without history the node is an empty list, not an error."""
    assert await recent(hass, hass_ws_client, loaded_entry) == {
        "item_id": "recent",
        "count": 0,
        "items": [],
        "next_href": None,
    }


@pytest.mark.parametrize("mode", ["play_now", "play_next", "add_to_queue"])
async def test_played_track_is_recorded_in_browse_shape(
    hass,
    hass_ws_client,
    hass_storage,
    loaded_entry,
    aioclient_mock,
    sonos_player,
    coordinator,
    mode,
):
    """A played track is stored as the item browse returns, with no extra request."""
    mock_track(aioclient_mock, 111)
    assert (await play(hass, hass_ws_client, loaded_entry, "track:111", mode))[
        "success"
    ]

    assert aioclient_mock.call_count == 1
    result = await recent(hass, hass_ws_client, loaded_entry)
    assert result == {
        "item_id": "recent",
        "count": 1,
        "items": [TRACK_ITEM],
        "next_href": None,
    }
    assert stored_items(hass_storage, loaded_entry) == [TRACK_ITEM]
    # Listing it calls neither SoundCloud nor the speaker again.
    assert aioclient_mock.call_count == 1


async def test_played_playlist_is_recorded_once_as_the_playlist(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """A playlist is one entry, however many tracks it queued."""
    aioclient_mock.get(
        f"{PLAYLIST_URL}/tracks",
        json={"collection": [api_track(1), api_track(2), api_track(3)]},
    )
    aioclient_mock.get(PLAYLIST_URL, json=API_PLAYLIST)
    response = await play(hass, hass_ws_client, loaded_entry, "playlist:9")
    assert response["success"], response
    assert response["result"]["queued"] == 3

    assert _requests(aioclient_mock)[-1][1:3] == (
        PLAYLIST_URL,
        {"show_tracks": "false"},
    )
    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == [
        PLAYLIST_ITEM
    ]

    # The speaker working through the playlist adds nothing.
    for track_id in (1, 2, 3):
        await set_player(hass, "playing", playing_uri(track_id))
    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == [
        PLAYLIST_ITEM
    ]
    assert aioclient_mock.call_count == 2


async def test_playlist_lookup_failure_does_not_fail_play(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """When the playlist cannot be described, it plays and is not recorded."""
    aioclient_mock.get(f"{PLAYLIST_URL}/tracks", json={"collection": [api_track(1)]})
    aioclient_mock.get(PLAYLIST_URL, status=500)
    response = await play(hass, hass_ws_client, loaded_entry, "playlist:9")
    assert response["success"], response
    assert response["result"]["queued"] == 1
    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == []


async def test_replay_moves_the_item_to_the_top(
    hass,
    hass_ws_client,
    hass_storage,
    loaded_entry,
    aioclient_mock,
    sonos_player,
    coordinator,
):
    """The list is newest first and holds each item once."""
    mock_track(aioclient_mock, 111)
    mock_track(aioclient_mock, 222, "Song Two")
    for item_id in ("track:111", "track:222", "track:111"):
        assert (await play(hass, hass_ws_client, loaded_entry, item_id))["success"]

    expected = [TRACK_ITEM, track_item(222, "Song Two")]
    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == expected
    assert stored_items(hass_storage, loaded_entry) == expected


async def test_failed_play_is_not_recorded(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """Neither an unplayable track nor one the speaker refused is recorded."""
    aioclient_mock.get(
        f"{API}/tracks/soundcloud:tracks:111", json=api_track(111, access="preview")
    )
    response = await play(hass, hass_ws_client, loaded_entry, "track:111")
    assert response["error"]["code"] == "not_playable"

    mock_track(aioclient_mock, 222)
    coordinator.avTransport.AddURIToQueue.side_effect = OSError("gone")
    response = await play(hass, hass_ws_client, loaded_entry, "track:222")
    assert response["error"]["code"] == "play_failed"

    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == []


# --- the store ------------------------------------------------------------


async def test_list_is_capped_at_50(hass, hass_ws_client, hass_storage, loaded_entry):
    """The oldest items fall off the end."""
    history = loaded_entry.runtime_data.recent
    for number in range(55):
        await history.async_record(track_item(number))

    result = await recent(hass, hass_ws_client, loaded_entry)
    assert result["count"] == 50
    assert [item["id"] for item in result["items"]] == [
        f"track:{number}" for number in range(54, 4, -1)
    ]
    assert len(stored_items(hass_storage, loaded_entry)) == 50

    # A replay of the oldest one left moves it up without growing the list.
    await history.async_record(track_item(5))
    ids = [item["id"] for item in history.items]
    assert ids[:2] == ["track:5", "track:54"]
    assert len(ids) == len(set(ids)) == 50


async def test_recent_honours_limit(hass, hass_ws_client, loaded_entry):
    """A smaller limit returns the newest items only."""
    for number in range(5):
        await loaded_entry.runtime_data.recent.async_record(track_item(number))
    result = await recent(hass, hass_ws_client, loaded_entry, limit=2)
    assert [item["id"] for item in result["items"]] == ["track:4", "track:3"]
    assert (result["count"], result["next_href"]) == (2, None)


async def test_list_survives_a_restart(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """What was played is read back from the store, in the same order."""
    mock_track(aioclient_mock, 111)
    mock_track(aioclient_mock, 222, "Song Two")
    aioclient_mock.get(f"{PLAYLIST_URL}/tracks", json={"collection": [api_track(1)]})
    aioclient_mock.get(PLAYLIST_URL, json=API_PLAYLIST)
    for item_id in ("track:111", "playlist:9", "track:222"):
        assert (await play(hass, hass_ws_client, loaded_entry, item_id))["success"]
    before = loaded_entry.runtime_data
    calls = aioclient_mock.call_count

    # A restart as far as the integration can tell: the entry is set up
    # again and has nothing but the store to go by.
    assert await hass.config_entries.async_reload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert loaded_entry.runtime_data is not before
    assert loaded_entry.runtime_data.recent is not before.recent

    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == [
        track_item(222, "Song Two"),
        PLAYLIST_ITEM,
        TRACK_ITEM,
    ]
    assert aioclient_mock.call_count == calls


async def test_list_is_loaded_from_the_store_at_setup(
    hass, hass_ws_client, hass_storage, config_entry
):
    """A stored list is served after setup; entries that are not items are dropped."""
    hass_storage[storage_key(config_entry.entry_id)] = {
        "version": 1,
        "minor_version": 1,
        "key": storage_key(config_entry.entry_id),
        "data": {"items": [PLAYLIST_ITEM, "junk", {"title": "no id"}, TRACK_ITEM]},
    }
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert (await recent(hass, hass_ws_client, config_entry))["items"] == [
        PLAYLIST_ITEM,
        TRACK_ITEM,
    ]


async def test_each_entry_has_its_own_store(hass, loaded_entry):
    """The store is named after the entry, and a new object reads it back."""
    await loaded_entry.runtime_data.recent.async_record(TRACK_ITEM)

    again = RecentlyPlayed(hass, loaded_entry.entry_id)
    await again.async_load()
    assert again.items == [TRACK_ITEM]

    other = RecentlyPlayed(hass, "another-entry")
    await other.async_load()
    assert other.items == []


async def test_removing_the_entry_deletes_the_list(hass, hass_storage, loaded_entry):
    """Nothing of the history is left behind when the entry is removed."""
    await loaded_entry.runtime_data.recent.async_record(TRACK_ITEM)
    key = storage_key(loaded_entry.entry_id)
    assert key in hass_storage

    assert await hass.config_entries.async_remove(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


# --- tracks seen playing on a speaker --------------------------------------


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        (playing_uri(555), "555"),
        ("x-sonosapi-hls-static:track-%3Esoundcloud%3Atracks%3A555?sid=160", "555"),
        ("x-sonos-http:soundcloud:tracks:555.mp3?sn=3&sid=160&flags=8232", "555"),
        # Another service, even with a SoundCloud-looking name.
        ("x-sonos-http:track-%3esoundcloud%3atracks%3a555?sid=12&flags=8232", None),
        ("x-sonosapi-hls-static:track-%3esoundcloud%3atracks%3a555?sid=1600", None),
        ("x-sonosapi-hls-static:track-%3esoundcloud%3atracks%3a555", None),
        # SoundCloud, but not a track.
        ("x-sonosapi-radio:soundcloud%3asystem-playlists%3a1?sid=160", None),
        ("x-file-cifs://nas/music/1.mp3", None),
        ("", None),
        (None, None),
    ],
)
def test_soundcloud_track_id(uri, expected):
    """Only a URI of Sonos service 160 that names a track gives an id."""
    assert soundcloud_track_id(uri) == expected


async def test_track_seen_on_a_speaker_is_recorded(
    hass, hass_ws_client, hass_storage, loaded_entry, aioclient_mock, sonos_player
):
    """A track started from the Sonos app is looked up and recorded once."""
    mock_track(aioclient_mock, 555, "From The App")
    await set_player(hass, "playing", playing_uri(555), media_title="From The App")
    expected = [track_item(555, "From The App")]
    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == expected
    assert stored_items(hass_storage, loaded_entry) == expected

    # Position updates, a pause and a resume of the same track change nothing.
    await set_player(hass, "playing", playing_uri(555), media_position=30)
    await set_player(hass, "paused", playing_uri(555))
    await set_player(hass, "playing", playing_uri(555), media_position=31)
    assert aioclient_mock.call_count == 1
    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == expected

    # The next track goes on top.
    mock_track(aioclient_mock, 556, "Next")
    await set_player(hass, "playing", playing_uri(556))
    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == [
        track_item(556, "Next"),
        *expected,
    ]


async def test_track_already_at_the_top_is_skipped(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """The speaker starting what the card just played is not a second entry."""
    mock_track(aioclient_mock, 111)
    assert (await play(hass, hass_ws_client, loaded_entry, "track:111"))["success"]
    await set_player(hass, "playing", playing_uri(111))

    assert aioclient_mock.call_count == 1
    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == [TRACK_ITEM]


async def test_seen_track_moves_up_when_it_is_not_at_the_top(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """A queued track that comes up later moves to the top, still only once."""
    mock_track(aioclient_mock, 111)
    mock_track(aioclient_mock, 222, "Song Two")
    for item_id in ("track:111", "track:222"):
        assert (await play(hass, hass_ws_client, loaded_entry, item_id))["success"]
    await set_player(hass, "playing", playing_uri(111))

    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == [
        TRACK_ITEM,
        track_item(222, "Song Two"),
    ]


async def test_grouped_speakers_record_a_track_once(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player
):
    """Every member of a group reports the track; it is looked up once."""
    er.async_get(hass).async_get_or_create(
        "media_player", "sonos", "RINCON_DEN01400", suggested_object_id="den"
    )
    mock_track(aioclient_mock, 555)
    hass.states.async_set(
        PLAYER_ENTITY_ID, "playing", {"media_content_id": playing_uri(555)}
    )
    await set_player(hass, "playing", playing_uri(555), entity_id="media_player.den")

    assert aioclient_mock.call_count == 1
    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == [
        track_item(555)
    ]


async def test_seen_track_falls_back_to_what_the_player_says(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player
):
    """When SoundCloud cannot be asked, the player's own details are stored."""
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:555", status=500)
    await set_player(
        hass,
        "playing",
        playing_uri(555),
        media_title="From The App",
        media_artist="Artist A",
        media_duration=200.4,
        entity_picture="/api/media_player_proxy/media_player.kitchen?token=abc",
    )
    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == [
        {
            "id": "track:555",
            "title": "From The App",
            "artist": "Artist A",
            "album_art_uri": None,
            "duration": 200,
            "item_type": "track",
            "can_play": True,
            "can_browse": False,
            "permalink_url": None,
            "reason": None,
        }
    ]


@pytest.mark.parametrize(
    ("entity_id", "state", "uri"),
    [
        # Not SoundCloud.
        (PLAYER_ENTITY_ID, "playing", "x-sonos-spotify:spotify%3atrack%3aabc?sid=12"),
        (PLAYER_ENTITY_ID, "playing", None),
        # Loaded, but not playing.
        (PLAYER_ENTITY_ID, "paused", playing_uri(555)),
        (PLAYER_ENTITY_ID, "idle", playing_uri(555)),
        # Not a Sonos media player.
        ("media_player.tv", "playing", playing_uri(555)),
        ("sensor.kitchen", "playing", playing_uri(555)),
    ],
)
async def test_other_states_are_ignored(
    hass,
    hass_ws_client,
    loaded_entry,
    aioclient_mock,
    sonos_player,
    entity_id,
    state,
    uri,
):
    """Only a Sonos media player that is playing a SoundCloud track counts."""
    await set_player(hass, state, uri, entity_id=entity_id)
    assert aioclient_mock.call_count == 0
    assert (await recent(hass, hass_ws_client, loaded_entry))["items"] == []


async def test_unloaded_entry_stops_watching(
    hass, loaded_entry, aioclient_mock, sonos_player
):
    """Nothing is looked up or recorded once the entry is unloaded."""
    history = loaded_entry.runtime_data.recent
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    assert loaded_entry.state is ConfigEntryState.NOT_LOADED

    await set_player(hass, "playing", playing_uri(555))
    assert aioclient_mock.call_count == 0
    assert history.items == []

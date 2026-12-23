"""
Tests for sonos_music/spotify_search.

The seam is the client the Spotify integration keeps in its config entry's
runtime data: a fake entry of the ``spotify`` domain holds a mocked client
whose ``_get`` answers with the text Spotify's Web API would send.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    mock_integration,
)

SPOTIFY_ENTRY_ID = "01KSPOTIFYENTRY0000000000A"
# Home Assistant's Spotify media browser carries the entry id in lower case.
BASE = f"spotify://{SPOTIFY_ENTRY_ID.lower()}"

IMAGES = [
    {"url": "https://i.scdn.co/image/large", "height": 640, "width": 640},
    {"url": "https://i.scdn.co/image/small", "height": 64, "width": 64},
]
RAW_TRACK = {
    "id": "4uLU6hMCjMI75M1A2tKUQC",
    "type": "track",
    "uri": "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
    "name": "Song One",
    "duration_ms": 200499,
    "track_number": 3,
    "is_local": False,
    "artists": [{"id": "a1", "name": "Artist A"}, {"id": "a2", "name": "Artist B"}],
    "album": {"id": "alb1", "name": "Album One", "images": IMAGES},
    "external_urls": {
        "spotify": "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"
    },
}
TRACK_ITEM = {
    "id": f"{BASE}/spotify:track:4uLU6hMCjMI75M1A2tKUQC",
    "type": "spotify://track",
    "uri": "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
    "title": "Song One",
    "artist": "Artist A, Artist B",
    "album_art_uri": "https://i.scdn.co/image/large",
    "duration": 200,
    "item_type": "track",
    "can_play": True,
    "can_browse": False,
    "permalink_url": "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
    "album": "Album One",
    "album_id": f"{BASE}/spotify:album:alb1",
    "track_number": 3,
}
RAW_PLAYLIST = {
    "id": "pl1",
    "type": "playlist",
    "name": "Mix",
    "images": IMAGES,
    "owner": {"id": "u1", "display_name": "DJ B"},
    "external_urls": {"spotify": "https://open.spotify.com/playlist/pl1"},
}
RAW_ALBUM = {
    "id": "alb1",
    "type": "album",
    "name": "Album One",
    "images": IMAGES,
    "artists": [{"id": "a1", "name": "Artist A"}],
    "external_urls": {"spotify": "https://open.spotify.com/album/alb1"},
}
RAW_ARTIST = {
    "id": "a1",
    "type": "artist",
    "name": "Artist A",
    "images": [],
    "external_urls": {"spotify": "https://open.spotify.com/artist/a1"},
}


def page(key, items, *, more=False, total=None):
    """Return the text of a search answer the way Spotify's API sends it."""
    return json.dumps(
        {
            key: {
                "items": items,
                "next": "https://api.spotify.com/v1/search?offset=10" if more else None,
                "total": len(items) if total is None else total,
            }
        }
    )


def add_spotify_entry(hass, entry_id=SPOTIFY_ENTRY_ID, state=ConfigEntryState.LOADED):
    """Add a Spotify config entry that holds a mocked client. Return the client."""
    entry = MockConfigEntry(
        domain="spotify", title="Spotify house", entry_id=entry_id, state=state
    )
    entry.add_to_hass(hass)
    client = SimpleNamespace(_get=AsyncMock(return_value=page("tracks", [])))
    if state is ConfigEntryState.LOADED:
        entry.runtime_data = SimpleNamespace(coordinator=SimpleNamespace(client=client))
    return client


@pytest.fixture
def spotify_client(hass):
    """Return the mocked client of the one loaded Spotify entry."""
    return add_spotify_entry(hass)


@pytest.fixture(autouse=True)
async def integration(hass):
    """
    Register the WebSocket commands.

    No Sonos Music entry is set up: the command does not need one. The
    Spotify integration itself is a stand-in, since its library is not
    installed here; Home Assistant unloads its entries when a test ends.
    """
    mock_integration(
        hass, MockModule("spotify", async_unload_entry=AsyncMock(return_value=True))
    )
    assert await async_setup_component(hass, "sonos_music", {})


async def _search(hass, hass_ws_client, **params):
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "sonos_music/spotify_search", **params})
    return await client.receive_json()


async def test_search_tracks(hass, hass_ws_client, spotify_client, aioclient_mock):
    """A track comes back with the media browser's id and type, and its album."""
    spotify_client._get.return_value = page("tracks", [RAW_TRACK], more=True, total=321)
    response = await _search(hass, hass_ws_client, query="daft punk")
    assert response["success"]
    assert response["result"] == {
        "spotify_entry_id": SPOTIFY_ENTRY_ID,
        "category": "tracks",
        "query": "daft punk",
        "count": 1,
        "items": [TRACK_ITEM],
        "next": "10",
        "total": 321,
    }
    spotify_client._get.assert_awaited_once_with(
        "v1/search",
        params={"q": "daft punk", "type": "track", "limit": 10, "offset": 0},
    )
    # The request is the Spotify client's; Sonos Music sends none of its own.
    assert aioclient_mock.call_count == 0


async def test_item_ids_match_the_spotify_media_browser(
    hass, hass_ws_client, spotify_client
):
    """Ids and types are the forms the Spotify integration uses, per kind."""
    answers = {
        "playlists": (RAW_PLAYLIST, "spotify:playlist:pl1", "playlist", "DJ B"),
        "albums": (RAW_ALBUM, "spotify:album:alb1", "album", "Artist A"),
        "artists": (RAW_ARTIST, "spotify:artist:a1", "artist", None),
    }
    for category, (raw, uri, kind, artist) in answers.items():
        spotify_client._get.return_value = page(category, [raw])
        response = await _search(hass, hass_ws_client, query="x", category=category)
        assert response["result"]["next"] is None
        (item,) = response["result"]["items"]
        assert item == {
            "id": f"{BASE}/{uri}",
            "type": f"spotify://{kind}",
            "uri": uri,
            "title": raw["name"],
            "artist": artist,
            "album_art_uri": "https://i.scdn.co/image/large" if raw["images"] else None,
            "duration": None,
            "item_type": kind,
            "can_play": True,
            "can_browse": True,
            "permalink_url": raw["external_urls"]["spotify"],
        }
        assert spotify_client._get.await_args.kwargs["params"]["type"] == kind


async def test_paging_token_is_the_offset(hass, hass_ws_client, spotify_client):
    """The token of one page asks for the next; the last page has none."""
    spotify_client._get.return_value = page("tracks", [RAW_TRACK], more=True)
    response = await _search(hass, hass_ws_client, query="x", limit=5, next="10")
    assert response["result"]["next"] == "15"
    assert spotify_client._get.await_args.kwargs["params"] == {
        "q": "x",
        "type": "track",
        "limit": 5,
        "offset": 10,
    }

    spotify_client._get.return_value = page("tracks", [RAW_TRACK])
    response = await _search(hass, hass_ws_client, query="x", next="15")
    assert response["result"]["next"] is None


@pytest.mark.parametrize("token", ["abc", "-1", "1001", "https://evil.example/x"])
async def test_bad_paging_token(hass, hass_ws_client, spotify_client, token):
    """A token that is not an offset Spotify serves is refused, nothing sent."""
    response = await _search(hass, hass_ws_client, query="x", next=token)
    assert response["error"]["code"] == "service_error"
    spotify_client._get.assert_not_awaited()


async def test_items_that_cannot_be_addressed_are_left_out(
    hass, hass_ws_client, spotify_client
):
    """Null entries, local files and objects without an id or name are dropped."""
    spotify_client._get.return_value = page(
        "tracks",
        [
            None,
            {**RAW_TRACK, "is_local": True},
            {**RAW_TRACK, "id": None},
            {**RAW_TRACK, "name": ""},
            {"id": "bare", "name": "Bare"},
        ],
        more=True,
    )
    response = await _search(hass, hass_ws_client, query="x")
    result = response["result"]
    assert result["count"] == 1
    assert result["items"] == [
        {
            "id": f"{BASE}/spotify:track:bare",
            "type": "spotify://track",
            "uri": "spotify:track:bare",
            "title": "Bare",
            "artist": None,
            "album_art_uri": None,
            "duration": None,
            "item_type": "track",
            "can_play": True,
            "can_browse": False,
            "permalink_url": None,
            "album": None,
            "album_id": None,
            "track_number": None,
        }
    ]
    # The next page starts after what was asked for, not after what was kept.
    assert result["next"] == "10"


async def test_entry_chosen_by_id(hass, hass_ws_client, spotify_client):
    """With two loaded entries the id decides, in either case."""
    other = add_spotify_entry(hass, "01KSPOTIFYENTRY0000000000B")
    response = await _search(hass, hass_ws_client, query="x")
    assert response["error"]["code"] == "multiple_entries"
    assert "spotify_entry_id" in response["error"]["message"]

    for entry_id in ("01KSPOTIFYENTRY0000000000B", "01kspotifyentry0000000000b"):
        response = await _search(
            hass, hass_ws_client, query="x", spotify_entry_id=entry_id
        )
        assert response["result"]["spotify_entry_id"] == "01KSPOTIFYENTRY0000000000B"
    assert other._get.await_count == 2
    spotify_client._get.assert_not_awaited()


async def test_unloaded_entries_are_not_candidates(
    hass, hass_ws_client, spotify_client
):
    """The single loaded entry is the default next to one that is not loaded."""
    add_spotify_entry(hass, "01KSPOTIFYENTRY0000000000B", ConfigEntryState.NOT_LOADED)
    response = await _search(hass, hass_ws_client, query="x")
    assert response["result"]["spotify_entry_id"] == SPOTIFY_ENTRY_ID

    response = await _search(
        hass, hass_ws_client, query="x", spotify_entry_id="01KSPOTIFYENTRY0000000000B"
    )
    assert response["error"]["code"] == "not_loaded"


async def test_spotify_not_set_up(hass, hass_ws_client):
    """Without the Spotify integration the error says what to do."""
    response = await _search(hass, hass_ws_client, query="x")
    assert response["error"]["code"] == "not_found"
    assert "Spotify integration is not set up" in response["error"]["message"]


async def test_spotify_entry_missing_or_not_loaded(hass, hass_ws_client):
    """An unknown id, another domain's id and a failed entry are told apart."""
    add_spotify_entry(hass, state=ConfigEntryState.SETUP_RETRY)
    response = await _search(hass, hass_ws_client, query="x")
    assert response["error"]["code"] == "not_loaded"

    response = await _search(hass, hass_ws_client, query="x", spotify_entry_id="nope")
    assert response["error"]["code"] == "not_found"


async def test_sonos_music_entry_id_is_not_a_spotify_entry(
    hass, hass_ws_client, spotify_client, config_entry
):
    """Only entries of the Spotify integration can be chosen."""
    response = await _search(
        hass, hass_ws_client, query="x", spotify_entry_id=config_entry.entry_id
    )
    assert response["error"]["code"] == "not_found"
    spotify_client._get.assert_not_awaited()


async def test_spotify_internals_changed(hass, hass_ws_client):
    """A Spotify integration without the expected client is a clear error."""
    entry = MockConfigEntry(
        domain="spotify", title="Spotify", state=ConfigEntryState.LOADED
    )
    entry.add_to_hass(hass)
    entry.runtime_data = SimpleNamespace(coordinator=SimpleNamespace())
    response = await _search(hass, hass_ws_client, query="x")
    assert response["error"]["code"] == "service_error"
    assert "does not hold its client" in response["error"]["message"]


@pytest.mark.parametrize(
    ("answer", "code", "message"),
    [
        (
            json.dumps(
                {"error": {"status": 401, "message": "The access token expired"}}
            ),
            "auth_failed",
            "Spotify answered 401: The access token expired",
        ),
        (
            json.dumps(
                {"error": {"status": 429, "message": "API rate limit exceeded"}}
            ),
            "service_error",
            "Spotify answered 429: API rate limit exceeded",
        ),
        ("<html>bad gateway</html>", "service_error", "not JSON"),
        ("", "service_error", "not JSON"),
        ("[]", "service_error", "not an object"),
    ],
)
async def test_spotify_error_answers(
    hass, hass_ws_client, spotify_client, answer, code, message
):
    """Error answers, which the client returns as text, become errors."""
    spotify_client._get.return_value = answer
    response = await _search(hass, hass_ws_client, query="x")
    assert not response["success"]
    assert response["error"]["code"] == code
    assert message in response["error"]["message"]


async def test_client_exception_is_service_error(hass, hass_ws_client, spotify_client):
    """Whatever the client raises is reported, by name."""

    class SpotifyConnectionError(Exception):
        pass

    spotify_client._get.side_effect = SpotifyConnectionError("Timeout occurred")
    response = await _search(hass, hass_ws_client, query="x")
    assert response["error"]["code"] == "service_error"
    assert (
        response["error"]["message"]
        == "Spotify request failed: SpotifyConnectionError: Timeout occurred"
    )


async def test_empty_and_odd_answers(hass, hass_ws_client, spotify_client):
    """An answer without the asked section is an empty page."""
    spotify_client._get.return_value = json.dumps({})
    response = await _search(hass, hass_ws_client, query="x")
    assert response["result"]["items"] == []
    assert response["result"]["next"] is None
    assert response["result"]["total"] is None


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"query": ""},
        {"query": "x", "category": "users"},
        {"query": "x", "limit": 0},
        {"query": "x", "limit": 51},
        {"query": "x", "next": 10},
    ],
)
async def test_invalid_request(hass, hass_ws_client, spotify_client, params):
    """Malformed requests are refused by Home Assistant's own check."""
    response = await _search(hass, hass_ws_client, **params)
    assert response["error"]["code"] == "invalid_format"
    spotify_client._get.assert_not_awaited()


async def test_works_for_non_admin_users(
    hass, hass_ws_client, hass_read_only_access_token, spotify_client
):
    """The command needs a signed-in user, not an admin."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id({"type": "sonos_music/spotify_search", "query": "x"})
    assert (await client.receive_json())["success"]

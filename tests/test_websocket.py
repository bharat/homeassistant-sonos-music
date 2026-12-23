"""Tests for the Sonos Music WebSocket commands."""

from __future__ import annotations

from unittest.mock import PropertyMock, call

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.helpers import entity_registry as er
from soco.exceptions import SoCoUPnPException

from custom_components.sonos_music.const import CONF_ACCOUNT_ID, CONF_SN, OAUTH2_TOKEN

from .conftest import (
    ACCESS_TOKEN,
    ACCOUNT_ID,
    HOST,
    PERMALINK_URL,
    PLAYER_ENTITY_ID,
    SN,
    USER_ID,
    USERNAME,
    token,
)

API = "https://api.soundcloud.com"
NEXT_HREF = f"{API}/tracks?q=daft+punk&limit=2&linked_partitioning=true&cursor=abc"


def api_track(track_id, title="Song One", **overrides):
    """Return a track the way the SoundCloud API describes it."""
    return {
        "kind": "track",
        "urn": f"soundcloud:tracks:{track_id}",
        "title": title,
        "duration": 200499,
        "artwork_url": f"https://i1.sndcdn.com/artworks-{track_id}-large.jpg",
        "permalink_url": f"https://soundcloud.com/artist-a/{track_id}",
        "streamable": True,
        "access": "playable",
        "metadata_artist": None,
        "user": {
            "urn": "soundcloud:users:42",
            "username": "Artist A",
            "avatar_url": "https://i1.sndcdn.com/avatars-42-large.jpg",
        },
        **overrides,
    }


API_PLAYLIST = {
    "kind": "playlist",
    "urn": "soundcloud:playlists:9",
    "title": "Mix",
    "duration": 600000,
    "artwork_url": None,
    "permalink_url": "https://soundcloud.com/dj-b/sets/mix",
    "track_count": 3,
    "user": {"urn": "soundcloud:users:43", "username": "DJ B"},
}
API_USER = {
    "kind": "user",
    "urn": "soundcloud:users:42",
    "username": "Artist A",
    "avatar_url": "https://i1.sndcdn.com/avatars-42-large.jpg",
    "permalink_url": "https://soundcloud.com/artist-a",
}

TRACK_ITEM = {
    "id": "track:111",
    "title": "Song One",
    "artist": "Artist A",
    "album_art_uri": "https://i1.sndcdn.com/artworks-111-t500x500.jpg",
    "duration": 200,
    "item_type": "track",
    "can_play": True,
    "can_browse": False,
    "permalink_url": "https://soundcloud.com/artist-a/111",
    "reason": None,
}
PLAYLIST_ITEM = {
    "id": "playlist:9",
    "title": "Mix",
    "artist": "DJ B",
    "album_art_uri": None,
    "duration": 600,
    "item_type": "playlist",
    "can_play": True,
    "can_browse": True,
    "permalink_url": "https://soundcloud.com/dj-b/sets/mix",
    "reason": None,
}
USER_ITEM = {
    "id": "user:42",
    "title": "Artist A",
    "artist": None,
    "album_art_uri": "https://i1.sndcdn.com/avatars-42-t500x500.jpg",
    "duration": None,
    "item_type": "user",
    "can_play": False,
    "can_browse": True,
    "permalink_url": "https://soundcloud.com/artist-a",
    "reason": None,
}


def track_uri(track_id, sn=SN):
    return (
        f"x-sonosapi-hls-static:track-%3esoundcloud%3atracks%3a{track_id}"
        f"?sid=160&flags=8232&sn={sn}"
    )


def track_didl(track_id, title="Song One", artist="Artist A", account_id=ACCOUNT_ID):
    return (
        '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/"'
        ' xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"'
        ' xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/"'
        ' xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
        f'<item id="10032028track-%3esoundcloud%3atracks%3a{track_id}"'
        f' parentID="10032028track-%3esoundcloud%3atracks%3a{track_id}"'
        ' restricted="true">'
        f"<dc:title>{title}</dc:title>"
        f"<dc:creator>{artist}</dc:creator>"
        "<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
        '<desc id="cdudn" nameSpace="urn:schemas-rinconnetworks-com:metadata-1-0/">'
        f"SA_RINCON40967_X_#Svc40967-{account_id}-Token</desc>"
        "</item></DIDL-Lite>"
    )


def enqueue_call(track_id, position, *, as_next, **didl):
    return call(
        [
            ("InstanceID", 0),
            ("EnqueuedURI", track_uri(track_id)),
            ("EnqueuedURIMetaData", track_didl(track_id, **didl)),
            ("DesiredFirstTrackNumberEnqueued", position),
            ("EnqueueAsNext", int(as_next)),
        ],
        timeout=30,
    )


@pytest.fixture(autouse=True)
def playlist_lookup(aioclient_mock):
    """Answer the lookup that describes a played playlist for recently played."""
    aioclient_mock.get(f"{API}/playlists/soundcloud:playlists:9", json=API_PLAYLIST)


async def _call(hass, hass_ws_client, msg_type, **params):
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"sonos_music/{msg_type}", **params})
    return await client.receive_json()


def _volume_calls(*mocks):
    return [
        str(mock_call)
        for mock in mocks
        for mock_call in mock.mock_calls
        if "volume" in str(mock_call).lower() or "mute" in str(mock_call).lower()
    ]


def _requests(aioclient_mock):
    """Return (method, url without query, query, Authorization) per request."""
    return [
        (
            method,
            str(url.with_query(None)),
            dict(url.query),
            (headers or {}).get("Authorization"),
        )
        for method, url, _, headers in aioclient_mock.mock_calls
    ]


def _reauth_flows(hass):
    return [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["context"]["source"] == SOURCE_REAUTH
    ]


# --- info -----------------------------------------------------------------


async def test_info(hass, hass_ws_client, loaded_entry, aioclient_mock):
    """Info reports who is signed in and how playback is addressed."""
    response = await _call(hass, hass_ws_client, "info", entry_id=loaded_entry.entry_id)
    assert response["success"]
    assert response["result"] == {
        "entry_id": loaded_entry.entry_id,
        "service_name": "SoundCloud",
        "user": {
            "id": USER_ID,
            "username": USERNAME,
            "permalink_url": PERMALINK_URL,
        },
        "sn": SN,
        "sn_source": "discovered",
        "account_id": ACCOUNT_ID,
        "account_id_source": "discovered",
        "categories": ["tracks", "playlists", "users"],
        "play_modes": ["play_now", "play_next", "add_to_queue"],
    }
    # Answered from the entry, without a request to SoundCloud.
    assert aioclient_mock.call_count == 0


async def test_info_manual_and_missing_values(hass, hass_ws_client, loaded_entry):
    """Overridden values are reported as manual, a missing account id as null."""
    hass.config_entries.async_update_entry(
        loaded_entry, options={CONF_SN: 3, CONF_ACCOUNT_ID: ""}
    )
    response = await _call(hass, hass_ws_client, "info", entry_id=loaded_entry.entry_id)
    result = response["result"]
    assert (result["sn"], result["sn_source"]) == (3, "manual")
    assert (result["account_id"], result["account_id_source"]) == (None, None)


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


# --- search ---------------------------------------------------------------


async def test_search_tracks(hass, hass_ws_client, loaded_entry, aioclient_mock):
    """Track search maps the API's tracks and passes the next page link on."""
    aioclient_mock.get(
        f"{API}/tracks",
        json={"collection": [api_track(111)], "next_href": NEXT_HREF},
    )
    response = await _call(
        hass,
        hass_ws_client,
        "search",
        entry_id=loaded_entry.entry_id,
        query="daft punk",
    )
    assert response["success"]
    assert response["result"] == {
        "category": "tracks",
        "query": "daft punk",
        "count": 1,
        "items": [TRACK_ITEM],
        "next_href": NEXT_HREF,
    }
    assert _requests(aioclient_mock) == [
        (
            "GET",
            f"{API}/tracks",
            {
                "q": "daft punk",
                "access": "playable,preview,blocked",
                "limit": "50",
                "linked_partitioning": "true",
            },
            f"OAuth {ACCESS_TOKEN}",
        )
    ]


async def test_search_next_page(hass, hass_ws_client, loaded_entry, aioclient_mock):
    """The next page is fetched from next_href as given; the last has none."""
    aioclient_mock.get(f"{API}/tracks", json={"collection": [api_track(112)]})
    response = await _call(
        hass,
        hass_ws_client,
        "search",
        entry_id=loaded_entry.entry_id,
        query="daft punk",
        next_href=NEXT_HREF,
    )
    assert response["result"]["count"] == 1
    assert response["result"]["items"][0]["id"] == "track:112"
    assert response["result"]["next_href"] is None
    method, url, _, headers = aioclient_mock.mock_calls[0]
    assert (method, str(url)) == ("GET", NEXT_HREF)
    assert headers["Authorization"] == f"OAuth {ACCESS_TOKEN}"


async def test_search_offset_and_limit(
    hass, hass_ws_client, loaded_entry, aioclient_mock
):
    """Offset paging is passed through for callers that prefer it."""
    aioclient_mock.get(f"{API}/tracks", json={"collection": []})
    response = await _call(
        hass,
        hass_ws_client,
        "search",
        entry_id=loaded_entry.entry_id,
        query="x",
        limit=10,
        offset=20,
    )
    assert response["result"]["items"] == []
    assert _requests(aioclient_mock)[0][2] == {
        "q": "x",
        "access": "playable,preview,blocked",
        "offset": "20",
        "limit": "10",
        "linked_partitioning": "true",
    }


@pytest.mark.parametrize(
    "next_href",
    [
        "https://evil.example/tracks?cursor=abc",
        "http://api.soundcloud.com/tracks?cursor=abc",
        "https://api.soundcloud.com.evil.example/tracks",
        "https://api.soundcloud.com:8443/tracks",
        "https://user:pw@api.soundcloud.com/tracks",
        "https://api.soundcloud.com@evil.example/tracks",
        "//evil.example/tracks",
        "/tracks?cursor=abc",
    ],
)
async def test_next_href_must_be_soundclouds(
    hass, hass_ws_client, loaded_entry, aioclient_mock, next_href
):
    """The token is never sent to a paging link that is not SoundCloud's API."""
    response = await _call(
        hass,
        hass_ws_client,
        "search",
        entry_id=loaded_entry.entry_id,
        query="x",
        next_href=next_href,
    )
    assert not response["success"]
    assert response["error"]["code"] == "invalid_item"
    assert aioclient_mock.call_count == 0


async def test_search_marks_tracks_that_cannot_be_played(
    hass, hass_ws_client, loaded_entry, aioclient_mock
):
    """Go+ previews, blocked and non-streamable tracks are listed as unplayable."""
    aioclient_mock.get(
        f"{API}/tracks",
        json={
            "collection": [
                api_track(1, access="preview"),
                api_track(2, access="blocked"),
                api_track(3, streamable=False),
                api_track(4, policy="SNIP", access=None),
                api_track(5, policy="BLOCK", access=None),
                api_track(6, access=None),
            ]
        },
    )
    response = await _call(
        hass, hass_ws_client, "search", entry_id=loaded_entry.entry_id, query="x"
    )
    assert [
        (item["id"], item["can_play"], item["reason"])
        for item in response["result"]["items"]
    ] == [
        ("track:1", False, "preview_only"),
        ("track:2", False, "blocked"),
        ("track:3", False, "not_streamable"),
        ("track:4", False, "preview_only"),
        ("track:5", False, "blocked"),
        ("track:6", True, None),
    ]


async def test_search_track_mapping_details(
    hass, hass_ws_client, loaded_entry, aioclient_mock
):
    """Artist metadata wins, missing artwork falls back, legacy ids work."""
    legacy = api_track(7)
    del legacy["urn"]
    legacy["id"] = 7
    aioclient_mock.get(
        f"{API}/tracks",
        json={
            "collection": [
                api_track(1, metadata_artist="Metro Boomin, 21 Savage"),
                api_track(2, artwork_url=None),
                api_track(3, artwork_url=None, user=None, duration=None),
                legacy,
                {"kind": "track", "title": "No id at all"},
                "garbage",
            ]
        },
    )
    response = await _call(
        hass, hass_ws_client, "search", entry_id=loaded_entry.entry_id, query="x"
    )
    items = response["result"]["items"]
    assert [item["id"] for item in items] == [
        "track:1",
        "track:2",
        "track:3",
        "track:7",
    ]
    assert items[0]["artist"] == "Metro Boomin, 21 Savage"
    assert items[1]["album_art_uri"] == "https://i1.sndcdn.com/avatars-42-t500x500.jpg"
    assert (items[2]["album_art_uri"], items[2]["artist"], items[2]["duration"]) == (
        None,
        None,
        None,
    )


async def test_search_playlists(hass, hass_ws_client, loaded_entry, aioclient_mock):
    """Playlist search asks for playlists without their tracks."""
    station = {
        "kind": "system-playlist",
        "urn": "soundcloud:system-playlists:track-stations:1",
        "title": "Station",
    }
    empty = {**API_PLAYLIST, "urn": "soundcloud:playlists:10", "track_count": 0}
    aioclient_mock.get(
        f"{API}/playlists", json={"collection": [API_PLAYLIST, station, empty]}
    )
    response = await _call(
        hass,
        hass_ws_client,
        "search",
        entry_id=loaded_entry.entry_id,
        query="mix",
        category="playlists",
    )
    items = response["result"]["items"]
    # Stations have no playlist id this integration can play; they are left out.
    assert items[0] == PLAYLIST_ITEM
    assert [(item["id"], item["can_play"]) for item in items] == [
        ("playlist:9", True),
        ("playlist:10", False),
    ]
    assert _requests(aioclient_mock)[0][2] == {
        "q": "mix",
        "show_tracks": "false",
        "limit": "50",
        "linked_partitioning": "true",
    }


async def test_search_users(hass, hass_ws_client, loaded_entry, aioclient_mock):
    """User search returns browsable users."""
    aioclient_mock.get(f"{API}/users", json={"collection": [API_USER]})
    response = await _call(
        hass,
        hass_ws_client,
        "search",
        entry_id=loaded_entry.entry_id,
        query="artist",
        category="users",
    )
    assert response["result"]["items"] == [USER_ITEM]


async def test_search_accepts_unpaged_list(
    hass, hass_ws_client, loaded_entry, aioclient_mock
):
    """A plain list (the API's old shape) is read as a single page."""
    aioclient_mock.get(f"{API}/tracks", json=[api_track(111)])
    response = await _call(
        hass, hass_ws_client, "search", entry_id=loaded_entry.entry_id, query="x"
    )
    assert response["result"]["items"] == [TRACK_ITEM]
    assert response["result"]["next_href"] is None


@pytest.mark.parametrize(
    "params",
    [
        {"category": "albums"},
        {"limit": 51},
        {"limit": 0},
        {"offset": -1},
    ],
)
async def test_search_invalid_request(
    hass, hass_ws_client, loaded_entry, aioclient_mock, params
):
    """Unknown categories and out of range paging are refused up front."""
    response = await _call(
        hass,
        hass_ws_client,
        "search",
        entry_id=loaded_entry.entry_id,
        query="x",
        **params,
    )
    assert not response["success"]
    assert response["error"]["code"] == "invalid_format"
    assert aioclient_mock.call_count == 0


@pytest.mark.parametrize(
    ("mock_kwargs", "message"),
    [
        ({"status": 500}, "HTTP 500"),
        ({"status": 429}, "rate limit"),
        ({"status": 404, "json": {"code": 404, "message": "gone"}}, "HTTP 404: gone"),
        ({"exc": aiohttp.ClientConnectionError("boom")}, "Cannot reach SoundCloud"),
        ({"exc": TimeoutError()}, "did not answer in time"),
        ({"text": "<html>not json</html>"}, "not JSON"),
        ({"json": {"unexpected": "shape"}}, "unexpected answer"),
    ],
)
async def test_search_service_error(
    hass, hass_ws_client, loaded_entry, aioclient_mock, mock_kwargs, message
):
    """Errors from SoundCloud reach the caller as service_error, no reauth."""
    aioclient_mock.get(f"{API}/tracks", **mock_kwargs)
    response = await _call(
        hass, hass_ws_client, "search", entry_id=loaded_entry.entry_id, query="x"
    )
    assert not response["success"]
    assert response["error"]["code"] == "service_error"
    assert message in response["error"]["message"]
    assert ACCESS_TOKEN not in response["error"]["message"]
    assert _reauth_flows(hass) == []


# --- auth -----------------------------------------------------------------


async def test_expired_token_is_refreshed(
    hass, hass_ws_client, loaded_entry, aioclient_mock
):
    """An expired token is refreshed first and the new one is used."""
    hass.config_entries.async_update_entry(
        loaded_entry, data={**loaded_entry.data, "token": token(expires_in=-60)}
    )
    aioclient_mock.post(
        OAUTH2_TOKEN,
        json={
            "access_token": "FRESH-ACCESS",
            "refresh_token": "FRESH-REFRESH",
            "expires_in": 3599,
        },
    )
    aioclient_mock.get(f"{API}/tracks", json={"collection": [api_track(111)]})
    response = await _call(
        hass, hass_ws_client, "search", entry_id=loaded_entry.entry_id, query="x"
    )
    assert response["success"]
    requests = _requests(aioclient_mock)
    assert [request[0] for request in requests] == ["POST", "GET"]
    assert requests[1][3] == "OAuth FRESH-ACCESS"
    assert loaded_entry.data["token"]["refresh_token"] == "FRESH-REFRESH"


@pytest.mark.parametrize("command", ["search", "browse", "play"])
async def test_refresh_refused_is_auth_failed_with_reauth(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, command
):
    """A refused refresh token gives auth_failed and starts a reauth flow."""
    hass.config_entries.async_update_entry(
        loaded_entry, data={**loaded_entry.data, "token": token(expires_in=-60)}
    )
    aioclient_mock.post(OAUTH2_TOKEN, status=400, json={"error": "invalid_grant"})
    params = {
        "search": {"query": "x"},
        "browse": {"item_id": "likes"},
        "play": {"entity_id": PLAYER_ENTITY_ID, "item_id": "track:111"},
    }[command]
    response = await _call(
        hass, hass_ws_client, command, entry_id=loaded_entry.entry_id, **params
    )
    await hass.async_block_till_done()
    assert not response["success"]
    assert response["error"]["code"] == "auth_failed"
    flows = _reauth_flows(hass)
    assert len(flows) == 1
    assert flows[0]["context"]["entry_id"] == loaded_entry.entry_id
    # Only the token endpoint was called; the API never saw the old token.
    assert [request[0] for request in _requests(aioclient_mock)] == ["POST"]


async def test_refresh_server_error_is_not_auth_failed(
    hass, hass_ws_client, loaded_entry, aioclient_mock
):
    """SoundCloud being down during a refresh does not ask the user to sign in."""
    hass.config_entries.async_update_entry(
        loaded_entry, data={**loaded_entry.data, "token": token(expires_in=-60)}
    )
    aioclient_mock.post(OAUTH2_TOKEN, status=503)
    response = await _call(
        hass, hass_ws_client, "search", entry_id=loaded_entry.entry_id, query="x"
    )
    assert response["error"]["code"] == "service_error"
    assert _reauth_flows(hass) == []


async def test_api_rejecting_token_is_auth_failed_with_reauth(
    hass, hass_ws_client, loaded_entry, aioclient_mock
):
    """A 401 from the API (a revoked token) also asks the user to sign in."""
    aioclient_mock.get(
        f"{API}/tracks", status=401, json={"code": 401, "message": "invalid token"}
    )
    response = await _call(
        hass, hass_ws_client, "search", entry_id=loaded_entry.entry_id, query="x"
    )
    await hass.async_block_till_done()
    assert response["error"]["code"] == "auth_failed"
    assert len(_reauth_flows(hass)) == 1


# --- browse ---------------------------------------------------------------


async def test_browse_root_by_default(
    hass, hass_ws_client, loaded_entry, aioclient_mock
):
    """Root lists the library folders without calling SoundCloud."""
    response = await _call(
        hass, hass_ws_client, "browse", entry_id=loaded_entry.entry_id
    )
    assert response["success"]
    result = response["result"]
    assert result["item_id"] == "root"
    assert result["count"] == 4
    assert result["next_href"] is None
    assert [
        (item["id"], item["title"], item["item_type"], item["can_browse"])
        for item in result["items"]
    ] == [
        ("likes", "Likes", "container", True),
        ("playlists", "Playlists", "container", True),
        ("followings", "Following", "container", True),
        ("recent", "Recently played", "container", True),
    ]
    assert not any(item["can_play"] for item in result["items"])
    assert aioclient_mock.call_count == 0


@pytest.mark.parametrize(
    ("item_id", "path", "collection", "query", "expected"),
    [
        (
            "likes",
            "/me/likes/tracks",
            [api_track(111, liked_at="2026/01/01 00:00:00 +0000")],
            {"access": "playable,preview,blocked"},
            TRACK_ITEM,
        ),
        (
            "playlists",
            "/me/playlists",
            [API_PLAYLIST],
            {"show_tracks": "false"},
            PLAYLIST_ITEM,
        ),
        ("followings", "/me/followings", [API_USER], {}, USER_ITEM),
        (
            "playlist:9",
            "/playlists/soundcloud:playlists:9/tracks",
            [api_track(111)],
            {"access": "playable,preview,blocked"},
            TRACK_ITEM,
        ),
        (
            "user:42:playlists",
            "/users/soundcloud:users:42/playlists",
            [API_PLAYLIST],
            {"show_tracks": "false"},
            PLAYLIST_ITEM,
        ),
    ],
)
async def test_browse(
    hass,
    hass_ws_client,
    loaded_entry,
    aioclient_mock,
    item_id,
    path,
    collection,
    query,
    expected,
):
    """Each browsable id maps to its API endpoint and item shape."""
    href = f"{API}{path}?cursor=next"
    aioclient_mock.get(
        f"{API}{path}", json={"collection": collection, "next_href": href}
    )
    response = await _call(
        hass,
        hass_ws_client,
        "browse",
        entry_id=loaded_entry.entry_id,
        item_id=item_id,
        limit=25,
    )
    assert response["success"]
    assert response["result"] == {
        "item_id": item_id,
        "count": 1,
        "items": [expected],
        "next_href": href,
    }
    assert _requests(aioclient_mock) == [
        (
            "GET",
            f"{API}{path}",
            {**query, "limit": "25", "linked_partitioning": "true"},
            f"OAuth {ACCESS_TOKEN}",
        )
    ]


async def test_browse_next_page(hass, hass_ws_client, loaded_entry, aioclient_mock):
    """Browse pages with next_href like search does."""
    href = f"{API}/me/likes/tracks?cursor=next"
    aioclient_mock.get(f"{API}/me/likes/tracks", json={"collection": []})
    response = await _call(
        hass,
        hass_ws_client,
        "browse",
        entry_id=loaded_entry.entry_id,
        item_id="likes",
        next_href=href,
    )
    assert response["result"]["next_href"] is None
    assert str(aioclient_mock.mock_calls[0][1]) == href


USER_PLAYLISTS_FOLDER = {
    "id": "user:42:playlists",
    "title": "Playlists",
    "artist": None,
    "album_art_uri": None,
    "duration": None,
    "item_type": "container",
    "can_play": False,
    "can_browse": True,
    "permalink_url": None,
    "reason": None,
}


@pytest.mark.parametrize(
    ("tracks", "user", "expected"),
    [
        # Uploads and playlists: the folder comes first.
        ([api_track(111)], {"playlist_count": 2}, [USER_PLAYLISTS_FOLDER, TRACK_ITEM]),
        # A profile of reposts and playlists only: no tracks, not empty.
        ([], {"playlist_count": 2}, [USER_PLAYLISTS_FOLDER]),
        # No playlists: just the tracks.
        ([api_track(111)], {"playlist_count": 0}, [TRACK_ITEM]),
        # Nothing at all is an empty list, not an error.
        ([], {"playlist_count": 0}, []),
        # No count in the answer: offer the folder rather than hide playlists.
        ([], {}, [USER_PLAYLISTS_FOLDER]),
    ],
)
async def test_browse_user_lists_playlists_folder_and_tracks(
    hass, hass_ws_client, loaded_entry, aioclient_mock, tracks, user, expected
):
    """A user is a folder of their playlists followed by their uploads."""
    href = f"{API}/users/soundcloud:users:42/tracks?cursor=next"
    aioclient_mock.get(
        f"{API}/users/soundcloud:users:42/tracks",
        json={"collection": tracks, "next_href": href},
    )
    aioclient_mock.get(
        f"{API}/users/soundcloud:users:42",
        json={"urn": "soundcloud:users:42", "username": "Artist A", **user},
    )
    response = await _call(
        hass,
        hass_ws_client,
        "browse",
        entry_id=loaded_entry.entry_id,
        item_id="user:42",
        limit=25,
    )
    assert response["success"], response
    assert response["result"] == {
        "item_id": "user:42",
        "count": len(expected),
        "items": expected,
        "next_href": href,
    }
    assert _requests(aioclient_mock) == [
        (
            "GET",
            f"{API}/users/soundcloud:users:42/tracks",
            {
                "access": "playable,preview,blocked",
                "limit": "25",
                "linked_partitioning": "true",
            },
            f"OAuth {ACCESS_TOKEN}",
        ),
        ("GET", f"{API}/users/soundcloud:users:42", {}, f"OAuth {ACCESS_TOKEN}"),
    ]


async def test_browse_user_next_page_is_tracks_only(
    hass, hass_ws_client, loaded_entry, aioclient_mock
):
    """Later pages of a user carry tracks; the folder is on the first only."""
    href = f"{API}/users/soundcloud:users:42/tracks?cursor=next"
    aioclient_mock.get(
        f"{API}/users/soundcloud:users:42/tracks",
        json={"collection": [api_track(111)]},
    )
    response = await _call(
        hass,
        hass_ws_client,
        "browse",
        entry_id=loaded_entry.entry_id,
        item_id="user:42",
        next_href=href,
    )
    assert response["result"]["items"] == [TRACK_ITEM]
    assert [str(request[1]) for request in aioclient_mock.mock_calls] == [href]


async def test_browse_user_error(hass, hass_ws_client, loaded_entry, aioclient_mock):
    """An unknown user is a service error, not an empty list."""
    aioclient_mock.get(f"{API}/users/soundcloud:users:42/tracks", status=404, json={})
    response = await _call(
        hass,
        hass_ws_client,
        "browse",
        entry_id=loaded_entry.entry_id,
        item_id="user:42",
    )
    assert response["error"]["code"] == "service_error"


@pytest.mark.parametrize(
    "item_id",
    [
        "track:111",
        "album:1",
        "playlist:abc",
        "playlist:9/../../me",
        "",
        "user:42:tracks",
        "user:abc:playlists",
        "playlist:9:playlists",
        "user:42:playlists/../../me",
    ],
)
async def test_browse_unknown_item(
    hass, hass_ws_client, loaded_entry, aioclient_mock, item_id
):
    """Ids that are not browsable are refused without a request."""
    response = await _call(
        hass, hass_ws_client, "browse", entry_id=loaded_entry.entry_id, item_id=item_id
    )
    assert response["error"]["code"] == "invalid_item"
    assert aioclient_mock.call_count == 0


# --- entry lookup -----------------------------------------------------------


@pytest.mark.parametrize("command", ["info", "search", "browse", "play"])
async def test_unknown_entry(hass, hass_ws_client, loaded_entry, command):
    """Every command reports an unknown entry id the same way."""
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
    """An unloaded entry answers not_loaded."""
    await hass.config_entries.async_unload(loaded_entry.entry_id)
    response = await _call(hass, hass_ws_client, "info", entry_id=loaded_entry.entry_id)
    assert response["error"]["code"] == "not_loaded"


# --- play -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "position", "as_next", "plays"),
    [
        # Current track is 3 of 10: insert at 4.
        ("play_now", 4, True, True),
        ("play_next", 4, True, False),
        # The queue has 10 tracks: append at the explicit position 11.
        ("add_to_queue", 11, False, False),
    ],
)
async def test_play_track_modes(
    hass,
    hass_ws_client,
    loaded_entry,
    aioclient_mock,
    sonos_player,
    speaker,
    coordinator,
    mode,
    position,
    as_next,
    plays,
):
    """Each mode sends the exact URI and DIDL to the right queue position."""
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
        mode=mode,
    )
    assert response["success"], response
    landed = position
    assert response["result"] == {
        "entity_id": PLAYER_ENTITY_ID,
        "item_id": "track:111",
        "mode": mode,
        "queue_position": landed,
        "queued": 1,
        "skipped": 0,
        "truncated": False,
    }

    # The exact strings, spelled out once in full.
    assert coordinator.avTransport.AddURIToQueue.call_args_list == [
        call(
            [
                ("InstanceID", 0),
                (
                    "EnqueuedURI",
                    (
                        "x-sonosapi-hls-static:track-%3esoundcloud%3atracks%3a111"
                        "?sid=160&flags=8232&sn=7"
                    ),
                ),
                (
                    "EnqueuedURIMetaData",
                    (
                        '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/"'
                        ' xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"'
                        ' xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/"'
                        ' xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
                        '<item id="10032028track-%3esoundcloud%3atracks%3a111"'
                        ' parentID="10032028track-%3esoundcloud%3atracks%3a111"'
                        ' restricted="true">'
                        "<dc:title>Song One</dc:title>"
                        "<dc:creator>Artist A</dc:creator>"
                        "<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
                        '<desc id="cdudn"'
                        ' nameSpace="urn:schemas-rinconnetworks-com:metadata-1-0/">'
                        "SA_RINCON40967_X_#Svc40967-abcd1234-Token</desc>"
                        "</item></DIDL-Lite>"
                    ),
                ),
                ("DesiredFirstTrackNumberEnqueued", position),
                ("EnqueueAsNext", int(as_next)),
            ],
            timeout=30,
        )
    ]
    if plays:
        # play_from_queue takes a 0-based index.
        coordinator.play_from_queue.assert_called_once_with(landed - 1)
    else:
        coordinator.play_from_queue.assert_not_called()

    # The command went to the group coordinator, not to the speaker itself.
    speaker.avTransport.AddURIToQueue.assert_not_called()
    speaker.play_from_queue.assert_not_called()
    # Play never touches volume.
    assert _volume_calls(speaker, coordinator) == []
    # The speaker was called in the executor, never on the event loop.
    assert coordinator.on_event_loop == [False]


async def test_play_default_mode_is_play_now(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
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


async def test_play_escapes_metadata(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """Markup characters in the title and artist are escaped in the DIDL."""
    aioclient_mock.get(
        f"{API}/tracks/soundcloud:tracks:111",
        json=api_track(111, title="Tom & Jerry <3", metadata_artist='A "B" & C'),
    )
    await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
        mode="add_to_queue",
    )
    assert coordinator.avTransport.AddURIToQueue.call_args_list == [
        enqueue_call(
            111,
            11,
            as_next=False,
            title="Tom &amp; Jerry &lt;3",
            artist='A "B" &amp; C',
        )
    ]


async def test_play_uses_option_overrides(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """Changed options apply to the next play without a reload."""
    hass.config_entries.async_update_entry(
        loaded_entry, options={CONF_SN: 25, CONF_ACCOUNT_ID: "0a1b2c3d"}
    )
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
    await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
    )
    args = dict(coordinator.avTransport.AddURIToQueue.call_args.args[0])
    assert args["EnqueuedURI"] == track_uri(111, sn=25)
    assert args["EnqueuedURIMetaData"] == track_didl(111, account_id="0a1b2c3d")


async def test_play_without_account_id_sends_bare_uri(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """With no account id known, the URI goes out with empty metadata."""
    hass.config_entries.async_update_entry(
        loaded_entry, options={CONF_SN: 25, CONF_ACCOUNT_ID: ""}
    )
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
    )
    assert response["success"]
    args = dict(coordinator.avTransport.AddURIToQueue.call_args.args[0])
    assert args["EnqueuedURI"] == track_uri(111, sn=25)
    assert args["EnqueuedURIMetaData"] == ""


@pytest.mark.parametrize(
    "overrides", [{"access": "preview"}, {"access": "blocked"}, {"streamable": False}]
)
async def test_play_unplayable_track(
    hass,
    hass_ws_client,
    loaded_entry,
    aioclient_mock,
    sonos_player,
    coordinator,
    overrides,
):
    """A track the account cannot play in full is refused before the speaker."""
    aioclient_mock.get(
        f"{API}/tracks/soundcloud:tracks:111", json=api_track(111, **overrides)
    )
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
    )
    assert response["error"]["code"] == "not_playable"
    coordinator.avTransport.AddURIToQueue.assert_not_called()


@pytest.mark.parametrize("item_id", ["user:42", "likes", "111", "track:abc", "track:"])
async def test_play_invalid_item(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, item_id
):
    """Only tracks and playlists can be played."""
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id=item_id,
    )
    assert response["error"]["code"] == "invalid_item"
    assert aioclient_mock.call_count == 0


async def test_play_track_not_found(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    aioclient_mock.get(
        f"{API}/tracks/soundcloud:tracks:111",
        status=404,
        json={"code": 404, "message": "not found"},
    )
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
    )
    assert response["error"]["code"] == "service_error"
    coordinator.avTransport.AddURIToQueue.assert_not_called()


@pytest.mark.parametrize(
    ("mode", "calls", "first", "plays_index"),
    [
        (
            "play_now",
            [(1, 4, True), (3, 5, True), (4, 6, True)],
            4,
            3,
        ),
        (
            "play_next",
            [(1, 4, True), (3, 5, True), (4, 6, True)],
            4,
            None,
        ),
        (
            "add_to_queue",
            [(1, 11, False), (3, 12, False), (4, 13, False)],
            11,
            None,
        ),
    ],
)
async def test_play_playlist_enqueues_tracks_one_by_one(
    hass,
    hass_ws_client,
    loaded_entry,
    aioclient_mock,
    sonos_player,
    speaker,
    coordinator,
    mode,
    calls,
    first,
    plays_index,
):
    """A playlist is read from the API and its playable tracks go in in order."""
    aioclient_mock.get(
        f"{API}/playlists/soundcloud:playlists:9/tracks",
        json={
            "collection": [
                api_track(1, title="One"),
                api_track(2, title="Two", access="preview"),
                api_track(3, title="Three"),
                api_track(4, title="Four"),
            ]
        },
    )
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="playlist:9",
        mode=mode,
    )
    assert response["success"], response
    assert response["result"] == {
        "entity_id": PLAYER_ENTITY_ID,
        "item_id": "playlist:9",
        "mode": mode,
        "queue_position": first,
        "queued": 3,
        "skipped": 1,
        "truncated": False,
    }
    titles = {1: "One", 3: "Three", 4: "Four"}
    assert coordinator.avTransport.AddURIToQueue.call_args_list == [
        enqueue_call(track_id, position, as_next=as_next, title=titles[track_id])
        for track_id, position, as_next in calls
    ]
    if plays_index is None:
        coordinator.play_from_queue.assert_not_called()
    else:
        coordinator.play_from_queue.assert_called_once_with(plays_index)
        # Playback starts right after the first track is queued.
        names = [name for name, _, _ in coordinator.mock_calls]
        first_enqueue = names.index("avTransport.AddURIToQueue")
        assert names.index("play_from_queue") < names.index(
            "avTransport.AddURIToQueue", first_enqueue + 1
        )
    assert _requests(aioclient_mock)[0][2] == {
        "access": "playable,preview,blocked",
        "limit": "200",
        "linked_partitioning": "true",
    }
    assert _volume_calls(speaker, coordinator) == []
    assert coordinator.on_event_loop == [False, False, False]


async def test_play_playlist_follows_pages_and_caps_at_200(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """Pages are followed until 200 tracks; the rest is reported as truncated."""
    base = f"{API}/playlists/soundcloud:playlists:9/tracks"
    pages = {
        None: (range(150), f"{base}?cursor=2"),
        "2": (range(150, 300), f"{base}?cursor=3"),
    }

    async def respond(method, url, data):
        from pytest_homeassistant_custom_component.test_util.aiohttp import (  # noqa: PLC0415
            AiohttpClientMockResponse,
        )

        ids, next_href = pages[url.query.get("cursor")]
        return AiohttpClientMockResponse(
            method,
            url,
            json={
                "collection": [api_track(i) for i in ids],
                "next_href": next_href,
            },
        )

    aioclient_mock.get(base, side_effect=respond)
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="playlist:9",
        mode="add_to_queue",
    )
    assert response["success"], response
    assert response["result"]["queued"] == 200
    assert response["result"]["truncated"] is True
    assert coordinator.avTransport.AddURIToQueue.call_count == 200
    # Two pages were enough; the third was never asked for. The one request
    # after them describes the playlist for the recently played list.
    assert aioclient_mock.call_count == 3
    last = dict(coordinator.avTransport.AddURIToQueue.call_args.args[0])
    assert last["EnqueuedURI"] == track_uri(199)


async def test_play_playlist_refuses_foreign_next_page(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """A next link pointing away from SoundCloud is not followed."""
    aioclient_mock.get(
        f"{API}/playlists/soundcloud:playlists:9/tracks",
        json={
            "collection": [api_track(1)],
            "next_href": "https://evil.example/steal",
        },
    )
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="playlist:9",
    )
    assert response["error"]["code"] == "invalid_item"
    assert aioclient_mock.call_count == 1
    coordinator.avTransport.AddURIToQueue.assert_not_called()


async def test_play_playlist_with_nothing_playable(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    aioclient_mock.get(
        f"{API}/playlists/soundcloud:playlists:9/tracks",
        json={"collection": [api_track(1, access="blocked")]},
    )
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="playlist:9",
    )
    assert response["error"]["code"] == "not_playable"
    coordinator.avTransport.AddURIToQueue.assert_not_called()


async def test_play_playlist_skips_tracks_the_speaker_refuses(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """A refused track in the middle is skipped and counted; order is kept."""
    aioclient_mock.get(
        f"{API}/playlists/soundcloud:playlists:9/tracks",
        json={"collection": [api_track(1), api_track(2), api_track(3)]},
    )
    original = coordinator.avTransport.AddURIToQueue.side_effect

    refusal = SoCoUPnPException("UPnP Error 800", "800", "<xml/>")

    def refuse_second(args, **kwargs):
        if "tracks%3a2?" in dict(args)["EnqueuedURI"]:
            raise refusal
        return original(args, **kwargs)

    coordinator.avTransport.AddURIToQueue.side_effect = refuse_second
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="playlist:9",
        mode="play_next",
    )
    assert response["success"], response
    assert response["result"]["queued"] == 2
    assert response["result"]["skipped"] == 1
    positions = [
        dict(c.args[0])["DesiredFirstTrackNumberEnqueued"]
        for c in coordinator.avTransport.AddURIToQueue.call_args_list
    ]
    # Track 3 takes the slot track 2 did not get.
    assert positions == [4, 5, 5]


@pytest.mark.parametrize("mode", ["play_now", "play_next", "add_to_queue"])
async def test_play_reports_the_speakers_position_not_a_computed_one(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator, mode
):
    """queue_position is FirstTrackNumberEnqueued, whatever was asked for."""
    coordinator.lands_at = coordinator.reports = 6
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
        mode=mode,
    )
    assert response["result"]["queue_position"] == 6
    if mode == "play_now":
        coordinator.play_from_queue.assert_called_once_with(5)
    # Without shuffle the speaker's answer is taken as it is.
    coordinator.get_queue.assert_not_called()


@pytest.mark.parametrize(
    ("mode", "position", "as_next", "reports", "lands_at", "plays_index"),
    [
        # The house test: appended with shuffle on, the speaker answered 2
        # and the track was somewhere else in the queue.
        ("add_to_queue", 11, False, 2, 8, None),
        # The speaker's answer and the queue agree.
        ("add_to_queue", 11, False, 11, 11, None),
        ("play_next", 4, True, 4, 4, None),
        ("play_now", 4, True, 4, 4, 3),
        # They disagree: report the queue, start what the speaker named.
        ("play_next", 4, True, 4, 9, None),
        ("play_now", 4, True, 4, 9, 3),
        ("play_now", 4, True, 2, 1, 1),
    ],
)
async def test_play_with_shuffle_on_reports_where_the_track_is(
    hass,
    hass_ws_client,
    loaded_entry,
    aioclient_mock,
    sonos_player,
    speaker,
    coordinator,
    monkeypatch,
    mode,
    position,
    as_next,
    reports,
    lands_at,
    plays_index,
):
    """With shuffle on, queue_position is checked against the queue itself."""
    # Small pages, so the ten track queue is read in several requests.
    monkeypatch.setattr("custom_components.sonos_music.client.QUEUE_PAGE_SIZE", 4)
    coordinator.shuffle = True
    coordinator.reports = reports
    coordinator.lands_at = lands_at
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
        mode=mode,
    )
    assert response["success"], response
    assert response["result"]["queue_position"] == lands_at
    assert coordinator.queue[lands_at - 1] == track_uri(111)
    assert len(coordinator.queue) == 11

    # Insert after the current track (3 of 10) and ask to be played next, or
    # append at the explicit end position.
    assert coordinator.avTransport.AddURIToQueue.call_args_list == [
        enqueue_call(111, position, as_next=as_next)
    ]
    if plays_index is None:
        coordinator.play_from_queue.assert_not_called()
    else:
        coordinator.play_from_queue.assert_called_once_with(plays_index)
    # The queue was read whole before and after: 3 pages, then 3 pages.
    assert [
        (queue_call.kwargs["start"], queue_call.kwargs["max_items"])
        for queue_call in coordinator.get_queue.call_args_list
    ] == [(0, 4), (4, 4), (8, 4), (0, 4), (4, 4), (8, 4)]
    assert _volume_calls(speaker, coordinator) == []
    assert not any(coordinator.on_event_loop)


async def test_play_with_shuffle_on_and_unreadable_queue(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """A queue that cannot be read leaves the speaker's answer in place."""
    coordinator.shuffle = True
    coordinator.get_queue.side_effect = OSError("no queue")
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
        mode="add_to_queue",
    )
    assert response["result"]["queue_position"] == 11
    assert response["result"]["queued"] == 1


async def test_play_with_unreadable_play_mode(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """A speaker that does not tell its play mode still plays."""
    type(coordinator).shuffle = PropertyMock(side_effect=KeyError("PlayMode"))
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
    )
    assert response["result"]["queue_position"] == 4
    coordinator.get_queue.assert_not_called()


async def test_play_playlist_with_shuffle_on(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """Only the first track of a playlist is looked up in the queue."""
    coordinator.shuffle = True
    aioclient_mock.get(
        f"{API}/playlists/soundcloud:playlists:9/tracks",
        json={"collection": [api_track(1), api_track(2), api_track(3)]},
    )

    def lands(args, **kwargs):
        # The first track goes to slot 8 though the speaker answers 2.
        first = not coordinator.avTransport.AddURIToQueue.call_count > 1
        coordinator.queue.insert(7 if first else 10, dict(args)["EnqueuedURI"])
        return {"FirstTrackNumberEnqueued": "2" if first else "12"}

    coordinator.avTransport.AddURIToQueue.side_effect = lands
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="playlist:9",
        mode="add_to_queue",
    )
    assert response["result"]["queue_position"] == 8
    assert response["result"]["queued"] == 3
    assert coordinator.get_queue.call_count == 2


async def test_add_to_queue_with_shuffle_on_goes_to_the_end(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """
    The house test: 44 tracks, shuffle on, the current track is 43.

    play_next goes to 44. add_to_queue then asks for the explicit position
    46 (not 0, which a shuffling speaker takes as "after the current
    track"), so the play_next track stays at 44.
    """
    coordinator.shuffle = True
    coordinator.queue = [f"x-file-cifs://nas/music/{n}.mp3" for n in range(1, 45)]
    coordinator.queue_size = 44
    coordinator.get_current_track_info.return_value = {"playlist_position": "43"}
    original = coordinator.avTransport.AddURIToQueue.side_effect

    def shuffling_speaker(args, **kwargs):
        # What the speaker did in the house: 0 means after the current track.
        if not dict(args)["DesiredFirstTrackNumberEnqueued"]:
            coordinator.lands_at = coordinator.reports = 44
        return original(args, **kwargs)

    coordinator.avTransport.AddURIToQueue.side_effect = shuffling_speaker
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:222", json=api_track(222))

    async def play(item_id, mode):
        response = await _call(
            hass,
            hass_ws_client,
            "play",
            entry_id=loaded_entry.entry_id,
            entity_id=PLAYER_ENTITY_ID,
            item_id=item_id,
            mode=mode,
        )
        assert response["success"], response
        return response["result"]["queue_position"]

    assert await play("track:111", "play_next") == 44
    coordinator.queue_size = 45
    assert await play("track:222", "add_to_queue") == 46

    assert coordinator.avTransport.AddURIToQueue.call_args_list == [
        enqueue_call(111, 44, as_next=True),
        enqueue_call(222, 46, as_next=False),
    ]
    assert coordinator.queue[43:] == [
        track_uri(111),
        "x-file-cifs://nas/music/44.mp3",
        track_uri(222),
    ]
    coordinator.play_from_queue.assert_not_called()
    assert not any(coordinator.on_event_loop)


@pytest.mark.parametrize("shuffle", [False, True])
async def test_add_playlist_to_queue_keeps_order_at_the_end(
    hass,
    hass_ws_client,
    loaded_entry,
    aioclient_mock,
    sonos_player,
    coordinator,
    shuffle,
):
    """Each track of a playlist goes one behind the one before, at the end."""
    coordinator.shuffle = shuffle
    aioclient_mock.get(
        f"{API}/playlists/soundcloud:playlists:9/tracks",
        json={"collection": [api_track(1), api_track(2), api_track(3)]},
    )
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="playlist:9",
        mode="add_to_queue",
    )
    assert response["success"], response
    assert response["result"]["queue_position"] == 11
    assert response["result"]["queued"] == 3
    assert coordinator.avTransport.AddURIToQueue.call_args_list == [
        enqueue_call(1, 11, as_next=False),
        enqueue_call(2, 12, as_next=False),
        enqueue_call(3, 13, as_next=False),
    ]
    assert coordinator.queue[10:] == [track_uri(1), track_uri(2), track_uri(3)]
    assert not any(coordinator.on_event_loop)


async def test_add_playlist_to_queue_skips_a_refused_track(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """A refused track leaves no gap: the next one takes its end position."""
    aioclient_mock.get(
        f"{API}/playlists/soundcloud:playlists:9/tracks",
        json={"collection": [api_track(1), api_track(2), api_track(3)]},
    )
    original = coordinator.avTransport.AddURIToQueue.side_effect

    refusal = SoCoUPnPException("UPnP Error 800", "800", "<xml/>")

    def refuse_second(args, **kwargs):
        if "tracks%3a2?" in dict(args)["EnqueuedURI"]:
            raise refusal
        return original(args, **kwargs)

    coordinator.avTransport.AddURIToQueue.side_effect = refuse_second
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="playlist:9",
        mode="add_to_queue",
    )
    assert response["success"], response
    assert response["result"]["queued"] == 2
    assert response["result"]["skipped"] == 1
    positions = [
        dict(c.args[0])["DesiredFirstTrackNumberEnqueued"]
        for c in coordinator.avTransport.AddURIToQueue.call_args_list
    ]
    assert positions == [11, 12, 12]
    assert coordinator.queue[10:] == [track_uri(1), track_uri(3)]


@pytest.mark.parametrize("shuffle", [False, True])
@pytest.mark.parametrize("queue_size", [OSError("no answer"), None])
async def test_add_to_queue_without_queue_length_falls_back_to_append(
    hass,
    hass_ws_client,
    loaded_entry,
    aioclient_mock,
    sonos_player,
    coordinator,
    shuffle,
    queue_size,
):
    """A queue length that cannot be read leaves appending to the speaker (0)."""
    coordinator.shuffle = shuffle
    if isinstance(queue_size, Exception):
        del coordinator.queue_size
        type(coordinator).queue_size = PropertyMock(side_effect=queue_size)
    else:
        coordinator.queue_size = queue_size
    # The fake speaker's own append goes behind its ten tracks.
    coordinator.avTransport.AddURIToQueue.side_effect = lambda args, **_: (
        coordinator.queue.append(dict(args)["EnqueuedURI"])
        or {"FirstTrackNumberEnqueued": str(len(coordinator.queue))}
    )
    aioclient_mock.get(
        f"{API}/playlists/soundcloud:playlists:9/tracks",
        json={"collection": [api_track(1), api_track(2)]},
    )
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="playlist:9",
        mode="add_to_queue",
    )
    assert response["success"], response
    assert response["result"]["queue_position"] == 11
    assert response["result"]["queued"] == 2
    assert coordinator.avTransport.AddURIToQueue.call_args_list == [
        enqueue_call(1, 0, as_next=False),
        enqueue_call(2, 0, as_next=False),
    ]


async def test_play_position_is_clamped_to_queue(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """A stale position (TV or radio playing) never points past the queue."""
    coordinator.get_current_track_info.return_value = {
        "playlist_position": "NOT_IMPLEMENTED"
    }
    coordinator.queue_size = 0
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
    await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
    )
    args = dict(coordinator.avTransport.AddURIToQueue.call_args.args[0])
    assert args["DesiredFirstTrackNumberEnqueued"] == 1
    coordinator.play_from_queue.assert_called_once_with(0)


async def test_play_ungrouped_speaker(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, speaker
):
    """A speaker that reports no group is its own coordinator."""
    speaker.group = None
    speaker.get_current_track_info.return_value = {"playlist_position": "1"}
    speaker.queue_size = 1
    speaker.avTransport.AddURIToQueue.return_value = {"FirstTrackNumberEnqueued": "2"}
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id=PLAYER_ENTITY_ID,
        item_id="track:111",
    )
    assert response["success"]
    speaker.play_from_queue.assert_called_once_with(1)
    assert _volume_calls(speaker) == []


async def test_play_falls_back_to_speaker_ip(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator
):
    """Without the Sonos integration's speaker object, the device IP is used."""
    sonos_player.runtime_data = None
    fallback = coordinator
    fallback.group.coordinator = coordinator
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
    with pytest.MonkeyPatch.context() as patcher:
        seen = []

        def make(host):
            seen.append(host)
            return fallback

        patcher.setattr("custom_components.sonos_music.player.SoCo", make)
        response = await _call(
            hass,
            hass_ws_client,
            "play",
            entry_id=loaded_entry.entry_id,
            entity_id=PLAYER_ENTITY_ID,
            item_id="track:111",
        )
    assert response["success"]
    assert seen == [HOST]


async def test_play_unknown_player(hass, hass_ws_client, loaded_entry, aioclient_mock):
    response = await _call(
        hass,
        hass_ws_client,
        "play",
        entry_id=loaded_entry.entry_id,
        entity_id="media_player.nope",
        item_id="track:111",
    )
    assert response["error"]["code"] == "player_not_found"
    assert aioclient_mock.call_count == 0


async def test_play_non_sonos_player(hass, hass_ws_client, loaded_entry):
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


async def test_play_invalid_mode(hass, hass_ws_client, loaded_entry, sonos_player):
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


@pytest.mark.parametrize(
    "error",
    [SoCoUPnPException("UPnP Error 714", "714", "<xml/>"), OSError("unreachable")],
)
async def test_play_failure(
    hass, hass_ws_client, loaded_entry, aioclient_mock, sonos_player, coordinator, error
):
    """The speaker refusing the first track is play_failed."""
    coordinator.avTransport.AddURIToQueue.side_effect = error
    aioclient_mock.get(f"{API}/tracks/soundcloud:tracks:111", json=api_track(111))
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

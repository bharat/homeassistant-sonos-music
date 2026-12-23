"""
Spotify search through Home Assistant's own Spotify integration.

Sonos Music holds no Spotify login. A search is sent with the client the
Spotify integration keeps for its config entry, and the results are named
the way that integration names items in the media browser
(``spotify://<entry id>/spotify:track:<id>`` with the type
``spotify://track``), so a card plays and opens them like browsed items.

Nothing is imported from the Spotify integration or from its library: both
are absent when the user has not set Spotify up. Everything that depends on
their internals is in ``_async_spotify_get``.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from yarl import URL

from .const import (
    ERR_AUTH_FAILED,
    ERR_MULTIPLE_ENTRIES,
    ERR_NOT_FOUND,
    ERR_NOT_LOADED,
    ERR_SERVICE_ERROR,
    SPOTIFY_CATEGORIES,
    SPOTIFY_DOMAIN,
    SPOTIFY_MAX_OFFSET,
    SPOTIFY_MEDIA_PREFIX,
)

if TYPE_CHECKING:
    from collections.abc import Callable

HTTP_UNAUTHORIZED = 401


class SpotifySearchError(HomeAssistantError):
    """A Spotify search failed. ``code`` is the WebSocket error code."""

    def __init__(self, code: str, message: str) -> None:
        """Keep the WebSocket error code next to the message."""
        super().__init__(message)
        self.code = code


@callback
def async_spotify_entry(hass: HomeAssistant, entry_id: str | None) -> ConfigEntry:
    """
    Return the loaded Spotify config entry to search with.

    Without an entry id it is the only loaded entry of the Spotify
    integration. An id is also accepted in the lower case that the media
    browser's ids carry it in.
    """
    entries = hass.config_entries.async_entries(SPOTIFY_DOMAIN)
    if entry_id is not None:
        entry = next(
            (e for e in entries if e.entry_id.lower() == entry_id.lower()), None
        )
        if entry is None:
            raise SpotifySearchError(ERR_NOT_FOUND, f"No Spotify entry {entry_id}")
        if entry.state is not ConfigEntryState.LOADED:
            raise SpotifySearchError(
                ERR_NOT_LOADED, f"Spotify entry {entry.title} is not loaded"
            )
        return entry
    if not entries:
        raise SpotifySearchError(
            ERR_NOT_FOUND,
            "Home Assistant's Spotify integration is not set up. Add it under "
            "Settings, Devices and services",
        )
    loaded = [e for e in entries if e.state is ConfigEntryState.LOADED]
    if not loaded:
        raise SpotifySearchError(ERR_NOT_LOADED, "No Spotify entry is loaded")
    if len(loaded) > 1:
        raise SpotifySearchError(
            ERR_MULTIPLE_ENTRIES,
            "More than one Spotify entry is loaded. Pass spotify_entry_id",
        )
    return loaded[0]


async def _async_spotify_get(
    entry: ConfigEntry, path: str, params: dict[str, Any]
) -> dict[str, Any]:
    """
    Send a GET request to Spotify's Web API as a Spotify config entry.

    This is the one place that relies on internals: the client is
    ``entry.runtime_data.coordinator.client`` (where the Spotify
    integration's own media browser takes it from), and the request goes
    through that client's ``_get``, which refreshes the token and returns
    the response text. The library's public ``search`` is not used because
    it has no offset and its models drop the artwork of tracks and artists.
    The access token stays inside the client.
    """
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    get = getattr(getattr(coordinator, "client", None), "_get", None)
    if not callable(get):
        raise SpotifySearchError(
            ERR_SERVICE_ERROR,
            "This version of Home Assistant's Spotify integration does not hold "
            "its client where Sonos Music expects it. Please report this",
        )
    try:
        text = await get(path, params=params)
    # The library's exception classes cannot be named without importing it.
    except Exception as err:
        msg = f"Spotify request failed: {type(err).__name__}: {err}"
        raise SpotifySearchError(ERR_SERVICE_ERROR, msg) from err
    try:
        answer = json.loads(text)
    except (TypeError, ValueError) as err:
        msg = "Spotify sent an answer that is not JSON"
        raise SpotifySearchError(ERR_SERVICE_ERROR, msg) from err
    if not isinstance(answer, dict):
        msg = "Spotify sent an answer that is not an object"
        raise SpotifySearchError(ERR_SERVICE_ERROR, msg)
    # The client returns Spotify's error answers as text like any other.
    if isinstance(error := answer.get("error"), dict):
        status = error.get("status")
        code = ERR_AUTH_FAILED if status == HTTP_UNAUTHORIZED else ERR_SERVICE_ERROR
        msg = f"Spotify answered {status}: {error.get('message')}"
        raise SpotifySearchError(code, msg)
    return answer


def _str(value: Any) -> str | None:
    """Return a non-empty string, or None."""
    return value if isinstance(value, str) and value else None


def _image(raw: dict[str, Any]) -> str | None:
    """Return the first (largest) image of an object, like the media browser."""
    images = raw.get("images")
    if isinstance(images, list) and images and isinstance(images[0], dict):
        return _str(images[0].get("url"))
    return None


def _names(raw: dict[str, Any]) -> str | None:
    """Return the artists of a track or album as one string."""
    artists = raw.get("artists")
    if not isinstance(artists, list):
        return None
    names = [
        name for a in artists if isinstance(a, dict) and (name := _str(a.get("name")))
    ]
    return ", ".join(names) or None


def _map_item(
    raw: Any, kind: str, media_id: Callable[[str], str]
) -> dict[str, Any] | None:
    """
    Map a Spotify object to an item, or None when it cannot be addressed.

    Spotify lists removed playlists as null, and a local file has no id.
    """
    if not isinstance(raw, dict) or raw.get("is_local"):
        return None
    spotify_id = _str(raw.get("id"))
    title = _str(raw.get("name"))
    if spotify_id is None or title is None:
        return None
    uri = f"spotify:{kind}:{spotify_id}"
    urls = raw.get("external_urls")
    duration = raw.get("duration_ms")
    item: dict[str, Any] = {
        "id": media_id(uri),
        "type": f"{SPOTIFY_MEDIA_PREFIX}{kind}",
        "uri": uri,
        "title": title,
        "artist": _names(raw),
        "album_art_uri": _image(raw),
        "duration": None,
        "item_type": kind,
        "can_play": True,
        "can_browse": kind != "track",
        "permalink_url": _str(urls.get("spotify")) if isinstance(urls, dict) else None,
    }
    if kind == "track":
        item["duration"] = duration // 1000 if isinstance(duration, int) else None
        album = raw.get("album")
        album = album if isinstance(album, dict) else {}
        album_id = _str(album.get("id"))
        item["album_art_uri"] = _image(album)
        item["album"] = _str(album.get("name"))
        item["album_id"] = media_id(f"spotify:album:{album_id}") if album_id else None
        number = raw.get("track_number")
        item["track_number"] = number if isinstance(number, int) else None
    elif kind == "playlist":
        owner = raw.get("owner")
        item["artist"] = (
            _str(owner.get("display_name")) if isinstance(owner, dict) else None
        )
    return item


async def async_spotify_search(  # noqa: PLR0913
    hass: HomeAssistant,
    *,
    entry_id: str | None,
    category: str,
    query: str,
    limit: int,
    token: str | None,
) -> dict[str, Any]:
    """
    Search Spotify for one kind of item and return one page.

    The paging token is the offset of the page as a string. The link in
    Spotify's own answer is not followed.
    """
    entry = async_spotify_entry(hass, entry_id)
    try:
        offset = int(token) if token is not None else 0
    except ValueError:
        offset = -1
    if not 0 <= offset <= SPOTIFY_MAX_OFFSET:
        raise SpotifySearchError(ERR_SERVICE_ERROR, f"Not a paging token: {token}")
    kind = SPOTIFY_CATEGORIES[category]
    answer = await _async_spotify_get(
        entry,
        "v1/search",
        {"q": query, "type": kind, "limit": limit, "offset": offset},
    )
    page = answer.get(category)
    page = page if isinstance(page, dict) else {}
    raws = page.get("items")
    raws = raws if isinstance(raws, list) else []

    # Built the way the Spotify integration builds a browsed item's id, which
    # puts the entry id in lower case.
    base = URL(f"{SPOTIFY_MEDIA_PREFIX}{entry.entry_id}")

    def media_id(uri: str) -> str:
        return str(base.with_name(uri))

    items = [
        item for raw in raws if (item := _map_item(raw, kind, media_id)) is not None
    ]
    following = offset + limit
    total = page.get("total")
    return {
        "spotify_entry_id": entry.entry_id,
        "category": category,
        "query": query,
        "count": len(items),
        "items": items,
        "next": str(following)
        if page.get("next") and raws and following <= SPOTIFY_MAX_OFFSET
        else None,
        "total": total if isinstance(total, int) else None,
    }

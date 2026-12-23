"""
SoundCloud public API client for Sonos Music.

Async, on Home Assistant's shared aiohttp session. Search and the user's
library come from here; playback does not (the speaker streams through the
SoundCloud account linked in the Sonos app).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import aiohttp
from homeassistant.exceptions import (
    HomeAssistantError,
    OAuth2TokenRequestError,
    OAuth2TokenRequestReauthError,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from yarl import URL

from .const import (
    API_BASE,
    API_HOST,
    API_MAX_LIMIT,
    API_SCHEME,
    API_TIMEOUT,
    CATEGORY_PLAYLISTS,
    CATEGORY_TRACKS,
    CATEGORY_USERS,
    FOLLOWINGS_ITEM_ID,
    ITEM_TYPE_CONTAINER,
    ITEM_TYPE_PLAYLIST,
    ITEM_TYPE_TRACK,
    ITEM_TYPE_USER,
    LIKES_ITEM_ID,
    PLAYLISTS_ITEM_ID,
    REASON_BLOCKED,
    REASON_NOT_STREAMABLE,
    REASON_PREVIEW_ONLY,
    RECENT_ITEM_ID,
    ROOT_ITEM_ID,
    USER_PLAYLISTS_SUFFIX,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session

_LOGGER = logging.getLogger(__name__)

HTTP_UNAUTHORIZED = 401
HTTP_NOT_FOUND = 404
HTTP_TOO_MANY_REQUESTS = 429
HTTP_ERROR = 400

# Ask for every track, also the ones this account cannot play in full, so
# they can be shown as unavailable instead of silently missing.
ACCESS_ALL = "playable,preview,blocked"

ITEM_ID_PATTERN = re.compile(r"^(track|playlist|user):(\d+)$")
USER_PLAYLISTS_PATTERN = re.compile(rf"^user:(\d+):{USER_PLAYLISTS_SUFFIX}$")
ARTWORK_SIZE_PATTERN = re.compile(r"-large(\.\w+)(\?.*)?$")

type Mapper = Callable[[Any], dict[str, Any] | None]


class SoundCloudError(HomeAssistantError):
    """SoundCloud returned an error, or could not be reached."""


class SoundCloudAuthError(SoundCloudError):
    """SoundCloud rejected the login. The user has to sign in again."""


class InvalidItemError(SoundCloudError):
    """An item id or paging link in a request is not one this API gave out."""


@dataclass(frozen=True, slots=True)
class Page:
    """One page of items and the link to the next page, if any."""

    items: list[dict[str, Any]]
    next_href: str | None


def parse_item_id(item_id: str, *kinds: str) -> tuple[str, str]:
    """Split ``track:123`` into kind and numeric id, checking the kind."""
    match = ITEM_ID_PATTERN.match(item_id)
    if match is None or (kinds and match.group(1) not in kinds):
        msg = f"Unknown item id {item_id}"
        raise InvalidItemError(msg)
    return match.group(1), match.group(2)


def numeric_id(raw: Mapping[str, Any], kind: str) -> str | None:
    """
    Return the numeric id of an API object.

    The API identifies objects by URN (``soundcloud:tracks:123``). Older
    responses carry a numeric ``id`` as well; either will do. Objects with
    another kind of URN (stations, for example) have no numeric id.
    """
    urn = raw.get("urn")
    if isinstance(urn, str):
        match = re.match(rf"^soundcloud:{kind}:(\d+)$", urn)
        return match.group(1) if match else None
    legacy = raw.get("id")
    if isinstance(legacy, int) and not isinstance(legacy, bool):
        return str(legacy)
    if isinstance(legacy, str) and legacy.isdecimal():
        return legacy
    return None


def _text(value: Any) -> str | None:
    """Return a non-empty string, or None."""
    return value if isinstance(value, str) and value else None


def _seconds(milliseconds: Any) -> int | None:
    """Convert the API's milliseconds to whole seconds."""
    if isinstance(milliseconds, bool) or not isinstance(milliseconds, int | float):
        return None
    return round(milliseconds / 1000)


def _artwork(url: Any) -> str | None:
    """Return an image URL in the 500 by 500 size instead of 100 by 100."""
    if (text := _text(url)) is None:
        return None
    return ARTWORK_SIZE_PATTERN.sub(r"-t500x500\1\2", text)


def _user(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return the owner of a track or playlist, or an empty mapping."""
    user = raw.get("user")
    return user if isinstance(user, dict) else {}


def unplayable_reason(raw: Mapping[str, Any]) -> str | None:
    """
    Return why a track cannot be played in full, or None if it can.

    ``access`` is what the public API documents. ``policy`` is not in the
    public schema but is honored when a response carries it.
    """
    access = raw.get("access")
    policy = raw.get("policy")
    if access == "blocked" or policy == "BLOCK":
        return REASON_BLOCKED
    if access == "preview" or policy == "SNIP":
        return REASON_PREVIEW_ONLY
    if raw.get("streamable") is False:
        return REASON_NOT_STREAMABLE
    return None


def track_artist(raw: Mapping[str, Any]) -> str | None:
    """Return the artist of a track: its metadata, else the uploader."""
    return _text(raw.get("metadata_artist")) or _text(_user(raw).get("username"))


def map_track(raw: Any) -> dict[str, Any] | None:
    """Return the WebSocket item for an API track."""
    if not isinstance(raw, dict) or (track_id := numeric_id(raw, "tracks")) is None:
        return None
    reason = unplayable_reason(raw)
    return {
        "id": f"{ITEM_TYPE_TRACK}:{track_id}",
        "title": _text(raw.get("title")),
        "artist": track_artist(raw),
        "album_art_uri": _artwork(raw.get("artwork_url"))
        or _artwork(_user(raw).get("avatar_url")),
        "duration": _seconds(raw.get("duration")),
        "item_type": ITEM_TYPE_TRACK,
        "can_play": reason is None,
        "can_browse": False,
        "permalink_url": _text(raw.get("permalink_url")),
        "reason": reason,
    }


def map_playlist(raw: Any) -> dict[str, Any] | None:
    """Return the WebSocket item for an API playlist."""
    if (
        not isinstance(raw, dict)
        or (playlist_id := numeric_id(raw, "playlists")) is None
    ):
        return None
    return {
        "id": f"{ITEM_TYPE_PLAYLIST}:{playlist_id}",
        "title": _text(raw.get("title")),
        "artist": _text(_user(raw).get("username")),
        "album_art_uri": _artwork(raw.get("artwork_url")),
        "duration": _seconds(raw.get("duration")),
        "item_type": ITEM_TYPE_PLAYLIST,
        "can_play": raw.get("track_count") != 0,
        "can_browse": True,
        "permalink_url": _text(raw.get("permalink_url")),
        "reason": None,
    }


def map_user(raw: Any) -> dict[str, Any] | None:
    """Return the WebSocket item for an API user."""
    if not isinstance(raw, dict) or (user_id := numeric_id(raw, "users")) is None:
        return None
    return {
        "id": f"{ITEM_TYPE_USER}:{user_id}",
        "title": _text(raw.get("username")),
        "artist": None,
        "album_art_uri": _artwork(raw.get("avatar_url")),
        "duration": None,
        "item_type": ITEM_TYPE_USER,
        "can_play": False,
        "can_browse": True,
        "permalink_url": _text(raw.get("permalink_url")),
        "reason": None,
    }


def _container(item_id: str, title: str) -> dict[str, Any]:
    """Return a folder: one of the library's, or a user's playlists."""
    return {
        "id": item_id,
        "title": title,
        "artist": None,
        "album_art_uri": None,
        "duration": None,
        "item_type": ITEM_TYPE_CONTAINER,
        "can_play": False,
        "can_browse": True,
        "permalink_url": None,
        "reason": None,
    }


def root_items() -> list[dict[str, Any]]:
    """Return the top level of the library."""
    return [
        _container(LIKES_ITEM_ID, "Likes"),
        _container(PLAYLISTS_ITEM_ID, "Playlists"),
        _container(FOLLOWINGS_ITEM_ID, "Following"),
        _container(RECENT_ITEM_ID, "Recently played"),
    ]


def user_profile(raw: Any) -> dict[str, str | None]:
    """Return the id, name and profile address from a ``/me`` response."""
    if not isinstance(raw, dict) or (user_id := numeric_id(raw, "users")) is None:
        msg = "SoundCloud did not say who signed in"
        raise SoundCloudError(msg)
    return {
        "id": user_id,
        "username": _text(raw.get("username")),
        "permalink_url": _text(raw.get("permalink_url")),
    }


SEARCH_ENDPOINTS: dict[str, tuple[str, Mapper, dict[str, str]]] = {
    CATEGORY_TRACKS: ("/tracks", map_track, {"access": ACCESS_ALL}),
    CATEGORY_PLAYLISTS: ("/playlists", map_playlist, {"show_tracks": "false"}),
    CATEGORY_USERS: ("/users", map_user, {}),
}


def _next_page_url(next_href: str) -> URL:
    """
    Return a paging link as a URL, refusing anything that is not SoundCloud's.

    The link comes back from the frontend. The access token goes out with the
    request, so it must only ever go to the API host over HTTPS.
    """
    try:
        url = URL(next_href)
    except (TypeError, ValueError) as err:
        msg = "next_href is not a URL"
        raise InvalidItemError(msg) from err
    if (
        url.scheme != API_SCHEME
        or url.host != API_HOST
        or url.explicit_port is not None
        or url.user is not None
        or url.password is not None
    ):
        msg = "next_href is not a SoundCloud API link"
        raise InvalidItemError(msg)
    return url


def _error_detail(status: int, body: Any) -> str:
    """Return a short description of an API error response."""
    if isinstance(body, dict) and (message := _text(body.get("message"))):
        return f"HTTP {status}: {message[:200]}"
    return f"HTTP {status}"


async def async_api_get(
    hass: HomeAssistant,
    access_token: str,
    url: URL,
    params: Mapping[str, str] | None = None,
) -> Any:
    """GET a SoundCloud API URL with a user's access token and return the JSON."""
    session = async_get_clientsession(hass)
    try:
        async with session.get(
            url,
            params=params,
            # SoundCloud's scheme is "OAuth", not "Bearer".
            headers={
                "Authorization": f"OAuth {access_token}",
                "Accept": "application/json; charset=utf-8",
            },
            timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
        ) as response:
            status = response.status
            try:
                body = await response.json(content_type=None)
            except ValueError:
                body = None
    except TimeoutError as err:
        msg = "SoundCloud did not answer in time"
        raise SoundCloudError(msg) from err
    except aiohttp.ClientError as err:
        msg = f"Cannot reach SoundCloud: {type(err).__name__}"
        raise SoundCloudError(msg) from err

    if status == HTTP_UNAUTHORIZED:
        msg = f"SoundCloud rejected the login ({_error_detail(status, body)})"
        raise SoundCloudAuthError(msg)
    if status == HTTP_TOO_MANY_REQUESTS:
        msg = "SoundCloud rate limit reached. Try again later"
        raise SoundCloudError(msg)
    if status >= HTTP_ERROR:
        msg = f"SoundCloud returned an error ({_error_detail(status, body)})"
        raise SoundCloudError(msg)
    if body is None:
        msg = "SoundCloud sent an answer that is not JSON"
        raise SoundCloudError(msg)
    return body


async def async_fetch_profile(
    hass: HomeAssistant, access_token: str
) -> dict[str, str | None]:
    """Return who an access token belongs to."""
    return user_profile(await async_api_get(hass, access_token, URL(f"{API_BASE}/me")))


class SoundCloudApi:
    """The SoundCloud API as one signed-in user."""

    def __init__(self, hass: HomeAssistant, session: OAuth2Session) -> None:
        """Wrap the OAuth2 session of a config entry."""
        self._hass = hass
        self._session = session

    async def _async_get(
        self, url: URL, params: Mapping[str, str] | None = None
    ) -> Any:
        """GET a URL with a valid token, refreshing it first when needed."""
        try:
            await self._session.async_ensure_token_valid()
        except OAuth2TokenRequestReauthError as err:
            # The session has already started the reauth flow.
            msg = "SoundCloud no longer accepts the stored login. Sign in again"
            raise SoundCloudAuthError(msg) from err
        except OAuth2TokenRequestError as err:
            msg = "Could not refresh the SoundCloud login"
            raise SoundCloudError(msg) from err
        except aiohttp.ClientError as err:
            msg = f"Cannot reach SoundCloud: {type(err).__name__}"
            raise SoundCloudError(msg) from err
        try:
            return await async_api_get(
                self._hass, self._session.token["access_token"], url, params
            )
        except SoundCloudAuthError:
            # The token looked valid but was refused: revoked, most likely.
            self._session.config_entry.async_start_reauth(self._hass)
            raise

    async def _async_page(
        self,
        mapper: Mapper,
        path: str,
        params: Mapping[str, str],
        limit: int,
        next_href: str | None,
    ) -> Page:
        """Fetch one page of a collection and map its items."""
        if next_href is not None:
            body = await self._async_get(_next_page_url(next_href))
        else:
            body = await self._async_get(
                URL(f"{API_BASE}{path}"),
                {**params, "limit": str(limit), "linked_partitioning": "true"},
            )
        return _page(body, mapper)

    async def async_profile(self) -> dict[str, str | None]:
        """Return the signed-in user."""
        return user_profile(await self._async_get(URL(f"{API_BASE}/me")))

    async def async_search(
        self,
        category: str,
        query: str,
        limit: int,
        offset: int = 0,
        next_href: str | None = None,
    ) -> Page:
        """Search tracks, playlists or users."""
        path, mapper, extra = SEARCH_ENDPOINTS[category]
        params = {"q": query, **extra}
        if offset:
            params["offset"] = str(offset)
        return await self._async_page(mapper, path, params, limit, next_href)

    async def async_browse(
        self, item_id: str, limit: int, next_href: str | None = None
    ) -> Page:
        """
        List the library root, one of its folders, a playlist or a user.

        A user lists as a "Playlists" folder (``user:<id>:playlists``, left
        out when the user has no public playlist) followed by the tracks the
        user uploaded. Many profiles show only reposts and playlists, so the
        tracks alone can be an empty list.
        """
        if item_id == ROOT_ITEM_ID:
            return Page(root_items(), None)
        mapper: Mapper = map_track
        params = {"access": ACCESS_ALL}
        if item_id == LIKES_ITEM_ID:
            path = "/me/likes/tracks"
        elif item_id == PLAYLISTS_ITEM_ID:
            path, mapper, params = (
                "/me/playlists",
                map_playlist,
                {"show_tracks": "false"},
            )
        elif item_id == FOLLOWINGS_ITEM_ID:
            path, mapper, params = "/me/followings", map_user, {}
        elif match := USER_PLAYLISTS_PATTERN.match(item_id):
            path, mapper, params = (
                f"/users/soundcloud:users:{match.group(1)}/playlists",
                map_playlist,
                {"show_tracks": "false"},
            )
        else:
            kind, numeric = parse_item_id(item_id, ITEM_TYPE_PLAYLIST, ITEM_TYPE_USER)
            path = f"/{kind}s/soundcloud:{kind}s:{numeric}/tracks"
            if kind == ITEM_TYPE_USER and next_href is None:
                return await self._async_user_page(numeric, path, params, limit)
        return await self._async_page(mapper, path, params, limit, next_href)

    async def _async_user_page(
        self, user_id: str, path: str, params: Mapping[str, str], limit: int
    ) -> Page:
        """Return the first page of a user: a playlists folder, then tracks."""
        page = await self._async_page(map_track, path, params, limit, None)
        user = await self._async_get(
            URL(f"{API_BASE}/users/soundcloud:users:{user_id}")
        )
        # Only a count of exactly zero says there is nothing to open.
        if isinstance(user, dict) and user.get("playlist_count") == 0:
            return page
        folder = _container(
            f"{ITEM_TYPE_USER}:{user_id}:{USER_PLAYLISTS_SUFFIX}", "Playlists"
        )
        return Page([folder, *page.items], page.next_href)

    async def async_track(self, track_id: str) -> dict[str, Any]:
        """Return one track as the API describes it."""
        body = await self._async_get(
            URL(f"{API_BASE}/tracks/soundcloud:tracks:{track_id}")
        )
        if not isinstance(body, dict):
            msg = "SoundCloud sent an unexpected answer for a track"
            raise SoundCloudError(msg)
        return body

    async def async_playlist(self, playlist_id: str) -> dict[str, Any]:
        """Return one playlist as the API describes it, without its tracks."""
        body = await self._async_get(
            URL(f"{API_BASE}/playlists/soundcloud:playlists:{playlist_id}"),
            {"show_tracks": "false"},
        )
        if not isinstance(body, dict):
            msg = "SoundCloud sent an unexpected answer for a playlist"
            raise SoundCloudError(msg)
        return body

    async def async_playlist_tracks(
        self, playlist_id: str, cap: int
    ) -> tuple[list[dict[str, Any]], bool]:
        """
        Return up to ``cap`` raw tracks of a playlist, in order.

        The second value is True when the playlist has more tracks than that.
        """
        tracks: list[dict[str, Any]] = []
        url = URL(f"{API_BASE}/playlists/soundcloud:playlists:{playlist_id}/tracks")
        params: dict[str, str] | None = {
            "access": ACCESS_ALL,
            "limit": str(API_MAX_LIMIT),
            "linked_partitioning": "true",
        }
        # A page is never empty with more to come, so this ends; the page
        # count bound is only a guard against a misbehaving server.
        for _ in range(cap + 1):
            body = await self._async_get(url, params)
            collection, next_href = _collection(body)
            tracks.extend(raw for raw in collection if isinstance(raw, dict))
            if len(tracks) > cap or next_href is None or not collection:
                break
            url, params = _next_page_url(next_href), None
        else:
            return tracks[:cap], True
        return tracks[:cap], len(tracks) > cap or (
            len(tracks) == cap and next_href is not None
        )


def _collection(body: Any) -> tuple[list[Any], str | None]:
    """Return the items and next link of a collection response."""
    if isinstance(body, list):
        return body, None
    if isinstance(body, dict) and isinstance(body.get("collection"), list):
        return body["collection"], _text(body.get("next_href"))
    msg = "SoundCloud sent an unexpected answer for a list"
    raise SoundCloudError(msg)


def _page(body: Any, mapper: Mapper) -> Page:
    """Map a collection response to a page of WebSocket items."""
    collection, next_href = _collection(body)
    items = [item for raw in collection if (item := mapper(raw)) is not None]
    return Page(items, next_href)

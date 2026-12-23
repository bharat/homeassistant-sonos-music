"""
Recently played: the play history of one config entry, kept in the house.

SoundCloud's public API has no play history, so the integration keeps its
own. Two things feed it: the ``sonos_music/play`` command, and SoundCloud
tracks seen playing on a Sonos media player (started from the Sonos app or
a Sonos favorite). Items are stored in the shape ``sonos_music/browse``
returns, newest first, each id once, in a Home Assistant ``Store``.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

from homeassistant.const import STATE_PLAYING
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import TrackStates, async_track_state_change_filtered
from homeassistant.helpers.storage import Store

from .api import SoundCloudError, map_track
from .const import (
    DOMAIN,
    ITEM_TYPE_TRACK,
    MAX_RECENT_ITEMS,
    MAX_SUPPRESSED_TRACKS,
    SONOS_DOMAIN,
    SONOS_SERVICE_ID,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from homeassistant.config_entries import ConfigEntry

    from .api import SoundCloudApi

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1

# The media player domain and the state attributes read from it. Spelled out
# here so that the integration does not depend on the media_player component.
MEDIA_PLAYER_DOMAIN = "media_player"
ATTR_MEDIA_CONTENT_ID = "media_content_id"
ATTR_MEDIA_TITLE = "media_title"
ATTR_MEDIA_ARTIST = "media_artist"
ATTR_MEDIA_DURATION = "media_duration"

# How a speaker names a SoundCloud track in the URI it is playing, percent
# encoded or not.
TRACK_REF_PATTERN = re.compile(
    r"soundcloud(?:%3a|:)tracks(?:%3a|:)(\d+)", re.IGNORECASE
)


def storage_key(entry_id: str) -> str:
    """Return the name of the store that holds an entry's history."""
    return f"{DOMAIN}.recent.{entry_id}"


def soundcloud_track_id(uri: Any) -> str | None:
    """Return the track id in a speaker's SoundCloud URI, or None for any other."""
    if not isinstance(uri, str):
        return None
    if str(SONOS_SERVICE_ID) not in parse_qs(urlsplit(uri).query).get("sid", []):
        return None
    match = TRACK_REF_PATTERN.search(uri)
    return match.group(1) if match else None


def _track_item_id(track_id: str) -> str:
    """Return the item id of a track."""
    return f"{ITEM_TYPE_TRACK}:{track_id}"


def _item_from_state(track_id: str, attributes: Mapping[str, Any]) -> dict[str, Any]:
    """Return a track item from what the media player says, without artwork."""
    title = attributes.get(ATTR_MEDIA_TITLE)
    artist = attributes.get(ATTR_MEDIA_ARTIST)
    duration = attributes.get(ATTR_MEDIA_DURATION)
    return {
        "id": _track_item_id(track_id),
        "title": title if isinstance(title, str) and title else None,
        "artist": artist if isinstance(artist, str) and artist else None,
        "album_art_uri": None,
        "duration": round(duration)
        if isinstance(duration, int | float) and not isinstance(duration, bool)
        else None,
        "item_type": ITEM_TYPE_TRACK,
        "can_play": True,
        "can_browse": False,
        "permalink_url": None,
        "reason": None,
    }


class RecentlyPlayed:
    """The recently played items of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Set up the store. Nothing is read until ``async_load``."""
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, storage_key(entry_id)
        )
        self._items: list[dict[str, Any]] = []
        # Tracks this integration queued as part of a playlist. The playlist
        # is in the history; its tracks should not follow one by one.
        self._suppressed: dict[str, None] = {}
        # The SoundCloud track last seen playing per media player, and the
        # tracks being looked up right now.
        self._last_seen: dict[str, str | None] = {}
        self._pending: set[str] = set()

    @property
    def items(self) -> list[dict[str, Any]]:
        """Return the history, newest first."""
        return list(self._items)

    async def async_load(self) -> None:
        """Read the history from disk."""
        stored = await self._store.async_load()
        items = stored.get("items") if isinstance(stored, dict) else None
        self._items = [
            item
            for item in items or []
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        ][:MAX_RECENT_ITEMS]

    async def async_record(self, item: Mapping[str, Any]) -> None:
        """Put an item at the top, dropping an older copy, and save."""
        self._items = [
            dict(item),
            *(old for old in self._items if old["id"] != item["id"]),
        ][:MAX_RECENT_ITEMS]
        await self._store.async_save({"items": self._items})

    async def async_remove(self) -> None:
        """Delete the history from disk."""
        self._items = []
        await self._store.async_remove()

    @callback
    def async_suppress_tracks(self, track_ids: Iterable[str]) -> None:
        """Remember tracks queued as part of a playlist that was recorded."""
        for track_id in track_ids:
            self._suppressed.pop(track_id, None)
            self._suppressed[track_id] = None
        for track_id in list(self._suppressed)[:-MAX_SUPPRESSED_TRACKS]:
            del self._suppressed[track_id]

    @callback
    def async_unsuppress_track(self, track_id: str) -> None:
        """Forget that a track came from a playlist: it was played by itself."""
        self._suppressed.pop(track_id, None)

    @callback
    def async_watch_players(self, entry: ConfigEntry, api: SoundCloudApi) -> None:
        """Record SoundCloud tracks that start playing on a Sonos media player."""

        @callback
        def state_changed(event: Event[EventStateChangedData]) -> None:
            state = event.data["new_state"]
            if state is None or state.state != STATE_PLAYING:
                return
            entity_id = event.data["entity_id"]
            track_id = soundcloud_track_id(state.attributes.get(ATTR_MEDIA_CONTENT_ID))
            if self._last_seen.get(entity_id) == track_id:
                return
            registry_entry = er.async_get(self._hass).async_get(entity_id)
            if registry_entry is None or registry_entry.platform != SONOS_DOMAIN:
                return
            self._last_seen[entity_id] = track_id
            if (
                track_id is None
                or track_id in self._suppressed
                or track_id in self._pending
                or (self._items and self._items[0]["id"] == _track_item_id(track_id))
            ):
                return
            self._pending.add(track_id)
            entry.async_create_background_task(
                self._hass,
                self._async_record_seen(api, track_id, dict(state.attributes)),
                f"{DOMAIN} recently played {track_id}",
            )

        tracker = async_track_state_change_filtered(
            self._hass,
            TrackStates(
                all_states=False, entities=set(), domains={MEDIA_PLAYER_DOMAIN}
            ),
            state_changed,
        )
        entry.async_on_unload(tracker.async_remove)

    async def _async_record_seen(
        self, api: SoundCloudApi, track_id: str, attributes: Mapping[str, Any]
    ) -> None:
        """Record a track seen on a speaker, described by SoundCloud if possible."""
        try:
            try:
                item = map_track(await api.async_track(track_id))
            except SoundCloudError as err:
                _LOGGER.debug("Could not look up track %s: %s", track_id, err)
                item = None
            await self.async_record(item or _item_from_state(track_id, attributes))
        finally:
            self._pending.discard(track_id)

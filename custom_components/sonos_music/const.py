"""Constants for the Sonos Music integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "sonos_music"
SONOS_DOMAIN: Final = "sonos"

SERVICE_NAME: Final = "SoundCloud"

# SoundCloud's OAuth 2.1 endpoints and public API.
OAUTH2_AUTHORIZE: Final = "https://secure.soundcloud.com/authorize"
OAUTH2_TOKEN: Final = "https://secure.soundcloud.com/oauth/token"  # noqa: S105  a URL
API_SCHEME: Final = "https"
API_HOST: Final = "api.soundcloud.com"
API_BASE: Final = f"{API_SCHEME}://{API_HOST}"
API_TIMEOUT: Final = 20

# How Sonos names SoundCloud. The service id goes into playback URIs (sid=),
# the service type (id * 256 + 7) into the DIDL descriptor.
SONOS_SERVICE_ID: Final = 160
SONOS_SERVICE_TYPE: Final = 40967
# Flags and DIDL item id prefix of a SoundCloud track, as the Sonos app
# writes them. Both were proven on a real system.
SONOS_TRACK_FLAGS: Final = 8232
SONOS_TRACK_ID_PREFIX: Final = "10032028"

# Config entry data.
CONF_USER_ID: Final = "user_id"
CONF_USERNAME: Final = "username"
CONF_PERMALINK_URL: Final = "permalink_url"
CONF_DISCOVERED_SN: Final = "discovered_sn"
CONF_DISCOVERED_ACCOUNT_ID: Final = "discovered_account_id"

# Config entry options.
CONF_SN: Final = "sn"
CONF_ACCOUNT_ID: Final = "account_id"

# Account serial number used when no SoundCloud favorite reveals the real one.
# Sonos accepts it as input on the system this was built for.
DEFAULT_SN: Final = 25

SOURCE_DISCOVERED: Final = "discovered"
SOURCE_MANUAL: Final = "manual"
SOURCE_DEFAULT: Final = "default"

MODE_PLAY_NOW: Final = "play_now"
MODE_PLAY_NEXT: Final = "play_next"
MODE_ADD_TO_QUEUE: Final = "add_to_queue"
PLAY_MODES: Final = (MODE_PLAY_NOW, MODE_PLAY_NEXT, MODE_ADD_TO_QUEUE)

CATEGORY_TRACKS: Final = "tracks"
CATEGORY_PLAYLISTS: Final = "playlists"
CATEGORY_USERS: Final = "users"
SEARCH_CATEGORIES: Final = (CATEGORY_TRACKS, CATEGORY_PLAYLISTS, CATEGORY_USERS)

# Spotify search goes through Home Assistant's Spotify integration. Items are
# named as that integration names them in the media browser.
SPOTIFY_DOMAIN: Final = "spotify"
SPOTIFY_MEDIA_PREFIX: Final = "spotify://"
# Search category to Spotify's object type.
SPOTIFY_CATEGORIES: Final = {
    "tracks": "track",
    "playlists": "playlist",
    "albums": "album",
    "artists": "artist",
}
# Spotify caps a search page at 10 items for apps in development mode, which
# is what a user's own app is.
SPOTIFY_DEFAULT_LIMIT: Final = 10
# Spotify serves no search results beyond this offset.
SPOTIFY_MAX_OFFSET: Final = 1000

ITEM_TYPE_TRACK: Final = "track"
ITEM_TYPE_PLAYLIST: Final = "playlist"
ITEM_TYPE_USER: Final = "user"
ITEM_TYPE_CONTAINER: Final = "container"

ROOT_ITEM_ID: Final = "root"
LIKES_ITEM_ID: Final = "likes"
PLAYLISTS_ITEM_ID: Final = "playlists"
FOLLOWINGS_ITEM_ID: Final = "followings"
# Recently played is kept by the integration, not by SoundCloud.
RECENT_ITEM_ID: Final = "recent"
# The playlists of a user are the folder user:<id>:playlists.
USER_PLAYLISTS_SUFFIX: Final = "playlists"

DEFAULT_LIMIT: Final = 50
MAX_LIMIT: Final = 50
# SoundCloud's own page size limit, used when reading a playlist to play it.
API_MAX_LIMIT: Final = 200
# A playlist is enqueued track by track. Stop after this many.
MAX_PLAYLIST_TRACKS: Final = 200

# How many recently played items are kept.
MAX_RECENT_ITEMS: Final = 50
# How many tracks queued from playlists are remembered, so that they are not
# recorded one by one when a speaker gets to them.
MAX_SUPPRESSED_TRACKS: Final = 1000

# One AddURIToQueue call. The speaker asks the service about the track first.
ENQUEUE_TIMEOUT: Final = 30

# How many queue items to ask a speaker for at a time.
QUEUE_PAGE_SIZE: Final = 500

# Why an item cannot be played.
REASON_PREVIEW_ONLY: Final = "preview_only"
REASON_BLOCKED: Final = "blocked"
REASON_NOT_STREAMABLE: Final = "not_streamable"

ERR_NOT_FOUND: Final = "not_found"
ERR_NOT_LOADED: Final = "not_loaded"
ERR_AUTH_FAILED: Final = "auth_failed"
ERR_SERVICE_ERROR: Final = "service_error"
ERR_INVALID_ITEM: Final = "invalid_item"
ERR_NOT_PLAYABLE: Final = "not_playable"
ERR_PLAYER_NOT_FOUND: Final = "player_not_found"
ERR_PLAY_FAILED: Final = "play_failed"
ERR_MULTIPLE_ENTRIES: Final = "multiple_entries"

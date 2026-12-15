"""Constants for the Sonos Music integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "sonos_music"
SONOS_DOMAIN: Final = "sonos"

CONF_HOUSEHOLD_ID: Final = "household_id"
CONF_SERVICE_ID: Final = "service_id"
CONF_SERVICE_NAME: Final = "service_name"
CONF_SN: Final = "sn"

DEFAULT_SERVICE_NAME: Final = "SoundCloud"
# Account serial number of the linked SoundCloud account in the house this was
# built for. Used when the number cannot be discovered from the speaker.
DEFAULT_SN: Final = 25

STORAGE_KEY: Final = f"{DOMAIN}.tokens"
STORAGE_VERSION: Final = 1
TOKEN_COLLECTION: Final = "default"  # noqa: S105  a collection name, not a secret

# Music service auth types that use a link code and a stored token.
LINK_AUTH_TYPES: Final = ("AppLink", "DeviceLink")

MODE_PLAY_NOW: Final = "play_now"
MODE_PLAY_NEXT: Final = "play_next"
MODE_ADD_TO_QUEUE: Final = "add_to_queue"
PLAY_MODES: Final = (MODE_PLAY_NOW, MODE_PLAY_NEXT, MODE_ADD_TO_QUEUE)

ITEM_TYPE_TRACK: Final = "track"
ROOT_ITEM_ID: Final = "root"

DEFAULT_COUNT: Final = 50
MAX_COUNT: Final = 200

# Adding a large playlist to the queue can take a while.
ENQUEUE_TIMEOUT: Final = 30

ERR_NOT_FOUND: Final = "not_found"
ERR_NOT_LOADED: Final = "not_loaded"
ERR_AUTH_FAILED: Final = "auth_failed"
ERR_SERVICE_ERROR: Final = "service_error"
ERR_INVALID_CATEGORY: Final = "invalid_category"
ERR_PLAYER_NOT_FOUND: Final = "player_not_found"
ERR_PLAY_FAILED: Final = "play_failed"

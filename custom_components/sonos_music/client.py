"""
Blocking soco access for Sonos Music.

Everything in this module talks to a speaker or to the music service over the
network. Call it only from the executor, never from the event loop.
"""

from __future__ import annotations

import logging
import re
import socket
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import requests
from soco import SoCo
from soco.data_structures import DidlItem, DidlResource, to_didl_string
from soco.exceptions import SoCoException
from soco.music_services import MusicService
from soco.music_services.accounts import Account
from soco.music_services.data_structures import MediaCollection

from .const import (
    ENQUEUE_TIMEOUT,
    ITEM_TYPE_TRACK,
    LINK_AUTH_TYPES,
    MODE_ADD_TO_QUEUE,
    MODE_PLAY_NOW,
)

if TYPE_CHECKING:
    from soco.music_services.data_structures import MusicServiceItem
    from soco.music_services.token_store import TokenStoreBase

_LOGGER = logging.getLogger(__name__)

# What a call to a speaker or a music service can raise: soco's own errors,
# transport errors, and the errors soco's parsers raise on a response that
# does not have the shape they expect.
SERVICE_ERRORS = (
    SoCoException,
    requests.RequestException,
    OSError,
    KeyError,
    ValueError,
    TypeError,
)

# Serial number discovery is best effort: besides the errors above, a speaker
# may answer with something that is not XML or lacks the expected attributes.
DISCOVERY_ERRORS = (*SERVICE_ERRORS, AttributeError, SyntaxError)

# soco prefixes music service ids with this in DIDL item ids.
DIDL_ID_PREFIX = "0fffffff"


def connect(host: str) -> SoCo:
    """Return the speaker at a host name or IP address, checked to be alive."""
    device = SoCo(socket.gethostbyname(host))
    # Reading the household id proves the speaker answers and caches the id
    # on the device for later token lookups.
    _ = device.household_id
    return device


def service_class_for(device: SoCo) -> type[MusicService]:
    """
    Return a MusicService class that reads its service list from a device.

    ``MusicService`` loads the list of services from a speaker it finds by
    network discovery and caches it on the class. Discovery is unreliable
    inside a container, and the user already picked a speaker, so this
    subclass asks that speaker and keeps its own cache.
    """

    def _get_music_services_data_xml(soco: SoCo | None = None) -> str:
        return MusicService._get_music_services_data_xml(soco or device)  # noqa: SLF001

    return type(
        "HouseholdMusicService",
        (MusicService,),
        {
            "_music_services_data": None,
            "_get_music_services_data_xml": staticmethod(_get_music_services_data_xml),
        },
    )


def list_service_names(device: SoCo) -> list[str]:
    """Return the names of the music services the household can use."""
    return sorted(
        service_class_for(device).get_all_music_services_names(), key=str.casefold
    )


def build_service(
    device: SoCo, service_name: str, token_store: TokenStoreBase
) -> MusicService:
    """Return the named music service, talking through the given speaker."""
    return service_class_for(device)(
        service_name, token_store=token_store, device=device
    )


def discover_serial_number(device: SoCo, service: MusicService) -> int | None:
    """
    Return the account serial number (sn) of a service, if it can be found.

    Two best-effort sources: the speaker's account list (gone on current
    firmware) and the Sonos favorites, whose URIs carry ``sid`` and ``sn``.
    """
    try:
        for account in Account.get_accounts(device).values():
            if account.service_type == service.service_type:
                return int(account.serial_number)
    except DISCOVERY_ERRORS:
        _LOGGER.debug("No account list on the speaker", exc_info=True)

    pattern = re.compile(rf"[?&]sid={service.service_id}&(?:[^#]*&)?sn=(\d+)")
    try:
        favorites = device.music_library.get_sonos_favorites(complete_result=True)
        for favorite in favorites:
            for resource in getattr(favorite, "resources", []):
                if match := pattern.search(resource.uri or ""):
                    return int(match.group(1))
    except DISCOVERY_ERRORS:
        _LOGGER.debug("Could not read Sonos favorites", exc_info=True)
    return None


def _text(value: Any) -> str | None:
    """Return the text of a value that xmltodict may have wrapped in a dict."""
    if isinstance(value, Mapping):
        value = value.get("#text")
    return None if value is None else str(value)


class SonosMusicClient:
    """One music service of one Sonos household."""

    def __init__(self, device: SoCo, service: MusicService, sn: int) -> None:
        """Wrap an already built music service."""
        self.device = device
        self.service = service
        self.sn = sn
        self.household_id: str = device.household_id
        self._search_categories: list[str] | None = None

    @classmethod
    def build(
        cls, host: str, service_name: str, token_store: TokenStoreBase, sn: int
    ) -> SonosMusicClient:
        """Connect to the speaker and build the client."""
        device = connect(host)
        return cls(device, build_service(device, service_name, token_store), sn)

    @property
    def linked(self) -> bool:
        """Return True if a token is stored for the service. No network I/O."""
        return self.service.token_store.has_token(
            self.service.service_id, self.household_id
        )

    @property
    def cached_search_categories(self) -> list[str] | None:
        """Return the search categories if already fetched. No network I/O."""
        return self._search_categories

    def search_categories(self) -> list[str]:
        """Return the search categories of the service, fetching them once."""
        if self._search_categories is None:
            self._search_categories = list(self.service.available_search_categories)
        return self._search_categories

    @property
    def desc(self) -> str:
        """Return the DIDL descriptor that names the service account."""
        if self.service.auth_type in LINK_AUTH_TYPES:
            service_type = self.service.service_type
            return f"SA_RINCON{service_type}_X_#Svc{service_type}-0-Token"
        return self.service.desc

    def didl_id(self, item_id: str) -> str:
        """Return the DIDL item id for a music service item id."""
        return DIDL_ID_PREFIX + quote(item_id.encode("utf-8"))

    def uri_for(self, item_id: str, item_type: str) -> str:
        """
        Return the URI a speaker can enqueue for an item.

        Same construction as soco's ``form_uri``, with the account serial
        number filled in (soco hardcodes 0).
        """
        didl_id = self.didl_id(item_id)
        if item_type == ITEM_TYPE_TRACK:
            return (
                f"soco://{quote(didl_id.encode('utf-8'))}"
                f"?sid={self.service.service_id}&sn={self.sn}"
            )
        return f"x-rincon-cpcontainer:{didl_id}"

    def metadata_for(self, item_id: str, item_type: str) -> str:
        """
        Return the DIDL metadata a speaker needs to enqueue an item.

        Mirrors ``MusicServiceItem.to_element`` in soco: the speaker looks the
        title and the rest up itself from the item id and the descriptor.
        """
        item = DidlItem(
            title="DUMMY",
            parent_id="DUMMY",
            item_id=self.didl_id(item_id),
            desc=self.desc,
            resources=[
                DidlResource(
                    uri=self.uri_for(item_id, item_type), protocol_info="DUMMY"
                )
            ],
        )
        return to_didl_string(item)

    def _normalize(self, item: MusicServiceItem) -> dict[str, Any]:
        """Return the small stable shape the WebSocket API exposes."""
        meta = item.metadata
        track = getattr(meta.get("track_metadata"), "metadata", {})
        stream = getattr(meta.get("stream_metadata"), "metadata", {})
        item_id = str(meta["id"])
        item_type = str(meta.get("item_type") or "")
        if isinstance(item, MediaCollection):
            can_play = bool(meta.get("can_play", False))
            can_browse = bool(meta.get("can_enumerate", True))
        else:
            can_play = item_type == ITEM_TYPE_TRACK and bool(
                track.get("can_play", True)
            )
            can_browse = False
        return {
            "id": item_id,
            "title": _text(meta.get("title")),
            "artist": _text(track.get("artist") or meta.get("artist")),
            "album": _text(track.get("album")),
            "album_art_uri": _text(
                track.get("album_art_uri")
                or meta.get("album_art_uri")
                or stream.get("logo")
            ),
            "duration": track.get("duration"),
            "item_type": item_type,
            "can_play": can_play,
            "can_browse": can_browse,
            "uri": self.uri_for(item_id, item_type),
            "metadata": self.metadata_for(item_id, item_type),
        }

    def search(
        self, category: str, term: str, index: int, count: int
    ) -> list[dict[str, Any]]:
        """Search the service in one of its search categories."""
        result = self.service.search(category, term, index, count)
        return [self._normalize(item) for item in result]

    def browse(self, item_id: str, index: int, count: int) -> list[dict[str, Any]]:
        """List the children of a container (``root`` for the top level)."""
        result = self.service.get_metadata(item_id, index, count)
        return [self._normalize(item) for item in result]


def _next_queue_position(coordinator: SoCo) -> int:
    """Return the 1-based queue position right after the current track."""
    try:
        current = int(coordinator.get_current_track_info()["playlist_position"])
    except (KeyError, TypeError, ValueError):
        current = 0
    return min(max(current, 0), coordinator.queue_size) + 1


def play(soco: SoCo, uri: str, metadata: str, mode: str) -> dict[str, Any]:
    """
    Enqueue an item on a speaker's group and optionally start it.

    Only queue and transport calls are made. Volume is never touched.
    """
    group = soco.group
    coordinator = (group.coordinator if group is not None else None) or soco
    position = 0 if mode == MODE_ADD_TO_QUEUE else _next_queue_position(coordinator)
    response = coordinator.avTransport.AddURIToQueue(
        [
            ("InstanceID", 0),
            ("EnqueuedURI", uri),
            ("EnqueuedURIMetaData", metadata),
            ("DesiredFirstTrackNumberEnqueued", position),
            ("EnqueueAsNext", int(mode != MODE_ADD_TO_QUEUE)),
        ],
        timeout=ENQUEUE_TIMEOUT,
    )
    first = int(response["FirstTrackNumberEnqueued"])
    if mode == MODE_PLAY_NOW:
        coordinator.play_from_queue(first - 1)
    return {"queue_position": first}

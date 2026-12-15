"""
Blocking soco access for Sonos Music.

Everything in this module talks to a speaker over the network. Call it only
from the executor, never from the event loop.
"""

from __future__ import annotations

import logging
import re
import socket
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import requests
from soco import SoCo
from soco.exceptions import SoCoException

from .const import (
    ENQUEUE_TIMEOUT,
    MODE_ADD_TO_QUEUE,
    MODE_PLAY_NOW,
    SONOS_SERVICE_ID,
    SONOS_SERVICE_TYPE,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .metadata import PlayableTrack

_LOGGER = logging.getLogger(__name__)

# What a call to a speaker can raise: soco's own errors, transport errors,
# and the errors soco's parsers raise on a response that does not have the
# shape they expect.
SPEAKER_ERRORS = (
    SoCoException,
    requests.RequestException,
    OSError,
    KeyError,
    ValueError,
    TypeError,
)

# Discovery is best effort: besides the errors above, a speaker may answer
# with something that is not XML or lacks the expected attributes.
DISCOVERY_ERRORS = (*SPEAKER_ERRORS, AttributeError, SyntaxError)

# A favorite's URI names its service and account: ...?sid=160&flags=8232&sn=25
_SID_PATTERN = re.compile(rf"[?&]sid={SONOS_SERVICE_ID}(?:&|$)")
_SN_PATTERN = re.compile(r"[?&]sn=(\d+)(?:&|$)")
# A favorite's metadata names the account: SA_RINCON40967_X_#Svc40967-<id>-Token
_ACCOUNT_PATTERN = re.compile(
    rf"SA_RINCON{SONOS_SERVICE_TYPE}_X_#Svc{SONOS_SERVICE_TYPE}-([0-9A-Za-z]+)-Token"
)


@dataclass(frozen=True, slots=True)
class AccountDiscovery:
    """What the speaker's favorites say about the SoundCloud account."""

    sn: int | None = None
    account_id: str | None = None


def connect(host: str) -> SoCo:
    """Return the speaker at a host name or IP address, checked to be alive."""
    device = SoCo(socket.gethostbyname(host))
    # Reading the household id proves the speaker answers.
    _ = device.household_id
    return device


def discover_account(device: SoCo) -> AccountDiscovery:
    """
    Find the SoundCloud account serial number and account id of a household.

    Both are in any Sonos favorite that points at SoundCloud: the serial
    number in its URI (``sn=``), the account id in the descriptor inside its
    metadata (``resMD``). Favorites are household-wide, so any speaker will
    do. Returns empty values when there is no such favorite or the speaker
    cannot be read.
    """
    try:
        favorites = list(device.music_library.get_sonos_favorites(complete_result=True))
    except DISCOVERY_ERRORS:
        _LOGGER.debug("Could not read Sonos favorites", exc_info=True)
        return AccountDiscovery()

    sn: int | None = None
    account_id: str | None = None
    for favorite in favorites:
        try:
            uris = [str(res.uri or "") for res in getattr(favorite, "resources", [])]
            meta = getattr(favorite, "resource_meta_data", None)
        except DISCOVERY_ERRORS:
            continue
        uri = next((uri for uri in uris if _SID_PATTERN.search(uri)), None)
        if uri is None:
            continue
        if sn is None and (match := _SN_PATTERN.search(uri)):
            sn = int(match.group(1))
        if (
            account_id is None
            and isinstance(meta, str)
            and (match := _ACCOUNT_PATTERN.search(meta))
        ):
            account_id = match.group(1)
        if sn is not None and account_id is not None:
            break
    return AccountDiscovery(sn=sn, account_id=account_id)


def discover_account_at(host: str) -> AccountDiscovery:
    """Connect to a speaker and read the SoundCloud account from it."""
    return discover_account(connect(host))


def _next_queue_position(coordinator: SoCo) -> int:
    """Return the 1-based queue position right after the current track."""
    try:
        current = int(coordinator.get_current_track_info()["playlist_position"])
    except (KeyError, TypeError, ValueError):
        current = 0
    # The reported position is stale while a TV or radio source plays.
    return min(max(current, 0), coordinator.queue_size) + 1


def _enqueue(coordinator: SoCo, track: PlayableTrack, position: int) -> int:
    """Add one track to the queue (0 appends). Return where it landed."""
    response = coordinator.avTransport.AddURIToQueue(
        [
            ("InstanceID", 0),
            ("EnqueuedURI", track.uri),
            ("EnqueuedURIMetaData", track.metadata),
            ("DesiredFirstTrackNumberEnqueued", position),
            ("EnqueueAsNext", int(position != 0)),
        ],
        timeout=ENQUEUE_TIMEOUT,
    )
    return int(response["FirstTrackNumberEnqueued"])


def play(soco: SoCo, tracks: Sequence[PlayableTrack], mode: str) -> dict[str, Any]:
    """
    Enqueue tracks on a speaker's group and optionally start the first.

    ``play_now`` and ``play_next`` insert right after the current track,
    keeping the tracks in order; ``add_to_queue`` appends. Tracks go in one
    by one. With ``play_now`` the first one starts as soon as it is queued,
    before the rest follow. A track the speaker refuses is skipped, unless
    it is the first: then nothing was done and the error is raised.

    Only queue and transport calls are made. Volume is never touched.
    """
    group = soco.group
    coordinator = (group.coordinator if group is not None else None) or soco
    append = mode == MODE_ADD_TO_QUEUE
    position = 0 if append else _next_queue_position(coordinator)
    first: int | None = None
    queued = 0
    failed: list[str] = []
    for track in tracks:
        try:
            landed = _enqueue(coordinator, track, position)
        except SPEAKER_ERRORS:
            if first is None:
                raise
            _LOGGER.debug("Speaker refused track %s", track.track_id, exc_info=True)
            failed.append(track.track_id)
            continue
        queued += 1
        if not append:
            position = landed + 1
        if first is None:
            first = landed
            if mode == MODE_PLAY_NOW:
                coordinator.play_from_queue(first - 1)
    return {"queue_position": first, "queued": queued, "failed": failed}

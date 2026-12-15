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
    QUEUE_PAGE_SIZE,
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


def _soundcloud_accounts(
    favorites: Sequence[Any],
) -> list[tuple[int | None, str | None]]:
    """Return the serial number and account id of every SoundCloud favorite."""
    accounts: list[tuple[int | None, str | None]] = []
    for favorite in favorites:
        try:
            uris = [str(res.uri or "") for res in getattr(favorite, "resources", [])]
            meta = getattr(favorite, "resource_meta_data", None)
        except DISCOVERY_ERRORS:
            continue
        uri = next((uri for uri in uris if _SID_PATTERN.search(uri)), None)
        if uri is None:
            continue
        sn_match = _SN_PATTERN.search(uri)
        account_match = _ACCOUNT_PATTERN.search(meta) if isinstance(meta, str) else None
        accounts.append(
            (
                int(sn_match.group(1)) if sn_match else None,
                account_match.group(1) if account_match else None,
            )
        )
    return accounts


def discover_account(device: SoCo) -> AccountDiscovery:
    """
    Find the SoundCloud account serial number and account id of a household.

    Both are in a Sonos favorite that points at SoundCloud: the serial
    number in its URI (``sn=``), the account id in the descriptor inside its
    metadata (``resMD``). Favorites are household-wide, so any speaker will
    do.

    Favorites can disagree: one saved before the account was linked again
    keeps the old pair. Sonos gives a new link a higher serial number, so
    the highest one wins, and the account id is only ever taken from a
    favorite with that same serial number. A pair is never mixed from two
    links; the account id stays empty when no favorite of the winning link
    carries one.

    Returns empty values when there is no such favorite or the speaker
    cannot be read.
    """
    try:
        favorites = list(device.music_library.get_sonos_favorites(complete_result=True))
    except DISCOVERY_ERRORS:
        _LOGGER.debug("Could not read Sonos favorites", exc_info=True)
        return AccountDiscovery()

    accounts = _soundcloud_accounts(favorites)
    serials = {found for found, _ in accounts if found is not None}
    sn = max(serials, default=None)
    account_id = next(
        (
            account
            for found, account in accounts
            # Without any serial number there is no link to tell apart.
            if account is not None and (sn is None or found == sn)
        ),
        None,
    )
    if len(serials) > 1:
        _LOGGER.debug(
            "SoundCloud favorites name account serial numbers %s, using %s",
            sorted(serials),
            sn,
        )
    return AccountDiscovery(sn=sn, account_id=account_id)


def discover_account_at(host: str) -> AccountDiscovery:
    """Connect to a speaker and read the SoundCloud account from it."""
    return discover_account(connect(host))


def _next_queue_position(coordinator: SoCo) -> int:
    """
    Return the 1-based queue position right after the current track.

    soco hands on the speaker's own track number (``Track`` of
    ``GetPositionInfo``) untranslated, with shuffle on as well. It is used
    as the speaker gives it: the insert position and the later seek go back
    to the same speaker in the same numbering, and ``EnqueueAsNext`` makes
    the track the next one played when the queue is shuffled.
    """
    try:
        current = int(coordinator.get_current_track_info()["playlist_position"])
    except (KeyError, TypeError, ValueError):
        current = 0
    # The reported position is stale while a TV or radio source plays.
    return min(max(current, 0), coordinator.queue_size) + 1


def _end_queue_position(coordinator: SoCo) -> int:
    """
    Return the 1-based queue position right after the last track.

    Appending is asked for with this explicit position, not with 0: with
    shuffle on a speaker takes 0 as "after the current track", while it
    honours an explicit position. 0 is returned, and the speaker left to
    append its own way, only when the queue length cannot be read.
    """
    try:
        size = coordinator.queue_size
    except DISCOVERY_ERRORS:
        _LOGGER.debug("Could not read the queue length", exc_info=True)
        return 0
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        return 0
    return size + 1


def _enqueue(
    coordinator: SoCo, track: PlayableTrack, position: int, *, as_next: bool
) -> int:
    """Add one track to the queue (0 appends). Return where it landed."""
    response = coordinator.avTransport.AddURIToQueue(
        [
            ("InstanceID", 0),
            ("EnqueuedURI", track.uri),
            ("EnqueuedURIMetaData", track.metadata),
            ("DesiredFirstTrackNumberEnqueued", position),
            ("EnqueueAsNext", int(as_next)),
        ],
        timeout=ENQUEUE_TIMEOUT,
    )
    return int(response["FirstTrackNumberEnqueued"])


def _shuffle_on(coordinator: SoCo) -> bool:
    """Return whether the group plays its queue shuffled."""
    try:
        return bool(coordinator.shuffle)
    except DISCOVERY_ERRORS:
        _LOGGER.debug("Could not read the play mode", exc_info=True)
        return False


def _queue_uris(coordinator: SoCo) -> list[str] | None:
    """Return the URI of every queue item, in queue order. None if unreadable."""
    uris: list[str] = []
    try:
        while True:
            page = coordinator.get_queue(start=len(uris), max_items=QUEUE_PAGE_SIZE)
            items = list(page)
            for item in items:
                resources = getattr(item, "resources", None) or []
                uris.append(str(resources[0].uri or "") if resources else "")
            if not items or len(uris) >= int(page.total_matches):
                return uris
    except DISCOVERY_ERRORS:
        _LOGGER.debug("Could not read the queue", exc_info=True)
        return None


def _inserted_at(before: list[str], after: list[str], reported: int) -> int | None:
    """
    Return the 1-based position of the one item that ``after`` has more.

    The reported position is kept when the queue agrees with it (it also
    settles which of two equal neighbours is the new one). None when the
    queues differ by anything but one inserted item.
    """
    if len(after) != len(before) + 1:
        return None

    def fits(position: int) -> bool:
        return (
            1 <= position <= len(after)
            and after[: position - 1] + after[position:] == before
        )

    if fits(reported):
        return reported
    position = next(
        (index for index, uri in enumerate(before) if after[index] != uri),
        len(before),
    )
    return position + 1 if fits(position + 1) else None


def _queue_position(coordinator: SoCo, before: list[str], reported: int) -> int:
    """Return where a just added track is in the queue, checked against it."""
    after = _queue_uris(coordinator)
    position = _inserted_at(before, after, reported) if after is not None else None
    if position is None:
        return reported
    if position != reported:
        _LOGGER.debug(
            "Speaker reported queue position %s, the track is at %s",
            reported,
            position,
        )
    return position


def play(soco: SoCo, tracks: Sequence[PlayableTrack], mode: str) -> dict[str, Any]:
    """
    Enqueue tracks on a speaker's group and optionally start the first.

    ``play_now`` and ``play_next`` insert right after the current track,
    keeping the tracks in order; ``add_to_queue`` appends, at the explicit
    position after the last track, each further track one behind the one
    before. Tracks go in one by one. With ``play_now`` the first one starts
    as soon as it is queued, before the rest follow. A track the speaker
    refuses is skipped, unless it is the first: then nothing was done and
    the error is raised.

    The reported queue position is the speaker's own answer to the enqueue
    call (``FirstTrackNumberEnqueued``), never a computed one. With shuffle
    on that answer was seen to differ from where the track is in the queue,
    so the queue is read before and after the first track and the position
    is taken from the difference; the speaker's answer stays the fallback.
    Starting playback always uses the speaker's own number.

    Only queue and transport calls are made. Volume is never touched.
    """
    group = soco.group
    coordinator = (group.coordinator if group is not None else None) or soco
    append = mode == MODE_ADD_TO_QUEUE
    position = (
        _end_queue_position(coordinator)
        if append
        else _next_queue_position(coordinator)
    )
    before = _queue_uris(coordinator) if _shuffle_on(coordinator) else None
    first: int | None = None
    queued = 0
    failed: list[str] = []
    for track in tracks:
        try:
            landed = _enqueue(coordinator, track, position, as_next=not append)
        except SPEAKER_ERRORS:
            if first is None:
                raise
            _LOGGER.debug("Speaker refused track %s", track.track_id, exc_info=True)
            failed.append(track.track_id)
            continue
        queued += 1
        if not append:
            position = landed + 1
        elif position:
            # The end moved one further; 0 keeps appending the speaker's way.
            position += 1
        if first is None:
            first = landed
            if mode == MODE_PLAY_NOW:
                coordinator.play_from_queue(landed - 1)
            if before is not None:
                first = _queue_position(coordinator, before, landed)
    return {"queue_position": first, "queued": queued, "failed": failed}

"""
Playback URI and DIDL metadata for a SoundCloud track on Sonos.

Pure string building, no I/O. The shapes below are the ones a real Sonos
system accepted and showed with title, artist, duration and artwork.
"""

from __future__ import annotations

from dataclasses import dataclass
from xml.sax.saxutils import escape, quoteattr

from .const import (
    SONOS_SERVICE_ID,
    SONOS_SERVICE_TYPE,
    SONOS_TRACK_FLAGS,
    SONOS_TRACK_ID_PREFIX,
)

DIDL_OPEN = (
    '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/"'
    ' xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"'
    ' xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/"'
    ' xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
)
DIDL_CLOSE = "</DIDL-Lite>"
DESC_NAMESPACE = "urn:schemas-rinconnetworks-com:metadata-1-0/"
TRACK_CLASS = "object.item.audioItem.musicTrack"


@dataclass(frozen=True, slots=True)
class PlayableTrack:
    """What a speaker needs to play or enqueue one track."""

    track_id: str
    uri: str
    metadata: str


def sonos_track_ref(track_id: str) -> str:
    """Return how Sonos names a SoundCloud track inside URIs and DIDL ids."""
    return f"track-%3esoundcloud%3atracks%3a{track_id}"


def track_uri(track_id: str, sn: int) -> str:
    """Return the URI that plays a track through the household's account."""
    return (
        f"x-sonosapi-hls-static:{sonos_track_ref(track_id)}"
        f"?sid={SONOS_SERVICE_ID}&flags={SONOS_TRACK_FLAGS}&sn={sn}"
    )


def account_desc(account_id: str) -> str:
    """Return the DIDL descriptor naming the household's SoundCloud account."""
    return (
        f"SA_RINCON{SONOS_SERVICE_TYPE}_X_#Svc{SONOS_SERVICE_TYPE}-{account_id}-Token"
    )


def track_metadata(
    track_id: str, title: str | None, artist: str | None, account_id: str | None
) -> str:
    """
    Return the DIDL metadata for a track, or "" without an account id.

    A speaker plays the bare URI too, but then shows no title or artwork.
    The descriptor is what lets it look the track up, and it needs the
    household's account id.
    """
    if not account_id:
        return ""
    item_id = quoteattr(SONOS_TRACK_ID_PREFIX + sonos_track_ref(track_id))
    return (
        f"{DIDL_OPEN}"
        f'<item id={item_id} parentID={item_id} restricted="true">'
        f"<dc:title>{escape(title or '')}</dc:title>"
        f"<dc:creator>{escape(artist or '')}</dc:creator>"
        f"<upnp:class>{TRACK_CLASS}</upnp:class>"
        f'<desc id="cdudn" nameSpace="{DESC_NAMESPACE}">'
        f"{escape(account_desc(account_id))}</desc>"
        f"</item>{DIDL_CLOSE}"
    )


def playable_track(
    track_id: str,
    title: str | None,
    artist: str | None,
    sn: int,
    account_id: str | None,
) -> PlayableTrack:
    """Return the URI and metadata of a track for one household."""
    return PlayableTrack(
        track_id=track_id,
        uri=track_uri(track_id, sn),
        metadata=track_metadata(track_id, title, artist, account_id),
    )

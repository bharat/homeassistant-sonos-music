"""Tests for the playback URI and DIDL metadata, and for account discovery."""

from __future__ import annotations

from soco.data_structures_entry import from_didl_string

from custom_components.sonos_music.client import AccountDiscovery, discover_account
from custom_components.sonos_music.metadata import (
    playable_track,
    track_metadata,
    track_uri,
)

from .conftest import (
    ACCOUNT_ID,
    SN,
    SOUNDCLOUD_FAVORITE,
    SPOTIFY_FAVORITE,
    favorite_xml,
    set_favorites,
)

# The exact shape a real Sonos system accepted, with a made-up track and
# account id (0a1b2c3d) and serial number 25.
HOUSE_URI = (
    "x-sonosapi-hls-static:track-%3esoundcloud%3atracks%3a308946187"
    "?sid=160&flags=8232&sn=25"
)
HOUSE_DIDL = (
    '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/"'
    ' xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"'
    ' xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/"'
    ' xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
    '<item id="10032028track-%3esoundcloud%3atracks%3a308946187"'
    ' parentID="10032028track-%3esoundcloud%3atracks%3a308946187"'
    ' restricted="true">'
    "<dc:title>Some Song</dc:title>"
    "<dc:creator>Some Artist</dc:creator>"
    "<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
    '<desc id="cdudn" nameSpace="urn:schemas-rinconnetworks-com:metadata-1-0/">'
    "SA_RINCON40967_X_#Svc40967-0a1b2c3d-Token</desc>"
    "</item></DIDL-Lite>"
)


def test_track_uri_exact():
    assert track_uri("308946187", 25) == HOUSE_URI


def test_track_metadata_exact():
    assert (
        track_metadata("308946187", "Some Song", "Some Artist", "0a1b2c3d")
        == HOUSE_DIDL
    )


def test_playable_track():
    track = playable_track("308946187", "Some Song", "Some Artist", 25, "0a1b2c3d")
    assert (track.track_id, track.uri, track.metadata) == (
        "308946187",
        HOUSE_URI,
        HOUSE_DIDL,
    )


def test_metadata_escapes_xml():
    """Titles and artists with markup characters stay well-formed XML."""
    title = 'Rock & Roll <live> "encore" \'93'
    artist = "AC/DC & <Friends>"
    didl = track_metadata("1", title, artist, ACCOUNT_ID)
    assert '<dc:title>Rock &amp; Roll &lt;live&gt; "encore" \'93</dc:title>' in didl
    assert "<dc:creator>AC/DC &amp; &lt;Friends&gt;</dc:creator>" in didl

    # soco parses it back to the same values.
    (item,) = from_didl_string(didl)
    assert item.title == title
    assert item.creator == artist
    assert item.item_id == "10032028track-%3esoundcloud%3atracks%3a1"
    assert item.desc == f"SA_RINCON40967_X_#Svc40967-{ACCOUNT_ID}-Token"


def test_metadata_without_title_or_artist():
    didl = track_metadata("1", None, None, ACCOUNT_ID)
    assert "<dc:title></dc:title><dc:creator></dc:creator>" in didl


def test_no_metadata_without_account_id():
    """Without the account id the bare URI is sent, which still plays."""
    assert track_metadata("1", "Title", "Artist", None) == ""
    assert track_metadata("1", "Title", "Artist", "") == ""
    assert playable_track("1", "Title", "Artist", 25, None).uri.endswith("&sn=25")


def test_discover_account_from_soundcloud_favorite(device):
    """The sn comes from the favorite's URI, the account id from its resMD."""
    assert discover_account(device) == AccountDiscovery(sn=SN, account_id=ACCOUNT_ID)
    # soco asked the speaker for its favorites.
    args = dict(device.contentDirectory.Browse.call_args.args[0])
    assert args["ObjectID"] == "FV:2"


def test_discover_account_ignores_other_services(device):
    set_favorites(device, SPOTIFY_FAVORITE)
    assert discover_account(device) == AccountDiscovery(sn=None, account_id=None)


def test_discover_account_without_favorites(device):
    set_favorites(device)
    assert discover_account(device) == AccountDiscovery()


def test_discover_account_survives_speaker_error(device):
    device.contentDirectory.Browse.side_effect = OSError("down")
    assert discover_account(device) == AccountDiscovery()


def test_discover_account_combines_favorites(device):
    """A favorite with a foreign descriptor still gives the serial number."""
    set_favorites(
        device,
        favorite_xml(
            1,
            "Odd",
            "x-sonosapi-hls-static:track-%3esoundcloud%3atracks%3a1?sid=160&sn=9",
            "SA_RINCON65031_",
        ),
        SOUNDCLOUD_FAVORITE,
    )
    assert discover_account(device) == AccountDiscovery(sn=9, account_id=ACCOUNT_ID)


def test_discover_account_does_not_confuse_sid_prefix(device):
    """sid=1601 is another service, not SoundCloud's 160."""
    set_favorites(
        device,
        favorite_xml(
            1,
            "Other",
            "x-sonosapi-stream:abc?sid=1601&flags=1&sn=4",
            "SA_RINCON409863_X_#Svc409863-0-Token",
        ),
    )
    assert discover_account(device) == AccountDiscovery()

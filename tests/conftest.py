"""
Shared fixtures for the Sonos Music test suite.

Two seams are faked: the speaker object (``SoCo``, replaced by a
``MagicMock``) and HTTP to SoundCloud (``aioclient_mock``). Everything
between is real code, including soco's parsing of the favorites a speaker
returns and Home Assistant's OAuth2 token handling.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from xml.sax.saxutils import escape

import pytest
from homeassistant.components.application_credentials import (
    ClientCredential,
    async_import_client_credential,
)
from homeassistant.const import CONF_HOST
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from soco.data_structures import DidlMusicTrack, DidlResource, Queue
from soco.music_library import MusicLibrary

from custom_components.sonos_music.const import (
    CONF_ACCOUNT_ID,
    CONF_DISCOVERED_ACCOUNT_ID,
    CONF_DISCOVERED_SN,
    CONF_PERMALINK_URL,
    CONF_SN,
    CONF_USER_ID,
    CONF_USERNAME,
    DOMAIN,
)

HOST = "192.168.1.50"
HOUSEHOLD_ID = "Sonos_HOUSEHOLD"
PLAYER_ENTITY_ID = "media_player.kitchen"
PLAYER_UID = "RINCON_KITCHEN01400"

CLIENT_ID = "CLIENT-ID"
CLIENT_SECRET = "CLIENT-SECRET"
CREDENTIAL_ID = "soundcloud_app"
ACCESS_TOKEN = "ACCESS-TOKEN-SECRET"
REFRESH_TOKEN = "REFRESH-TOKEN-SECRET"

USER_ID = "948745750"
USERNAME = "house.listener"
PERMALINK_URL = "https://soundcloud.com/house-listener"
ME = {
    "urn": f"soundcloud:users:{USER_ID}",
    "kind": "user",
    "username": USERNAME,
    "permalink_url": PERMALINK_URL,
    "avatar_url": "https://i1.sndcdn.com/avatars-000-large.jpg",
}

SN = 7
ACCOUNT_ID = "abcd1234"

DIDL_NS = (
    'xmlns:dc="http://purl.org/dc/elements/1.1/"'
    ' xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"'
    ' xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/"'
    ' xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"'
)


def favorite_xml(number: int, title: str, uri: str, desc: str) -> str:
    """Return one Sonos favorite the way a speaker lists it."""
    res_md = (
        f"<DIDL-Lite {DIDL_NS}>"
        f'<item id="10032028fav{number}" parentID="10032028fav{number}"'
        f' restricted="true"><dc:title>{title}</dc:title>'
        "<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
        '<desc id="cdudn" nameSpace="urn:schemas-rinconnetworks-com:metadata-1-0/">'
        f"{desc}</desc></item></DIDL-Lite>"
    )
    return (
        f'<item id="FV:2/{number}" parentID="FV:2" restricted="false">'
        f"<dc:title>{title}</dc:title>"
        "<upnp:class>object.itemobject.item.sonos-favorite</upnp:class>"
        f"<r:ordinal>{number}</r:ordinal>"
        f'<res protocolInfo="sonos.com-http:*:audio/mpeg:*">{escape(uri)}</res>'
        "<r:type>instantPlay</r:type>"
        f"<r:description>Favorite {number}</r:description>"
        f"<r:resMD>{escape(res_md)}</r:resMD>"
        "</item>"
    )


SPOTIFY_FAVORITE = favorite_xml(
    1,
    "Elsewhere",
    "x-sonos-spotify:spotify%3atrack%3aabc?sid=12&flags=8232&sn=3",
    "SA_RINCON3079_X_#Svc3079-ffff0000-Token",
)
SOUNDCLOUD_FAVORITE = favorite_xml(
    2,
    "Liked Song",
    "x-sonosapi-hls-static:track-%3esoundcloud%3atracks%3a555"
    f"?sid=160&flags=8232&sn={SN}",
    f"SA_RINCON40967_X_#Svc40967-{ACCOUNT_ID}-Token",
)


def set_favorites(device, *favorites: str) -> None:
    """Make the fake speaker list these favorites."""
    device.contentDirectory.Browse.return_value = {
        "Result": f"<DIDL-Lite {DIDL_NS}>{''.join(favorites)}</DIDL-Lite>",
        "NumberReturned": str(len(favorites)),
        "TotalMatches": str(len(favorites)),
        "UpdateID": "1",
    }


def token(expires_in: int = 3600) -> dict:
    """Return a stored OAuth token that expires in the given seconds."""
    return {
        "access_token": ACCESS_TOKEN,
        "refresh_token": REFRESH_TOKEN,
        "expires_in": 3599,
        "expires_at": time.time() + expires_in,
        "scope": "",
        "token_type": "bearer",
    }


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading of the sonos_music custom integration in every test."""
    return enable_custom_integrations


@pytest.fixture(autouse=True)
async def credentials(hass):
    """Register the user's SoundCloud app as an application credential."""
    assert await async_setup_component(hass, "application_credentials", {})
    await async_import_client_credential(
        hass,
        DOMAIN,
        ClientCredential(CLIENT_ID, CLIENT_SECRET, name="My SoundCloud app"),
        CREDENTIAL_ID,
    )


@pytest.fixture
def device():
    """
    Return the fake speaker that stands for the Sonos household.

    Its music library is soco's real one, reading from the faked
    ContentDirectory service. One Spotify and one SoundCloud favorite.
    """
    device = MagicMock(name="device")
    device.household_id = HOUSEHOLD_ID
    device.on_event_loop = []

    def browse(*args, **kwargs):
        device.on_event_loop.append(
            threading.current_thread() is threading.main_thread()
        )
        return device.contentDirectory.Browse.return_value

    device.contentDirectory.Browse.side_effect = browse
    set_favorites(device, SPOTIFY_FAVORITE, SOUNDCLOUD_FAVORITE)
    device.music_library = MusicLibrary(device)
    return device


@pytest.fixture(autouse=True)
def soco_seams(device):
    """Patch every way the speaker discovery could reach the network."""
    with (
        patch("custom_components.sonos_music.client.SoCo", return_value=device) as soco,
        patch(
            "custom_components.sonos_music.client.socket.gethostbyname",
            side_effect=lambda host: host,
        ),
    ):
        yield soco


def entry_data(**overrides) -> dict:
    """Return the data of a configured entry."""
    return {
        "auth_implementation": CREDENTIAL_ID,
        "token": token(),
        CONF_USER_ID: USER_ID,
        CONF_USERNAME: USERNAME,
        CONF_PERMALINK_URL: PERMALINK_URL,
        CONF_HOST: HOST,
        CONF_DISCOVERED_SN: SN,
        CONF_DISCOVERED_ACCOUNT_ID: ACCOUNT_ID,
        **overrides,
    }


@pytest.fixture
def config_entry(hass):
    """Return a Sonos Music config entry added to hass (not set up)."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title=USERNAME,
        unique_id=USER_ID,
        data=entry_data(),
        options={CONF_SN: SN, CONF_ACCOUNT_ID: ACCOUNT_ID},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def loaded_entry(hass, config_entry):
    """Return a signed-in, loaded Sonos Music config entry."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry


@pytest.fixture
def coordinator():
    """
    Return the fake group coordinator that play commands end up on.

    It keeps a queue of ten tracks (``queue``, the URIs in queue order) and
    answers ``get_queue`` from it with soco's own item classes. A track goes
    in where the request asks, or at ``lands_at`` when a test sets it, and
    the speaker answers with that position, or with ``reports`` when set.
    Shuffle is off unless a test turns it on.
    """
    coordinator = MagicMock(name="coordinator")
    coordinator.shuffle = False
    coordinator.queue = [f"x-file-cifs://nas/music/{n}.mp3" for n in range(1, 11)]
    coordinator.lands_at = None
    coordinator.reports = None

    def get_queue(start=0, max_items=100):
        coordinator.on_event_loop.append(
            threading.current_thread() is threading.main_thread()
        )
        uris = coordinator.queue[start : start + max_items]
        items = [
            DidlMusicTrack(
                title=f"Track {start + index}",
                parent_id="Q:0",
                item_id=f"Q:0/{start + index + 1}",
                resources=[DidlResource(uri=uri, protocol_info="a:b:c:d")],
            )
            for index, uri in enumerate(uris)
        ]
        return Queue(items, len(items), len(coordinator.queue), 1)

    coordinator.get_queue.side_effect = get_queue
    coordinator.get_current_track_info.return_value = {"playlist_position": "3"}
    coordinator.queue_size = 10
    coordinator.on_event_loop = []
    coordinator.appended = 0

    def add_uri_to_queue(args, **kwargs):
        coordinator.on_event_loop.append(
            threading.current_thread() is threading.main_thread()
        )
        desired = dict(args)["DesiredFirstTrackNumberEnqueued"]
        if not desired:
            coordinator.appended += 1
            desired = coordinator.queue_size + coordinator.appended
        landed = coordinator.lands_at or desired
        coordinator.queue.insert(landed - 1, dict(args)["EnqueuedURI"])
        return {"FirstTrackNumberEnqueued": str(coordinator.reports or desired)}

    coordinator.avTransport.AddURIToQueue.side_effect = add_uri_to_queue
    return coordinator


@pytest.fixture
def speaker(coordinator):
    """Return the fake speaker behind the media player entity."""
    speaker = MagicMock(name="speaker")
    speaker.group.coordinator = coordinator
    return speaker


@pytest.fixture
def sonos_player(hass, speaker):
    """Register a Sonos media player the way the Sonos integration does."""
    sonos_entry = MockConfigEntry(domain="sonos", title="Sonos")
    sonos_entry.add_to_hass(hass)
    sonos_entry.runtime_data = SimpleNamespace(
        unique_id_speaker_mappings={PLAYER_UID: SimpleNamespace(soco=speaker)}
    )
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=sonos_entry.entry_id,
        identifiers={("sonos", PLAYER_UID)},
        configuration_url=f"http://{HOST}:1400/support/review",
    )
    er.async_get(hass).async_get_or_create(
        "media_player",
        "sonos",
        PLAYER_UID,
        suggested_object_id="kitchen",
        config_entry=sonos_entry,
        device_id=dev.id,
    )
    return sonos_entry

"""
Shared fixtures for the Sonos Music test suite.

soco is exercised for real down to two seams: the speaker object (``SoCo``,
replaced by a ``MagicMock``) and the SMAPI SOAP transport
(``MusicServiceSoapClient.call``, replaced by ``FakeSmapi``). Everything
between (service lookup, auth flow, response parsing, DIDL) is soco's code.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.const import CONF_HOST
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from soco.exceptions import MusicServiceException
from soco.music_services.music_service import MusicServiceSoapClient

from custom_components.sonos_music.const import (
    CONF_HOUSEHOLD_ID,
    CONF_SERVICE_ID,
    CONF_SERVICE_NAME,
    CONF_SN,
    DOMAIN,
    STORAGE_KEY,
)

HOST = "192.168.1.50"
HOUSEHOLD_ID = "Sonos_HOUSEHOLD"
SERVICE_ID = "160"
SERVICE_TYPE = "40967"
TOKEN = "TOKEN-SECRET"
KEY = "KEY-SECRET"
REG_URL = "https://soundcloud.example/activate"
LINK_CODE = "ABC123"
PLAYER_ENTITY_ID = "media_player.kitchen"
PLAYER_UID = "RINCON_KITCHEN01400"

SERVICES_XML = """<Services SchemaVersion="1">
<Service Id="160" Name="SoundCloud" Version="1.1"
  Uri="http://sc.example/smapi" SecureUri="https://sc.example/smapi"
  ContainerType="MService" Capabilities="513">
  <Policy Auth="AppLink" PollInterval="30"/>
  <Presentation><PresentationMap Version="2" Uri="https://sc.example/pmap.xml"/></Presentation>
</Service>
<Service Id="9" Name="Linky" Version="1.1"
  Uri="http://linky.example/smapi" SecureUri="https://linky.example/smapi"
  ContainerType="MService" Capabilities="513">
  <Policy Auth="DeviceLink" PollInterval="30"/>
  <Presentation><PresentationMap Version="2" Uri="https://linky.example/pmap.xml"/></Presentation>
</Service>
<Service Id="254" Name="Anon Radio" Version="1.1"
  Uri="http://radio.example/smapi" SecureUri="https://radio.example/smapi"
  ContainerType="MService" Capabilities="513">
  <Policy Auth="Anonymous" PollInterval="30"/>
</Service>
</Services>"""

PMAP_XML = b"""<Presentation><PresentationMap type="Search"><Match><SearchCategories>
<Category id="tracks" mappedId="search:tracks"/>
<Category id="artists" mappedId="search:artists"/>
<Category id="playlists" mappedId="search:playlists"/>
<Category id="albums" mappedId="search:albums"/>
</SearchCategories></Match></PresentationMap></Presentation>"""

TRACK = {
    "id": "track:111",
    "itemType": "track",
    "title": "Song One",
    "mimeType": "audio/mpeg",
    "trackMetadata": {
        "artist": "Artist A",
        "album": "Album A",
        "albumArtURI": "https://img.example/1.jpg",
        "duration": "200",
        "canPlay": "true",
    },
}
PLAYLIST = {
    "id": "playlist:9",
    "itemType": "playlist",
    "title": "Mix",
    "artist": "DJ B",
    "albumArtURI": {
        "@requiresAuthentication": "false",
        "#text": "https://img.example/p.jpg",
    },
    "canPlay": "true",
    "canEnumerate": "true",
}
LIKES = {"id": "likes", "itemType": "container", "title": "Likes", "canPlay": "false"}


class FakeSmapi:
    """Stand-in for the SMAPI SOAP transport of a music service."""

    def __init__(self) -> None:
        """Start with canned answers for every SMAPI method the code calls."""
        self.calls: list[tuple[str, dict]] = []
        self.on_event_loop: list[bool] = []
        self.errors: dict[str, Exception] = {}
        self.responses: dict[str, dict] = {
            "getAppLink": {
                "getAppLinkResult": {
                    "authorizeAccount": {
                        "appUrlStringId": "SIGN_IN",
                        "deviceLink": {
                            "regUrl": REG_URL,
                            "linkCode": LINK_CODE,
                            "showLinkCode": "true",
                        },
                    }
                }
            },
            "getDeviceLinkCode": {
                "getDeviceLinkCodeResult": {
                    "regUrl": REG_URL,
                    "linkCode": LINK_CODE,
                    "linkDeviceId": "LINKDEV",
                }
            },
            "getDeviceAuthToken": {
                "getDeviceAuthTokenResult": {"authToken": TOKEN, "privateKey": KEY}
            },
            "search": {
                "searchResult": {
                    "index": "0",
                    "count": "2",
                    "total": "2",
                    "mediaMetadata": TRACK,
                    "mediaCollection": PLAYLIST,
                }
            },
            "getMetadata": {
                "getMetadataResult": {
                    "index": "0",
                    "count": "2",
                    "total": "2",
                    "mediaCollection": [LIKES, PLAYLIST],
                }
            },
        }

    def __call__(self, soap_client, method, args=None):
        self.on_event_loop.append(threading.current_thread() is threading.main_thread())
        self.calls.append((method, dict(args or [])))
        if method in self.errors:
            raise self.errors[method]
        if method not in self.responses:
            msg = f"unexpected SMAPI call {method}"
            raise MusicServiceException(msg)
        return self.responses[method]

    def methods(self) -> list[str]:
        return [method for method, _ in self.calls]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading of the sonos_music custom integration in every test."""
    return enable_custom_integrations


@pytest.fixture
def device():
    """Return the fake speaker that stands for the Sonos household."""
    device = MagicMock(name="device")
    device.household_id = HOUSEHOLD_ID
    device.musicServices.ListAvailableServices.return_value = {
        "AvailableServiceDescriptorList": SERVICES_XML
    }
    device.systemProperties.GetString.return_value = {"StringValue": "DEVICE-ID"}
    device.deviceProperties.GetHouseholdID.return_value = {
        "CurrentHouseholdID": HOUSEHOLD_ID
    }
    device.music_library.get_sonos_favorites.return_value = []
    return device


@pytest.fixture
def smapi():
    """Replace the SMAPI SOAP transport with a fake."""
    fake = FakeSmapi()
    with patch.object(MusicServiceSoapClient, "call", autospec=True, side_effect=fake):
        yield fake


@pytest.fixture(autouse=True)
def soco_seams(device, smapi):
    """Patch every way soco could reach the network."""
    with (
        patch("custom_components.sonos_music.client.SoCo", return_value=device) as soco,
        patch(
            "custom_components.sonos_music.client.socket.gethostbyname",
            side_effect=lambda host: host,
        ),
        patch(
            "soco.music_services.music_service.requests.get",
            return_value=SimpleNamespace(content=PMAP_XML),
        ),
        patch(
            "soco.music_services.accounts.Account.get_accounts",
            side_effect=OSError("no account list on this firmware"),
        ),
    ):
        yield soco


@pytest.fixture
def stored_token(hass_storage):
    """Seed Home Assistant storage with a token for SoundCloud."""
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": {"default": {f"{SERVICE_ID}#{HOUSEHOLD_ID}": [TOKEN, KEY]}},
    }


@pytest.fixture
def config_entry(hass):
    """Return a Sonos Music config entry added to hass (not set up)."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="SoundCloud",
        unique_id=f"{HOUSEHOLD_ID}_{SERVICE_ID}",
        data={
            CONF_HOST: HOST,
            CONF_HOUSEHOLD_ID: HOUSEHOLD_ID,
            CONF_SERVICE_NAME: "SoundCloud",
            CONF_SERVICE_ID: SERVICE_ID,
        },
        options={CONF_SN: 25},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def loaded_entry(hass, config_entry, stored_token):
    """Return a linked, loaded Sonos Music config entry."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry


@pytest.fixture
def coordinator():
    """Return the fake group coordinator that play commands end up on."""
    coordinator = MagicMock(name="coordinator")
    coordinator.get_current_track_info.return_value = {"playlist_position": "3"}
    coordinator.queue_size = 10
    coordinator.on_event_loop = []

    def add_uri_to_queue(args, **kwargs):
        coordinator.on_event_loop.append(
            threading.current_thread() is threading.main_thread()
        )
        desired = dict(args)["DesiredFirstTrackNumberEnqueued"]
        return {"FirstTrackNumberEnqueued": str(desired or 11)}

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

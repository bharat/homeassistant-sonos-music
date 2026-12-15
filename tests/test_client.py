"""Tests for the blocking soco client helpers."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from soco.data_structures import to_didl_string
from soco.music_services.data_structures import parse_response

from custom_components.sonos_music.client import (
    SonosMusicClient,
    _next_queue_position,
    build_service,
    discover_serial_number,
    list_service_names,
)
from custom_components.sonos_music.token_store import HassTokenStore

from .conftest import PLAYLIST, SERVICE_TYPE, TRACK


def _client(hass, device, name="SoundCloud", sn=25):
    return SonosMusicClient(
        device, build_service(device, name, HassTokenStore(hass)), sn
    )


async def test_service_list_comes_from_the_chosen_speaker(hass, device):
    """The service list is read from the given device, not from discovery."""
    with patch("soco.discovery.any_soco", side_effect=AssertionError("discovery")):
        assert list_service_names(device) == ["Anon Radio", "Linky", "SoundCloud"]
        _client(hass, device)
    device.musicServices.ListAvailableServices.assert_called()


async def test_applink_desc_and_serial_number(hass, device):
    """AppLink services get the token descriptor and the configured sn."""
    client = _client(hass, device, sn=25)
    assert client.desc == f"SA_RINCON{SERVICE_TYPE}_X_#Svc{SERVICE_TYPE}-0-Token"
    assert client.uri_for("track:111", "track") == (
        "soco://0ffffffftrack%253A111?sid=160&sn=25"
    )
    assert client.uri_for("playlist:9", "playlist") == (
        "x-rincon-cpcontainer:0fffffffplaylist%3A9"
    )
    metadata = client.metadata_for("track:111", "track")
    assert f"SA_RINCON{SERVICE_TYPE}_X_#Svc{SERVICE_TYPE}-0-Token</desc>" in metadata
    assert 'id="0ffffffftrack%3A111"' in metadata
    assert "sid=160&amp;sn=25" in metadata


async def test_uri_and_metadata_match_soco(hass, device):
    """
    With sn 0 on a DeviceLink service the output equals soco's own.

    This guards against drift from the construction in soco's music service
    data structures, which is the one known to work on speakers.
    """
    client = _client(hass, device, name="Linky", sn=0)
    result = parse_response(
        client.service,
        {
            "searchResult": {
                "count": "2",
                "mediaMetadata": TRACK,
                "mediaCollection": PLAYLIST,
            }
        },
        "tracks",
    )
    for item in result:
        item_id = item.metadata["id"]
        item_type = item.metadata["item_type"]
        assert client.uri_for(item_id, item_type) == item.uri
        assert client.metadata_for(item_id, item_type) == to_didl_string(item)


async def test_discover_serial_number_from_accounts(hass, device):
    """The speaker's account list wins when it has the service."""
    client = _client(hass, device)
    accounts = {
        "3": SimpleNamespace(service_type="2311", serial_number="3"),
        "7": SimpleNamespace(service_type=SERVICE_TYPE, serial_number="7"),
    }
    with patch(
        "soco.music_services.accounts.Account.get_accounts", return_value=accounts
    ):
        assert discover_serial_number(device, client.service) == 7


async def test_discover_serial_number_from_favorites(hass, device):
    """Without an account list, a Sonos favorite of the service gives the sn."""
    client = _client(hass, device)
    device.music_library.get_sonos_favorites.return_value = [
        SimpleNamespace(
            resources=[SimpleNamespace(uri="x-sonos-http:t.mp3?sid=9&flags=1&sn=4")]
        ),
        SimpleNamespace(
            resources=[
                SimpleNamespace(
                    uri="x-sonos-http:track%3a1.mp3?sid=160&flags=8224&sn=25"
                )
            ]
        ),
    ]
    assert discover_serial_number(device, client.service) == 25


async def test_discover_serial_number_unknown(hass, device):
    """Nothing found, or any failure, means unknown."""
    client = _client(hass, device)
    assert discover_serial_number(device, client.service) is None
    device.music_library.get_sonos_favorites.side_effect = OSError("boom")
    assert discover_serial_number(device, client.service) is None


def test_next_queue_position():
    """The position after the current track, clamped to the queue length."""
    coordinator = MagicMock()
    coordinator.queue_size = 10
    coordinator.get_current_track_info.return_value = {"playlist_position": "3"}
    assert _next_queue_position(coordinator) == 4

    # A stale position (for example while a TV input plays) is clamped.
    coordinator.queue_size = 0
    assert _next_queue_position(coordinator) == 1

    coordinator.queue_size = 5
    coordinator.get_current_track_info.return_value = {
        "playlist_position": "NOT_IMPLEMENTED"
    }
    assert _next_queue_position(coordinator) == 1

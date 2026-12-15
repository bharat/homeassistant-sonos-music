"""Tests for setting up Sonos Music config entries."""

from __future__ import annotations

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.sonos_music.const import DOMAIN, OAUTH2_TOKEN

from .conftest import ACCOUNT_ID, CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN, SN, token


def _reauth_flows(hass):
    return [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["context"]["source"] == SOURCE_REAUTH
    ]


async def test_setup_and_unload(hass, loaded_entry, aioclient_mock, soco_seams):
    """A signed-in entry loads without calling SoundCloud or the speaker."""
    assert loaded_entry.state is ConfigEntryState.LOADED
    data = loaded_entry.runtime_data
    assert (data.sn, data.sn_source) == (SN, "discovered")
    assert (data.account_id, data.account_id_source) == (ACCOUNT_ID, "discovered")
    assert aioclient_mock.call_count == 0
    soco_seams.assert_not_called()

    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    assert loaded_entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_refreshes_expired_token(hass, config_entry, aioclient_mock):
    """An expired token is refreshed at setup and the new one is stored."""
    hass.config_entries.async_update_entry(
        config_entry, data={**config_entry.data, "token": token(expires_in=-60)}
    )
    aioclient_mock.post(
        OAUTH2_TOKEN,
        json={
            "access_token": "FRESH-ACCESS",
            "refresh_token": "FRESH-REFRESH",
            "expires_in": 3599,
        },
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)

    _, _, sent, _ = aioclient_mock.mock_calls[0]
    assert sent == {
        "grant_type": "refresh_token",
        "refresh_token": REFRESH_TOKEN,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
    }
    # Refresh tokens are single use: the new one replaces the old.
    assert config_entry.data["token"]["access_token"] == "FRESH-ACCESS"
    assert config_entry.data["token"]["refresh_token"] == "FRESH-REFRESH"


async def test_setup_refresh_refused_starts_reauth(hass, config_entry, aioclient_mock):
    """SoundCloud refusing the refresh token fails setup and asks to sign in."""
    hass.config_entries.async_update_entry(
        config_entry, data={**config_entry.data, "token": token(expires_in=-60)}
    )
    aioclient_mock.post(OAUTH2_TOKEN, status=400, json={"error": "invalid_grant"})
    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert len(_reauth_flows(hass)) == 1


async def test_setup_retries_when_soundcloud_is_down(
    hass, config_entry, aioclient_mock
):
    """A server error during the refresh is retried, not treated as a bad login."""
    hass.config_entries.async_update_entry(
        config_entry, data={**config_entry.data, "token": token(expires_in=-60)}
    )
    aioclient_mock.post(OAUTH2_TOKEN, status=503)
    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert _reauth_flows(hass) == []


async def test_first_version_entry_is_refused(hass, caplog):
    """An entry of the SMAPI linking version cannot be migrated."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        title="SoundCloud",
        data={"host": "192.168.1.50", "service_name": "SoundCloud"},
        options={"sn": 25},
    )
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR
    assert "Remove the entry and add Sonos Music again" in caplog.text

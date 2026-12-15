"""Tests for setting up and removing Sonos Music config entries."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState

from custom_components.sonos_music.token_store import async_get_token_store

from .conftest import HOUSEHOLD_ID, SERVICE_ID


async def test_setup_and_unload(hass, loaded_entry, smapi):
    """A linked entry loads without calling the music service."""
    assert loaded_entry.state is ConfigEntryState.LOADED
    client = loaded_entry.runtime_data
    assert client.linked
    assert client.sn == 25
    assert client.service.service_name == "SoundCloud"
    assert smapi.calls == []

    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    assert loaded_entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_without_token_loads_unlinked(hass, config_entry, caplog):
    """A missing token does not block setup; it is reported as not linked."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.LOADED
    assert not config_entry.runtime_data.linked
    assert "is not linked" in caplog.text


async def test_setup_retries_when_speaker_is_unreachable(
    hass, config_entry, stored_token, device
):
    """An unreachable speaker puts the entry in setup retry."""
    device.musicServices.ListAvailableServices.side_effect = OSError("down")
    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_remove_entry_forgets_token(hass, loaded_entry):
    """Removing the entry deletes its token from storage."""
    store = await async_get_token_store(hass)
    assert store.has_token(SERVICE_ID, HOUSEHOLD_ID)

    await hass.config_entries.async_remove(loaded_entry.entry_id)
    await hass.async_block_till_done()

    assert not store.has_token(SERVICE_ID, HOUSEHOLD_ID)

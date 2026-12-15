"""Tests for the Home Assistant backed soco token store."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from soco.music_services.token_store import TokenStoreBase

from custom_components.sonos_music.const import STORAGE_KEY
from custom_components.sonos_music.token_store import (
    HassTokenStore,
    async_get_token_store,
)

from .conftest import HOUSEHOLD_ID, KEY, SERVICE_ID, TOKEN


async def test_round_trip_through_storage(hass, hass_storage):
    """A saved token survives a flush and a fresh store instance."""
    store = HassTokenStore(hass)
    await store.async_load()
    assert isinstance(store, TokenStoreBase)
    assert not store.has_token(SERVICE_ID, HOUSEHOLD_ID)

    store.save_token_pair(SERVICE_ID, HOUSEHOLD_ID, (TOKEN, KEY))
    assert store.has_token(SERVICE_ID, HOUSEHOLD_ID)
    await store.async_flush()

    assert hass_storage[STORAGE_KEY]["data"] == {
        "default": {f"{SERVICE_ID}#{HOUSEHOLD_ID}": [TOKEN, KEY]}
    }

    fresh = HassTokenStore(hass)
    assert not fresh.has_token(SERVICE_ID, HOUSEHOLD_ID)
    await fresh.async_load()
    assert fresh.load_token_pair(SERVICE_ID, HOUSEHOLD_ID) == [TOKEN, KEY]
    # Integer and string service ids address the same token.
    assert fresh.has_token(int(SERVICE_ID), HOUSEHOLD_ID)


async def test_save_from_executor_thread_is_persisted(hass, hass_storage):
    """Soco saves refreshed tokens from a worker thread; they reach disk."""
    store = await async_get_token_store(hass)
    with patch("custom_components.sonos_music.token_store.SAVE_DELAY", 0):
        await hass.async_add_executor_job(
            store.save_token_pair, SERVICE_ID, HOUSEHOLD_ID, ("new-token", "new-key")
        )
    for _ in range(50):
        await asyncio.sleep(0.01)
        await hass.async_block_till_done()
        if STORAGE_KEY in hass_storage:
            break

    assert hass_storage[STORAGE_KEY]["data"]["default"] == {
        f"{SERVICE_ID}#{HOUSEHOLD_ID}": ["new-token", "new-key"]
    }


async def test_missing_token_raises_key_error(hass):
    """Loading a token that was never saved raises, as soco expects."""
    store = await async_get_token_store(hass)
    with pytest.raises(KeyError):
        store.load_token_pair(SERVICE_ID, HOUSEHOLD_ID)


async def test_delete_token_pair(hass, hass_storage, stored_token):
    """Deleting a token removes it from memory and from disk."""
    store = await async_get_token_store(hass)
    assert store.has_token(SERVICE_ID, HOUSEHOLD_ID)

    await store.async_delete_token_pair(SERVICE_ID, HOUSEHOLD_ID)

    assert not store.has_token(SERVICE_ID, HOUSEHOLD_ID)
    assert hass_storage[STORAGE_KEY]["data"] == {"default": {}}


async def test_shared_store_is_a_singleton(hass, stored_token):
    """Every caller gets the same loaded store."""
    first = await async_get_token_store(hass)
    second = await async_get_token_store(hass)
    assert first is second
    assert first.load_token_pair(SERVICE_ID, HOUSEHOLD_ID) == [TOKEN, KEY]

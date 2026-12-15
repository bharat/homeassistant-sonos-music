"""
Token store for soco music services, backed by Home Assistant storage.

soco reads and writes tokens synchronously, from executor threads, so the
tokens live in memory behind a lock and are written to disk through
``homeassistant.helpers.storage.Store`` on the event loop.
"""

from __future__ import annotations

import asyncio
import threading
from typing import TYPE_CHECKING

from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey
from soco.music_services.token_store import TokenStoreBase

from .const import DOMAIN, STORAGE_KEY, STORAGE_VERSION, TOKEN_COLLECTION

if TYPE_CHECKING:
    from collections.abc import Sequence

    from homeassistant.core import HomeAssistant

type TokenData = dict[str, dict[str, list[str]]]

DATA_TOKEN_STORE: HassKey[HassTokenStore] = HassKey(f"{DOMAIN}_token_store")

SAVE_DELAY = 1


def token_key(music_service_id: str | int, household_id: str) -> str:
    """Return the storage key for a music service in a household."""
    return f"{music_service_id}#{household_id}"


class HassTokenStore(TokenStoreBase):
    """A soco token store that persists through Home Assistant's Store."""

    def __init__(
        self, hass: HomeAssistant, token_collection: str = TOKEN_COLLECTION
    ) -> None:
        """Initialize an empty store. Call ``async_load`` before use."""
        super().__init__(token_collection=token_collection)
        self._hass = hass
        self._store: Store[TokenData] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._data: TokenData = {}
        self._lock = threading.Lock()
        self._load_lock = asyncio.Lock()
        self._loaded = False

    async def async_load(self) -> None:
        """Load the tokens from disk once."""
        async with self._load_lock:
            if self._loaded:
                return
            data = await self._store.async_load()
            with self._lock:
                self._data = data or {}
            self._loaded = True

    async def async_flush(self) -> None:
        """Write the tokens to disk now."""
        await self._store.async_save(self._snapshot())

    async def async_delete_token_pair(
        self, music_service_id: str | int, household_id: str
    ) -> None:
        """Forget the token of a music service and write the change to disk."""
        with self._lock:
            self._data.get(self.token_collection, {}).pop(
                token_key(music_service_id, household_id), None
            )
        await self.async_flush()

    def save_token_pair(
        self,
        music_service_id: str | int,
        household_id: str,
        token_pair: Sequence[str],
    ) -> None:
        """Save a (token, key) pair. Safe to call from any thread."""
        with self._lock:
            self._data.setdefault(self.token_collection, {})[
                token_key(music_service_id, household_id)
            ] = list(token_pair)
        self._hass.loop.call_soon_threadsafe(
            self._store.async_delay_save, self._snapshot, SAVE_DELAY
        )

    def load_token_pair(
        self, music_service_id: str | int, household_id: str
    ) -> list[str]:
        """Return the (token, key) pair. Raises KeyError when there is none."""
        with self._lock:
            return list(
                self._data.get(self.token_collection, {})[
                    token_key(music_service_id, household_id)
                ]
            )

    def has_token(self, music_service_id: str | int, household_id: str) -> bool:
        """Return True if a token is stored for the music service."""
        with self._lock:
            return token_key(music_service_id, household_id) in self._data.get(
                self.token_collection, {}
            )

    def _snapshot(self) -> TokenData:
        """Return a copy of the tokens for writing."""
        with self._lock:
            return {
                collection: {key: list(pair) for key, pair in tokens.items()}
                for collection, tokens in self._data.items()
            }


async def async_get_token_store(hass: HomeAssistant) -> HassTokenStore:
    """Return the loaded token store shared by all config entries."""
    if (store := hass.data.get(DATA_TOKEN_STORE)) is None:
        store = hass.data[DATA_TOKEN_STORE] = HassTokenStore(hass)
    await store.async_load()
    return store

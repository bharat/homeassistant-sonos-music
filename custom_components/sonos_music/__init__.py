"""Sonos Music: search, browse and play a Sonos music service from dashboards."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from homeassistant.const import CONF_HOST
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv

from .client import SERVICE_ERRORS, SonosMusicClient
from .const import (
    CONF_HOUSEHOLD_ID,
    CONF_SERVICE_ID,
    CONF_SERVICE_NAME,
    CONF_SN,
    DEFAULT_SN,
    DOMAIN,
)
from .token_store import async_get_token_store
from .websocket import async_register_commands

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.typing import ConfigType

    type SonosMusicConfigEntry = ConfigEntry[SonosMusicClient]

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:  # noqa: ARG001
    """Register the WebSocket commands once for all entries."""
    async_register_commands(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SonosMusicConfigEntry) -> bool:
    """Connect to the speaker and build the music service client."""
    token_store = await async_get_token_store(hass)
    try:
        client = await hass.async_add_executor_job(
            SonosMusicClient.build,
            entry.data[CONF_HOST],
            entry.data[CONF_SERVICE_NAME],
            token_store,
            entry.options.get(CONF_SN, DEFAULT_SN),
        )
    except SERVICE_ERRORS as err:
        msg = f"Cannot reach the Sonos speaker at {entry.data[CONF_HOST]}: {err}"
        raise ConfigEntryNotReady(msg) from err
    if not client.linked:
        _LOGGER.warning(
            "%s is not linked: no token is stored. Remove the entry and add it "
            "again to link the account",
            entry.title,
        )
    entry.runtime_data = client
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    return True


async def async_unload_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: SonosMusicConfigEntry,  # noqa: ARG001
) -> bool:
    """Unload a config entry. The client holds no connections to close."""
    return True


async def async_remove_entry(hass: HomeAssistant, entry: SonosMusicConfigEntry) -> None:
    """Forget the token when the entry is removed."""
    token_store = await async_get_token_store(hass)
    await token_store.async_delete_token_pair(
        entry.data[CONF_SERVICE_ID], entry.data[CONF_HOUSEHOLD_ID]
    )


async def _async_reload_entry(
    hass: HomeAssistant, entry: SonosMusicConfigEntry
) -> None:
    """Reload the entry so a changed option takes effect."""
    await hass.config_entries.async_reload(entry.entry_id)

"""Sonos Music: search and browse SoundCloud, play it on Sonos, from dashboards."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    OAuth2TokenRequestError,
    OAuth2TokenRequestReauthError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.config_entry_oauth2_flow import (
    ImplementationUnavailableError,
    OAuth2Session,
    async_get_config_entry_implementation,
)

from .api import SoundCloudApi
from .const import (
    CONF_ACCOUNT_ID,
    CONF_DISCOVERED_ACCOUNT_ID,
    CONF_DISCOVERED_SN,
    CONF_SN,
    DEFAULT_SN,
    DOMAIN,
    SOURCE_DEFAULT,
    SOURCE_DISCOVERED,
    SOURCE_MANUAL,
)
from .history import RecentlyPlayed
from .websocket import async_register_commands

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.typing import ConfigType

    type SonosMusicConfigEntry = ConfigEntry[SonosMusicData]

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# Config entries of the first version (SMAPI linking) cannot be converted:
# they hold no SoundCloud login.
ENTRY_VERSION = 2


@dataclass(slots=True)
class SonosMusicData:
    """Runtime data of a config entry."""

    api: SoundCloudApi
    entry: SonosMusicConfigEntry
    recent: RecentlyPlayed

    @property
    def sn(self) -> int:
        """Return the account serial number used in playback URIs."""
        return int(self.entry.options.get(CONF_SN, DEFAULT_SN))

    @property
    def sn_source(self) -> str:
        """Return where the serial number comes from."""
        discovered = self.entry.data.get(CONF_DISCOVERED_SN)
        if discovered is not None and discovered == self.sn:
            return SOURCE_DISCOVERED
        if CONF_SN in self.entry.options and (
            discovered is not None or self.sn != DEFAULT_SN
        ):
            return SOURCE_MANUAL
        return SOURCE_DEFAULT

    @property
    def account_id(self) -> str | None:
        """Return the household's SoundCloud account id, if known."""
        return self.entry.options.get(CONF_ACCOUNT_ID) or None

    @property
    def account_id_source(self) -> str | None:
        """Return where the account id comes from, or None without one."""
        if (account_id := self.account_id) is None:
            return None
        if account_id == self.entry.data.get(CONF_DISCOVERED_ACCOUNT_ID):
            return SOURCE_DISCOVERED
        return SOURCE_MANUAL


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:  # noqa: ARG001
    """Register the WebSocket commands once for all entries."""
    async_register_commands(hass)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:  # noqa: ARG001
    """Refuse entries of the first version. They must be removed and added again."""
    if entry.version < ENTRY_VERSION:
        _LOGGER.error(
            "%s was set up with the first version of Sonos Music, which cannot be "
            "converted. Remove the entry and add Sonos Music again",
            entry.title,
        )
        return False
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SonosMusicConfigEntry) -> bool:
    """Set up the SoundCloud session. The speaker is not contacted here."""
    try:
        implementation = await async_get_config_entry_implementation(hass, entry)
    except ImplementationUnavailableError as err:
        msg = "The SoundCloud application credentials are not available"
        raise ConfigEntryNotReady(msg) from err
    except ValueError as err:
        msg = (
            "The SoundCloud application credentials this entry was set up with "
            "are gone. Sign in again"
        )
        raise ConfigEntryAuthFailed(msg) from err
    session = OAuth2Session(hass, entry, implementation)
    try:
        await session.async_ensure_token_valid()
    except OAuth2TokenRequestReauthError as err:
        msg = "SoundCloud no longer accepts the stored login. Sign in again"
        raise ConfigEntryAuthFailed(msg) from err
    except OAuth2TokenRequestError as err:
        msg = "Could not refresh the SoundCloud login"
        raise ConfigEntryNotReady(msg) from err

    api = SoundCloudApi(hass, session)
    recent = RecentlyPlayed(hass, entry.entry_id)
    await recent.async_load()
    recent.async_watch_players(entry, api)
    entry.runtime_data = SonosMusicData(api=api, entry=entry, recent=recent)
    return True


async def async_unload_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: SonosMusicConfigEntry,  # noqa: ARG001
) -> bool:
    """Unload a config entry. The entry's own unload callbacks do the work."""
    return True


async def async_remove_entry(hass: HomeAssistant, entry: SonosMusicConfigEntry) -> None:
    """Delete the recently played list of a removed entry."""
    await RecentlyPlayed(hass, entry.entry_id).async_remove()

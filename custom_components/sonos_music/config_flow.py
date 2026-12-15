"""Config flow for Sonos Music: sign in to SoundCloud, then pick a speaker."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ENTITY_ID, CONF_HOST
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.config_entry_oauth2_flow import AbstractOAuth2FlowHandler

from .api import SoundCloudAuthError, SoundCloudError, async_fetch_profile
from .client import SPEAKER_ERRORS, AccountDiscovery, discover_account_at
from .const import (
    CONF_ACCOUNT_ID,
    CONF_DISCOVERED_ACCOUNT_ID,
    CONF_DISCOVERED_SN,
    CONF_PERMALINK_URL,
    CONF_SN,
    CONF_USER_ID,
    CONF_USERNAME,
    DEFAULT_SN,
    DOMAIN,
    SERVICE_NAME,
    SONOS_DOMAIN,
)
from .player import PlayerNotFoundError, async_resolve_host

if TYPE_CHECKING:
    from collections.abc import Mapping

_LOGGER = logging.getLogger(__name__)

SPEAKER_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_ENTITY_ID): selector.EntitySelector(
            selector.EntitySelectorConfig(
                domain="media_player", integration=SONOS_DOMAIN
            )
        ),
        vol.Optional(CONF_HOST): selector.TextSelector(),
    }
)

ACCOUNT_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_SN): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=0, step=1, mode=selector.NumberSelectorMode.BOX
            )
        ),
        vol.Optional(CONF_ACCOUNT_ID): selector.TextSelector(),
    }
)

NOT_FOUND = "not found"


def _account_options(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Return the options stored for an account form submission."""
    return {
        CONF_SN: int(user_input[CONF_SN]),
        CONF_ACCOUNT_ID: (user_input.get(CONF_ACCOUNT_ID) or "").strip(),
    }


def _account_placeholders(discovery: AccountDiscovery) -> dict[str, str]:
    """Return what the account form says was found on the speaker."""
    return {
        "discovered_sn": NOT_FOUND if discovery.sn is None else str(discovery.sn),
        "discovered_account_id": discovery.account_id or NOT_FOUND,
    }


class SonosMusicConfigFlow(AbstractOAuth2FlowHandler, domain=DOMAIN):
    """Sign in to SoundCloud, then learn the household's Sonos account."""

    DOMAIN = DOMAIN
    # Version 1 was the SMAPI linking spike. Its entries cannot be migrated.
    VERSION = 2

    def __init__(self) -> None:
        """Initialize the flow state shared between steps."""
        super().__init__()
        self._data: dict[str, Any] = {}
        self._host: str = ""
        self._discovery = AccountDiscovery()

    @property
    def logger(self) -> logging.Logger:
        """Return the logger the OAuth2 base flow writes to."""
        return _LOGGER

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: ConfigEntry,  # noqa: ARG004
    ) -> SonosMusicOptionsFlow:
        """Return the options flow."""
        return SonosMusicOptionsFlow()

    async def async_step_reauth(
        self,
        entry_data: Mapping[str, Any],  # noqa: ARG002
    ) -> ConfigFlowResult:
        """Start signing in again after SoundCloud refused the stored login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Explain why signing in again is needed, then do it."""
        if user_input is None:
            return self.async_show_form(
                step_id="reauth_confirm",
                description_placeholders={
                    "username": self._get_reauth_entry().title,
                },
            )
        return await self.async_step_user()

    async def async_oauth_create_entry(self, data: dict) -> ConfigFlowResult:
        """Find out who signed in, then go on to the speaker."""
        try:
            profile = await async_fetch_profile(
                self.hass, data["token"]["access_token"]
            )
        except SoundCloudAuthError:
            return self.async_abort(reason="oauth_unauthorized")
        except SoundCloudError:
            _LOGGER.exception("Could not read the SoundCloud profile")
            return self.async_abort(reason="cannot_connect")

        await self.async_set_unique_id(profile["id"])
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data_updates=data
            )
        self._abort_if_unique_id_configured()

        self._data = {
            **data,
            CONF_USER_ID: profile["id"],
            CONF_USERNAME: profile["username"],
            CONF_PERMALINK_URL: profile["permalink_url"],
        }
        return await self.async_step_speaker()

    async def async_step_speaker(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick a speaker of the Sonos household and read the account from it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = (user_input.get(CONF_HOST) or "").strip()
            if not host and (entity_id := user_input.get(CONF_ENTITY_ID)):
                try:
                    host = async_resolve_host(self.hass, entity_id)
                except PlayerNotFoundError:
                    errors["base"] = "no_speaker"
            if not host:
                errors.setdefault("base", "no_speaker")
            else:
                try:
                    self._discovery = await self.hass.async_add_executor_job(
                        discover_account_at, host
                    )
                except SPEAKER_ERRORS:
                    _LOGGER.exception("Cannot reach the Sonos speaker at %s", host)
                    errors["base"] = "cannot_connect"
                else:
                    self._host = host
                    return await self.async_step_account()
        return self.async_show_form(
            step_id="speaker",
            data_schema=self.add_suggested_values_to_schema(SPEAKER_SCHEMA, user_input),
            errors=errors,
            description_placeholders={
                "username": self._data.get(CONF_USERNAME) or SERVICE_NAME
            },
        )

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show what the speaker revealed and let the user correct it."""
        discovery = self._discovery
        if user_input is not None:
            return self.async_create_entry(
                title=self._data.get(CONF_USERNAME) or SERVICE_NAME,
                data={
                    **self._data,
                    CONF_HOST: self._host,
                    CONF_DISCOVERED_SN: discovery.sn,
                    CONF_DISCOVERED_ACCOUNT_ID: discovery.account_id,
                },
                options=_account_options(user_input),
            )
        return self.async_show_form(
            step_id="account",
            data_schema=self.add_suggested_values_to_schema(
                ACCOUNT_SCHEMA,
                {
                    CONF_SN: DEFAULT_SN if discovery.sn is None else discovery.sn,
                    CONF_ACCOUNT_ID: discovery.account_id or "",
                },
            ),
            description_placeholders=_account_placeholders(discovery),
        )


class SonosMusicOptionsFlow(OptionsFlow):
    """Options: the Sonos account values used to build playback requests."""

    def __init__(self) -> None:
        """Initialize the flow state."""
        self._discovery: AccountDiscovery | None = None

    async def _async_discover(self) -> AccountDiscovery:
        """Read the account from the speaker again, falling back to what is stored."""
        data = self.config_entry.data
        try:
            found = await self.hass.async_add_executor_job(
                discover_account_at, data[CONF_HOST]
            )
        except SPEAKER_ERRORS:
            _LOGGER.debug("Cannot reach the Sonos speaker", exc_info=True)
            found = AccountDiscovery()
        return AccountDiscovery(
            sn=data.get(CONF_DISCOVERED_SN) if found.sn is None else found.sn,
            account_id=found.account_id or data.get(CONF_DISCOVERED_ACCOUNT_ID),
        )

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the options, showing what the speaker says right now."""
        if self._discovery is None:
            self._discovery = await self._async_discover()
        discovery = self._discovery
        entry = self.config_entry
        if user_input is not None:
            discovered = {
                CONF_DISCOVERED_SN: discovery.sn,
                CONF_DISCOVERED_ACCOUNT_ID: discovery.account_id,
            }
            if any(entry.data.get(key) != value for key, value in discovered.items()):
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, **discovered}
                )
            return self.async_create_entry(data=_account_options(user_input))
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                ACCOUNT_SCHEMA,
                {
                    CONF_SN: entry.options.get(CONF_SN, DEFAULT_SN),
                    CONF_ACCOUNT_ID: entry.options.get(CONF_ACCOUNT_ID, ""),
                },
            ),
            description_placeholders=_account_placeholders(discovery),
        )

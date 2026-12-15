"""Config flow for Sonos Music: pick a speaker, pick a service, link it."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ENTITY_ID, CONF_HOST
from homeassistant.core import callback
from homeassistant.helpers import selector

from .client import (
    SERVICE_ERRORS,
    build_service,
    connect,
    discover_serial_number,
    list_service_names,
)
from .const import (
    CONF_HOUSEHOLD_ID,
    CONF_SERVICE_ID,
    CONF_SERVICE_NAME,
    CONF_SN,
    DEFAULT_SERVICE_NAME,
    DEFAULT_SN,
    DOMAIN,
    LINK_AUTH_TYPES,
    SONOS_DOMAIN,
)
from .player import PlayerNotFoundError, async_resolve_host
from .token_store import async_get_token_store

if TYPE_CHECKING:
    from soco import SoCo
    from soco.music_services import MusicService

_LOGGER = logging.getLogger(__name__)

CONF_SERVICE = "service"

USER_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_ENTITY_ID): selector.EntitySelector(
            selector.EntitySelectorConfig(
                domain="media_player", integration=SONOS_DOMAIN
            )
        ),
        vol.Optional(CONF_HOST): selector.TextSelector(),
    }
)

SN_SELECTOR = selector.NumberSelector(
    selector.NumberSelectorConfig(min=0, step=1, mode=selector.NumberSelectorMode.BOX)
)


class SonosMusicConfigFlow(ConfigFlow, domain=DOMAIN):
    """Link one music service of one Sonos household."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow state shared between steps."""
        self._host: str = ""
        self._device: SoCo | None = None
        self._service_names: list[str] = []
        self._service: MusicService | None = None
        self._reg_url: str = ""

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: ConfigEntry,  # noqa: ARG004
    ) -> SonosMusicOptionsFlow:
        """Return the options flow."""
        return SonosMusicOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the speaker that represents the Sonos household."""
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
                    self._device = await self.hass.async_add_executor_job(connect, host)
                    self._service_names = await self.hass.async_add_executor_job(
                        list_service_names, self._device
                    )
                except SERVICE_ERRORS:
                    _LOGGER.exception("Cannot read music services from %s", host)
                    errors["base"] = "cannot_connect"
                else:
                    if self._service_names:
                        self._host = host
                        return await self.async_step_service()
                    errors["base"] = "no_services"
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_service(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the music service and start linking it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_begin_link(user_input[CONF_SERVICE])
            if not errors:
                return await self.async_step_link()
        default = (
            DEFAULT_SERVICE_NAME
            if DEFAULT_SERVICE_NAME in self._service_names
            else self._service_names[0]
        )
        return self.async_show_form(
            step_id="service",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SERVICE, default=default): (
                        selector.SelectSelector(
                            selector.SelectSelectorConfig(
                                options=self._service_names,
                                mode=selector.SelectSelectorMode.DROPDOWN,
                            )
                        )
                    )
                }
            ),
            errors=errors,
        )

    async def _async_begin_link(self, service_name: str) -> dict[str, str]:
        """Build the service and ask it for a link URL. Return form errors."""
        token_store = await async_get_token_store(self.hass)
        try:
            service = await self.hass.async_add_executor_job(
                build_service, self._device, service_name, token_store
            )
        except SERVICE_ERRORS:
            _LOGGER.exception("Cannot set up music service %s", service_name)
            return {"base": "cannot_connect"}
        if service.auth_type not in LINK_AUTH_TYPES:
            return {"base": "unsupported_auth"}

        assert self._device is not None  # noqa: S101
        await self.async_set_unique_id(
            f"{self._device.household_id}_{service.service_id}"
        )
        self._abort_if_unique_id_configured()

        try:
            self._reg_url = await self.hass.async_add_executor_job(
                service.begin_authentication
            )
        except SERVICE_ERRORS:
            _LOGGER.exception("%s refused to start linking", service_name)
            return {"base": "link_failed"}
        self._service = service
        return {}

    async def async_step_link(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the link URL and code, then finish linking on submit."""
        service = self._service
        device = self._device
        assert service is not None  # noqa: S101
        assert device is not None  # noqa: S101
        errors: dict[str, str] = {}
        if user_input is not None:
            # Pass the code and device id explicitly: soco clears its cached
            # copies after a completed attempt, and the user may retry.
            link_code, link_device_id = service.link_code, service.link_device_id
            try:
                await self.hass.async_add_executor_job(
                    service.complete_authentication, link_code, link_device_id
                )
            except SERVICE_ERRORS:
                _LOGGER.exception("Linking %s did not complete", service.service_name)
                errors["base"] = "link_not_completed"
            else:
                token_store = await async_get_token_store(self.hass)
                await token_store.async_flush()
                sn = await self.hass.async_add_executor_job(
                    discover_serial_number, device, service
                )
                return self.async_create_entry(
                    title=service.service_name,
                    data={
                        CONF_HOST: self._host,
                        CONF_HOUSEHOLD_ID: device.household_id,
                        CONF_SERVICE_NAME: service.service_name,
                        CONF_SERVICE_ID: str(service.service_id),
                    },
                    options={CONF_SN: DEFAULT_SN if sn is None else sn},
                )
        return self.async_show_form(
            step_id="link",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                "service": service.service_name,
                "url": self._reg_url,
                "code": service.link_code or "",
            },
        )


class SonosMusicOptionsFlow(OptionsFlow):
    """Options: the account serial number used in playback metadata."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the options."""
        if user_input is not None:
            return self.async_create_entry(data={CONF_SN: int(user_input[CONF_SN])})
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SN,
                        default=self.config_entry.options.get(CONF_SN, DEFAULT_SN),
                    ): SN_SELECTOR
                }
            ),
        )

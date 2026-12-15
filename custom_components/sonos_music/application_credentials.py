"""Application credentials platform: SoundCloud OAuth 2.1 with PKCE."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers.config_entry_oauth2_flow import (
    LocalOAuth2ImplementationWithPkce,
)

from .const import OAUTH2_AUTHORIZE, OAUTH2_TOKEN

if TYPE_CHECKING:
    from homeassistant.components.application_credentials import ClientCredential
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.config_entry_oauth2_flow import (
        AbstractOAuth2Implementation,
    )


class SoundCloudOAuth2Implementation(LocalOAuth2ImplementationWithPkce):
    """
    SoundCloud's authorization code flow.

    SoundCloud requires PKCE (S256) and, on top of it, the client secret in
    the token request. The base class sends both.
    """

    def __init__(
        self, hass: HomeAssistant, auth_domain: str, credential: ClientCredential
    ) -> None:
        """Build the implementation from a stored application credential."""
        super().__init__(
            hass,
            auth_domain,
            credential.client_id,
            authorize_url=OAUTH2_AUTHORIZE,
            token_url=OAUTH2_TOKEN,
            client_secret=credential.client_secret,
        )
        self._name = credential.name

    @property
    def name(self) -> str:
        """Return the name the user gave the credential."""
        return self._name or self.client_id


async def async_get_auth_implementation(
    hass: HomeAssistant, auth_domain: str, credential: ClientCredential
) -> AbstractOAuth2Implementation:
    """Return the OAuth2 implementation for a stored credential."""
    return SoundCloudOAuth2Implementation(hass, auth_domain, credential)


async def async_get_description_placeholders(
    hass: HomeAssistant,  # noqa: ARG001
) -> dict[str, str]:
    """Return the links shown in the credentials dialog."""
    return {
        "apps_url": "https://soundcloud.com/you/apps",
        "redirect_url": "https://my.home-assistant.io/redirect/oauth",
        "docs_url": "https://github.com/bharat/homeassistant-sonos-music#setup",
    }

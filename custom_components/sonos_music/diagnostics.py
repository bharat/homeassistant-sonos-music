"""Diagnostics for Sonos Music. Tokens and client credentials are redacted."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntryState

from .const import PLAY_MODES, SEARCH_CATEGORIES

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import SonosMusicConfigEntry

TO_REDACT = {
    "token",
    "access_token",
    "refresh_token",
    "client_id",
    "client_secret",
    "code_verifier",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,  # noqa: ARG001
    entry: SonosMusicConfigEntry,
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    playback: dict[str, Any] | None = None
    if entry.state is ConfigEntryState.LOADED:
        data = entry.runtime_data
        playback = {
            "sn": data.sn,
            "sn_source": data.sn_source,
            "account_id": data.account_id,
            "account_id_source": data.account_id_source,
            "categories": list(SEARCH_CATEGORIES),
            "play_modes": list(PLAY_MODES),
        }
    token = entry.data.get("token")
    return async_redact_data(
        {
            "entry": {
                "version": entry.version,
                "data": dict(entry.data),
                "options": dict(entry.options),
            },
            "token_expires_at": token.get("expires_at")
            if isinstance(token, dict)
            else None,
            "playback": playback,
        },
        TO_REDACT,
    )

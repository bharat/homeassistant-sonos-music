"""Diagnostics for Sonos Music. Tokens and the household id are redacted."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntryState

from .const import CONF_HOUSEHOLD_ID, CONF_SERVICE_ID
from .token_store import async_get_token_store

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import SonosMusicConfigEntry

TO_REDACT = {CONF_HOUSEHOLD_ID, "token", "key"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SonosMusicConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    token_store = await async_get_token_store(hass)
    service_id = entry.data[CONF_SERVICE_ID]
    household_id = entry.data[CONF_HOUSEHOLD_ID]
    token: dict[str, str] | None = None
    if token_store.has_token(service_id, household_id):
        pair = token_store.load_token_pair(service_id, household_id)
        token = {"token": pair[0], "key": pair[1]}

    service: dict[str, Any] | None = None
    if entry.state is ConfigEntryState.LOADED:
        client = entry.runtime_data
        service = {
            "service_name": client.service.service_name,
            "service_id": client.service.service_id,
            "service_type": client.service.service_type,
            "auth_type": client.service.auth_type,
            "sn": client.sn,
            "linked": client.linked,
            "search_categories": client.cached_search_categories,
        }

    return async_redact_data(
        {
            "entry": {"data": dict(entry.data), "options": dict(entry.options)},
            "service": service,
            "stored_login": token,
        },
        TO_REDACT,
    )

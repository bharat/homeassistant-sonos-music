"""Find the soco speaker behind a Home Assistant media_player entity."""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlparse

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from soco import SoCo

from .const import SONOS_DOMAIN

if TYPE_CHECKING:
    from homeassistant.helpers.entity_registry import RegistryEntry


class PlayerNotFoundError(HomeAssistantError):
    """The entity is not a Sonos media player this integration can reach."""


@callback
def _async_sonos_entity(hass: HomeAssistant, entity_id: str) -> RegistryEntry:
    """Return the registry entry of a Sonos media player entity."""
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None or entry.platform != SONOS_DOMAIN:
        msg = f"{entity_id} is not a Sonos media player"
        raise PlayerNotFoundError(msg)
    return entry


@callback
def async_resolve_host(hass: HomeAssistant, entity_id: str) -> str:
    """
    Return the IP address of a Sonos media player entity.

    The Sonos integration sets the device's configuration URL to
    ``http://<ip>:1400/support/review``.
    """
    entry = _async_sonos_entity(hass, entity_id)
    device = dr.async_get(hass).async_get(entry.device_id) if entry.device_id else None
    host = (
        urlparse(device.configuration_url).hostname
        if device is not None and device.configuration_url
        else None
    )
    if not host:
        msg = f"Cannot find the IP address of {entity_id}"
        raise PlayerNotFoundError(msg)
    return host


@callback
def async_resolve_soco(hass: HomeAssistant, entity_id: str) -> SoCo:
    """
    Return the soco speaker for a Sonos media player entity.

    Prefers the speaker object the Sonos integration already holds (its
    entity unique id to speaker mapping). That mapping is internal to the
    Sonos integration, so every access is defensive and falls back to the IP
    address from the device registry.
    """
    entry = _async_sonos_entity(hass, entity_id)
    for sonos_entry in hass.config_entries.async_entries(SONOS_DOMAIN):
        data = getattr(sonos_entry, "runtime_data", None)
        mappings = getattr(data, "unique_id_speaker_mappings", None)
        if not isinstance(mappings, dict):
            continue
        soco = getattr(mappings.get(entry.unique_id), "soco", None)
        if soco is not None:
            return soco
    try:
        return SoCo(async_resolve_host(hass, entity_id))
    except ValueError as err:
        msg = f"Cannot reach the speaker of {entity_id}: {err}"
        raise PlayerNotFoundError(msg) from err

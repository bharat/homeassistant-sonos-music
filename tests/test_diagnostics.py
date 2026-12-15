"""Tests for Sonos Music diagnostics."""

from __future__ import annotations

import json

from custom_components.sonos_music.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import HOUSEHOLD_ID, KEY, TOKEN


async def test_diagnostics_redact_token(hass, loaded_entry):
    """The token, its key and the household id never appear in diagnostics."""
    diagnostics = await async_get_config_entry_diagnostics(hass, loaded_entry)

    assert diagnostics["stored_login"] == {
        "token": "**REDACTED**",
        "key": "**REDACTED**",
    }
    assert diagnostics["service"]["linked"] is True
    assert diagnostics["service"]["service_name"] == "SoundCloud"
    assert diagnostics["entry"]["options"] == {"sn": 25}
    dumped = json.dumps(diagnostics)
    assert TOKEN not in dumped
    assert KEY not in dumped
    assert HOUSEHOLD_ID not in dumped


async def test_diagnostics_without_token(hass, config_entry):
    """An unlinked, unloaded entry still produces diagnostics."""
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diagnostics["stored_login"] is None
    assert diagnostics["service"] is None

"""Tests for Sonos Music diagnostics."""

from __future__ import annotations

import json

from custom_components.sonos_music.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import (
    ACCESS_TOKEN,
    ACCOUNT_ID,
    CLIENT_ID,
    CLIENT_SECRET,
    REFRESH_TOKEN,
    SN,
    USERNAME,
)


async def test_diagnostics_redact_tokens(hass, loaded_entry):
    """Tokens and the app's credentials never appear in diagnostics."""
    diagnostics = await async_get_config_entry_diagnostics(hass, loaded_entry)

    assert diagnostics["entry"]["data"]["token"] == "**REDACTED**"
    assert diagnostics["entry"]["data"]["username"] == USERNAME
    assert diagnostics["entry"]["options"] == {"sn": SN, "account_id": ACCOUNT_ID}
    assert diagnostics["entry"]["version"] == 2
    assert diagnostics["token_expires_at"] > 0
    assert diagnostics["playback"] == {
        "sn": SN,
        "sn_source": "discovered",
        "account_id": ACCOUNT_ID,
        "account_id_source": "discovered",
        "categories": ["tracks", "playlists", "users"],
        "play_modes": ["play_now", "play_next", "add_to_queue"],
    }
    dumped = json.dumps(diagnostics)
    for secret in (ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET, CLIENT_ID):
        assert secret not in dumped


async def test_diagnostics_redact_credentials_wherever_they_show_up(hass, config_entry):
    """A client secret that ends up in entry data is redacted too."""
    hass.config_entries.async_update_entry(
        config_entry,
        data={
            **config_entry.data,
            "client_secret": CLIENT_SECRET,
            "nested": {"refresh_token": REFRESH_TOKEN, "access_token": ACCESS_TOKEN},
        },
    )
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    # Not loaded: no playback section, but the entry is still described.
    assert diagnostics["playback"] is None
    dumped = json.dumps(diagnostics)
    for secret in (ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET):
        assert secret not in dumped

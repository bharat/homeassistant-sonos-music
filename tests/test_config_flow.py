"""Tests for the Sonos Music config and options flows."""

from __future__ import annotations

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ENTITY_ID, CONF_HOST
from homeassistant.data_entry_flow import FlowResultType
from soco.exceptions import MusicServiceException

from custom_components.sonos_music.const import (
    CONF_HOUSEHOLD_ID,
    CONF_SERVICE_ID,
    CONF_SERVICE_NAME,
    CONF_SN,
    DOMAIN,
    STORAGE_KEY,
)
from custom_components.sonos_music.token_store import async_get_token_store

from .conftest import (
    HOST,
    HOUSEHOLD_ID,
    KEY,
    LINK_CODE,
    PLAYER_ENTITY_ID,
    REG_URL,
    SERVICE_ID,
    TOKEN,
)


async def _start(hass, user_input):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(result["flow_id"], user_input)


async def _to_link_step(hass, service="SoundCloud"):
    result = await _start(hass, {CONF_HOST: HOST})
    assert result["step_id"] == "service"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"service": service}
    )


async def test_full_flow_by_host(hass, hass_storage, smapi, soco_seams):
    """Host, service, link: the token lands in HA storage, not in the entry."""
    result = await _start(hass, {CONF_HOST: HOST})
    soco_seams.assert_called_with(HOST)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "service"
    # SoundCloud is preselected.
    schema = result["data_schema"].schema
    assert next(iter(schema)).default() == "SoundCloud"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"service": "SoundCloud"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "link"
    assert result["description_placeholders"] == {
        "service": "SoundCloud",
        "url": REG_URL,
        "code": LINK_CODE,
    }
    assert smapi.methods() == ["getAppLink"]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "SoundCloud"
    assert result["data"] == {
        CONF_HOST: HOST,
        CONF_HOUSEHOLD_ID: HOUSEHOLD_ID,
        CONF_SERVICE_NAME: "SoundCloud",
        CONF_SERVICE_ID: SERVICE_ID,
    }
    # No account list and no favorites in the fixtures: the house default.
    assert result["options"] == {CONF_SN: 25}
    assert result["result"].unique_id == f"{HOUSEHOLD_ID}_{SERVICE_ID}"

    method, args = smapi.calls[-1]
    assert method == "getDeviceAuthToken"
    assert args["linkCode"] == LINK_CODE
    assert args["householdId"] == HOUSEHOLD_ID

    # The token is in Home Assistant storage and nowhere in the entry.
    assert hass_storage[STORAGE_KEY]["data"] == {
        "default": {f"{SERVICE_ID}#{HOUSEHOLD_ID}": [TOKEN, KEY]}
    }
    assert TOKEN not in str(result["data"])
    # Every soco call ran in the executor.
    assert smapi.on_event_loop
    assert not any(smapi.on_event_loop)


async def test_flow_by_sonos_entity(hass, sonos_player, soco_seams):
    """A speaker known to the Sonos integration supplies the address."""
    result = await _start(hass, {CONF_ENTITY_ID: PLAYER_ENTITY_ID})
    assert result["step_id"] == "service"
    soco_seams.assert_called_with(HOST)


async def test_flow_device_link_service(hass, smapi):
    """A DeviceLink service links with its own link device id."""
    result = await _to_link_step(hass, "Linky")
    assert result["step_id"] == "link"
    assert smapi.methods() == ["getDeviceLinkCode"]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert smapi.calls[-1] == (
        "getDeviceAuthToken",
        {
            "householdId": HOUSEHOLD_ID,
            "linkCode": LINK_CODE,
            "linkDeviceId": "LINKDEV",
        },
    )


async def test_sn_discovered_from_favorites(hass, device):
    """A favorite of the same service sets the serial number option."""
    favorite = type("Favorite", (), {})()
    favorite.resources = [type("Res", (), {"uri": "x:t.mp3?sid=160&flags=1&sn=7"})()]
    device.music_library.get_sonos_favorites.return_value = [favorite]

    result = await _to_link_step(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["options"] == {CONF_SN: 7}


async def test_no_speaker_given(hass):
    """Neither an entity nor a host is an error on the first step."""
    result = await _start(hass, {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "no_speaker"}


async def test_entity_that_is_not_sonos(hass):
    """An entity the Sonos integration does not own is rejected."""
    result = await _start(hass, {CONF_ENTITY_ID: "media_player.other"})
    assert result["errors"] == {"base": "no_speaker"}


async def test_cannot_connect(hass, device):
    """A speaker that does not answer is reported, and the user can retry."""
    device.musicServices.ListAvailableServices.side_effect = OSError("timed out")
    result = await _start(hass, {CONF_HOST: HOST})
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "cannot_connect"}

    device.musicServices.ListAvailableServices.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST}
    )
    assert result["step_id"] == "service"


async def test_unsupported_auth_type(hass, smapi):
    """A service without account linking cannot be set up."""
    result = await _to_link_step(hass, "Anon Radio")
    assert result["step_id"] == "service"
    assert result["errors"] == {"base": "unsupported_auth"}
    assert smapi.calls == []


async def test_link_refused_by_service(hass, smapi):
    """The service refusing to hand out a link code is a clear error."""
    smapi.errors["getAppLink"] = MusicServiceException("Client.NOT_AUTHORIZED")
    result = await _to_link_step(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "service"
    assert result["errors"] == {"base": "link_failed"}


async def test_link_not_completed_then_retry(hass, hass_storage, smapi):
    """Submitting before approving fails; the same code works on retry."""
    smapi.errors["getDeviceAuthToken"] = MusicServiceException("NOT_LINKED_RETRY")
    result = await _to_link_step(hass)

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "link"
    assert result["errors"] == {"base": "link_not_completed"}
    # The URL and the code are still shown.
    assert result["description_placeholders"]["url"] == REG_URL
    assert result["description_placeholders"]["code"] == LINK_CODE
    assert STORAGE_KEY not in hass_storage
    store = await async_get_token_store(hass)
    assert not store.has_token(SERVICE_ID, HOUSEHOLD_ID)

    del smapi.errors["getDeviceAuthToken"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert smapi.calls[-1][1]["linkCode"] == LINK_CODE
    assert store.load_token_pair(SERVICE_ID, HOUSEHOLD_ID) == [TOKEN, KEY]


async def test_already_configured(hass, config_entry, smapi):
    """The same service in the same household cannot be linked twice."""
    result = await _to_link_step(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert smapi.calls == []


async def test_options_flow_sets_sn(hass, loaded_entry):
    """The options flow edits the serial number and reloads the entry."""
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SN: 3}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    assert loaded_entry.options == {CONF_SN: 3}
    assert loaded_entry.runtime_data.sn == 3

"""Tests for the Sonos Music config, reauth and options flows."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ENTITY_ID, CONF_HOST
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_entry_oauth2_flow

from custom_components.sonos_music.const import (
    CONF_ACCOUNT_ID,
    CONF_DISCOVERED_ACCOUNT_ID,
    CONF_DISCOVERED_SN,
    CONF_PERMALINK_URL,
    CONF_SN,
    CONF_USER_ID,
    CONF_USERNAME,
    DOMAIN,
    OAUTH2_AUTHORIZE,
    OAUTH2_TOKEN,
)

from .conftest import (
    ACCESS_TOKEN,
    ACCOUNT_ID,
    CLIENT_ID,
    CLIENT_SECRET,
    CREDENTIAL_ID,
    HOST,
    ME,
    PERMALINK_URL,
    PLAYER_ENTITY_ID,
    REFRESH_TOKEN,
    SN,
    SPOTIFY_FAVORITE,
    USER_ID,
    USERNAME,
    favorite_xml,
    set_favorites,
)

REDIRECT_URI = "https://example.com/auth/external/callback"
ME_URL = "https://api.soundcloud.com/me"
TOKEN_RESPONSE = {
    "access_token": ACCESS_TOKEN,
    "refresh_token": REFRESH_TOKEN,
    "expires_in": 3599,
    "scope": "",
    "token_type": "bearer",
}

pytestmark = pytest.mark.usefixtures("current_request_with_host")


async def _sign_in(hass, hass_client_no_auth, aioclient_mock, result, me=ME):
    """Walk an external OAuth step: redirect back with a code, get a token."""
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    state = config_entry_oauth2_flow._encode_jwt(
        hass, {"flow_id": result["flow_id"], "redirect_uri": REDIRECT_URI}
    )
    client = await hass_client_no_auth()
    response = await client.get(f"/auth/external/callback?code=CODE&state={state}")
    assert response.status == 200

    aioclient_mock.clear_requests()
    aioclient_mock.post(OAUTH2_TOKEN, json=TOKEN_RESPONSE)
    aioclient_mock.get(ME_URL, json=me)
    return await hass.config_entries.flow.async_configure(result["flow_id"])


async def _to_speaker_step(hass, hass_client_no_auth, aioclient_mock):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await _sign_in(hass, hass_client_no_auth, aioclient_mock, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "speaker"
    return result


async def test_full_flow(hass, hass_client_no_auth, aioclient_mock, soco_seams, device):
    """OAuth with PKCE, then the speaker, then the discovered account."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    url = urlparse(result["url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == OAUTH2_AUTHORIZE
    query = parse_qs(url.query)
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [REDIRECT_URI]
    assert query["code_challenge_method"] == ["S256"]
    challenge = query["code_challenge"][0]
    assert "state" in query
    assert "client_secret" not in query

    result = await _sign_in(hass, hass_client_no_auth, aioclient_mock, result)

    # The token request carried the code, the PKCE verifier and the secret.
    method, token_url, token_data, _ = aioclient_mock.mock_calls[0]
    assert (method, str(token_url)) == ("POST", OAUTH2_TOKEN)
    assert token_data["grant_type"] == "authorization_code"
    assert token_data["code"] == "CODE"
    assert token_data["client_id"] == CLIENT_ID
    assert token_data["client_secret"] == CLIENT_SECRET
    assert token_data["redirect_uri"] == REDIRECT_URI
    verifier = token_data["code_verifier"]
    assert (
        config_entry_oauth2_flow.LocalOAuth2ImplementationWithPkce.compute_code_challenge(
            verifier
        )
        == challenge
    )
    # The profile was read with SoundCloud's "OAuth" scheme.
    method, me_url, _, headers = aioclient_mock.mock_calls[1]
    assert (method, str(me_url)) == ("GET", ME_URL)
    assert headers["Authorization"] == f"OAuth {ACCESS_TOKEN}"

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "speaker"
    assert result["description_placeholders"]["username"] == USERNAME

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST}
    )
    soco_seams.assert_called_with(HOST)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "account"
    # What the SoundCloud favorite revealed is shown and prefilled.
    assert result["description_placeholders"] == {
        "discovered_sn": str(SN),
        "discovered_account_id": ACCOUNT_ID,
    }
    suggested = {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
    }
    assert suggested == {CONF_SN: SN, CONF_ACCOUNT_ID: ACCOUNT_ID}
    # The speaker was read in the executor.
    assert device.on_event_loop
    assert not any(device.on_event_loop)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SN: SN, CONF_ACCOUNT_ID: ACCOUNT_ID}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == USERNAME
    assert result["result"].unique_id == USER_ID
    assert result["result"].version == 2
    data = dict(result["data"])
    stored_token = data.pop("token")
    assert stored_token["access_token"] == ACCESS_TOKEN
    assert stored_token["refresh_token"] == REFRESH_TOKEN
    assert data == {
        "auth_implementation": CREDENTIAL_ID,
        CONF_USER_ID: USER_ID,
        CONF_USERNAME: USERNAME,
        CONF_PERMALINK_URL: PERMALINK_URL,
        CONF_HOST: HOST,
        CONF_DISCOVERED_SN: SN,
        CONF_DISCOVERED_ACCOUNT_ID: ACCOUNT_ID,
    }
    assert result["options"] == {CONF_SN: SN, CONF_ACCOUNT_ID: ACCOUNT_ID}


async def test_speaker_from_sonos_entity(
    hass, hass_client_no_auth, aioclient_mock, sonos_player, soco_seams
):
    """A speaker known to the Sonos integration supplies the address."""
    result = await _to_speaker_step(hass, hass_client_no_auth, aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ENTITY_ID: PLAYER_ENTITY_ID}
    )
    assert result["step_id"] == "account"
    soco_seams.assert_called_with(HOST)


async def test_no_soundcloud_favorite_falls_back(
    hass, hass_client_no_auth, aioclient_mock, device
):
    """Without a SoundCloud favorite: sn 25, no account id, both editable."""
    set_favorites(device, SPOTIFY_FAVORITE)
    result = await _to_speaker_step(hass, hass_client_no_auth, aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST}
    )
    assert result["step_id"] == "account"
    assert result["description_placeholders"] == {
        "discovered_sn": "not found",
        "discovered_account_id": "not found",
    }
    suggested = {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
    }
    assert suggested == {CONF_SN: 25, CONF_ACCOUNT_ID: ""}

    # The user knows the account id and types it in.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SN: 25, CONF_ACCOUNT_ID: " 1a2b3c4d "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == {CONF_SN: 25, CONF_ACCOUNT_ID: "1a2b3c4d"}
    assert result["data"][CONF_DISCOVERED_SN] is None
    assert result["data"][CONF_DISCOVERED_ACCOUNT_ID] is None


async def test_conflicting_favorites_take_the_newest_link(
    hass, hass_client_no_auth, aioclient_mock, device
):
    """A favorite from a replaced link does not win over the current one."""
    stale, current = (
        favorite_xml(
            number,
            f"Favorite {number}",
            "x-sonosapi-hls-static:track-%3esoundcloud%3atracks%3a555"
            f"?sid=160&flags=8232&sn={sn}",
            f"SA_RINCON40967_X_#Svc40967-{account_id}-Token",
        )
        for number, sn, account_id in ((2, 4, "0a0b0c0d"), (3, 12, "9f8e7d6c"))
    )
    set_favorites(device, SPOTIFY_FAVORITE, stale, current)
    result = await _to_speaker_step(hass, hass_client_no_auth, aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST}
    )
    assert result["description_placeholders"] == {
        "discovered_sn": "12",
        "discovered_account_id": "9f8e7d6c",
    }
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SN: 12, CONF_ACCOUNT_ID: "9f8e7d6c"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DISCOVERED_SN] == 12
    assert result["data"][CONF_DISCOVERED_ACCOUNT_ID] == "9f8e7d6c"
    await hass.async_block_till_done()
    data = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    assert (data.sn, data.sn_source) == (12, "discovered")
    assert (data.account_id, data.account_id_source) == ("9f8e7d6c", "discovered")


async def test_favorites_unreadable_falls_back(
    hass, hass_client_no_auth, aioclient_mock, device
):
    """A speaker that answers but cannot list favorites still completes setup."""
    device.contentDirectory.Browse.side_effect = OSError("no favorites")
    result = await _to_speaker_step(hass, hass_client_no_auth, aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST}
    )
    assert result["step_id"] == "account"
    assert result["description_placeholders"]["discovered_sn"] == "not found"


async def test_no_speaker_given(hass, hass_client_no_auth, aioclient_mock):
    """Neither an entity nor a host is an error on the speaker step."""
    result = await _to_speaker_step(hass, hass_client_no_auth, aioclient_mock)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "no_speaker"}


async def test_entity_that_is_not_sonos(hass, hass_client_no_auth, aioclient_mock):
    """An entity the Sonos integration does not own is rejected."""
    result = await _to_speaker_step(hass, hass_client_no_auth, aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ENTITY_ID: "media_player.other"}
    )
    assert result["errors"] == {"base": "no_speaker"}


async def test_speaker_unreachable_then_retry(
    hass, hass_client_no_auth, aioclient_mock, soco_seams, device
):
    """A speaker that does not answer is reported, and the user can retry."""
    soco_seams.side_effect = OSError("timed out")
    result = await _to_speaker_step(hass, hass_client_no_auth, aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST}
    )
    assert result["step_id"] == "speaker"
    assert result["errors"] == {"base": "cannot_connect"}

    soco_seams.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST}
    )
    assert result["step_id"] == "account"


async def test_already_configured(
    hass, hass_client_no_auth, aioclient_mock, config_entry
):
    """The same SoundCloud account cannot be set up twice."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await _sign_in(hass, hass_client_no_auth, aioclient_mock, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_profile_rejected(hass, hass_client_no_auth, aioclient_mock):
    """A token SoundCloud does not accept for the API aborts the flow."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    state = config_entry_oauth2_flow._encode_jwt(
        hass, {"flow_id": result["flow_id"], "redirect_uri": REDIRECT_URI}
    )
    client = await hass_client_no_auth()
    await client.get(f"/auth/external/callback?code=CODE&state={state}")
    aioclient_mock.post(OAUTH2_TOKEN, json=TOKEN_RESPONSE)
    aioclient_mock.get(ME_URL, status=401, json={"code": 401, "message": "nope"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "oauth_unauthorized"


async def test_token_exchange_refused(hass, hass_client_no_auth, aioclient_mock):
    """SoundCloud refusing the code (bad secret, for example) aborts the flow."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    state = config_entry_oauth2_flow._encode_jwt(
        hass, {"flow_id": result["flow_id"], "redirect_uri": REDIRECT_URI}
    )
    client = await hass_client_no_auth()
    await client.get(f"/auth/external/callback?code=CODE&state={state}")
    aioclient_mock.post(OAUTH2_TOKEN, status=401, json={"error": "invalid_client"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "oauth_unauthorized"


async def test_reauth(hass, hass_client_no_auth, aioclient_mock, loaded_entry):
    """Signing in again as the same user replaces the token."""
    result = await loaded_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    new_token = {**TOKEN_RESPONSE, "access_token": "NEW-ACCESS"}
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    state = config_entry_oauth2_flow._encode_jwt(
        hass, {"flow_id": result["flow_id"], "redirect_uri": REDIRECT_URI}
    )
    client = await hass_client_no_auth()
    await client.get(f"/auth/external/callback?code=CODE&state={state}")
    aioclient_mock.post(OAUTH2_TOKEN, json=new_token)
    aioclient_mock.get(ME_URL, json=ME)
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert loaded_entry.data["token"]["access_token"] == "NEW-ACCESS"
    # Everything else about the entry is kept.
    assert loaded_entry.data[CONF_HOST] == HOST
    assert loaded_entry.data[CONF_DISCOVERED_ACCOUNT_ID] == ACCOUNT_ID
    assert loaded_entry.options == {CONF_SN: SN, CONF_ACCOUNT_ID: ACCOUNT_ID}


async def test_reauth_as_another_user(
    hass, hass_client_no_auth, aioclient_mock, loaded_entry
):
    """Signing in again as someone else is refused and changes nothing."""
    result = await loaded_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    other = {**ME, "urn": "soundcloud:users:1"}
    result = await _sign_in(hass, hass_client_no_auth, aioclient_mock, result, other)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert loaded_entry.data["token"]["access_token"] == ACCESS_TOKEN


async def test_options_flow_overrides(hass, loaded_entry, device):
    """Options show what the speaker says now and store what the user enters."""
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    assert result["description_placeholders"] == {
        "discovered_sn": str(SN),
        "discovered_account_id": ACCOUNT_ID,
    }
    assert not any(device.on_event_loop)

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SN: 3, CONF_ACCOUNT_ID: "feedbeef"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    assert loaded_entry.options == {CONF_SN: 3, CONF_ACCOUNT_ID: "feedbeef"}
    data = loaded_entry.runtime_data
    assert (data.sn, data.sn_source) == (3, "manual")
    assert (data.account_id, data.account_id_source) == ("feedbeef", "manual")


async def test_options_flow_rediscovers(hass, config_entry, device):
    """A favorite added after setup is picked up when options are opened."""
    hass.config_entries.async_update_entry(
        config_entry,
        data={
            **config_entry.data,
            CONF_DISCOVERED_SN: None,
            CONF_DISCOVERED_ACCOUNT_ID: None,
        },
        options={CONF_SN: 25, CONF_ACCOUNT_ID: ""},
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.runtime_data.account_id is None
    assert config_entry.runtime_data.sn_source == "default"

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["description_placeholders"]["discovered_account_id"] == ACCOUNT_ID
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SN: SN, CONF_ACCOUNT_ID: ACCOUNT_ID}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY

    assert config_entry.data[CONF_DISCOVERED_SN] == SN
    assert config_entry.data[CONF_DISCOVERED_ACCOUNT_ID] == ACCOUNT_ID
    data = config_entry.runtime_data
    assert (data.sn, data.sn_source) == (SN, "discovered")
    assert (data.account_id, data.account_id_source) == (ACCOUNT_ID, "discovered")


async def test_options_flow_speaker_unreachable(hass, loaded_entry, soco_seams):
    """With the speaker down, options show what was found at setup."""
    soco_seams.side_effect = OSError("down")
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert result["description_placeholders"] == {
        "discovered_sn": str(SN),
        "discovered_account_id": ACCOUNT_ID,
    }

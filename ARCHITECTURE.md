# Architecture

Sonos Music v0 is a thin, authenticated WebSocket front for soco's music service (SMAPI) support, plus a config flow that links the account.

## Components

- **Config flow** (`config_flow.py`): speaker, then service, then link. The link step calls soco's `begin_authentication()`, shows the returned address and code, and calls `complete_authentication()` on submit. An options flow holds the account serial number (`sn`).
- **Token store** (`token_store.py`): `HassTokenStore`, a soco `TokenStoreBase` backed by `homeassistant.helpers.storage.Store` (`.storage/sonos_music.tokens`). One store is shared by all entries; tokens are keyed by `<service id>#<household id>`.
- **Client** (`client.py`): every blocking soco call. Builds the `MusicService`, normalizes search and browse results, builds playback URIs and DIDL metadata, and enqueues on a speaker.
- **Player lookup** (`player.py`): maps a `media_player` entity to a soco speaker.
- **WebSocket commands** (`websocket.py`): `sonos_music/info`, `search`, `browse`, `play`.
- **Diagnostics** (`diagnostics.py`): entry and service details with the token redacted.

## Data flow

```
card ──sonos_music/search──▶ websocket.py ──executor──▶ client.py ──soco──▶ music service (SMAPI, HTTPS)
card ◀──items (id, title, ..., uri, metadata)──┘

card ──sonos_music/play(uri, metadata, entity_id, mode)──▶ websocket.py
        player.py: entity ─▶ soco speaker ─▶ group coordinator
        executor: AddURIToQueue(uri, metadata) [+ play_from_queue]
```

The music service is reached over the internet with the stored token. The speaker is reached on the LAN. The speaker fetches the audio itself; Home Assistant never proxies it.

## Design decisions

**Blocking calls stay in one module.** soco is synchronous. `client.py` holds all of it and is only ever called through `hass.async_add_executor_job`. The token store is the one object used from both sides: it keeps tokens in memory behind a lock and schedules disk writes on the event loop, because soco saves a refreshed token from a worker thread in the middle of a call.

**The service list comes from the chosen speaker.** soco's `MusicService` finds a speaker by network discovery to load the list of services, and caches that list on the class. Discovery is unreliable inside a container and the user has already picked a speaker, so `service_class_for(device)` makes a small subclass that asks that speaker and keeps its own cache. This overrides two private soco names (`_get_music_services_data_xml`, `_music_services_data`), which is acceptable because soco is pinned exactly.

**Playback metadata follows soco, with two changes.** soco's music service items build a DIDL item whose id is `0fffffff` plus the quoted service id, a `soco://` URI for tracks and an `x-rincon-cpcontainer:` URI for everything else, and let the speaker look up the rest. This integration builds the same thing itself (a test compares the output with soco's) and changes two details: the account serial number in the URI (soco hardcodes `sn=0`), and the descriptor, which is always `SA_RINCON<service type>_X_#Svc<service type>-0-Token` for linked services (soco uses that form only for DeviceLink, not AppLink).

**The card carries the playback data.** Search and browse return `uri` and `metadata` per item and `play` accepts them back. The server stays stateless, and during the spike a different URI or metadata format can be tried over the WebSocket without a code change. `play` can also rebuild both from `item_id` and `item_type`.

**Speaker lookup prefers the Sonos integration's own object.** The Sonos integration keeps a map from entity unique id to speaker in its config entry's runtime data. That is internal, so `player.py` reads it defensively and falls back to the IP address in the device's configuration URL.

**Play acts on the group coordinator and never on volume.** Queue and transport calls only work on the coordinator of a group. `play_now` and `play_next` insert after the current track (clamped to the queue length, since the reported position is stale while a TV or radio source plays); `add_to_queue` appends.

**The soco pin matches Home Assistant.** Two integrations pinning different versions of one library make Home Assistant reinstall it back and forth. `manifest.json` pins the soco version of the Sonos integration in the minimum supported Home Assistant release (`hacs.json`). Bump both together.

## Not in v0

- A reauthentication flow. An unlinked or expired entry is removed and added again.
- Entities, services, or any UI beyond the config flow.
- Stations and other non-queue items (they are listed with `can_play: false`).
- Total result counts for paging (soco drops them).

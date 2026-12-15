# Architecture

Sonos Music is an authenticated WebSocket front with two back ends: SoundCloud's public API for finding music, and a Sonos speaker for playing it.

## Why two back ends

The first version reached SoundCloud the way a Sonos controller does (SMAPI, through soco's music service support). A test on a real system showed:

1. SoundCloud refuses SMAPI account linking for clients that are not Sonos's own: `getAppLink` answers with the SOAP fault `Client.NOT_AUTHORIZED`. So nothing can be searched or browsed that way.
2. A speaker does play a SoundCloud track through the account linked in the Sonos app when it is handed the right address, and shows title, artist, duration and artwork when it also gets the right metadata.

So search and library moved to SoundCloud's own API with the user's own sign-in, and playback is a matter of building that address and metadata.

## Components

- **Application credentials** (`application_credentials.py`): Home Assistant's platform for a user-supplied OAuth client. Returns a `LocalOAuth2ImplementationWithPkce` for SoundCloud's authorize and token URLs.
- **Config flow** (`config_flow.py`): Home Assistant's OAuth2 flow (`AbstractOAuth2FlowHandler`), then a speaker step, then an account step that shows what was discovered. Also the reauthentication flow and the options flow.
- **API client** (`api.py`): async SoundCloud client on Home Assistant's shared aiohttp session, with `OAuth2Session` for token refresh. Maps API objects to the item shape.
- **Metadata** (`metadata.py`): pure functions that build the playback URI and DIDL for a track.
- **Speaker client** (`client.py`): every blocking soco call: connecting, reading favorites, enqueueing.
- **Player lookup** (`player.py`): maps a `media_player` entity to a soco speaker.
- **WebSocket commands** (`websocket.py`): `sonos_music/info`, `search`, `browse`, `play`.
- **Diagnostics** (`diagnostics.py`): entry details with tokens redacted.

## Data flow

```
card --sonos_music/search, browse--> websocket.py --> api.py --HTTPS--> api.soundcloud.com
card <--items (id, title, artist, ...)--------------------/

card --sonos_music/play(item_id, entity_id, mode)--> websocket.py
        api.py: track or playlist tracks (title, artist, playable?)
        metadata.py: URI + DIDL per track
        player.py: entity -> soco speaker
        executor, client.py: group coordinator, AddURIToQueue per track [+ play_from_queue]
```

SoundCloud is reached over the internet with the user's token. The speaker is reached on the LAN. The speaker fetches the audio itself, through the SoundCloud account linked in the Sonos app; Home Assistant never proxies it and the user's API token never reaches the speaker.

## What the speaker is sent

For track `<ID>`, account serial number `<SN>` and account id `<ACCOUNT>`:

```
URI:  x-sonosapi-hls-static:track-%3esoundcloud%3atracks%3a<ID>?sid=160&flags=8232&sn=<SN>

DIDL: <DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/"
                 xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"
                 xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/"
                 xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">
        <item id="10032028track-%3esoundcloud%3atracks%3a<ID>"
              parentID="10032028track-%3esoundcloud%3atracks%3a<ID>" restricted="true">
          <dc:title>...</dc:title>
          <dc:creator>...</dc:creator>
          <upnp:class>object.item.audioItem.musicTrack</upnp:class>
          <desc id="cdudn" nameSpace="urn:schemas-rinconnetworks-com:metadata-1-0/">SA_RINCON40967_X_#Svc40967-<ACCOUNT>-Token</desc>
        </item>
      </DIDL-Lite>
```

(The real string has no line breaks. Tests assert it character for character.) `160` is SoundCloud's Sonos service id and `40967` its service type (`160 * 256 + 7`). `8232` and the `10032028` prefix are what the Sonos app writes for a SoundCloud track.

## Design decisions

**The account values are discovered, never hard-coded.** `sn` and the account id differ per household. `discover_account` reads the speaker's Sonos favorites with soco and takes `sn` from the URI and the account id from the descriptor inside the `resMD` metadata of any favorite whose URI has `sid=160`. The discovered values are kept in the entry's data; the values in use are options, prefilled from the discovery and editable. The options flow reads the speaker again each time it opens. `info` reports for each value whether it is discovered, manual or the default.

**No account id means no metadata, not a guess.** A speaker plays the bare URI but shows no title or artwork. Without an account id the integration sends empty metadata, which is the proven fallback, instead of a descriptor that might be wrong.

**Play fetches the track from SoundCloud.** `play` takes only an item id. The server asks the API for the title and artist (needed for the DIDL) and for whether the track is playable, instead of trusting values passed back from the frontend. One API request per track, one per 200 tracks of a playlist.

**A playlist is enqueued track by track.** No container URI for a SoundCloud playlist has been proven, so the playlist's tracks are read from the API (at most 200) and added one at a time, each at the position after the previous one. With `play_now` playback starts after the first track is queued. A track the speaker refuses is skipped unless it is the first.

**Play acts on the group coordinator and never on volume.** Queue and transport calls only work on the coordinator of a group. `play_now` and `play_next` insert after the current track (clamped to the queue length, since the reported position is stale while a TV or radio source plays); `add_to_queue` appends. `play_now` then calls soco's `play_from_queue`, which switches the speaker to its queue if it was on another source.

**Blocking calls stay in one module.** soco is synchronous. `client.py` holds all of it and is only ever called through `hass.async_add_executor_job`. Tests assert the thread.

**Paging links are checked before use.** `next_href` comes back from the frontend and from API responses, and the request that follows carries the access token. Only `https://api.soundcloud.com` links without a port or credentials are followed.

**Objects are identified by URN, with the numeric id as fallback.** SoundCloud's API specification names objects by `urn` (`soundcloud:tracks:123`) and uses URNs in paths. Item ids in the WebSocket API carry only the numeric part (`track:123`), which is also what the Sonos URI needs. Objects without a numeric id of the expected kind (stations) are left out.

**Tracks are not filtered, they are marked.** Requests ask for `access=playable,preview,blocked` so that a track the account cannot play in full is listed with `can_play: false` and a reason instead of missing without explanation.

**Options are read on every use.** There is no reload on options change. An update listener would also fire on every token refresh (the token is entry data) and reload the entry about once an hour.

**Speaker lookup prefers the Sonos integration's own object.** The Sonos integration keeps a map from entity unique id to speaker in its config entry's runtime data. That is internal, so `player.py` reads it defensively and falls back to the IP address in the device's configuration URL.

**The soco requirement follows Home Assistant.** Two integrations pinning different versions of one library make Home Assistant reinstall it back and forth. `manifest.json` requires at least the soco version of the Sonos integration in the minimum supported Home Assistant release (`hacs.json`).

**Config entry version 2, no migration.** Version 1 entries (SMAPI linking) hold nothing a version 2 entry needs, and no installation ever configured one. `async_migrate_entry` refuses them with a log message that says to remove and add the entry.

## Not included

- Entities, services, or any UI beyond the config flow.
- Stations, recommendations, charts, the feed.
- Writing to SoundCloud (likes, playlists).
- Total result counts (the API gives none).

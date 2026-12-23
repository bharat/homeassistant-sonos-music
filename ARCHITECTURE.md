# Architecture

Sonos Music is an authenticated WebSocket front with two back ends: SoundCloud's public API for finding music, and a Sonos speaker for playing it. A separate command searches Spotify through Home Assistant's own Spotify integration; see the design decisions below.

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
- **WebSocket commands** (`websocket.py`): `sonos_music/info`, `search`, `spotify_search`, `browse`, `play`.
- **Spotify search** (`spotify.py`): one search request through the client of Home Assistant's Spotify integration, mapped to that integration's media browser ids. Independent of everything else here.
- **Recently played** (`history.py`): the play history of an entry in a `Store`, and the listener that records SoundCloud tracks seen playing on Sonos media players.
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
        history.py: the track or playlist goes to the top of recently played (Store)

Sonos media player state (playing, media_content_id with sid=160) --> history.py
        api.py: the track, once --> top of recently played (Store)

card --sonos_music/browse(recent)--> websocket.py --> history.py (no SoundCloud call)

card --sonos_music/spotify_search--> websocket.py --> spotify.py
        the loaded Spotify config entry --> its client --HTTPS--> api.spotify.com/v1/search
card <--items (id spotify://<entry>/spotify:track:<id>, type spotify://track, ...)
card --media_player.play_media / browse_media--> Home Assistant's Sonos and Spotify integrations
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

**The account values are discovered, never hard-coded.** `sn` and the account id differ per household. `discover_account` reads the speaker's Sonos favorites with soco and takes `sn` from the URI and the account id from the descriptor inside the `resMD` metadata of a favorite whose URI has `sid=160`. The discovered values are kept in the entry's data; the values in use are options, prefilled from the discovery and editable. The options flow reads the speaker again each time it opens. `info` reports for each value whether it is discovered, manual or the default.

**The newest link wins, and a pair is never mixed.** A house test had favorites of two links on one speaker: an old, replaced one and the current one, and discovery took the old pair. Sonos gives a re-linked account a higher `sn`, so the highest `sn` among the SoundCloud favorites is taken, and the account id only from a favorite with that same `sn`. If none of those carries one, the account id is empty (see the next point) instead of coming from another link. The current track and the queue are deliberately not consulted: a speaker rewrites `sn` while playing (a stored 25 was seen playing as 26), so that value has to be mapped back to a favorite anyway and can only ever select a lower `sn` than the rule above does; and the tracks in the queue are largely the ones this integration put there, which would feed a wrong value back to itself.

**No account id means no metadata, not a guess.** A speaker plays the bare URI but shows no title or artwork. Without an account id the integration sends empty metadata, which is the proven fallback, instead of a descriptor that might be wrong.

**Play fetches the track from SoundCloud.** `play` takes only an item id. The server asks the API for the title and artist (needed for the DIDL) and for whether the track is playable, instead of trusting values passed back from the frontend. One API request per track, one per 200 tracks of a playlist.

**A playlist is enqueued track by track.** No container URI for a SoundCloud playlist has been proven, so the playlist's tracks are read from the API (at most 200) and added one at a time, each at the position after the previous one. With `play_now` playback starts after the first track is queued. A track the speaker refuses is skipped unless it is the first.

**Play acts on the group coordinator and never on volume.** Queue and transport calls only work on the coordinator of a group. `play_now` and `play_next` insert after the current track (clamped to the queue length, since the reported position is stale while a TV or radio source plays); `add_to_queue` appends. It does so by reading the queue length and asking for the explicit position after the last track (a playlist's tracks one behind the other), with `EnqueueAsNext` off: a house test showed that a speaker with shuffle on takes position 0 ("append") as "after the current track", while it honours an explicit position. Position 0 is sent only when the queue length cannot be read. `play_now` then calls soco's `play_from_queue`, which switches the speaker to its queue if it was on another source. Like "Play Now" in the Sonos app, it keeps the rest of the queue.

**The queue position is the speaker's answer, checked against the queue when shuffled.** `queue_position` is `FirstTrackNumberEnqueued` from the `AddURIToQueue` response in every mode; nothing is calculated. A house test with shuffle on got the answer 2 for an appended track that was at 37 of 47. So when the group's play mode is a shuffle mode, the queue is read before and after the first track is added and the position is where the two lists differ; the speaker's answer is kept when the queue agrees with it or cannot be read. The numbers sent back to the speaker are not touched by this: the insert position comes from the speaker's own track number (soco passes `Track` of `GetPositionInfo` through untranslated, shuffled or not), `EnqueueAsNext` is set so the track is the next one played in a shuffled queue, and `play_from_queue` seeks to the number the speaker answered with. That combination played the right track in the house test with shuffle on, and Home Assistant's Sonos integration does the same.

**Blocking calls stay in one module.** soco is synchronous. `client.py` holds all of it and is only ever called through `hass.async_add_executor_job`. Tests assert the thread.

**Paging links are checked before use.** `next_href` comes back from the frontend and from API responses, and the request that follows carries the access token. Only `https://api.soundcloud.com` links without a port or credentials are followed.

**Objects are identified by URN, with the numeric id as fallback.** SoundCloud's API specification names objects by `urn` (`soundcloud:tracks:123`) and uses URNs in paths. Item ids in the WebSocket API carry only the numeric part (`track:123`), which is also what the Sonos URI needs. Objects without a numeric id of the expected kind (stations) are left out.

**A user is a playlists folder plus uploads.** `/users/<urn>/tracks` lists what a user uploaded. A profile that shows only reposts and playlists has no uploads, and the public API has no reposts endpoint, so such a user came back empty. The first page of `user:<id>` therefore starts with a `container` item `user:<id>:playlists` (served by `/users/<urn>/playlists`), unless the user object says `playlist_count` is 0. That costs one extra request (`/users/<urn>`) on the first page only.

**Tracks are not filtered, they are marked.** Requests ask for `access=playable,preview,blocked` so that a track the account cannot play in full is listed with `can_play: false` and a reason instead of missing without explanation.

**Recently played is kept in the house.** The public API has no play history (it is only in SoundCloud's private API), and a track played through the Sonos link may not reach the account's history at all. So each entry keeps its own list in a `Store` named after the entry id: newest first, each id once, at most 50, written on every change and deleted with the entry. Items are stored in the shape `browse` returns, so the `recent` node is served from memory and an item plays like any other. `recent` is handled in `websocket.py` before the API client is asked, and is listed under `root` so a card needs no change to show it.

**A play command records what was asked for, once.** A track is recorded as the item its API answer maps to (the answer `play` fetches anyway). A playlist is recorded as the playlist, which takes one more request because `play` only reads its tracks; when that request fails the playlist still plays and is just not recorded. Every mode records, also `play_next` and `add_to_queue`: the command is the user's choice of the item, and the listener below moves a queued track to the top again when the speaker gets to it.

**Tracks seen on a speaker are recorded too, with three guards.** A listener on `media_player` states records a SoundCloud track (`sid=160` and a `soundcloud:tracks:<id>` reference in `media_content_id`) when a media player of the Sonos integration is playing it. All Sonos media players are watched, not one: an entry stores a speaker's address for discovery but no entity, the account link is the household's, and `play` accepts any of them. The guards: a track is acted on only when it differs from the last one seen on that entity (position updates and pause and resume change nothing); a track already at the top is skipped (the card just played it, or another member of the group reported it first); and the tracks this integration queued as part of a playlist are skipped, so the playlist stays one entry while the speaker works through it. That last set is in memory only (the newest 1000 track ids), so after a restart the rest of a playlist still in the queue is recorded track by track. A seen track is looked up at SoundCloud once to get the same item shape; without an answer, the title, artist and duration from the media player's state are stored and the artwork is left out (the state's picture is a signed, short-lived Home Assistant URL).

**Spotify search borrows the Spotify integration's client.** A card wanted to search Spotify the way it searches SoundCloud, and Home Assistant's Spotify integration has no search, in its media browser or its services. It does hold an authenticated client per config entry, so `spotify_search` uses that one instead of a second Spotify login: no application credentials, no token and no new requirement in this integration, and the access token never leaves the Spotify integration's client. The entry is the one named in the request or the only loaded one. The command is independent of the Sonos Music entries and takes no `entry_id`.

**Spotify results are named for the Spotify media browser.** An item's `id` and `type` are what the Spotify integration gives the same item when it is browsed (`spotify://<entry id>/spotify:track:<id>`, `spotify://track`), built the same way (yarl, which puts the entry id in lower case; the Spotify integration looks the entry up in either case). A card therefore plays a result with `media_player.play_media` and opens one with the media browser, through code it already has, and this integration does not play Spotify.

**The reliance on Spotify internals is one function.** `_async_spotify_get` reads `entry.runtime_data.coordinator.client` (the place the Spotify integration's own media browser takes the client from) and calls the client's `_get`, a private method of the `spotifyaio` library that refreshes the token and returns the response text. The library's public `search` was not enough: it has no offset, so no second page, and its result models drop a track's album and an artist's images, so no artwork. Nothing is imported from either package, so the integration loads without Spotify. If the client is not where it is expected the command fails with a message that says so. Whatever the client raises becomes `service_error` (its exception classes cannot be named without importing the library), and Spotify's error answers, which the client returns like any other text, are read from the JSON (401 is `auth_failed`).

**The Spotify paging token is an offset.** `next` is the offset of the following page as a string, not Spotify's `next` link, so nothing from the frontend is ever used as a URL. It is given out only while Spotify says there is more and the offset stays within the 1000 results Spotify serves.

**Options are read on every use.** There is no reload on options change. An update listener would also fire on every token refresh (the token is entry data) and reload the entry about once an hour.

**Speaker lookup prefers the Sonos integration's own object.** The Sonos integration keeps a map from entity unique id to speaker in its config entry's runtime data. That is internal, so `player.py` reads it defensively and falls back to the IP address in the device's configuration URL.

**The soco requirement follows Home Assistant.** Two integrations pinning different versions of one library make Home Assistant reinstall it back and forth. `manifest.json` requires at least the soco version of the Sonos integration in the minimum supported Home Assistant release (`hacs.json`).

**Config entry version 2, no migration.** Version 1 entries (SMAPI linking) hold nothing a version 2 entry needs, and no installation ever configured one. `async_migrate_entry` refuses them with a log message that says to remove and add the entry.

## Not included

- Entities, services, or any UI beyond the config flow.
- Playing Spotify, or browsing it. Results of `spotify_search` are played and opened by Home Assistant's Sonos and Spotify integrations.
- Stations, recommendations, charts, the feed.
- Writing to SoundCloud (likes, playlists).
- Total result counts (the API gives none).

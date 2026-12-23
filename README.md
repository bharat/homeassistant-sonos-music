# Sonos Music

A Home Assistant custom integration that lets your own dashboard cards search and browse SoundCloud and play the results on a Sonos player. There are no entities and no UI beyond the config flow: this is a backend for Lovelace cards, reached over Home Assistant's WebSocket API.

It works in two halves:

- **Search and library** come from [SoundCloud's public API](https://developers.soundcloud.com/docs/api/guide), signed in as you (OAuth 2.1 with PKCE, through Home Assistant's Application Credentials).
- **Playback** goes through the SoundCloud account that is already linked in the Sonos app. The integration hands the speaker a track address and metadata; the speaker streams the audio itself. Home Assistant never proxies audio.

**Status: second iteration.** The first version tried to link a music service the way a Sonos controller does (SMAPI). A house test showed SoundCloud refuses that for anything but Sonos's own apps, and also showed which track address and metadata a speaker accepts. This version is built on those findings. It is unit tested with a mocked speaker and mocked SoundCloud API. See [What still needs a house test](#what-still-needs-a-house-test).

## Requirements

- Home Assistant 2026.12.0 or newer. The integration requires soco 0.32.5 or newer, the library Home Assistant's own Sonos integration ships, and uses whatever version Home Assistant has installed, so the two never fight over it.
- A Sonos system with SoundCloud added in the Sonos app.
- A SoundCloud account that can register an API app. SoundCloud currently requires an **Artist Pro** subscription for that.
- At least one SoundCloud track saved to **My Sonos** (a Sonos favorite) is strongly recommended: the integration reads from it how your household addresses its SoundCloud account. See [Account serial number and account id](#account-serial-number-and-account-id).
- The Sonos integration is optional for setup (you can enter a speaker's IP address) but needed for playback, which targets its media players.

## Install

Through [HACS](https://hacs.xyz): add `https://github.com/bharat/homeassistant-sonos-music` as a custom repository of type "Integration", install "Sonos Music", and restart Home Assistant.

## Setup

### 1. Create a SoundCloud app

1. Sign in to SoundCloud with the Artist Pro account and open [your apps](https://soundcloud.com/you/apps).
2. Register a new app. The name and website are up to you.
3. Set the app's **redirect URI** to exactly:

   ```
   https://my.home-assistant.io/redirect/oauth
   ```

   This is Home Assistant's standard OAuth redirect. It needs the `my` integration, which is part of `default_config`. If you run without it, use `https://<your Home Assistant address>/auth/external/callback` instead.
4. Note the app's **client ID** and **client secret**.

### 2. Add the application credentials

In Home Assistant go to Settings, Devices & services, the three-dot menu, **Application credentials**, **Add application credential**. Pick "Sonos Music", give it a name, and paste the client ID and client secret. (If you skip this, adding the integration asks for them.)

### 3. Add the integration

Settings, Devices & services, **Add integration**, "Sonos Music".

1. **Sign in.** A SoundCloud page opens. Sign in and approve access. Home Assistant stores the access and refresh token in the config entry and refreshes the access token on its own (it lasts about an hour).
2. **Speaker.** Pick any speaker of the Sonos household, either a media player from the Sonos integration or an IP address. It is read once, to find your SoundCloud account in Sonos. Music is not tied to it.
3. **Account.** The form shows what was found on the speaker and lets you correct it.

One entry per SoundCloud account. If SoundCloud later refuses the stored login, Home Assistant shows a "reauthentication required" notice; follow it to sign in again.

### Account serial number and account id

Sonos addresses a linked music account with two values, and playback needs both:

| Value | Where it shows up | Used for |
|---|---|---|
| Account serial number (`sn`) | `sn=` in the address of a Sonos favorite | the playback address |
| Account id | between `Svc40967-` and `-Token` in a favorite's metadata | the metadata that makes the speaker show title, artist, duration and artwork |

Both differ per household, so the integration does not guess them. During setup, and again every time you open the entry's **Configure** dialog, it reads the speaker's Sonos favorites and takes both values from a favorite that points at SoundCloud (`sid=160`). To make sure there is one, save any SoundCloud track to My Sonos in the Sonos app.

If SoundCloud was removed and added again in the Sonos app, favorites saved before that still carry the old values, and those no longer play. Sonos gives a new link a higher `sn`, so when favorites disagree the integration takes the highest `sn` and the account id from a favorite with that same `sn`. The two values always come from the same link; if no favorite of the newest link carries an account id, the account id stays empty instead of being borrowed from an old one. After linking SoundCloud again, save a SoundCloud track to My Sonos and open **Configure** once so the new values are read.

If no SoundCloud favorite exists:

- `sn` falls back to 25.
- The account id stays empty. Tracks still play, but the speaker shows no title or artwork.

You can type both values in by hand under **Configure**.

### Upgrading from the first version

Config entries of the first version cannot be converted (they hold no SoundCloud sign-in). If you have one, remove it and add the integration again. Home Assistant refuses to load such an entry and says so in the log.

## WebSocket API

All commands need a signed-in Home Assistant user (not an admin). `entry_id` is the config entry id (`sonos_music/spotify_search` takes none). From a card, send them with `hass.callWS({...})` or `hass.connection.sendMessagePromise({...})`.

### Item shape

Search and browse return items in one shape:

```json
{
  "id": "track:308946187",
  "title": "Song One",
  "artist": "Artist A",
  "album_art_uri": "https://i1.sndcdn.com/artworks-000-t500x500.jpg",
  "duration": 200,
  "item_type": "track",
  "can_play": true,
  "can_browse": false,
  "permalink_url": "https://soundcloud.com/artist-a/song-one",
  "reason": null
}
```

- `id`: `track:<id>`, `playlist:<id>` or `user:<id>` (SoundCloud's numeric ids), one of the fixed folders `likes`, `playlists`, `followings`, `recent`, or a user's playlists folder `user:<id>:playlists`. Pass it to `browse` (when `can_browse`) or `play` (when `can_play`).
- `artist`: for a track, its artist metadata when the uploader filled it in, otherwise the uploader's name. For a playlist, its owner. `null` for users and folders.
- `album_art_uri`: SoundCloud's artwork in the 500 by 500 size. A track without artwork gets its uploader's avatar. `null` when there is none.
- `duration`: seconds, or `null`.
- `item_type`: `track`, `playlist`, `user` or `container`.
- `permalink_url`: the item's page on soundcloud.com.
- `reason`: why `can_play` is false for a track, otherwise `null`:
  - `preview_only`: only a preview is available to this account (Go+ catalog).
  - `blocked`: not available to this account or region.
  - `not_streamable`: the uploader disabled streaming.

  These tracks are listed so the card can grey them out; `play` refuses them.

### sonos_music/info

Request:

```json
{ "type": "sonos_music/info", "entry_id": "01JEXAMPLE" }
```

Response:

```json
{
  "entry_id": "01JEXAMPLE",
  "service_name": "SoundCloud",
  "user": {
    "id": "948745750",
    "username": "house.listener",
    "permalink_url": "https://soundcloud.com/house-listener"
  },
  "sn": 25,
  "sn_source": "discovered",
  "account_id": "1a2b3c4d",
  "account_id_source": "discovered",
  "categories": ["tracks", "playlists", "users"],
  "play_modes": ["play_now", "play_next", "add_to_queue"]
}
```

`sn_source` is `discovered` (read from a favorite), `manual` (set in the options) or `default` (25, nothing found). `account_id_source` is `discovered` or `manual`; both it and `account_id` are `null` when no account id is known. This command makes no network request.

### sonos_music/search

Request (`category` is `tracks` (default), `playlists` or `users`; `limit` defaults to 50, at most 50):

```json
{
  "type": "sonos_music/search",
  "entry_id": "01JEXAMPLE",
  "query": "daft punk",
  "category": "tracks",
  "limit": 50
}
```

Response:

```json
{
  "category": "tracks",
  "query": "daft punk",
  "count": 50,
  "items": [ { "id": "track:308946187", "...": "see Item shape" } ],
  "next_href": "https://api.soundcloud.com/tracks?..."
}
```

**Paging.** `next_href` is SoundCloud's link to the next page, or `null` on the last page. To get the next page, send the same request again with `"next_href": "<the value>"` added. There is no total count. An `offset` (integer, default 0) is also accepted for a first request, but SoundCloud has deprecated it; prefer `next_href`. Only links to `https://api.soundcloud.com` are accepted.

### sonos_music/spotify_search

Searches Spotify through Home Assistant's own [Spotify integration](https://www.home-assistant.io/integrations/spotify), which must be set up and loaded. Sonos Music has no Spotify login of its own and asks for none: the search is sent with the client the Spotify integration already holds. The command takes no Sonos Music `entry_id` and works without a Sonos Music entry.

Request (`category` is `tracks` (default), `playlists`, `albums` or `artists`; `limit` defaults to 10, at most 50; `spotify_entry_id` is optional):

```json
{
  "type": "sonos_music/spotify_search",
  "query": "daft punk",
  "category": "tracks",
  "limit": 10,
  "spotify_entry_id": "01JSPOTIFYEXAMPLE"
}
```

Response:

```json
{
  "spotify_entry_id": "01JSPOTIFYEXAMPLE",
  "category": "tracks",
  "query": "daft punk",
  "count": 10,
  "items": [
    {
      "id": "spotify://01jspotifyexample/spotify:track:4uLU6hMCjMI75M1A2tKUQC",
      "type": "spotify://track",
      "uri": "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
      "title": "Song title",
      "artist": "Artist A, Artist B",
      "album_art_uri": "https://i.scdn.co/image/...",
      "duration": 215,
      "item_type": "track",
      "can_play": true,
      "can_browse": false,
      "permalink_url": "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
      "album": "Album title",
      "album_id": "spotify://01jspotifyexample/spotify:album:2noRn2Aes5aoNVsU6iWThc",
      "track_number": 3
    }
  ],
  "next": "10",
  "total": 321
}
```

**Items are the Spotify media browser's, not SoundCloud's.** `id` and `type` are exactly the `media_content_id` and `media_content_type` that Home Assistant's Spotify integration gives the same item in the media browser:

| `item_type` | `id` | `type` |
|---|---|---|
| `track` | `spotify://<entry>/spotify:track:<id>` | `spotify://track` |
| `playlist` | `spotify://<entry>/spotify:playlist:<id>` | `spotify://playlist` |
| `album` | `spotify://<entry>/spotify:album:<id>` | `spotify://album` |
| `artist` | `spotify://<entry>/spotify:artist:<id>` | `spotify://artist` |

So play an item with `media_player.play_media` on the Sonos player (`media_content_id` = `id`, `media_content_type` = `type`), and open a playlist, album or artist with `media_player/browse_media` using the same two values. Do not pass these ids to `sonos_music/play` or `sonos_music/browse`; those are for SoundCloud. `<entry>` is the Spotify entry id in lower case, which is how the media browser writes it in the ids of everything below its root.

The other fields follow the [item shape](#item-shape) where they apply:

- `uri`: the plain Spotify URI.
- `artist`: a track's or album's artists, joined with a comma. For a playlist, its owner. `null` for an artist.
- `album_art_uri`: the largest image Spotify lists. For a track, its album's cover. `null` when there is none.
- `duration`: seconds for a track, otherwise `null`.
- `can_play` is always `true`; `can_browse` is `true` for everything but a track. There is no `reason`.
- `permalink_url`: the item's page on open.spotify.com.
- Tracks only: `album` (title), `album_id` (the album in the same form as `id`, with the type `spotify://album`, for a card that wants to queue the album and jump to the track) and `track_number` (the position on its disc). Each can be `null`.

**Choosing the Spotify entry.** Without `spotify_entry_id` the one loaded entry of the Spotify integration is used; the response says which. With more than one loaded entry the command fails with `multiple_entries` until an id is passed. The id is accepted in upper or lower case.

**Paging.** `next` is a token for the next page, or `null` on the last one. To get the next page, send the same request again with `"next": "<the value>"` added. `total` is Spotify's count of matches, or `null`. Spotify serves no results beyond the first 1000.

**Limit.** Since February 2026 Spotify caps a search page at 10 results for apps in development mode, which is what the app behind a Home Assistant Spotify setup normally is. That is why the default is 10. A larger `limit` is passed on as it is, and Spotify may answer it with an error (`service_error`).

### sonos_music/browse

Request (`item_id` defaults to `root`; `limit` and `next_href` as in search):

```json
{ "type": "sonos_music/browse", "entry_id": "01JEXAMPLE", "item_id": "root" }
```

| `item_id` | Lists |
|---|---|
| `root` | the four folders below |
| `likes` | tracks you liked |
| `playlists` | your playlists |
| `followings` | users you follow |
| `recent` | what was played recently, newest first (tracks and playlists) |
| `playlist:<id>` | the tracks of a playlist |
| `user:<id>` | a `Playlists` folder (`user:<id>:playlists`), then the tracks the user uploaded |
| `user:<id>:playlists` | the public playlists of a user |

**Browsing a user.** Many SoundCloud profiles show only reposts and playlists: the user uploaded nothing, so their list of tracks is empty. SoundCloud's API has no list of a user's reposts. So that such a user is not an empty view, the first page of `user:<id>` starts with one item of `item_type` `container`, titled `Playlists`, with the id `user:<id>:playlists`; browse it to get the user's playlists (items of type `playlist`, which can be played and browsed). The folder is left out when SoundCloud says the user has no public playlists, and it is not repeated on later pages. It comes on top of `limit`, so the first page can hold `limit` + 1 items. A user with no uploads and no playlists is an empty list.

**Recently played.** SoundCloud's public API has no play history, so the integration keeps its own, in Home Assistant's storage (it survives a restart and is deleted with the entry). `recent` lists it without calling SoundCloud: at most 50 items, newest first, each item once (playing something again moves it to the top), and `next_href` is always `null`. The items are tracks and playlists in the usual shape, as they were when they were played, so they can be passed straight to `play`. Two things add to the list:

- A `sonos_music/play` command that succeeded, in any mode. A track is recorded as that track. A playlist is recorded once, as the playlist, not track by track.
- A SoundCloud track that starts playing on any media player of the Sonos integration (its `media_content_id` is a track address with `sid=160`), for example one started from the Sonos app or a Sonos favorite. It is looked up at SoundCloud once (one API request); if that fails, the title, artist and duration the media player reports are stored, without artwork. A track that is already at the top of the list, or that this integration queued as part of a playlist, is not added.

Response:

```json
{
  "item_id": "likes",
  "count": 50,
  "items": [ { "id": "track:308946187", "...": "see Item shape" } ],
  "next_href": "https://api.soundcloud.com/me/likes/tracks?..."
}
```

### sonos_music/play

Request:

```json
{
  "type": "sonos_music/play",
  "entry_id": "01JEXAMPLE",
  "entity_id": "media_player.kitchen",
  "item_id": "track:308946187",
  "mode": "play_now"
}
```

- `entity_id`: a media player of the Sonos integration. The item goes to the queue of that speaker's group (the command is sent to the group coordinator).
- `item_id`: `track:<id>` or `playlist:<id>`.
- `mode` (default `play_now`):
  - `play_now`: insert after the current track and start playing it. The rest of the queue stays. This is what "Play Now" does in the Sonos app, and it is intended: the queue is not replaced or cleared, and when the new track ends the speaker carries on with what was queued after it.
  - `play_next`: insert after the current track without interrupting.
  - `add_to_queue`: append to the end of the queue, with shuffle on as well.

A playlist is added track by track, in order, up to 200 tracks. With `play_now` the first track starts as soon as it is queued, while the rest follow. Tracks this account cannot play in full are left out.

Response:

```json
{
  "entity_id": "media_player.kitchen",
  "item_id": "track:308946187",
  "mode": "play_now",
  "queue_position": 4,
  "queued": 1,
  "skipped": 0,
  "truncated": false
}
```

- `queue_position`: 1-based position in the queue of the first track that was added. It is what the speaker answered when the track was added, not a calculation. With shuffle on, a speaker was seen to answer with a number that is not where the track is in the queue, so in that case the integration reads the queue before and after and reports where the track really is. (The queue is listed in the order the speaker gives it.)
- `queued`: how many tracks were added.
- `skipped`: tracks of a playlist left out, because they are not playable or the speaker refused them.
- `truncated`: `true` when a playlist had more than 200 tracks.

Play never changes the volume.

### Errors

Failed commands use Home Assistant's standard error reply, `{"success": false, "error": {"code": "...", "message": "..."}}`:

| Code | Meaning |
|---|---|
| `not_found` | No Sonos Music entry with that `entry_id`. For `spotify_search`: the Spotify integration is not set up, or has no entry with that `spotify_entry_id`. |
| `not_loaded` | The entry exists but is not loaded (for `spotify_search`: the Spotify entry). |
| `multiple_entries` | `spotify_search` only: more than one Spotify entry is loaded and no `spotify_entry_id` was given. |
| `auth_failed` | SoundCloud refused the stored login. A reauthentication flow has been started; sign in again. For `spotify_search`: Spotify refused the Spotify integration's login; repair it there (no flow is started). |
| `service_error` | SoundCloud (or, for `spotify_search`, Spotify) returned an error, was rate limited, timed out, or sent something unreadable. Also a `next` token of `spotify_search` that is not one it gave out. |
| `invalid_item` | `item_id` is not one this command accepts, or `next_href` is not a SoundCloud API link. |
| `not_playable` | The track, or every track of the playlist, cannot be played in full by this account. |
| `player_not_found` | `entity_id` is not a Sonos media player. |
| `play_failed` | The speaker refused the first track or could not be reached. |
| `invalid_format` | The request itself is malformed (Home Assistant's own check), for example an unknown `category` or `mode`. |

## Limits

- **Go+ catalog.** Tracks the API reports as preview-only for the signed-in account (typically the Go+ catalog) show up with `can_play: false` and are not sent to the speaker. The same goes for recommendations built on that catalog.
- **No recommendations.** Stations, "related tracks", charts and the home feed are not part of this integration.
- **Playback is SoundCloud only.** The address and metadata formats are SoundCloud's. `sonos_music/play` plays nothing else. Spotify is search only: its results are played by Home Assistant's Sonos and Spotify integrations.
- **Rate limits.** SoundCloud limits API apps (see [its documentation](https://developers.soundcloud.com/docs/api/rate-limits)). Playing a track costs one API request; playing a playlist costs one per 200 tracks, plus one for its entry in the recently played list. A SoundCloud track started outside this integration costs one when it is added to that list.
- **Large playlists** are cut off at 200 tracks, and adding that many takes a while because each track is a separate request to the speaker.

## What still needs a house test

Covered by unit tests with a mocked speaker and a mocked SoundCloud API, but not yet seen working on a real system:

- The SoundCloud sign-in end to end with a real app (PKCE, the redirect URI, token refresh after an hour).
- Whether the API accepts the requests as sent (`linked_partitioning`, `access`, and `limit` on a playlist's tracks) and identifies objects by `urn` as its specification says.
- Adding a track to the queue (`AddURIToQueue`) with the address and metadata that were proven with `SetAVTransportURI`, in all three play modes.
- Playing a playlist track by track, including its speed.
- Finding `sn` and the account id from the favorites on the speaker when an old link left favorites behind: the newest pair must be the one shown under **Configure**.
- `queue_position` with shuffle on, in all three play modes, against the queue as the Sonos app shows it. For the record, note the speaker's raw `FirstTrackNumberEnqueued` (debug log) next to it.
- `play_now` and `play_next` with shuffle on while the current track is far from the top of the queue: the new track must be the next one played.
- Browsing a followed user who has only reposts and playlists: a `Playlists` folder that opens.
- Recently played: after a few tracks and a playlist played from the card, the list in the right order after a Home Assistant restart; a playlist that stays one entry while the speaker works through its tracks; and whether a track started from the Sonos app shows up (that depends on the address the Sonos integration reports in `media_content_id` for it).
- Whether a track the API calls `playable` always plays through the Sonos-linked account, and the other way around.
- Spotify search (`sonos_music/spotify_search`) against the real Spotify integration: a track, a playlist, an album and an artist found; a track and a whole playlist played on a Sonos player with `media_player.play_media`; a playlist, album and artist result opened with the media browser; the second page with `next`; and what Spotify answers to a `limit` above 10.

## Diagnostics

The entry's diagnostics download contains the entry data and options, the token's expiry time, and the playback values. The tokens and any client ID or secret are redacted.

## Development

See [AGENTS.md](AGENTS.md) for the layout and workflow, [ARCHITECTURE.md](ARCHITECTURE.md) for the design, and [CONTRIBUTING.md](CONTRIBUTING.md) for how to contribute.

## License

[MIT](LICENSE)

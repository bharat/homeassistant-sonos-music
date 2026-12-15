# Sonos Music

A Home Assistant custom integration that lets your own dashboard cards search, browse and play a Sonos music service on a Sonos player. It is built for SoundCloud and should work with any service that links an account through a link code (Sonos "AppLink" or "DeviceLink" services).

It talks to the music service the same way a Sonos controller does (SMAPI), through [soco](https://github.com/SoCo/SoCo), and hands the results to the frontend over Home Assistant's WebSocket API. There are no entities and no UI beyond the config flow: this is a backend for Lovelace cards.

**Status: v0, a spike.** Search, browse and play are implemented and unit tested against a mocked speaker and service. It has not yet been proven on a real Sonos system. See [What v0 has not proven](#what-v0-has-not-proven).

## Requirements

- Home Assistant 2026.12.0 or newer. The integration requires soco 0.32.5 or newer, the library Home Assistant's own Sonos integration ships, and uses whatever version Home Assistant has installed, so the two never fight over it.
- A Sonos system with the music service already added in the Sonos app.
- The Sonos integration is optional. With it, you can pick a speaker from a list and play on its media players. Without it, enter a speaker's IP address during setup.

## Install

Through [HACS](https://hacs.xyz): add `https://github.com/bharat/homeassistant-sonos-music` as a custom repository of type "Integration", install "Sonos Music", and restart Home Assistant.

Then go to Settings, Devices & services, Add integration, and pick "Sonos Music".

## Setup and the one-time link step

1. **Speaker.** Pick any speaker of the Sonos household, either a media player from the Sonos integration or an IP address. The speaker only identifies the household and answers a few questions about it; music is not tied to it.
2. **Music service.** Pick the service. SoundCloud is preselected. The list shows every service Sonos offers, so pick one you have added to your Sonos system.
3. **Link.** The integration asks the service for a link address and code and shows both. Open the address in a browser, sign in, approve access, then press Submit. The integration fetches a token and stores it in Home Assistant's storage (`.storage/sonos_music.tokens`), never in the config entry.

If the service refuses to start linking, or linking never completes, the form says so. Some services only allow linking from the Sonos app; this integration cannot link those. The service's exact answer is in the Home Assistant log.

Removing the integration entry deletes the stored token. To link again, remove the entry and add it again.

### Account serial number (sn)

Sonos numbers each linked music account in a household. Playback needs that number. The integration looks for it during setup (in the speaker's account list, then in your Sonos favorites from the same service) and otherwise uses 25. You can change it under the entry's Configure button. If items enqueue but do not play, or play from the wrong account, this number is the first thing to check: look for `sn=` in the address of a Sonos favorite from the same service.

## WebSocket API

All commands need a signed-in Home Assistant user (not an admin). `entry_id` is the config entry id of the linked service. From a card, send them with `hass.callWS({...})` or `hass.connection.sendMessagePromise({...})`.

### Item shape

Search and browse return items in one shape:

```json
{
  "id": "track:111",
  "title": "Song One",
  "artist": "Artist A",
  "album": "Album A",
  "album_art_uri": "https://img.example/1.jpg",
  "duration": 200,
  "item_type": "track",
  "can_play": true,
  "can_browse": false,
  "uri": "soco://0ffffffftrack%253A111?sid=160&sn=25",
  "metadata": "<DIDL-Lite ...>...</DIDL-Lite>"
}
```

- `id`: the service's own id. Pass it to `browse` (when `can_browse`) or `play` (when `can_play`).
- `artist`: the track artist, or the creator of a playlist or album. `album`, `album_art_uri` and `duration` (seconds) are `null` when the service does not give them.
- `item_type`: what the service calls it, for example `track`, `playlist`, `album`, `artist`, `container`.
- `uri` and `metadata`: what a speaker needs to play the item. Pass them back to `play` unchanged.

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
  "service_id": "160",
  "service_type": "40967",
  "auth_type": "AppLink",
  "sn": 25,
  "linked": true,
  "link_status": "linked",
  "search_categories": ["tracks", "artists", "playlists", "albums"],
  "play_modes": ["play_now", "play_next", "add_to_queue"]
}
```

`link_status` is `linked` or `not_linked`. `search_categories` comes from the service and is an empty list when it cannot be fetched.

### sonos_music/search

Request (`category` defaults to `tracks`, `index` to 0, `count` to 50, at most 200):

```json
{
  "type": "sonos_music/search",
  "entry_id": "01JEXAMPLE",
  "query": "daft punk",
  "category": "tracks",
  "index": 0,
  "count": 50
}
```

Response:

```json
{
  "category": "tracks",
  "query": "daft punk",
  "index": 0,
  "count": 2,
  "items": [ { "id": "track:111", "...": "see Item shape" } ]
}
```

`count` is the number of items returned. Ask for the next page with `index` plus `count` until a page comes back short.

### sonos_music/browse

Request (`item_id` defaults to `root`, the service's top level, which is where your own playlists and likes live; paging as in search):

```json
{ "type": "sonos_music/browse", "entry_id": "01JEXAMPLE", "item_id": "root" }
```

Response:

```json
{
  "item_id": "root",
  "index": 0,
  "count": 2,
  "items": [
    {
      "id": "likes",
      "title": "Likes",
      "artist": null,
      "album": null,
      "album_art_uri": null,
      "duration": null,
      "item_type": "container",
      "can_play": false,
      "can_browse": true,
      "uri": "x-rincon-cpcontainer:0ffffffflikes",
      "metadata": "<DIDL-Lite ...>...</DIDL-Lite>"
    }
  ]
}
```

### sonos_music/play

Request:

```json
{
  "type": "sonos_music/play",
  "entry_id": "01JEXAMPLE",
  "entity_id": "media_player.kitchen",
  "item_id": "track:111",
  "item_type": "track",
  "uri": "soco://0ffffffftrack%253A111?sid=160&sn=25",
  "metadata": "<DIDL-Lite ...>...</DIDL-Lite>",
  "mode": "play_now"
}
```

- `entity_id`: a media player of the Sonos integration. The item goes to the queue of that speaker's group.
- `uri` and `metadata`: as returned by search or browse. Send both or neither. Without them, the integration rebuilds both from `item_id` and `item_type` (default `track`).
- `mode` (default `play_now`):
  - `play_now`: insert after the current track and start playing it. The rest of the queue stays.
  - `play_next`: insert after the current track without interrupting.
  - `add_to_queue`: append to the end of the queue.

Response:

```json
{
  "entity_id": "media_player.kitchen",
  "item_id": "track:111",
  "mode": "play_now",
  "queue_position": 4
}
```

`queue_position` is the 1-based position of the first track that was added. Play never changes the volume.

### Errors

Failed commands use Home Assistant's standard error reply, `{"success": false, "error": {"code": "...", "message": "..."}}`:

| Code | Meaning |
|---|---|
| `not_found` | No Sonos Music entry with that `entry_id`. |
| `not_loaded` | The entry exists but is not loaded (for example the speaker was unreachable at startup). |
| `auth_failed` | The service rejected the stored token. Remove the entry and link again. |
| `invalid_category` | The service has no such search category. The message lists the valid ones. |
| `service_error` | The service or the speaker returned an error, timed out, or sent something unreadable. |
| `player_not_found` | `entity_id` is not a Sonos media player. |
| `play_failed` | The speaker refused the item or could not be reached. |
| `invalid_format` | The request itself is malformed (Home Assistant's own check). |

## What v0 has not proven

Everything below is covered by tests with a mocked speaker and service, and still needs a real Sonos system:

- Whether SoundCloud lets a third party start and complete linking at all.
- Whether a speaker accepts the playback URIs and metadata this integration builds (they follow soco's music service code, with the account serial number added).
- The search categories SoundCloud really offers, and what its root listing contains.
- Finding the account serial number automatically.

## Diagnostics

The entry's diagnostics download contains the service details and link status. The token, its key and the household id are redacted.

## Development

See [AGENTS.md](AGENTS.md) for the layout and workflow, [ARCHITECTURE.md](ARCHITECTURE.md) for the design, and [CONTRIBUTING.md](CONTRIBUTING.md) for how to contribute.

## License

[MIT](LICENSE)

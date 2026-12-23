# AGENTS.md, Sonos Music HA Integration

This is the canonical agent guide for `bharat/homeassistant-sonos-music`. New Claude/Codex/Cursor sessions should read this before making changes. Pair it with `ARCHITECTURE.md` for the design.

## What this is

A Home Assistant custom integration (domain `sonos_music`) that lets Lovelace cards search and browse SoundCloud and play the results on a Sonos player. Search and library come from SoundCloud's public API (OAuth 2.1 with PKCE through Application Credentials). Playback builds a track URI and DIDL metadata and hands them to the speaker with soco; the speaker streams through the SoundCloud account linked in the Sonos app. It exposes five WebSocket commands; the fifth searches Spotify through Home Assistant's own Spotify integration and returns items in that integration's media browser form. No entities, no UI beyond the config flow. Installed through HACS.

## Layout

```
.
├── AGENTS.md                   # This guide
├── ARCHITECTURE.md             # Design, data flow, the exact URI and DIDL
├── CONTRIBUTING.md             # Standard fork/PR flow
├── README.md                   # User-facing setup, WebSocket API, limits
│
├── custom_components/sonos_music/
│   ├── __init__.py             # async_setup (WS commands), async_setup_entry (OAuth2 session), runtime data
│   ├── manifest.json           # version is "0.0.0" sentinel, see Releases section
│   ├── application_credentials.py  # SoundCloud OAuth2 implementation with PKCE
│   ├── config_flow.py          # OAuth2 flow, speaker and account steps, reauth, options flow
│   ├── api.py                  # Async SoundCloud API client and item mapping (aiohttp)
│   ├── metadata.py             # Pure builders for the playback URI and DIDL
│   ├── client.py               # ALL blocking soco calls (executor only): discovery, enqueue
│   ├── player.py               # media_player entity -> soco speaker
│   ├── websocket.py            # sonos_music/info, search, spotify_search, browse, play
│   ├── spotify.py              # Spotify search through Home Assistant's Spotify integration
│   ├── history.py              # Recently played: the Store and the Sonos state listener
│   ├── diagnostics.py          # Redacted diagnostics
│   ├── const.py                # DOMAIN, CONF_* keys, Sonos service numbers, error codes
│   ├── strings.json            # Config + options flow strings
│   └── translations/en.json    # English translations (same content)
│
├── tests/                      # pytest suite; the speaker and SoundCloud HTTP are mocked
│
├── config/
│   └── configuration.yaml      # Minimal dev HA config (no default_config)
│
├── scripts/
│   ├── setup                   # Container post-create: pip + pre-commit
│   ├── develop                 # Foreground HA launcher (hass --config config --debug)
│   └── lint                    # ruff check --fix && ruff format --check
│
├── .ruff.toml                  # select = ["ALL"] with a handful disabled; max-complexity 25
├── .pre-commit-config.yaml     # ruff + EOF/whitespace + check-yaml + local pytest hook
└── pyproject.toml              # Pytest config only (asyncio_mode = "auto", testpaths = ["tests"])
```

## Dev workflow

```bash
# First time inside the devcontainer (auto-runs scripts/setup on create):
scripts/setup                                       # pip install + pre-commit install

# Run Home Assistant in debug against the dev config:
scripts/develop                                     # HA at http://localhost:8123

# Add the integration via Settings, Devices and Services, Add Integration, Sonos Music.

# Tests
python -m pytest tests/                             # HA component tests

# Lint
scripts/lint                                        # ruff check --fix + format --check
pre-commit run --all-files                          # Same hooks CI runs
```

## Conventions and gotchas

- **Manifest version is `"0.0.0"` on purpose.** It is a sentinel. HACS reads the released version from git tags, not `manifest.json`, so do not bump it manually. See the Releases section.
- **Tags use CalVer** (`v<YYYY>.<M>.<DD>`), matching the fleet-wide HA-integration convention.
- **PRs only.** Never push to `main`. Branch, PR, green CI, merge.
- **Ruff runs with `select = ["ALL"]`** (a handful disabled in `.ruff.toml`). New code is expected to pass cleanly; keep full type hints and docstrings.
- **soco is blocking. Keep it in `client.py`** and call it only through `hass.async_add_executor_job`. The tests assert that soco calls do not run on the event loop. SoundCloud calls are async (aiohttp through `async_get_clientsession`); do not add an HTTP library.
- **soco follows Home Assistant.** `manifest.json` requires `soco>=` the version the Sonos integration pins in the minimum Home Assistant release named in `hacs.json` (hassfest rejects an exact pin of a package core depends on). `requirements.txt` pins that same version exactly for the test environment. Change them together, and only to a soco release that is at least 14 days old. The `homeassistant` pin in `requirements.txt` is the test environment and moves in lockstep with `pytest-homeassistant-custom-component`; it may trail the `hacs.json` minimum.
- **Tokens live in the config entry only** (`entry.data["token"]`, managed by Home Assistant's `OAuth2Session`). The client ID and secret live in Application Credentials. Never put any of them in a log line, an error message, or diagnostics.
- **SoundCloud's auth header is `Authorization: OAuth <token>`**, not `Bearer`. Do not use `OAuth2Session.async_request`, which sends `Bearer`.
- **The access token only goes to `https://api.soundcloud.com`.** Paging links (`next_href`) come from the frontend and from API responses; `api.py` checks them before use. Keep that check.
- **Discovery takes the highest `sn`, and the account id only from a favorite with that `sn`.** Old favorites of a replaced link stay on a speaker. Never pair values from two favorites with different `sn`.
- **`queue_position` comes from the speaker** (`FirstTrackNumberEnqueued`), and with shuffle on it is checked against the queue read before and after. Do not calculate it. The position sent to the speaker and the seek of `play_now` use the speaker's own numbers; that was proven with shuffle on.
- **Never hard-code `sn` or the account id.** They differ per household and are discovered from a SoundCloud favorite on the speaker, with options as override. No real household account id belongs in code, tests or docs; tests use made-up ones.
- **The playback URI and DIDL are pinned by tests, character for character.** They were proven on a real system. Change them only on the evidence of another house test.
- **SoundCloud identifies objects by `urn`** (`soundcloud:tracks:123`) and uses URNs in paths. The numeric `id` is read only as a fallback.
- **Spotify is search only, with no login of our own.** `spotify.py` searches with the client that Home Assistant's Spotify integration holds for its config entry, and names results exactly as that integration's media browser does (`spotify://<entry id in lower case>/spotify:track:<id>`, type `spotify://track`). Nothing is imported from the Spotify integration or from `spotifyaio` (neither is installed in the test environment); the reliance on their internals is in `_async_spotify_get` and nowhere else. Do not add Spotify credentials, a Spotify dependency, or Spotify playback.
- **Play never changes volume.** There is a test for it. Do not add volume or mute calls to the play path.
- **Recently played is stored in the browse item shape** (`history.py`, one `Store` per entry, newest first, each id once, 50 at most). A playlist is one entry: its tracks are kept out of the list by the listener's guards. Keep `recent` free of SoundCloud calls.
- **Config entry version is 2.** Version 1 entries (the SMAPI linking spike) are refused by `async_migrate_entry`; there is no migration.
- **Tests mock two seams only**: the `SoCo` speaker object, and HTTP to SoundCloud (`aioclient_mock`). (Spotify search has a third: the Spotify integration's client, see `tests/test_spotify.py`.) The code between is real, including soco's parsing of the favorites DIDL and Home Assistant's OAuth2 token handling, so a soco or Home Assistant bump that changes behavior shows up as a test failure. Network access is blocked in tests.
- **`strings.json` and `translations/en.json` are the same file.** Edit both.
- **No em-dashes** in code, comments, docs, commit messages or PR text.

## Status

Second iteration. The first (SMAPI account linking through soco) was disproven by a house test: SoundCloud refuses linking for non-Sonos clients. This version has the OAuth config flow, discovery of `sn` and the account id, search, browse, play (three modes, tracks and playlists), a recently played list, Spotify search (never tried against the real Spotify integration), reauthentication and diagnostics. Unit tested with the speaker and the SoundCloud API mocked. The playback URI and DIDL were proven with `SetAVTransportURI` on a real system; the queue path, playlists and the SoundCloud sign-in have not been. The README lists what the next house test must check.

## Releases

Tags use **CalVer**: `v<YYYY>.<M>.<DD>` (e.g. `v2026.12.21`). Release titles use `Sonos Music v<YYYY>.<M>.<DD>`. No releases have been cut for this repo yet, so the first one establishes the on-disk history under the CalVer convention.

The release workflow (`.github/workflows/release.yml`) auto-creates the GitHub release on `v*` tag push. HACS reads the version from the git tag, not `manifest.json`, so do not bump `manifest.json`'s `"0.0.0"`.

Releases are immutable. The workflow runs only when a `v*` tag is pushed (there is no manual trigger), and it refuses any tag that is not a CalVer version or whose commit is not already on `main`. It attaches no files, since HACS installs from the tagged source, and it never replaces anything on an existing release. If a release is bad, do not move or re-push the tag: fix the problem on `main` and push a new tag.

Build the GitHub release body in three parts:

1. **Lead paragraph** (no header): 1 to 3 sentences of plain-English summary of what this release means for users.
2. **`## What's Changed`**: bullet list of non-dependency merged PRs since the previous tag, one per line: `* <commit subject> by @<author> in <PR url>`. Skip dependency-update PRs.
3. **`N dependency updates:`** (rollup at the bottom): one line per dependency: `* <package>: <oldest version in window> -> <newest version>`. Collapse all bumps for the same dep into one line.

End with `**Full Changelog**: <compare link>` (GitHub auto-generates).

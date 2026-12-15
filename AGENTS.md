# AGENTS.md, Sonos Music HA Integration

This is the canonical agent guide for `bharat/homeassistant-sonos-music`. New Claude/Codex/Cursor sessions should read this before making changes. Pair it with `ARCHITECTURE.md` for the design.

## What this is

A Home Assistant custom integration (domain `sonos_music`) that lets Lovelace cards search, browse and play a Sonos music service (SoundCloud first) on a Sonos player. It uses soco's music service (SMAPI) support and exposes four WebSocket commands. No entities, no UI beyond the config flow. Installed through HACS.

## Layout

```
.
├── AGENTS.md                   # This guide
├── ARCHITECTURE.md             # Design and data flow
├── CONTRIBUTING.md             # Standard fork/PR flow
├── README.md                   # User-facing install, link step, WebSocket API
│
├── custom_components/sonos_music/
│   ├── __init__.py             # async_setup (WS commands), async_setup_entry (client)
│   ├── manifest.json           # version is "0.0.0" sentinel, see Releases section
│   ├── config_flow.py          # speaker, service, link steps + options flow (sn)
│   ├── token_store.py          # soco TokenStoreBase backed by HA's Store
│   ├── client.py               # ALL blocking soco calls (executor only)
│   ├── player.py               # media_player entity -> soco speaker
│   ├── websocket.py            # sonos_music/info, search, browse, play
│   ├── diagnostics.py          # Redacted diagnostics
│   ├── const.py                # DOMAIN, CONF_* keys, defaults, error codes
│   ├── strings.json            # Config + options flow strings
│   └── translations/en.json    # English translations (same content)
│
├── tests/                      # pytest suite; soco mocked at the speaker and SOAP seams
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
- **soco is blocking. Keep it in `client.py`** and call it only through `hass.async_add_executor_job`. The tests assert that soco calls do not run on the event loop.
- **soco follows Home Assistant.** `manifest.json` requires `soco>=` the version the Sonos integration pins in the minimum Home Assistant release named in `hacs.json` (hassfest rejects an exact pin of a package core depends on). `requirements.txt` pins that same version exactly for the test environment. Change them together, and only to a soco release that is at least 14 days old. The `homeassistant` pin in `requirements.txt` is the test environment and moves in lockstep with `pytest-homeassistant-custom-component`; it may trail the `hacs.json` minimum.
- **Tokens live in HA storage only** (`.storage/sonos_music.tokens`, via `HassTokenStore`). Never put a token in a config entry, a log line, or diagnostics.
- **Play never changes volume.** There is a test for it. Do not add volume or mute calls to the play path.
- **Tests mock soco at two seams only**: the `SoCo` speaker object and `MusicServiceSoapClient.call`. The code between (service lookup, auth, parsing, DIDL) is real soco, so a soco bump that changes behavior shows up as a test failure. Network access is blocked in tests.
- **`strings.json` and `translations/en.json` are the same file.** Edit both.
- **No em-dashes** in code, comments, docs, commit messages or PR text.

## Status

v0, a spike: config flow with account linking, token store, search, browse, play (three modes), diagnostics. Unit tested with soco mocked. Not yet proven against a real Sonos system; the README lists what the first house test must check.

## Releases

Tags use **CalVer**: `v<YYYY>.<M>.<DD>` (e.g. `v2026.12.21`). Release titles use `Sonos Music v<YYYY>.<M>.<DD>`. No releases have been cut for this repo yet, so the first one establishes the on-disk history under the CalVer convention.

The release workflow (`.github/workflows/release.yml`) auto-creates the GitHub release on `v*` tag push. HACS reads the version from the git tag, not `manifest.json`, so do not bump `manifest.json`'s `"0.0.0"`.

Releases are immutable. The workflow runs only when a `v*` tag is pushed (there is no manual trigger), and it refuses any tag that is not a CalVer version or whose commit is not already on `main`. It attaches no files, since HACS installs from the tagged source, and it never replaces anything on an existing release. If a release is bad, do not move or re-push the tag: fix the problem on `main` and push a new tag.

Build the GitHub release body in three parts:

1. **Lead paragraph** (no header): 1 to 3 sentences of plain-English summary of what this release means for users.
2. **`## What's Changed`**: bullet list of non-dependency merged PRs since the previous tag, one per line: `* <commit subject> by @<author> in <PR url>`. Skip dependency-update PRs.
3. **`N dependency updates:`** (rollup at the bottom): one line per dependency: `* <package>: <oldest version in window> -> <newest version>`. Collapse all bumps for the same dep into one line.

End with `**Full Changelog**: <compare link>` (GitHub auto-generates).

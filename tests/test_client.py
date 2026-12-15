"""Tests for what the speaker client works out from a speaker's answers."""

from __future__ import annotations

import pytest

from custom_components.sonos_music.client import (
    AccountDiscovery,
    _inserted_at,
    discover_account,
)

from .conftest import (
    ACCOUNT_ID,
    SN,
    SOUNDCLOUD_FAVORITE,
    SPOTIFY_FAVORITE,
    favorite_xml,
    set_favorites,
)

# Made-up accounts: an old link that was replaced, and the current one.
STALE_SN = 4
STALE_ACCOUNT_ID = "0a0b0c0d"
CURRENT_SN = 12
CURRENT_ACCOUNT_ID = "9f8e7d6c"


def soundcloud_favorite(number, sn, account_id):
    """Return a SoundCloud favorite; None leaves the value out."""
    uri = f"x-sonosapi-hls-static:track-%3esoundcloud%3atracks%3a{number}?sid=160"
    uri += "&flags=8232" + (f"&sn={sn}" if sn is not None else "")
    desc = f"SA_RINCON40967_X_#Svc40967-{account_id}-Token" if account_id else ""
    return favorite_xml(number, f"Favorite {number}", uri, desc)


STALE = soundcloud_favorite(11, STALE_SN, STALE_ACCOUNT_ID)
CURRENT = soundcloud_favorite(12, CURRENT_SN, CURRENT_ACCOUNT_ID)
CURRENT_BARE = soundcloud_favorite(13, CURRENT_SN, None)
STALE_BARE = soundcloud_favorite(14, STALE_SN, None)
NO_SN = soundcloud_favorite(15, None, STALE_ACCOUNT_ID)


@pytest.mark.parametrize(
    ("favorites", "expected"),
    [
        # One favorite, as before.
        ([SPOTIFY_FAVORITE, SOUNDCLOUD_FAVORITE], (SN, ACCOUNT_ID)),
        # The house test: the favorite of a replaced link is listed first.
        ([STALE, CURRENT], (CURRENT_SN, CURRENT_ACCOUNT_ID)),
        ([CURRENT, STALE], (CURRENT_SN, CURRENT_ACCOUNT_ID)),
        (
            [STALE, SPOTIFY_FAVORITE, STALE, CURRENT, STALE],
            (CURRENT_SN, CURRENT_ACCOUNT_ID),
        ),
        # The account id comes from a favorite with the winning sn.
        ([STALE, CURRENT_BARE, CURRENT], (CURRENT_SN, CURRENT_ACCOUNT_ID)),
        ([STALE_BARE, STALE, CURRENT], (CURRENT_SN, CURRENT_ACCOUNT_ID)),
        # Never a pair mixed from two links: rather no account id.
        ([STALE, CURRENT_BARE], (CURRENT_SN, None)),
        ([CURRENT_BARE, STALE], (CURRENT_SN, None)),
        # A favorite without sn cannot vouch for the winning link either.
        ([NO_SN, CURRENT_BARE], (CURRENT_SN, None)),
        # No sn anywhere: there is only the account id to take.
        ([NO_SN], (None, STALE_ACCOUNT_ID)),
        # Spotify's sn (3) and account never count.
        ([SPOTIFY_FAVORITE], (None, None)),
        ([], (None, None)),
    ],
)
def test_discover_account_prefers_the_newest_link(device, favorites, expected):
    """Conflicting favorites: highest sn, account id from that same sn."""
    set_favorites(device, *favorites)
    assert discover_account(device) == AccountDiscovery(*expected)


@pytest.mark.parametrize(
    ("before", "after", "reported", "expected"),
    [
        # The speaker's answer matches the queue.
        (["a", "b"], ["a", "x", "b"], 2, 2),
        (["a", "b"], ["a", "b", "x"], 3, 3),
        ([], ["x"], 1, 1),
        # It does not: the queue decides.
        (["a", "b", "c"], ["a", "b", "x", "c"], 2, 3),
        (["a", "b"], ["x", "a", "b"], 3, 1),
        (["a", "b"], ["a", "b", "x"], 1, 3),
        (["a", "b"], ["a", "b", "x"], 0, 3),
        (["a", "b"], ["a", "b", "x"], 9, 3),
        # The same track next to itself: either slot is right, keep the answer.
        (["a", "x", "b"], ["a", "x", "x", "b"], 3, 3),
        (["a", "x", "b"], ["a", "x", "x", "b"], 2, 2),
        (["a", "x", "b"], ["a", "x", "x", "b"], 4, 3),
        # Not one track more, or something else changed too: no verdict.
        (["a", "b"], ["a", "b"], 2, None),
        (["a", "b"], ["a", "x", "y", "b"], 2, None),
        (["a", "b"], ["b", "a", "x"], 3, None),
        (["a", "b"], ["a", "x", "c"], 2, None),
    ],
)
def test_inserted_at(before, after, reported, expected):
    """The new track is found by comparing the queue before and after."""
    assert _inserted_at(before, after, reported) == expected

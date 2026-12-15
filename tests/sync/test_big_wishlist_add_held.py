"""an automatic sync that would put hundreds of new songs on the wishlist
stops and says so (a Favorite Tracks of 5000 went to a wishlist overnight).
songs already on the wishlist don't count, and a sync you start is never held."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tests.sync.test_issue_1621_empty_pool_fallback import _make_service, _unmatched


class _Db:
    def __init__(self, known):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE wishlist_tracks (spotify_track_id TEXT)")
        self.conn.executemany("INSERT INTO wishlist_tracks VALUES (?)", [(k,) for k in known])

    @contextmanager
    def _get_connection(self):
        yield self.conn


@pytest.fixture
def wishlist(monkeypatch):
    w = MagicMock()
    w.add_spotify_track_to_wishlist.return_value = {"applied": True, "created": True}
    monkeypatch.setattr('core.wishlist_service.get_wishlist_service', lambda: w)
    monkeypatch.setattr('core.wishlist.library_match.find_owned_match', lambda *a, **k: None)
    bell = []
    monkeypatch.setattr('core.runtime_state.add_activity_item', lambda *a, **k: bell.append(a))
    return w, bell


def _run(svc, n, *, user, db):
    import services.sync_service as ss
    token = ss._sync_user_initiated.set(user)
    try:
        return svc._wishlist_unmatched(SimpleNamespace(name="Favorite Tracks", id="tidal-favorites"), _unmatched(n))
    finally:
        ss._sync_user_initiated.reset(token)


def test_an_automatic_sync_of_hundreds_of_new_songs_is_held(wishlist):
    w, bell = wishlist
    w.database = _Db([])
    assert _run(_make_service(), 250, user=False, db=w.database) == 0
    w.add_spotify_track_to_wishlist.assert_not_called()
    assert bell and "would add up to 250 songs" in bell[0][2]


def test_one_you_start_is_never_held_and_known_songs_dont_count(wishlist):
    w, bell = wishlist
    w.database = _Db([])
    assert _run(_make_service(), 250, user=True, db=w.database) == 250
    # a big playlist that's been wishlisted before keeps syncing on its own
    w.add_spotify_track_to_wishlist.reset_mock()
    w.database = _Db([f"sp-track-{i}" for i in range(100)])
    assert _run(_make_service(), 250, user=False, db=w.database) == 250
    assert bell == []

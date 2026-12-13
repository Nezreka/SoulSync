"""The same artist on the watchlist twice, under names that differ only in
case, matches the same iTunes artist. The second id could not be stored
(UNIQUE(profile_id, itunes_artist_id)): it was logged as a database error on
every scan and the artist was still counted as matched."""

from __future__ import annotations

import logging
import types
from unittest.mock import MagicMock

from core.watchlist_scanner import WatchlistScanner
from database.music_database import MusicDatabase


def _ids(db):
    with db._get_connection() as conn:
        return {r[0]: r[1] for r in conn.execute(
            "SELECT artist_name, itunes_artist_id FROM watchlist_artists")}


def test_an_itunes_id_another_watchlist_artist_has_is_left_out_quietly(tmp_path, caplog):
    db = MusicDatabase(str(tmp_path / "music.db"))
    assert db.add_artist_to_watchlist("dz-1", "Some Band", source="deezer")
    assert db.add_artist_to_watchlist("dz-2", "SOME BAND", source="deezer")
    with db._get_connection() as conn:
        first, second = [r[0] for r in conn.execute(
            "SELECT id FROM watchlist_artists ORDER BY id")]

    assert db.update_watchlist_itunes_id(first, "105") is True
    caplog.clear()
    with caplog.at_level(logging.INFO):
        assert db.update_watchlist_itunes_id(second, "105") is False
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert _ids(db) == {"Some Band": "105", "SOME BAND": None}


def test_the_backfill_does_not_count_an_id_that_was_not_stored(monkeypatch):
    scanner = WatchlistScanner.__new__(WatchlistScanner)
    scanner._database = MagicMock()
    scanner.database_path = ':memory:'
    scanner.database.update_watchlist_itunes_id.side_effect = [True, False]
    monkeypatch.setattr("core.watchlist_scanner.time.sleep", lambda *_a: None)
    monkeypatch.setattr(scanner, "_match_to_itunes", lambda name: "105", raising=False)
    artists = [types.SimpleNamespace(id=i, artist_name=n, spotify_artist_id=None,
                                     itunes_artist_id=None, deezer_artist_id=None,
                                     discogs_artist_id=None, musicbrainz_artist_id=None)
               for i, n in ((1, "Some Band"), (2, "SOME BAND"))]

    assert scanner._backfill_missing_ids(artists, "itunes") is True
    assert artists[0].itunes_artist_id == "105"
    assert artists[1].itunes_artist_id is None

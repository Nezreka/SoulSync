"""#3029 (PfannkuchenWolf): approving a corrupt file put the song on the
wishlist under the library's id, the redownload was picked under another
source's. the new file arrived and the wish stayed."""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from core.library2.schema import ensure_library_v2_schema
from core.wishlist import resolution
from tests.lib2_seed import file_track, row_conn


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    from core.wishlist.service import WishlistService
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "library.db"))
    song = tmp_path / "01 - Chitty.flac"
    song.write_bytes(b"AUDIO")
    with closing(row_conn(db.database_path)) as conn, conn:
        ensure_library_v2_schema(conn)
        conn.execute("INSERT INTO lib2_artists(id, name) VALUES(1, 'QUEENDOM')")
        conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title) VALUES(1, 1, 'Chitty')")
        file_track(conn, 7, 1, "Chitty", str(song))
    service = WishlistService(db.database_path)
    monkeypatch.setattr(type(service), "database", property(lambda self: db), raising=False)
    monkeypatch.setattr(resolution, "_profiles_owning_path", lambda *_a, **_k: [1])

    class Shelf:
        path = str(song)

        def wish(self, key, lib2_track_id, profile=1):
            with closing(row_conn(db.database_path)) as conn, conn:
                conn.execute("INSERT INTO wishlist_tracks(spotify_track_id, spotify_data, source_info, profile_id)"
                             " VALUES(?,?,?,?)", (key, json.dumps({"id": key, "name": "Chitty"}),
                                                  json.dumps({"lib2_track_id": lib2_track_id}), profile))

        def arrived(self, its_id, path=None):
            return resolution.check_and_remove_from_wishlist(
                {"source": "deezer", "track_info": {"id": its_id, "name": "Chitty"}},
                wishlist_service=service, database=db, published_path=path or self.path)

        def wishes(self):
            with closing(row_conn(db.database_path)) as conn:
                return {r[0] for r in conn.execute("SELECT spotify_track_id FROM wishlist_tracks")}
    return Shelf()


def test_the_songs_own_wish_goes_with_it(shelf):
    shelf.wish("6RAFJffY5Dv2h0w1WNxzLL::4iJ9B2uDKJzclQo7U9BqS8", 7)
    shelf.wish("another", 77)
    assert shelf.arrived("921568") is True
    assert shelf.wishes() == {"another"}


def test_somebody_elses_wish_stays(shelf):
    shelf.wish("mine", 7, profile=2)
    assert shelf.arrived("921568") is False and shelf.wishes() == {"mine"}


def test_a_file_that_is_no_library_song_clears_nothing(shelf, tmp_path):
    shelf.wish("mine", 7)
    other = tmp_path / "other.flac"
    other.write_bytes(b"AUDIO")
    assert shelf.arrived("921568", str(other)) is False and shelf.wishes() == {"mine"}

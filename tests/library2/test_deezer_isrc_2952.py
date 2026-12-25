"""#2952: Deezer names the isrc on every track it returns, and SoulSync dropped it."""

import sqlite3
from unittest.mock import MagicMock

import pytest

from core import deezer_client as DC
from core.deezer_worker import DeezerWorker
from core.library2.provider_adapters import _normalize_tracklist

TRACK = {"id": 2936678761, "title": "Mystic Light Quest", "isrc": "TWU712404214", "bpm": 0,
         "explicit_lyrics": False, "duration": 207}


@pytest.fixture
def library(imported_conn):
    path = imported_conn.execute("PRAGMA database_list").fetchone()[2]
    aid = imported_conn.execute("INSERT INTO lib2_artists(name, sort_name) VALUES('MSR','MSR')").lastrowid
    al = imported_conn.execute("INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'M')", (aid,)).lastrowid
    tid = imported_conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number) "
                                "VALUES(?, 'Mystic Light Quest', 1)", (al,)).lastrowid
    imported_conn.commit()

    def connect():
        c = sqlite3.connect(path)
        c.row_factory = sqlite3.Row
        return c
    worker = DeezerWorker.__new__(DeezerWorker)
    worker.db = MagicMock()
    worker.db._get_connection = connect
    return worker, connect, aid, tid


@pytest.mark.parametrize("sent, had, stored", [
    ("TWU712404214", None, "TWU712404214"),
    ("TWU712404214", "USABC1234567", "USABC1234567"),   # never over what is there
    ("not an isrc", None, None),
    (None, None, None),
])
def test_the_worker_fills_the_isrc(library, sent, had, stored):
    worker, connect, _aid, tid = library
    with connect() as conn:
        conn.execute("UPDATE lib2_tracks SET isrc=? WHERE id=?", (had, tid))
    worker._update_track(tid, {**TRACK, "isrc": sent}, {**TRACK, "isrc": sent})
    assert (connect().execute("SELECT isrc FROM lib2_tracks WHERE id=?", (tid,)).fetchone()[0] or None) == stored


def test_a_tracklist_carries_it(monkeypatch):
    cache = MagicMock(get_entity=lambda *a, **k: None)
    monkeypatch.setattr(DC, "get_metadata_cache", lambda: cache)
    client = object.__new__(DC.DeezerClient)
    tracks = {"data": [{**TRACK, "track_position": 4, "disk_number": 1, "artist": {"id": 1, "name": "MSR"}},
                       {**TRACK, "id": 2, "isrc": "", "track_position": 5, "artist": {"id": 1, "name": "MSR"}}]}
    monkeypatch.setattr(client, "_api_get", lambda path, params=None: tracks if path.endswith("/tracks") else {
        "id": 9, "title": "M", "release_date": "2026-04-09"}, raising=False)
    entries = _normalize_tracklist(client.get_album_tracks("9"), "deezer")
    assert [e.isrc for e in entries] == ["TWU712404214", None]


PIC = "https://cdn-images.dzcdn.net/images/artist/abc123/1000x1000-000000-80-0-0.jpg"


@pytest.mark.parametrize("data, raw, stored", [
    ({"id": 1, "name": "MSR", "images": [{"url": PIC}]}, None, PIC),
    ({"id": 1, "name": "MSR", "_raw_data": {"picture_xl": PIC}}, None, PIC),
    # the grey silhouette
    ({"id": 1, "name": "MSR", "picture_xl": "https://cdn-images.dzcdn.net/images/artist//1000x1000-000000-80-0-0.jpg"},
     None, None),
])
def test_an_artists_picture_is_found_where_it_is(library, data, raw, stored):
    worker, connect, aid, _tid = library
    worker._update_artist(aid, data)
    assert (connect().execute("SELECT image_url FROM lib2_artists WHERE id=?", (aid,)).fetchone()[0] or None) == stored

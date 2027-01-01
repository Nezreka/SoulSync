"""The artist photo sweep at the end of Cover Art Filler remembered only
artists with no provider IDs; every artist with an MBID that no source had a
photo for was searched again on every pass. With remember_empty_lookups on,
those wait for the recheck time too; one a source failed for does not."""

import sqlite3
from types import SimpleNamespace

from core.metadata import artist_artwork as AA
from core.repair_jobs.empty_lookup_memory import EmptyLookupMemory
from core.repair_jobs.missing_cover_art import MissingCoverArtJob


def _library(path):
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT, image_url TEXT,
                                       musicbrainz_id TEXT, external_ids TEXT);
            CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, primary_artist_id INTEGER, title TEXT);
            CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, title TEXT);
            CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT);
            CREATE TABLE lib2_track_artists (track_id INTEGER, artist_id INTEGER, role TEXT);
            INSERT INTO lib2_artists VALUES (1, 'Nobody Has Them', NULL, 'mbid-one', NULL);
            INSERT INTO lib2_artists VALUES (2, 'Easy To Find', NULL, 'mbid-two', NULL);
            INSERT INTO lib2_albums VALUES (11, 1, 'One'), (12, 2, 'Two');
            INSERT INTO lib2_tracks VALUES (101, 11, 'a'), (102, 12, 'b');
            INSERT INTO lib2_track_files VALUES (1001, 101, '/m/a.flac'), (1002, 102, '/m/b.flac');
        """)


class _DB:
    def __init__(self, path):
        self.path = path

    def _get_connection(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn


def _sweep(db, monkeypatch, asked, health=None, fanart=''):
    def _candidates(name, **kw):
        asked.append(name)
        if name == "Easy To Find":
            return {"photos": [("https://img.example/easy.jpg", "Deezer")], "backgrounds": []}
        if health is not None:
            health.count += 1  # this one failed: throttled, not empty
        return {"photos": [], "backgrounds": []}

    monkeypatch.setattr(AA, "candidates", _candidates)
    monkeypatch.setattr(AA, "fanart_api_key", lambda: fanart)
    job = MissingCoverArtJob()
    job._artist_memory = EmptyLookupMemory.open(db, "missing_cover_art:artist_photo", 7)
    job._artist_health = health or SimpleNamespace(count=0)
    ctx = SimpleNamespace(db=db, check_stop=lambda: False, create_finding=lambda **kw: True,
                          wait_if_paused=lambda: False, update_progress=None, report_progress=None)
    result = SimpleNamespace(findings_created=0, findings_skipped_dedup=0)
    try:
        job._scan_artists(ctx, result)
    finally:
        job._artist_memory.close()
    return result


def test_an_artist_nobody_had_a_photo_for_is_not_searched_again(tmp_path, monkeypatch):
    path = tmp_path / "lib.db"
    _library(path)
    db = _DB(path)
    asked = []
    _sweep(db, monkeypatch, asked)
    assert sorted(asked) == ["Easy To Find", "Nobody Has Them"]

    asked.clear()
    _sweep(db, monkeypatch, asked)
    # the empty one waits for its recheck; the one with a photo is a finding
    # until it is accepted, so it is asked again
    assert asked == ["Easy To Find"]


def test_a_failed_lookup_is_asked_again(tmp_path, monkeypatch):
    path = tmp_path / "lib.db"
    _library(path)
    db = _DB(path)
    asked = []
    _sweep(db, monkeypatch, asked, health=SimpleNamespace(count=0))
    asked.clear()
    _sweep(db, monkeypatch, asked)
    assert sorted(asked) == ["Easy To Find", "Nobody Has Them"]


def test_a_fanart_key_that_came_since_is_one_more_place_to_look(tmp_path, monkeypatch):
    path = tmp_path / "lib.db"
    _library(path)
    db = _DB(path)
    asked = []
    _sweep(db, monkeypatch, asked)
    asked.clear()
    _sweep(db, monkeypatch, asked, fanart="a key")
    assert sorted(asked) == ["Easy To Find", "Nobody Has Them"]
    asked.clear()
    _sweep(db, monkeypatch, asked, fanart="a key")
    assert asked == ["Easy To Find"]

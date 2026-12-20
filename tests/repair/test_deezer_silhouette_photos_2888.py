"""#2888: Deezer answers a photo it doesn't have with a redirect to its grey
silhouette, Cover Art Filler offered that as a verified photo (and for
artists with nothing on disk), and once applied nothing took it back."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from types import SimpleNamespace

from core.library2.native_enrich import clear_placeholder_artist_images
from core.metadata import artist_artwork as AA
from core.repair_jobs.missing_cover_art import MissingCoverArtJob

STAND_IN = ("https://cdn-images.dzcdn.net/images/artist/"
            "d41d8cd98f00b204e9800998ecf8427e/1000x1000-000000-80-0-0.jpg")
SILHOUETTE = ("https://cdn-images.dzcdn.net/images/artist/"
              "5a210280400087b65b8b1682d9321213/1000x1000-000000-80-0-0.jpg")
REAL = ("https://cdn-images.dzcdn.net/images/artist/"
        "4ba3e51864f1f7238d7f87b9e4d5197b/1000x1000-000000-80-0-0.jpg")


class _Resp:
    def __init__(self, payload=None, status_code=200, headers=None):
        self._payload = payload or {}
        self.status_code = status_code
        self.headers = headers or {}

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def _head(url, allow_redirects=False, timeout=0):
    assert allow_redirects is False
    if url == SILHOUETTE:
        return _Resp(status_code=302, headers={"Location": STAND_IN})
    return _Resp(status_code=200)


def test_a_photo_that_redirects_to_the_silhouette_is_no_photo(monkeypatch):
    monkeypatch.setattr(AA.requests, "head", _head)
    monkeypatch.setattr(AA.requests, "get", lambda url, params=None, timeout=0: _Resp(
        {"data": [{"id": 1, "name": "Aurora Sky", "picture_xl": SILHOUETTE}]}))
    assert AA.deezer_photo_by_name("Aurora Sky") == []
    monkeypatch.setattr(AA.requests, "get", lambda url, params=None, timeout=0: _Resp(
        {"data": [{"id": 2, "name": "David Lin", "picture_xl": REAL}]}))
    assert AA.deezer_photo_by_name("David Lin") == [REAL]
    monkeypatch.setattr(AA.requests, "get", lambda url, params=None, timeout=0: _Resp(
        {"picture_xl": SILHOUETTE}))
    assert AA.deezer_photo("1") == []


def test_unknown_is_not_a_placeholder(monkeypatch):
    def _offline(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(AA.requests, "head", _offline)
    assert AA.deezer_placeholder(SILHOUETTE) is False
    assert AA.deezer_redirect_placeholder(SILHOUETTE) is None


def _library(tmp_path):
    path = str(tmp_path / "lib.db")
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT, image_url TEXT,
                musicbrainz_id TEXT, external_ids TEXT NOT NULL DEFAULT '{}',
                art_locked INTEGER DEFAULT 0, updated_at TEXT);
            CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, primary_artist_id INTEGER, title TEXT);
            CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, title TEXT);
            CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT);
            CREATE TABLE lib2_track_artists (track_id INTEGER, artist_id INTEGER, role TEXT);
            -- 1 owns an album on disk, applied the silhouette before
            INSERT INTO lib2_artists (id, name, image_url) VALUES (1, 'Owned Silhouette', '%s');
            -- 2 credited on a song with a file, no photo, deezer id stored
            INSERT INTO lib2_artists (id, name, image_url, external_ids)
                VALUES (2, 'Guest', NULL, '{"deezer": "777"}');
            -- 3 credited only on a song with no file: shows nowhere
            INSERT INTO lib2_artists (id, name, image_url) VALUES (3, 'Stranger', NULL);
            -- 4 owns an album, a real deezer photo
            INSERT INTO lib2_artists (id, name, image_url) VALUES (4, 'Fine', '%s');
            -- 5 owns nothing but an album with no file, no albums to check by
            INSERT INTO lib2_artists (id, name, image_url) VALUES (5, 'Only Name', NULL);
            INSERT INTO lib2_albums VALUES (10, 1, 'Their Album');
            INSERT INTO lib2_tracks VALUES (100, 10, 'One');
            INSERT INTO lib2_track_files VALUES (1000, 100, '/m/one.flac');
            INSERT INTO lib2_albums VALUES (11, 4, 'Fine Album');
            INSERT INTO lib2_tracks VALUES (101, 11, 'Two');
            INSERT INTO lib2_track_files VALUES (1001, 101, '/m/two.flac');
            INSERT INTO lib2_albums VALUES (12, 9, 'Someone Else');
            INSERT INTO lib2_tracks VALUES (102, 12, 'Feat');
            INSERT INTO lib2_track_files VALUES (1002, 102, '/m/feat.flac');
            INSERT INTO lib2_track_artists VALUES (102, 2, 'featured');
            INSERT INTO lib2_tracks VALUES (103, 12, 'No File');
            INSERT INTO lib2_track_artists VALUES (103, 3, 'featured');
            INSERT INTO lib2_track_artists VALUES (102, 5, 'featured');
        """ % (SILHOUETTE, REAL))
        conn.commit()
    return path


def _run(tmp_path, monkeypatch, path, asked):
    def _candidates(name, **kw):
        asked.append((name, kw))
        return {"photos": [("https://img.example/%s.jpg" % name.replace(" ", ""), "Deezer")],
                "backgrounds": []}

    monkeypatch.setattr(AA, "candidates", _candidates)
    monkeypatch.setattr(AA.requests, "head", _head)
    findings = []

    class _DB:
        def _get_connection(self):
            conn = sqlite3.connect(path)
            conn.row_factory = sqlite3.Row
            return conn

    ctx = SimpleNamespace(db=_DB(), check_stop=lambda: False,
                          create_finding=lambda **kw: (findings.append(kw) or True))
    result = SimpleNamespace(findings_created=0, findings_skipped_dedup=0)
    MissingCoverArtJob()._scan_artists(ctx, result)
    return findings


def test_the_scan_looks_only_at_artists_with_music_and_finds_stored_silhouettes(tmp_path, monkeypatch):
    path = _library(tmp_path)
    asked = []
    findings = {f["details"]["artist_name"]: f for f in _run(tmp_path, monkeypatch, path, asked)}

    # the stranger with no file is never looked up
    assert "Stranger" not in [name for name, _ in asked]
    # the stored silhouette is found and replaced; the real photo stays
    assert "Owned Silhouette" in findings and "Fine" not in findings
    # the deezer id comes from external_ids
    assert dict(asked)["Guest"]["deezer_id"] == "777"
    assert findings["Guest"]["details"]["by_name_only"] is False
    # a hit by name alone with nothing to check it against says so
    only = findings["Only Name"]
    assert only["details"]["by_name_only"] is True
    assert "by name only" in only["description"] and "verified" not in only["description"]
    assert "verified" in findings["Owned Silhouette"]["description"]

    # what it learned is remembered, and the sweep takes the silhouette back
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        checks = dict(conn.execute("SELECT url, placeholder FROM artist_photo_checks").fetchall())
        assert checks == {SILHOUETTE: 1, REAL: 0}
        cleared = clear_placeholder_artist_images(conn)
        assert cleared["artist_ids"] == [1]

    # asked once per address: a second run sends no HEAD
    heads = []
    monkeypatch.setattr(AA.requests, "head", lambda *a, **k: heads.append(a) or _head(*a, **k))
    asked.clear()
    findings = []

    class _DB:
        def _get_connection(self):
            conn = sqlite3.connect(path)
            conn.row_factory = sqlite3.Row
            return conn

    MissingCoverArtJob()._scan_artists(
        SimpleNamespace(db=_DB(), check_stop=lambda: False,
                        create_finding=lambda **kw: (findings.append(kw) or True)),
        SimpleNamespace(findings_created=0, findings_skipped_dedup=0))
    assert heads == []
    assert {f["details"]["artist_name"] for f in findings} >= {"Guest", "Only Name"}

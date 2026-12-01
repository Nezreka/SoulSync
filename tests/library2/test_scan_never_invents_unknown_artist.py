"""a library scan that meets a file the catalogue lacks: dead audio stays out,
untagged audio takes its identity from its folders, and nothing becomes a
song by "Unknown Artist". the enrichment workers never search a placeholder
artist either. (Nov 29: two broken Jimi Hendrix files from a 2024 download
came in as Unknown Artist singles, and iTunes matched one to a stranger.)"""
from __future__ import annotations

import os

import pytest

from core.library2 import autolink, media_server_sync, tag_cache

ROOT = os.path.normpath("/music") + os.sep
ROOTS = {ROOT: 0}
HENDRIX = os.path.join(ROOT, "Jimi Hendrix", "Jimi Hendrix - Both Sides of the Sky", "10 - Sweet Angel.flac")


class _Cursor:
    """no file row for anything; the roots table is stubbed below"""

    def execute(self, *_a, **_k):
        return self

    def fetchone(self):
        return None


@pytest.fixture
def adopt(monkeypatch):
    linked = []
    monkeypatch.setattr(autolink, "link_download_into_library_v2", lambda ctx, **kw: linked.append(ctx) or 1)
    monkeypatch.setattr("core.library2.library_roots.load_roots", lambda cur: ROOTS)
    monkeypatch.setattr(media_server_sync.os.path, "isfile", lambda p: True)
    monkeypatch.setattr("core.library2.unmapped_trigger.schedule_unmapped_artist_reconcile", lambda cm: None)

    def run(tags, path=HENDRIX):
        monkeypatch.setattr(tag_cache, "read_tag_snapshot", lambda p: dict(tags))
        return media_server_sync.adopt_scanned_file(_Cursor(), path, None, "folder_watch"), linked

    return run


def test_a_file_that_is_not_audio_stays_out(adopt):
    # 0 bytes, or a flac cut off by a disk error: mutagen can't open it
    adopted, linked = adopt({"error": "Could not read file with Mutagen"})
    assert adopted is False and linked == []


def test_untagged_audio_takes_its_identity_from_its_folders(adopt):
    adopted, linked = adopt({"error": None, "duration_ms": 172000, "title": None, "artist": None})
    assert adopted is True
    info = linked[0]["track_info"]
    assert info["artist"] == "Jimi Hendrix"
    assert info["album"] == "Both Sides of the Sky"
    assert info["name"] == "Sweet Angel" and info["track_number"] == 10


def test_untagged_audio_with_no_artist_folder_stays_out(adopt):
    loose = os.path.join(ROOT, "Some Album", "03 - Song.flac")
    adopted, linked = adopt({"error": None, "duration_ms": 1000}, path=loose)
    assert adopted is False and linked == []


def test_tagged_audio_still_uses_its_tags(adopt, monkeypatch):
    monkeypatch.setattr("core.library.release_identity.read_release_identity", lambda p: (None,))
    adopted, linked = adopt({"error": None, "duration_ms": 1000, "title": "Sweet Angel",
                             "artist": "Jimi Hendrix", "album": "Both Sides of the Sky"})
    assert adopted is True and linked[0]["track_info"]["artist"] == "Jimi Hendrix"


def test_folder_identity_reads_the_common_layouts():
    f = media_server_sync.identity_from_folders
    got = f(os.path.join(ROOT, "Gorillaz", "Gorillaz - 2026 The Mountain", "08 - The Manifesto.flac"), ROOTS)
    assert (got["artist"], got["album"], got["year"], got["name"], got["track_number"]) == (
        "Gorillaz", "The Mountain", "2026", "The Manifesto", 8)
    got = f(os.path.join(ROOT, "Muddy Waters", "Hard Again", "Mannish Boy.flac"), ROOTS)
    assert (got["artist"], got["album"], got["name"]) == ("Muddy Waters", "Hard Again", "Mannish Boy")
    # not under a known root: the last three parts still read Artist/Album/file
    assert f(os.path.join("/elsewhere", "A", "B", "c.flac"), ROOTS)["artist"] == "A"
    assert f(os.path.join("/elsewhere", "c.flac"), ROOTS) == {}


@pytest.mark.parametrize("name", ["Unknown Artist", "[Unknown Artist]", "unknown", " Unknown Artists "])
def test_workers_never_get_a_placeholder_artist(tmp_path, name):
    import sqlite3

    from core.library2.artist_credit_gate import held_from_workers_sql, worker_credit_ready_sql

    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE lib2_artists(id INTEGER PRIMARY KEY, name TEXT, spotify_id TEXT, musicbrainz_id TEXT, external_ids TEXT);"
        "CREATE TABLE lib2_albums(id INTEGER PRIMARY KEY, primary_artist_id INTEGER);"
        "CREATE TABLE lib2_tracks(id INTEGER PRIMARY KEY, album_id INTEGER);")
    conn.execute("INSERT INTO lib2_artists(id, name) VALUES (1, ?), (2, 'Jimi Hendrix')", (name,))
    conn.execute("INSERT INTO lib2_albums VALUES (10, 1), (20, 2)")
    conn.execute("INSERT INTO lib2_tracks VALUES (100, 10), (200, 20)")
    held = [r[0] for r in conn.execute(f"SELECT a.id FROM lib2_artists a WHERE {held_from_workers_sql('a')}")]
    assert held == [1]
    ready = [r[0] for r in conn.execute(f"SELECT e.id FROM lib2_tracks e WHERE {worker_credit_ready_sql('track')}")]
    assert ready == [200]
    ready = [r[0] for r in conn.execute(f"SELECT e.id FROM lib2_albums e WHERE {worker_credit_ready_sql('album')}")]
    assert ready == [20]

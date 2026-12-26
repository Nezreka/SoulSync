"""A rescan of a file nobody touched writes nothing (Dec 2 2026 lock storm).

live, the folder watcher and the Quality Info Backfill rescanned thousands of
untouched files an hour. every one rewrote its tag cache, its quality columns
and its pending finding (the validation's ``checked_at`` always differs), so
every file took the write lock. worse, the file -> finding map was rebuilt
inside that transaction: 7-10 s of json parsing with the lock held. "N
updated" also always equalled "N probed", so the log said nothing.
"""

from __future__ import annotations

import sqlite3
import types

import pytest

from core.library2.schema import ensure_library_v2_schema
from tests.lib2_seed import row_conn

_TAGS = {
    "title": "Song", "artist": "A", "album": "Album", "album_artist": "A",
    "track_number": 1, "disc_number": 1, "year": "2026", "genre": None,
    "has_cover_art": False, "error": None,
}
_QUALITY = types.SimpleNamespace(format="flac", bitrate=900, sample_rate=44100, bit_depth=16)


@pytest.fixture
def scan_env(tmp_path, monkeypatch):
    db_path = str(tmp_path / "lib2.db")
    conn = row_conn(db_path)
    ensure_library_v2_schema(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_findings (
        id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, finding_type TEXT NOT NULL,
        severity TEXT NOT NULL DEFAULT 'info', status TEXT NOT NULL DEFAULT 'pending',
        entity_type TEXT, entity_id TEXT, file_path TEXT, title TEXT NOT NULL, description TEXT,
        details_json TEXT DEFAULT '{}', user_action TEXT, resolved_at TIMESTAMP,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    cur = conn.cursor()
    cur.execute("INSERT INTO lib2_artists(name) VALUES('A')")
    cur.execute("INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'Album')", (cur.lastrowid,))
    cur.execute("INSERT INTO lib2_tracks(album_id, title, track_number) VALUES(?, 'Song', 1)", (cur.lastrowid,))
    cur.execute("INSERT INTO lib2_track_files(track_id, path, is_primary) VALUES(?, '/m/a.flac', 1)",
                (cur.lastrowid,))
    file_id = cur.lastrowid
    conn.commit()
    conn.close()

    audio = tmp_path / "a.flac"
    audio.write_bytes(b"x" * 1234)
    tags = dict(_TAGS)
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path", lambda _p: str(audio))
    monkeypatch.setattr("core.imports.file_ops.probe_audio_quality", lambda _p: _QUALITY)
    monkeypatch.setattr("core.tag_writer.read_file_tags", lambda _p: dict(tags))

    writes = []

    class _DB:
        def _get_connection(self):
            c = sqlite3.connect(db_path)
            c.row_factory = sqlite3.Row
            c.set_trace_callback(lambda sql: writes.append(sql) if sql.lstrip()[:6].upper() in (
                "UPDATE", "INSERT", "DELETE", "BEGIN ") else None)
            return c

    return types.SimpleNamespace(db=_DB(), file_id=file_id, tags=tags, writes=writes, path=db_path)


def _rescan(env):
    from core.library2.scan import rescan_files
    return rescan_files(env.db, file_ids=[env.file_id])


def test_a_second_rescan_of_an_untouched_file_writes_nothing(scan_env):
    first = _rescan(scan_env)
    assert first["updated"] == 1  # the first read filled the row
    _rescan(scan_env)  # its new finding gets its required fields once
    scan_env.writes.clear()
    second = _rescan(scan_env)
    assert second["scanned"] == 1 and second["updated"] == 0, scan_env.writes
    assert scan_env.writes == []  # no write statement, so no write lock


def test_a_retag_between_rescans_is_still_written(scan_env):
    _rescan(scan_env)
    scan_env.tags["title"] = "Song (Remastered)"
    stats = _rescan(scan_env)
    assert stats["updated"] == 1
    conn = row_conn(scan_env.path)
    try:
        row = conn.execute("SELECT tags_json FROM lib2_track_files WHERE id=?", (scan_env.file_id,)).fetchone()
    finally:
        conn.close()
    assert "Song (Remastered)" in row["tags_json"]


def test_a_new_quality_measurement_is_still_written(scan_env, monkeypatch):
    _rescan(scan_env)
    better = types.SimpleNamespace(format="flac", bitrate=1400, sample_rate=96000, bit_depth=24)
    monkeypatch.setattr("core.imports.file_ops.probe_audio_quality", lambda _p: better)
    assert _rescan(scan_env)["updated"] == 1
    conn = row_conn(scan_env.path)
    try:
        row = conn.execute("SELECT bit_depth, sample_rate FROM lib2_track_files WHERE id=?",
                           (scan_env.file_id,)).fetchone()
    finally:
        conn.close()
    assert (row["bit_depth"], row["sample_rate"]) == (24, 96000)


def test_a_pending_retag_finding_is_not_rewritten_when_nothing_changed(scan_env):
    """the file's genre is missing in both, so its finding stands. the second
    rescan sees the same issues: the finding's details are left alone"""
    scan_env.tags["title"] = "Wrong Title"  # a mismatch: a library_retag finding
    _rescan(scan_env)
    conn = row_conn(scan_env.path)
    try:
        before = conn.execute("SELECT id, details_json FROM repair_findings "
                              "WHERE finding_type='library_retag' AND status='pending'").fetchall()
    finally:
        conn.close()
    assert len(before) == 1
    _rescan(scan_env)  # the finding now exists and is current
    scan_env.writes.clear()
    assert _rescan(scan_env)["updated"] == 0
    assert scan_env.writes == []


def test_the_finding_map_is_built_before_the_write_transaction(scan_env, monkeypatch):
    """a changed file still writes, but the map rebuild (every pending
    finding's json) runs before the transaction opens, not inside it"""
    from core.library2 import validation

    _rescan(scan_env)
    real = validation._json_file_links
    seen = []

    def _spy(conn):
        seen.append(conn.in_transaction)
        return real(conn)

    monkeypatch.setattr(validation, "_json_file_links", _spy)
    validation._JSON_LINKS.update(key=None, at=0.0, links={})  # a finding landed: cold map
    scan_env.tags["title"] = "Changed"
    _rescan(scan_env)
    assert seen and seen[0] is False


def test_open_pages_hear_only_about_files_that_changed(scan_env, monkeypatch):
    """every id sent makes open Library pages refetch. the folder watcher and
    the backfill told them about every file they read"""
    from core.library2 import validation

    _rescan(scan_env)
    _rescan(scan_env)
    told = []
    monkeypatch.setattr(validation, "notify_changes", lambda ids=(): told.append(list(ids)))
    _rescan(scan_env)
    assert told == []
    scan_env.tags["title"] = "Changed"
    _rescan(scan_env)
    assert told == [[scan_env.file_id]]


def test_scan_reuses_the_tag_columns_and_skips_empty_isrc_lookup(scan_env, monkeypatch):
    _rescan(scan_env)
    _rescan(scan_env)
    queries = []
    connect = scan_env.db._get_connection

    def traced():
        conn = connect()
        conn.set_trace_callback(lambda sql: queries.append(" ".join(sql.lower().split())))
        return conn

    monkeypatch.setattr(scan_env.db, "_get_connection", traced)
    assert _rescan(scan_env)["updated"] == 0
    assert not any(q.startswith("select tags_json, missing_tags_json, metadata_gaps_json from lib2_track_files")
                   for q in queries)
    assert not any(q.startswith("select track_id from lib2_track_files where id=") and "is_primary=1" in q
                   for q in queries)

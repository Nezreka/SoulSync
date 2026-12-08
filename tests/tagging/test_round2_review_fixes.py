"""Regression tests for Round 2 of scrap/TAGGING_V2_REVIEW.md (Claude's review).

Each test fails without its corresponding fix:
1. Lock a field -> Reorganize move -> edition_retag / retag / lyrics_tags -> value survives.
2. Artist rename swaps inside multi-artist display string AND multi-value ARTISTS tag.
3. Re-tag writes record into unified tag_history so GET /tag-history/batches + undo work end-to-end.
4. tag-history preview/apply reject raw file_path without track_id and ignore client force_locked.
5. Write-through job status route works and _WRITE_JOBS is bounded at MAX_WRITE_JOBS.
"""

from __future__ import annotations

import shutil
import sqlite3

from flask import Flask

from api.library_v2 import register_library_v2_routes
from core import tag_writer as TW
from core.library2 import override_write_through as OWT
from core.library2.track_files import notify_file_moved
from core.metadata import field_locks as FL
from core.metadata import lyrics_tags as LT
from core.metadata import tag_history as TH
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio


def test_r2_fix1_lock_survives_reorganize_and_edition_retag_and_lyrics(tmp_path, monkeypatch):
    db_path = tmp_path / "r2_lock_reorg.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE lib2_track_files (
            id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT,
            file_state TEXT DEFAULT 'active', is_primary INTEGER DEFAULT 1,
            library_key TEXT DEFAULT 'shared', profile_rank INTEGER DEFAULT 0,
            format TEXT DEFAULT 'flac', bitrate INTEGER DEFAULT 1000,
            bit_depth INTEGER DEFAULT 16, sample_rate INTEGER DEFAULT 44100,
            size_bytes INTEGER DEFAULT 1000, owner_profile_id INTEGER
        );
        """
    )
    old_dir = tmp_path / "before_reorg"
    new_dir = tmp_path / "after_reorg"
    old_dir.mkdir()
    new_dir.mkdir()

    orig = make_audio(old_dir, "flac")
    assert TW.write_tag_fields(
        str(orig), {"title": "Song", "label": "My Hand Label", "lyrics": "My Hand Lyrics"}
    )["success"]
    conn.execute("INSERT INTO lib2_track_files (id, track_id, path) VALUES (1, 303, ?)", (str(orig),))

    # Lock 'label' and 'lyrics' before Reorganize.
    FL.lock_field(conn, str(orig), "label", track_id=303, reason="manual")
    FL.lock_field(conn, str(orig), "lyrics", track_id=303, reason="manual")
    conn.commit()

    # Reorganize moves the file and calls notify_file_moved.
    moved = new_dir / "01 - Song.flac"
    shutil.move(str(orig), str(moved))
    conn.execute("UPDATE lib2_track_files SET path = ? WHERE id = 1", (str(moved),))
    notify_file_moved(conn, str(orig), str(moved), track_id=303)
    conn.commit()
    conn.close()

    FL.invalidate()
    monkeypatch.setattr(FL, "_open_conn", lambda: sqlite3.connect(str(db_path)))

    # Edition retag / retag writes with track_id=303 -> locked 'label' survives, 'barcode' writes.
    res = TW.write_tag_fields(
        str(moved), {"label": "New Edition Label", "barcode": "012345678901"}, track_id=303
    )
    assert res["success"] is True
    sym = get_mutagen_symbols()
    assert TF.read(sym.File(str(moved)), sym, "label") == ["My Hand Label"]
    assert TF.read(sym.File(str(moved)), sym, "barcode") == ["012345678901"]

    # Lyrics writer with track_id=303 -> locked 'lyrics' survives even on a brand-new path!
    alt = make_audio(tmp_path, "flac")
    assert TW.write_tag_fields(str(alt), {"lyrics": "Keep These Lyrics"}, force_locked=True)["success"]
    LT.write_lyrics_to_file(str(alt), plain="Overwrite Attempt", write_sidecar=False, track_id=303)
    assert TF.read(sym.File(str(alt)), sym, "lyrics") == ["Keep These Lyrics"]


def test_r2_fix2_artist_rename_swaps_inside_multi_artist_and_artists_tag(tmp_path):
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, artist_id INTEGER, title TEXT);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT);
        """
    )
    f = make_audio(tmp_path, "flac")
    assert TW.write_tag_fields(
        str(f),
        {
            "title": "Take Care",
            "artist": "Drake, Rihanna",
            "artists": ["Drake", "Rihanna"],
            "album_artist": "Drake",
        },
    )["success"]

    conn.execute("INSERT INTO lib2_artists VALUES (1, 'Drake')")
    conn.execute("INSERT INTO lib2_albums VALUES (10, 1, 'Take Care')")
    conn.execute("INSERT INTO lib2_tracks VALUES (100, 10, 1, 'Take Care')")
    conn.execute("INSERT INTO lib2_track_files VALUES (1, 100, ?)", (str(f),))
    conn.commit()

    res = OWT.apply_override_write_through(conn, "artist", 1, {"name": "Aubrey"}, auto_lock=False)
    assert res["applied_files"] == 1

    sym = get_mutagen_symbols()
    audio = sym.File(str(f))
    # Rihanna MUST be preserved in both display artist and multi-value ARTISTS!
    assert TF.read(audio, sym, "artist") == ["Aubrey, Rihanna"]
    assert TF.read(audio, sym, "artists") == ["Aubrey", "Rihanna"]
    assert TF.read(audio, sym, "album_artist") == ["Aubrey"]
    conn.close()


def test_r2_fix3_external_batch_record_integrates_with_tag_history_undo(tmp_path):
    db_path = tmp_path / "r2_unified_undo.db"
    conn = sqlite3.connect(str(db_path))
    f = make_audio(tmp_path, "flac")
    assert TW.write_tag_fields(str(f), {"title": "Before Retag", "label": "Old Label"})["success"]
    assert TW.write_tag_fields(str(f), {"title": "After Retag", "label": "New Label"})["success"]

    bid = TH.record_external_batch(
        conn,
        label="Retag (1 files)",
        changes=[
            (10, str(f), "title", ["Before Retag"], ["After Retag"]),
            (10, str(f), "label", ["Old Label"], ["New Label"]),
        ],
    )
    conn.commit()
    assert bid

    batches = TH.list_tag_batches(conn)
    assert any(b["batch_id"] == bid and b["label"] == "Retag (1 files)" for b in batches)

    undo = TH.undo_tag_batch(conn, bid)
    assert undo["success"] is True
    assert undo["restored_files"] == 1
    sym = get_mutagen_symbols()
    assert TF.read(sym.File(str(f)), sym, "title") == ["Before Retag"]
    assert TF.read(sym.File(str(f)), sym, "label") == ["Old Label"]
    conn.close()


def test_r2_fix4_tag_history_routes_reject_raw_path_and_ignore_force_locked(tmp_path, monkeypatch):
    db_path = tmp_path / "r2_api_hardening.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE lib2_track_files (
            id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT,
            file_state TEXT DEFAULT 'active', is_primary INTEGER DEFAULT 1,
            library_key TEXT DEFAULT 'shared', profile_rank INTEGER DEFAULT 0,
            format TEXT DEFAULT 'flac', bitrate INTEGER DEFAULT 1000,
            bit_depth INTEGER DEFAULT 16, sample_rate INTEGER DEFAULT 44100,
            size_bytes INTEGER DEFAULT 1000, owner_profile_id INTEGER
        );
        """
    )
    f = make_audio(tmp_path, "flac")
    assert TW.write_tag_fields(str(f), {"title": "Locked Title", "mood": "Calm"})["success"]
    conn.execute("INSERT INTO lib2_track_files (id, track_id, path) VALUES (1, 88, ?)", (str(f),))
    FL.lock_field(conn, str(f), "title", track_id=88, reason="manual")
    conn.commit()
    conn.close()

    class _DB:
        def _get_connection(self):
            c = sqlite3.connect(str(db_path))
            c.row_factory = sqlite3.Row
            return c

    FL.invalidate()
    monkeypatch.setattr(FL, "_open_conn", lambda: sqlite3.connect(str(db_path)))

    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: _DB(), config_get=lambda k, d=None: d)
    client = app.test_client()

    # Raw file_path without track_id must be rejected (400).
    r_bad_prev = client.post(
        "/api/library/v2/tag-history/preview",
        json={"files": [{"file_path": str(f), "fields": {"title": "Hacked"}}]},
    )
    assert r_bad_prev.status_code == 400

    r_bad_apply = client.post(
        "/api/library/v2/tag-history/apply",
        json={"files": [{"file_path": str(f), "fields": {"title": "Hacked"}}]},
    )
    assert r_bad_apply.status_code == 400

    # Even if client sends force_locked=True, API ignores it and preserves locked 'title'!
    r_apply = client.post(
        "/api/library/v2/tag-history/apply",
        json={
            "force_locked": True,
            "files": [{"track_id": 88, "fields": {"title": "Attempt Override", "mood": "Bright"}}],
        },
    )
    assert r_apply.status_code == 200
    body = r_apply.get_json()
    assert "title" in body["skipped_locked"]
    sym = get_mutagen_symbols()
    assert TF.read(sym.File(str(f)), sym, "title") == ["Locked Title"]
    assert TF.read(sym.File(str(f)), sym, "mood") == ["Bright"]


def test_r2_fix5_write_jobs_cap_and_status_route(tmp_path):
    db_path = tmp_path / "r2_jobs.db"
    conn = sqlite3.connect(str(db_path))
    conn.close()

    class _DB:
        def _get_connection(self):
            c = sqlite3.connect(str(db_path))
            c.row_factory = sqlite3.Row
            return c

    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: _DB(), config_get=lambda k, d=None: d)
    client = app.test_client()

    # Unknown job id -> 404.
    assert client.get("/api/library/v2/metadata-overrides/write-jobs/does-not-exist").status_code == 404

    # Seed > MAX_WRITE_JOBS finished entries and verify cap is enforced.
    with OWT._WRITE_JOBS_LOCK:
        OWT._WRITE_JOBS.clear()
        OWT._WRITE_JOBS_ORDER.clear()
        for i in range(OWT.MAX_WRITE_JOBS + 15):
            OWT._prune_write_jobs_locked()
            jid = f"job-{i}"
            OWT._WRITE_JOBS[jid] = {"job_id": jid, "status": "completed", "result": None, "error": None}
            OWT._WRITE_JOBS_ORDER.append(jid)
        assert len(OWT._WRITE_JOBS) == OWT.MAX_WRITE_JOBS
        latest_id = OWT._WRITE_JOBS_ORDER[-1]

    r = client.get(f"/api/library/v2/metadata-overrides/write-jobs/{latest_id}")
    assert r.status_code == 200
    assert r.get_json()["job"]["job_id"] == latest_id
    assert r.get_json()["job"]["status"] == "completed"

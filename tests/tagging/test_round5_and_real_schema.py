"""Round 5 review fixes and real production lib2 schema integration tests.

Verifies:
1. tag_health counts repair_findings with status='pending' (the real RepairWorker
   status, never 'open'), includes library_retag findings, and resolves 'lib2:<id>'
   entity_ids for both album-level and track-level findings.
2. Make it perfect with wait_on_yield=True pauses on governor yield, commits its
   checkpoint as 'paused', waits for the governor to clear, and resumes to finish
   all remaining tracks under one batch_id.
3. Make it perfect dry_run preview pages with SQL LIMIT (page_size + 1) instead
   of loading the entire library into Python.
4. make_perfect, override_write_through, and missing_cover_art._scan_artists all
   run cleanly against the real core/library2/schema.py DDL (primary_artist_id,
   lib2_track_artists, no t.artist_id / a.artist_id) and RepairWorker fixes
   missing_artist_art findings while respecting art_locked.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time

import mutagen

from core import tag_writer as TW
from core.library2 import override_write_through as OWT
from core.library2 import schema as LIB2_SCHEMA
from core.metadata import make_perfect as MP
from core.metadata import tag_health as THL
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from core.repair_jobs.missing_cover_art import MissingCoverArtJob
from core.repair_worker import FINDING_TYPE_META, JobContext, RepairWorker
from tests.tagging._harness import make_audio


def _create_real_lib2_db(db_path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = OFF")
    for ddl in (
        LIB2_SCHEMA.LIB2_ARTISTS_DDL,
        LIB2_SCHEMA.LIB2_ALBUMS_DDL,
        LIB2_SCHEMA.LIB2_ALBUM_ARTISTS_DDL,
        LIB2_SCHEMA.LIB2_TRACKS_DDL,
        LIB2_SCHEMA.LIB2_TRACK_ARTISTS_DDL,
        LIB2_SCHEMA.LIB2_TRACK_FILES_DDL,
    ):
        conn.executescript(ddl)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS repair_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            finding_type TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'info',
            status TEXT NOT NULL DEFAULT 'pending',
            entity_type TEXT,
            entity_id TEXT,
            file_path TEXT,
            title TEXT NOT NULL,
            description TEXT,
            details_json TEXT DEFAULT '{}',
            user_action TEXT,
            resolved_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_error TEXT,
            fix_claimed_at TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_rf_open_counts
            ON repair_findings (status, job_id, finding_type, severity);
        CREATE INDEX IF NOT EXISTS idx_rf_entity
            ON repair_findings (entity_type, entity_id);
        """
    )
    conn.commit()
    return conn


def test_tag_health_uses_pending_status_library_retag_and_lib2_entity_ids(tmp_path):
    """Round 5 #1: real RepairWorker._create_finding rows (status='pending',
    entity_id='lib2:...') and library_retag findings lower both library and album
    Tag Health scores; legacy/invalid status='open' rows are ignored."""
    db_path = tmp_path / "real_health.db"
    conn = _create_real_lib2_db(db_path)

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Radiohead')")
    conn.execute(
        "INSERT INTO lib2_albums (id, primary_artist_id, title, image_url) "
        "VALUES (10, 1, 'In Rainbows', 'https://cdn/in-rainbows.jpg')"
    )
    full_tags = {
        "title": "15 Step", "artist": "Radiohead", "album": "In Rainbows", "date": "2007-10-10",
        "isrc": "GBBKS0700001", "musicbrainz_trackid": "mb-1",
        "synced_lyrics": "[00:01.00]How come I end up", "replaygain_track_gain": "-7.0 dB",
        "bpm": "188", "key": "8A", "has_picture": True,
    }
    conn.execute("INSERT INTO lib2_tracks (id, album_id, title) VALUES (100, 10, '15 Step')")
    conn.execute(
        "INSERT INTO lib2_track_files (id, track_id, path, tags_json, is_primary) "
        "VALUES (1, 100, '/music/15step.flac', ?, 1)",
        (json.dumps(full_tags),),
    )
    conn.commit()
    conn.close()

    # Seed through the real RepairWorker._create_finding writer.
    class _DB:
        def _get_connection(self):
            c = sqlite3.connect(str(db_path))
            c.row_factory = sqlite3.Row
            return c

    worker = RepairWorker.__new__(RepairWorker)
    worker.db = _DB()
    assert worker._create_finding(
        job_id="library_retag",
        finding_type="library_retag",
        severity="info",
        entity_type="track",
        entity_id="lib2:100",
        file_path="/music/15step.flac",
        title="Out of sync tags",
        description="File tags differ from catalogue",
    )
    assert worker._create_finding(
        job_id="missing_cover_art",
        finding_type="missing_cover_art",
        severity="info",
        entity_type="album",
        entity_id="lib2:10",
        file_path=None,
        title="Missing cover",
        description="No embedded art",
    )

    conn = sqlite3.connect(str(db_path))
    THL.invalidate_tag_health_cache()
    health = THL.library_tag_health(conn, use_cache=False)
    assert health["score"] < 100
    assert health["open_issue_count"] == 2
    job_ids = {c["job_id"] for c in health["categories"]}
    assert "library_retag" in job_ids
    assert "missing_cover_art" in job_ids

    alb = THL.album_tag_health(conn, 10)
    assert alb["score"] < 100
    assert "library_retag" in alb["open_findings"]
    assert "missing_cover_art" in alb["open_findings"]

    # Resolved findings should bring score back to 100, and bogus status='open' rows are ignored.
    conn.execute("UPDATE repair_findings SET status = 'resolved'")
    conn.execute(
        "INSERT INTO repair_findings (job_id, finding_type, severity, status, entity_type, entity_id, title) "
        "VALUES ('missing_lyrics', 'missing_lyrics', 'info', 'open', 'album', 'lib2:10', 'Old open')"
    )
    conn.commit()
    health_clean = THL.library_tag_health(conn, use_cache=False)
    assert health_clean["score"] == 100
    assert health_clean["open_issue_count"] == 0
    conn.close()


def test_make_it_perfect_waits_on_governor_and_resumes_to_completion(tmp_path):
    """Round 5 #2: when governor yields on track 3 and clears shortly after,
    wait_on_yield=True checkpoints 'paused', waits, resumes, and finishes all 5 tracks."""
    db_path = tmp_path / "governor_resume.db"
    conn = _create_real_lib2_db(db_path)

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Boards of Canada')")
    conn.execute(
        "INSERT INTO lib2_albums (id, primary_artist_id, title, release_date, year, label) "
        "VALUES (1, 1, 'Geogaddi', '2002-02-18', 2002, 'Warp')"
    )
    files = []
    for idx in range(1, 6):
        sub = tmp_path / f"t{idx}"
        sub.mkdir()
        f = make_audio(sub, "flac")
        assert TW.write_tag_fields(str(f), {"title": f"Old {idx}"})["success"]
        files.append(f)
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title) VALUES (?, 1, ?)",
            (idx, f"Track {idx}"),
        )
        conn.execute(
            "INSERT INTO lib2_track_files (id, track_id, path, is_primary) VALUES (?, ?, ?, 1)",
            (idx, idx, str(f)),
        )
    conn.commit()
    conn.close()

    paused_seen = threading.Event()
    governor_busy = {"busy": False, "calls": 0, "saw_paused_in_db": False}

    def _should_yield() -> bool:
        governor_busy["calls"] += 1
        # Trigger yield right before track 3 (3rd track check).
        if governor_busy["calls"] == 3:
            governor_busy["busy"] = True
        return governor_busy["busy"]

    def _release_governor():
        # Wait until the worker commits status='paused' to lib2_perfect_runs, then clear.
        for _ in range(200):
            c = sqlite3.connect(str(db_path))
            try:
                has_tbl = c.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_perfect_runs'"
                ).fetchone()
                if has_tbl:
                    r = c.execute("SELECT status, processed_tracks FROM lib2_perfect_runs LIMIT 1").fetchone()
                    if r and r[0] == "paused":
                        governor_busy["saw_paused_in_db"] = True
                        paused_seen.set()
                        governor_busy["busy"] = False
                        return
            finally:
                c.close()
            time.sleep(0.01)
        governor_busy["busy"] = False

    releaser = threading.Thread(target=_release_governor, daemon=True)
    releaser.start()

    run_conn = sqlite3.connect(str(db_path))
    res = MP.run_make_it_perfect(
        run_conn,
        "album",
        1,
        dry_run=False,
        should_yield=_should_yield,
        wait_on_yield=True,
        yield_poll_seconds=0.01,
        chunk_size=10,
    )
    run_conn.close()
    releaser.join(timeout=5.0)

    assert governor_busy["saw_paused_in_db"] is True
    assert res["success"] is True
    assert res["status"] == "completed"
    assert res["processed_tracks"] == 5
    assert res["updated_files"] == 5
    assert res["batch_id"] is not None

    sym = get_mutagen_symbols()
    for idx, f in enumerate(files, start=1):
        assert TF.read(mutagen.File(str(f)), sym, "title") == [f"Track {idx}"]


def test_make_it_perfect_preview_uses_sql_limit(tmp_path):
    """Round 5 #3: preview page queries SQL with LIMIT (page_size + 1) rather than
    fetching all rows into Python."""
    db_path = tmp_path / "preview_limit.db"
    conn = _create_real_lib2_db(db_path)

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Autechre')")
    conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title) VALUES (1, 1, 'Amber')")
    for idx in range(1, 8):
        sub = tmp_path / f"p{idx}"
        sub.mkdir()
        f = make_audio(sub, "flac")
        assert TW.write_tag_fields(str(f), {"title": f"Old {idx}"})["success"]
        conn.execute("INSERT INTO lib2_tracks (id, album_id, title) VALUES (?, 1, ?)", (idx, f"New {idx}"))
        conn.execute(
            "INSERT INTO lib2_track_files (id, track_id, path, is_primary) VALUES (?, ?, ?, 1)",
            (idx, idx, str(f)),
        )
    conn.commit()

    traced_sql = []
    conn.set_trace_callback(traced_sql.append)
    page1 = MP.run_make_it_perfect(conn, "library", dry_run=True, preview_limit=2, after_track_id=0)
    conn.set_trace_callback(None)

    assert page1["success"] is True
    assert page1["total_tracks"] == 7
    assert page1["returned_tracks"] == 2
    assert page1["has_more"] is True
    assert page1["next_after_track_id"] == 2
    assert any("LIMIT 3" in sql for sql in traced_sql), f"Expected SQL LIMIT 3, saw: {traced_sql}"

    page2 = MP.run_make_it_perfect(
        conn, "library", dry_run=True, preview_limit=10, after_track_id=page1["next_after_track_id"]
    )
    assert page2["returned_tracks"] == 5
    assert page2["has_more"] is False
    conn.close()


def test_real_schema_artist_rename_and_make_it_perfect_artist_scope(tmp_path):
    """Real core/library2/schema.py integration: lib2_albums.primary_artist_id +
    lib2_track_artists (no t.artist_id or a.artist_id columns)."""
    db_path = tmp_path / "real_schema_artist.db"
    conn = _create_real_lib2_db(db_path)

    sub_own = tmp_path / "own"
    sub_guest = tmp_path / "guest"
    sub_own.mkdir()
    sub_guest.mkdir()
    f_own = make_audio(sub_own, "flac")
    f_guest = make_audio(sub_guest, "flac")
    assert TW.write_tag_fields(
        str(f_own),
        {"title": "Hotline Bling", "artist": "Drake", "album_artist": "Drake", "artists": ["Drake"]},
    )["success"]
    assert TW.write_tag_fields(
        str(f_guest),
        {
            "title": "Work",
            "artist": "Rihanna feat. Drake",
            "album_artist": "Rihanna",
            "artists": ["Rihanna", "Drake"],
        },
    )["success"]

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Drake')")
    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (2, 'Rihanna')")
    conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title) VALUES (10, 1, 'Views')")
    conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title) VALUES (20, 2, 'ANTI')")
    conn.execute("INSERT INTO lib2_tracks (id, album_id, title) VALUES (101, 10, 'Hotline Bling')")
    conn.execute("INSERT INTO lib2_tracks (id, album_id, title, track_artist) VALUES (201, 20, 'Work', 'Rihanna feat. Drake')")
    conn.execute("INSERT INTO lib2_track_artists (track_id, artist_id, role, position) VALUES (201, 2, 'primary', 0)")
    conn.execute("INSERT INTO lib2_track_artists (track_id, artist_id, role, position) VALUES (201, 1, 'featured', 1)")
    conn.execute("INSERT INTO lib2_track_files (id, track_id, path, is_primary) VALUES (1, 101, ?, 1)", (str(f_own),))
    conn.execute("INSERT INTO lib2_track_files (id, track_id, path, is_primary) VALUES (2, 201, ?, 1)", (str(f_guest),))
    conn.commit()

    # 1. Artist rename write-through on real schema: own album gets both artist & album_artist;
    # guest track on Rihanna's album swaps Drake inside artist & ARTISTS and leaves album_artist='Rihanna'!
    res = OWT.apply_override_write_through(conn, "artist", 1, {"name": "Aubrey"}, auto_lock=False)
    conn.commit()
    assert res["errors"] == []
    assert res["applied_files"] == 2

    sym = get_mutagen_symbols()
    assert TF.read(mutagen.File(str(f_own)), sym, "artist") == ["Aubrey"]
    assert TF.read(mutagen.File(str(f_own)), sym, "album_artist") == ["Aubrey"]
    assert TF.read(mutagen.File(str(f_guest)), sym, "artist") == ["Rihanna feat. Aubrey"]
    assert TF.read(mutagen.File(str(f_guest)), sym, "artists") == ["Rihanna", "Aubrey"]
    assert TF.read(mutagen.File(str(f_guest)), sym, "album_artist") == ["Rihanna"]

    # 2. Make it perfect artist scope works on real schema too (finds both tracks).
    dry = MP.run_make_it_perfect(conn, "artist", 1, dry_run=True)
    assert dry["success"] is True
    assert dry["total_tracks"] == 2
    conn.close()


def test_phase12_missing_artist_art_scan_and_fix_on_real_schema(tmp_path, monkeypatch):
    """Phase 12 on real schema: _scan_artists reads lib2_albums.primary_artist_id,
    creates missing_artist_art findings, and RepairWorker fixes them (respecting art_locked)."""
    db_path = tmp_path / "real_phase12.db"
    conn = _create_real_lib2_db(db_path)
    conn.execute("INSERT INTO lib2_artists (id, name, image_url, art_locked) VALUES (1, 'Nujabes', NULL, 0)")
    conn.execute("INSERT INTO lib2_artists (id, name, image_url, art_locked) VALUES (2, 'Locked Artist', NULL, 1)")
    conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title) VALUES (10, 1, 'Modal Soul')")
    # only an artist with music on disk is looked up (#2888)
    conn.execute("INSERT INTO lib2_tracks (id, album_id, title) VALUES (100, 10, 'Feather')")
    conn.execute("INSERT INTO lib2_track_files (id, track_id, path, is_primary) "
                 "VALUES (1000, 100, '/m/feather.flac', 1)")
    conn.execute("INSERT INTO lib2_artists (id, name, image_url, art_locked) VALUES (3, 'No Files', NULL, 0)")
    conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title) VALUES (11, 3, 'Never Downloaded')")
    conn.commit()
    conn.close()

    assert "missing_artist_art" in FINDING_TYPE_META

    class _DB:
        def _get_connection(self):
            c = sqlite3.connect(str(db_path))
            c.row_factory = sqlite3.Row
            return c

    seen_expected_albums = {}

    def _fake_candidates(name, **kwargs):
        seen_expected_albums[name] = list(kwargs.get("expected_albums") or [])
        return {"photos": [("https://cdn.example/nujabes.jpg", "Deezer")]}

    monkeypatch.setattr("core.metadata.artist_artwork.candidates", _fake_candidates)

    created = []
    ctx = JobContext(
        db=_DB(),
        transfer_folder=str(tmp_path),
        config_manager=None,
        create_finding=lambda **kw: (created.append(kw), True)[1],
    )
    from core.repair_worker import JobResult
    job = MissingCoverArtJob()
    job._scan_artists(ctx, JobResult())

    assert seen_expected_albums["Nujabes"] == ["Modal Soul"]
    assert "No Files" not in seen_expected_albums
    assert any(c["finding_type"] == "missing_artist_art" and c["entity_id"] == "lib2:1" for c in created)

    # Fix handler is registered and applies photo to unlocked artist, while respecting art_locked=1.
    worker = RepairWorker.__new__(RepairWorker)
    worker.db = _DB()
    handlers = worker._fix_handlers()
    assert "missing_artist_art" in handlers

    fix_ok = handlers["missing_artist_art"](
        "artist",
        "lib2:1",
        None,
        {"artist_id": 1, "found_artist_url": "https://cdn.example/nujabes.jpg"},
    )
    assert fix_ok["success"] is True

    fix_locked = handlers["missing_artist_art"](
        "artist",
        "lib2:2",
        None,
        {"artist_id": 2, "found_artist_url": "https://cdn.example/locked.jpg"},
    )
    assert fix_locked["success"] is True
    assert fix_locked["action"] == "kept_chosen_artist_art"

    verify = sqlite3.connect(str(db_path))
    assert verify.execute("SELECT image_url FROM lib2_artists WHERE id = 1").fetchone()[0] == "https://cdn.example/nujabes.jpg"
    assert verify.execute("SELECT image_url FROM lib2_artists WHERE id = 2").fetchone()[0] is None
    verify.close()


def test_artist_write_through_reaches_files_through_the_indexes(tmp_path):
    """an artist rename scanned every file in the library to find one artist's:
    2-8 s on a 358k-track library. on the real schema it goes through the
    credit and album indexes, never a scan of lib2_track_files."""
    import core.library2.override_write_through as W

    conn = _create_real_lib2_db(tmp_path / "plan.db")
    cte, from_sql, n = W._artist_candidates(conn)
    assert n == 3 and from_sql.startswith("cand CROSS JOIN")
    te, ts, ae, as_, has_albums = W._artist_membership_exprs(conn)
    plan = conn.execute(
        f"EXPLAIN QUERY PLAN {cte}SELECT tf.track_id FROM {from_sql} "
        f"LEFT JOIN lib2_albums a ON a.id = t.album_id "
        f"WHERE ({te} OR {ae}) AND tf.path IS NOT NULL",
        [7] * (n + len(ts) + len(as_)),
    ).fetchall()
    details = " | ".join(str(r[-1]) for r in plan)
    assert "SCAN tf" not in details, details

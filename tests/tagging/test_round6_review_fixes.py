"""Round 6 review fixes:
1. Interrupted Make it perfect runs (left 'running' or 'paused' in lib2_perfect_runs
   across a server restart) are picked up on startup and resumed through the governor
   until completion, without double-launching already-active runs.
2. Library Tag Health score follows the share of the library affected:
   penalty per category = min(40, 100 * fraction * weight), so ~7.7% out of sync
   at weight 2 costs ~15 points (score 85, Grade B).
"""

from __future__ import annotations

import sqlite3
import time

import mutagen

from core import tag_writer as TW
from core.library2 import schema as LIB2_SCHEMA
from core.metadata import make_perfect as MP
from core.metadata import tag_health as THL
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio


def _make_lib2_db(db_path) -> sqlite3.Connection:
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
            status TEXT NOT NULL DEFAULT 'pending',
            entity_type TEXT,
            entity_id TEXT
        );
        """
    )
    MP.ensure_perfect_runs_schema(conn.cursor())
    conn.commit()
    return conn


def test_startup_resumes_interrupted_running_and_paused_perfect_runs(tmp_path):
    """Round 6 #1: a Make it perfect row left 'running' (or 'paused') by a restart
    gets picked up at startup, yields through the governor, and finishes all tracks."""
    db_path = tmp_path / "restart_resume.db"
    conn = _make_lib2_db(db_path)

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Four Tet')")
    conn.execute(
        "INSERT INTO lib2_albums (id, primary_artist_id, title, release_date, year, label) "
        "VALUES (1, 1, 'Rounds', '2003-05-05', 2003, 'Domino')"
    )
    files = []
    for idx in range(1, 5):
        sub = tmp_path / f"t{idx}"
        sub.mkdir()
        f = make_audio(sub, "flac")
        assert TW.write_tag_fields(str(f), {"title": f"Stale {idx}"})["success"]
        files.append(f)
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title) VALUES (?, 1, ?)",
            (idx, f"Fresh {idx}"),
        )
        conn.execute(
            "INSERT INTO lib2_track_files (id, track_id, path, is_primary) VALUES (?, ?, ?, 1)",
            (idx, idx, str(f)),
        )

    # Simulate track 1 already processed before the server died mid-run ('running' at last_track_id=1).
    assert TW.write_tag_fields(str(files[0]), {"title": "Fresh 1"})["success"]
    conn.execute(
        """
        INSERT INTO lib2_perfect_runs
            (run_id, scope, entity_id, status, total_tracks, processed_tracks,
             updated_files, skipped_locked, last_track_id)
        VALUES ('interrupted-run-1', 'album', 1, 'running', 4, 1, 1, 0, 1)
        """
    )
    conn.commit()
    conn.close()

    MP.reset_shutdown_event()
    governor_checks = {"count": 0}

    def _should_yield() -> bool:
        governor_checks["count"] += 1
        return False

    scheduled = MP.resume_interrupted_perfect_runs(
        lambda: sqlite3.connect(str(db_path)),
        resolve_path=lambda p: p,
        should_yield=_should_yield,
        yield_poll_seconds=0.01,
        background=True,
    )
    assert scheduled == ["interrupted-run-1"]

    # Wait for the background recovery thread to finish the remaining 3 tracks.
    row = None
    for _ in range(200):
        c = sqlite3.connect(str(db_path))
        try:
            row = c.execute(
                "SELECT status, processed_tracks, updated_files, last_track_id, batch_id "
                "FROM lib2_perfect_runs WHERE run_id = 'interrupted-run-1'"
            ).fetchone()
        finally:
            c.close()
        if row and row[0] == "completed":
            break
        time.sleep(0.02)

    assert row is not None
    assert row[0] == "completed"
    assert row[1] == 4
    assert row[2] == 4
    assert row[3] == 4
    assert row[4] is not None
    assert governor_checks["count"] >= 3

    sym = get_mutagen_symbols()
    for idx, f in enumerate(files, start=1):
        assert TF.read(mutagen.File(str(f)), sym, "title") == [f"Fresh {idx}"]

    # Re-running startup recovery when nothing is left running/paused is a no-op.
    assert MP.resume_interrupted_perfect_runs(
        lambda: sqlite3.connect(str(db_path)),
        resolve_path=lambda p: p,
        background=False,
    ) == []


def test_startup_recovery_skips_already_active_run(tmp_path):
    """Startup recovery must never double-launch a run already active in-process."""
    db_path = tmp_path / "active_skip.db"
    conn = _make_lib2_db(db_path)
    conn.execute(
        """
        INSERT INTO lib2_perfect_runs
            (run_id, scope, entity_id, status, total_tracks, processed_tracks,
             updated_files, skipped_locked, last_track_id)
        VALUES ('live-run', 'library', NULL, 'paused', 10, 2, 2, 0, 2)
        """
    )
    conn.commit()
    conn.close()

    assert MP.acquire_perfect_run_slot("live-run", "library", None) is None
    try:
        scheduled = MP.resume_interrupted_perfect_runs(
            lambda: sqlite3.connect(str(db_path)),
            resolve_path=lambda p: p,
            background=False,
        )
        assert scheduled == []
    finally:
        MP.release_perfect_run_slot("live-run")


def test_tag_health_score_curve_reflects_affected_share(tmp_path):
    """Round 6 #2: penalty = min(40, 100 * fraction * weight).
    7.7% out-of-sync files (1 in 13) at weight 2.0 costs ~15 points -> 85 (B).
    A single huge category is capped at 40 points so it never zeroes out the score alone."""
    db_path = tmp_path / "score_curve.db"
    conn = _make_lib2_db(db_path)

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Artist')")
    conn.executemany(
        "INSERT INTO lib2_albums (id, primary_artist_id, title) VALUES (?, 1, ?)",
        [(i, f"Album {i}") for i in range(1, 101)],
    )
    conn.executemany(
        "INSERT INTO lib2_tracks (id, album_id, title) VALUES (?, ?, ?)",
        [(i, ((i - 1) % 100) + 1, f"Track {i}") for i in range(1, 1001)],
    )
    # 77 / 1000 = 7.7% out of sync (library_retag weight = 2.0) -> penalty = 15.4 -> score 85, grade B.
    conn.executemany(
        "INSERT INTO repair_findings (job_id, status, entity_type, entity_id) VALUES ('library_retag', 'pending', 'track', ?)",
        [(f"lib2:{i}",) for i in range(1, 78)],
    )
    conn.commit()

    THL.invalidate_tag_health_cache()
    h = THL.library_tag_health(conn, use_cache=False)
    assert h["score"] == 85
    assert h["grade"] == "B"
    assert h["badge"] == "good"

    # Now add 50% missing cover art (50 / 100 albums at weight 3.0 -> raw 150, capped at 40).
    # Total penalty = 15.4 + 40.0 = 55.4 -> score 45 (F).
    conn.executemany(
        "INSERT INTO repair_findings (job_id, status, entity_type, entity_id) VALUES ('missing_cover_art', 'pending', 'album', ?)",
        [(f"lib2:{i}",) for i in range(1, 51)],
    )
    conn.commit()
    h2 = THL.library_tag_health(conn, use_cache=False)
    assert h2["score"] == 45
    assert h2["grade"] == "F"

    # Clear library_retag; only 50% missing cover art remains -> penalty capped at 40 -> score 60 (D).
    conn.execute("DELETE FROM repair_findings WHERE job_id = 'library_retag'")
    conn.commit()
    h3 = THL.library_tag_health(conn, use_cache=False)
    assert h3["score"] == 60
    assert h3["grade"] == "D"
    conn.close()

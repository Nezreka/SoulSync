"""Round 7 tests: stopping Make it perfect runs permanently (status='stopped').

- POST /api/library/v2/make-it-perfect/runs/<run_id>/stop marks a run 'stopped'
  (not 'paused') and wakes any active worker immediately.
- Stopped runs are never picked up by list_interrupted_perfect_runs,
  get_active_library_run, or resume_interrupted_perfect_runs on server restart.
"""

from __future__ import annotations

import sqlite3
import threading
import time

import mutagen
from flask import Flask

from api.library_v2 import register_library_v2_routes
from core import tag_writer as TW
from core.library2 import schema as LIB2_SCHEMA
from core.metadata import make_perfect as MP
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


def test_stopped_run_is_not_resumed_at_startup(tmp_path):
    """A run stopped by the user (status='stopped') must never be resumed on restart,
    while a genuinely interrupted 'paused' run still resumes to completion."""
    db_path = tmp_path / "stopped_no_resume.db"
    conn = _make_lib2_db(db_path)

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Boards of Canada')")
    conn.execute(
        "INSERT INTO lib2_albums (id, primary_artist_id, title, release_date, year, label) "
        "VALUES (1, 1, 'Geogaddi', '2002-02-18', 2002, 'Warp')"
    )
    conn.execute(
        "INSERT INTO lib2_albums (id, primary_artist_id, title, release_date, year, label) "
        "VALUES (2, 1, 'Campfire Headphase', '2005-10-17', 2005, 'Warp')"
    )

    stopped_files = []
    for idx in (1, 2):
        sub = tmp_path / f"stopped_{idx}"
        sub.mkdir()
        f = make_audio(sub, "flac")
        assert TW.write_tag_fields(str(f), {"title": f"Stale Stopped {idx}"})["success"]
        stopped_files.append(f)
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title) VALUES (?, 1, ?)",
            (idx, f"Fresh Stopped {idx}"),
        )
        conn.execute(
            "INSERT INTO lib2_track_files (id, track_id, path, is_primary) VALUES (?, ?, ?, 1)",
            (idx, idx, str(f)),
        )

    paused_files = []
    for idx in (3, 4):
        sub = tmp_path / f"paused_{idx}"
        sub.mkdir()
        f = make_audio(sub, "flac")
        assert TW.write_tag_fields(str(f), {"title": f"Stale Paused {idx}"})["success"]
        paused_files.append(f)
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title) VALUES (?, 2, ?)",
            (idx, f"Fresh Paused {idx}"),
        )
        conn.execute(
            "INSERT INTO lib2_track_files (id, track_id, path, is_primary) VALUES (?, ?, ?, 1)",
            (idx, idx, str(f)),
        )

    # Seed one stopped album run, one stopped library run, and one paused album run.
    conn.execute(
        """
        INSERT INTO lib2_perfect_runs
            (run_id, scope, entity_id, status, total_tracks, processed_tracks,
             updated_files, skipped_locked, last_track_id)
        VALUES
            ('stopped-album', 'album', 1, 'stopped', 2, 1, 1, 0, 1),
            ('stopped-lib', 'library', NULL, 'stopped', 4, 1, 1, 0, 1),
            ('paused-album', 'album', 2, 'paused', 2, 1, 1, 0, 3)
        """
    )
    conn.commit()

    # Stopped runs must be invisible to startup recovery and active library run reattach.
    interrupted_ids = [r["run_id"] for r in MP.list_interrupted_perfect_runs(conn)]
    assert interrupted_ids == ["paused-album"]
    assert MP.get_active_library_run(conn) is None
    conn.close()

    MP.reset_shutdown_event()
    scheduled = MP.resume_interrupted_perfect_runs(
        lambda: sqlite3.connect(str(db_path)),
        resolve_path=lambda p: p,
        should_yield=lambda: False,
        yield_poll_seconds=0.01,
        background=False,
    )
    assert scheduled == ["paused-album"]

    check = sqlite3.connect(str(db_path))
    try:
        stopped_row = check.execute(
            "SELECT status, processed_tracks, last_track_id FROM lib2_perfect_runs WHERE run_id = 'stopped-album'"
        ).fetchone()
        paused_row = check.execute(
            "SELECT status, processed_tracks, last_track_id FROM lib2_perfect_runs WHERE run_id = 'paused-album'"
        ).fetchone()
    finally:
        check.close()

    assert stopped_row == ("stopped", 1, 1)
    assert paused_row == ("completed", 2, 4)

    sym = get_mutagen_symbols()
    # Track 2 of the stopped album must stay untouched.
    assert TF.read(mutagen.File(str(stopped_files[1])), sym, "title") == ["Stale Stopped 2"]
    # Track 4 of the paused album was resumed and updated.
    assert TF.read(mutagen.File(str(paused_files[1])), sym, "title") == ["Fresh Paused 4"]


def test_stop_during_governor_wait_wakes_immediately_and_persists_stopped(tmp_path):
    """Stopping a run while it is waiting on the governor wakes the worker immediately
    and checkpoints status='stopped' (never 'paused')."""
    db_path = tmp_path / "stop_governor.db"
    conn = _make_lib2_db(db_path)

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Burial')")
    conn.execute(
        "INSERT INTO lib2_albums (id, primary_artist_id, title, release_date, year, label) "
        "VALUES (1, 1, 'Untrue', '2007-11-05', 2007, 'Hyperdub')"
    )
    files = []
    for idx in (1, 2, 3):
        sub = tmp_path / f"g_{idx}"
        sub.mkdir()
        f = make_audio(sub, "flac")
        assert TW.write_tag_fields(str(f), {"title": f"Old {idx}"})["success"]
        files.append(f)
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title) VALUES (?, 1, ?)",
            (idx, f"New {idx}"),
        )
        conn.execute(
            "INSERT INTO lib2_track_files (id, track_id, path, is_primary) VALUES (?, ?, ?, 1)",
            (idx, idx, str(f)),
        )
    conn.commit()
    conn.close()

    entered_wait = threading.Event()
    calls = {"n": 0}

    def _yield_after_first() -> bool:
        calls["n"] += 1
        if calls["n"] >= 2:
            entered_wait.set()
            return True
        return False

    run_id = "gov-wait-stop"
    result_box: dict = {}

    def _worker() -> None:
        c = sqlite3.connect(str(db_path))
        try:
            result_box["res"] = MP.run_make_it_perfect(
                c,
                "album",
                1,
                run_id=run_id,
                resolve_path=lambda p: p,
                should_yield=_yield_after_first,
                wait_on_yield=True,
                yield_poll_seconds=30.0,
            )
        finally:
            c.close()

    assert MP.acquire_perfect_run_slot(run_id, "album", 1) is None
    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    try:
        assert entered_wait.wait(timeout=5.0), "worker never reached governor wait"
        t0 = time.monotonic()
        stop_conn = sqlite3.connect(str(db_path))
        try:
            stop_res = MP.stop_perfect_run(stop_conn, run_id)
        finally:
            stop_conn.close()
        assert stop_res["success"] is True
        assert stop_res["run"]["status"] == "stopped"

        t.join(timeout=3.0)
        elapsed = time.monotonic() - t0
        assert not t.is_alive(), "worker did not exit promptly after stop"
        assert elapsed < 2.0
    finally:
        MP.release_perfect_run_slot(run_id)

    assert result_box["res"]["status"] == "stopped"
    assert result_box["res"]["processed_tracks"] == 1

    verify = sqlite3.connect(str(db_path))
    try:
        row = verify.execute(
            "SELECT status, processed_tracks FROM lib2_perfect_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        assert row == ("stopped", 1)
        assert MP.list_interrupted_perfect_runs(verify) == []
    finally:
        verify.close()

    sym = get_mutagen_symbols()
    assert TF.read(mutagen.File(str(files[0])), sym, "title") == ["New 1"]
    assert TF.read(mutagen.File(str(files[1])), sym, "title") == ["Old 2"]


def test_stop_route_endpoint_stops_run_and_handles_missing(tmp_path, monkeypatch):
    """POST /api/library/v2/make-it-perfect/runs/<id>/stop stops an active run,
    returns 404 for unknown ids, and clears active_run from /tag-health."""
    db_path = tmp_path / "route_stop.db"
    conn = _make_lib2_db(db_path)

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Autechre')")
    conn.execute(
        "INSERT INTO lib2_albums (id, primary_artist_id, title, release_date, year, label) "
        "VALUES (1, 1, 'Amber', '1994-11-07', 1994, 'Warp')"
    )
    for idx in (1, 2):
        sub = tmp_path / f"r_{idx}"
        sub.mkdir()
        f = make_audio(sub, "flac")
        assert TW.write_tag_fields(str(f), {"title": f"Old {idx}"})["success"]
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title) VALUES (?, 1, ?)",
            (idx, f"New {idx}"),
        )
        conn.execute(
            "INSERT INTO lib2_track_files (id, track_id, path, is_primary) VALUES (?, ?, ?, 1)",
            (idx, idx, str(f)),
        )
    conn.commit()
    conn.close()

    # Hold the background run paused on the governor so our Stop HTTP request hits it mid-flight.
    entered_yield = threading.Event()

    def _always_yield() -> bool:
        entered_yield.set()
        return True

    monkeypatch.setattr(MP, "governor_should_yield", _always_yield)

    class _DB:
        def _get_connection(self):
            c = sqlite3.connect(str(db_path))
            c.row_factory = sqlite3.Row
            return c

    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: _DB(), config_get=lambda k, d=None: d)
    client = app.test_client()

    r_missing = client.post("/api/library/v2/make-it-perfect/runs/no-such-run/stop")
    assert r_missing.status_code == 404

    r_start = client.post(
        "/api/library/v2/make-it-perfect",
        json={"scope": "library", "dry_run": False},
    )
    assert r_start.status_code == 200
    run_id = r_start.get_json()["run_id"]
    assert entered_yield.wait(timeout=5.0)

    r_stop = client.post(f"/api/library/v2/make-it-perfect/runs/{run_id}/stop")
    assert r_stop.status_code == 200
    stop_body = r_stop.get_json()
    assert stop_body["success"] is True
    assert stop_body["run"]["status"] == "stopped"

    # Wait briefly for the background worker to release its slot and confirm status stays 'stopped'.
    for _ in range(50):
        r_st = client.get(f"/api/library/v2/make-it-perfect/runs/{run_id}")
        if r_st.status_code == 200 and r_st.get_json()["run"]["status"] == "stopped":
            break
        time.sleep(0.02)
    assert client.get(f"/api/library/v2/make-it-perfect/runs/{run_id}").get_json()["run"]["status"] == "stopped"

    # Tag health no longer reports an active_run.
    r_health = client.get("/api/library/v2/tag-health")
    assert r_health.status_code == 200
    assert r_health.get_json().get("active_run") is None

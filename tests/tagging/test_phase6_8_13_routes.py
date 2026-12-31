"""End-to-end Flask API tests for Phase 6 (provenance + locks), Phase 8 (Tag Health +
Make it perfect), and Phase 13 (Managed library onboarding preset)."""

from __future__ import annotations

import json
import sqlite3
import time

from flask import Flask

from api.library_v2 import register_library_v2_routes
from core import tag_writer as TW
from core.metadata import consensus as CS
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio


def _make_full_db(tmp_path):
    db_path = tmp_path / "p6_8_13.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT, musicbrainz_id TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT,
            release_date TEXT, year INTEGER, label TEXT, image_url TEXT, musicbrainz_id TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, artist_id INTEGER,
            title TEXT, isrc TEXT, bpm REAL, mood TEXT, copyright TEXT, musicbrainz_id TEXT, explicit INTEGER);
        CREATE TABLE lib2_track_files (
            id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT, tags_json TEXT,
            file_state TEXT DEFAULT 'active', is_primary INTEGER DEFAULT 1,
            library_key TEXT DEFAULT 'shared', profile_rank INTEGER DEFAULT 0,
            format TEXT DEFAULT 'flac', bitrate INTEGER DEFAULT 1000,
            bit_depth INTEGER DEFAULT 16, sample_rate INTEGER DEFAULT 44100,
            size_bytes INTEGER DEFAULT 1000, owner_profile_id INTEGER
        );
        CREATE TABLE repair_findings (id INTEGER PRIMARY KEY, job_id TEXT, status TEXT,
            entity_type TEXT, entity_id TEXT);
        """
    )
    f = make_audio(tmp_path, "flac")
    assert TW.write_tag_fields(str(f), {"title": "Old Title", "label": "Old Label"})["success"]

    conn.execute("INSERT INTO lib2_artists VALUES (1, 'Aphex Twin', '11111111-2222-3333-4444-555555555501')")
    conn.execute("INSERT INTO lib2_albums VALUES (10, 1, 'Syro', '2014-09-19', 2014, 'Warp', 'https://cdn/c.jpg', '11111111-2222-3333-4444-555555555502')")
    conn.execute("INSERT INTO lib2_tracks VALUES (100, 10, 1, 'minipops 67', 'GBBPW1400001', 120.0, 'Hypnotic', '(c) Warp', '11111111-2222-3333-4444-555555555503', 0)")
    conn.execute("INSERT INTO lib2_track_files (id, track_id, path, tags_json) VALUES (1, 100, ?, '{}')", (str(f),))
    conn.execute("INSERT INTO repair_findings VALUES (1, 'missing_lyrics', 'pending', 'album', 'lib2:10')")
    CS.record_field_provenance(conn, 100, "label", "Warp", ["musicbrainz", "qobuz"], 0.96)
    conn.commit()
    conn.close()
    return db_path, f


def test_phase6_file_tags_provenance_and_lock_unlock_routes(tmp_path):
    db_path, f = _make_full_db(tmp_path)

    class _DB:
        def _get_connection(self):
            c = sqlite3.connect(str(db_path))
            c.row_factory = sqlite3.Row
            return c

    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: _DB(), config_get=lambda k, d=None: d)
    client = app.test_client()

    # Lock 'label' via /file-tags/edit action='lock'
    r_lock = client.post(
        "/api/library/v2/tracks/100/file-tags/edit",
        json={"key": "label", "action": "lock"},
    )
    assert r_lock.status_code == 200
    assert "label" in r_lock.get_json()["locked_fields"]

    # GET /file-tags returns provenance AND locked_fields
    r_get = client.get("/api/library/v2/tracks/100/file-tags")
    assert r_get.status_code == 200
    body = r_get.get_json()
    assert "label" in body["locked_fields"]
    assert body["provenance"]["label"]["sources"] == ["musicbrainz", "qobuz"]

    # Unlock 'label'
    r_unlock = client.post(
        "/api/library/v2/tracks/100/file-tags/edit",
        json={"key": "label", "action": "unlock"},
    )
    assert r_unlock.status_code == 200
    assert "label" not in r_unlock.get_json()["locked_fields"]


def test_phase8_tag_health_and_make_it_perfect_routes(tmp_path):
    db_path, f = _make_full_db(tmp_path)

    class _DB:
        def _get_connection(self):
            c = sqlite3.connect(str(db_path))
            c.row_factory = sqlite3.Row
            return c

    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: _DB(), config_get=lambda k, d=None: d)
    client = app.test_client()

    # Library Tag Health
    r_lib = client.get("/api/library/v2/tag-health")
    assert r_lib.status_code == 200
    h = r_lib.get_json()
    assert h["success"] is True
    assert 0 <= h["score"] <= 100
    assert h["open_issue_count"] == 1
    assert "missing lyrics" in h["summary"]

    # Album Tag Health
    r_alb = client.get("/api/library/v2/albums/10/tag-health")
    assert r_alb.status_code == 200
    ah = r_alb.get_json()
    assert ah["album_id"] == 10
    assert ah["badge"] in ("perfect", "good", "needs_attention", "incomplete")

    # Make it perfect dry_run=True
    r_dry = client.post(
        "/api/library/v2/make-it-perfect",
        json={"scope": "album", "entity_id": 10, "dry_run": True},
    )
    assert r_dry.status_code == 200
    assert r_dry.get_json()["dry_run"] is True
    assert r_dry.get_json()["total_tracks"] == 1

    # Make it perfect background apply + poll status
    r_go = client.post(
        "/api/library/v2/make-it-perfect",
        json={"scope": "album", "entity_id": 10, "dry_run": False},
    )
    assert r_go.status_code == 200
    run_id = r_go.get_json()["run_id"]
    assert run_id

    run_state = None
    for _ in range(50):
        r_st = client.get(f"/api/library/v2/make-it-perfect/runs/{run_id}")
        if r_st.status_code == 200:
            run_state = r_st.get_json()["run"]
            if run_state["status"] in ("completed", "failed"):
                break
        time.sleep(0.05)
    assert run_state is not None
    assert run_state["status"] == "completed"
    assert run_state["updated_files"] == 1
    assert run_state["batch_id"]

    sym = get_mutagen_symbols()
    assert TF.read(sym.File(str(f)), sym, "title") == ["minipops 67"]
    assert TF.read(sym.File(str(f)), sym, "label") == ["Warp"]


def test_phase13_managed_library_preset_routes(tmp_path, monkeypatch):
    class _MemCfg:
        def __init__(self):
            self.data = {}

        def get(self, key, default=None):
            return self.data.get(key, default)

        def set(self, key, value):
            self.data[key] = value

    cfg = _MemCfg()
    monkeypatch.setattr("core.metadata.common.get_config_manager", lambda: cfg)

    app = Flask(__name__)
    register_library_v2_routes(
        app, get_database=lambda: None, config_get=lambda k, d=None: cfg.get(k, d)
    )
    client = app.test_client()

    r_get = client.get("/api/library/v2/presets/managed-library")
    assert r_get.status_code == 200
    body = r_get.get_json()
    assert body["preset_id"] == "managed_library"
    assert body["fully_applied"] is False

    r_post = client.post(
        "/api/library/v2/presets/managed-library",
        json={"exclude_keys": ["repair.jobs.replaygain_filler.enabled"]},
    )
    assert r_post.status_code == 200
    res = r_post.get_json()
    assert res["success"] is True
    assert "repair.jobs.replaygain_filler.enabled" in res["skipped"]
    assert cfg.get("metadata_enhancement.single_to_album") is True
    assert cfg.get("repair.jobs.replaygain_filler.enabled") is None


def test_managed_library_preset_switches_repair_jobs_through_the_worker(monkeypatch):
    class _MemCfg(dict):
        def set(self, key, value):
            self[key] = value

    class _Worker:
        def __init__(self):
            self.calls = []

        def set_job_enabled(self, job_id, enabled):
            self.calls.append((job_id, enabled))

    cfg = _MemCfg()
    worker = _Worker()
    monkeypatch.setattr("core.metadata.common.get_config_manager", lambda: cfg)

    app = Flask(__name__)
    register_library_v2_routes(
        app, get_database=lambda: None, config_get=lambda k, d=None: cfg.get(k, d),
        repair_worker_getter=lambda: worker,
    )

    res = app.test_client().post(
        "/api/library/v2/presets/managed-library",
        json={"exclude_keys": ["repair.jobs.replaygain_filler.enabled"]},
    )

    assert res.status_code == 200
    # only the repair jobs, and not the one left out
    assert worker.calls == [
        ("album_tag_consistency", True),
        ("album_release_year_repair", True),
        ("metadata_gap_filler", True),
        ("artist_nfo_backfill", True),
        ("missing_lyrics", True),
        ("missing_cover_art", True),
    ]


def test_a_job_the_preset_turns_on_is_scheduled_and_stays_on(tmp_path, monkeypatch):
    """#3035: the preset wrote only the setting. The job's automation stayed
    off, so it never ran, and the next start turned the setting off again."""
    from core.automation.migrate_repair_jobs import ensure_repair_job_automations
    from core.repair_worker import RepairWorker
    from database.music_database import MusicDatabase

    class _Cfg(dict):
        def set(self, key, value):
            self[key] = value

    class _Engine:
        def __init__(self):
            self.armed = set()

        def schedule_automation(self, automation_id):
            self.armed.add(automation_id)

        def cancel_automation(self, automation_id):
            self.armed.discard(automation_id)

    cfg, engine = _Cfg(), _Engine()
    monkeypatch.setattr("core.metadata.common.get_config_manager", lambda: cfg)
    db = MusicDatabase(str(tmp_path / "music.db"))
    ensure_repair_job_automations(engine, db, cfg)
    engine.armed.clear()
    worker = RepairWorker(db)
    worker._config_manager = cfg
    worker._automation_engine = engine
    app = Flask(__name__)
    register_library_v2_routes(
        app, get_database=lambda: db, config_get=cfg.get, repair_worker_getter=lambda: worker
    )

    res = app.test_client().post(
        "/api/library/v2/presets/managed-library",
        json={
            "exclude_keys": ["repair.jobs.replaygain_filler.enabled"],
            "overrides": {"repair.jobs.missing_lyrics.enabled": False},
        },
    )
    assert res.status_code == 200

    rows = {json.loads(a["action_config"])["job_id"]: a for a in db.get_automations(1)
            if a["action_type"] == "run_repair_job"}
    assert rows["metadata_gap_filler"]["enabled"]
    assert rows["metadata_gap_filler"]["id"] in engine.armed
    assert not rows["missing_lyrics"]["enabled"]
    assert not rows["replaygain_filler"]["enabled"]

    ensure_repair_job_automations(engine, db, cfg)  # the next start
    assert cfg["repair.jobs.metadata_gap_filler.enabled"] is True
    assert cfg["repair.jobs.missing_lyrics.enabled"] is False

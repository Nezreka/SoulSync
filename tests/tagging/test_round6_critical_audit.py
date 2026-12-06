"""Tests for critical audit fixes:
1. HTTP PATCH /metadata-overrides/artist/<id> with write_to_files=True captures
   prev_artist_name BEFORE committing on BOTH 1st rename and 2nd rename, so
   collaboration tracks ("Drake feat. Rihanna") swap cleanly every time, and
   returns write_job.job_id.
2. make_perfect respects lib2_metadata_overrides (UI edits & 'Use file tags')
   and selects primary files cleanly when a track has multiple file rows.
3. Phase 10 preferred_script calls mb_service.resolve_artist_aliases_detailed
   during _process_musicbrainz_source when english/romanised is selected, and
   makes zero extra calls when default 'original' is active.
"""

from __future__ import annotations

import sqlite3
import time

import mutagen
from flask import Flask

from api.library_v2 import register_library_v2_routes
from core import tag_writer as TW
from core.library2 import metadata_overrides as MO
from core.library2 import schema as LIB2_SCHEMA
from core.metadata import make_perfect as MP
from core.metadata import source as META_SRC
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio


def _real_db(db_path):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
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
    MO.ensure_metadata_overrides_schema(conn.cursor())
    conn.commit()
    return conn


def test_http_artist_first_and_second_rename_on_collab_track(tmp_path):
    """1st rename via HTTP PATCH must capture lib2_artists.name BEFORE the new
    override is committed, otherwise the background job reads the NEW name as
    old_name and leaves collaboration tracks unchanged."""
    db_path = tmp_path / "http_rename.db"
    conn = _real_db(db_path)

    sub = tmp_path / "collab"
    sub.mkdir()
    f = make_audio(sub, "flac")
    assert TW.write_tag_fields(
        str(f),
        {
            "title": "Take Care",
            "artist": "Drake feat. Rihanna",
            "album_artist": "Drake",
            "artists": ["Drake", "Rihanna"],
        },
    )["success"]

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Drake')")
    conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title) VALUES (10, 1, 'Take Care')")
    conn.execute("INSERT INTO lib2_tracks (id, album_id, title, track_artist) VALUES (100, 10, 'Take Care', 'Drake feat. Rihanna')")
    conn.execute("INSERT INTO lib2_track_files (id, track_id, path, is_primary) VALUES (1, 100, ?, 1)", (str(f),))
    conn.commit()
    conn.close()

    class _DB:
        def _get_connection(self):
            c = sqlite3.connect(str(db_path))
            c.row_factory = sqlite3.Row
            return c

    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: _DB(), config_get=lambda k, d=None: d)
    client = app.test_client()

    def _wait_job(job_id):
        for _ in range(80):
            r = client.get(f"/api/library/v2/metadata-overrides/write-jobs/{job_id}")
            if r.status_code == 200:
                job = r.get_json()["job"]
                if job["status"] in ("completed", "failed"):
                    return job
            time.sleep(0.03)
        raise AssertionError(f"Job {job_id} did not finish")

    # 1st rename: Drake -> Aubrey
    r1 = client.patch(
        "/api/library/v2/metadata-overrides/artist/1",
        json={"set": {"name": "Aubrey"}, "clear": [], "write_to_files": True, "auto_lock": False},
    )
    assert r1.status_code == 200
    b1 = r1.get_json()
    assert "write_job" in b1 and b1["write_job"]["job_id"]
    j1 = _wait_job(b1["write_job"]["job_id"])
    assert j1["status"] == "completed"

    sym = get_mutagen_symbols()
    assert TF.read(mutagen.File(str(f)), sym, "artist") == ["Aubrey feat. Rihanna"]
    assert TF.read(mutagen.File(str(f)), sym, "artists") == ["Aubrey", "Rihanna"]
    assert TF.read(mutagen.File(str(f)), sym, "album_artist") == ["Aubrey"]

    # 2nd rename: Aubrey -> Aubrey G.
    r2 = client.patch(
        "/api/library/v2/metadata-overrides/artist/1",
        json={"set": {"name": "Aubrey G."}, "clear": [], "write_to_files": True, "auto_lock": False},
    )
    assert r2.status_code == 200
    j2 = _wait_job(r2.get_json()["write_job"]["job_id"])
    assert j2["status"] == "completed"

    assert TF.read(mutagen.File(str(f)), sym, "artist") == ["Aubrey G. feat. Rihanna"]
    assert TF.read(mutagen.File(str(f)), sym, "artists") == ["Aubrey G.", "Rihanna"]
    assert TF.read(mutagen.File(str(f)), sym, "album_artist") == ["Aubrey G."]


def test_make_it_perfect_honours_metadata_overrides_and_primary_file(tmp_path):
    """Make it perfect must overlay lib2_metadata_overrides so UI edits and
    'Use file tags' values are never reverted to raw provider columns, and must
    select only the primary file when a track has multiple file rows."""
    db_path = tmp_path / "mp_ov.db"
    conn = _real_db(db_path)

    d_pri = tmp_path / "primary"
    d_alt = tmp_path / "alt"
    d_pri.mkdir()
    d_alt.mkdir()
    f_pri = make_audio(d_pri, "flac")
    f_alt = make_audio(d_alt, "mp3")
    assert TW.write_tag_fields(str(f_pri), {"title": "Old", "album": "Old Alb"})["success"]
    assert TW.write_tag_fields(str(f_alt), {"title": "Alt Untouched"})["success"]

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Raw Artist')")
    conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title, year) VALUES (10, 1, 'Raw Album', 1999)")
    conn.execute("INSERT INTO lib2_tracks (id, album_id, title) VALUES (100, 10, 'Raw Track')")
    conn.execute("INSERT INTO lib2_track_files (id, track_id, path, is_primary) VALUES (1, 100, ?, 1)", (str(f_pri),))
    conn.execute("INSERT INTO lib2_track_files (id, track_id, path, is_primary) VALUES (2, 100, ?, 0)", (str(f_alt),))

    MO.set_field_override(conn, entity_type="track", entity_id=100, field_name="title", value="User Track")
    MO.set_field_override(conn, entity_type="release_group", entity_id=10, field_name="title", value="User Album")
    MO.set_field_override(conn, entity_type="artist", entity_id=1, field_name="name", value="User Artist")
    conn.commit()

    res = MP.run_make_it_perfect(conn, "album", 10, dry_run=False)
    conn.commit()
    assert res["success"] is True
    assert res["total_tracks"] == 1
    assert res["updated_files"] == 1

    sym = get_mutagen_symbols()
    a_pri = mutagen.File(str(f_pri))
    assert TF.read(a_pri, sym, "title") == ["User Track"]
    assert TF.read(a_pri, sym, "album") == ["User Album"]
    assert TF.read(a_pri, sym, "artist") == ["User Artist"]
    # Non-primary derivative file was not double-processed as a separate track row.
    assert TF.read(mutagen.File(str(f_alt)), sym, "title") == ["Alt Untouched"]
    conn.close()


def test_phase10_musicbrainz_applies_preferred_script_when_configured(monkeypatch):
    """When metadata_enhancement.preferred_script is 'english', _process_musicbrainz_source
    resolves detailed MB aliases and updates artist/album_artist. Default 'original'
    makes zero alias calls."""
    alias_calls = []

    class _FakeMBClient:
        def get_artist(self, *a, **kw):
            return {}

    class _FakeMB:
        mb_client = _FakeMBClient()

        def resolve_artist_aliases_detailed(self, mbid):
            alias_calls.append(mbid)
            return [
                {"name": "Kenshi Yonezu", "locale": "en", "primary": True, "type": "Artist name"},
                {"name": "米津玄師", "locale": "ja", "primary": True, "type": "Artist name"},
            ]

        def match_recording(self, *a, **kw):
            return None

    class _FakeWorker:
        mb_service = _FakeMB()

    class _FakeRuntime:
        mb_worker = _FakeWorker()

    class _Cfg:
        def __init__(self, pref):
            self.pref = pref

        def get(self, key, default=None):
            if key == "metadata_enhancement.preferred_script":
                return self.pref
            if key == "musicbrainz.embed_tags":
                return True
            return default

    monkeypatch.setattr(
        META_SRC,
        "_resolve_mb_artist_named",
        lambda mb, md, name: ({"mbid": "mb-kenshi-1", "name": "米津玄師"}, "米津玄師"),
    )

    # 1. Default 'original': zero alias calls, name stays original.
    cfg_orig = _Cfg("original")
    monkeypatch.setattr("core.metadata.common.get_config_manager", lambda: cfg_orig)
    meta_orig = {
        "title": "Lemon",
        "artist": "米津玄師",
        "album_artist": "米津玄師",
        "_artists_list": ["米津玄師"],
        "_album_artists_list": ["米津玄師"],
    }
    pp_orig = {
        "id_tags": {},
        "artist_mbid": None,
        "recording_mbid": None,
        "release_mbid": "",
        "mb_genres": [],
        "metadata": meta_orig,
    }
    # Stub recording match so we only test the artist script resolution step cleanly.
    monkeypatch.setattr(META_SRC, "_audio_file_probes", lambda _af: (None, None))
    META_SRC._process_musicbrainz_source(pp_orig, meta_orig, cfg_orig, _FakeRuntime(), "Lemon", "米津玄師")
    assert alias_calls == []
    assert meta_orig["artist"] == "米津玄師"

    # 2. 'english': resolves detailed aliases and replaces with Kenshi Yonezu.
    cfg_en = _Cfg("english")
    monkeypatch.setattr("core.metadata.common.get_config_manager", lambda: cfg_en)
    meta_en = {
        "title": "Lemon",
        "artist": "米津玄師",
        "album_artist": "米津玄師",
        "_artists_list": ["米津玄師"],
        "_album_artists_list": ["米津玄師"],
    }
    pp_en = {
        "id_tags": {},
        "artist_mbid": None,
        "recording_mbid": None,
        "release_mbid": "",
        "mb_genres": [],
        "metadata": meta_en,
    }
    META_SRC._process_musicbrainz_source(pp_en, meta_en, cfg_en, _FakeRuntime(), "Lemon", "米津玄師")
    assert alias_calls == ["mb-kenshi-1"]
    assert meta_en["artist"] == "Kenshi Yonezu"
    assert meta_en["album_artist"] == "Kenshi Yonezu"
    assert meta_en["_artists_list"] == ["Kenshi Yonezu"]
    assert meta_en["_album_artists_list"] == ["Kenshi Yonezu"]


def test_write_embedded_tag_honours_track_id_lock_and_make_perfect_rejects_bad_entity_id(
    tmp_path, monkeypatch
):
    """write_embedded_tag respects locks keyed by track_id even if file moved, and
    POST /make-it-perfect returns JSON 400 (not 500) for non-integer entity_id."""
    from core.library.file_tags import write_embedded_tag
    from core.metadata import field_locks as FL

    db_path = tmp_path / "lock_tid.db"
    conn = _real_db(db_path)
    f = make_audio(tmp_path, "flac")
    assert TW.write_tag_fields(str(f), {"label": "Keep Label"})["success"]
    # Lock keyed by track_id=505 at an OLD path.
    FL.lock_field(conn, "/old/moved/path.flac", "label", track_id=505)
    conn.commit()
    conn.close()

    FL.invalidate()
    monkeypatch.setattr(FL, "_open_conn", lambda: sqlite3.connect(str(db_path)))
    res = write_embedded_tag(str(f), "label", "Overwrite", track_id=505)
    assert res["success"] is False
    assert res.get("locked") is True
    FL.invalidate()

    class _DB:
        def _get_connection(self):
            return sqlite3.connect(str(db_path))

    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: _DB(), config_get=lambda k, d=None: d)
    client = app.test_client()
    for bad in ("abc", True):
        r = client.post(
            "/api/library/v2/make-it-perfect",
            json={"scope": "album", "entity_id": bad, "dry_run": True},
        )
        assert r.status_code == 400
        assert r.get_json()["success"] is False

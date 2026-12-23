"""One release, every job: the healer files it, Re-tag puts it into the files,
and no job after that has anything to say (docs/library-v2-data-flow.md).

The chain that went in circles: Album Tag Consistency wrote "Various Artists"
into the files, Re-tag wrote the performers back, and so on every few days.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from mutagen.flac import FLAC

from core.library2 import bootstrap, release_credit
from core.repair_jobs.album_tag_consistency import AlbumTagConsistencyJob
from core.repair_jobs.base import JobContext
from core.repair_jobs.library_retag import LibraryRetagJob
from core.repair_worker import RepairWorker
from database.music_database import MusicDatabase
from tests.library2.test_folder_split_albums_2072 import ARTISTS, _albums, _build
from tests.library2.test_release_credit import _tracklist

SONGS = [(f"Song {i}", [name]) for i, name in enumerate(ARTISTS)]


@pytest.fixture
def lib(imported_conn, legacy_db, tmp_path, monkeypatch):
    # the fixture library's own files are not on disk
    imported_conn.execute("DELETE FROM lib2_track_files")
    imported_conn.execute("CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT)")
    MusicDatabase._add_repair_worker_tables(object.__new__(MusicDatabase), imported_conn.cursor())
    imported_conn.commit()
    settings = {"mode": "overwrite", "auto_apply": False, "cover_art": "skip",
                "fields": ["title", "artist", "album", "album_artist"]}
    cfg = SimpleNamespace(get=lambda key, default=None: (
        settings if key == "repair.jobs.library_retag.settings" else default))
    monkeypatch.setattr("core.metadata.common.get_config_manager", lambda: cfg)
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "waiting_for_source"})
    worker = RepairWorker(legacy_db)
    worker._config_manager, worker.transfer_folder = cfg, str(tmp_path)
    return SimpleNamespace(conn=imported_conn, db=legacy_db, tmp=tmp_path, cfg=cfg, settings=settings,
                           worker=worker)


def _release(lib, album_artist, *, tag="albumartist", owner="The Composer"):
    """one release filed once per performer; its files say ``album_artist``
    (None: each its own performer)"""
    albums, paths = _build(lib.conn, lib.tmp / "Score", ARTISTS, title="Score", by_artist=True)
    for album, path, name in zip(albums, paths, ARTISTS, strict=True):
        audio = FLAC(path)
        audio[tag] = [album_artist or name]
        audio.save()
        lib.conn.execute("UPDATE lib2_albums SET external_ids=? WHERE id=?", ('{"deezer": "9"}', album))
        artist, track = lib.conn.execute(
            "SELECT al.primary_artist_id, t.id FROM lib2_albums al JOIN lib2_tracks t ON t.album_id=al.id"
            " WHERE al.id=?", (album,)).fetchone()
        lib.conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position)"
                         " VALUES(?,?,'primary',0)", (track, artist))
        _tracklist(lib.conn, album, 9, SONGS)
        release_credit.record(lib.conn, album, "deezer", 9, title="Score", artists=[owner])
    lib.conn.commit()
    return paths


def _run(lib, job, **scope):
    result = job.scan(JobContext(db=lib.db, config_manager=lib.cfg, transfer_folder=str(lib.tmp),
                                 scope=scope or None, create_finding=lib.worker._create_finding))
    assert result.errors == 0
    return result


def _pending(lib, kind="library_retag"):
    return [(row[0], row[1], json.loads(row[2])) for row in lib.conn.execute(
        "SELECT id, entity_id, details_json FROM repair_findings WHERE status='pending' AND finding_type=?"
        " ORDER BY id", (kind,))]


@pytest.mark.parametrize("owner", ["The Composer", "Various Artists"])
@pytest.mark.parametrize("said", ["Various Artists", None])
@pytest.mark.parametrize("mode,auto", [("overwrite", False), ("fill_missing", False), ("fill_missing", True)])
def test_a_healed_release_reaches_its_files_in_every_mode_and_stays(lib, owner, said, mode, auto):
    lib.settings.update(mode=mode, auto_apply=auto)
    paths = _release(lib, said, owner=owner)
    lib.worker._maybe_rehome_releases(after_job=True)
    assert _albums(lib, "Score") == [(owner, 4)]

    from core.library2.various_artists_guard import take_findings_followups
    handed = take_findings_followups(lib.conn)["library_retag"]
    lib.conn.commit()
    assert sorted(handed) == sorted(map(str, paths))
    _run(lib, LibraryRetagJob(), file_paths=handed, findings_only=True)
    # "fill missing" replaces nothing on its own, whatever Auto-apply says:
    # the next plain run keeps the findings instead of calling the files clean
    _run(lib, LibraryRetagJob())
    findings = _pending(lib)
    differ = [] if said == owner else paths
    assert len(findings) == len(differ)
    assert [FLAC(p)["albumartist"] for p in paths] == [[said or name] for name in ARTISTS]

    for finding_id, _entity, _details in findings:
        assert lib.worker.fix_finding(finding_id)["success"]
    assert [FLAC(p)["albumartist"] for p in paths] == [[owner]] * 4
    assert [FLAC(p)["artist"] for p in paths] == [[name] for name in ARTISTS]

    for job in (LibraryRetagJob(), AlbumTagConsistencyJob(), LibraryRetagJob()):
        _run(lib, job)
    assert lib.worker._maybe_rehome_releases(after_job=True).get("albums_moved") is None
    assert _pending(lib) == [] and _pending(lib, "album_tag_inconsistency") == []
    assert _albums(lib, "Score") == [(owner, 4)]
    assert [FLAC(p)["albumartist"] for p in paths] == [[owner]] * 4

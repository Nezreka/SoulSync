"""#2676: a single with no release date in the catalogue planned its path
with an empty $year, so a template's ($year) dropped out of the rename. the
files' own tagged year stands in."""

from __future__ import annotations

import json

import pytest

from core.library2 import reorganize_plan
from database.music_database import MusicDatabase
from tests import lib2_seed
from tests.library2.test_reorganize_exact_upload import _Cfg

TEMPLATES = {"album_path": "$albumartist/$album ($year)/$track - $title",
             "single_path": "$albumartist/$album ($year)/$title"}


@pytest.fixture()
def build(monkeypatch, tmp_path):
    from core.imports import paths
    cfg = _Cfg({
        "file_organization.templates": TEMPLATES,
        "file_organization.enabled": True,
        "file_organization.collab_artist_mode": "first",
        "soulseek.transfer_path": str(tmp_path / "Transfer"),
        "features.library_v2": True,
    })
    monkeypatch.setattr(paths, "_get_config_manager", lambda: cfg)
    monkeypatch.setattr(paths, "_get_album_tracks_for_source", lambda *a: None)
    return paths.build_final_path_for_track


def _single(tmp_path, tags, year=None):
    db = MusicDatabase(database_path=str(tmp_path / "music.db"))
    path = tmp_path / "Transfer" / "A" / "Song (2019)" / "Song.flac"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"audio")
    with db._get_connection() as conn:
        lib_id = lib2_seed.track(conn, "Artist A", "Song", "Song", path=str(path),
                                 track_number=1, disc_number=1)
        album_id = conn.execute("SELECT album_id FROM lib2_tracks WHERE id = ?", (lib_id,)).fetchone()[0]
        conn.execute("UPDATE lib2_albums SET year = ?, release_date = NULL, album_type = 'single' WHERE id = ?",
                     (year, album_id))
        conn.execute("UPDATE lib2_track_files SET tags_json = ? WHERE track_id = ?", (json.dumps(tags), lib_id))
        conn.commit()
    return db, album_id


def _new_path(db, album_id, build, tmp_path):
    with db._get_connection() as conn:
        plan = reorganize_plan.plan_album_reorganize(
            conn, album_id, build_final_path_fn=build,
            transfer_dir=str(tmp_path / "Transfer"), resolve_file_path_fn=lambda p: p)
    assert plan["status"] == "planned"
    return plan["tracks"][0]["new_path"]


def test_an_undated_single_keeps_its_tagged_year(tmp_path, build):
    db, album_id = _single(tmp_path, {"year": "2019", "title": "Song"})
    assert "(2019)" in _new_path(db, album_id, build, tmp_path)


def test_the_original_date_tag_counts_too(tmp_path, build):
    db, album_id = _single(tmp_path, {"original_date": "2017-05-01"})
    assert "(2017)" in _new_path(db, album_id, build, tmp_path)


def test_a_catalogue_year_still_wins(tmp_path, build):
    db, album_id = _single(tmp_path, {"year": "2019"}, year=2021)
    assert "(2021)" in _new_path(db, album_id, build, tmp_path)

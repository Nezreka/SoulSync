"""The metadata history over the API: read it, take changes back, read a backup in."""

from __future__ import annotations

import shutil
from contextlib import closing

import pytest
from flask import Flask

from core.library2.field_history import written_by
from core.library2.history_feed import scoped_history
from database.music_database import MusicDatabase


class _Worker:
    def __init__(self):
        self.asked = []

    def request_projection(self, track_ids, **_options):
        self.asked.append(list(track_ids))
        return {"files": len(track_ids), "queued": ["retag"], "off": []}


@pytest.fixture
def lib(tmp_path):
    from api.library_v2 import register_library_v2_routes
    db, profile, worker = MusicDatabase(str(tmp_path / "music.db")), {"id": 1}, _Worker()
    with closing(db._get_connection()) as conn:
        conn.execute("INSERT INTO lib2_artists(id, name, name_key) VALUES(1, 'Oda Finch', 'oda finch')")
        conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title, year) VALUES(1, 1, 'Lanterns', 1981)")
        conn.execute("INSERT INTO lib2_tracks(id, album_id, title, duration) VALUES(1, 1, 'Paper Boats', 244000)")
        conn.execute("INSERT INTO lib2_track_files(track_id, path) VALUES(1, '/m/1.flac')")
        conn.commit()
    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: db, config_get=lambda _key, default=None: default,
                               profile_id_getter=lambda: profile["id"], repair_worker_getter=lambda: worker)
    lib = type("Lib", (), {})()
    lib.db, lib.profile, lib.worker, lib.client = db, profile, worker, app.test_client()
    return lib


def _retag(lib, run_id="repair:7"):
    with written_by("repair:library_retag", run_id), closing(lib.db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET title='Paper Boats (Wren Remix)', duration=201000, bpm=120")
        conn.execute("UPDATE lib2_albums SET year=2026")
        conn.commit()


def _values(lib):
    with closing(lib.db._get_connection()) as conn:
        return tuple(conn.execute("SELECT t.title, t.duration, t.bpm, al.year FROM lib2_tracks t"
                                  " JOIN lib2_albums al ON al.id=t.album_id").fetchone())


def _post(lib, path, **body):
    return lib.client.post(f"/api/library/v2/metadata-history/{path}", json=body)


def test_a_run_is_listed_previewed_and_taken_back(lib):
    _retag(lib)
    run = lib.client.get("/api/library/v2/metadata-history").get_json()["runs"][0]
    assert (run["run_id"], run["writer"], run["changes"], run["filled"]) == ("repair:7", "repair:library_retag", 4, 1)

    preview = _post(lib, "revert", run_id="repair:7").get_json()
    assert preview["dry_run"] and preview["counts"]["reverted"] == 4
    assert _values(lib)[0] == "Paper Boats (Wren Remix)" and not lib.worker.asked, "a preview changes nothing"

    done = _post(lib, "revert", run_id="repair:7", dry_run=False).get_json()
    assert done["success"] and done["songs"] == 1 and lib.worker.asked == [[1]]
    assert _values(lib) == ("Paper Boats", 244000, None, 1981)
    again = _post(lib, "revert", run_id="repair:7", dry_run=False)
    assert again.status_code == 400 and "nothing left" in again.get_json()["error"]


def test_the_changes_come_in_pages_by_field_and_with_a_name(lib):
    _retag(lib)

    def changes(**query):
        return lib.client.get("/api/library/v2/metadata-history", query_string=query).get_json()["changes"]
    every = changes(run_id="repair:7")
    paged = changes(run_id="repair:7", limit=3) + changes(run_id="repair:7", limit=3, offset=3)
    assert [c["id"] for c in paged] == [c["id"] for c in every] and len(every) == 4
    assert {(c["field"], c["name"]) for c in changes(run_id="repair:7", fields="title,year")} == {
        ("title", "Paper Boats (Wren Remix)"), ("year", "Lanterns")}


def test_the_songs_history_tells_it_and_carries_the_undo(lib):
    _retag(lib)
    with closing(lib.db._get_connection()) as conn:
        event, = [e for e in scoped_history(conn, scope="track", entity_id=1) if e["event_type"] == "metadata_changed"]
        of_album = [e for e in scoped_history(conn, scope="album", entity_id=1) if e["event_type"] == "metadata_changed"]
    assert event["job_id"] == "library_retag" and event["track_title"] == "Paper Boats (Wren Remix)"
    assert "Title: Paper Boats \u2192 Paper Boats (Wren Remix)" in event["detail"] and "4:04 \u2192 3:21" in event["detail"]
    assert len(event["change_ids"]) == 2, "the first bpm is no news"
    assert {e["album_title"] for e in of_album} == {"Lanterns"} and len(of_album) == 2

    assert _post(lib, "revert", change_ids=event["change_ids"], dry_run=False).get_json()["success"]
    assert _values(lib) == ("Paper Boats", 244000, 120, 2026)
    with closing(lib.db._get_connection()) as conn:
        titles = [e["title"] for e in scoped_history(conn, scope="track", entity_id=1)
                  if e["event_type"] == "metadata_changed"]
        back = next(e for e in scoped_history(conn, scope="track", entity_id=1) if e["title"] == "Metadata put back")
    assert sorted(titles) == ["Metadata changed (undone)", "Metadata put back"]
    assert _post(lib, "revert", change_ids=back["change_ids"], dry_run=False).get_json()["success"], "nor is that the end"
    assert _values(lib) == ("Paper Boats (Wren Remix)", 201000, 120, 2026)


def test_one_field_of_one_song(lib):
    _retag(lib)
    found = lib.client.get("/api/library/v2/metadata-history?entity_type=track&entity_id=1").get_json()["changes"]
    assert {c["field"] for c in found} == {"title", "duration", "bpm"}
    assert _post(lib, "revert", entity_type="track", entity_id=1, fields=["title"], dry_run=False).status_code == 200
    assert _values(lib) == ("Paper Boats", 201000, 120, 2026)


def test_it_is_for_an_admin(lib):
    _retag(lib)
    lib.profile["id"] = 7
    assert lib.client.get("/api/library/v2/metadata-history").status_code == 403
    assert _post(lib, "revert", run_id="repair:7", dry_run=False).status_code == 403
    assert _post(lib, "adopt-backup", filename="x").status_code == 403
    assert _values(lib)[0] == "Paper Boats (Wren Remix)"


def test_only_the_databases_own_backups_are_read(lib, tmp_path):
    with closing(lib.db._get_connection()) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    name = "music.db.backup_20261222_153445"
    shutil.copy(lib.db.database_path, tmp_path / name)
    for other in ("../music.db", "music.db", "", "music.db.backup_20261222_153446"):
        assert _post(lib, "adopt-backup", filename=other).status_code == 404
    found = _post(lib, "adopt-backup", filename=name).get_json()
    assert found["success"] and found["run_id"] == "backup:20261222_153445" and found["changes"] == 0


@pytest.mark.parametrize("body", [{}, {"entity_type": "track"}, {"change_ids": ["x"]}, {"entity_type": "file", "entity_id": 1}])
def test_a_request_has_to_say_what(lib, body):
    assert _post(lib, "revert", **body, dry_run=False).status_code == 400

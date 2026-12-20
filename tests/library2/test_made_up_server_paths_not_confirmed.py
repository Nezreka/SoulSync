"""a path Navidrome made up from the tags is no proof that a file is gone.

with "Report Real Path" off for SoulSync's player, Navidrome answers
"Artist/Album/01-02 - Title.mp3", which is nowhere on disk. two unattended
scans confirmed such rows missing, and the songs were wanted again although
their files were in the library.
"""

from __future__ import annotations

import pytest

from core.library2 import scan
from core.library2.schema import ensure_library_v2_schema
from tests.lib2_seed import row_conn


@pytest.fixture
def library(tmp_path, monkeypatch):
    db_path = str(tmp_path / "lib2.db")
    conn = row_conn(db_path)
    ensure_library_v2_schema(conn)
    conn.execute("INSERT INTO lib2_artists(name) VALUES('A')")
    conn.execute("INSERT INTO lib2_albums(primary_artist_id, title) VALUES(1,'B')")
    root = tmp_path / "music"
    (root / "A" / "B").mkdir(parents=True)
    (root / "A" / "B" / "other.flac").write_bytes(b"present")

    def add(path, source):
        track = conn.execute("INSERT INTO lib2_tracks(album_id, title) VALUES(1,?)", (path,)).lastrowid
        file_id = conn.execute("INSERT INTO lib2_track_files(track_id, path, source) VALUES(?,?,?)",
                               (track, path, source)).lastrowid
        conn.commit()
        return file_id

    def state(file_id):
        return conn.execute("SELECT file_state FROM lib2_track_files WHERE id=?", (file_id,)).fetchone()[0]

    class _Shim:
        def _get_connection(self):
            return row_conn(db_path)

    monkeypatch.setattr("core.library2.paths._configured_library_roots",
                        lambda _cm=None: [str(root)])
    monkeypatch.setattr("core.library2.paths.missing_path_root_is_healthy", lambda *_a, **_k: True)
    yield _Shim(), root, add, state
    conn.close()


SCOPES = [lambda ids: {"file_ids": ids}, lambda _ids: {"album_ids": [1]}, lambda _ids: {}]


@pytest.mark.parametrize("scope", SCOPES, ids=["files", "album", "library"])
def test_a_made_up_path_is_never_confirmed_by_an_unattended_scan(library, scope):
    db, root, add, state = library
    made_up = add("A/B/01-02 - Gone.mp3", "navidrome")
    real = add(str(root / "A" / "B" / "gone.mp3"), "navidrome")
    for _ in range(4):
        scan.rescan_files(db, **scope([made_up, real]))
    assert state(made_up) == "missing_suspected"
    assert state(real) == "missing_confirmed"


def test_another_servers_relative_path_still_counts(library):
    db, _root, add, state = library
    file_id = add("A/B/gone.mp3", "jellyfin")
    for _ in range(2):
        scan.rescan_files(db, file_ids=[file_id])
    assert state(file_id) == "missing_confirmed"


@pytest.mark.parametrize("asked", [{"manual": True}, {"confirmed_gone": True}])
def test_a_person_can_still_confirm_it(library, asked):
    db, _root, add, state = library
    file_id = add("A/B/01-02 - Gone.mp3", "navidrome")
    scan.rescan_files(db, file_ids=[file_id], **asked)
    assert state(file_id) == "missing_confirmed"

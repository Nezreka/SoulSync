"""a compilation a scan finds with the compilation flag and no album artist.
iTunes and Picard's older versions wrote such files: every song has its own
performer and the flag is all that says they are one album. a scan filed them
by performer, one album per song."""
from __future__ import annotations

from contextlib import closing

import pytest

from core.imports.compilation import tagged_album_artist
from core.library2 import autolink as A
from tests.test_album_consistency_adopt import _make_flac

FOLDER = "Trainspotting"


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(A, "_warm_new_artwork", lambda *_a, **_k: None)
    monkeypatch.setattr("core.library2.unmapped_trigger.schedule_unmapped_artist_reconcile", lambda *_a, **_k: None)


@pytest.fixture
def db(monkeypatch, legacy_db):
    monkeypatch.setattr("database.music_database.get_database", lambda: legacy_db)
    return legacy_db


def _song(root, number, artist, title, album=FOLDER, **more):
    path = root / album / f"{number:02d}.flac"
    path.parent.mkdir(parents=True, exist_ok=True)
    _make_flac(path, {"artist": artist, "title": title, "album": album, "tracknumber": str(number), **more})
    return str(path)


def _refresh(db, path):
    return A.link_download_into_library_v2({"_final_processed_path": path, "username": "standalone_refresh",
                                            "_download_username": "standalone_refresh"})


def _server_scan(db, path):
    from core.library2.media_server_sync import adopt_scanned_file
    with closing(db._get_connection()) as conn:
        return adopt_scanned_file(conn.cursor(), path, None, "plex")


def _albums(conn, title=FOLDER):
    """[(release artist, songs), ...]"""
    return sorted((r[0], r[1]) for r in conn.execute(
        """SELECT ar.name, COUNT(t.id) FROM lib2_albums al JOIN lib2_artists ar ON ar.id=al.primary_artist_id
             JOIN lib2_tracks t ON t.album_id=al.id WHERE al.title=? GROUP BY al.id""", (title,)))


@pytest.mark.parametrize("scan", [_refresh, _server_scan])
def test_a_flagged_compilation_is_one_album_and_no_other_album_changes(db, imported_conn, tmp_path, scan):
    for number, (artist, title) in enumerate([("Iggy Pop", "Lust for Life"), ("Brian Eno", "Deep Blue Day"),
                                              ("Underworld", "Born Slippy")], 1):
        assert scan(db, _song(tmp_path, number, artist, title, compilation="1"))
    assert _albums(imported_conn) == [("Various Artists", 3)]

    for album, tags in {"Raw Power": {}, "The Idiot": {"compilation": "0"},
                        "A Million in Prizes": {"compilation": "1", "albumartist": "Iggy Pop"}}.items():
        assert scan(db, _song(tmp_path, 1, "Iggy Pop", "Song of " + album, album, **tags))
        assert _albums(imported_conn, album) == [("Iggy Pop", 1)]

    # the performer stays on the song: a server scan gets it with the tag read
    # that follows (compilation_credits)
    from core.library2.tag_cache import read_and_persist_tag_cache
    with closing(db._get_connection()) as conn:
        file_id, path = conn.execute(
            """SELECT f.id, f.path FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id
                WHERE t.title='Lust for Life'""").fetchone()
        read_and_persist_tag_cache(conn, file_id, path)
        conn.commit()
    assert [r[0] for r in imported_conn.execute(
        """SELECT ar.name FROM lib2_track_artists ta JOIN lib2_artists ar ON ar.id=ta.artist_id
             JOIN lib2_tracks t ON t.id=ta.track_id WHERE t.title='Lust for Life' AND ar.name<>'Various Artists'"""
    )] == ["Iggy Pop"]


def test_every_containers_flag_is_read(tmp_path, monkeypatch):
    tags = {"album": "A", "artist": "B"}
    flags = {"True": "Various Artists", "1": "Various Artists", "0": "", "False": "", "": "", None: ""}
    for flag, want in flags.items():
        monkeypatch.setattr("core.library.file_tags.read_embedded_tags",
                            lambda path, _f=flag: {"available": True, "tags": {"compilation": _f} if _f else {}})
        assert tagged_album_artist(tags, "x.m4a") == want, flag
    monkeypatch.setattr("core.library.file_tags.read_embedded_tags",
                        lambda path: {"available": True, "tags": {"compilation": "1"}})
    # nothing to keep together, or nobody to keep as the performer
    assert tagged_album_artist({"artist": "B"}, "x.m4a") == "" == tagged_album_artist({"album": "A"}, "x.m4a")
    assert tagged_album_artist({**tags, "album_artist": "C"}, "x.m4a") == "C"

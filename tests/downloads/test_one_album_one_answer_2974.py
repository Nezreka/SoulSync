"""One album gets one answer, whichever way its songs come in (#2974).

cremonies: songs of one release ended up under different album artists,
depending on the path that brought them in: the album window, a playlist, the
wishlist, a retry, a file that already lay in the staging folder. Each path
worked it out by itself.

Every way in is walked with the real code here, from the batch to the folder
and the tags. Only the network and the file transfer are stand-ins.
"""

from __future__ import annotations

import copy
import json
import os
import sqlite3
from contextlib import closing
from unittest.mock import patch

import pytest

import core.imports.paths as import_paths
from core.downloads import candidates, master, staging
from core.imports.context import (
    get_import_context_album,
    get_import_context_artist,
    get_import_original_search,
    get_import_track_info,
    normalize_import_context,
)
from core.library2 import release_credit
from core.metadata import source as tags
from core.runtime_state import download_batches, download_tasks, matched_downloads_context
from core.wishlist.payloads import ensure_wishlist_track_format
from tests.credit_knowledge_fakes import knowledge
from tests.downloads import test_downloads_candidates as transfer
from tests.downloads import test_downloads_master as batch
from tests.downloads import test_downloads_staging as local_files
from tests.support.catalogue_seed import seed_library_track

ALBUM_ID, DELUXE_ID = "121100152", "121100999"
TITLE, SONG = "Frozen II", "All Is Found"
FIRST, SECOND = "Kristen Anderson-Lopez", "Robert Lopez"
CREDIT = [{"id": "11", "name": FIRST}, {"id": "22", "name": SECOND}]
SINGER = "Evan Rachel Wood"
FOLDER = os.path.join(FIRST, "2019 - Frozen II", "01 - All Is Found.flac")


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    for state in (download_tasks, download_batches, matched_downloads_context):
        state.clear()
    monkeypatch.setattr("core.metadata.registry.get_primary_source", lambda *a, **k: "deezer")
    yield
    for state in (download_tasks, download_batches, matched_downloads_context):
        state.clear()


def _album(artists=CREDIT, **over):
    """the album as a request carries it. ``artists=None``: a deezer song only
    says its album's id and title"""
    album = {"id": ALBUM_ID, "name": TITLE, "images": []}
    if artists is not None:
        album.update(release_date="2019-11-15", album_type="album", total_tracks=11,
                     artists=copy.deepcopy(artists))
    return {**album, **over}


def _song(album):
    return {"id": "9001", "name": SONG, "artists": [{"name": SINGER}], "album": album,
            "track_number": 1, "disc_number": 1, "duration_ms": 125000, "source": "deezer"}


def _task(monkeypatch, playlist_id, rows, **batch_over):
    """the batch worker's own task for the song"""
    monkeypatch.setattr("database.music_database.MusicDatabase", lambda: batch._FakeDB())
    batch._seed_batch("B", **batch_over)
    master.run_full_missing_tracks_process("B", playlist_id, rows, batch._build_deps())
    return download_batches["B"]["queue"][0]


def _page(monkeypatch, album, artist):
    return _task(monkeypatch, "artist_album_1", [_song(album)], is_album_download=True,
                 album_context=copy.deepcopy(album), artist_context=artist)


def _wish(monkeypatch, song):
    return _task(monkeypatch, "wishlist", [{**song, "spotify_data": copy.deepcopy(song)}])


def _retry(monkeypatch, album):
    """the wish a failed album download leaves, tried again"""
    failed = download_tasks[_page(monkeypatch, album, {"name": FIRST})]["track_info"]
    return _wish(monkeypatch, ensure_wishlist_track_format(failed))


def _playlist(monkeypatch, album):
    return _task(monkeypatch, "deezer_1", [_song(album)])


WAYS = {
    "album window, opened on the first artist": lambda m, a: _page(m, a, {"id": "11", "name": FIRST}),
    "album window, opened on the second artist": lambda m, a: _page(m, a, {"id": "22", "name": SECOND}),
    "album window, both names on one line": lambda m, a: _page(m, a, {"name": f"{FIRST} & {SECOND}"}),
    "wishlist": lambda m, a: _wish(m, _song(a)),
    "wishlist, after a failed album download": _retry,
    "playlist": _playlist,
}


def _transfer(task_id, album, db):
    track = transfer._Track(name=SONG, album=album["name"], artists=[SINGER], id="9001")
    assert candidates.attempt_download_with_candidates(
        task_id, [transfer._Candidate(filename="a.flac")], track, batch_id="B",
        deps=transfer._build_deps(db=db))
    return matched_downloads_context["user1::a.flac"]


def _from_staging(task_id, album, tmp_path):
    source = tmp_path / "staging" / f"{SONG}.flac"
    source.parent.mkdir(exist_ok=True)
    source.write_bytes(b"x")
    deps = local_files._build_deps(transfer_path=str(tmp_path / "transfer"), staging_files=[
        {"full_path": str(source), "title": SONG, "artist": SINGER}])
    track = local_files._Track(name=SONG, album=album["name"], artists=[SINGER])
    assert staging.try_staging_match(task_id, "B", track, deps)
    return matched_downloads_context[f"staging_{task_id}"]


class _Config:
    def __init__(self, tmp_path, mode):
        self.values = {
            "soulseek.transfer_path": str(tmp_path), "file_organization.enabled": True,
            "file_organization.templates": {"album_path": "$albumartist/$year - $album/$track - $title"},
            "file_organization.collab_artist_mode": mode, "metadata_enhancement.embed_album_art": False}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def get_active_media_server(self):
        return "primary"


def _filed(monkeypatch, tmp_path, context, mode="first"):
    """(folder and file, album artist tag, every album artist, album tag)"""
    context = normalize_import_context(copy.deepcopy(context))
    config = _Config(tmp_path, mode)
    knows = knowledge(is_artist=lambda n: False, is_act=lambda n: False)
    monkeypatch.setattr(import_paths, "_get_config_manager", lambda: config)
    monkeypatch.setattr(import_paths, "_get_album_tracks_for_source", lambda *a: None)
    monkeypatch.setattr(import_paths, "credit_knowledge", knows)
    song = get_import_track_info(context)
    verdict = tags.evaluate_batch_album_distrust(
        get_import_original_search(context), song, get_import_context_album(context),
        song.get("_explicit_artist_context"))
    assert not verdict["distrusted"], verdict["reason"]
    artist = get_import_context_artist(context)
    album = {"is_album": True, "album_name": get_import_context_album(context)["name"],
             "track_number": 1, "disc_number": 1}
    path, _ = import_paths.build_final_path_for_track(
        copy.deepcopy(context), artist, dict(album), ".flac", create_dirs=False)
    with patch.object(tags, "get_config_manager", return_value=config), \
            patch.object(tags, "credit_knowledge", knows):
        written = tags.extract_source_metadata(copy.deepcopy(context), artist, dict(album))
    return (os.path.relpath(path, tmp_path), written["album_artist"],
            written["_album_artists_list"], written["album"])


@pytest.fixture
def no_answer(monkeypatch):
    """the service is down: every album lookup comes back empty"""
    asked = []
    monkeypatch.setattr("core.metadata.album_tracks.get_album_for_source",
                        lambda source, album_id, **_k: asked.append((source, album_id)))
    return asked


@pytest.fixture(scope="module")
def empty_library(tmp_path_factory):
    from database.music_database import MusicDatabase
    path = tmp_path_factory.mktemp("library") / "empty.db"
    MusicDatabase(database_path=str(path))
    return path


@pytest.fixture
def library(tmp_path, monkeypatch, empty_library):
    from database.music_database import MusicDatabase
    path = tmp_path / "library.db"
    with closing(sqlite3.connect(empty_library)) as src, closing(sqlite3.connect(path)) as dst:
        src.backup(dst)
    db = MusicDatabase(database_path=str(path))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: db)
    return db


def _holds(db, *, artist=FIRST, title=TITLE, release_id=ALBUM_ID, credit=CREDIT, provider="deezer",
           type_known=True, **over):
    """the library has another song of the release, filed as ``artist``'s"""
    with db._get_connection() as conn:
        track = seed_library_track(conn, artist=artist, album=title, title="Into the Unknown",
                                   server_source="soulsync", file_path="/music/into.flac")
        album = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (track,)).fetchone()[0]
        columns = {"release_date": "2019-11-15", "expected_track_count": 11, "album_type": "album", **over}
        columns |= ({"spotify_id": release_id} if provider == "spotify"
                    else {"external_ids": json.dumps({provider: release_id})})
        conn.execute(f"UPDATE lib2_albums SET {','.join(f'{c}=?' for c in columns)} WHERE id=?",
                     (*columns.values(), album))
        # after the type: writing one counts as somebody having named it
        conn.execute("UPDATE lib2_albums SET album_type_known=? WHERE id=?", (int(type_known), album))
        if credit is not None:
            release_credit.record(conn, album, provider, release_id, title=title, artists=credit,
                                  asked=bool(credit))
        conn.commit()
    return album


@pytest.mark.parametrize("mode", ["first", "all"])
@pytest.mark.parametrize("arrives", ["transfer", "staging"])
@pytest.mark.parametrize("way", list(WAYS))
def test_every_way_in_files_and_tags_the_album_alike(monkeypatch, tmp_path, no_answer, way, arrives, mode):
    album = _album()
    task = WAYS[way](monkeypatch, album)
    context = (_transfer(task, album, transfer._FakeDB()) if arrives == "transfer"
               else _from_staging(task, album, tmp_path))
    assert _filed(monkeypatch, tmp_path, context, mode) == (FOLDER, FIRST, [FIRST, SECOND], TITLE)
    assert no_answer == []   # a request that says everything asks nobody


LEAN_WAYS = {"wishlist": WAYS["wishlist"], "playlist": WAYS["playlist"]}


@pytest.mark.parametrize("arrives", ["transfer", "staging"])
@pytest.mark.parametrize("way", list(LEAN_WAYS))
def test_a_service_that_is_down_makes_no_second_artist_for_an_album_that_is_here(
        monkeypatch, tmp_path, no_answer, library, way, arrives):
    _holds(library)
    album = _album(None)
    task = LEAN_WAYS[way](monkeypatch, album)
    context = _transfer(task, album, library) if arrives == "transfer" else _from_staging(task, album, tmp_path)
    assert no_answer == [("deezer", ALBUM_ID)]   # the service is asked first
    assert _filed(monkeypatch, tmp_path, context) == (FOLDER, FIRST, [FIRST, SECOND], TITLE)


@pytest.mark.parametrize("arrives", ["transfer", "staging"])
def test_an_answer_from_the_service_wins_over_the_library(monkeypatch, tmp_path, library, arrives):
    """the library may still file it as somebody it only guessed"""
    _holds(library, artist="Idina Menzel", credit=None, release_date="2020-01-01")
    monkeypatch.setattr("core.metadata.album_tracks.get_album_for_source", lambda *a, **k: _album())
    album = _album(None)
    task = _playlist(monkeypatch, album)
    context = _transfer(task, album, library) if arrives == "transfer" else _from_staging(task, album, tmp_path)
    assert _filed(monkeypatch, tmp_path, context)[:3] == (FOLDER, FIRST, [FIRST, SECOND])


def _down(monkeypatch, tmp_path, library, album):
    return _filed(monkeypatch, tmp_path, _transfer(_playlist(monkeypatch, album), album, library))


@pytest.mark.parametrize("arrives", ["transfer", "staging"])
def test_an_album_that_names_nobody_is_the_artists_it_was_picked_on(
        monkeypatch, tmp_path, no_answer, library, arrives):
    """not the singer of whichever song comes first"""
    album = _album([])
    task = _page(monkeypatch, album, {"id": "11", "name": FIRST})
    context = _transfer(task, album, library) if arrives == "transfer" else _from_staging(task, album, tmp_path)
    assert context["spotify_album"]["artists"] == [{"name": FIRST}]
    # (the list tag is only written when there is more than one)
    assert _filed(monkeypatch, tmp_path, context) == (FOLDER, FIRST, [], TITLE)


def test_nobody_knows_the_album_and_the_singer_stands_in(monkeypatch, tmp_path, no_answer, library):
    assert _down(monkeypatch, tmp_path, library, _album(None))[1] == SINGER


@pytest.mark.parametrize("held", [
    dict(title="Frozen II (Deluxe Edition)", release_id=DELUXE_ID),   # another edition
    dict(title="Songs of the North"),                                 # a stranger's id on the row
    dict(release_id=DELUXE_ID),                                       # the same name, another release
])
def test_only_this_very_release_answers(monkeypatch, tmp_path, no_answer, library, held):
    _holds(library, **held)
    assert _down(monkeypatch, tmp_path, library, _album(None))[1] == SINGER


def test_an_id_a_search_left_on_a_row_proves_nothing(monkeypatch, tmp_path, no_answer, library):
    """a cover act's "Frozen II" that a search by title gave the original's id"""
    _holds(library, artist="Reel Karaoke Crew", credit=None)
    assert _down(monkeypatch, tmp_path, library, _album(None))[1] == SINGER


def test_what_a_person_said_comes_before_what_the_service_said(monkeypatch, tmp_path, no_answer, library):
    album = _holds(library)
    with library._get_connection() as conn:
        release_credit.record(conn, album, release_credit.PERSON, release_credit.PERSON,
                              title=TITLE, artists=[SECOND])
        conn.commit()
    assert _down(monkeypatch, tmp_path, library, _album(None))[1] == SECOND


def test_a_release_the_library_named_nobody_for_is_whose_it_is_filed_as(
        monkeypatch, tmp_path, no_answer, library):
    """an earlier song of it came in while the service was down too"""
    _holds(library, artist="Idina Menzel", credit=[])
    assert _down(monkeypatch, tmp_path, library, _album(None))[1] == "Idina Menzel"


def test_the_library_fills_only_what_is_missing(library):
    from core.downloads.album_context import complete_album_context
    _holds(library, album_type="compilation")
    with patch("core.metadata.album_tracks.get_album_for_source", return_value=None):
        album = {**_album(None), "release_date": "2019-11-22", "artists": []}
        complete_album_context(album, {"source": "deezer"}, SINGER)
        assert (album["release_date"], album["total_tracks"], album["album_type"]) == \
            ("2019-11-22", 11, "compilation")
        assert [a["name"] for a in album["artists"]] == [FIRST, SECOND]


def test_a_type_the_library_only_guessed_is_not_handed_on(library):
    from core.downloads.album_context import complete_album_context
    _holds(library, album_type="single", type_known=False)
    with patch("core.metadata.album_tracks.get_album_for_source", return_value=None):
        album = _album(None)
        complete_album_context(album, {"source": "deezer"}, SINGER)
    assert album["album_type"] == "album" and album["_album_type_known"] is False


def test_a_spotify_release_is_found_by_its_own_id(monkeypatch, library):
    """spotify's album is asked for later, by the song. the library is free"""
    from core.downloads.album_context import complete_album_context
    _holds(library, provider="spotify", release_id="4GqzRMuPrvYLTlfuTn3G5I")
    album = {"id": "4GqzRMuPrvYLTlfuTn3G5I", "name": TITLE}
    complete_album_context(album, {"source": "spotify"}, SINGER)
    assert [a["name"] for a in album["artists"]] == [FIRST, SECOND]


@pytest.mark.parametrize("placeholder", ["from_sync_modal", "staging", "explicit_album", "wishlist_album", "", None])
def test_a_placeholder_is_no_release(monkeypatch, library, placeholder):
    from core.downloads.album_context import complete_album_context
    monkeypatch.setattr(release_credit, "known_release", lambda *a: pytest.fail("asked for a placeholder"))
    album = {"id": placeholder, "name": TITLE}
    complete_album_context(album, {"source": "deezer"}, SINGER)
    assert album["artists"] == [{"name": SINGER}]


def test_a_library_that_cannot_be_read_stops_no_download(monkeypatch, tmp_path, no_answer):
    class Broken(transfer._FakeDB):
        def _get_connection(self):
            raise RuntimeError("database is locked")
    album = _album(None)
    context = _transfer(_playlist(monkeypatch, album), album, Broken())
    assert context["spotify_album"]["artists"] == [{"name": SINGER}]

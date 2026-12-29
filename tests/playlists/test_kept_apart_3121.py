"""a playlist kept out of the library (core/playlists/apart.py): its songs get a
folder of their own, play, and come into the library when somebody wants them.

what must never happen: a file lost on the way in, a song somebody asked for in
the library ending up apart, another profile playing or saving them, and a
delete outside that folder."""

from __future__ import annotations

import json
import os
import time

import pytest

from core.playlists import apart
from core.playlists import user_playlists as up
from database.music_database import MusicDatabase


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.delenv(apart.FOLDER_ENV, raising=False)
    out = MusicDatabase(database_path=str(tmp_path / "music.db"))
    yield out
    apart._reset_for_tests()


def _song(n, title, artist="June Reed", album="Night Bus", ms=200_000, **more):
    return {"id": f"sp{n}", "name": title, "artists": [{"name": artist}], "album": {"name": album, "id": f"al{n}"},
            "duration_ms": ms, **more}


def _row(track):
    return {"source_track_id": track["id"], "track_name": track["name"], "artist_name": track["artists"][0]["name"],
            "album_name": track["album"]["name"], "duration_ms": track["duration_ms"]}


@pytest.fixture
def mix(db):
    """a mix kept out of the library, with three songs"""
    songs = [_song(1, "River Lights"), _song(2, "Two Lane Road", "Delta Choir"), _song(3, "Night Shift", explicit=True)]
    pid = db.mirror_playlist(source="spotify", source_playlist_id="mix1", name="Weekly mix",
                             tracks=[_row(s) for s in songs], profile_id=1)
    assert db.update_mirrored_playlist_preferences(pid, profile_id=1, kept_apart=True) == "ok"
    return {"id": pid, "songs": songs, "ref": f"auto_mirror_{pid}"}


def _wish(db, track, ref=None, **more):
    info = {"playlist_id": ref, "playlist_name": "Weekly mix"} if ref else {}
    return db.add_to_wishlist_detailed(track_data=dict(track), source_type="playlist" if ref else "manual",
                                       source_info=info, profile_id=1, **more)


def _wishes(db):
    with db._get_connection() as conn:
        return {r[0].split("::")[0]: json.loads(r[1] or "{}") for r in conn.execute(
            "SELECT spotify_track_id, source_info FROM wishlist_tracks").fetchall()}


def _download(tmp_path, track, name=None, size=5000):
    file = tmp_path / "downloads" / (name or f"{track['id']}.flac")
    file.parent.mkdir(exist_ok=True)
    file.write_bytes(b"fLaC" + os.urandom(size))
    return str(file), {"profile_id": 1, "track_info": {**track, apart.KEY: True, "source_info": {apart.ON: 1}},
                       "search_result": {"filename": file.name}}


def _keep(db, tmp_path, track, **more):
    path, context = _download(tmp_path, track, **more)
    return apart.take_in(db, context, path)


# ── the wish ─────────────────────────────────────────────────────────────

def test_a_wish_for_such_a_playlist_asks_nothing_of_the_library(db, mix):
    assert _wish(db, mix["songs"][0], mix["ref"])["created"]
    assert _wishes(db)["sp1"][apart.ON] == mix["id"]
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_tracks").fetchone()[0] == 0
    # a wish of the usual kind still puts the song in the catalogue
    _wish(db, mix["songs"][1])
    with db._get_connection() as conn:
        assert conn.execute("SELECT title FROM lib2_tracks").fetchall()[0][0] == "Two Lane Road"


def test_the_same_song_wanted_in_the_library_wins_whichever_came_first(db, mix):
    first, second = mix["songs"][:2]
    _wish(db, first, mix["ref"])
    _wish(db, first)                      # then by hand
    assert apart.ON not in _wishes(db)["sp1"]
    _wish(db, second)
    said = _wish(db, second, mix["ref"])  # then by the mix
    assert said["status"] == "skipped" and apart.ON not in _wishes(db)["sp2"]
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_tracks").fetchone()[0] == 2


def test_a_playlist_without_the_switch_is_as_ever(db):
    pid = db.mirror_playlist(source="spotify", source_playlist_id="p2", name="Plain", tracks=[], profile_id=1)
    _wish(db, _song(9, "Plain Song"), f"auto_mirror_{pid}")
    assert apart.ON not in _wishes(db)["sp9"]
    assert apart.for_batch(db, 1, ref=f"auto_mirror_{pid}") is None


# ── the download ─────────────────────────────────────────────────────────

def test_a_download_gets_a_folder_of_its_own(db, mix, tmp_path):
    song = mix["songs"][0]
    _wish(db, song, mix["ref"])
    batch = apart.for_batch(db, 1)
    track = {**song, "source_info": _wishes(db)["sp1"]}
    assert batch.here(track) is None
    batch.mark(track)
    assert track[apart.KEY] is True
    path, context = _download(tmp_path, song)
    kept = apart.take_in(db, context, path)
    assert kept == str(tmp_path / "_flows" / "1" / "June Reed - River Lights.flac")
    assert os.path.isfile(kept) and not os.path.exists(path)
    assert _wishes(db) == {}
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_tracks").fetchone()[0] == 0
    # the next sync doesn't ask for it again, and a new run doesn't either
    assert _wish(db, song, mix["ref"])["status"] == "satisfied" and _wishes(db) == {}
    assert batch.here(track)["title"] == "River Lights"


def test_a_playlist_run_by_hand_marks_its_songs(db, mix):
    batch = apart.for_batch(db, 1, ref="mix1", name="Weekly mix", source="spotify")
    track = dict(mix["songs"][1])
    batch.mark(track)
    assert track[apart.KEY]
    # another profile's run knows nothing of it
    other = db.create_profile("Ann")
    assert apart.for_batch(db, other, ref="mix1", source="spotify").playlist is None


def test_a_song_wanted_in_the_library_by_then_goes_there(db, mix, tmp_path):
    song = mix["songs"][0]
    path, context = _download(tmp_path, song)
    _wish(db, song)
    assert apart.take_in(db, context, path) is None
    assert os.path.exists(path) and "sp1" in _wishes(db)


def test_two_songs_of_the_same_name_and_the_same_song_again(db, mix, tmp_path):
    a = _keep(db, tmp_path, _song(21, "Intro", album="First", ms=60_000))
    b = _keep(db, tmp_path, _song(22, "Intro", album="Second", ms=240_000))
    assert os.path.isfile(a) and os.path.isfile(b) and a != b
    c = _keep(db, tmp_path, _song(21, "Intro", album="First", ms=60_000))
    assert os.path.isfile(c) and os.path.isfile(b) and not os.path.exists(a)
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM apart_songs").fetchone()[0] == 2


def test_a_move_that_fails_leaves_the_download_and_no_row(db, mix, tmp_path, monkeypatch):
    from core.imports import file_ops
    path, context = _download(tmp_path, mix["songs"][0])
    monkeypatch.setattr(file_ops, "safe_move_file", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        apart.take_in(db, context, path)
    assert os.path.exists(path)
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM apart_songs").fetchone()[0] == 0


# ── playing ──────────────────────────────────────────────────────────────

def test_it_plays_for_its_own_profile_only(db, mix, tmp_path, monkeypatch):
    from core.player import song_convert
    monkeypatch.setattr(song_convert, "available", lambda: False)
    kept = _keep(db, tmp_path, mix["songs"][0])
    by_name = {"title": "River Lights", "artist": "June Reed", "album": "", "duration_ms": 201_000}
    found = apart.offer(db, 1, by_name)
    assert found["clip"] is False and found["mime"] == "audio/flac" and apart.is_ours(found["key"])
    assert apart.sound(db, 1, found["key"]) == (kept, "audio/flac")
    assert apart.offer(db, 1, by_name, asked=found["apart"], kbps=128)["key"].endswith("k128")
    other = db.create_profile("Ann")
    assert apart.offer(db, other, by_name) is None and apart.offer(db, other, by_name, asked=found["apart"]) is None
    assert apart.sound(db, other, found["key"]) is None
    # another version of it isn't it
    assert apart.offer(db, 1, {**by_name, "title": "River Lights (Live)"}) is None
    os.remove(kept)
    assert apart.offer(db, 1, by_name) is None and apart.sound(db, 1, found["key"]) is None


def test_a_clean_profile_never_gets_an_explicit_one(db, mix, tmp_path):
    _keep(db, tmp_path, mix["songs"][2])
    song = {"title": "Night Shift", "artist": "June Reed", "duration_ms": 200_000}
    key = apart.offer(db, 1, song)["key"]
    assert apart.offer(db, 1, song, clean=True) is None and apart.sound(db, 1, key, clean=True) is None


def test_a_list_says_which_ones_they_are(db, mix, tmp_path):
    _keep(db, tmp_path, mix["songs"][1])
    songs = [{"title": s["name"], "artist": s["artists"][0]["name"], "duration_ms": 200_000} for s in mix["songs"]]
    apart.mark(db, 1, songs)
    assert [bool(s.get("apart")) for s in songs] == [False, True, False]
    assert apart.about(db, db.get_mirrored_playlist(mix["id"])) == {"on": True, "refused": None, "songs": 1, "bytes": 5004}


def test_the_sync_page_doesnt_call_them_not_downloaded(db, mix, tmp_path):
    from api.mirrored_playlists import _stamp_track_statuses
    _keep(db, tmp_path, mix["songs"][0])
    # the third is only found by what it was matched to
    _keep(db, tmp_path, _song(9, "Night Shift (2011 Remaster)", "J. Reed", ms=244_000))
    with db._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlist_tracks SET extra_data = ? WHERE position = 3",
                     (json.dumps({"discovered": True, "matched_data": {"id": "sp9", "name": "Night Shift (2011 Remaster)",
                                                                       "artists": [{"name": "J. Reed"}]}}),))
        conn.commit()

    def statuses(viewer=None):
        playlist = db.get_mirrored_playlist(mix["id"])
        playlist["tracks"] = db.get_mirrored_playlist_tracks(mix["id"])
        _stamp_track_statuses(db, playlist, viewer=viewer)
        return [t["status"] for t in playlist["tracks"]], playlist["status_counts"]["apart"]
    assert statuses() == (["apart", "unchecked", "apart"], 2)
    # a member who follows it doesn't have them
    assert statuses(viewer=2) == (["unchecked"] * 3, 0)
    # and in the library is in the library
    with db._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlist_tracks SET extra_data = ? WHERE position = 1", (json.dumps({"in_library": True}),))
        conn.commit()
    assert statuses()[0][0] == "in_library"


# ── into the library ─────────────────────────────────────────────────────

@pytest.fixture
def importer(db, tmp_path, monkeypatch):
    """the normal import, as this module sees it. ``ok`` False: it refuses"""
    said = {"ok": True, "got": []}

    def run(key, context, path):
        said["got"].append({"context": context, "bytes": open(path, "rb").read(), "path": path})
        if said["ok"]:
            context["_pipeline_import_succeeded"] = True
            os.replace(path, tmp_path / os.path.basename(path))
    monkeypatch.setitem(apart._deps, "importer", run)
    monkeypatch.setattr(apart, "save", lambda _db, ids: len([apart.import_one(_db, i) for i in ids]))
    return said


def test_a_like_brings_it_in(db, mix, tmp_path, importer):
    kept = _keep(db, tmp_path, mix["songs"][0])
    bytes_ = open(kept, "rb").read()
    up.like(db, 1, [{"track_name": "River Lights", "artist_name": "June Reed", "duration_ms": 200_000}])
    [got] = importer["got"]
    assert got["bytes"] == bytes_ and got["context"]["track_info"]["id"] == "sp1"
    # as a song somebody picked: a rotating playlist would delete it again
    assert apart.KEY not in got["context"]["track_info"] and "source_info" not in got["context"]["track_info"]
    assert got["context"]["_skip_quarantine_check"] == "all"
    # it isn't kept apart any more, and whoever plays it can still do so for a while
    assert apart.offer(db, 1, {"title": "River Lights", "artist": "June Reed"}) is None
    assert apart.of_playlist(db, db.get_mirrored_playlist(mix["id"])) == []
    assert apart.sound(db, 1, "a1") == (kept, "audio/flac")
    now = time.time()
    apart.sweep(db, now)
    assert os.path.isfile(kept)
    apart.sweep(db, now + apart.SAVED_SECONDS + 60)
    assert not os.path.exists(kept) and apart.sound(db, 1, "a1") is None
    # and it isn't brought in twice
    assert len(importer["got"]) == 1


def test_a_wish_of_any_other_kind_brings_it_in(db, mix, tmp_path, importer):
    _keep(db, tmp_path, mix["songs"][0])
    _wish(db, mix["songs"][0])
    assert len(importer["got"]) == 1
    # a run that got there first does the same instead of downloading it
    _keep(db, tmp_path, mix["songs"][1])
    assert apart.for_batch(db, 1).here({**mix["songs"][1], "source_info": {}})
    assert len(importer["got"]) == 2


def test_an_import_that_refuses_loses_nothing(db, mix, tmp_path, importer):
    importer["ok"] = False
    kept = _keep(db, tmp_path, mix["songs"][0])
    up.like(db, 1, [{"track_name": "River Lights", "artist_name": "June Reed"}])
    assert len(importer["got"]) == 1 and os.path.isfile(kept)
    assert apart.offer(db, 1, {"title": "River Lights", "artist": "June Reed"})
    assert not (tmp_path / "_flows" / ".saving" / "1").exists()
    # wished for in the library: the usual download is the way then
    batch = apart.for_batch(db, 1)
    assert batch.here({**mix["songs"][0], "source_info": {}}) is None
    assert batch.here({**mix["songs"][0], "source_info": {apart.ON: mix["id"]}})


def test_switched_off_everything_comes_in(db, mix, tmp_path, importer):
    for song in mix["songs"][:2]:
        _keep(db, tmp_path, song)
    _wish(db, mix["songs"][2], mix["ref"])
    db.update_mirrored_playlist_preferences(mix["id"], profile_id=1, kept_apart=False)
    assert apart.turned(db, db.get_mirrored_playlist(mix["id"]), False) == 2
    assert len(importer["got"]) == 2 and apart.ON not in _wishes(db)["sp3"]


# ── leaving ──────────────────────────────────────────────────────────────

def test_a_song_that_left_goes_a_day_later(db, mix, tmp_path):
    a, b = (_keep(db, tmp_path, s) for s in mix["songs"][:2])
    now = time.time()
    assert apart.sweep(db, now) == {"left": 0, "removed": 0, "owned": 0}
    db.mirror_playlist(source="spotify", source_playlist_id="mix1", name="Weekly mix",
                       tracks=[_row(mix["songs"][1])], profile_id=1)
    assert db.get_mirrored_playlist(mix["id"])["kept_apart"] is True        # a refresh keeps the switch
    assert apart.sweep(db, now)["left"] == 1 and os.path.isfile(a)
    assert apart.sweep(db, now + apart.GRACE_SECONDS - 60)["removed"] == 0
    assert apart.sweep(db, now + apart.GRACE_SECONDS + 60)["removed"] == 1
    assert not os.path.exists(a) and os.path.isfile(b)


def test_one_that_came_back_in_time_stays(db, mix, tmp_path):
    kept, now = _keep(db, tmp_path, mix["songs"][0]), time.time()
    rows = [_row(s) for s in mix["songs"]]
    db.mirror_playlist(source="spotify", source_playlist_id="mix1", name="Weekly mix", tracks=rows[1:], profile_id=1)
    apart.sweep(db, now)
    db.mirror_playlist(source="spotify", source_playlist_id="mix1", name="Weekly mix", tracks=rows, profile_id=1)
    apart.sweep(db, now + apart.GRACE_SECONDS * 3)
    assert os.path.isfile(kept)


def test_a_deleted_playlist_takes_its_songs_along(db, mix, tmp_path):
    kept, now = _keep(db, tmp_path, mix["songs"][0]), time.time()
    with db._get_connection() as conn:
        conn.execute("DELETE FROM mirrored_playlists WHERE id = ?", (mix["id"],))
        conn.commit()
    apart.sweep(db, now)
    apart.sweep(db, now + apart.GRACE_SECONDS + 1)
    assert not os.path.exists(kept)


def test_one_the_library_has_by_now_goes_soon(db, mix, tmp_path):
    kept = _keep(db, tmp_path, mix["songs"][0])
    from core.text.normalize import artist_name_key
    with db._get_connection() as conn:
        artist = conn.execute("INSERT INTO lib2_artists (name, name_key) VALUES ('June Reed', ?)",
                              (artist_name_key("June Reed"),)).lastrowid
        album = conn.execute("INSERT INTO lib2_albums (title, primary_artist_id) VALUES ('Night Bus', ?)", (artist,)).lastrowid
        track = conn.execute("INSERT INTO lib2_tracks (title, album_id, duration) VALUES ('River Lights', ?, 200000)", (album,)).lastrowid
        conn.execute("INSERT INTO lib2_track_files (track_id, path, file_state) VALUES (?, '/m/a.flac', 'active')", (track,))
        conn.commit()
    now = time.time()
    assert apart.sweep(db, now)["owned"] == 1 and apart.offer(db, 1, {"title": "River Lights", "artist": "June Reed"}) is None
    assert apart.sweep(db, now + apart.SAVED_SECONDS + 60) == {"left": 0, "removed": 1, "owned": 0}
    assert not os.path.exists(kept)


def test_a_file_outside_the_folder_is_never_deleted(db, mix, tmp_path, monkeypatch):
    kept = _keep(db, tmp_path, mix["songs"][0])
    monkeypatch.setenv(apart.FOLDER_ENV, str(tmp_path / "elsewhere"))
    (tmp_path / "elsewhere").mkdir()
    with db._get_connection() as conn:
        conn.execute("DELETE FROM mirrored_playlists")
        conn.commit()
    now = time.time()
    apart.sweep(db, now)
    apart.sweep(db, now + apart.GRACE_SECONDS + 1)
    assert os.path.isfile(kept)


def test_a_folder_that_isnt_there_right_now_loses_no_rows(db, mix, tmp_path):
    _keep(db, tmp_path, mix["songs"][0])
    os.replace(tmp_path / "_flows", tmp_path / "unplugged")
    apart.sweep(db, time.time() + apart.GRACE_SECONDS * 9)
    os.replace(tmp_path / "unplugged", tmp_path / "_flows")
    assert apart.offer(db, 1, {"title": "River Lights", "artist": "June Reed"})


def test_a_server_that_moved_has_its_songs(db, mix, tmp_path, monkeypatch):
    _keep(db, tmp_path, mix["songs"][0])
    os.replace(tmp_path / "_flows", tmp_path / "new place")
    monkeypatch.setenv(apart.FOLDER_ENV, str(tmp_path / "new place"))
    assert apart.offer(db, 1, {"title": "River Lights", "artist": "June Reed"})


# ── which playlists ──────────────────────────────────────────────────────

def test_the_ones_that_cant_be_say_why(db):
    liked = up.liked_playlist(db, 1, create=True)
    assert "Liked Songs" in apart.refusal(liked)
    assert apart.refusal({"is_request_list": True}) and apart.refusal({"organize_by_playlist": True, "source": "spotify"})
    assert apart.refusal({"source": "soulsync_mix"}) is None

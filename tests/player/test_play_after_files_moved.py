"""/api/library/play for a queue saved before the files moved: the row's
lib2_track_id finds the song's file where it is now, and only for a song the
profile may play."""

from __future__ import annotations

import pytest

web_server = pytest.importorskip("web_server")

from core.player.sources import music  # noqa: E402
from database.music_database import MusicDatabase  # noqa: E402
from tests import lib2_seed  # noqa: E402

OLD = "/music/Before/01 Song.flac"


@pytest.fixture
def lib(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "m.db"))
    monkeypatch.setattr(web_server, "get_database", lambda: db)
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: db)
    monkeypatch.setattr(web_server, "_build_library_stream_url", lambda *a, **k: None)
    # no library folders to look in: a path is there or it isn't
    monkeypatch.setattr(web_server, "_resolve_library_file_path",
                        lambda p: p if (tmp_path / "now").as_posix() in str(p) else None)
    # what /stream/audio serves, as text
    monkeypatch.setattr(web_server, "_serve_audio_file_with_range", lambda path, **kw: str(path))
    monkeypatch.setattr(music, "_scope", lambda: "shared")
    monkeypatch.setattr(music, "hides_explicit", lambda: False)
    return lib2_seed.row_conn(str(tmp_path / "m.db"))


@pytest.fixture
def on_disk(tmp_path):
    def make(name):
        path = tmp_path / "now" / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x")
        return path.as_posix()
    return make


def _play(track, sent):
    """(status, the file /stream/audio serves after it)"""
    c = web_server.app.test_client()
    r = c.post("/api/library/play", json={"file_path": sent, "title": "Song", "lib2_track_id": track})
    return r.status_code, c.get("/stream/audio").get_data(as_text=True) if r.status_code == 200 else None


def _fade(track, sent):
    """(status, the file crossfade gets for the next song)"""
    r = web_server.app.test_client().get(
        "/stream/library-audio", query_string={"path": sent, "lib2_track_id": track})
    return r.status_code, r.get_data(as_text=True) if r.status_code == 200 else None


def test_a_row_with_the_old_path_plays_the_file_where_it_is_now(lib, on_disk):
    now = on_disk("01 - Song.flac")
    track = lib2_seed.track(lib, "Artist", "Album", "Song", path=now)
    lib.commit()

    assert _play(track, OLD) == (200, now)
    assert _fade(track, OLD) == (200, now)


def test_a_file_picked_out_of_two_is_the_one_that_plays(lib, on_disk):
    # the other copy is the better one, but this one was asked for
    flac, mp3 = on_disk("Song.flac"), on_disk("Song.mp3")
    track = lib2_seed.track(lib, "Artist", "Album", "Song", path=flac)
    lib.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?, ?, 0)", (track, mp3))
    lib.execute("UPDATE lib2_track_files SET quality_tier='lossless' WHERE path=?", (flac,))
    lib.commit()

    assert _play(track, mp3) == (200, mp3)


def test_a_file_only_the_resolver_finds_is_still_the_one_that_plays(lib, on_disk, monkeypatch):
    # stored under another mount: the path sent is one of its files, so the
    # better copy doesn't take its place
    flac, mp3 = on_disk("Song.flac"), on_disk("Song.mp3")
    track = lib2_seed.track(lib, "Artist", "Album", "Song", path=flac)
    lib.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?, '/nas/Song.mp3', 0)", (track,))
    lib.commit()
    monkeypatch.setattr(web_server, "_resolve_library_file_path", lambda p: mp3 if p == "/nas/Song.mp3" else p)

    assert _play(track, "/nas/Song.mp3") == (200, mp3)


def test_a_song_of_another_library_is_not_played_by_its_id(lib, on_disk, monkeypatch):
    track = lib2_seed.track(lib, "Artist", "Album", "Song", path=on_disk("Song.flac"))
    lib.commit()
    # this profile keeps a library of its own, and it isn't in it
    monkeypatch.setattr("core.library_scope.any_own_library_exists", lambda: True)
    monkeypatch.setattr(music, "_scope", lambda: 7)

    assert _play(track, OLD) == (404, None)
    assert _fade(track, OLD) == (404, None)


def test_an_explicit_song_is_not_played_by_its_id(lib, on_disk, monkeypatch):
    track = lib2_seed.track(lib, "Artist", "Album", "Song", path=on_disk("Song.flac"), explicit=1)
    lib.commit()
    monkeypatch.setattr(music, "hides_explicit", lambda: True)

    assert _play(track, OLD) == (404, None)
    assert _fade(track, OLD) == (404, None)


def test_crossfade_uses_the_better_copy_play_uses(lib, on_disk, monkeypatch):
    better = on_disk("Better.flac")
    track = lib2_seed.track(lib, "Artist", "Album", "Song", path=on_disk("Song.mp3"))
    lib.commit()
    monkeypatch.setattr(music, "better_copy_file", lambda tid: {"path": better, "track_id": 9, "album": "B"})

    assert _play(track, OLD) == (200, better)
    assert _fade(track, OLD) == (200, better)


def test_an_id_that_is_nothing_changes_nothing(lib):
    for bad in ("abc", 999999):
        assert _play(bad, OLD) == (404, None)

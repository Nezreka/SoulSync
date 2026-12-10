"""#2561: a My Playlist can take back what a music app changed on its server
copy, instead of the next sync undoing it."""

import pytest

from core.playlists import server_edits as SE
from core.playlists import user_playlists as up
from database.music_database import MusicDatabase


@pytest.fixture()
def mdb(tmp_path):
    return MusicDatabase(database_path=str(tmp_path / "music.db"))


class _Found:
    def __init__(self, title, artist, album="Album", duration=200000):
        self.title, self.artist_name, self.track_artist = title, artist, None
        self.album_title, self.duration = album, duration


def _library(mdb, monkeypatch, known):
    """server id -> library song, as get_track_by_server_id answers"""
    monkeypatch.setattr(mdb, "get_track_by_server_id",
                        lambda sid, source: known.get(str(sid)))


def _synced(title, server_id, placement="on_playlist"):
    return {"track_name": title, "artist_name": "Artist",
            "extra_data": {"in_library": True, "library_track_id": server_id,
                           "library_track_id_kind": "server", "server_placement": placement}}


def _playlist(mdb, rows, keep=True):
    pid = up.create_playlist(mdb, 1, "Mine")
    pl = mdb.get_mirrored_playlist(pid)
    up._write(mdb, pl, rows)
    mdb.update_mirrored_playlist_preferences(pid, keep_server_edits=keep)
    return mdb.get_mirrored_playlist(pid)


def _titles(mdb, pid):
    return [t["track_name"] for t in mdb.get_mirrored_playlist_tracks(pid)]


def test_a_song_added_in_an_app_comes_back(mdb, monkeypatch):
    _library(mdb, monkeypatch, {"a": _Found("One", "Artist"), "n": _Found("New", "Other")})
    pl = _playlist(mdb, [_synced("One", "a")])
    out = SE.pull_server_edits(mdb, pl, ["a", "n"], "navidrome")
    assert out == {"added": 1, "removed": 0}
    assert _titles(mdb, pl["id"]) == ["One", "New"]
    # and it's known now: a second pull adds nothing
    assert SE.pull_server_edits(mdb, mdb.get_mirrored_playlist(pl["id"]), ["a", "n"], "navidrome") == {
        "added": 0, "removed": 0}


def test_a_song_removed_in_an_app_comes_off(mdb, monkeypatch):
    _library(mdb, monkeypatch, {"a": _Found("One", "Artist"), "b": _Found("Two", "Artist")})
    pl = _playlist(mdb, [_synced("One", "a"), _synced("Two", "b")])
    assert SE.pull_server_edits(mdb, pl, ["a"], "navidrome") == {"added": 0, "removed": 1}
    assert _titles(mdb, pl["id"]) == ["One"]


def test_songs_soulsync_has_not_synced_yet_stay(mdb, monkeypatch):
    _library(mdb, monkeypatch, {"a": _Found("One", "Artist")})
    pl = _playlist(mdb, [_synced("One", "a"), {"track_name": "Fresh", "artist_name": "X"},
                         _synced("Unknown to the server", "z", placement="not_on_server")])
    assert SE.pull_server_edits(mdb, pl, ["a"], "navidrome") == {"added": 0, "removed": 0}
    assert _titles(mdb, pl["id"]) == ["One", "Fresh", "Unknown to the server"]


def test_a_rescanned_id_is_not_a_removal_or_a_second_copy(mdb, monkeypatch):
    # the server gave "One" a new id: the old one knows no library song now
    _library(mdb, monkeypatch, {"a2": _Found("One", "Artist")})
    pl = _playlist(mdb, [_synced("One", "a")])
    assert SE.pull_server_edits(mdb, pl, ["a2"], "navidrome") == {"added": 0, "removed": 0}
    assert _titles(mdb, pl["id"]) == ["One"]


def test_nothing_changes_without_the_switch_an_answer_or_on_an_empty_read(mdb, monkeypatch):
    _library(mdb, monkeypatch, {"a": _Found("One", "Artist"), "n": _Found("New", "Other")})
    off = _playlist(mdb, [_synced("One", "a")], keep=False)
    assert SE.pull_server_edits(mdb, off, ["a", "n"], "navidrome") == {"added": 0, "removed": 0}
    on = _playlist(mdb, [_synced("One", "a")])
    assert SE.pull_server_edits(mdb, on, None, "navidrome") == {"added": 0, "removed": 0}
    assert SE.pull_server_edits(mdb, on, [], "navidrome") == {"added": 0, "removed": 0}
    assert _titles(mdb, on["id"]) == ["One"]


def test_a_mirror_never_takes_server_edits(mdb, monkeypatch):
    _library(mdb, monkeypatch, {"n": _Found("New", "Other")})
    mdb.mirror_playlist(source="spotify", source_playlist_id="sp1", name="Theirs",
                        tracks=[{"track_name": "One", "artist_name": "Artist"}], profile_id=1)
    mirror = next(p for p in mdb.get_mirrored_playlists(profile_id=1) if p["source"] == "spotify")
    mirror = dict(mirror, keep_server_edits=True)
    assert SE.pull_server_edits(mdb, mirror, ["n"], "navidrome") == {"added": 0, "removed": 0}


def test_the_sync_takes_edits_back_before_it_writes(mdb, monkeypatch):
    """the handler reads the server copy first, under the playlist's sync name"""
    import types
    from core.automation.handlers import sync_playlist as H
    _library(mdb, monkeypatch, {"a": _Found("One", "Artist"), "n": _Found("New", "Other")})
    pl = _playlist(mdb, [_synced("One", "a")])
    asked = []
    deps = types.SimpleNamespace(
        get_database=lambda: mdb,
        config_manager=types.SimpleNamespace(get_active_media_server=lambda: "navidrome",
                                             get=lambda k, d=None: d),
        read_server_playlist_ids=lambda name, profile: asked.append((name, profile)) or (["a", "n"], "navidrome"),
        update_progress=lambda *a, **k: None,
        logger=types.SimpleNamespace(warning=print, debug=lambda *a, **k: None),
        load_sync_status_file=lambda: {},
        run_sync_task=lambda *a, **k: None,
    )
    try:
        H._sync_single_mirrored_playlist({"playlist_id": pl["id"]}, deps)
    except Exception:  # noqa: BLE001 - the sync after the pull isn't wired in this fixture
        pass
    assert asked and asked[0][1] == 1
    assert _titles(mdb, pl["id"]) == ["One", "New"]

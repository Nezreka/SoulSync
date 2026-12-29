"""songs of a playlist kept out of the library, in the player and in music apps
(core/playlists/apart.py): the list says so, they play from here, and one press
brings them into the library"""

from __future__ import annotations

import os

import pytest

web_server = pytest.importorskip("web_server")

from core.playlists import apart  # noqa: E402
from tests.subsonic.test_api import body, call, db, env, key  # noqa: E402,F401
from tests.test_friend_place import _client  # noqa: E402

FIND = "/api/player/music/missing"
SOUND = b"ID3" + bytes(range(256)) * 40


def _song(n, title, artist="June Reed", **more):
    return {"id": f"apart{n}", "name": title, "artists": [{"name": artist}], "duration_ms": 200_000,
            "album": {"name": "Night Bus", "id": f"al{n}"}, **more}


def _row(t):
    return {"source_track_id": t["id"], "track_name": t["name"], "artist_name": t["artists"][0]["name"],
            "album_name": t["album"]["name"], "duration_ms": t["duration_ms"]}


@pytest.fixture
def mix(tmp_path, monkeypatch):
    """a mix of three: two are kept, one of them explicit. one isn't here"""
    db_ = web_server.get_database()
    monkeypatch.setenv(apart.FOLDER_ENV, str(tmp_path / "flows"))
    made = []

    def make(who=1):
        songs = [_song(1, "River Lights"), _song(2, "Night Shift", explicit=True), _song(3, "Nobody Has It")]
        pid = db_.mirror_playlist(source="spotify", source_playlist_id=f"apart-{who}", name="Weekly mix",
                                  tracks=[_row(s) for s in songs], profile_id=who)
        db_.update_mirrored_playlist_preferences(pid, profile_id=who, kept_apart=True)
        for s in songs[:2]:
            file = tmp_path / f"{who}-{s['id']}.mp3"
            file.write_bytes(SOUND)
            assert apart.take_in(db_, {"profile_id": who, "track_info": {**s, apart.KEY: True}}, str(file))
        made.append(pid)
        return pid
    yield make
    with db_._get_connection() as conn:
        for pid in made:
            conn.execute("DELETE FROM mirrored_playlist_tracks WHERE playlist_id = ?", (pid,))
            conn.execute("DELETE FROM mirrored_playlists WHERE id = ?", (pid,))
        conn.execute("DELETE FROM apart_songs")
        conn.commit()
    apart._reset_for_tests()


def test_the_playlist_says_which_and_they_play_with_the_online_ones_off(mix):
    from core.player import settings
    from database.player_database import get_player_database
    pid = mix()
    said = _client().get(f"/api/player/playlists/{pid}").get_json()["playlist"]
    assert said["kept_apart"] is True
    songs = {s["title"]: s for s in said["songs"]}
    assert songs["River Lights"]["apart"] and "apart" not in songs["Nobody Has It"]
    settings.put(get_player_database(), 1, {"play_missing_songs": False})
    try:
        got = _client().post(FIND, json={"title": "River Lights", "artist": "June Reed",
                                         "apart": songs["River Lights"]["apart"]}).get_json()
    finally:
        settings.put(get_player_database(), 1, {"play_missing_songs": True})
    assert got["success"] and got["clip"] is False
    r = _client().get(got["url"])
    assert r.status_code == 200 and r.data == SOUND
    part = _client().get(got["url"], headers={"Range": "bytes=3-9"})
    assert part.status_code == 206 and part.data == SOUND[3:10]
    # a player that sends no headers
    assert web_server.app.test_client().get(got["stream_url"]).data == SOUND


def test_one_press_brings_them_in(mix, monkeypatch):
    asked = []
    monkeypatch.setattr(apart, "save", lambda _db, ids: asked.extend(ids) or len(asked))
    pid = mix()
    [song] = [s for s in _client().get(f"/api/player/playlists/{pid}").get_json()["playlist"]["songs"]
              if s["title"] == "River Lights"]
    keep = "/api/player/music/apart/keep"
    assert _client().post(keep, json={"songs": [song["apart"], 999999, "x"]}).get_json()["coming"] == 1
    assert asked == [song["apart"]]
    asked.clear()
    assert _client().post(keep, json={"playlist_id": pid}).get_json()["coming"] == 2
    assert _client().post(keep, json={}).status_code == 400


def test_somebody_elses_arent_there(mix, monkeypatch):
    pid = mix()
    [song] = [s for s in _client().get(f"/api/player/playlists/{pid}").get_json()["playlist"]["songs"]
              if s["title"] == "River Lights"]
    db_ = web_server.get_database()
    other = db_.create_profile("Apart Ann")
    try:
        monkeypatch.setattr(apart, "save", lambda _db, ids: len(list(ids)))
        got = _client(other).post("/api/player/music/apart/keep", json={"songs": [song["apart"]], })
        assert got.get_json()["coming"] == 0
        assert _client(other).post("/api/player/music/apart/keep", json={"playlist_id": pid}).get_json()["coming"] == 0
        key_ = apart.offer(db_, 1, {"title": "River Lights", "artist": "June Reed"})["key"]
        assert _client(other).get(f"{FIND}/{key_}").status_code == 404
    finally:
        db_.delete_profile(other)


def test_the_switch_on_the_playlist(mix, monkeypatch):
    monkeypatch.setattr(apart, "save", lambda _db, ids: len(list(ids)))
    pid = mix()
    url = f"/api/mirrored-playlists/{pid}"
    about = _client().get(f"{url}/apart").get_json()
    assert about["on"] and about["songs"] == 2 and about["bytes"] == 2 * len(SOUND) and about["refused"] is None
    # a folder of links to library files, and songs that aren't in it: not both
    assert _client().patch(f"{url}/preferences", json={"organize_by_playlist": True}).status_code == 400
    assert _client().patch(f"{url}/preferences", json={"kept_apart": "maybe"}).status_code == 400
    off = _client().patch(f"{url}/preferences", json={"kept_apart": False}).get_json()
    assert off["coming_in"] == 2
    assert web_server.get_database().get_mirrored_playlist(pid)["kept_apart"] is False


# ── music apps ───────────────────────────────────────────────────────────

@pytest.fixture
def app(env, mix, monkeypatch):  # noqa: F811
    from core.subsonic import on_the_fly as OTF
    monkeypatch.setattr(OTF, "enabled", lambda *a, **k: False)
    pid, _ = env.profile()
    playlist = mix(pid)
    creds = key(env.app(pid))

    def ask(method, **args):
        said = body(call(method, creds, **args))
        assert said["status"] == "ok", said
        return said
    return {"pid": pid, "playlist": playlist, "call": ask,
            "raw": lambda m, **a: call(m, creds, **a)}


def test_a_music_app_lists_and_plays_them_with_on_the_fly_songs_off(app, monkeypatch):
    listed = app["call"]("getPlaylist", id=f"pl-{app['playlist']}")["playlist"]["entry"]
    assert [s["title"] for s in listed] == ["River Lights", "Night Shift"]
    r = app["raw"]("stream", id=listed[0]["id"])
    assert r.status_code == 200 and r.data == SOUND
    assert app["raw"]("download", id=listed[0]["id"]).data == SOUND
    # hearing it twice is no reason to put it in the library
    import api.subsonic as SUB
    monkeypatch.setattr(SUB, "_promote_otf", lambda *a, **k: pytest.fail("wished for it"))
    for _ in range(3):
        assert app["call"]("scrobble", id=listed[0]["id"], submission="true")["status"] == "ok"


def test_a_heart_in_a_music_app_brings_it_in(app, monkeypatch):
    asked = []
    monkeypatch.setattr(apart, "save", lambda _db, ids: asked.extend(ids) or len(asked))
    [song, _] = app["call"]("getPlaylist", id=f"pl-{app['playlist']}")["playlist"]["entry"]
    assert app["call"]("star", id=song["id"])["status"] == "ok"
    kept = apart.offer(web_server.get_database(), app["pid"], {"title": "River Lights", "artist": "June Reed"})
    assert kept["apart"] in asked and os.path.isfile(
        apart.one(web_server.get_database(), app["pid"], kept["apart"])["path"])

"""a merged friend's music in music apps (core/subsonic/friends.py): in every
list once, played from their server, and kept by name once it's put anywhere"""

from __future__ import annotations

import pytest

web_server = pytest.importorskip("web_server")

from core.friends import merged as M  # noqa: E402
from core.friends import place as P  # noqa: E402
from core.friends import sharing as SH  # noqa: E402
from core.friends import store as S  # noqa: E402
from core.subsonic import friends as F  # noqa: E402
from core.subsonic import library as L  # noqa: E402
from tests.subsonic.test_api import body, call, db, env, key  # noqa: E402,F401
from tests.test_friend_music import songs  # noqa: E402,F401
from tests.test_friend_place import friend  # noqa: E402,F401

SOUND = b"ID3" + bytes(range(256)) * 40


def _row(ident, title, artist="Zed Friends", album="Far Away", **more):
    return {"id": ident, "title": title, "artist": artist, "album_artist": artist, "artist_id": 5, "album": album,
            "album_id": 50, "year": 1999, "number": ident % 100, "duration_ms": 180000, "format": "flac", **more}


@pytest.fixture
def app(env, friend, songs, tmp_path, monkeypatch):  # noqa: F811
    """a music app, and a friend with two songs that aren't here. the bytes
    there are this server's own ``clean`` song's"""
    from core.friends import shelf as SHELF
    database, fid = web_server.get_database(), friend["row"]["id"]
    file = tmp_path / "far.mp3"
    file.write_bytes(SOUND)
    with database._get_connection() as conn:
        conn.execute("UPDATE lib2_track_files SET path = ?, format = 'mp3', size = ? WHERE track_id = ?",
                     (str(file), len(SOUND), songs["clean"]))
        conn.commit()
    SH.save_share(database, friend["row"]["lookup_id"], {**SH.NOTHING, "music": True})
    SH._reset_for_tests()
    theirs = [_row(songs["clean"], "Going Out"), _row(songs["clean"] + 1, "Rude One", explicit=1)]
    monkeypatch.setattr(SHELF, "ask", lambda f, path: {"success": True, "next": None, "rows": [
        r for r in theirs if r["id"] > int(path.rpartition("=")[2])]})
    M.set_on(database, fid, True)
    M.sync(database, S.get(database, fid), pause=lambda s: None)
    friend["sent"].clear()
    pid, _ = env.profile()
    P.set_visitors(database, fid, [1, pid])
    creds = key(env.app(pid))
    yield {**friend, "fid": fid, "pid": pid, "db": database, "env": env, "song": songs["clean"],
           "call": lambda method, **a: body(call(method, creds, **a)), "raw": lambda method, **a: call(method, creds, **a)}
    M.forget(database, fid)


def _search(app, q="Going", **a):
    return app["call"]("search3", query=q, **a)["searchResult3"]


def _going(app):
    return next(s for s in _search(app)["song"] if s["title"] == "Going Out")


def test_theirs_are_in_every_list(app):
    song = _going(app)
    assert song["id"] == f"frt-{F.number(app['fid'], app['song'])}" and song["suffix"] == "flac" and song["duration"] == 180
    assert [a["name"] for a in _search(app, "Zed Friends")["artist"]] == ["Zed Friends"]
    assert [a["name"] for a in _search(app, "Far Away")["album"]] == ["Far Away"]
    names = [a["name"] for g in app["call"]("getArtists")["artists"]["index"] for a in g["artist"]]
    assert names.count("Zed Friends") == 1 and len(names) > 1
    every = app["call"]("getAlbumList2", type="alphabeticalByName", size=500)["albumList2"]["album"]
    assert every[-1]["name"] == "Far Away" and len(every) > 1
    # a page at a time, each once
    paged = []
    for at in range(0, len(every) + 2, 2):
        paged += app["call"]("getAlbumList2", type="alphabeticalByName", size=2, offset=at)["albumList2"].get("album", [])
    assert [a["id"] for a in paged] == [a["id"] for a in every]


def test_an_artist_and_an_album_of_theirs_open(app):
    song = _going(app)
    artist = app["call"]("getArtist", id=song["artistId"])["artist"]
    assert artist["name"] == "Zed Friends" and [a["id"] for a in artist["album"]] == [song["albumId"]]
    album = app["call"]("getAlbum", id=song["albumId"])["album"]
    assert [s["title"] for s in album["song"]] == ["Going Out", "Rude One"] and album["songCount"] == 2
    assert [s["title"] for s in app["call"]("getMusicDirectory", id=song["albumId"])["directory"]["child"]] == ["Going Out", "Rude One"]
    for method in ("getArtistInfo2", "getSimilarSongs2", "getTopSongs"):
        assert app["call"](method, id=song["artistId"])["status"] == "ok", method
    assert app["call"]("getAlbumInfo2", id=song["albumId"])["status"] == "ok"


def test_the_apps_folders_pick_whose_music_it_is(app):
    folders = app["call"]("getMusicFolders")["musicFolders"]["musicFolder"]
    assert [f["name"] for f in folders] == ["Music", "Alex's place"]
    ours, theirs = (f["id"] for f in folders)
    names = lambda folder: [a["name"] for g in app["call"]("getArtists", musicFolderId=folder)["artists"].get("index", [])  # noqa: E731
                            for a in g["artist"]]
    assert names(theirs) == ["Zed Friends"] and "Zed Friends" not in names(ours) and names(ours)
    assert _search(app, musicFolderId=ours).get("song", []) == []
    assert {s["title"] for s in app["call"]("getRandomSongs", size=50, musicFolderId=theirs)["randomSongs"]["song"]} == {
        "Going Out", "Rude One"}
    mixed = [s["id"] for s in app["call"]("getRandomSongs", size=500)["randomSongs"]["song"]]
    assert len(set(mixed)) == len(mixed) and any(i.startswith("frt-") for i in mixed) and any(i.startswith("tr-") for i in mixed)


def test_it_plays_from_their_server(app):
    song = _going(app)
    r = app["raw"]("stream", id=song["id"])
    assert r.status_code == 200 and r.data == SOUND
    assert any(p.startswith(f"/api/player/stream/track/{app['song']}") for p, _h in app["sent"])
    assert app["raw"]("download", id=song["id"]).data == SOUND


def test_a_friend_that_is_away_is_an_answer_not_a_wait(app):
    song = _going(app)
    app["offline"]()
    r = app["raw"]("stream", id=song["id"])
    assert body(r)["status"] == "failed"


def test_starred_queued_and_kept_it_stays_the_same_song(app):
    song = _going(app)
    app["call"]("star", id=song["id"])
    assert _going(app)["starred"]
    starred = app["call"]("getStarred2")["starred2"]["song"]
    assert [s["title"] for s in starred] == ["Going Out"] and starred[0]["coverArt"] == song["coverArt"]
    kept = app["call"]("createPlaylist", name="Far songs", songId=[song["id"]])["playlist"]
    listed = app["call"]("getPlaylist", id=kept["id"])["playlist"]
    assert [(s["title"], s["albumId"]) for s in listed["entry"]] == [("Going Out", song["albumId"])]
    assert listed["coverArt"] == song["coverArt"]
    assert app["raw"]("stream", id=listed["entry"][0]["id"]).data == SOUND
    # and it can be taken out again, by its place
    app["call"]("updatePlaylist", playlistId=kept["id"], songIndexToRemove=0)
    assert app["call"]("getPlaylist", id=kept["id"])["playlist"].get("entry", []) == []
    app["call"]("savePlayQueue", id=song["id"], current=song["id"])
    queued = app["call"]("getPlayQueue")["playQueue"]["entry"]
    assert [(s["title"], s["coverArt"]) for s in queued] == [("Going Out", song["coverArt"])]
    app["call"]("unstar", id=song["id"])
    assert not _going(app).get("starred")


def test_not_for_someone_who_may_not_visit(app):
    song = _going(app)
    P.set_visitors(app["db"], app["fid"], [1])
    assert _search(app).get("song", []) == [] or all(not s["id"].startswith("frt-") for s in _search(app)["song"])
    assert len(app["call"]("getMusicFolders")["musicFolders"]["musicFolder"]) == 1
    assert app["call"]("getAlbum", id=song["albumId"])["status"] == "failed"
    assert body(app["raw"]("stream", id=song["id"]))["status"] == "failed"


def test_a_clean_listener_sees_no_explicit_song(app):
    from core import permission_store
    from core.library_scope import invalidate_library_scope_cache
    prof = app["db"].get_profile(app["pid"])
    permission_store.change_profile(app["db"], prof, {"set": {"music.hide_explicit": True}})
    invalidate_library_scope_cache()
    L.forget_snapshots()
    assert [s["title"] for s in app["call"]("getAlbum", id=f"fal-{F.number(app['fid'], 50)}")["album"]["song"]] == ["Going Out"]
    assert all(s["title"] != "Rude One" for s in _search(app, "Rude").get("song", []))

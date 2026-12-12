"""#2565: stream folders. .strm files and symlinks to a streaming mount are
matched to library titles, say why when they can't play, give a title its
Stream badge, and play when there's no file (or when asked for)."""

from __future__ import annotations

import os
from contextlib import closing

import pytest

from core.video import stream_links as SL
from database.video_database import VideoDatabase


@pytest.fixture()
def vdb(tmp_path):
    db = VideoDatabase(database_path=str(tmp_path / "video.db"))
    db.upsert_movie("plex", {"server_id": "m1", "title": "The Matrix", "year": 1999, "tmdb_id": 603})
    db.upsert_show_tree("plex", {
        "server_id": "s1", "title": "Seinfeld", "year": 1989, "tmdb_id": 1400,
        "seasons": [{"season_number": 2, "episodes": [{"episode_number": 3, "title": "The Jacket"}]}]})
    return db


def test_reading_a_strm():
    assert SL.read_strm("x", read=lambda p: "﻿# comment\n\n  https://cdn.example/m.mp4 \n") == \
        "https://cdn.example/m.mp4"
    assert SL.read_strm("x", read=lambda p: "  \n# nothing\n") == ""


def test_names():
    assert SL.parse_name("/streams/Movies/The Matrix (1999)/The Matrix (1999).strm") == {
        "kind": "movie", "title": "The Matrix", "year": 1999}
    assert SL.parse_name("/streams/TV/Seinfeld (1989)/Season 2/Seinfeld - S02E03.strm") == {
        "kind": "episode", "title": "Seinfeld", "year": 1989, "season": 2, "episode": 3}
    assert SL.parse_name("/s/Heat {tmdb-949}/Heat.strm")["tmdb_id"] == 949


def test_target_states():
    assert SL.target_state("https://x/y.mkv")[0] == SL.OK
    assert SL.target_state("")[0] == SL.EMPTY
    assert SL.target_state("plugin://kodi.video/play")[0] == SL.UNSUPPORTED
    assert SL.target_state("/mnt/gone.mkv", exists=lambda p: False)[0] == SL.UNREACHABLE
    assert SL.target_state("/mnt/here.mkv", exists=lambda p: True)[0] == SL.OK


def _entries():
    return [
        {"path": "/streams/Movies/The Matrix (1999)/The Matrix (1999).strm", "type": "strm"},
        {"path": "/streams/TV/Seinfeld (1989)/Season 2/Seinfeld - S02E03.mkv", "type": "link",
         "target": "/mnt/fuse/seinfeld-203.mkv"},
        {"path": "/streams/Movies/Nobody Knows (2001)/Nobody Knows (2001).strm", "type": "strm"},
        {"path": "/streams/Movies/Heat (1995)/Heat (1995).strm", "type": "strm"},
    ]


def _reads(path):
    return {"/streams/Movies/The Matrix (1999)/The Matrix (1999).strm": "https://cdn/m.mp4\n",
            "/streams/Movies/Nobody Knows (2001)/Nobody Knows (2001).strm": "https://cdn/n.mp4",
            "/streams/Movies/Heat (1995)/Heat (1995).strm": ""}[path]


def test_scan_matches_and_says_what_cant_play(vdb):
    counts = SL.scan(vdb, ["/streams"], entries=_entries(), read=_reads, exists=lambda p: True)
    assert counts == {"ok": 2, "empty": 1, "unsupported": 0, "unreachable": 0, "unmatched": 1}
    with closing(vdb._get_connection()) as conn:
        rows = {r[0]: r[1:] for r in conn.execute(
            "SELECT title, state, movie_id IS NOT NULL, episode_id IS NOT NULL FROM video_stream_links")}
    assert rows["The Matrix"] == ("ok", 1, 0)
    assert rows["Seinfeld"] == ("ok", 0, 1)
    assert rows["Nobody Knows"][0] == "unmatched"
    assert rows["Heat"][0] == "empty"
    assert SL.streamed_tmdb_ids(vdb, "movie", [603, 949]) == {603}
    assert SL.streamed_tmdb_ids(vdb, "show", [1400]) == {1400}
    probs = SL.summary(vdb)["problems"]
    assert {p["state"] for p in probs} == {"empty", "unmatched"}


def test_a_pointer_gone_from_a_read_folder_goes(vdb):
    SL.scan(vdb, ["/streams"], entries=_entries(), read=_reads, exists=lambda p: True)
    SL.scan(vdb, ["/streams"], entries=_entries()[:1], read=_reads, exists=lambda p: True)
    with closing(vdb._get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM video_stream_links").fetchone()[0] == 1


def test_real_folders_and_symlinks(tmp_path, vdb):
    """the walk on a real disk: .strm read, a symlink to a video followed"""
    root = tmp_path / "streams"
    movie = root / "The Matrix (1999)"
    movie.mkdir(parents=True)
    (movie / "The Matrix (1999).strm").write_text("https://cdn/m.mp4\n")
    real = tmp_path / "mount" / "jacket.mkv"
    real.parent.mkdir()
    real.write_bytes(b"x")
    season = root / "Seinfeld (1989)" / "Season 2"
    season.mkdir(parents=True)
    os.symlink(real, season / "Seinfeld - S02E03.mkv")
    counts = SL.scan(vdb, [str(root)])
    assert counts["ok"] == 2
    with closing(vdb._get_connection()) as conn:
        ep = conn.execute("SELECT id FROM episodes").fetchone()[0]
    link = SL.stream_for(vdb, "episode", ep)
    assert link["type"] == "link" and link["target"] == str(real)


def test_the_player_falls_back_to_the_stream_and_can_ask_for_it(vdb, monkeypatch):
    import api.video as videoapi
    from core.player.playable import Refused
    from core.player.sources import video as V
    SL.scan(vdb, ["/streams"], entries=_entries(), read=_reads, exists=lambda p: True)
    monkeypatch.setattr(videoapi, "_video_db", vdb)
    monkeypatch.setattr("api.video.kids.video_cap", lambda: None)
    with closing(vdb._get_connection()) as conn:
        movie_id = conn.execute("SELECT id FROM movies WHERE tmdb_id = 603").fetchone()[0]
    src = V.locate("movie", str(movie_id))       # no file at all: the stream plays
    assert src.mode == "relay" and src.url == "https://cdn/m.mp4" and src.extra["via"] == "stream"
    src = V.locate("movie", str(movie_id), part="stream")
    assert src.url == "https://cdn/m.mp4"
    # an empty .strm says so instead of a plain "no file"
    vdb.upsert_movie("plex", {"server_id": "m2", "title": "Heat", "year": 1995, "tmdb_id": 949})
    SL.scan(vdb, ["/streams"], entries=_entries(), read=_reads, exists=lambda p: True)
    with closing(vdb._get_connection()) as conn:
        heat = conn.execute("SELECT id FROM movies WHERE tmdb_id = 949").fetchone()[0]
    with pytest.raises(Refused) as err:
        V.locate("movie", str(heat))
    assert err.value.code == "stream_broken" and "empty" in err.value.message


@pytest.fixture()
def client(vdb, tmp_path, monkeypatch):
    import api.video as videoapi
    import core.video.sources as sources
    from flask import Flask, g
    monkeypatch.setattr(sources, "resolve_video_server", lambda: "plex")
    videoapi._video_db = vdb
    store = {}

    class _Cfg:
        def get(self, k, d=None):
            return store.get(k, d)

        def set(self, k, v):
            store[k] = v

    monkeypatch.setattr("api.video.stream_folders._cfg", lambda: _Cfg())
    app = Flask(__name__)

    @app.before_request
    def _admin():
        g.is_admin = True
        g.profile_id = 1

    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    try:
        yield app.test_client(), store, tmp_path
    finally:
        videoapi._video_db = None


def test_the_setting_saves_scans_and_reports(client):
    c, store, tmp_path = client
    root = tmp_path / "streams" / "The Matrix (1999)"
    root.mkdir(parents=True)
    (root / "The Matrix (1999).strm").write_text("https://cdn/m.mp4")
    (tmp_path / "streams" / "Broken.strm").write_text("\n")
    r = c.put("/api/video/stream-folders", json={"paths": [str(tmp_path / "streams"), " "]}).get_json()
    assert r["success"] and r["paths"] == [str(tmp_path / "streams")]
    assert r["scanned"]["ok"] == 1 and r["scanned"]["empty"] == 1
    assert store[SL.STREAM_PATHS_KEY] == [str(tmp_path / "streams")]
    got = c.get("/api/video/stream-folders").get_json()
    assert got["counts"]["ok"] == 1 and got["problems"][0]["state"] == "empty"
    assert c.put("/api/video/stream-folders", json={"paths": "nope"}).status_code == 400
    # the poster badge: In Library and Stream
    st = c.post("/api/video/title-status", json={"movies": [603]}).get_json()
    assert st["statuses"]["movie:603"]["stream"] is True


def test_only_an_admin_touches_stream_folders():
    from api.video.access import route_access
    assert route_access("/api/video/stream-folders", "GET")[0] == "admin"
    assert route_access("/api/video/stream-folders/scan", "POST")[0] == "admin"


def test_the_movie_page_hears_about_its_stream_never_where(client, vdb):
    c, _store, _tmp = client
    SL.scan(vdb, ["/streams"], entries=_entries(), read=_reads, exists=lambda p: True)
    with closing(vdb._get_connection()) as conn:
        movie_id = conn.execute("SELECT id FROM movies WHERE tmdb_id = 603").fetchone()[0]
    got = c.get(f"/api/video/detail/movie/{movie_id}/library").get_json()
    assert got["stream"] == {"state": "ok", "type": "strm", "error": None}
    assert "cdn" not in str(got["stream"]) and "/streams" not in str(got["stream"])

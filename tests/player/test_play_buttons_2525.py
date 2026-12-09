"""#2525: the manager's Play / Resume buttons ask /api/player/playable which
owned titles this profile can play in soulsync's player. a title plays when
it has a file (a show: any episode with one) and the profile's kinds and
rating cap keep it; it resumes when this profile is part way into it (a
movie, or any episode of a show). the guest resumes nothing."""

from __future__ import annotations

import time

import pytest
from flask import Flask

import api.player as player_api
from api.video.kids import VideoCap
from core.player import play_buttons, progress
from database.video_database import VideoDatabase

NOW = time.time()


@pytest.fixture
def vdb(tmp_path):
    db = VideoDatabase(database_path=str(tmp_path / "video.db"))
    c = db._get_connection()
    try:
        for mid, rating in ((1, "PG"), (2, "R"), (3, "PG")):
            c.execute("INSERT INTO movies (id, title, content_rating) VALUES (?, ?, ?)",
                      (mid, f"Movie {mid}", rating))
        for mid in (1, 2):   # movie 3 has no file
            c.execute("INSERT INTO media_files (movie_id, relative_path) VALUES (?, ?)",
                      (mid, f"/m/{mid}.mkv"))
        for sid in (10, 11):
            c.execute("INSERT INTO shows (id, title, content_rating) VALUES (?, ?, 'TV-PG')",
                      (sid, f"Show {sid}"))
            c.execute("INSERT INTO seasons (id, show_id, season_number) VALUES (?, ?, 1)", (sid, sid))
        # show 10: one episode on disk; show 11: nothing on disk
        c.execute("INSERT INTO episodes (id, show_id, season_id, season_number, episode_number) "
                  "VALUES (100, 10, 10, 1, 1)")
        c.execute("INSERT INTO episodes (id, show_id, season_id, season_number, episode_number) "
                  "VALUES (101, 10, 10, 1, 2)")
        c.execute("INSERT INTO episodes (id, show_id, season_id, season_number, episode_number) "
                  "VALUES (110, 11, 11, 1, 1)")
        c.execute("INSERT INTO media_files (episode_id, relative_path) VALUES (101, '/tv/s10e2.mkv')")
        c.commit()
    finally:
        c.close()
    return db


@pytest.fixture
def pdb(tmp_path):
    from database.player_database import PlayerDatabase
    db = PlayerDatabase(str(tmp_path / "player.db"))
    progress.save(db, 1, "movie", "1", 1500, 6000, now=NOW - 30)       # part way
    progress.save(db, 1, "movie", "2", 5, 6000, now=NOW - 30)          # a tap: no place
    progress.save(db, 1, "episode", "100", 900, 2400, now=NOW - 30)    # show 10 part way
    progress.save(db, 2, "movie", "2", 1500, 6000, now=NOW - 30)       # someone else's
    return db


def _client(monkeypatch, pdb, vdb, view=(True, True, True, None), pid=1):
    monkeypatch.setattr(player_api, "player_db", lambda: pdb)
    monkeypatch.setattr(player_api, "get_video_db", lambda: vdb)
    monkeypatch.setattr(player_api, "_video_view", lambda: view)
    monkeypatch.setattr(player_api, "_is_player_admin", lambda: True)
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(player_api.create_blueprint())
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["profile_id"] = pid
    return c


def _ask(c, movies=(), shows=()):
    r = c.post("/api/player/playable", json={"movies": list(movies), "shows": list(shows)})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def test_only_titles_with_a_file_play_and_the_part_watched_resume(monkeypatch, pdb, vdb):
    d = _ask(_client(monkeypatch, pdb, vdb), movies=[1, 2, 3, 99], shows=[10, 11])
    assert d["movies"] == [1, 2]          # 3 has no file, 99 isn't there
    assert d["shows"] == [10]             # 11 has no episode on disk
    assert d["resume"] == {"movies": [1], "shows": [10]}


def test_a_kids_cap_keeps_what_it_may_not_see(monkeypatch, pdb, vdb):
    cap = VideoCap(movie=10, show=None)   # PG fine, R not
    d = _ask(_client(monkeypatch, pdb, vdb, view=(True, True, True, cap)), movies=[1, 2])
    assert d["movies"] == [1]


def test_a_profile_without_tv_gets_no_shows(monkeypatch, pdb, vdb):
    d = _ask(_client(monkeypatch, pdb, vdb, view=(True, False, True, None)), movies=[1], shows=[10])
    assert d["movies"] == [1] and d["shows"] == []


def test_the_guest_resumes_nothing(monkeypatch, pdb, vdb):
    monkeypatch.setattr(player_api, "_is_guest", lambda pid: pid == 1)
    d = _ask(_client(monkeypatch, pdb, vdb), movies=[1], shows=[10])
    assert d["movies"] == [1] and d["resume"] == {"movies": [], "shows": []}


def test_another_profiles_place_is_not_mine(monkeypatch, pdb, vdb):
    d = _ask(_client(monkeypatch, pdb, vdb), movies=[2])
    assert d["resume"]["movies"] == []


def test_ids_are_cleaned_and_capped():
    assert play_buttons.clean_ids([3, "3", "x", -1, 0, True, None, "7"]) == [3, 7]
    assert play_buttons.clean_ids("1,2") == []
    assert len(play_buttons.clean_ids(list(range(1, 1000)))) == play_buttons.MAX_IDS


def test_a_library_the_player_hides_from_this_profile_gets_no_button(monkeypatch, pdb, vdb):
    from core.player import libraries as player_libraries
    c = _client(monkeypatch, pdb, vdb)
    monkeypatch.setattr(player_api, "_is_player_admin", lambda: False)
    monkeypatch.setattr(player_libraries, "hidden_for", lambda db, pid: frozenset({5}))
    monkeypatch.setattr(player_libraries, "library_ids_for",
                        lambda vdb_, pdb_, kind, ids: {1: 5, 2: 1} if kind == "movie" else {})
    d = _ask(c, movies=[1, 2])
    assert d["movies"] == [2]


def test_the_media_servers_place_resumes_like_continue_watching(monkeypatch, pdb, vdb):
    c = vdb._get_connection()
    try:
        # watched part way on plex, never in the player
        c.execute("UPDATE movies SET view_offset_ms = 1800000, runtime_minutes = 100 WHERE id = 2")
        c.commit()
    finally:
        c.close()
    d = _ask(_client(monkeypatch, pdb, vdb), movies=[1, 2])
    assert d["resume"]["movies"] == [1, 2]

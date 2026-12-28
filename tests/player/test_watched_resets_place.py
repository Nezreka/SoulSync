"""mark watched and mark unwatched both start the title over, at every level
and from both toggles (/api/player/watched and the video detail page's).

each title starts part way in twice over: the media server's resume point
(an old one) and the player's own (a newer one). after either mark no place
is left anywhere soulsync reads one: the hero's preview, the play/resume
buttons (home_overlay), and continue watching. watched leaves it finished,
unwatched leaves it not finished. the server push is held back (it's slow
and runs in a thread), so the library's own state has to change before the
answer goes back. throwaway sqlite files, no media server.
"""

from __future__ import annotations

import pytest
from flask import Flask, g

import api.player as player_api
from core.player import hero_preview, progress
from core.player import watched as player_watched
from core.player.watched_overlay import home_overlay

SERVER_AT = "2026-12-01 10:00:00"      # the media server's place, 30 min in
PLAYER_AT = 1796428800.0               # the player's place, 20 min in, after it (2026-12-05)


@pytest.fixture
def env(tmp_path, monkeypatch):
    import api.video as videoapi
    from core.video import metadata as med
    from core.video import server_links
    from database.player_database import PlayerDatabase
    from database.video_database import VideoDatabase

    vdb = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    pdb = PlayerDatabase(str(tmp_path / "player.db"))
    monkeypatch.setattr(videoapi, "_video_db", vdb)
    monkeypatch.setattr(player_api, "player_db", lambda: pdb)
    monkeypatch.setattr(player_api, "_may_see_title", lambda kind, iid: True)
    monkeypatch.setattr(player_api, "_youtube_gate", lambda: None)
    # no media server: nothing to push to, nothing to read the config of
    monkeypatch.setattr(med, "_resolve_source", lambda source=None: None)
    monkeypatch.setattr(server_links, "push_toggle", lambda *a, **k: None)
    # the push thread never gets to run: the answer can't wait on it
    held = []
    monkeypatch.setattr(player_watched, "_spawn", held.append)

    movie = vdb.upsert_movie("plex", {"server_id": "m1", "title": "Film", "runtime_minutes": 100,
                                      "file": {"relative_path": "film.mkv"}})
    show = vdb.upsert_show_tree("plex", {
        "server_id": "s1", "title": "Show", "seasons": [
            {"season_number": 1, "server_id": "se1", "episodes": [
                {"episode_number": n, "title": f"E{n}", "server_id": f"e{n}", "runtime_minutes": 60,
                 "file": {"relative_path": f"e{n}.mkv", "size_bytes": 10}} for n in (1, 2)]},
            {"season_number": 2, "server_id": "se2", "episodes": [
                {"episode_number": 1, "title": "S2E1", "server_id": "e21", "runtime_minutes": 60,
                 "file": {"relative_path": "e21.mkv", "size_bytes": 10}}]}]})
    with vdb._get_connection() as conn:
        eps = {r[1]: int(r[0]) for r in conn.execute(
            "SELECT e.id, e.server_id FROM episodes e WHERE e.show_id = ?", (show,))}
        seasons = {int(r[1]): int(r[0]) for r in conn.execute(
            "SELECT id, season_number FROM seasons WHERE show_id = ?", (show,))}
        conn.execute("UPDATE movies SET view_offset_ms = ?, last_viewed_at = ? WHERE id = ?",
                     (30 * 60000, SERVER_AT, movie))
        conn.execute("UPDATE episodes SET view_offset_ms = ?, last_viewed_at = ? WHERE show_id = ?",
                     (30 * 60000, SERVER_AT, show))
        conn.commit()
    progress.save(pdb, 1, "movie", str(movie), 1200, 6000, now=PLAYER_AT)
    for eid in eps.values():
        progress.save(pdb, 1, "episode", str(eid), 1200, 3600, now=PLAYER_AT)

    app = Flask(__name__)
    app.secret_key = "test"

    @app.before_request
    def _owner():
        g.profile_id = 1
        g.is_admin = True

    app.register_blueprint(player_api.create_blueprint())
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["profile_id"] = 1
    return {"client": client, "vdb": vdb, "pdb": pdb, "movie": movie, "show": show,
            "eps": eps, "seasons": seasons, "held": held}


def _continue(env):
    body = env["client"].get("/api/player/continue").get_json()
    assert body["success"], body
    return {(i["item_type"], str(i["item_id"])) for i in body["items"]}


def _hero(env, kind, iid):
    return hero_preview.place_seconds(env["vdb"], env["pdb"], None, 1, kind, iid)


def _resumes(env, kind, iid):
    movies = [env["movie"]] if kind == "movie" else []
    episodes = [iid] if kind == "episode" else []
    _w, places = home_overlay(env["vdb"], env["pdb"], None, 1, movie_ids=movies, episode_ids=episodes)
    return str(iid) in (places.get(kind) or {})


def _mark(env, route, kind, iid, watched):
    if route == "player":
        r = env["client"].post("/api/player/watched",
                               json={"item_type": kind, "item_id": str(iid), "watched": watched})
    else:
        r = env["client"].post(f"/api/video/detail/{kind}/{iid}/watched", json={"watched": watched})
    assert r.status_code == 200, r.get_json()


def _targets(env, kind):
    """(the id the toggle gets, the movies/episodes it covers)"""
    eps = env["eps"]
    if kind == "movie":
        return env["movie"], [("movie", env["movie"])]
    if kind == "episode":
        return eps["e1"], [("episode", eps["e1"])]
    if kind == "season":
        return env["seasons"][1], [("episode", eps["e1"]), ("episode", eps["e2"])]
    return env["show"], [("episode", e) for e in eps.values()]


def test_it_starts_part_way_in_before_any_mark(env):
    # the fixture is what the marks undo: both places, the newer one wins
    assert _hero(env, "movie", env["movie"]) == 1200
    assert _resumes(env, "movie", env["movie"])
    assert ("movie", str(env["movie"])) in _continue(env)
    assert ("episode", str(env["eps"]["e1"])) in _continue(env)


@pytest.mark.parametrize("route", ["player", "detail"])
@pytest.mark.parametrize("kind", ["movie", "episode", "season", "show"])
@pytest.mark.parametrize("watched", [True, False])
def test_a_mark_starts_every_title_it_covers_over(env, route, kind, watched):
    iid, covered = _targets(env, kind)
    _mark(env, route, kind, iid, watched)
    rail = _continue(env)
    for k, tid in covered:
        assert _hero(env, k, tid) == 0, (k, tid)
        assert not _resumes(env, k, tid), (k, tid)
        assert (k, str(tid)) not in rail, (k, tid)
        row = progress.get(env["pdb"], 1, k, str(tid))
        if watched:
            # finished: the place is the end, so the next play starts over
            assert row and row["finished"] is True
        else:
            assert row is None
    # what the mark doesn't cover keeps its place
    if kind in ("season", "episode"):
        other = env["eps"]["e21"]
        assert _hero(env, "episode", other) == 1200
        # and the show its one card, with an episode that still has a place
        left = ("e21",) if kind == "season" else ("e2", "e21")
        cards = [i for k, i in rail if k == "episode"]
        assert len(cards) == 1 and cards[0] in {str(env["eps"][e]) for e in left}


@pytest.mark.parametrize("watched", [True, False])
def test_the_library_offset_goes_before_the_answer(env, watched):
    # the push thread hasn't run (it's held): the library's own place is gone already
    _mark(env, "player", "movie", env["movie"], watched)
    assert env["held"], "the media server push still runs, in the background"
    with env["vdb"]._get_connection() as conn:
        off = conn.execute("SELECT view_offset_ms FROM movies WHERE id = ?", (env["movie"],)).fetchone()[0]
    assert not off


@pytest.mark.parametrize("kind,iid", [("youtube", "yt1"), ("audiobook", "B00ASIN"),
                                      ("podcast_episode", "3:ep-9"), ("home", "41")])
def test_youtube_audiobook_podcast_and_home_videos_start_over(env, kind, iid):
    pdb, client = env["pdb"], env["client"]
    progress.save(pdb, 1, kind, iid, 300, 1200, now=PLAYER_AT)
    assert (kind, iid) in _continue(env)

    client.post("/api/player/watched", json={"item_type": kind, "item_id": iid, "watched": True})
    row = progress.get(pdb, 1, kind, iid)
    assert row["finished"] is True and row["position_seconds"] == 1200   # the end: starts over
    assert (kind, iid) not in _continue(env)
    assert client.get(f"/api/player/watched?item_type={kind}").get_json()["ids"] == [iid]

    progress.save(pdb, 1, kind, iid, 300, 1200, finished=False)   # a rewatch part way
    client.post("/api/player/watched", json={"item_type": kind, "item_id": iid, "watched": False})
    assert progress.get(pdb, 1, kind, iid) is None
    assert (kind, iid) not in _continue(env)
    assert client.get(f"/api/player/watched?item_type={kind}").get_json()["ids"] == []


def test_a_whole_podcast_goes_by_its_episodes(env):
    pdb, client = env["pdb"], env["client"]
    ids = ["3:a", "3:b"]
    progress.save(pdb, 1, "podcast_episode", "3:a", 300, 1200, now=PLAYER_AT)
    client.post("/api/player/watched", json={"item_type": "podcast_episode", "item_ids": ids, "watched": True})
    assert sorted(client.get("/api/player/watched?item_type=podcast_episode").get_json()["ids"]) == ids
    assert ("podcast_episode", "3:a") not in _continue(env)
    client.post("/api/player/watched", json={"item_type": "podcast_episode", "item_ids": ids, "watched": False})
    assert client.get("/api/player/watched?item_type=podcast_episode").get_json()["ids"] == []


def test_the_youtube_hero_starts_over_after_either_mark(env, monkeypatch):
    monkeypatch.setattr(hero_preview, "youtube_file", lambda vdb, vid: (True, 600.0))
    pdb, client = env["pdb"], env["client"]
    progress.save(pdb, 1, "youtube", "v1", 300, 600, now=PLAYER_AT)
    assert hero_preview.build_youtube(env["vdb"], pdb, video_id="v1", profile_id=1)["play"]["start"] == 300
    for on in (True, False):
        progress.save(pdb, 1, "youtube", "v1", 300, 600, finished=False)
        client.post("/api/player/watched", json={"item_type": "youtube", "item_id": "v1", "watched": on})
        assert hero_preview.build_youtube(env["vdb"], pdb, video_id="v1", profile_id=1)["play"]["start"] == 0

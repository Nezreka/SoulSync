"""movies and shows for plugins (core/plugins/videos.py)"""

from __future__ import annotations

import pytest

from core.plugins import asks, host, places, store


@pytest.fixture
def films(db, tmp_path, monkeypatch):
    from database.player_database import PlayerDatabase
    from database.video_database import VideoDatabase
    v = VideoDatabase(database_path=str(tmp_path / "video.db"))
    p = PlayerDatabase(str(tmp_path / "player.db"))
    monkeypatch.setattr("api.video.get_video_db", lambda: v)
    monkeypatch.setattr("database.player_database.get_player_database", lambda *a, **k: p)
    with v._get_connection() as conn:
        conn.executescript("""
            INSERT INTO genres (id, name) VALUES (1, 'Comedy'), (2, 'Horror');
            INSERT INTO movies (id, server_source, server_id, title, year, content_rating, rating, runtime_minutes, has_file,
                                added_at, overview)
              VALUES (1, 'plex', 'a', 'Paper Boats', 2019, 'PG', 7.5, 95, 1, '2026-01-01', 'Boats.'),
                     (2, 'plex', 'b', 'Night Cellar', 2021, 'R', 6.0, 120, 1, '2026-02-01', ''),
                     (3, NULL, NULL, 'Only Wished For', 2024, 'PG', 8.0, 90, 0, '2026-03-01', '');
            INSERT INTO movie_genres (movie_id, genre_id) VALUES (1, 1), (2, 2);
            INSERT INTO shows (id, server_source, server_id, title, year, content_rating, added_at)
              VALUES (4, 'plex', 'c', 'Harbor', 2020, 'TV-PG', '2026-01-05');
            INSERT INTO seasons (id, show_id, season_number) VALUES (5, 4, 1);
            INSERT INTO episodes (id, show_id, season_id, season_number, episode_number, title, has_file)
              VALUES (6, 4, 5, 1, 1, 'Pilot', 1), (7, 4, 5, 1, 2, 'Fog', 0);
        """)
        conn.commit()
    v.player = p
    return v


@pytest.fixture
def ask(db, films, plugin):
    plugin("def page(ctx, path): return {}", asks=["videos", "plays"])

    def run(what, profile=1, **more):
        out = asks.answer(db, store.get(db, "demo"), profile, what, more)
        if not out["ok"]:
            raise host.Stopped(out["error"])
        return out["result"]
    return run


def test_what_there_is(ask):
    assert [m["title"] for m in ask("videos.list")] == ["Night Cellar", "Paper Boats"], "newest first, nothing only wished for"
    assert [m["id"] for m in ask("videos.list", genre="comedy")] == [1]
    assert [m["id"] for m in ask("videos.list", year=2021)] == [2]
    [show] = ask("videos.list", kind="show")
    assert (show["title"], show["here"], show["kind"]) == ("Harbor", True, "show")
    assert [m["id"] for m in ask("videos.list", minutes=100)] == [1]
    assert [m["id"] for m in ask("videos.list", rating=7)] == [1]
    with pytest.raises(host.Stopped, match="rating has to be"):
        ask("videos.list", rating="good")
    found = ask("videos.search", words="har")
    assert ([m["id"] for m in found["movies"]], [s["id"] for s in found["shows"]]) == ([], [4])


def test_one_of_them(ask):
    movie = ask("videos.movie", id=1)
    assert (movie["title"], movie["genres"], movie["minutes"], movie["here"]) == ("Paper Boats", ["Comedy"], 95, True)
    assert not any("path" in k or "server" in k for k in movie)
    [season] = ask("videos.show", id=4)["seasons"]
    assert [(e["title"], e["here"]) for e in season["episodes"]] == [("Pilot", True), ("Fog", False)]
    with pytest.raises(host.Stopped, match="isn't in the library"):
        ask("videos.movie", id=99)


def test_a_child_sees_what_it_may(ask, db, monkeypatch, films, plugin):
    from api.video.kids import VideoCap
    pid = db.create_profile("Kid")
    monkeypatch.setattr("api.video.kids.feed_cap", lambda row: (VideoCap(13, 13), True) if row["id"] == pid else (None, True))
    assert [m["id"] for m in ask("videos.list", profile=pid)] == [1]
    with pytest.raises(host.Stopped, match="isn't in the library"):
        ask("videos.movie", profile=pid, id=2)
    monkeypatch.setattr(places, "allowed", lambda _db, _p: True)
    plugin("def section(ctx, place, about): return {'items': [{'movie': 1}, {'movie': 2}, {'show': 4}, {'episode': 6}]}",
           ident="rows", can=["sections"], places=["movies"])
    seen = {who: [(i["kind"], i["id"]) for i in places.rows(db, who, "movies")["sections"][0]["items"]] for who in (1, pid)}
    assert seen == {1: [("movie", 1), ("movie", 2), ("show", 4), ("episode", 6)],
                    pid: [("movie", 1), ("show", 4), ("episode", 6)]}
    assert places.about(db, "movie", 2, pid) is None and places.about(db, "movie", 2, 1)["title"] == "Night Cellar"


def test_without_movies_and_shows_there_are_none(ask, db, monkeypatch):
    monkeypatch.setattr("api.video.kids.feed_cap", lambda row: (None, False))
    with pytest.raises(host.Stopped, match="no movies and shows"):
        ask("videos.list")
    monkeypatch.setattr("core.sides.is_off", lambda side: side == "video")
    with pytest.raises(host.Stopped, match="switched off"):
        ask("videos.list")


def test_what_was_watched(ask, films):
    from core.player import progress
    progress.finish(films.player, 1, "movie", "2", 7200)
    progress.finish(films.player, 1, "episode", "6", 1800)
    progress.save(films.player, 1, "movie", "1", 60, 5700)
    seen = ask("plays.watched")
    assert {(w["kind"], w["id"]) for w in seen} == {("movie", 2), ("episode", 6)}
    assert next(w for w in seen if w["kind"] == "episode")["show"] == "Harbor"


def test_what_was_not_watched(ask, films, db, monkeypatch):
    """in the player, on the media server, and only by this person"""
    from core.player import progress
    monkeypatch.setattr("core.video.watch_scope._video_server", lambda: "plex")
    monkeypatch.setattr("core.video.watch_scope._plex_link", lambda _pid: None)
    monkeypatch.setattr("api.video.kids.feed_cap", lambda row: (None, True))
    ana = db.create_profile("Ana")

    def left(kind="movie", profile=1):
        return {v["id"] for v in ask("videos.list", kind=kind, unwatched=True, profile=profile)}
    assert (left(), left("show")) == ({1, 2}, {4})
    progress.finish(films.player, 1, "movie", "1", 5700)
    with films._get_connection() as conn:
        conn.execute("UPDATE movies SET play_count = 1 WHERE id = 2")
        conn.commit()
    assert left() == set() and left(profile=ana) == {1, 2}
    progress.finish(films.player, 1, "episode", "6", 1800)
    assert left("show") == set() and left("show", ana) == {4}, "a show somebody began isn't a new one"


def test_rows_say_where_they_are_and_an_action_can_play(db, films, plugin):
    plugin("""
        def section(ctx, place, about):
            return {"title": place, "items": [{"movie": 1}, {"show": 4}, {"episode": 6}]}
        def action(ctx, name, what, form):
            return {"play": {"items": [{"movie": what["id"]}, {"movie": 999}], "how": "next"}}
    """, can=["sections", "actions"], places=["movie"], actions=[{"name": "go", "label": "Go", "on": ["movie"]}])
    [section] = places.rows(db, 1, "movie", 1)["sections"]
    movie, show, episode = section["items"]
    assert (movie["title"], movie["subtitle"], movie["here"]) == ("Paper Boats", "2019", True)
    assert (show["title"], show["subtitle"]) == ("Harbor", "2020")
    assert (episode["title"], episode["subtitle"], episode["show_id"]) == ("Pilot", "Harbor · S1 E1", 4)
    out = places.act(db, 1, "demo", "go", {"kind": "movie", "id": 1}, {})
    assert out["play"]["how"] == "next"
    assert [(i["item_type"], i["item_id"], i["meta"]["title"]) for i in out["play"]["items"]] == [("movie", "1", "Paper Boats")]
    with pytest.raises(host.Stopped, match="isn't in your library"):
        places.act(db, 1, "demo", "go", {"kind": "movie", "id": 55}, {})

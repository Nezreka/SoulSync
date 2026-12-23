"""#2819: the server picks a card's picture by its shape. a wide card gets the
show's banner (its backdrop with the title logo on, else the episode's own
still) or the movie's backdrop; a tall
card the season's poster (else the show's). the catalog, the continue rail and
the dashboard's resume row all hand the same fields to every client."""

from __future__ import annotations

import sqlite3

import pytest

from core.player import card_art, catalog

from .test_video_catalog import conn  # noqa: F401 - the shared throwaway video db


def _art(conn, **ids):  # noqa: F811
    return card_art.lookup(conn, ids.get("movies", ()), ids.get("episodes", ()))


def test_an_episode_shows_its_shows_banner_wide(conn):  # noqa: F811
    conn.execute("UPDATE episodes SET still_url='/still.jpg' WHERE id=1000")
    conn.execute("UPDATE shows SET backdrop_url='/b.jpg', poster_url='/p.jpg' WHERE id=10")
    got = _art(conn, episodes=[1000, 1001])
    # the show's banner even when the episode has a still: the row reads as shows
    assert got[("episode", "1000")]["landscape_url"] == "/api/video/banner/show/10?w=780"
    assert got[("episode", "1000")]["still_url"] == "/api/video/poster/episode/1000?w=500"
    assert got[("episode", "1001")]["landscape_url"] == "/api/video/banner/show/10?w=780"
    assert got[("episode", "1001")]["still_url"] is None
    assert got[("episode", "1001")]["poster_url"] == "/api/video/poster/show/10?w=342"


def test_a_show_with_no_backdrop_falls_back_to_the_still(conn):  # noqa: F811
    conn.execute("UPDATE episodes SET still_url='/still.jpg' WHERE id=1000")
    conn.execute("UPDATE shows SET backdrop_url='' WHERE id=10")
    got = _art(conn, episodes=[1000])
    assert got[("episode", "1000")]["landscape_url"] == "/api/video/poster/episode/1000?w=500"


def test_an_episode_with_nothing_wide_says_so(conn):  # noqa: F811
    conn.execute("UPDATE seasons SET poster_url='/s.jpg' WHERE id=100")
    conn.execute("UPDATE episodes SET still_url='' WHERE id=1000")
    got = _art(conn, episodes=["1000"])[("episode", "1000")]
    # an empty still is no still: the client fits the poster instead of a broken picture
    assert got["landscape_url"] is None
    assert got["poster_url"] == "/api/video/poster/season/100?w=342"


def test_a_movie_takes_its_backdrop_wide_and_its_poster_tall(conn):  # noqa: F811
    conn.execute("UPDATE movies SET backdrop_url='/b.jpg', poster_url='/p.jpg' WHERE id=1")
    got = _art(conn, movies=[1, 3, "junk"])
    assert got[("movie", "1")] == {"landscape_url": "/api/video/backdrop/movie/1?w=780",
                                   "poster_url": "/api/video/poster/movie/1?w=342"}
    assert got[("movie", "3")] == {"landscape_url": None, "poster_url": None}


class _Db:
    def __init__(self, conn):  # noqa: F811
        self.conn = conn
        self.closed = 0

    def _get_connection(self):
        db = self

        class _C:
            def execute(self, *a):
                return db.conn.execute(*a)

            def close(self):
                db.closed += 1
        return _C()


def test_attach_fills_progress_rows_and_leaves_the_rest(conn):  # noqa: F811
    conn.execute("UPDATE episodes SET still_url='/still.jpg' WHERE id=1000")
    db = _Db(conn)
    rows = [{"item_type": "episode", "item_id": "1000", "meta": {"artwork": "/api/video/poster/season/100"}},
            {"item_type": "youtube", "item_id": "abc"},
            {"item_type": "episode", "item_id": "999999"}]
    card_art.attach(rows, db)
    assert rows[0]["still_url"] == "/api/video/poster/episode/1000?w=500"
    assert rows[0]["landscape_url"] in ("/api/video/banner/show/10?w=780",
                                        "/api/video/poster/episode/1000?w=500")
    assert "landscape_url" not in rows[1] and "landscape_url" not in rows[2]
    assert db.closed == 1


def test_attach_never_breaks_the_rail():
    class Broken:
        def _get_connection(self):
            raise sqlite3.OperationalError("locked")
    rows = [{"item_type": "movie", "item_id": "1"}]
    assert card_art.attach(rows, Broken()) == [{"item_type": "movie", "item_id": "1"}]


def test_recent_episodes_carry_the_card_fields(conn):  # noqa: F811
    conn.execute("UPDATE episodes SET still_url='/still.jpg' WHERE id=1001")
    conn.execute("UPDATE shows SET backdrop_url='/b.jpg' WHERE id=10")
    rows = {e["id"]: e for e in catalog.recent_episodes(conn)}
    assert rows[1001]["landscape_url"] == "/api/video/banner/show/10?w=780"
    assert rows[1000]["landscape_url"] == "/api/video/banner/show/10?w=780"
    assert rows[1001]["still_url"] == "/api/video/poster/episode/1001?w=500"


def test_a_show_sample_says_which_episodes_have_a_still(conn):  # noqa: F811
    conn.execute("UPDATE episodes SET still_url='/still.jpg' WHERE id=1001")
    show = dict(zip(catalog.SHOW_FIELDS, catalog.owned_shows(conn)[0]))
    assert [e[5] for e in show["episodes"]] == [0, 1]


@pytest.mark.parametrize("kind,art,want", [
    ("episode", "poster", "/t/p/w780/x.jpg"),
    ("season", "poster", "/t/p/w500/x.jpg"),
    ("movie", "backdrop", "/t/p/w780/x.jpg"),
])
def test_stills_are_sized_as_landscape(kind, art, want):
    from api.video.poster import _tmdb_resize
    wide = art == "backdrop" or kind == "episode"
    assert _tmdb_resize("https://image.tmdb.org/t/p/original/x.jpg", 500, wide).endswith(want)

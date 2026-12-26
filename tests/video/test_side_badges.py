"""the main watchlist and wishlist badges follow movies and tv access (PR 3,
A-D22), the way the anime badges follow anime's.

the counts are what the nav badges add up: a profile that can't see shows
counts no followed shows and no wished episodes, one that can't see movies
counts no wished movies and no followed people or studios (their follows
wish for films). the total leaves them too, so a member with tv off doesn't
carry a badge for shows it can't open.
"""

from __future__ import annotations

from tests.video.test_anime_permissions_reach import env  # noqa: F401 - the fixture


def _follow(db, kind, tmdb, title):
    assert db.add_to_watchlist(kind, tmdb, title, server_source="plex", profile_id=1)


def test_the_watchlist_badge_follows_tv_and_movies(env):  # noqa: F811
    client, db, as_member, _ids = env
    _follow(db, "show", 95396, "Severance")
    _follow(db, "show", 209867, "Frieren")
    _follow(db, "person", 287, "Brad Pitt")
    _follow(db, "studio", 3, "Pixar")
    as_member()
    w = client.get("/api/video/watchlist/counts").get_json()
    assert (w["show"], w["anime"], w["person"], w["studio"], w["total"]) == (1, 1, 1, 1, 4)
    as_member(**{"tv.access": False})
    w = client.get("/api/video/watchlist/counts").get_json()
    assert (w["show"], w["anime"], w["person"], w["studio"], w["total"]) == (0, 1, 1, 1, 3)
    as_member(**{"movies.access": False})
    w = client.get("/api/video/watchlist/counts").get_json()
    assert (w["show"], w["anime"], w["person"], w["studio"], w["total"]) == (1, 1, 0, 0, 2)


def test_the_wishlist_badge_follows_tv_and_movies(env):  # noqa: F811
    client, db, as_member, _ids = env
    db.add_movie_to_wishlist(603, "The Matrix", profile_id=1)
    as_member()
    c = client.get("/api/video/wishlist/counts").get_json()
    assert (c["movie"], c["show"], c["episode"], c["anime_episode"], c["total"]) == (1, 1, 2, 1, 4)
    as_member(**{"tv.access": False})
    c = client.get("/api/video/wishlist/counts").get_json()
    assert (c["movie"], c["show"], c["episode"], c["anime_episode"], c["total"]) == (1, 0, 0, 1, 2)
    as_member(**{"movies.access": False})
    c = client.get("/api/video/wishlist/counts").get_json()
    assert (c["movie"], c["show"], c["episode"], c["total"]) == (0, 1, 2, 3)


def test_an_admin_and_a_full_member_keep_every_count():
    from api.video.kids import VideoCap, counts_on_sides
    counts = {"show": 2, "person": 1, "total": 3}
    sides = {"show": "show", "person": "movie"}
    assert counts_on_sides(counts, None, sides, ("show", "person")) is counts
    assert counts_on_sides(counts, VideoCap(None, None, ()), sides, ("show", "person")) is counts
    # a key the counts don't carry is left alone
    assert counts_on_sides({"total": 0}, VideoCap(None, None, ("show",)), sides, ("show",)) == {"total": 0}

"""#2856: two shows of one name (TMNT 1987 and 2012) mixed on one page.

a TMDB show that links another TVDB series than the row's is another show:
its season posters, episodes and art would land on this one. the row's tvdb
id names the show unless the year says otherwise, and a Fix match clears the
season posters the old match filled in.
"""

from __future__ import annotations

from tests.video.test_wrong_tmdb_match import FakeTMDB, _client, db, fake_http  # noqa: F401

# test ids: the 1987 series and the 2012 one
TVDB_87, TVDB_12 = 74582, 261451
TMDB_87, TMDB_12 = 1957, 34976


def _details():
    return {
        TMDB_87: {"id": TMDB_87, "name": "Teenage Mutant Ninja Turtles", "first_air_date": "1987-12-28",
                  "external_ids": {"tvdb_id": TVDB_87}},
        TMDB_12: {"id": TMDB_12, "name": "Teenage Mutant Ninja Turtles", "first_air_date": "2012-09-29",
                  "external_ids": {"tvdb_id": TVDB_12}},
    }


def test_a_tmdb_id_of_the_other_show_follows_the_rows_tvdb_id(fake_http):
    fake_http(FakeTMDB(find={str(TVDB_87): {"tv_results": [{"id": TMDB_87}]}}, details=_details()))
    res = _client().match("show", "Teenage Mutant Ninja Turtles", 1987,
                          known_id=TMDB_12, tvdb_id=TVDB_87)
    assert res["id"] == TMDB_87


def test_a_name_hit_naming_another_tvdb_series_is_no_match(fake_http):
    fake_http(FakeTMDB(search=[{"id": TMDB_12, "name": "Teenage Mutant Ninja Turtles",
                                "first_air_date": "2012-09-29"}], details=_details()))
    assert _client().match("show", "Teenage Mutant Ninja Turtles", None, tvdb_id=TVDB_87) is None


def test_the_servers_tmdb_id_stays_when_the_year_agrees_with_it(fake_http):
    fake_http(FakeTMDB(find={str(TVDB_87): {"tv_results": [{"id": TMDB_87}]}}, details=_details()))
    res = _client().match("show", "Teenage Mutant Ninja Turtles", 2012,
                          known_id=TMDB_12, tvdb_id=TVDB_87)
    assert res["id"] == TMDB_12


def test_a_lookup_that_fails_while_following_fails_the_match(fake_http):
    import pytest

    class Down(FakeTMDB):
        def __call__(self, url, params=None, timeout=None, **kw):
            if "/find/" in url:
                raise ConnectionError("down")
            return super().__call__(url, params, timeout, **kw)

    fake_http(Down(details=_details()))
    with pytest.raises(ConnectionError):
        _client().match("show", "Teenage Mutant Ninja Turtles", 1987, known_id=TMDB_12, tvdb_id=TVDB_87)


def test_fix_match_clears_the_season_posters_the_old_match_filled(db):  # noqa: F811
    show = db.upsert_show_tree("plex", {
        "server_id": "s1", "title": "Teenage Mutant Ninja Turtles", "tmdb_id": TMDB_12,
        "seasons": [{"season_number": n, "poster_url": poster, "episodes": [{
            "server_id": f"e{n}", "episode_number": 1, "title": "ep",
            "files": [{"relative_path": f"/tv/TMNT/S0{n}E01.mkv", "size_bytes": 1}]}]}
            for n, poster in ((1, None), (2, "/library/metadata/9/thumb"))]})
    db.enrichment_apply("tmdb", "show", show, matched=True, external_id=TMDB_12, metadata={
        "seasons": [{"season_number": 1, "poster_url": "https://image.tmdb.org/t/p/original/s1.jpg"},
                    {"season_number": 2, "poster_url": "https://image.tmdb.org/t/p/original/s2.jpg"}]})
    conn = db._get_connection()
    try:
        posters = dict(conn.execute("SELECT season_number, poster_url FROM seasons WHERE show_id=?", (show,)))
        assert posters[1].startswith("https://image.tmdb.org/")
        assert db.rematch_item("show", show, "tmdb", TMDB_87)
        posters = dict(conn.execute("SELECT season_number, poster_url FROM seasons WHERE show_id=?", (show,)))
    finally:
        conn.close()
    # the wrong show's art is gone, the server's own stays
    assert posters.get(1) is None
    assert posters[2] == "/library/metadata/9/thumb"

"""anime quality profiles (PR 5): a profile can be used for anime.

'anime' is a fourth value of a quality profile's Used for, next to movie, tv
and both (QP-D3). it adds, it takes nothing away: an anime ask is offered the
anime profiles, the tv ones and the ones for both; a tv ask the tv ones and
both, never an anime-only one; movies as before. so a household whose anime
rows name tv profiles keeps working the day this lands. a member's get
window (get / manual search, its grabs) and the follow-style adds (movie
night's grab, the calendar's get missing) hold an anime show to the anime
rows too, as an anime ask is held (QP4, QP5). checked on both servers the
video side runs on (plex and jellyfin); with no anime folder nothing can be
set to anime and nothing changes.
"""

from __future__ import annotations

import pytest
from flask import Flask

import core.permission_store as store
from core import permissions as P
from core.video import quality_profile as qp
from tests.video.test_anime_requests import (  # noqa: F401 - fixtures
    ANIME_NEW, FRIEREN, SEVERANCE, TV_NEW, _ask, _filed, _sonarr, no_anime, seerr, world)


def _anime_only(db, ids):
    """the anime profile set to Used for: Anime"""
    assert db.set_named_quality_profile_media_type(ids["anime"], "anime")
    return ids["anime"]


def _offered(client, query):
    return [q["id"] for q in client.get("/api/video/requests/options?" + query).get_json()["qualities"]]


# ---- what fits each kind -------------------------------------------------------

def test_an_anime_profile_fits_anime_and_never_tv(world):
    _client, db, _as_member, ids = world
    _anime_only(db, ids)
    opts = qp.quality_options(db)
    anime = [o["id"] for o in qp.options_for_kind(opts, "anime")]
    show = [o["id"] for o in qp.options_for_kind(opts, "show")]
    movie = [o["id"] for o in qp.options_for_kind(opts, "movie")]
    assert ids["anime"] in anime and ids["tv"] in anime and 0 in anime
    assert ids["anime"] not in show and ids["tv"] in show
    assert ids["anime"] not in movie
    assert qp.media_types_for("episode") == ("tv",)
    assert qp.media_types_for("anime") == ("anime", "tv")


def test_the_resolver_lets_anime_have_it_and_refuses_it_for_tv(world):
    _client, db, _as_member, ids = world
    _anime_only(db, ids)
    opts = qp.quality_options(db)
    from tests.permissions_fixtures import member_ctx
    c = member_ctx(**{"anime.get": "ask", "tv.get": "ask"})
    assert P.resolve_request_quality(c, "anime", ids["anime"], options=opts).profile_id == ids["anime"]
    tv = P.resolve_request_quality(c, "tv", ids["anime"], options=opts)
    assert tv.refused and tv.error == P.QUALITY_NOT_ALLOWED
    # a tv profile on the anime rows keeps working (nothing stops fitting)
    assert P.resolve_request_quality(c, "anime", ids["tv"], options=opts).profile_id == ids["tv"]


# ---- the request sheet ---------------------------------------------------------

def test_an_anime_sheet_offers_anime_profiles_and_a_tv_sheet_doesnt(world):
    client, db, as_member, ids = world
    _anime_only(db, ids)
    as_member(**{"tv.get": "ask", "anime.get": "ask"})
    anime = _offered(client, "kind=anime&tmdb_id=%d" % ANIME_NEW)
    assert ids["anime"] in anime and ids["tv"] in anime
    by_title = _offered(client, "kind=show&tmdb_id=%d" % FRIEREN)
    assert ids["anime"] in by_title
    tv = _offered(client, "kind=show&tmdb_id=%d" % TV_NEW)
    assert ids["anime"] not in tv and ids["tv"] in tv


def test_a_member_asks_for_anime_on_an_anime_profile(world):
    client, db, as_member, ids = world
    _anime_only(db, ids)
    as_member(**{"tv.get": "ask", "anime.get": "ask"})
    r = _ask(client, "show", ANIME_NEW, quality_profile_id=ids["anime"])
    assert r.get_json()["asked"] is True, r.get_json()
    assert _filed(db, ANIME_NEW)["quality_profile_id"] == ids["anime"]
    refused = _ask(client, "show", TV_NEW, quality_profile_id=ids["anime"])
    assert refused.status_code == 403
    assert refused.get_json()["error"] == P.QUALITY_NOT_ALLOWED


def test_narrowed_anime_rows_naming_tv_profiles_still_ask(world):
    client, db, as_member, ids = world
    _anime_only(db, ids)
    as_member(**{"anime.get": "ask", "anime.quality": [ids["tv"]], "anime.quality_default": ids["tv"]})
    assert _ask(client, "show", ANIME_NEW).get_json()["asked"] is True
    assert _filed(db, ANIME_NEW)["quality_profile_id"] == ids["tv"]


def test_a_members_profile_names_include_their_anime_ones(world):
    client, db, as_member, ids = world
    _anime_only(db, ids)
    as_member(**{"tv.quality": [ids["tv"]], "anime.quality": [ids["anime"]]})
    every = [p["id"] for p in client.get("/api/video/downloads/quality/profiles").get_json()["profiles"]]
    assert ids["anime"] in every and ids["tv"] in every
    anime = [p["id"] for p in client.get("/api/video/downloads/quality/profiles?kind=anime")
             .get_json()["profiles"]]
    assert anime == [ids["anime"]]
    show = [p["id"] for p in client.get("/api/video/downloads/quality/profiles?kind=show")
            .get_json()["profiles"]]
    assert show == [ids["tv"]]


# ---- Used for: Anime ----------------------------------------------------------

def _used_for(client, pid, value):
    return client.put("/api/video/downloads/quality/profiles/%d/media-type" % pid, json={"media_type": value})


def test_a_profile_can_be_used_for_anime(world):
    client, db, _as_member, ids = world
    r = _used_for(client, ids["anime"], "anime")
    assert r.status_code == 200 and r.get_json()["media_type"] == "anime"
    listed = {p["id"]: p["media_type"] for p in client.get("/api/video/downloads/quality/profiles")
              .get_json()["profiles"]}
    assert listed[ids["anime"]] == "anime"
    # back to both, and junk still refused, naming anime
    assert _used_for(client, ids["anime"], "both").get_json()["media_type"] is None
    bad = _used_for(client, ids["anime"], "cartoons")
    assert bad.status_code == 400 and "anime" in bad.get_json()["error"]


def test_with_no_anime_folder_nothing_can_be_used_for_anime(no_anime):
    client, db, _as_member, ids = no_anime
    r = _used_for(client, ids["anime"], "anime")
    assert r.status_code == 400 and "anime folder" in r.get_json()["error"]
    assert db.get_named_quality_profile(ids["anime"])["media_type"] is None
    # the other values as before
    assert _used_for(client, ids["tv"], "tv").get_json()["media_type"] == "tv"


def test_with_no_anime_folder_a_member_lists_tv_and_movies_only(no_anime):
    client, _db, as_member, ids = no_anime
    as_member()
    asked = client.get("/api/video/downloads/quality/profiles?kind=anime").get_json()["profiles"]
    shows = client.get("/api/video/downloads/quality/profiles?kind=show").get_json()["profiles"]
    assert asked == shows


# ---- the people editor's lists ------------------------------------------------

@pytest.fixture
def people_lists(monkeypatch):
    """GET /api/permissions/quality-options over a given video db, as an admin"""
    import api.permissions_routes as routes
    import core.profile_context as pc

    class _Music:
        def list_quality_profiles(self):
            return []

    monkeypatch.setattr(pc, "is_admin_request", lambda: True)
    monkeypatch.setattr(routes, "get_database", lambda: _Music())
    app = Flask(__name__)
    app.register_blueprint(routes.bp)

    def lists(db):
        monkeypatch.setattr(routes, "get_video_db", lambda: db)
        body = app.test_client().get("/api/permissions/quality-options").get_json()
        return {k: [r["id"] for r in body[k]] for k in ("movies", "tv", "anime")}
    return lists


def test_the_anime_quality_list_has_anime_profiles_and_tvs_doesnt(world, people_lists):
    _client, db, _as_member, ids = world
    _anime_only(db, ids)
    out = people_lists(db)
    assert ids["anime"] in out["anime"] and ids["tv"] in out["anime"]
    assert ids["anime"] not in out["tv"] and ids["anime"] not in out["movies"]


def test_with_no_anime_folder_the_anime_list_is_tvs(no_anime, people_lists):
    _client, db, _as_member, _ids = no_anime
    out = people_lists(db)
    assert out["anime"] == out["tv"]


def test_the_anime_quality_help_names_anime_and_shows():
    # anime takes profiles used for anime, tv or both, so the people page says so
    assert P.CATALOGUE["anime.quality"].help == "Only profiles for anime or shows."
    assert P.CATALOGUE["tv.quality"].help == "Only profiles for shows."


# ---- seerr's clients ----------------------------------------------------------

def test_sonarr_offers_an_anime_profile_as_animes_only(seerr):
    client, h, put, ids = seerr
    _anime_only(h.db, ids)
    pid = put(71, **{"tv.get": "ask", "anime.get": "ask", "anime.quality_default": ids["anime"]})
    one = _sonarr(client, pid, 0)
    assert one["server"]["activeAnimeProfileId"] == ids["anime"]
    assert one["server"]["activeProfileId"] != ids["anime"]
    assert ids["anime"] in [p["id"] for p in one["profiles"]]


def test_a_seerr_ask_on_an_anime_profile_holds_for_anime_only(seerr):
    from tests.test_seerr_compat import BASE, KEY
    client, h, put, ids = seerr
    _anime_only(h.db, ids)
    pid = put(72, **{"tv.get": "ask", "anime.get": "ask"})
    r = client.post(BASE + "/request", json={"mediaType": "tv", "mediaId": ANIME_NEW, "seasons": [1],
                                             "profileId": ids["anime"]}, headers=KEY(pid))
    assert r.status_code == 201, r.get_json()
    assert h.db.list_video_requests(profile_id=pid)[0]["quality_profile_id"] == ids["anime"]
    r = client.post(BASE + "/request", json={"mediaType": "tv", "mediaId": TV_NEW, "seasons": [1],
                                             "profileId": ids["anime"]}, headers=KEY(pid))
    assert r.status_code == 403


def test_with_no_anime_rows_seerr_lists_no_anime_profile(seerr, monkeypatch):
    client, h, put, ids = seerr
    _anime_only(h.db, ids)
    monkeypatch.setattr(store, "anime_rows_live", lambda db=None: False)
    pid = put(73)
    one = _sonarr(client, pid, 0)
    assert one["server"]["activeAnimeProfileId"] is None
    listed = [p["id"] for p in one["profiles"]]
    assert ids["anime"] not in listed and ids["tv"] in listed


# ---- QP4: a member's get window holds an anime show to the anime rows ----------

def _for(client, tmdb):
    return client.get("/api/video/downloads/quality/for?kind=show&media_source=tmdb&media_id=%d" % tmdb).get_json()


def test_the_get_window_lists_animes_qualities_for_an_anime_show(world):
    client, db, as_member, ids = world
    as_member(**{"tv.quality": [ids["tv"]], "anime.quality": [ids["anime"], ids["spare"]]})
    for tmdb in (ANIME_NEW, FRIEREN):
        got = _for(client, tmdb)
        assert [p["id"] for p in got["profiles"]] == [ids["anime"], ids["spare"]], tmdb
        # nothing of its own: the anime library's default, as an anime ask gets
        assert got["profile_id"] == ids["anime"]
    tv = _for(client, SEVERANCE)
    assert [p["id"] for p in tv["profiles"]] == [ids["tv"]] and tv["profile_id"] == ids["tv"]


def test_the_get_window_starts_on_the_members_own_anime_default(world):
    client, _db, as_member, ids = world
    as_member(**{"anime.quality": [ids["anime"], ids["spare"]], "anime.quality_default": ids["spare"]})
    assert _for(client, ANIME_NEW)["profile_id"] == ids["spare"]


def test_a_title_s_own_pick_outside_the_anime_rows_is_held_to_them(world):
    client, db, as_member, ids = world
    db.set_title_profile_choice("show", ANIME_NEW, ids["tv"])
    as_member(**{"anime.quality": [ids["anime"]]})
    assert _for(client, ANIME_NEW)["profile_id"] == ids["anime"]
    # inside the rows it stays the household's pick
    as_member(**{"anime.quality": [ids["anime"], ids["tv"]]})
    assert _for(client, ANIME_NEW)["profile_id"] == ids["tv"]


def test_an_anime_only_member_gets_a_list_for_anime_and_none_for_tv(world):
    client, _db, as_member, ids = world
    as_member(**{"tv.access": False})
    assert _for(client, ANIME_NEW)["profiles"]
    assert _for(client, SEVERANCE)["profiles"] == []


def test_admins_get_window_is_as_before(world):
    client, _db, _as_member, ids = world
    got = _for(client, ANIME_NEW)
    assert {ids["tv"], ids["anime"], ids["spare"]} <= {p["id"] for p in got["profiles"]}
    assert got["member"] is False


def _search(client, tmdb, quality):
    return client.post("/api/video/downloads/search", json={
        "scope": "episode", "kind": "show", "media_source": "tmdb", "media_id": tmdb,
        "title": "Show %d" % tmdb, "season": 1, "episode": 1, "quality_profile_id": quality})


def test_a_member_searches_an_anime_show_on_an_anime_profile(world):
    client, db, as_member, ids = world
    _anime_only(db, ids)
    as_member(**{"tv.quality": [ids["tv"]], "anime.quality": [ids["anime"]]})
    assert _search(client, ANIME_NEW, ids["anime"]).status_code == 200
    refused = _search(client, TV_NEW, ids["anime"])
    assert refused.status_code == 403 and refused.get_json()["error"] == P.QUALITY_NOT_ALLOWED
    # tv's profile is not in this member's anime rows
    assert _search(client, ANIME_NEW, ids["tv"]).status_code == 403


def test_with_no_anime_folder_the_get_window_is_tvs(no_anime):
    client, _db, as_member, ids = no_anime
    as_member(**{"tv.quality": [ids["tv"]], "anime.quality": [ids["anime"]]})
    got = _for(client, FRIEREN)
    assert [p["id"] for p in got["profiles"]] == [ids["tv"]] and got["profile_id"] == ids["tv"]


# ---- QP5: movie night's grab and the calendar's get missing --------------------

def _wished(db, tmdb):
    conn = db._get_connection()
    try:
        return {r[0] for r in conn.execute(
            "SELECT quality_profile_id FROM video_wishlist WHERE tmdb_id=? AND kind='episode'", (tmdb,))}
    finally:
        conn.close()


@pytest.fixture
def quiet(monkeypatch):
    """no tmdb and no search kicked off by a grab"""
    import api.video.watch as watch
    import core.video.enrichment.engine as engine
    monkeypatch.setattr(watch, "_search_now", lambda *a, **k: None)
    monkeypatch.setattr(engine, "get_video_enrichment_engine", lambda: None)


def test_movie_nights_grab_of_an_anime_episode_takes_animes_quality(world, quiet):
    client, db, as_member, ids = world
    as_member(**{"tv.quality_default": ids["tv"], "anime.quality_default": ids["spare"],
                 "anime.quality": [ids["anime"], ids["spare"]]})
    for tmdb in (ANIME_NEW, TV_NEW):
        r = client.post("/api/video/watch/grab", json={"kd": "t", "id": tmdb, "s": 1, "e": 1, "ti": "x"})
        assert r.get_json()["success"] is True, r.get_json()
    assert _wished(db, ANIME_NEW) == {ids["spare"]}
    assert _wished(db, TV_NEW) == {ids["tv"]}


def test_movie_nights_grab_with_no_anime_folder_is_tvs(no_anime, quiet):
    client, db, as_member, ids = no_anime
    as_member(**{"tv.quality_default": ids["tv"], "anime.quality_default": ids["spare"]})
    assert client.post("/api/video/watch/grab", json={"kd": "t", "id": FRIEREN, "s": 1, "e": 2,
                                                      "ti": "x"}).get_json()["success"] is True
    assert _wished(db, FRIEREN) == {ids["tv"]}


def _missing(monkeypatch, db, shows):
    """the calendar's window: one aired, missing episode of each show"""
    import api.video.calendar as cal
    from core.video import calendar_state as cs
    conn = db._get_connection()
    try:
        lib = dict(conn.execute("SELECT tmdb_id, id FROM shows").fetchall())
    finally:
        conn.close()
    rows = [{"show_tmdb_id": t, "show_id": lib.get(t), "not_in_library": t not in lib,
             "show_title": "Show %d" % t, "season_number": 1, "episode_number": 9,
             "title": "E9", "air_date": "2026-12-01", "acq": cs.MISSING} for t in shows]
    monkeypatch.setattr(cal, "_episodes", lambda *a, **k: list(rows))
    monkeypatch.setattr(cal, "_annotate", lambda *a, **k: None)
    monkeypatch.setattr(cal, "_followed_rows", lambda *a, **k: [])


def _get_missing(client):
    return client.post("/api/video/calendar/wishlist-missing",
                       json={"start": "2026-12-01", "end": "2026-12-01", "followed": False})


def test_get_missing_gives_each_show_its_own_rows_quality(world, monkeypatch):
    client, db, as_member, ids = world
    _missing(monkeypatch, db, (FRIEREN, ANIME_NEW, SEVERANCE))
    as_member(**{"tv.quality_default": ids["tv"], "anime.quality": [ids["anime"], ids["spare"]]})
    out = _get_missing(client).get_json()
    assert out["success"] and out["anime"] == 2 and out["shows"] == 1
    # no anime default of their own: the anime library's
    assert _wished(db, FRIEREN) == {ids["anime"]} and _wished(db, ANIME_NEW) == {ids["anime"]}
    assert _wished(db, SEVERANCE) == {ids["tv"]}


def test_get_missing_refuses_before_adding_anything(world, monkeypatch):
    client, db, as_member, ids = world
    _missing(monkeypatch, db, (SEVERANCE, ANIME_NEW))
    # anime's usual quality needs an OK: nothing is added, tv's show included
    as_member(**{"anime.quality": [ids["anime"]], "anime.quality_ask": [ids["anime"]]})
    r = _get_missing(client)
    assert r.status_code == 403 and r.get_json()["error"] == "needs_approval"
    assert _wished(db, SEVERANCE) == set() and _wished(db, ANIME_NEW) == set()


def test_get_missing_with_no_anime_folder_is_tvs(no_anime, monkeypatch):
    client, db, as_member, ids = no_anime
    _missing(monkeypatch, db, (FRIEREN, SEVERANCE))
    as_member(**{"tv.quality_default": ids["tv"], "anime.quality_default": ids["spare"]})
    assert _get_missing(client).get_json()["added"] == 2
    assert _wished(db, FRIEREN) == {ids["tv"]} and _wished(db, SEVERANCE) == {ids["tv"]}

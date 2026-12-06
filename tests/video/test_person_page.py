"""person pages (dec 2 2026): what tmdb's person record becomes, the local
half (/person/<id>/library: titles, up next, collaborators, follow state),
the watch layer on the filmography, the follow route and the kids cap on
all of it. tmdb is never called: the client's requests.get is replaced."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

from core.video import person_page
from core.video.enrichment.clients import TMDBClient
from database.video_database import VideoDatabase

KID, MEMBER, NO_GET = 2, 3, 4
_PROFILES = {
    KID: {"id": KID, "is_admin": False, "hide_explicit": True, "max_rating": "PG"},
    MEMBER: {"id": MEMBER, "is_admin": False, "hide_explicit": False, "max_rating": None},
    NO_GET: {"id": NO_GET, "is_admin": False, "hide_explicit": False, "max_rating": None},
}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import api.video as videoapi
    import core.content_filter as cf
    import core.video.sources as vsrc
    videoapi._video_db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    monkeypatch.setattr(cf, "_load_profile", lambda pid: _PROFILES.get(pid))
    monkeypatch.setattr(vsrc, "resolve_video_server", lambda *a, **k: "plex")
    # the player's own progress: none, and never the real player.db
    monkeypatch.setattr(person_page, "player_progress", lambda db, pid: (set(), {}))
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")

    @app.before_request
    def _fake_profile():
        from flask import g, request
        g.profile_id = int(request.headers.get("X-Test-Profile", 1))
        g.profile_name = "Tester %s" % g.profile_id
        g.can_download = g.profile_id != NO_GET
        g.request_limit = 0
        g.allowed_sides = "both"
        g.is_admin = g.profile_id == 1

    try:
        yield app.test_client(), videoapi._video_db
    finally:
        videoapi._video_db = None


def _as(pid):
    return {"X-Test-Profile": str(pid)}


def _movie(db, sid, title, rating, tmdb_id, year=2020, score=None, has_file=True):
    mid = db.upsert_movie("plex", {"server_id": sid, "title": title, "year": year,
                                   "tmdb_id": tmdb_id, "content_rating": rating})
    conn = db._get_connection()
    conn.execute("UPDATE movies SET rating=?, has_file=?, runtime_minutes=100 WHERE id=?",
                 (score, 1 if has_file else 0, mid))
    conn.commit()
    conn.close()
    return mid


def _credits(db, movie_id, cast, crew=()):
    conn = db._get_connection()
    VideoDatabase._set_credits(conn, "movie_id", movie_id,
                               [{"name": n, "tmdb_id": t, "character": "Role"} for n, t in cast],
                               [{"name": n, "tmdb_id": t, "job": j} for n, t, j in crew])
    conn.commit()
    conn.close()


def _watch(db, movie_id, play_count=0, offset_ms=0):
    conn = db._get_connection()
    conn.execute("UPDATE movies SET play_count=?, view_offset_ms=?, last_viewed_at=? WHERE id=?",
                 (play_count, offset_ms, "2026-11-30 10:00:00", movie_id))
    conn.commit()
    conn.close()


# ── what tmdb's person record becomes ───────────────────────────────────────

TMDB_PERSON = {
    "id": 287, "name": "Brad Pitt", "known_for_department": "Acting",
    "profile_path": "/p.jpg", "homepage": "javascript:alert(1)",
    "images": {"profiles": [{"file_path": "/a%d.jpg" % i} for i in range(80)]},
    "external_ids": {"imdb_id": "nm0000093", "wikidata_id": "Q35332", "instagram_id": "@bradpitt",
                     "twitter_id": "bad id/../x", "tiktok_id": None},
    "tagged_images": {"results": [
        {"file_path": "/s1.jpg", "image_type": "backdrop", "media_type": "movie",
         "media": {"id": 550, "title": "Fight Club"}},
        {"file_path": "/s2.jpg", "image_type": "poster", "media_type": "movie",
         "media": {"id": 550, "title": "Fight Club"}},
        {"file_path": "/s3.jpg", "image_type": "still", "media_type": "tv",
         "media": {"id": 9, "name": "Friends"}},
        {"file_path": "/s1.jpg", "image_type": "backdrop", "media_type": "movie",
         "media": {"id": 550, "title": "Fight Club"}}]},
    "combined_credits": {
        "cast": [{"media_type": "movie", "id": 550, "title": "Fight Club", "character": "Tyler",
                  "release_date": "1999-10-15", "popularity": 50, "vote_average": 8.43,
                  "vote_count": 30000, "poster_path": "/fc.jpg", "backdrop_path": "/fcb.jpg"},
                 {"media_type": "tv", "id": 9, "name": "Friends", "character": "Will",
                  "first_air_date": "1994-09-22", "popularity": 80, "episode_count": 1}],
        "crew": [{"media_type": "movie", "id": 550, "title": "Fight Club", "department": "Production",
                  "job": "Producer"},
                 {"media_type": "movie", "id": 77, "title": "Babylon 2", "department": "Production",
                  "job": "Producer", "release_date": "2099-01-01", "popularity": 1}]},
}


def test_person_from_keeps_every_job_ratings_and_the_new_fields():
    p = TMDBClient("k").person_from(TMDB_PERSON)
    fc = next(c for c in p["credits"] if c["tmdb_id"] == 550)
    # one card per title, both jobs on it, acting first
    assert fc["department"] == "Acting" and fc["role"] == "Tyler"
    assert fc["jobs"] == [{"department": "Acting", "role": "Tyler"},
                          {"department": "Production", "role": "Producer"}]
    assert fc["rating"] == 8.4 and fc["votes"] == 30000
    assert fc["backdrop"].endswith("/fcb.jpg")
    assert next(c for c in p["credits"] if c["tmdb_id"] == 9)["episodes"] == 1
    assert len([c for c in p["credits"] if c["tmdb_id"] == 550]) == 1
    # every profile photo, up to the cap (was 16)
    assert len(p["photos"]) == TMDBClient.PERSON_PHOTOS_MAX
    # stills: backdrops and stills only, deduped, each knows its title
    assert [(s["kind"], s["tmdb_id"]) for s in p["stills"]] == [("movie", 550), ("show", 9)]
    assert p["stills"][1]["title"] == "Friends"


def test_person_links_only_build_from_clean_ids():
    links = TMDBClient.person_links(TMDB_PERSON["external_ids"], TMDB_PERSON["homepage"])
    by = {x["site"]: x["url"] for x in links}
    assert by["imdb"] == "https://www.imdb.com/name/nm0000093"
    assert by["wikipedia"].endswith("/enwiki/Q35332")
    assert by["wikidata"] == "https://www.wikidata.org/wiki/Q35332"
    assert by["instagram"] == "https://www.instagram.com/bradpitt"
    # a id with a slash and a homepage that isn't http(s) give nothing
    assert "x" not in by and "homepage" not in by and "tiktok" not in by
    assert TMDBClient.person_links({}, "https://brad.example")[0]["site"] == "homepage"


def test_person_asks_tmdb_for_tagged_images_too(monkeypatch):
    import requests
    seen = {}

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return TMDB_PERSON

    def fake_get(url, params=None, timeout=None):
        seen.update(params or {}, url=url)
        return R()
    monkeypatch.setattr(requests, "get", fake_get)
    p = TMDBClient("k").person(287)
    assert seen["url"].endswith("/person/287")
    assert set(seen["append_to_response"].split(",")) == {
        "combined_credits", "external_ids", "images", "tagged_images"}
    assert p["links"] and p["stills"]


def test_person_detail_never_writes_ownership_into_the_cache():
    from core.video.enrichment.engine import VideoEnrichmentEngine
    eng = VideoEnrichmentEngine.__new__(VideoEnrichmentEngine)
    from core.video.enrichment.cache import TTLCache
    eng._cache = TTLCache(maxsize=8, ttl=60)
    rec = TMDBClient("k").person_from(TMDB_PERSON)
    eng.workers = {"tmdb": SimpleNamespace(enabled=True, client=SimpleNamespace(person=lambda t: rec))}
    eng.db = SimpleNamespace(library_id_for_tmdb=lambda kind, tid, srv: 5 if tid == 550 else None)
    eng._server = lambda: "plex"
    out = eng.person_detail(287)
    assert next(c for c in out["credits"] if c["tmdb_id"] == 550)["library_id"] == 5
    cached = eng._cache_get(("person", 287))
    assert all("library_id" not in c for c in cached["credits"])


# ── the local half ──────────────────────────────────────────────────────────

def _library(db):
    """brad (287) in four movies: heat (watched), seven (half way), troy
    (unwatched, rated 7), snatch (unwatched, rated 8, R). david (7467)
    directed three of them, edward (819) acted in one."""
    heat = _movie(db, "m1", "Heat", "PG", 949, year=1995, score=8.0)
    seven = _movie(db, "m2", "Seven", "PG", 807, year=1995, score=8.3)
    troy = _movie(db, "m3", "Troy", "PG", 652, year=2004, score=7.0)
    snatch = _movie(db, "m4", "Snatch", "R", 107, year=2000, score=8.0)
    _credits(db, heat, [("Brad Pitt", 287)], [("David Fincher", 7467, "Director")])
    _credits(db, seven, [("Brad Pitt", 287), ("Edward Norton", 819)], [("David Fincher", 7467, "Director")])
    _credits(db, troy, [("Brad Pitt", 287)])
    _credits(db, snatch, [("Brad Pitt", 287)], [("David Fincher", 7467, "Director")])
    _watch(db, heat, play_count=1)
    _watch(db, seven, offset_ms=3_000_000)
    return heat, seven, troy, snatch


def test_library_half_titles_up_next_and_collaborators(client):
    c, db = client
    heat, seven, troy, snatch = _library(db)
    d = c.get("/api/video/person/287/library").get_json()
    assert d["name"] == "Brad Pitt"
    assert {t["library_id"] for t in d["titles"]} == {heat, seven, troy, snatch}
    states = {t["library_id"]: t["watch"]["state"] for t in d["titles"]}
    assert states == {heat: "watched", seven: "started", troy: "new", snatch: "new"}
    assert next(t for t in d["titles"] if t["library_id"] == seven)["watch"]["progress"] == 0.5
    # started first, then unwatched best rated first; watched ones never
    assert [t["library_id"] for t in d["up_next"]] == [seven, snatch, troy]
    # fincher is on three of them, norton only one: only fincher counts
    assert [(p["tmdb_id"], p["shared"], p["job"]) for p in d["collaborators"]] == [(7467, 3, "Director")]
    assert d["following"] is False and d["can_follow"] is True


def test_library_half_keeps_the_kids_cap_collaborators_included(client):
    c, db = client
    heat, seven, troy, snatch = _library(db)
    d = c.get("/api/video/person/287/library", headers=_as(KID)).get_json()
    assert snatch not in {t["library_id"] for t in d["titles"]}
    assert snatch not in {t["library_id"] for t in d["up_next"]}
    # without snatch fincher still shares two, but the count says two
    assert [(p["tmdb_id"], p["shared"]) for p in d["collaborators"]] == [(7467, 2)]


def test_up_next_skips_titles_with_nothing_to_play(client):
    c, db = client
    gone = _movie(db, "m9", "Gone", "PG", 1, score=9.9, has_file=False)
    _credits(db, gone, [("Brad Pitt", 287)])
    d = c.get("/api/video/person/287/library").get_json()
    assert d["titles"] and d["up_next"] == []


def test_library_half_for_someone_we_dont_know_is_empty(client):
    c, _db = client
    d = c.get("/api/video/person/999/library").get_json()
    assert d["titles"] == [] and d["up_next"] == [] and d["collaborators"] == []


def test_player_progress_counts_on_the_library_half(client, monkeypatch):
    c, db = client
    heat, seven, troy, snatch = _library(db)
    # troy half watched in the player itself, snatch finished there
    monkeypatch.setattr(person_page, "player_progress", lambda pdb, pid: (
        {("movie", snatch)}, {("movie", troy): (0.25, 9e9)}))
    d = c.get("/api/video/person/287/library").get_json()
    states = {t["library_id"]: t["watch"]["state"] for t in d["titles"]}
    assert states[snatch] == "watched" and states[troy] == "started"
    assert [t["library_id"] for t in d["up_next"]] == [troy, seven]


# ── the tmdb half's per-profile layer ───────────────────────────────────────

def _engine_returns(monkeypatch, db, record):
    import core.video.enrichment.engine as eng

    def detail(tid):
        out = dict(record)
        out["credits"] = [dict(x, library_id=db.library_id_for_tmdb(x["kind"], x["tmdb_id"], "plex"))
                          for x in record["credits"]]
        return out
    monkeypatch.setattr(eng, "get_video_enrichment_engine", lambda: SimpleNamespace(person_detail=detail))


def test_person_detail_marks_watch_upcoming_and_up_next(client, monkeypatch):
    c, db = client
    heat, seven, troy, snatch = _library(db)
    rec = {"name": "Brad Pitt", "stills": [], "credits": [
        {"kind": "movie", "tmdb_id": 949, "title": "Heat", "date": "1995-12-15", "rating": 8.0},
        {"kind": "movie", "tmdb_id": 652, "title": "Troy", "date": "2004-05-14", "rating": 7.0},
        {"kind": "movie", "tmdb_id": 77, "title": "Later", "date": "2099-01-01"},
        {"kind": "movie", "tmdb_id": 5, "title": "Undated"}]}
    _engine_returns(monkeypatch, db, rec)
    d = c.get("/api/video/person/287").get_json()
    by = {x["tmdb_id"]: x for x in d["credits"]}
    assert by[949]["watch"]["state"] == "watched" and by[652]["watch"]["state"] == "new"
    assert "watch" not in by[77]
    assert by[77]["upcoming"] is True and by[949]["upcoming"] is False and by[5]["upcoming"] is False
    assert [t["library_id"] for t in d["up_next"]] == [troy]


def test_person_detail_kid_loses_over_cap_credits_and_stills(client, monkeypatch):
    c, db = client
    _library(db)
    rec = {"name": "Brad Pitt", "credits": [
        {"kind": "movie", "tmdb_id": 949, "title": "Heat"},
        {"kind": "movie", "tmdb_id": 107, "title": "Snatch"}],
        "stills": [{"kind": "movie", "tmdb_id": 949, "thumb": "a", "full": "a"},
                   {"kind": "movie", "tmdb_id": 107, "thumb": "b", "full": "b"},
                   {"kind": "movie", "tmdb_id": 4242, "thumb": "c", "full": "c"}]}
    _engine_returns(monkeypatch, db, rec)
    kid = c.get("/api/video/person/287", headers=_as(KID)).get_json()
    assert [x["tmdb_id"] for x in kid["credits"]] == [949]
    # a still from an unknown title can't be vouched for, so the kid loses it too
    assert [x["tmdb_id"] for x in kid["stills"]] == [949]
    member = c.get("/api/video/person/287", headers=_as(MEMBER)).get_json()
    assert len(member["credits"]) == 2 and len(member["stills"]) == 3


# ── follow ──────────────────────────────────────────────────────────────────

def test_follow_and_unfollow_use_the_watchlist(client):
    c, db = client
    r = c.post("/api/video/person/287/follow", json={"name": "Brad Pitt",
                                                     "photo": "https://image.tmdb.org/t/p/w185/p.jpg"})
    assert r.get_json() == {"success": True, "following": True}
    assert db.watchlist_state("person", [287], profile_id=1)
    assert c.get("/api/video/person/287/library").get_json()["following"] is True
    # it's per profile
    assert c.get("/api/video/person/287/library", headers=_as(MEMBER)).get_json()["following"] is False
    assert c.delete("/api/video/person/287/follow").get_json()["following"] is False
    assert not db.watchlist_state("person", [287], profile_id=1)


def test_follow_keeps_only_tmdb_photos(client):
    c, db = client
    c.post("/api/video/person/287/follow", json={"name": "Brad", "photo": "https://evil.example/x.jpg"})
    row = db.list_watchlist(profile_id=1)
    assert [r.get("poster_url") for r in row if r.get("kind") == "person"] == [None]


def test_follow_needs_the_download_right(client):
    c, _db = client
    lib = c.get("/api/video/person/287/library", headers=_as(NO_GET)).get_json()
    assert lib["can_follow"] is False
    r = c.post("/api/video/person/287/follow", json={"name": "Brad"}, headers=_as(NO_GET))
    assert r.status_code == 403
    assert c.delete("/api/video/person/287/follow", headers=_as(NO_GET)).status_code == 403
    assert c.post("/api/video/person/287/follow", json={"name": "Brad"},
                  headers=_as(MEMBER)).status_code == 200


def test_follow_route_is_a_get_action_in_the_gate():
    from api.video import access
    assert access.is_get_action("/api/video/person/287/follow", "POST")
    assert access.is_get_action("/api/video/person/287/follow", "DELETE")
    assert not access.is_get_action("/api/video/person/287/library", "GET")
    assert access.route_access("/api/video/person/287/follow", "POST") == ("perm", ("movies.get", "tv.get", "anime.get"))


def test_a_second_library_copy_is_one_title(client):
    c, db = client
    heat, seven, troy, snatch = _library(db)
    # heat again in a 4K library: unwatched there, but it's the same film
    heat4k = _movie(db, "m1-4k", "Heat", "PG", 949, year=1995, score=8.0)
    _credits(db, heat4k, [("Brad Pitt", 287)], [("David Fincher", 7467, "Director")])
    d = c.get("/api/video/person/287/library").get_json()
    assert [t["title"] for t in d["titles"]].count("Heat") == 1
    assert "Heat" not in [t["title"] for t in d["up_next"]]
    # fincher is still on three films, not four
    assert [(p["tmdb_id"], p["shared"]) for p in d["collaborators"]] == [(7467, 3)]

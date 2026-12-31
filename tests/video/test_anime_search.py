"""anime apart in search and discover: while an anime library is usable every
show row the enrichment engine hands out (search, discover rails, trending,
the hero) says whether it is anime, by the anime rule: an owned show by its
library row on this server, a show in no library here by its rows elsewhere
or its stored type, and a show SoulSync knows nothing about by TMDB's own row
(Animation in Japanese; a list row carries no keywords). discover's Top 10
today gets an Anime row (trending_anime_today): the anime among TMDB's
trending TV today, in trending order, topped up from popular anime (TMDB's
'anime' keyword together with its Animation in Japanese) when fewer than ten
are trending. with no anime folder nothing is marked and the row is empty.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

from core.video import libraries
from core.video.anime_hint import tmdb_list_item_suggests_anime
from core.video.enrichment.clients import TMDBClient
from core.video.enrichment.engine import VideoEnrichmentEngine
from database.video_database import VideoDatabase

TV, ANIME = "/media/tv", "/media/anime"

# in the library: (title, tmdb id, server library, folder its file is in)
LIBRARY = (
    ("Frieren", 209867, "Anime", ANIME),
    ("Severance", 95396, "TV Shows", TV),
    ("Chainsaw Man", 114410, "Anime", ANIME),
)
# what TMDB's rows look like (genre_ids + original_language, never keywords)
ANIMATION_JA = {"genre_ids": [16, 10759], "original_language": "ja"}
ANIMATION_EN = {"genre_ids": [16, 35], "original_language": "en"}
DRAMA_JA = {"genre_ids": [18], "original_language": "ja"}


def _row(tmdb, title, **raw):
    return {"kind": "show", "tmdb_id": tmdb, "title": title,
            "tmdb_anime": tmdb_list_item_suggests_anime(raw)}


@pytest.fixture(params=["plex", "jellyfin"])
def env(request, tmp_path, monkeypatch):
    import core.video.sources as sources
    server = request.param
    monkeypatch.setattr(sources, "resolve_video_server", lambda *a, **k: server)
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("tv_path", TV)
    db.set_setting("anime_path", ANIME)
    db.set_library_selection(server, "Movies", "TV Shows", tv_more=["Anime"], anime=["Anime"])
    for n, (title, tmdb, library, folder) in enumerate(LIBRARY):
        show_id = db.upsert_show_tree(server, {
            "server_id": "%s-%d" % (server, n), "title": title, "tmdb_id": tmdb, "library": library,
            "seasons": [{"season_number": 1, "episodes": [{"episode_number": 1, "title": "E1"}]}]})
        conn = db._get_connection()
        try:
            ep = conn.execute("SELECT id FROM episodes WHERE show_id=?", (show_id,)).fetchone()[0]
            conn.execute("INSERT INTO media_files (episode_id, relative_path, size_bytes) VALUES (?,?,1)",
                         (ep, "%s/%s/S01E01.mkv" % (folder, title)))
            conn.execute("UPDATE episodes SET has_file=1 WHERE id=?", (ep,))
            conn.commit()
        finally:
            conn.close()
    libraries.attribute_files(db)
    db.set_show_type_hint(777001, "anime", "user")      # not owned, stored anime
    db.set_show_type_hint(888001, "standard", "user")   # not owned, stored TV, though TMDB's row says anime
    eng = VideoEnrichmentEngine(db, {})
    return db, eng, server


def _rows():
    return [
        {"kind": "movie", "tmdb_id": 603, "title": "The Matrix"},
        _row(209867, "Frieren", **ANIMATION_JA),            # owned, anime library
        _row(95396, "Severance", **DRAMA_JA),               # owned, TV library
        _row(114410, "Chainsaw Man", **ANIMATION_JA),       # owned, anime library
        _row(777001, "Spy x Family", **ANIMATION_EN),       # stored anime beats TMDB's row
        _row(888001, "Pluto", **ANIMATION_JA),              # stored TV beats TMDB's row
        _row(555001, "Dan Da Dan", **ANIMATION_JA),         # unknown: TMDB's row
        _row(555002, "Arcane", **ANIMATION_EN),             # unknown, Animation in English: TV
        _row(555003, "Shogun", **DRAMA_JA),                 # unknown, Japanese drama: TV
    ]


def test_a_tmdb_list_row_is_anime_only_for_animation_in_japanese():
    assert tmdb_list_item_suggests_anime(ANIMATION_JA)
    assert not tmdb_list_item_suggests_anime(ANIMATION_EN)
    assert not tmdb_list_item_suggests_anime(DRAMA_JA)
    assert not tmdb_list_item_suggests_anime({"original_language": "ja"})
    assert not tmdb_list_item_suggests_anime(None)
    assert not tmdb_list_item_suggests_anime({"genre_ids": "16", "original_language": "ja"})


def test_the_client_carries_tmdbs_word_on_every_show_row_and_no_movie_row(monkeypatch):
    rows = TMDBClient("k")._disc_map([
        {"id": 1, "media_type": "tv", "name": "A", **ANIMATION_JA},
        {"id": 2, "media_type": "tv", "name": "B", **DRAMA_JA},
        {"id": 3, "media_type": "movie", "title": "C", **ANIMATION_JA},
    ], None)
    assert [r.get("tmdb_anime") for r in rows] == [True, False, None]
    assert "tmdb_anime" not in rows[2]

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"results": [{"id": 9, "media_type": "tv", "name": "D", **ANIMATION_JA},
                                {"id": 8, "media_type": "movie", "title": "E", **ANIMATION_JA}]}

    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: R())
    found = TMDBClient("k").search("d")
    assert found[0]["tmdb_anime"] is True and "tmdb_anime" not in found[1]


def test_every_show_row_says_whether_it_is_anime(env):
    _db, eng, _server = env
    rows = {r["title"]: r for r in eng._stamp_owned(_rows())}
    assert "anime" not in rows["The Matrix"]
    anime = {t for t, r in rows.items() if r.get("anime") is True}
    tv = {t for t, r in rows.items() if r.get("anime") is False}
    assert anime == {"Frieren", "Chainsaw Man", "Spy x Family", "Dan Da Dan"}
    assert tv == {"Severance", "Pluto", "Arcane", "Shogun"}
    assert rows["Frieren"]["library_id"] is not None and rows["Dan Da Dan"]["library_id"] is None


def test_an_owned_show_goes_by_its_own_row_not_tmdb(env):
    db, eng, _server = env
    # TMDB's row says anime, but the library files Severance with TV
    rows = eng._stamp_owned([_row(95396, "Severance", **ANIMATION_JA)])
    assert rows[0]["anime"] is False


def test_with_no_anime_folder_nothing_is_marked_and_the_anime_row_is_empty(env, monkeypatch):
    db, eng, _server = env
    db.set_setting("anime_path", "")
    rows = eng._stamp_owned(_rows())
    assert all("anime" not in r for r in rows)
    _tmdb(eng, {1: [_row(555001, "Dan Da Dan", **ANIMATION_JA)]})
    monkeypatch.setattr(eng, "discover_filter", lambda *a, **k: pytest.fail("no TMDB call without anime"))
    assert eng.anime_trending_today() == []
    assert eng.workers["tmdb"].client.asked == []


def test_a_stale_mark_is_taken_off_when_the_anime_folder_goes(env):
    db, eng, _server = env
    rows = eng._stamp_owned(_rows())            # the engine caches rows and stamps them again
    db.set_setting("anime_path", "")
    assert all("anime" not in r for r in eng._stamp_owned(rows))


class _Trending:
    """TMDB's trending TV today, by page; records what was asked."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def trending(self, window="week", kind=None, page=1):
        self.asked.append((window, kind, page))
        return [dict(r) for r in self.pages.get(page, [])]


def _tmdb(eng, pages):
    eng.workers["tmdb"] = SimpleNamespace(enabled=True, client=_Trending(pages))
    return eng.workers["tmdb"].client


def _unknown(n, raw=ANIMATION_JA):
    return [_row(600000 + i, "Anime %d" % i, **raw) for i in range(n)]


def test_the_anime_row_is_todays_trending_anime_in_trending_order(env, monkeypatch):
    _db, eng, _server = env
    page1 = [_row(555003, "Shogun", **DRAMA_JA), _row(555001, "Dan Da Dan", **ANIMATION_JA),
             _row(95396, "Severance", **ANIMATION_JA), _row(209867, "Frieren", **DRAMA_JA)]
    client = _tmdb(eng, {1: page1 + _unknown(4), 2: _unknown(6, ANIMATION_EN) + [_row(700001, "Late", **ANIMATION_JA)]})
    monkeypatch.setattr(eng, "_anime_popular", lambda: [])
    out = eng.anime_trending_today()
    # trending order; an owned show goes by its library row (Frieren yes, Severance no)
    assert [r["title"] for r in out][:2] == ["Dan Da Dan", "Frieren"]
    assert "Severance" not in [r["title"] for r in out] and "Shogun" not in [r["title"] for r in out]
    assert len(out) == 7 and out[-1]["title"] == "Late"
    assert [a[2] for a in client.asked] == [1, 2, 3, 4, 5]
    assert all(a[:2] == ("day", "show") for a in client.asked)


def test_it_stops_reading_trending_once_it_has_ten(env, monkeypatch):
    _db, eng, _server = env
    client = _tmdb(eng, {1: _unknown(12)})
    monkeypatch.setattr(eng, "_anime_popular", lambda: pytest.fail("no fill when ten are trending"))
    assert len(eng.anime_trending_today()) == 12
    assert [a[2] for a in client.asked] == [1]


def test_too_few_trending_anime_are_topped_up_from_popular_anime(env, monkeypatch):
    _db, eng, _server = env
    _tmdb(eng, {1: [_row(555001, "Dan Da Dan", **ANIMATION_JA)]})
    popular = [dict(_row(555001, "Dan Da Dan", **ANIMATION_JA), anime=True)] + [
        dict(r, anime=True) for r in _unknown(12)]
    monkeypatch.setattr(eng, "_anime_popular", lambda: popular)
    out = eng.anime_trending_today()
    assert out[0]["title"] == "Dan Da Dan" and len(out) == 10
    assert [r["title"] for r in out].count("Dan Da Dan") == 1


def test_the_second_trending_read_shares_the_tv_rows_cache(env, monkeypatch):
    _db, eng, _server = env
    client = _tmdb(eng, {1: _unknown(10)})
    eng.trending(window="day", kind="show")             # the TV Shows row reads page 1 first
    eng.anime_trending_today()
    assert [a[2] for a in client.asked] == [1]


def _popular(eng, monkeypatch, *, kw=210024):
    asked = []

    def discover_filter(kind, **k):
        asked.append((kind, k))
        if k.get("keywords"):
            rows = [_row(555004, "Kaiju No. 8", **ANIMATION_EN), _row(555001, "Dan Da Dan", **ANIMATION_JA)]
            pops = [80, 50]
        else:
            rows = [_row(555001, "Dan Da Dan", **ANIMATION_JA), _row(888001, "Pluto", **ANIMATION_JA),
                    _row(209867, "Frieren", **ANIMATION_JA)]
            pops = [50, 99, 40]
        for r, p in zip(rows, pops, strict=True):
            r["popularity"] = p
        return eng._stamp_owned(rows)

    monkeypatch.setattr(eng, "discover_filter", discover_filter)
    monkeypatch.setattr(eng, "keyword_id", lambda q: kw if q == "anime" else None)
    return eng._anime_popular(), asked


def test_the_fill_is_the_keyword_and_animation_in_japanese_by_popularity(env, monkeypatch):
    _db, eng, _server = env
    out, asked = _popular(eng, monkeypatch)
    # Kaiju No. 8 comes from the keyword query, so it is tagged anime by TMDB even
    # though its row says English; Pluto's stored type is TV, so it stays out
    assert [r["title"] for r in out] == ["Kaiju No. 8", "Dan Da Dan", "Frieren"]
    assert out[0]["anime"] is True
    assert ("show", {"genre": "16", "language": "ja", "sort_by": "popularity.desc", "page": 1}) in asked
    assert ("show", {"keywords": "210024", "sort_by": "popularity.desc", "page": 1}) in asked


def test_the_fill_still_comes_without_the_keyword(env, monkeypatch):
    _db, eng, _server = env
    out, asked = _popular(eng, monkeypatch, kw=None)
    assert [r["title"] for r in out] == ["Dan Da Dan", "Frieren"]
    assert len(asked) == 1


def test_discover_list_serves_the_anime_row(env, monkeypatch):
    import api.video as videoapi
    import core.video.enrichment.engine as engmod
    db, eng, _server = env
    monkeypatch.setattr(engmod, "get_video_enrichment_engine", lambda: eng)
    monkeypatch.setattr(eng, "anime_trending_today", lambda: [dict(_row(555001, "Dan Da Dan", **ANIMATION_JA), anime=True)])
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    with app.test_client() as c:
        r = c.get("/api/video/discover/list?key=trending_anime_today&lang=any")
        assert r.status_code == 200
        assert [i["title"] for i in r.get_json()["items"]] == ["Dan Da Dan"]

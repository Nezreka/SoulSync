"""sizes of anime's own in a quality profile (Settings > Quality).

one profile often serves tv and anime, and an anime episode is a different
size. with "Separate sizes for anime" on, an anime show is judged by anime's
max and preferred episode size and its season pack limits; off (the default)
the tv sizes count for both, as before. checked on every path that judges a
release (get / manual search, the wishlist, rss, the retry after a failed
download) and on both servers the video side runs on.
"""

from __future__ import annotations

import json

import pytest

from core.video import quality_profile as qp
from tests.video.test_anime_requests import (  # noqa: F401 - fixtures
    ANIME_NEW, FRIEREN, SEVERANCE, TV_NEW, no_anime, world)

GB = 1024 ** 3
TV_SIZES = {"max_episode_gb": 3, "preferred_episode_gb": 2, "max_season_pack_gb": 30,
            "max_season_pack_episode_gb": 2}
ANIME_OWN = {"anime_max_episode_gb": 1, "anime_preferred_episode_gb": 0.5,
             "anime_max_season_pack_gb": 60, "anime_max_season_pack_episode_gb": 1}


def _set(db, pid, **raw):
    row = db.get_named_quality_profile(pid)
    return qp.save_named(db, pid, row["name"], {**json.loads(row["items"]), **raw})["profile"]


def _sizes(prof):
    return {k: prof[k] for k in TV_SIZES}


AS_ANIME = {tv: ANIME_OWN[key] for tv, key in qp.ANIME_SIZES.items()}


# ---- the profile -------------------------------------------------------------

def test_a_profile_from_before_keeps_one_set_of_sizes():
    prof = qp.normalize(dict(TV_SIZES))
    assert prof["anime_sizes"] is False and _sizes(prof) == TV_SIZES
    assert [prof[k] for k in qp.ANIME_SIZES.values()] == [None] * 4


def test_the_switch_changes_only_itself_and_keeps_the_numbers():
    on = qp.normalize({**TV_SIZES, "anime_sizes": True})
    assert on["anime_sizes"] is True and [on[k] for k in qp.ANIME_SIZES.values()] == [None] * 4
    # changed, off, on again: still anime's
    changed = qp.normalize({**on, "anime_max_episode_gb": 1, "anime_preferred_episode_gb": 0.4})
    off = qp.normalize({**changed, "anime_sizes": False})
    again = qp.normalize({**off, "anime_sizes": True, "max_episode_gb": 9})
    assert (off["anime_max_episode_gb"], again["anime_max_episode_gb"]) == (1, 1)
    assert again["anime_preferred_episode_gb"] == 0.4


def test_they_are_held_to_the_tv_ranges_and_zero_is_no_limit():
    prof = qp.normalize({"anime_sizes": True, "max_episode_gb": 5, "anime_max_episode_gb": 0,
                         "anime_preferred_episode_gb": 4, "anime_max_season_pack_gb": 999,
                         "anime_max_season_pack_episode_gb": "junk"})
    assert prof["anime_max_episode_gb"] == 0 and prof["anime_preferred_episode_gb"] == 4
    assert prof["anime_max_season_pack_gb"] == qp.MAX_SIZE_CAP_GB
    assert prof["anime_max_season_pack_episode_gb"] == 0
    # the target never goes past anime's own max, whatever tv's is
    prof = qp.normalize({"anime_sizes": True, "max_episode_gb": 5, "anime_max_episode_gb": 1,
                         "anime_preferred_episode_gb": 4})
    assert prof["anime_preferred_episode_gb"] == 1


# ---- who gets them -------------------------------------------------------------

def _for(db, pid, show):
    return _sizes(qp.load_for_item(db, {"show_tmdb_id": show, "quality_profile_id": pid}))


def test_an_anime_show_gets_them_and_a_tv_show_never_does(world):
    _client, db, _as_member, ids = world
    _set(db, ids["tv"], **TV_SIZES, **ANIME_OWN)
    assert _for(db, ids["tv"], FRIEREN) == TV_SIZES                # off: as before
    _set(db, ids["tv"], anime_sizes=True)
    assert _for(db, ids["tv"], FRIEREN) == AS_ANIME
    assert _for(db, ids["tv"], ANIME_NEW) == AS_ANIME              # by its stored type
    assert _for(db, ids["tv"], SEVERANCE) == TV_SIZES
    assert _for(db, ids["tv"], TV_NEW) == TV_SIZES
    # a movie on the same profile, whatever show carries its number
    movie = qp.load_for_item(db, {"tmdb_id": FRIEREN, "quality_profile_id": ids["tv"]})
    assert _sizes(movie) == TV_SIZES


def test_one_never_set_is_the_tv_number(world):
    _client, db, _as_member, ids = world
    _set(db, ids["tv"], **TV_SIZES, anime_sizes=True)
    assert _for(db, ids["tv"], FRIEREN) == TV_SIZES
    # tv's 2 GB target stays under anime's own 1 GB max; 0 is set, no limit
    _set(db, ids["tv"], anime_max_episode_gb=1, anime_max_season_pack_gb=0)
    assert _for(db, ids["tv"], FRIEREN) == {**TV_SIZES, "max_episode_gb": 1, "preferred_episode_gb": 1,
                                            "max_season_pack_gb": 0}


def test_the_default_profile_has_them_too(world):
    _client, db, _as_member, _ids = world
    qp.save(db, {**TV_SIZES, **ANIME_OWN, "anime_sizes": True})
    prof = qp.with_anime_sizes(db, qp.load(db), lambda: db.routing_series_type(tmdb_id=FRIEREN))
    assert _sizes(prof) == AS_ANIME


@pytest.mark.parametrize("used_for", ["anime", "movie"])
def test_a_switch_the_page_doesnt_show_counts_for_nothing(world, used_for):
    _client, db, _as_member, ids = world
    _set(db, ids["tv"], **TV_SIZES, **ANIME_OWN, anime_sizes=True)
    assert db.set_named_quality_profile_media_type(ids["tv"], used_for)
    assert _for(db, ids["tv"], FRIEREN) == TV_SIZES
    # kept for the day it serves both again
    assert db.set_named_quality_profile_media_type(ids["tv"], None)
    assert _for(db, ids["tv"], FRIEREN) == AS_ANIME


def test_no_anime_library_no_anime_sizes(no_anime):
    _client, db, _as_member, ids = no_anime
    db.set_show_type_hint(ANIME_NEW, "anime", source="user")
    _set(db, ids["tv"], **TV_SIZES, **ANIME_OWN, anime_sizes=True)
    assert _for(db, ids["tv"], ANIME_NEW) == TV_SIZES


# ---- every path that judges a release ------------------------------------------

def _hit(title, gb):
    return {"title": title, "filename": title, "size_bytes": int(gb * GB), "seeders": 9, "protocol": "torrent",
            "download_url": "magnet:?x", "indexer_id": 1}


EPISODE = [_hit("Frieren.S01E01.1080p.WEB-DL.H.264-BIG", 2), _hit("Frieren.S01E01.1080p.WEB-DL.H.264-FIT", 0.6)]


def _verdicts(cands):
    return {c["title"].rsplit("-", 1)[1]: c["rejected"] for c in cands}


@pytest.fixture
def apart(world, monkeypatch):
    """the tv profile with sizes of anime's own, on frieren; prowlarr answers EPISODE"""
    client, db, _as_member, ids = world
    _set(db, ids["tv"], **TV_SIZES, **ANIME_OWN, anime_sizes=True)
    import core.video.prowlarr_search as ps
    pool = {"hits": EPISODE}
    monkeypatch.setattr(ps, "prowlarr_search",
                        lambda *a, **k: {"configured": True, "hits": [dict(h) for h in pool["hits"]]})
    yield client, db, ids, pool


def _wish(ids, **more):
    return {"show_tmdb_id": FRIEREN, "show_title": "Frieren", "season_number": 1, "episode_number": 1,
            "quality_profile_id": ids["tv"], **more}


def test_the_wishlist_judges_anime_by_them(apart, monkeypatch):
    from core.automation.handlers import video_process_wishlist as vpw
    _client, db, ids, _pool = apart
    cands, _note = vpw._search_one_source("usenet", _wish(ids), "episode")
    assert _verdicts(cands) == {"BIG": "Over your 1 GB size cap", "FIT": None}
    _set(db, ids["tv"], anime_sizes=False)
    cands, _note = vpw._search_one_source("usenet", _wish(ids), "episode")
    assert _verdicts(cands) == {"BIG": None, "FIT": None}


def test_rss_judges_anime_by_them(apart):
    from core.video import rss_sync
    _client, _db, ids, _pool = apart
    assert _verdicts(rss_sync._rank([dict(h) for h in EPISODE], _wish(ids), "episode")) == {
        "BIG": "Over your 1 GB size cap", "FIT": None}


def test_a_long_anime_pack_is_held_to_anime_pack_limits(apart):
    """26 episodes in 40 GB: over tv's pack limit, inside anime's, and held to
    anime's average per episode"""
    from api.video.downloads import _evaluate_hits
    _client, db, ids, pool = apart
    pool["hits"] = [_hit("Frieren.S01.1080p.WEB-DL.H.264-PACK", 40)]
    item = _wish(ids)

    def why():
        return _verdicts(_evaluate_hits(pool["hits"], qp.load_for_item(db, item), "season", 1, None,
                                        blocked=frozenset(), blocked_users=frozenset(), want_title="Frieren",
                                        pack_episode_count=26))["PACK"]
    assert "average episode size cap" in why()
    _set(db, ids["tv"], anime_max_season_pack_episode_gb=2)
    assert why() is None
    _set(db, ids["tv"], anime_sizes=False)
    assert why() == "Over your 30 GB season pack size cap"


@pytest.mark.parametrize("ident", ["tmdb", "library", "tmdb_id only"])
def test_the_get_and_manual_search_dialogs_do(apart, ident):
    client, db, ids, _pool = apart
    conn = db._get_connection()
    try:
        row_id = conn.execute("SELECT id FROM shows WHERE tmdb_id=?", (FRIEREN,)).fetchone()[0]
    finally:
        conn.close()
    named = {"tmdb": "media_id=%d&media_source=tmdb" % FRIEREN,
             "library": "media_id=%d&media_source=library" % row_id,
             "tmdb_id only": "tmdb_id=%d" % FRIEREN}[ident]
    got = client.get("/api/video/downloads/quality/for?kind=show&quality_profile_id=%d&%s" % (ids["tv"], named))
    assert _sizes(got.get_json()["profile"]) == AS_ANIME
    tv = client.get("/api/video/downloads/quality/for?kind=show&quality_profile_id=%d&tmdb_id=%d"
                    % (ids["tv"], SEVERANCE))
    assert _sizes(tv.get_json()["profile"]) == TV_SIZES


@pytest.mark.parametrize("source", ["tmdb", "library"])
def test_the_retry_does(apart, source):
    from core.video import download_monitor as dm
    _client, db, ids, _pool = apart
    conn = db._get_connection()
    try:
        row_id = conn.execute("SELECT id FROM shows WHERE tmdb_id=?", (FRIEREN,)).fetchone()[0]
    finally:
        conn.close()
    dl = {"kind": "show", "quality_profile_id": ids["tv"], "media_source": source,
          "media_id": str(FRIEREN if source == "tmdb" else row_id), "search_ctx": "{}"}
    assert _sizes(dm._retry_profile(db, dl)) == AS_ANIME
    assert _sizes(dm._retry_profile(db, {**dl, "media_source": "tmdb", "media_id": str(SEVERANCE)})) == TV_SIZES
    assert _sizes(dm._retry_profile(db, {**dl, "kind": "movie"})) == TV_SIZES


def test_the_page_still_reads_the_profile_as_saved(apart):
    """the settings page and its save see both sets, never the swapped one"""
    client, db, ids, _pool = apart
    row = next(p for p in client.get("/api/video/downloads/quality/profiles").get_json()["profiles"]
               if p["id"] == ids["tv"])
    assert _sizes(row["profile"]) == TV_SIZES
    assert {k: row["profile"][k] for k in ANIME_OWN} == ANIME_OWN

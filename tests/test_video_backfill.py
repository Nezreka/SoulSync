"""Seam tests for the video BACKFILL workers (artwork / subtitles / no-key
YouTube extras). The network fetch is stubbed so the loop/queue/record/status
logic is tested without hitting fanart.tv / OpenSubtitles / RYD / SponsorBlock.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from database.video_database import VideoDatabase
from core.video.enrichment.backfill import (
    RydWorker, SponsorBlockWorker, FanartWorker, OpenSubtitlesWorker, TraktWorker, TVmazeWorker,
    AniListWorker, DeArrowWorker, WikidataWorker, TmdbStreamingWorker, TmdbStingerWorker,
    OmdbAwardsWorker, VideoBackfillWorker, _RateLimited, _Unauthorized, build_backfill_workers,
)


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


# ── DB seams ──────────────────────────────────────────────────────────────────
def test_youtube_enrich_queue_apply_breakdown(db):
    db.cache_channel_videos("UC1", [{"youtube_id": "a", "title": "A"},
                                    {"youtube_id": "b", "title": "B"}])
    assert db.youtube_enrich_breakdown("ryd_status")["video"]["pending"] == 2
    nxt = db.youtube_enrich_next("ryd_status")
    assert nxt["youtube_id"] in ("a", "b") and nxt["kind"] == "video"

    db.apply_youtube_votes("a", 100, 5, "ok")
    db.apply_youtube_votes("b", None, None, "not_found")
    bd = db.youtube_enrich_breakdown("ryd_status")["video"]
    assert bd == {"matched": 1, "not_found": 1, "errors": 0, "pending": 0}
    # likes/dislikes merge onto the cached catalog on read
    vids = {v["youtube_id"]: v for v in db.get_channel_videos("UC1")}
    assert vids["a"]["like_count"] == 100 and vids["a"]["dislike_count"] == 5


def test_a_video_asked_for_one_thing_is_still_offered_for_the_others(db):
    db.cache_channel_videos("UC1", [{"youtube_id": "a", "title": "A"}])
    db.apply_youtube_votes("a", 1, 0, "ok")
    db.apply_youtube_votes("gone", 1, 0, "ok")      # in no channel's list anymore
    assert db.youtube_enrich_next("ryd_status") is None
    assert db.youtube_enrich_next("sb_status") == {
        "kind": "video", "id": "a", "title": "A", "name": "A", "youtube_id": "a"}
    db.apply_youtube_segments("a", [], "not_found")
    assert db.youtube_enrich_next("sb_status") is None


def test_what_the_workers_ask_all_day_reads_no_whole_table(db):
    """"how many have an answer" and "the next one without" walk one narrow
    index. each read every row of movies, twelve workers over"""
    from database.video_database import _BACKFILL, _ENRICH
    asked = []
    connect = db._get_connection

    def tracing():
        conn = connect()
        conn.set_trace_callback(asked.append)
        return conn
    db._get_connection = tracing
    plain = [s for s in _BACKFILL if s != "anilist"]     # that one looks at titles and genres
    for service in (*_ENRICH, "omdb", "ryd", "sponsorblock", *plain):
        db.enrichment_breakdown(service)
    for service in plain:
        db.backfill_next(service)
    for service in _ENRICH:
        db.enrichment_next(service)
    db.ratings_next(), db.detail_backfill_next("show"), db.detail_backfill_next("movie")
    db._get_connection = connect
    conn = connect()
    wide = {}
    for sql in {s for s in asked if s.startswith("SELECT")}:
        if "<" in sql and "last_attempted" in sql:
            continue        # the retry of an old miss, asked when nothing is new
        for step in conn.execute("EXPLAIN QUERY PLAN " + sql):
            # idx_episodes_with_still has only the rows that count: they are counted, not read
            if step[3].startswith("SCAN ") and "COVERING INDEX" not in step[3] and (
                    "idx_episodes_with_still" not in step[3]):
                wide[sql] = step[3]
    conn.close()
    assert len(asked) > 40 and not wide


def test_counts_and_next_agree_on_every_kind_of_answer(db):
    ids = [db.upsert_movie("plex", {"server_id": f"m{i}", "title": f"M{i}", "imdb_id": f"tt{i}"}) for i in range(6)]
    db.upsert_movie("plex", {"server_id": "bare", "title": "No ids"})
    for movie, status in zip(ids, ("ok", "ok", "not_found", "error"), strict=False):
        db.backfill_mark("wikidata", "movie", movie, status)
    assert db.backfill_breakdown("wikidata")["movie"] == {
        "matched": 2, "not_found": 1, "errors": 1, "pending": 2}
    assert db.backfill_next("wikidata")["id"] == ids[4]


def test_youtube_enrich_shared_video_counted_once(db):
    # Same video cached under two channels/playlists → one enrichment unit.
    db.cache_channel_videos("UC1", [{"youtube_id": "x", "title": "X"}])
    db.cache_channel_videos("PLfoo", [{"youtube_id": "x", "title": "X"}])
    assert db.youtube_enrich_breakdown("sb_status")["video"]["pending"] == 1


def test_youtube_segments_stored_and_read(db):
    db.cache_channel_videos("UC1", [{"youtube_id": "v", "title": "V"}])
    segs = [{"category": "sponsor", "start_sec": 10.0, "end_sec": 20.0, "votes": 3, "uuid": "u1"}]
    db.apply_youtube_segments("v", segs, "ok")
    got = db.youtube_video_segments("v")
    assert got == [{"category": "sponsor", "start_sec": 10.0, "end_sec": 20.0, "votes": 3}]


def test_backfill_next_mark_breakdown(db):
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "Fight Club", "year": 1999})
    with db.connect() as c:
        c.execute("UPDATE movies SET tmdb_id=550, imdb_id='tt0137523' WHERE id=?", (mid,))
        c.commit()
    nxt = db.backfill_next("fanart")
    assert nxt["kind"] == "movie" and nxt["tmdb_id"] == 550

    db.backfill_mark("fanart", "movie", mid, "ok",
                     columns={"logo_url": "http://x/l.png", "bogus_col": "nope"})
    with db.connect() as c:
        r = c.execute("SELECT logo_url, fanart_status FROM movies WHERE id=?", (mid,)).fetchone()
    assert r["logo_url"] == "http://x/l.png" and r["fanart_status"] == "ok"   # whitelist drops bogus_col
    assert db.backfill_breakdown("fanart")["movie"]["matched"] == 1


def test_backfill_mark_never_clobbers(db):
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "M"})
    with db.connect() as c:
        c.execute("UPDATE movies SET tmdb_id=1, logo_url='SERVER_LOGO' WHERE id=?", (mid,))
        c.commit()
    db.backfill_mark("fanart", "movie", mid, "ok", columns={"logo_url": "FANART_LOGO"})
    with db.connect() as c:
        r = c.execute("SELECT logo_url FROM movies WHERE id=?", (mid,)).fetchone()
    assert r["logo_url"] == "SERVER_LOGO"   # gap-fill only


def test_backfill_show_requires_tvdb_id(db):
    with db.connect() as c:
        c.execute("INSERT INTO shows (title, year) VALUES ('S', 2008)")
        sid = c.execute("SELECT id FROM shows WHERE title='S'").fetchone()["id"]
        c.commit()
    # No tvdb_id → fanart has nothing to key on, so it's not queued.
    assert db.backfill_next("fanart") is None
    with db.connect() as c:
        c.execute("UPDATE shows SET tvdb_id=81189 WHERE id=?", (sid,))
        c.commit()
    assert db.backfill_next("fanart")["kind"] == "show"


# ── worker loop seams (stubbed fetch) ─────────────────────────────────────────
def _seed_video(db):
    db.cache_channel_videos("UC1", [{"youtube_id": "v", "title": "V"}])


def test_ryd_worker_records_each_outcome(db):
    _seed_video(db)
    w = RydWorker(db)
    w.fetch = lambda item: {"likes": 9, "dislikes": 2}
    assert w.process_one() is True
    assert db.youtube_enrich_breakdown("ryd_status")["video"]["matched"] == 1
    assert w.stats["matched"] == 1


def test_ryd_worker_empty_marks_not_found(db):
    _seed_video(db)
    w = RydWorker(db)
    w.fetch = lambda item: None
    w.process_one()
    assert db.youtube_enrich_breakdown("ryd_status")["video"]["not_found"] == 1


def test_worker_call_error_records_error_not_notfound(db):
    _seed_video(db)
    w = SponsorBlockWorker(db)

    def boom(item):
        raise RuntimeError("network")
    w.fetch = boom
    w.process_one()
    bd = db.youtube_enrich_breakdown("sb_status")["video"]
    assert bd["errors"] == 1 and bd["not_found"] == 0
    assert w.stats["errors"] == 1


def test_rate_limit_sets_cooldown_and_pauses_pending(db):
    _seed_video(db)
    w = SponsorBlockWorker(db)

    def limited(item):
        raise _RateLimited(30)
    w.fetch = limited
    assert w.process_one() is False           # not consumed; will retry
    assert w._cooldown_until > 0
    assert w.get_stats()["cooldown"] is True


def test_unauthorized_pauses_worker(db):
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "M"})
    with db.connect() as c:
        c.execute("UPDATE movies SET tmdb_id=1 WHERE id=?", (mid,))
        c.commit()
    db.set_setting("fanart_api_key", "KEY")
    w = FanartWorker(db)

    def denied(item):
        raise _Unauthorized()
    w.fetch = denied
    w.process_one()
    assert w.paused is True and "key" in (w.note or "").lower()


def test_key_gated_workers_disabled_without_key(db):
    assert FanartWorker(db).enabled is False
    assert OpenSubtitlesWorker(db).enabled is False
    db.set_setting("fanart_api_key", "KEY")
    assert FanartWorker(db).enabled is True


def test_nokey_workers_enabled_by_default_and_toggle(db):
    assert RydWorker(db).enabled is True
    db.set_setting("ryd_enabled", "0")
    assert RydWorker(db).enabled is False


def test_get_stats_shape_matches_matcher_worker(db):
    _seed_video(db)
    stats = RydWorker(db).get_stats()
    assert set(stats) == {"enabled", "needs_key", "running", "paused", "idle", "current_item",
                          "note", "cooldown", "stats", "progress", "breakdown"}
    assert set(stats["stats"]) == {"matched", "not_found", "errors", "pending"}


def test_build_backfill_workers_set(db):
    assert set(build_backfill_workers(db)) == {
        "ryd", "sponsorblock", "fanart", "opensubtitles",
        "trakt", "tvmaze", "anilist", "dearrow", "wikidata", "streaming", "mediastinger", "awards"}


# ── Awards (OMDb Awards string → oscar/winner flag) ──────────────────────────
def test_awards_fetch_classifies_oscar_and_winner(db, monkeypatch):
    import core.video.enrichment.backfill as bf
    db.set_setting("omdb_api_key", "KEY")
    w = OmdbAwardsWorker(db)
    monkeypatch.setattr(bf, "_http_get_json", lambda *a, **k: {"Response": "True", "Awards": "Won 3 Oscars. Another 30 wins & 60 nominations."})
    assert w.fetch({"kind": "movie", "imdb_id": "tt0111161"}) == {"awards": "oscar"}
    monkeypatch.setattr(bf, "_http_get_json", lambda *a, **k: {"Response": "True", "Awards": "12 wins & 20 nominations."})
    assert w.fetch({"kind": "movie", "imdb_id": "tt1"}) == {"awards": "winner"}
    monkeypatch.setattr(bf, "_http_get_json", lambda *a, **k: {"Response": "True", "Awards": "Nominated for 2 Golden Globes."})
    assert w.fetch({"kind": "movie", "imdb_id": "tt2"}) is None   # nominations only
    monkeypatch.setattr(bf, "_http_get_json", lambda *a, **k: {"Response": "True", "Awards": "N/A"})
    assert w.fetch({"kind": "movie", "imdb_id": "tt3"}) is None


def test_awards_key_gated_and_queued_on_imdb(db):
    assert OmdbAwardsWorker(db).enabled is False
    db.set_setting("omdb_api_key", "KEY")
    assert OmdbAwardsWorker(db).enabled is True
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "Shawshank"})
    assert db.backfill_next("awards") is None
    with db.connect() as c:
        c.execute("UPDATE movies SET imdb_id='tt0111161' WHERE id=?", (mid,)); c.commit()
    assert db.backfill_next("awards")["kind"] == "movie"


# ── Streaming (TMDB watch providers → primary service) ────────────────────────
def test_streaming_key_gated_and_queued_on_tmdb(db):
    assert TmdbStreamingWorker(db).enabled is False          # no TMDB key
    db.set_setting("tmdb_api_key", "KEY")
    assert TmdbStreamingWorker(db).enabled is True
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "Dune"})
    assert db.backfill_next("streaming") is None             # no tmdb id → not queued
    with db.connect() as c:
        c.execute("UPDATE movies SET tmdb_id=438631 WHERE id=?", (mid,)); c.commit()
    assert db.backfill_next("streaming")["kind"] == "movie"


def test_streaming_fetch_picks_primary_flatrate_provider(db, monkeypatch):
    import core.video.enrichment.backfill as bf
    db.set_setting("tmdb_api_key", "KEY")
    monkeypatch.setattr(bf, "_http_get_json", lambda url, params=None, headers=None, timeout=12: {
        "results": {"US": {"flatrate": [
            {"provider_name": "Hulu", "display_priority": 5},
            {"provider_name": "Netflix", "display_priority": 1},   # lower priority = primary
        ]}}})
    out = TmdbStreamingWorker(db).fetch({"kind": "movie", "tmdb_id": 438631})
    assert out == {"streaming": "Netflix", "streaming_count": 2}


def test_streaming_fetch_counts_distinct_services(db, monkeypatch):
    # TMDB can list one service twice, and a plan tier is its own provider id
    import core.video.enrichment.backfill as bf
    db.set_setting("tmdb_api_key", "KEY")
    monkeypatch.setattr(bf, "_http_get_json", lambda *a, **k: {
        "results": {"US": {"flatrate": [
            {"provider_id": 8, "provider_name": "Netflix", "display_priority": 1},
            {"provider_id": 8, "provider_name": "Netflix", "display_priority": 1},
            {"provider_id": 1796, "provider_name": "Netflix Standard with Ads", "display_priority": 2},
            {"provider_id": 15, "provider_name": "Hulu", "display_priority": 3},
        ]}}})
    out = TmdbStreamingWorker(db).fetch({"kind": "show", "tmdb_id": 1399})
    assert out == {"streaming": "Netflix", "streaming_count": 3}


def test_streaming_worker_records_count(db):
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "M"})
    db.set_setting("tmdb_api_key", "KEY")
    with db.connect() as c:
        c.execute("UPDATE movies SET tmdb_id=1 WHERE id=?", (mid,)); c.commit()
    w = TmdbStreamingWorker(db)
    w.fetch = lambda item: {"streaming": "Max", "streaming_count": 4}
    assert w.process_one() is True
    with db.connect() as c:
        r = c.execute("SELECT streaming, streaming_count FROM movies WHERE id=?", (mid,)).fetchone()
    assert r["streaming"] == "Max" and r["streaming_count"] == 4


def _reopen(path, monkeypatch):
    """a fresh VideoDatabase that runs startup again for this one path"""
    import database.video_database as vdb
    monkeypatch.setattr(vdb, "_initialized_paths", set())
    return VideoDatabase(database_path=path)


def test_streaming_count_requeues_found_titles_once(tmp_path, monkeypatch):
    # a title found on a service before the count existed goes back through the
    # queue once for its count, keeping its name; a title on no service
    # (not_found, i.e. 0) is left alone
    path = str(tmp_path / "video_library.db")
    db = VideoDatabase(database_path=path)
    found = db.upsert_movie("plex", {"server_id": "m1", "title": "Found"})
    nowhere = db.upsert_movie("plex", {"server_id": "m2", "title": "Nowhere"})
    with db.connect() as c:
        c.execute("UPDATE movies SET tmdb_id=1, streaming='Hulu', streaming_status='ok' WHERE id=?", (found,))
        c.execute("UPDATE movies SET tmdb_id=2, streaming_status='not_found' WHERE id=?", (nowhere,))
        c.execute("DELETE FROM video_settings WHERE key = ?", (VideoDatabase._STREAMING_COUNT_MARKER,))
        c.commit()
    db = _reopen(path, monkeypatch)
    with db.connect() as c:
        rows = {r["id"]: r for r in c.execute("SELECT id, streaming, streaming_status FROM movies")}
    assert rows[found]["streaming_status"] is None and rows[found]["streaming"] == "Hulu"
    assert rows[nowhere]["streaming_status"] == "not_found"
    assert db.backfill_next("streaming")["id"] == found
    # once only: after the count lands, another start re-queues nothing
    db.backfill_mark("streaming", "movie", found, "ok", columns={"streaming_count": 1})
    db = _reopen(path, monkeypatch)
    assert db.backfill_next("streaming") is None
    with db.connect() as c:
        r = c.execute("SELECT streaming, streaming_count FROM movies WHERE id=?", (found,)).fetchone()
    assert r["streaming"] == "Hulu" and r["streaming_count"] == 1


def test_rematch_clears_streaming_count(db):
    # the count was the old title's, like the provider name beside it
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "M"})
    with db.connect() as c:
        c.execute("UPDATE movies SET tmdb_id=1, streaming='Hulu', streaming_count=3, "
                  "streaming_status='ok' WHERE id=?", (mid,)); c.commit()
    assert db.rematch_item("movie", mid, "tmdb", 2) is True
    with db.connect() as c:
        r = c.execute("SELECT streaming, streaming_count, streaming_status FROM movies WHERE id=?",
                      (mid,)).fetchone()
    assert r["streaming"] is None and r["streaming_count"] is None and r["streaming_status"] is None


def test_streaming_fetch_empty_when_no_providers(db, monkeypatch):
    import core.video.enrichment.backfill as bf
    db.set_setting("tmdb_api_key", "KEY")
    monkeypatch.setattr(bf, "_http_get_json", lambda *a, **k: {"results": {"US": {}}})
    assert TmdbStreamingWorker(db).fetch({"kind": "movie", "tmdb_id": 1}) is None


def test_streaming_worker_records_provider(db):
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "M"})
    db.set_setting("tmdb_api_key", "KEY")
    with db.connect() as c:
        c.execute("UPDATE movies SET tmdb_id=1 WHERE id=?", (mid,)); c.commit()
    w = TmdbStreamingWorker(db)
    w.fetch = lambda item: {"streaming": "Disney Plus"}
    assert w.process_one() is True
    with db.connect() as c:
        r = c.execute("SELECT streaming, streaming_status FROM movies WHERE id=?", (mid,)).fetchone()
    assert r["streaming"] == "Disney Plus" and r["streaming_status"] == "ok"


# ── Mediastinger (TMDB keywords → after/during-credits scene) ─────────────────
def test_mediastinger_fetch_detects_stinger_keyword(db, monkeypatch):
    import core.video.enrichment.backfill as bf
    db.set_setting("tmdb_api_key", "KEY")
    monkeypatch.setattr(bf, "_http_get_json", lambda *a, **k: {
        "keywords": [{"id": 1, "name": "aliens"}, {"id": 2, "name": "aftercreditsstinger"}]})
    assert TmdbStingerWorker(db).fetch({"kind": "movie", "tmdb_id": 24428}) == {"mediastinger": 1}


def test_mediastinger_fetch_none_without_stinger(db, monkeypatch):
    import core.video.enrichment.backfill as bf
    db.set_setting("tmdb_api_key", "KEY")
    # TV uses 'results'; no stinger keyword present → None (recorded not_found)
    monkeypatch.setattr(bf, "_http_get_json", lambda *a, **k: {"results": [{"id": 1, "name": "space"}]})
    assert TmdbStingerWorker(db).fetch({"kind": "show", "tmdb_id": 1}) is None


def test_mediastinger_worker_records_presence(db):
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "M"})
    db.set_setting("tmdb_api_key", "KEY")
    with db.connect() as c:
        c.execute("UPDATE movies SET tmdb_id=1 WHERE id=?", (mid,)); c.commit()
    w = TmdbStingerWorker(db)
    w.fetch = lambda item: {"mediastinger": 1}
    assert w.process_one() is True
    with db.connect() as c:
        r = c.execute("SELECT mediastinger, mediastinger_status FROM movies WHERE id=?", (mid,)).fetchone()
    assert r["mediastinger"] == 1 and r["mediastinger_status"] == "ok"


# ── Wikidata (no-key, official-website lookup by imdb id) ─────────────────────
def test_wikidata_queue_keyed_on_imdb(db):
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "Fight Club", "year": 1999})
    assert db.backfill_next("wikidata") is None              # no imdb id → not queued
    with db.connect() as c:
        c.execute("UPDATE movies SET imdb_id='tt0137523' WHERE id=?", (mid,))
        c.commit()
    assert db.backfill_next("wikidata")["kind"] == "movie"


def test_wikidata_worker_records_url(db):
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "M"})
    with db.connect() as c:
        c.execute("UPDATE movies SET imdb_id='tt1' WHERE id=?", (mid,))
        c.commit()
    w = WikidataWorker(db)
    assert w.enabled is True
    w.fetch = lambda item: {"wikidata_url": "https://example.com"}
    assert w.process_one() is True
    with db.connect() as c:
        r = c.execute("SELECT wikidata_url, wikidata_status FROM movies WHERE id=?", (mid,)).fetchone()
    assert r["wikidata_url"] == "https://example.com" and r["wikidata_status"] == "ok"


def test_wikidata_fetch_two_step_lookup(db, monkeypatch):
    import core.video.enrichment.backfill as bf

    def fake(url, params=None, headers=None, timeout=12):
        if (params or {}).get("action") == "query":
            return {"query": {"search": [{"title": "Q190050"}]}}
        return {"entities": {"Q190050": {"claims": {"P856": [
            {"mainsnak": {"datavalue": {"value": "https://officialsite.example"}}}]}}}}

    monkeypatch.setattr(bf, "_http_get_json", fake)
    out = WikidataWorker(db).fetch({"kind": "movie", "imdb_id": "tt0137523"})
    assert out == {"wikidata_url": "https://officialsite.example"}


# ── DeArrow (no-key, YouTube crowd titles) ────────────────────────────────────
def test_dearrow_queue_and_apply(db):
    db.cache_channel_videos("UC1", [{"youtube_id": "v", "title": "clickbait TITLE!!!"}])
    nxt = db.youtube_enrich_next("dearrow_status")
    assert nxt and nxt["youtube_id"] == "v" and nxt["kind"] == "video"
    db.apply_youtube_dearrow("v", "A calm, accurate title", "ok")
    assert db.youtube_video_dearrow_title("v") == "A calm, accurate title"
    assert db.youtube_enrich_breakdown("dearrow_status")["video"]["matched"] == 1


def test_dearrow_worker_records_title(db):
    db.cache_channel_videos("UC1", [{"youtube_id": "v", "title": "X"}])
    w = DeArrowWorker(db)
    assert w.enabled is True
    w.fetch = lambda item: {"title": "Better Crowd Title"}
    assert w.process_one() is True
    assert db.youtube_video_dearrow_title("v") == "Better Crowd Title"


def test_dearrow_fetch_parses_branding(db, monkeypatch):
    import core.video.enrichment.backfill as bf
    branding = {"titles": [
        {"title": "Original", "original": True},
        {"title": "Crowd Title", "original": False},
    ]}
    monkeypatch.setattr(bf, "_http_get_json",
                        lambda url, params=None, headers=None, timeout=12: branding)
    out = DeArrowWorker(db).fetch({"youtube_id": "v"})
    assert out == {"title": "Crowd Title"}


# ── Trakt (community rating backfill, keyed on imdb id) ────────────────────────
def test_trakt_queue_keyed_on_imdb(db):
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "Fight Club", "year": 1999})
    assert db.backfill_next("trakt") is None              # no imdb id → not queued
    with db.connect() as c:
        c.execute("UPDATE movies SET imdb_id='tt0137523' WHERE id=?", (mid,))
        c.commit()
    nxt = db.backfill_next("trakt")
    assert nxt["kind"] == "movie" and nxt["imdb_id"] == "tt0137523"


def test_trakt_worker_records_rating(db):
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "M"})
    with db.connect() as c:
        c.execute("UPDATE movies SET imdb_id='tt1' WHERE id=?", (mid,))
        c.commit()
    w = TraktWorker(db)
    w.fetch = lambda item: {"trakt_rating": 8.2, "trakt_votes": 1234}
    assert w.process_one() is True
    with db.connect() as c:
        r = c.execute("SELECT trakt_rating, trakt_votes, trakt_status FROM movies WHERE id=?", (mid,)).fetchone()
    assert r["trakt_rating"] == 8.2 and r["trakt_votes"] == 1234 and r["trakt_status"] == "ok"
    assert db.backfill_breakdown("trakt")["movie"]["matched"] == 1


def test_trakt_fetch_parses_summary(db, monkeypatch):
    db.set_setting("trakt_api_key", "client-id")
    import core.video.enrichment.backfill as bf
    monkeypatch.setattr(bf, "_http_get_json",
                        lambda url, params=None, headers=None, timeout=12: {"rating": 8.234, "votes": 5000})
    w = TraktWorker(db)
    out = w.fetch({"kind": "movie", "imdb_id": "tt0137523"})
    assert out == {"trakt_rating": 8.2, "trakt_votes": 5000}   # rounded to 1dp


def test_trakt_fetch_counts_lists_from_stats(db, monkeypatch):
    # the list count comes from the title's stats, asked by its trakt id
    db.set_setting("trakt_api_key", "client-id")
    import core.video.enrichment.backfill as bf
    seen = []

    def fake(url, params=None, headers=None, timeout=12):
        seen.append(url)
        if url.endswith("/stats"):
            return {"watchers": 900, "collectors": 300, "lists": 4321, "votes": 5000}
        return {"rating": 8.234, "votes": 5000, "ids": {"trakt": 432, "imdb": "tt0137523"}}
    monkeypatch.setattr(bf, "_http_get_json", fake)
    out = TraktWorker(db).fetch({"kind": "movie", "imdb_id": "tt0137523"})
    assert out == {"trakt_rating": 8.2, "trakt_votes": 5000, "trakt_lists": 4321}
    assert seen[1] == TraktWorker.BASE + "/movies/432/stats"


def test_trakt_stats_failure_keeps_the_rating(db, monkeypatch):
    # a stats hiccup after a good summary keeps the rating, with no count
    db.set_setting("trakt_api_key", "client-id")
    import core.video.enrichment.backfill as bf

    def fake(url, params=None, headers=None, timeout=12):
        if url.endswith("/stats"):
            raise ConnectionError("reset")
        return {"rating": 7.0, "votes": 40}
    monkeypatch.setattr(bf, "_http_get_json", fake)
    out = TraktWorker(db).fetch({"kind": "show", "imdb_id": "tt0303461"})
    assert out == {"trakt_rating": 7.0, "trakt_votes": 40}


def test_trakt_stats_rate_limit_backs_off(db, monkeypatch):
    # a 429 on the stats call backs the worker off like any other: the title
    # stays queued, nothing is marked
    db.set_setting("trakt_api_key", "client-id")
    import core.video.enrichment.backfill as bf

    def fake(url, params=None, headers=None, timeout=12):
        if url.endswith("/stats"):
            raise bf._RateLimited(30)
        return {"rating": 7.0, "votes": 40}
    monkeypatch.setattr(bf, "_http_get_json", fake)
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "M"})
    with db.connect() as c:
        c.execute("UPDATE movies SET imdb_id='tt1' WHERE id=?", (mid,)); c.commit()
    w = TraktWorker(db)
    assert w.process_one() is False
    assert w._cooldown_until > 0
    assert db.backfill_next("trakt")["id"] == mid


def test_trakt_worker_records_lists(db):
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "M"})
    db.set_setting("trakt_api_key", "client-id")
    with db.connect() as c:
        c.execute("UPDATE movies SET imdb_id='tt1' WHERE id=?", (mid,)); c.commit()
    w = TraktWorker(db)
    w.fetch = lambda item: {"trakt_rating": 6.5, "trakt_votes": 120, "trakt_lists": 77}
    assert w.process_one() is True
    with db.connect() as c:
        r = c.execute("SELECT trakt_lists FROM movies WHERE id=?", (mid,)).fetchone()
    assert r["trakt_lists"] == 77


def test_trakt_lists_requeues_rated_titles_once(tmp_path, monkeypatch):
    # a title Trakt rated before the list count existed goes back through the
    # queue once for its count, keeping its rating; a not_found title stays put
    path = str(tmp_path / "video_library.db")
    db = VideoDatabase(database_path=path)
    rated = db.upsert_movie("plex", {"server_id": "m1", "title": "Rated"})
    missing = db.upsert_movie("plex", {"server_id": "m2", "title": "Missing"})
    show = db.upsert_show_tree("plex", {"server_id": "s1", "title": "Show", "seasons": []})
    with db.connect() as c:
        c.execute("UPDATE movies SET imdb_id='tt1', trakt_rating=7.5, trakt_votes=10, "
                  "trakt_status='ok' WHERE id=?", (rated,))
        c.execute("UPDATE movies SET imdb_id='tt2', trakt_status='not_found' WHERE id=?", (missing,))
        c.execute("UPDATE shows SET imdb_id='tt3', trakt_rating=8.0, trakt_status='ok' WHERE id=?", (show,))
        c.execute("DELETE FROM video_settings WHERE key = ?", (VideoDatabase._TRAKT_LISTS_MARKER,))
        c.commit()
    db = _reopen(path, monkeypatch)
    with db.connect() as c:
        movies = {r["id"]: r for r in c.execute("SELECT id, trakt_rating, trakt_status FROM movies")}
        srow = c.execute("SELECT trakt_status FROM shows WHERE id=?", (show,)).fetchone()
    assert movies[rated]["trakt_status"] is None and movies[rated]["trakt_rating"] == 7.5
    assert movies[missing]["trakt_status"] == "not_found"
    assert srow["trakt_status"] is None
    # once only: after the count lands, another start re-queues nothing
    db.backfill_mark("trakt", "movie", rated, "ok", columns={"trakt_lists": 12})
    db.backfill_mark("trakt", "show", show, "ok", columns={"trakt_lists": 3})
    db = _reopen(path, monkeypatch)
    assert db.backfill_next("trakt") is None
    with db.connect() as c:
        r = c.execute("SELECT trakt_rating, trakt_lists FROM movies WHERE id=?", (rated,)).fetchone()
    assert r["trakt_rating"] == 7.5 and r["trakt_lists"] == 12


def test_rematch_clears_trakt_lists(db):
    # the count was the old title's, like the rating beside it
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "M"})
    with db.connect() as c:
        c.execute("UPDATE movies SET tmdb_id=1, trakt_rating=7.0, trakt_lists=55, "
                  "trakt_status='ok' WHERE id=?", (mid,)); c.commit()
    assert db.rematch_item("movie", mid, "tmdb", 2) is True
    with db.connect() as c:
        r = c.execute("SELECT trakt_lists, trakt_status FROM movies WHERE id=?", (mid,)).fetchone()
    assert r["trakt_lists"] is None and r["trakt_status"] is None


def test_trakt_fetch_needs_imdb_and_key(db, monkeypatch):
    import core.video.enrichment.backfill as bf
    monkeypatch.setattr(bf, "_http_get_json", lambda *a, **k: {"rating": 9})
    w = TraktWorker(db)
    assert w.fetch({"kind": "movie", "imdb_id": "tt1"}) is None   # no key configured
    db.set_setting("trakt_api_key", "k")
    assert w.fetch({"kind": "movie", "imdb_id": "550"}) is None   # not a tt-id


# ── TVmaze (no-key, TV-only community rating) ─────────────────────────────────
def test_tvmaze_is_show_only_and_enabled_by_default(db):
    w = TVmazeWorker(db)
    assert w.enabled is True                              # keyless → on by default
    db.set_setting("tvmaze_enabled", "0")
    w.forget_enabled()                                    # the settings save does this
    assert w.enabled is False
    # No movie entry in the backfill map → movies are never queued for tvmaze.
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "M"})
    with db.connect() as c:
        c.execute("UPDATE movies SET imdb_id='tt1' WHERE id=?", (mid,))
        c.commit()
    assert db.backfill_next("tvmaze") is None


def test_tvmaze_worker_records_rating(db):
    with db.connect() as c:
        c.execute("INSERT INTO shows (title, year) VALUES ('S', 2008)")
        sid = c.execute("SELECT id FROM shows WHERE title='S'").fetchone()["id"]
        c.execute("UPDATE shows SET imdb_id='tt0903747' WHERE id=?", (sid,))
        c.commit()
    nxt = db.backfill_next("tvmaze")
    assert nxt["kind"] == "show"
    w = TVmazeWorker(db)
    w.fetch = lambda item: {"tvmaze_rating": 9.3}
    assert w.process_one() is True
    with db.connect() as c:
        r = c.execute("SELECT tvmaze_rating, tvmaze_status FROM shows WHERE id=?", (sid,)).fetchone()
    assert r["tvmaze_rating"] == 9.3 and r["tvmaze_status"] == "ok"
    assert db.backfill_breakdown("tvmaze")["show"]["matched"] == 1


def test_tvmaze_fetch_parses_lookup(db, monkeypatch):
    import core.video.enrichment.backfill as bf
    monkeypatch.setattr(bf, "_http_get_json",
                        lambda url, params=None, headers=None, timeout=12: {"rating": {"average": 9.34}})
    out = TVmazeWorker(db).fetch({"kind": "show", "imdb_id": "tt0903747"})
    assert out == {"tvmaze_rating": 9.3}


# ── AniList (no-key GraphQL): by id through the anime id map, title fallback ───
def test_anilist_on_by_default_and_can_be_switched_off(db):
    # by id it only ever touches anime (v61), so it runs unless switched off
    w = AniListWorker(db)
    assert w.enabled is True
    db.set_setting("anilist_enabled", "0")
    w.forget_enabled()                                    # the settings save does this
    assert w.enabled is False


def test_anilist_fetch_matches_title_and_scores(db, monkeypatch):
    # an animated show the id map doesn't know: the strict title search
    import core.video.enrichment.backfill as bf
    payload = {"data": {"Media": {"id": 1, "averageScore": 85,
                                   "title": {"romaji": "Cowboy Bebop", "english": "Cowboy Bebop"}}}}
    monkeypatch.setattr(bf, "_http_post_json", lambda url, body, headers=None, timeout=12: payload)
    out = AniListWorker(db).fetch({"kind": "show", "title": "Cowboy Bebop"})
    assert out["by"] == "title" and out["rows"][0]["score"] == 85


def test_anilist_rejects_title_mismatch(db, monkeypatch):
    # AniList returns SOME anime for a non-anime title → the guard must reject it.
    import core.video.enrichment.backfill as bf
    payload = {"data": {"Media": {"id": 20, "averageScore": 90,
                                   "title": {"romaji": "Naruto", "english": "Naruto"}}}}
    monkeypatch.setattr(bf, "_http_post_json", lambda url, body, headers=None, timeout=12: payload)
    assert AniListWorker(db).fetch({"kind": "show", "title": "The Office"}) is None


def _animated_show(db, title, year):
    with db.connect() as c:
        c.execute("INSERT INTO shows (title, year) VALUES (?, ?)", (title, year))
        sid = c.execute("SELECT id FROM shows WHERE title=?", (title,)).fetchone()["id"]
        c.execute("INSERT OR IGNORE INTO genres (name) VALUES ('Animation')")
        gid = c.execute("SELECT id FROM genres WHERE name='Animation'").fetchone()["id"]
        c.execute("INSERT INTO show_genres (show_id, genre_id) VALUES (?, ?)", (sid, gid))
        c.commit()
    return sid


def test_anilist_only_visits_animation(db):
    # a title search scored Arrow, Angel and The Bear off same-named anime;
    # only an animated show is worth asking about
    with db.connect() as c:
        c.execute("INSERT INTO shows (title, year) VALUES ('The Bear', 2022)")
        c.commit()
    assert db.backfill_next("anilist") is None
    sid = _animated_show(db, "Cowboy Bebop", 1998)
    item = db.backfill_next("anilist")
    assert item["id"] == sid and item["year"] == 1998


def test_anilist_rejects_a_longer_title_and_a_far_year(db, monkeypatch):
    import core.video.enrichment.backfill as bf

    def media(title, year):
        return {"data": {"Media": {"id": 7, "averageScore": 40, "startDate": {"year": year},
                                   "title": {"romaji": title, "english": title}}}}
    monkeypatch.setattr(bf, "_http_post_json", lambda *a, **k: media("The Bear's Claw", 2022))
    assert AniListWorker(db).fetch({"kind": "show", "title": "The Bear", "year": 2022}) is None
    monkeypatch.setattr(bf, "_http_post_json", lambda *a, **k: media("Arrow", 1990))
    assert AniListWorker(db).fetch({"kind": "show", "title": "Arrow", "year": 2012}) is None
    monkeypatch.setattr(bf, "_http_post_json", lambda *a, **k: media("Cowboy Bebop", 1998))
    hit = AniListWorker(db).fetch({"kind": "show", "title": "Cowboy Bebop", "year": 1998})
    assert hit["rows"][0]["score"] == 40


def test_anilist_worker_records_score(db):
    sid = _animated_show(db, "Bebop", 1998)
    w = AniListWorker(db)
    w._map_checked = 1.0                       # no id map fetch in a test
    w.fetch = lambda item: {"rows": [{"anilist_id": 1, "score": 87, "title_romaji": "Bebop",
                                      "tvdb_season": None}], "by": "title"}
    assert w.process_one() is True
    with db.connect() as c:
        r = c.execute("SELECT anilist_score, anilist_status FROM shows WHERE id=?", (sid,)).fetchone()
    assert r["anilist_score"] == 87 and r["anilist_status"] == "ok"


def test_backfill_module_imports_nothing_from_music():
    path = Path(__file__).resolve().parent.parent / "core" / "video" / "enrichment" / "backfill.py"
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("import ") or s.startswith("from "):
            assert "music" not in s.lower(), f"music import leaked: {s!r}"


# ── #1922: idle workers don't hit the settings table every second ─────────────
def test_the_enabled_flag_is_read_once_per_ttl(db, monkeypatch):
    w = RydWorker(db)
    reads = []
    real = db.get_setting
    monkeypatch.setattr(db, "get_setting", lambda key, *a: reads.append(key) or real(key, *a))
    for _ in range(20):
        assert w.enabled is True
    assert reads == ["ryd_enabled"]


def test_saving_a_toggle_shows_at_once(db, monkeypatch):
    import api.video.enrichment as routes

    w = RydWorker(db)
    assert w.enabled is True
    db.set_setting("ryd_enabled", "0")
    assert w.enabled is True                               # still cached
    monkeypatch.setattr("core.video.enrichment.engine.peek_video_enrichment_engine",
                        lambda: type("E", (), {"workers": {"ryd": w}})())
    routes._forget_worker_enabled()
    assert w.enabled is False


def test_a_disabled_worker_sleeps_the_ttl_not_one_second(db):
    w = RydWorker(db)
    db.set_setting("ryd_enabled", "0")
    waits = []

    class _Stop:
        def wait(self, seconds):
            waits.append(seconds)
            w.should_stop = True

    w._stop = _Stop()
    w._run()
    assert waits == [w.ENABLED_TTL] and w.ENABLED_TTL >= 5


def test_wikidata_throttle_retries_the_claims_step_and_backs_off(monkeypatch):
    from core.video.enrichment import backfill as bf
    worker = bf.WikidataWorker(None)
    item = {"id": 1, "imdb_id": "tt1", "kind": "movie"}
    worker.next_item = lambda: item
    recorded = []
    worker.record_empty = recorded.append
    calls = []

    def request(url, params):
        calls.append(params["action"])
        if params["action"] == "query":
            return {"query": {"search": [{"title": "Q1"}]}}
        if len(calls) < 4:
            raise bf._RateLimited(30)
        return {}

    monkeypatch.setattr(bf, "_http_get_json", request)
    assert not worker.process_one()
    assert worker._limit_delay == 30 and not recorded
    assert not worker.process_one()
    assert worker._limit_delay == 60 and not recorded
    assert worker.process_one()
    assert worker._limit_delay == 0 and recorded == [item]
    assert calls == ["query", "wbgetentities", "wbgetentities", "wbgetentities"]

"""Refresh-airing-schedules automation: re-pull TMDB episode schedules for still-airing
watchlist shows so the airing automation's LOCAL calendar read is current. Pure handler with
the show fetch + per-show refresh injected, plus the DB scoping query + the wiring contract."""

from __future__ import annotations

import pytest

from core.automation.handlers.video_refresh_airing_schedules import (
    auto_video_refresh_airing_schedules,
)


class _Deps:
    def __init__(self):
        self.progress = []

    def update_progress(self, automation_id, **kw):
        self.progress.append(kw)


def _logs(deps):
    return " ".join(p.get("log_line") or "" for p in deps.progress)


# ── handler ───────────────────────────────────────────────────────────────────
def test_refreshes_each_show_and_tallies():
    shows = [{"library_id": 1, "title": "A"}, {"library_id": 2, "title": "B"}, {"library_id": 3, "title": "C"}]
    seen = []

    def refresh(lib):
        seen.append(lib)
        return {"ok": lib != 2}                       # show 2 fails to match

    deps = _Deps()
    res = auto_video_refresh_airing_schedules({"_automation_id": "a"}, deps,
                                              fetch_shows=lambda: shows, refresh_show=refresh)
    assert res["status"] == "completed" and res["shows"] == 3
    assert res["refreshed"] == 2 and res["failed"] == 1
    assert seen == [1, 2, 3]                          # every show attempted
    assert "Refreshed 2 show schedule(s)" in _logs(deps) and "1 failed" in _logs(deps)


def test_empty_watchlist_is_a_clean_noop():
    deps = _Deps()
    res = auto_video_refresh_airing_schedules({"_automation_id": "a"}, deps, fetch_shows=lambda: [])
    assert res["status"] == "completed" and res["shows"] == 0 and res["refreshed"] == 0
    assert not any(p.get("status") == "error" for p in deps.progress)


def test_one_show_raising_does_not_stop_the_rest():
    def refresh(lib):
        if lib == 1:
            raise RuntimeError("tmdb timeout")
        return {"ok": True}

    res = auto_video_refresh_airing_schedules(
        {"_automation_id": "a"}, _Deps(),
        fetch_shows=lambda: [{"library_id": 1, "title": "A"}, {"library_id": 2, "title": "B"}],
        refresh_show=refresh)
    assert res["status"] == "completed" and res["refreshed"] == 1 and res["failed"] == 1


def test_top_level_error_is_caught():
    def boom():
        raise RuntimeError("db down")

    res = auto_video_refresh_airing_schedules({"_automation_id": "x"}, _Deps(), fetch_shows=boom)
    assert res["status"] == "error" and "db down" in res["error"]


# ── DB scoping ────────────────────────────────────────────────────────────────
from database.video_database import VideoDatabase  # noqa: E402


def test_watchlist_continuing_shows_skips_ended_tmdbonly_and_dupes(tmp_path, monkeypatch):
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    rows = [
        {"library_id": 1, "tmdb_id": 10, "title": "Airing", "status": "Returning Series"},
        {"library_id": 2, "tmdb_id": 20, "title": "Done", "status": "Ended"},          # terminal → skip
        {"library_id": None, "tmdb_id": 30, "title": "Tmdb-only", "status": None},      # no episodes → skip
        {"library_id": 1, "tmdb_id": 10, "title": "Dup", "status": "Returning Series"}, # dup lib → once
        {"library_id": 4, "tmdb_id": 40, "title": "Unknown", "status": None},           # unknown → keep
    ]
    monkeypatch.setattr(db, "_effective_shows",
                        lambda conn, ss, profile_id=1, loose_status=False: rows)
    out = db.watchlist_continuing_shows("plex")
    assert [s["library_id"] for s in out] == [1, 4]


def test_continuing_shows_keeps_null_status_library_show(tmp_path):
    # the calendar includes NULL-status airing shows (enrichment gap) and
    # auto-wishlists them — the refresh scope must match, or their air dates
    # go stale monotonically.
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    null_sid = db.upsert_show_tree("plex", {"server_id": "n1", "title": "Null Status",
                                            "tmdb_id": 101,
                                            "seasons": [{"season_number": 1, "episodes": [
                                                {"episode_number": 1}]}]})
    ok_sid = db.upsert_show_tree("plex", {"server_id": "o1", "title": "Known Airing",
                                          "tmdb_id": 102, "status": "Returning Series",
                                          "seasons": [{"season_number": 1, "episodes": [
                                              {"episode_number": 1}]}]})
    done_sid = db.upsert_show_tree("plex", {"server_id": "d1", "title": "Done",
                                            "tmdb_id": 103, "status": "Ended",
                                            "seasons": [{"season_number": 1, "episodes": [
                                                {"episode_number": 1}]}]})
    with db.connect() as c:
        assert c.execute("SELECT status FROM shows WHERE id=?", (null_sid,)).fetchone()[0] is None
    out = db.watchlist_continuing_shows("plex")
    libs = {s["library_id"] for s in out}
    assert null_sid in libs      # NULL status kept — matches the calendar
    assert ok_sid in libs
    assert done_sid not in libs  # terminal still skipped


def test_zero_show_run_stamps_freshness(monkeypatch):
    # nothing to refresh is trivially current — the stamp must be written,
    # otherwise "empty watchlist" degrades into "stale" forever
    from core.automation.handlers import video_refresh_airing_schedules as mod
    stamped = []
    monkeypatch.setattr(mod, '_stamp_refresh', lambda: stamped.append(True) or True)

    class _Deps:
        def update_progress(self, automation_id, **kw): pass

    res = mod.auto_video_refresh_airing_schedules(
        {"_automation_id": "a"}, _Deps(), fetch_shows=lambda: [])
    assert res["status"] == "completed" and res["shows"] == 0
    assert stamped == [True]


# ── OMDb quota safety + season scoping ────────────────────────────────────────
def test_refresh_skips_omdb_and_scopes_to_recent_seasons(monkeypatch):
    # the nightly refresh must NOT do the per-show OMDb ratings call (burns the daily quota)
    # AND must scope to the current season(s) only, not re-pull every season every night.
    import core.automation.handlers.video_refresh_airing_schedules as mod
    seen = {}

    class _Eng:
        def refresh_show_art(self, lib, *, with_ratings=True, recent_seasons_only=False):
            seen["lib"] = lib
            seen["with_ratings"] = with_ratings
            seen["recent_seasons_only"] = recent_seasons_only
            return {"ok": True}

    monkeypatch.setattr("core.video.enrichment.engine.get_video_enrichment_engine", lambda: _Eng())
    assert mod._default_refresh_show(7) == {"ok": True}
    assert seen == {"lib": 7, "with_ratings": False, "recent_seasons_only": True}


def test_latest_seasons_picks_top_two_regular_seasons():
    from core.video.enrichment.engine import _latest_seasons
    # top 2 regular + specials (0) — newly announced specials must be picked up
    assert _latest_seasons([0, 1, 2, 3, 4]) == [0, 4, 3]
    assert _latest_seasons([5, 1, 3, 2, 4]) == [5, 4]      # unsorted input → sorted desc
    assert _latest_seasons([0, 1]) == [0, 1]              # only one regular season + specials
    assert _latest_seasons([0]) == [0]                     # specials-only → fall back to full
    assert _latest_seasons([]) == []
    assert _latest_seasons([1, 2, 3], keep=1) == [3]


def test_refresh_show_art_recent_only_scopes_seasons_and_leaves_synced_flag():
    """The nightly airing path cascades ONLY the latest regular seasons and does not
    mark the show fully synced; the default (on-view / re-match) still pulls every
    season and marks it synced."""
    from core.video.enrichment.engine import VideoEnrichmentEngine
    cap = {}

    class _Client:
        def match(self, kind, title, year, known_id=None):
            return {"id": 999, "metadata": {"seasons": [
                {"season_number": 0}, {"season_number": 1},
                {"season_number": 2}, {"season_number": 3}]}}

    class _Worker:
        enabled = True
        client = _Client()

        def _cascade_episodes(self, show_id, tv_id, season_numbers=None, mark_synced=True,
                              tmdb_seasons=None):
            cap["nums"], cap["mark_synced"], cap["all"] = season_numbers, mark_synced, tmdb_seasons

    class _DB:
        def show_match_info(self, i):
            return {"title": "S", "year": 2020, "tmdb_id": 999, "tvdb_id": None}

        def enrichment_apply(self, *a, **k):
            pass

    eng = VideoEnrichmentEngine.__new__(VideoEnrichmentEngine)
    eng.db, eng.ratings_client = _DB(), None
    eng.workers = {"tmdb": _Worker()}

    # nightly airing mode: latest 2 regular seasons + specials, synced flag untouched
    assert eng.refresh_show_art(7, with_ratings=False, recent_seasons_only=True) == {"ok": True}
    assert cap["nums"] == [0, 3, 2] and cap["mark_synced"] is False
    assert cap["all"] == [0, 1, 2, 3]       # and it's told which seasons TMDB has besides

    # default mode: every season, marks synced (unchanged behavior)
    assert eng.refresh_show_art(7) == {"ok": True}
    assert cap["nums"] == [0, 1, 2, 3] and cap["mark_synced"] is True


def test_omdb_limit_latches_off_and_stops_hammering():
    from core.video.enrichment.engine import VideoEnrichmentEngine
    from core.video.enrichment.clients import OMDbAuthError

    class _Row:                                        # truthy row carrying an imdb id
        def __getitem__(self, k):
            return "tt123"

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, *a):
            return type("C", (), {"fetchone": lambda s: _Row()})()

    class _DB:
        def show_match_info(self, i):
            return {"title": "X"}

        def connect(self):
            return _Conn()

        def apply_ratings(self, *a):
            pass

    class _RC:
        enabled = True

        def __init__(self):
            self.n = 0

        def ratings(self, imdb):
            self.n += 1
            raise OMDbAuthError("Request limit reached!")

    eng = VideoEnrichmentEngine.__new__(VideoEnrichmentEngine)
    eng.db, eng.ratings_client = _DB(), None
    rc = _RC()
    eng.workers = {"omdb": type("W", (), {"client": rc})()}
    eng._backfill_ratings("show", 1)               # hits the limit → latches off (no raise)
    assert getattr(eng, "_omdb_blocked", False) is True
    eng._backfill_ratings("show", 2)               # now short-circuits before calling OMDb
    assert rc.n == 1                               # only the first attempt ever reached OMDb

    # …and the latch self-heals: once the retry window elapses it re-probes OMDb (its daily
    # quota resets), so a long-running server recovers ratings without needing a restart.
    import core.video.enrichment.engine as eng_mod
    assert eng._omdb_blocked_now() is True                     # still blocked (just tripped)
    eng._omdb_blocked_at -= eng_mod._OMDB_RETRY_SECONDS + 1    # pretend the window passed
    assert eng._omdb_blocked_now() is False                    # cleared → ready to retry
    eng._backfill_ratings("show", 3)                           # re-probes OMDb (trips again)
    assert rc.n == 2                                            # the second real attempt got through


def test_tmdb_detail_ratings_share_the_same_latch():
    # the detail/drawer path (_fill_tmdb_ratings) must honour + set the SAME latch — it was
    # the source of the per-title traceback spam on the download drawer / detail pages.
    from core.video.enrichment.engine import VideoEnrichmentEngine
    from core.video.enrichment.clients import OMDbAuthError

    class _RC:
        enabled = True

        def __init__(self):
            self.n = 0

        def ratings(self, imdb):
            self.n += 1
            raise OMDbAuthError("Request limit reached!")

    eng = VideoEnrichmentEngine.__new__(VideoEnrichmentEngine)
    rc = _RC()
    eng.workers = {"omdb": type("W", (), {"client": rc})()}
    eng._fill_tmdb_ratings({"imdb_id": "tt1"})     # hits the limit → latches (no raise out)
    assert getattr(eng, "_omdb_blocked", False) is True
    eng._fill_tmdb_ratings({"imdb_id": "tt2"})     # short-circuits before calling OMDb
    assert rc.n == 1


# ── wiring contract ───────────────────────────────────────────────────────────
def test_seeded_before_the_airing_automation():
    import core.automation_engine as ae
    order = [a.get("action_type") for a in ae.SYSTEM_AUTOMATIONS]
    assert "video_refresh_airing_schedules" in order
    # must run BEFORE the airing read so the calendar is fresh when it runs
    assert order.index("video_refresh_airing_schedules") < order.index("video_add_airing_episodes")

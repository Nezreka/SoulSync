"""a show in another season order (#3224), seen from everywhere else: the
episode sync, search, packs, dropped files, TMDB's answers and friends.
"""

from __future__ import annotations

import pytest

from core.video import numbering
from core.video import season_order as so
from core.video.enrichment.worker import VideoEnrichmentWorker
from tests.video.test_library_manage import db  # noqa: F401 - fixture
from tests.video.test_season_order_change_3224 import (  # noqa: F401 - fixtures
    DAY, DVD, SHOW, TMDB, TO_DVD, _go, _ids, _no_scan, _show, _sql, root, tmdb)


@pytest.fixture()
def show(db, root, tmdb):  # noqa: F811
    """in its DVD order, with the first three episodes in the library"""
    show_id = _show(db, root, source="soulsync", have=TMDB[:3])
    _go(db, show_id)
    return show_id


@pytest.fixture()
def no_tvdb(monkeypatch):
    class Off:
        enabled = False

        def season_episodes(self, *_a):
            return []
    monkeypatch.setattr(numbering, "_default_client", lambda _db: Off())


def _wish(at):
    return {"show_tmdb_id": SHOW, "season_number": at[0], "episode_number": at[1], "show_title": "Hunter"}


# ── the episode sync ─────────────────────────────────────────────────────────

def _titles(db, show_id):  # noqa: F811
    return {(s, e): t for s, e, t in _sql(
        db, "SELECT season_number, episode_number, title FROM episodes WHERE show_id=?", show_id)}


def test_a_sync_keeps_the_order_and_its_episodes(db, show, tmdb):  # noqa: F811
    ids = _ids(db, show)
    tmdb.days[(2, 3)] = "2011-02-09"            # TMDB moved one
    VideoEnrichmentWorker(db, "tmdb", tmdb)._cascade_episodes(show, SHOW)
    assert _ids(db, show) == ids
    assert _titles(db, show) == {here: "Story %d.%d" % t for t, here in TO_DVD.items()}
    assert _sql(db, "SELECT air_date FROM episodes WHERE show_id=? AND season_number=3 AND episode_number=2", show) == [
        ("2011-02-09",)]


def test_tmdbs_season_posters_are_for_other_seasons(db, show):  # noqa: F811
    db.enrichment_apply("tmdb", "show", show, matched=True, external_id=SHOW,
                        metadata={"seasons": [{"season_number": n, "poster_url": "/tmdb%d.jpg" % n} for n in (1, 2)]})
    assert _sql(db, "SELECT DISTINCT poster_url FROM seasons WHERE show_id=?", show) == [(None,)]


def test_a_show_that_comes_back_in_its_usual_numbers_has_no_order(db, show, root):  # noqa: F811
    from tests.video.test_season_order_change_3224 import _tree
    db.upsert_show_tree("soulsync", _tree(root, TO_DVD))
    assert so.current(db, SHOW)
    _sql(db, "DELETE FROM shows")
    db.upsert_show_tree("soulsync", _tree(root, {t: t for t in TMDB}))
    assert so.current(db, SHOW) is None


def test_a_new_episode_counts_on_and_nothing_else_moves(db, show, tmdb):  # noqa: F811
    ids = _ids(db, show)
    tmdb.days[(2, 4)] = "2011-02-04"
    tmdb.days[(3, 1)] = "2012-01-01"            # a whole new season as well
    VideoEnrichmentWorker(db, "tmdb", tmdb)._cascade_episodes(show, SHOW, [1, 2, 3])
    now = _ids(db, show)
    assert {i: now[i] for i in ids} == ids
    assert sorted(set(now.values()) - set(ids.values())) == [(3, 3), (4, 1)]
    order = so.current(db, SHOW)
    assert order.here((2, 4)) == (3, 3) and order.here((3, 1)) == (4, 1)


def test_a_change_during_the_sync_counts(db, root, tmdb):  # noqa: F811
    """TMDB's seasons are on their way while the order is changed"""
    show = _show(db, root, source="soulsync", have=TMDB[:3])
    real, turn = type(tmdb).season_episodes, ["dvd", None]

    class Slow:
        enabled = True

        def season_episodes(self, tv, n):
            got = real(tmdb, tv, n)
            if n == 2 and turn:
                _go(db, show, turn.pop(0))
            return got
    for left in (DVD, TMDB):
        VideoEnrichmentWorker(db, "tmdb", Slow())._cascade_episodes(show, SHOW, [1, 2])
        assert sorted(_ids(db, show).values()) == sorted(left)
        assert db.episode_sync_next()["id"] == show          # and once more, in its numbers


def test_an_order_picked_while_the_old_one_is_read_again_counts(db, show, tmdb, monkeypatch):  # noqa: F811
    from tests.video.test_season_order_change_3224 import _group
    old = so.current(db, SHOW)
    old.read_at = "2020-01-01 00:00:00"
    real = so.read

    def meanwhile(*a, **k):
        got = real(*a, **k)
        monkeypatch.setattr(so, "read", real)
        tmdb.group = _group({t: ((1, n) if n < 7 else (2, 1)) for n, t in enumerate(TMDB, start=1)})
        _go(db, show, "dvd")
        return got
    monkeypatch.setattr(so, "read", meanwhile)
    tmdb.days[(2, 4)] = "2011-02-04"
    assert so.sync_episodes(db, show, old, {2: tmdb.season_episodes(SHOW, 2)}) is None
    now = so.current(db, SHOW)
    assert now.here((2, 2)) == (1, 6) and now.here((2, 3)) == (2, 1)
    assert {n[0] for n in _ids(db, show).values()} == {1, 2}


def test_a_waiting_show_doesnt_hold_up_the_others(db, root, tmdb):  # noqa: F811
    from tests.video.test_season_order_change_3224 import _tree
    show = _show(db, root, source="soulsync")
    other = db.upsert_show_tree("soulsync", {**_tree(root, {}), "server_id": "o", "title": "Paper Planets", "tmdb_id": 7})
    _sql(db, "UPDATE shows SET episodes_synced=1")
    _go(db, show)
    _go(db, show, None)
    assert _sql(db, "SELECT id FROM shows WHERE episodes_synced=0") == [(show,)]       # a change asks for it
    _sql(db, "UPDATE shows SET episodes_synced=0")
    assert db.episode_sync_next()["id"] == show
    _sql(db, "INSERT INTO show_season_orders (tmdb_id, order_id, name, rows, run) VALUES (?, '', '', '[]', ?)",
         SHOW, '{"state": "waiting"}')
    assert db.episode_sync_next()["id"] == other
    before = _titles(db, show)
    tmdb.days[(2, 4)] = "2011-02-04"
    VideoEnrichmentWorker(db, "tmdb", tmdb)._cascade_episodes(show, SHOW, [1, 2])
    assert _titles(db, show) == before


def test_tvdbs_episodes_are_filed_by_their_release_numbers(db, show):  # noqa: F811
    class Tvdb:
        enabled = True
        asked = []

        def season_episodes(self, _id, n):
            self.asked.append(n)
            return [{"season_number": s, "episode_number": e, "title": "TVDB %d.%d" % (s, e), "air_date": DAY[(s, e)]}
                    for s, e in TMDB if s == n]
    _sql(db, "UPDATE episodes SET title=NULL WHERE show_id=? AND season_number=3", show)
    VideoEnrichmentWorker(db, "tvdb", Tvdb())._cascade_episodes(show, 999, [1, 2, 3])
    assert Tvdb.asked == [1, 2]                  # never the order's season 3
    assert _titles(db, show)[(3, 1)] == "TVDB 2.2" and set(_titles(db, show)) == set(DVD)


# ── searching ────────────────────────────────────────────────────────────────

def test_an_episode_is_searched_by_the_number_it_was_released_under(db, show, no_tvdb):  # noqa: F811
    from core.automation.handlers.video_process_wishlist import _packable_episode
    moved, same = numbering.annotate([_wish((3, 1)), _wish((1, 2))], db=db)
    assert (moved["alt_season"], moved["alt_episode"], moved["alt_exclusive"]) == (2, 2, True)
    assert "alt_season" not in same and "alt_exclusive" not in same
    assert not _packable_episode(moved) and _packable_episode(same)


def test_a_release_numbered_like_the_library_is_another_episode(db, show, no_tvdb):  # noqa: F811
    from api.video.downloads import _evaluate_hits, _judge_kwargs, _with_title_identity
    from core.video.quality_profile import load
    body = _with_title_identity(db, {"scope": "episode", "title": "Hunter", "tmdb_id": SHOW, "season": 2, "episode": 1})
    hits = [{"title": "Hunter.S%02dE%02d.1080p.WEB-DL.x264" % at, "size_bytes": 10 ** 9} for at in ((1, 4), (2, 1))]
    got = {r["title"]: r.get("accepted") for r in _evaluate_hits(
        hits, load(db), "episode", 2, 1, want_title="Hunter", **{k: v for k, v in _judge_kwargs(body, "episode").items() if k != "want_title"})}
    assert got == {"Hunter.S01E04.1080p.WEB-DL.x264": True, "Hunter.S02E01.1080p.WEB-DL.x264": False}


def test_a_season_is_searched_as_it_was_released(db, show):  # noqa: F811
    from api.video.downloads import _with_release_season

    def ask(n):
        return _with_release_season(db, {"tmdb_id": SHOW, "season": n}, "season")
    assert ask(3)["season"] == 2 and "_spread" not in ask(3)
    assert "seasons 1 and 2" in ask(2)["_spread"]       # one from each
    assert ask(1)["season"] == 1
    assert _with_release_season(db, {"tmdb_id": 1, "season": 3}, "season") == {"tmdb_id": 1, "season": 3}


def test_what_a_search_knows_is_asked_again_after_a_change(db, show, no_tvdb):  # noqa: F811
    from api.video.downloads import _episode_numbering_facts
    assert _episode_numbering_facts(db, SHOW, 3, 1)["alt_season"] == 2
    _go(db, show, None)
    assert "alt_season" not in _episode_numbering_facts(db, SHOW, 3, 1)


def test_request_apps_see_the_librarys_seasons(db, show):  # noqa: F811
    from core.seerr_compat.service import SeerrCompat

    class Engine:
        def tmdb_detail(self, *_a):
            return {"redirect": {"id": 1}}

        def tmdb_full_detail(self, *_a):
            return {"title": "Hunter", "_seasons": [{"season_number": 1, "episode_count": 4}]}
    svc = SeerrCompat.__new__(SeerrCompat)
    svc._engine, svc._db = lambda: Engine(), lambda: db
    got = svc._detail("show", SHOW)["seasons"]
    assert [(s["season_number"], s["title"], s["episode_total"]) for s in got] == [
        (1, "Volume 1", 3), (2, "Volume 2", 2), (3, "Volume 3", 2)]


# ── files coming in ──────────────────────────────────────────────────────────

def test_a_packs_files_are_filed_where_the_order_has_them(db, show):  # noqa: F811
    from core.video import download_monitor as dm
    from core.video.season_pack import map_pack
    row = {"id": 1, "kind": "show", "media_id": str(SHOW), "media_source": "tmdb", "title": "Hunter",
           "search_ctx": '{"scope": "season", "season": 3}'}
    known = dm._pack_show_context(db, row)
    files = [{"path": "Hunter.S%02dE%02d.1080p.mkv" % t, "size_bytes": 10 ** 9} for t in TMDB]
    whole = map_pack(files, numbering=known["numbering"])["claimed"]
    assert {k: v["path"][7:13] for k, v in whole.items()} == {here: "S%02dE%02d" % t for t, here in TO_DVD.items()}
    assert set(map_pack(files, want_season=3, numbering=known["numbering"])["claimed"]) == {(3, 1), (3, 2)}
    assert known["absolute_map"] == dict(enumerate(DVD, start=1))


def test_an_order_picked_for_its_packs_ends_up_in_the_librarys_numbers(db, show, tmdb):  # noqa: F811
    from core.video import pack_numbering as pn
    got = pn.read_order(db, {"tmdb": tmdb}, show, SHOW, None, "dvd")
    assert [tuple(r) for r in got["map"]] == [(*here, *here) for here in DVD] and len(got["aired"]) == len(DVD)


def test_a_dropped_file_is_filed_by_what_it_was_released_as(db, show):  # noqa: F811
    from core.video.import_folder import _as_filed
    named = {"season": 2, "episode": 2}
    ident = {"scope": "episode", "tmdb_id": SHOW, **named}
    assert _as_filed(db, ident, named) == {"season": 3, "episode": 1, "alt_season": 2, "alt_episode": 2,
                                           "alt_exclusive": True}
    # you typed another number: that is the library's
    assert _as_filed(db, {**ident, "season": 3, "episode": 2}, named) == {}
    assert _as_filed(db, {**ident, "tmdb_id": 5}, named) == {}


# ── asking TMDB ──────────────────────────────────────────────────────────────

def test_a_season_page_shows_the_orders_episodes(db, show, tmdb, monkeypatch):  # noqa: F811
    from core.video.enrichment.engine import VideoEnrichmentEngine as Engine
    engine = Engine.__new__(Engine)
    engine.db = db
    monkeypatch.setattr(Engine, "_tmdb_season_raw", lambda self, tv, n: tmdb.season_episodes(tv, n) if n < 3 else None)
    got = engine.tmdb_season(SHOW, 2)
    assert [(e["episode_number"], e["title"]) for e in got["episodes"]] == [(1, "Story 1.4"), (2, "Story 2.1")]
    assert got["season_number"] == 2 and engine.tmdb_season(SHOW, 9) is None
    assert so.tmdb_number(db, SHOW, 3, 1) == (2, 2) and so.tmdb_number(db, SHOW, 8, 8) == (8, 8)


# ── friends ──────────────────────────────────────────────────────────────────

def test_a_friends_episode_is_named_in_tmdbs_numbers(db, show, monkeypatch):  # noqa: F811
    from core.friends import copies_filing as filing
    from core.friends import copies_out as out
    monkeypatch.setattr("api.video.get_video_db", lambda: db)
    monkeypatch.setattr(out, "get_video_db", lambda: db, raising=False)
    asked = []

    def videos(_db, _kind, tmdb, s, e):
        asked.append((tmdb, s, e))
        return [{"id": 7, "friend_id": 2, "season": s, "episode": e, "size": 5, "quality": {"resolution": "1080"}}]
    monkeypatch.setattr(filing.SHELF, "videos", videos)
    monkeypatch.setattr(filing.SHELF, "searched", lambda _db: [{"id": 2, "name": "Ann"}])
    monkeypatch.setattr("core.friends.store.every", lambda _db: [{"id": 2, "name": "Ann"}])
    monkeypatch.setattr(filing.IN, "_db", lambda: None)
    ctx = {"title": "Hunter", "tmdb_id": SHOW, "season": 3, "episode": 1, "alt_season": 2, "alt_episode": 2,
           "alt_exclusive": True}
    (one,) = filing.video_hits(ctx, "episode")
    assert asked == [(SHOW, 2, 2)] and "S02E02" in one["title"]
    item = filing.item_for({"kind": "episode", "payload": {"theirs": {"tmdb_id": SHOW, "title": "Hunter", "season": 2,
                                                                     "episode": 2, "name": "x"}}})
    assert (item["season_number"], item["episode_number"], item["alt_season"], item["alt_episode"]) == (3, 1, 2, 2)


def test_a_show_in_its_usual_order_is_left_alone(db, root, tmdb, no_tvdb):  # noqa: F811
    _show(db, root, source="soulsync")
    assert so.current(db, SHOW) is None and so.current(db, None) is None
    assert so.tmdb_number(db, SHOW, 2, 1) == (2, 1)
    assert so.release_season(db, SHOW, 2) is None and so.release_absolute(db, SHOW, 2, 1) is None
    (it,) = numbering.annotate([_wish((2, 1))], db=db)
    assert "alt_exclusive" not in it

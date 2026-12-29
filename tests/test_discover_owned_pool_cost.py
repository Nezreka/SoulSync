"""A costly owned-ids walk is not repeated on every discover warmup sweep."""

import time

import core.personalized_playlists as pp
from core.discovery.warm_refresh import refresh
from tests.test_discover_owned_pool_cache import _age, _names, _seed, builds, db  # noqa: F401


def _built(builds, times):  # noqa: F811
    until = time.monotonic() + 5
    while len(builds) < times and time.monotonic() < until:
        time.sleep(0.01)
    time.sleep(0.05)
    assert len(builds) == times


def test_a_slow_build_is_kept_in_proportion_to_its_cost(db, builds):  # noqa: F811
    _seed(db)
    service = pp.PersonalizedPlaylistsService(db)
    _names(service)
    pp._owned_pool_cost[db.path] = 100.0       # kept for 6000s
    db.own(spotify="sp-new")                   # the stamp moves
    _age(db, 5000)
    _names(service)
    assert builds == [1]
    _age(db, 1001)
    # whoever opens the page gets the answer there is, the new one is made behind them
    assert "new 1" in _names(service)
    _built(builds, 2)
    assert "new 1" not in _names(service)
    assert builds == [1, 1]


def test_the_warmer_waits_for_the_new_answer(db, builds):  # noqa: F811
    _seed(db)
    service = pp.PersonalizedPlaylistsService(db)
    _names(service)
    pp._owned_pool_cost[db.path] = 100.0
    db.own(spotify="sp-new")
    _age(db, 6001)
    with refresh():     # what it stores is shown for half an hour
        assert "new 1" not in _names(service)
    assert builds == [1, 1]


def test_a_slow_answer_survives_a_restart(db, builds, monkeypatch):  # noqa: F811
    _seed(db)
    monkeypatch.setattr(pp, "_OWNED_IDS_SLOW_S", -1.0)
    service = pp.PersonalizedPlaylistsService(db)
    known = _names(service)
    pp.clear_owned_pool_cache()             # a new process
    db.own(spotify="sp-new")
    assert _names(service) == known         # at once, from the disk
    _built(builds, 2)
    assert "new 1" not in _names(service)


def test_a_quick_build_leaves_nothing_on_disk(db, tmp_path):  # noqa: F811
    _seed(db)
    _names(pp.PersonalizedPlaylistsService(db))
    assert not list(tmp_path.rglob("owned_pool*"))


def test_the_keep_time_is_capped(db, builds):  # noqa: F811
    _seed(db)
    service = pp.PersonalizedPlaylistsService(db)
    _names(service)
    pp._owned_pool_cost[db.path] = 1000.0
    _age(db, pp._OWNED_IDS_MAX_KEEP + 1)
    _names(service)
    _built(builds, 2)


def test_the_cost_of_a_build_is_recorded(db, monkeypatch):  # noqa: F811
    _seed(db)
    real = pp._build_owned_pool_ids
    monkeypatch.setattr(pp, "_build_owned_pool_ids", lambda conn: time.sleep(0.05) or real(conn))
    _names(pp.PersonalizedPlaylistsService(db))
    # windows' clock ticks every ~16 ms: a 50 ms sleep can read as 47
    assert pp._owned_pool_cost[db.path] >= 0.04

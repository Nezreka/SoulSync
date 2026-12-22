"""A costly owned-ids walk is not repeated on every discover warmup sweep."""

import core.personalized_playlists as pp
from tests.test_discover_owned_pool_cache import _age, _names, _seed, builds, db  # noqa: F401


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
    assert "new 1" not in _names(service)
    assert builds == [1, 1]


def test_the_keep_time_is_capped(db, builds):  # noqa: F811
    _seed(db)
    service = pp.PersonalizedPlaylistsService(db)
    _names(service)
    pp._owned_pool_cost[db.path] = 1000.0
    _age(db, pp._OWNED_IDS_MAX_KEEP + 1)
    _names(service)
    assert builds == [1, 1]


def test_the_cost_of_a_build_is_recorded(db, monkeypatch):  # noqa: F811
    _seed(db)
    real = pp._build_owned_pool_ids
    import time
    monkeypatch.setattr(pp, "_build_owned_pool_ids", lambda conn: time.sleep(0.05) or real(conn))
    _names(pp.PersonalizedPlaylistsService(db))
    # windows' clock ticks every ~16 ms: a 50 ms sleep can read as 47
    assert pp._owned_pool_cost[db.path] >= 0.04

"""Continue playing moves right under Continue watching on the default home
layout while the profile has played a game in the last two weeks. a layout
someone saved keeps their order, and an old, missing or unreadable last
played leaves the default as it is."""

from __future__ import annotations

import time

import api.player as player_api
from core.player import home_layout
from tests.player.test_home_libraries import _as, layout_client, pdb  # noqa: F401  (fixtures)

NOW = 1_800_000_000.0  # a fixed clock


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _ids(layout):
    return [r["id"] for r in layout["rows"]]


def test_recent_play_puts_continue_playing_under_continue_watching():
    base = home_layout.default_layout()
    assert _ids(base).index("continue-games") > _ids(base).index("continue") + 1
    got = home_layout.promote_recent_games(base, _iso(NOW - 3 * 86400), now=NOW)
    ids = _ids(got)
    assert ids[ids.index("continue") + 1] == "continue-games"
    assert sorted(ids) == sorted(_ids(base))  # moved, nothing gained or lost
    # sqlite's own CURRENT_TIMESTAMP shape (a save's updated_at) reads too
    sql = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(NOW - 86400))
    ids = _ids(home_layout.promote_recent_games(base, sql, now=NOW))
    assert ids[ids.index("continue") + 1] == "continue-games"


def test_the_input_layout_is_never_changed():
    base = home_layout.default_layout()
    before = _ids(base)
    home_layout.promote_recent_games(base, _iso(NOW), now=NOW)
    assert _ids(base) == before


def test_old_missing_or_unreadable_play_keeps_the_default():
    base = home_layout.default_layout()
    for last in (_iso(NOW - 15 * 86400), None, "", "not a date", 12345):
        assert _ids(home_layout.promote_recent_games(base, last, now=NOW)) == _ids(base), last


def test_a_switched_off_row_is_not_moved():
    base = home_layout.default_layout()
    off = {**base, "rows": [{**r, "on": False} if r["id"] == "continue-games" else r for r in base["rows"]]}
    assert _ids(home_layout.promote_recent_games(off, _iso(NOW), now=NOW)) == _ids(off)


def test_last_played_at_is_the_newest_save_or_state(tmp_path):
    from core.games.saves import GamesSaveManager
    from core.games.settings import GamesSettings
    from database.games_database import GamesDatabase

    db = GamesDatabase(str(tmp_path / "games.db"))
    saves = GamesSaveManager(db, GamesSettings(db), saves_dir=tmp_path / "saves")
    assert saves.last_played_at(3) is None
    with db.connect() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("INSERT INTO game_saves (profile_id, game_id, sram_path, updated_at) "
                     "VALUES (3, 1, 'a.srm', '2026-12-01 10:00:00')")
        conn.execute("INSERT INTO game_save_states (profile_id, game_id, kind, core_id, core_version_hash, "
                     "state_path, created_at) VALUES (3, 1, 'manual', 'c', 'h', 'a.state', '2026-12-10T09:00:00Z')")
        conn.execute("INSERT INTO game_saves (profile_id, game_id, sram_path, updated_at) "
                     "VALUES (4, 2, 'b.srm', '2026-12-14 10:00:00')")  # someone else's
        conn.commit()
    assert saves.last_played_at(3) == "2026-12-10T09:00:00Z"


def test_the_route_promotes_only_the_default_layout(layout_client, monkeypatch):  # noqa: F811
    c = layout_client["client"]
    _as(c, 3)
    monkeypatch.setattr(player_api, "_games_last_played", lambda pid: _iso(time.time() - 3600))
    got = c.get("/api/player/home-layout").get_json()
    assert got["scope"] is None
    ids = _ids(got["layout"])
    assert ids[ids.index("continue") + 1] == "continue-games"
    # a saved layout keeps its own order, even with a game played an hour ago
    saved = home_layout.default_layout()
    c.put("/api/player/home-layout", json={"device": "*", "layout": saved})
    got = c.get("/api/player/home-layout").get_json()
    assert got["scope"] == "all"
    ids = _ids(got["layout"])
    assert ids[ids.index("continue") + 1] != "continue-games"

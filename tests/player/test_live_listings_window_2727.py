"""#2727: the guide's listings window reads by time; with only the
channel-first index every guide load read the whole week of listings."""

from core.player.live import store
from tests.player.test_live_tv import _TempPlayerDB


def test_the_window_query_uses_its_own_index(tmp_path):
    db = _TempPlayerDB(str(tmp_path / "player.db"))
    store.ensure_schema(db)
    with db._get_connection() as conn:
        plan = " ".join(r[3] for r in conn.execute(
            "EXPLAIN QUERY PLAN SELECT p.* FROM live_programs p WHERE p.end_ts > ? AND p.start_ts < ?", (1, 2)))
    assert "idx_live_programs_window" in plan
    assert "SCAN p" not in plan

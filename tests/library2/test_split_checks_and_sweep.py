"""Split-check memory and the unmapped sweep throttle."""
import sqlite3
import time

from core.library2 import split_checks


def _conn():
    return sqlite3.connect(":memory:")


def test_split_checks_remember_and_expire_by_name_and_age():
    conn = _conn()
    assert split_checks.recently_left_whole(conn, [(1, "A, B")]) == set()
    split_checks.record_left_whole(conn, [(1, "A, B"), (2, "C & D")])
    assert split_checks.recently_left_whole(conn, [(1, "A, B"), (2, "C & D"), (3, "E, F")]) == {1, 2}
    # renamed: asked again
    assert split_checks.recently_left_whole(conn, [(1, "A, B, C")]) == set()
    # older than the window: asked again
    conn.execute("UPDATE lib2_split_checks SET checked_at=?", (time.time() - 8 * 86400,))
    assert split_checks.recently_left_whole(conn, [(1, "A, B")]) == set()


def test_unmapped_trigger_sweeps_at_most_every_interval(monkeypatch):
    from core.library2 import unmapped_trigger, native_enrich
    import database.music_database as mdb
    sweeps = []

    class _DB:
        def _get_connection(self):
            return sqlite3.connect(":memory:")

    monkeypatch.setattr(mdb, "get_database", lambda: _DB())
    monkeypatch.setattr(native_enrich, "reconcile_unmapped_native_artists",
                        lambda conn, cooldown_hours, sweep: sweeps.append(sweep) or {})
    unmapped_trigger.reset_for_tests()
    unmapped_trigger.run_unmapped_artist_reconcile(cooldown_hours=1)
    unmapped_trigger.run_unmapped_artist_reconcile(cooldown_hours=1)
    monkeypatch.setattr(unmapped_trigger, "_last_sweep",
                        time.monotonic() - unmapped_trigger.SWEEP_INTERVAL_SECONDS - 1)
    unmapped_trigger.run_unmapped_artist_reconcile(cooldown_hours=1)
    assert sweeps == [True, False, True]
    unmapped_trigger.reset_for_tests()

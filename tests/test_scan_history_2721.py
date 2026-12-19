"""#2721: each scan kind keeps when it last finished for the server it read,
and the newest run's outcome apart from it."""

from core.library import scan_history


class _Meta:
    def __init__(self, **seed):
        self.rows = dict(seed)

    def get_metadata(self, key):
        return self.rows.get(key)

    def set_metadata(self, key, value):
        self.rows[key] = value


def test_a_success_moves_last_success():
    db = _Meta()
    started = scan_history.record_start(db, "plex", "deep")
    assert scan_history.history_for(db, "plex")["deep"]["last_attempt"]["outcome"] == "running"
    scan_history.record_end(db, "plex", "deep", started, "success")
    deep = scan_history.history_for(db, "Plex")["deep"]
    assert deep["last_success"]["started_at"] == started
    assert deep["last_attempt"]["outcome"] == "success"


def test_failed_stopped_and_running_runs_keep_the_last_success():
    db = _Meta()
    s1 = scan_history.record_start(db, "plex", "full")
    scan_history.record_end(db, "plex", "full", s1, "success")
    good = scan_history.history_for(db, "plex")["full"]["last_success"]
    for outcome in ("failed", "stopped"):
        s = scan_history.record_start(db, "plex", "full")
        assert scan_history.history_for(db, "plex")["full"]["last_success"] == good
        scan_history.record_end(db, "plex", "full", s, outcome, "server unreachable")
        full = scan_history.history_for(db, "plex")["full"]
        assert full["last_success"] == good
        assert full["last_attempt"]["outcome"] == outcome


def test_servers_are_kept_apart_and_unknown_history_is_none():
    db = _Meta()
    s = scan_history.record_start(db, "jellyfin", "quick")
    scan_history.record_end(db, "jellyfin", "quick", s, "success")
    plex = scan_history.history_for(db, "plex")
    assert plex["quick"] == {"last_success": None, "last_attempt": None}


def test_the_old_stamps_show_until_a_run_is_recorded():
    db = _Meta(last_deep_scan="2026-12-04T15:12:00", last_full_refresh="2026-11-12T09:00:00")
    h = scan_history.history_for(db, "plex")
    assert h["deep"]["last_success"] == {"started_at": None, "finished_at": "2026-12-04T15:12:00", "legacy": True}
    assert h["full"]["last_success"]["finished_at"] == "2026-11-12T09:00:00"
    assert h["quick"]["last_success"] is None


def test_the_worker_records_each_run(monkeypatch):
    """the update worker wraps every run: a stopped deep scan, a failing
    quick scan, a quick scan that became a full refresh"""
    import core.database_update_worker as w

    db = _Meta()
    monkeypatch.setattr(w, "get_database", lambda path=None: db)
    worker = w.DatabaseUpdateWorker.__new__(w.DatabaseUpdateWorker)
    worker.database_path = "x"
    worker.server_type = "plex"
    worker.callbacks = {"error": []}
    worker.full_refresh = False
    worker.should_stop = False

    def deep_ok():
        pass

    worker._run_deep_scan = deep_ok
    worker.run_deep_scan()
    assert scan_history.history_for(db, "plex")["deep"]["last_attempt"]["outcome"] == "success"

    def quick_fails():
        worker._emit_signal("error", "Database update failed: boom")

    worker._run_update = quick_fails
    worker.run()
    quick = scan_history.history_for(db, "plex")["quick"]
    assert quick["last_success"] is None
    assert quick["last_attempt"]["outcome"] == "failed"
    assert "boom" in quick["last_attempt"]["detail"]

    def becomes_full():
        worker.full_refresh = True

    worker._run_update = becomes_full
    worker.run()
    h = scan_history.history_for(db, "plex")
    assert h["full"]["last_attempt"]["outcome"] == "success"
    assert h["quick"]["last_attempt"]["detail"] == "became a Full Refresh"

    worker.full_refresh = False
    worker.should_stop = True
    worker._run_deep_scan = deep_ok
    worker.run_deep_scan()
    assert scan_history.history_for(db, "plex")["deep"]["last_attempt"]["outcome"] == "stopped"
    assert scan_history.history_for(db, "plex")["deep"]["last_success"] is not None

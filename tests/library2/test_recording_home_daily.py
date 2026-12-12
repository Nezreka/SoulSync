"""The start-up recording-home pass runs at most once a day: on a 1.2M-file
library it took 10+ minutes on every restart, with repair jobs unavailable."""

import sqlite3

from core.library2 import schema


def test_ran_recently_after_done(monkeypatch):
    conn = sqlite3.connect(":memory:")
    assert schema._pass_ran_recently(conn, "recording_home", 3600) is False
    schema._pass_done(conn, "recording_home")
    assert schema._pass_ran_recently(conn, "recording_home", 3600) is True
    import time
    later = time.time() + 3601
    monkeypatch.setattr(time, "time", lambda: later)
    assert schema._pass_ran_recently(conn, "recording_home", 3600) is False


def test_an_unreadable_record_runs_the_pass():
    class _Broken:
        def execute(self, *a):
            raise sqlite3.OperationalError("disk I/O error")
    assert schema._pass_ran_recently(_Broken(), "recording_home", 3600) is False

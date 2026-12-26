"""the background library preparation's tag reads step aside for a game
like any medium job, and never hold a connection while they wait."""

from __future__ import annotations

import threading
import time

from core.background_work import governor as G
from core.background_work.governor import GAME_REASON, MEDIUM, RESUME_AFTER, Governor, Pressure
from core.library2 import post_import, tag_cache


class _Conn:
    def __init__(self, log, rows=()):
        self.log, self.rows = log, rows

    def execute(self, *a, **k):
        return self

    def fetchone(self):
        return len(self.rows), 0, len(self.rows) - 1

    def fetchall(self):
        return list(self.rows)

    def commit(self):
        pass

    def close(self):
        self.log.append("close")


class _Db:
    def __init__(self, n):
        self.log = []
        self.n = n
        self.queries = 0

    def _get_connection(self):
        if self.queries < 2:  # pending range, then its one page
            self.queries += 1
            return _Conn(self.log, [{"id": i, "path": f"/m/{i}.flac"} for i in range(self.n)])
        self.log.append("open")
        return _Conn(self.log)


def _stub_reads(monkeypatch):
    import core.library2.paths as paths
    import core.library2.validation as validation
    monkeypatch.setattr(paths, "resolve_lib2_path", lambda p, *a: p)
    monkeypatch.setattr(tag_cache, "read_tag_snapshot", lambda p: {"title": "x"})
    monkeypatch.setattr(tag_cache, "persist_tag_cache", lambda *a, **k: True)
    monkeypatch.setattr(validation, "notify_changes", lambda ids: None)


def test_the_wait_runs_before_each_file_opens_its_connection(monkeypatch):
    _stub_reads(monkeypatch)
    db = _Db(4)
    lock = threading.Lock()

    def wait():
        with lock:
            db.log.append("wait")
    counts = tag_cache.precache_tag_cache(db, None, wait=wait)
    assert counts == {"scanned": 4, "updated": 4}
    assert db.log.count("wait") == 4
    # every connection a file opened came after a wait and was closed (the
    # log interleaves across the pool's threads, so check the totals)
    assert db.log.count("open") == 4 and db.log.count("close") >= 4
    assert db.log.index("wait") < db.log.index("open")


def test_the_import_button_runs_ungated(monkeypatch):
    seen = {}
    monkeypatch.setattr(post_import, "prepare_imported_artists", lambda *a, **k: None)
    import core.library2.artist_rollup as rollup
    import core.library2.completeness as completeness
    monkeypatch.setattr(completeness, "precache_tracklists", lambda *a, **k: 0)
    monkeypatch.setattr(rollup, "refresh_artist_rollup", lambda conn: None)
    monkeypatch.setattr(tag_cache, "precache_tag_cache",
                        lambda db, cm, progress=None, wait=None: seen.setdefault("wait", wait))
    post_import.run_post_import_precache(_Db(0), None)
    assert seen["wait"] is None
    seen.clear()
    post_import.run_post_import_precache(_Db(0), None, wait=post_import._governed_wait)
    assert seen["wait"] is post_import._governed_wait


def test_the_background_preparation_passes_the_governor_gate(monkeypatch):
    seen = {}
    monkeypatch.setattr(post_import, "_set_full_pending", lambda db, pending: None)
    monkeypatch.setattr(post_import, "run_post_import_precache",
                        lambda db, cm, progress=None, wait=None: seen.setdefault("wait", wait) and {})
    t = post_import.start_background_preparation(object(), None, full=True)
    t.join(5)
    assert seen["wait"] is post_import._governed_wait


def test_a_streaming_game_holds_the_tag_reads(monkeypatch):
    clock = {"t": 1000.0}
    box = {"p": Pressure(cpu=10, games=1)}

    def sample(registered, stalled_at):
        p = box["p"]
        p.at = p.at or time.time()
        return p
    gov = Governor(sample=sample, setting=lambda k, d: "smart", clock=lambda: clock["t"])
    gov.refresh()
    monkeypatch.setattr(G, "get_governor", lambda: gov)
    monkeypatch.setattr(G, "SAMPLE_SECONDS", 0.01)
    real = gov.wait_for_room
    monkeypatch.setattr(gov, "wait_for_room", lambda job, cost: real(job, cost, poll=0.01))

    t = threading.Thread(target=post_import._governed_wait, daemon=True)
    t.start()
    time.sleep(0.1)
    assert t.is_alive(), "the tag read went on while a game streamed"
    job = gov.status()["jobs"][post_import.JOB]
    assert job["cost"] == MEDIUM and job["waiting"] == GAME_REASON
    box["p"] = Pressure(cpu=10, games=0)
    gov.refresh()
    clock["t"] += RESUME_AFTER + 1
    gov.refresh()
    t.join(2)
    assert not t.is_alive()

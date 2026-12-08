"""#2478: Cache Health's "Clean up now" answered HTTP 409.

the run route is on the library upgrade barrier, which refuses writes while
an upgrade (or one of its deferred passes) runs. clearing the metadata cache
never touches the catalogue, so that job goes through; every other job is
still held. while upgrade work runs, the job skips its heavy housekeeping."""
from types import SimpleNamespace

import pytest

from core.library2 import migration_gate

web_server = pytest.importorskip("web_server")


def _barrier(path, monkeypatch, *, upgrading=True):
    monkeypatch.setattr(migration_gate, "migration_required", lambda db: upgrading)
    with web_server.app.test_request_context(path, method="POST"):
        return web_server._hold_catalogue_jobs_during_upgrade()


def test_clean_up_now_goes_through_during_an_upgrade(monkeypatch):
    assert _barrier("/api/repair/jobs/cache_evictor/run", monkeypatch) is None


def test_every_other_job_still_waits_for_the_upgrade(monkeypatch):
    resp = _barrier("/api/repair/jobs/album_completeness/run", monkeypatch)
    assert resp is not None and resp[1] == 409


def test_the_exemption_is_only_for_running_that_job():
    assert migration_gate.run_is_catalogue_free("repair.repair_job_run", {"job_id": "cache_evictor"})
    assert not migration_gate.run_is_catalogue_free("repair.repair_job_run", {"job_id": "library_retag"})
    assert not migration_gate.run_is_catalogue_free("repair.repair_job_toggle", {"job_id": "cache_evictor"})


def test_housekeeping_waits_while_upgrade_work_runs(monkeypatch, tmp_path):
    from core import db_housekeeping
    from core.repair_jobs.cache_evictor import CacheEvictorJob

    calls = []
    monkeypatch.setattr(db_housekeeping, "prune", lambda *a, **k: calls.append("prune") or {})
    monkeypatch.setattr(db_housekeeping, "optimize", lambda *a, **k: calls.append("optimize"))
    monkeypatch.setattr(db_housekeeping, "checkpoint", lambda *a, **k: calls.append("checkpoint"))
    monkeypatch.setattr("core.library2.bootstrap.bootstrap_is_active", lambda db: False)
    db = SimpleNamespace(database_path=str(tmp_path / "x.db"),
                         _get_connection=lambda: SimpleNamespace(close=lambda: None))
    ctx = SimpleNamespace(db=db, manual=True, check_stop=lambda: False)
    job = CacheEvictorJob()
    with migration_gate.migration_activity():
        job._housekeeping(ctx, SimpleNamespace(auto_fixed=0, scanned=0))
    assert calls == []
    job._housekeeping(ctx, SimpleNamespace(auto_fixed=0, scanned=0))
    assert calls == ["prune", "optimize", "checkpoint"]


def test_who_takes_the_run():
    """not started (startup with an upgrade pending) or held for upgrade work:
    the click runs it. held by a scan or a sync: the worker takes it after"""
    from core.repair_jobs.cache_evictor import worker_cannot_take_it

    assert worker_cannot_take_it(None)
    assert worker_cannot_take_it(SimpleNamespace(running=False, _held=False, db=None))
    assert not worker_cannot_take_it(SimpleNamespace(running=True, _held=False, db=None))
    assert not worker_cannot_take_it(SimpleNamespace(running=True, _held=True, db=None))   # a scan
    with migration_gate.migration_activity():
        assert worker_cannot_take_it(SimpleNamespace(running=True, _held=True, db=None))


def test_a_direct_run_is_the_cache_only_and_never_overlaps(monkeypatch, tmp_path):
    from core import db_housekeeping
    from core.repair_jobs import cache_evictor
    from core.repair_jobs.cache_evictor import CacheEvictorJob

    calls = []
    monkeypatch.setattr(db_housekeeping, "prune", lambda *a, **k: calls.append("prune") or {})
    monkeypatch.setattr(db_housekeeping, "checkpoint", lambda *a, **k: calls.append("checkpoint"))
    db = SimpleNamespace(database_path=str(tmp_path / "x.db"),
                         _get_connection=lambda: SimpleNamespace(close=lambda: None))
    ctx = SimpleNamespace(db=db, manual=True, check_stop=lambda: False, scope={"cache_only": True})
    CacheEvictorJob()._housekeeping(ctx, SimpleNamespace(auto_fixed=0, scanned=0))
    assert calls == []
    with cache_evictor._scan_lock:                       # the worker's run is going
        assert cache_evictor.run_cleanup_now(db, metadata_cache=object()) is False


def test_clean_up_now_really_clears_the_cache_while_the_worker_is_held(tmp_path, monkeypatch):
    """the bypass alone only removed the 409: the run was queued on a worker
    held for the upgrade (or not started), so nothing was cleared. the click
    runs the cleanup itself now, and the expired rows are gone"""
    import time

    import core.metadata.cache as C
    from api import repair as repair_api
    from core.repair_jobs import cache_evictor
    from database.music_database import MusicDatabase
    from tests.test_metadata_cache_swr import _store

    db = MusicDatabase(str(tmp_path / "m.db"))
    cache = C.MetadataCache()
    monkeypatch.setattr(cache, "_get_db", lambda: db)
    monkeypatch.setattr(C, "get_metadata_cache", lambda: cache)
    _store(cache, db, "spotify", "album", "old", days_old=400)
    _store(cache, db, "spotify", "album", "fresh", days_old=1)

    def queued(*_a, **_k):
        pytest.fail("queued on a held worker")

    held = SimpleNamespace(_held=True, db=db, run_job_now=queued)
    monkeypatch.setattr(repair_api, "_repair_worker", lambda: held)
    route = getattr(repair_api.repair_job_run, "__wrapped__", repair_api.repair_job_run)
    with web_server.app.test_request_context("/api/repair/jobs/cache_evictor/run", method="POST"):
        with migration_gate.migration_activity():          # an upgrade is running
            body, status = route("cache_evictor")
            assert status == 200 and body.get_json()["direct"] is True
            end = time.time() + 10
            while cache_evictor._direct_thread.is_alive() and time.time() < end:
                time.sleep(0.05)
    with db._get_connection() as conn:
        left = {r[0] for r in conn.execute("SELECT entity_id FROM metadata_cache_entities")}
    assert left == {"fresh"}

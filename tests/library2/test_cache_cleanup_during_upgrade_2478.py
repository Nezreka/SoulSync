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

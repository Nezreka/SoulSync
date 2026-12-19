"""#2718: an overlay run can be followed, stopped and looked back on from the
Overlays page: its times, every failure with its reason, a cancel that stops
it between items, the last run kept on disk, and a retry of failed items."""

from __future__ import annotations

import threading
import time

import pytest

from core.video.overlays import service
from core.video.overlays.apply import run_apply


class _Applier:
    def __init__(self, fail_ids=(), delay=0.0, gate=None):
        self.fail_ids, self.delay, self.gate, self.seen = set(fail_ids), delay, gate, []

    def apply_item(self, kind, item_id, template, values, force=False):
        if self.gate is not None:
            self.gate.wait(5)
        time.sleep(self.delay)
        self.seen.append((kind, item_id, force))
        if item_id in self.fail_ids:
            return {"ok": False, "error": f"push refused for {item_id}"}
        return {"ok": True}

    def remove_item(self, kind, item_id):
        return {"ok": True}


def _jobs(n, kind="movie"):
    return [{"kind": kind, "item_id": i, "template": {}, "values": {}, "title": f"Title {i}"} for i in range(1, n + 1)]


def test_a_failure_carries_its_reason():
    seen = []
    res = run_apply(_Applier(fail_ids={2}), _jobs(3), on_progress=seen.append)
    assert res["failed"] == 1
    failures = [p["failure"] for p in seen if "failure" in p]
    assert failures == [{"kind": "movie", "item_id": 2, "title": "Title 2", "reason": "push refused for 2"}]


def test_a_stop_ends_the_run_between_items():
    stop = {"now": False}
    seen = []

    def progress(p):
        seen.append(p)
        if p["done"] == 2:
            stop["now"] = True

    res = run_apply(_Applier(), _jobs(5), on_progress=progress, should_stop=lambda: stop["now"])
    assert res["cancelled"] is True and res["done"] == 2
    assert len(seen) == 2


@pytest.fixture()
def fake_library(tmp_path, monkeypatch):
    """the service's run with a fake applier, and its last run kept in tmp"""
    monkeypatch.setattr("core.video.overlays.assets.default_root", lambda: tmp_path)
    applier = _Applier(fail_ids={3})

    class _Svc:
        def __init__(self, db):
            self.store = None

        def applier(self):
            return applier

        def build_jobs(self, scopes, force=False):
            return [dict(j, force=force) for j in _jobs(5)]

        def build_restore_jobs(self, scopes):
            return []

        def build_remove_jobs(self, scopes):
            return []

    monkeypatch.setattr(service, "OverlayApplyService", _Svc)
    service._JOB.update(running=False, phase="idle")
    yield applier
    service._CANCEL.set()
    for _ in range(100):
        if not service._JOB["running"]:
            break
        time.sleep(0.05)
    service._JOB.update(running=False, phase="idle")


def _wait_done():
    for _ in range(200):
        if not service._JOB["running"]:
            return
        time.sleep(0.02)
    raise AssertionError("the run never finished")


def test_a_run_keeps_its_times_failures_and_outcome_on_disk(fake_library, tmp_path):
    assert service.start(None, ["movie"]) is True
    _wait_done()
    st = service.status()
    assert st["phase"] == "done" and (st["applied"], st["failed"]) == (4, 1)
    assert st["started_at"] and st["finished_at"] >= st["started_at"]
    assert st["failures"] == [{"kind": "movie", "item_id": 3, "title": "Title 3", "reason": "push refused for 3"}]
    # a restart: memory is empty, the page still shows the last run
    service._JOB.update(running=False, phase="idle", failures=[], applied=0)
    again = service.status()
    assert again["from_last_run"] is True
    assert again["applied"] == 4 and again["failures"][0]["item_id"] == 3


def test_cancel_stops_the_run_and_says_so(fake_library):
    gate = threading.Event()
    fake_library.gate = gate
    assert service.start(None, ["movie"]) is True
    assert service.cancel() is True
    gate.set()
    _wait_done()
    st = service.status()
    assert st["phase"] == "cancelled" and st["cancelled"] is True
    assert st["done"] < 5
    # nothing to stop now
    assert service.cancel() is False


def test_a_retry_runs_only_the_failed_items_fresh(fake_library):
    assert service.start(None, ["movie"], items=[("movie", 3)]) is True
    _wait_done()
    assert fake_library.seen == [("movie", 3, True)]


def test_the_routes(fake_library, monkeypatch):
    from flask import Flask

    import api.video as video_api
    from api.video.overlays import register_routes
    from flask import Blueprint

    monkeypatch.setattr(video_api, "get_video_db", lambda: None, raising=False)
    bp = Blueprint("v", __name__)
    register_routes(bp)
    app = Flask(__name__)
    app.register_blueprint(bp, url_prefix="/api/video")
    client = app.test_client()
    assert client.post("/api/video/overlays/apply/cancel").status_code == 409
    res = client.post("/api/video/overlays/apply", json={"items": [{"kind": "movie", "item_id": 3}, {"kind": "x"}]})
    assert res.get_json()["ok"] is True
    _wait_done()
    assert fake_library.seen == [("movie", 3, True)]

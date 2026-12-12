"""#2500: with lots of transfers slskd answers slowly, and a read that timed
out came back as "no downloads". every soulseek row then had no transfer:
it sat on Connecting, counted a miss each tick, and was failed as
"disappeared" while slskd was still downloading it. a failed read is now
"unknown": the rows keep their state and their stall clock holds.
"""
from __future__ import annotations

import core.video.download_monitor as mon
import core.video.slskd_download as sd


class _DB:
    def __init__(self, rows):
        self.rows = rows
        self.updates = []

    def get_active_video_downloads(self):
        return [dict(r) for r in self.rows]

    def update_video_download(self, dl_id, **kw):
        self.updates.append((dl_id, kw))


def _row(i=1):
    return {"id": i, "kind": "movie", "title": "Heat", "status": "downloading", "source": "soulseek",
            "username": "peer1", "filename": "@@x\\Heat.mkv", "progress": 42.0}


def _reset(monkeypatch):
    monkeypatch.setattr(mon, "_slskd_blind_since", None)
    mon._misses.clear()


def test_a_slow_slskd_is_unknown_and_a_stopped_one_is_empty(monkeypatch):
    """slow (a timeout, a 5xx) is unknown: the rows wait. stopped (refused)
    or refusing us (401) is not slow: they're missed as before and fail over"""
    class _Resp:
        def __init__(self, code):
            self.status_code = code
            self.ok = code < 400
    monkeypatch.setattr(sd, "_conn", lambda: ("http://slskd", {}))

    def answers(fn):
        monkeypatch.setattr(sd.requests, "get", fn)
        return sd.list_downloads()

    def raise_(exc):
        def f(*a, **k):
            raise exc
        return f
    from http.client import RemoteDisconnected

    from urllib3.exceptions import MaxRetryError, NewConnectionError, ProtocolError
    refused = sd.requests.ConnectionError(MaxRetryError(
        None, "/api/v0/transfers/downloads",
        NewConnectionError(None, "Failed to establish a new connection: [Errno 111] Connection refused")))
    aborted = sd.requests.ConnectionError(ProtocolError(
        "Connection aborted.", RemoteDisconnected("Remote end closed connection without response")))

    # slow or busy: unknown, the rows wait
    assert answers(raise_(sd.requests.Timeout("slow"))) is None
    assert answers(lambda *a, **k: _Resp(503)) is None
    assert answers(lambda *a, **k: _Resp(429)) is None
    assert answers(raise_(aborted)) is None
    assert answers(raise_(sd.requests.ConnectionError(ConnectionResetError(104, "reset")))) is None
    # not running, or refusing us: gone, they fail over
    assert answers(raise_(refused)) == []
    assert answers(raise_(sd.requests.ConnectionError(ConnectionRefusedError(111, "refused")))) == []
    assert answers(lambda *a, **k: _Resp(401)) == []
    assert answers(lambda *a, **k: _Resp(403)) == []


def test_rows_keep_their_state_while_slskd_cant_be_read(monkeypatch):
    _reset(monkeypatch)
    db = _DB([_row()])
    seen = []
    monkeypatch.setattr(mon, "list_downloads", lambda: None)
    monkeypatch.setattr(mon, "process_download", lambda dl, *a, **k: seen.append(dl["id"]) or {"_missing": True})
    for _ in range(mon._GIVE_UP_AFTER + 2):
        mon._tick(db)
    assert seen == [], "a row was judged against a transfer list slskd never gave"
    assert mon._misses == {}, "an unreadable slskd counted as the transfer being gone"
    assert db.updates and all(set(kw) == {"progress_at"} for _i, kw in db.updates), \
        "only the stall clock moves while slskd can't be read"


def test_the_hold_ends_after_a_long_blind_spell(monkeypatch):
    _reset(monkeypatch)
    db = _DB([_row()])
    seen = []
    monkeypatch.setattr(mon, "list_downloads", lambda: None)
    monkeypatch.setattr(mon, "process_download", lambda dl, *a, **k: seen.append(dl["id"]) or {})
    mon._tick(db)
    assert seen == []
    monkeypatch.setattr(mon, "_slskd_blind_since", mon._slskd_blind_since - mon._BLIND_HOLD_SECONDS - 1)
    mon._tick(db)
    assert seen == [1], "after the hold the normal checks take the row again"


def test_a_good_read_after_a_blind_one_resumes_normally(monkeypatch):
    _reset(monkeypatch)
    db = _DB([_row()])
    answers = iter([None, [{"username": "peer1", "filename": "@@x\\Heat.mkv", "state": "InProgress",
                            "size": 100, "transferred": 60, "speed": 1000}]])
    monkeypatch.setattr(mon, "list_downloads", lambda: next(answers))
    mon._tick(db)
    db.updates.clear()
    mon._tick(db)
    assert mon._slskd_blind_since is None
    assert any(kw.get("progress") == 60.0 for _i, kw in db.updates)


def test_cancel_still_works_when_slskd_cant_be_read(monkeypatch):
    monkeypatch.setattr(sd, "_conn", lambda: ("http://slskd", {}))
    monkeypatch.setattr(sd, "list_downloads", lambda: None)
    assert sd.cancel_download("peer1", "x.mkv") == {"ok": True, "gone": True}

"""When every request thread is held, the log says by what (SeadogsBooty: the
whole ui and api hung at 2% cpu with nothing in the log)."""

import logging
import threading

import pytest

from core import request_watchdog as rw


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(rw, "_ensure_watchdog", lambda: None)
    rw._active.clear()
    yield
    rw._active.clear()


class _Closable(list):
    closed = False

    def close(self):
        self.closed = True


def _call(app, path="/", query=""):
    return app({"PATH_INFO": path, "QUERY_STRING": query, "REQUEST_METHOD": "GET"},
               lambda *a: None)


def test_a_streaming_response_holds_its_place_until_closed():
    body = _Closable([b"data"])
    app = rw.track_requests(lambda env, start: body)
    result = _call(app, "/socket.io/", "EIO=4&transport=websocket&sid=x")
    assert result is body  # the same object: gunicorn's sendfile check still holds
    assert [r["path"] for r in rw.snapshot()] == ["/socket.io/?transport=websocket"]
    result.close()
    assert body.closed and rw.snapshot() == []


def test_a_plain_list_response_is_done_at_once():
    app = rw.track_requests(lambda env, start: [b"ok"])
    _call(app, "/api/x")
    assert rw.snapshot() == []


def test_a_request_that_raises_leaves_the_list():
    def boom(env, start):
        raise RuntimeError("x")
    with pytest.raises(RuntimeError):
        _call(rw.track_requests(boom), "/api/x")
    assert rw.snapshot() == []


def test_it_reports_only_after_a_full_minute_and_then_waits(monkeypatch):
    monkeypatch.setenv("SOULSYNC_REQUEST_THREADS", "2")
    app = rw.track_requests(lambda env, start: _Closable([b""]))
    held = [_call(app, "/socket.io/", "transport=websocket") for _ in range(2)]
    said = []
    state = {"full_since": None, "reported": None}

    assert not rw.check(1000, state, said.append)          # just filled
    assert not rw.check(1030, state, said.append)          # 30s full
    assert rw.check(1061, state, said.append)              # a minute: report
    assert "2 x GET /socket.io/?transport=websocket" in said[0]
    assert "stack" in said[0]
    assert not rw.check(1100, state, said.append)          # cooldown
    held[0].close()
    assert not rw.check(1500, state, said.append)          # a thread is free again
    assert len(said) == 1


# ── #2630: the api is turned away before the last threads are taken ──────────

def _busy(monkeypatch, threads="8", hold=6):
    monkeypatch.setenv("SOULSYNC_REQUEST_THREADS", threads)
    held_app = rw.track_requests(lambda env, start: _Closable([b""]))
    return [_call(held_app, "/api/slow") for _ in range(hold)]


def _status(app, path):
    seen = {}
    body = app({"PATH_INFO": path, "QUERY_STRING": "", "REQUEST_METHOD": "GET"},
               lambda status, headers: seen.update(status=status, headers=dict(headers)))
    return seen.get("status"), seen.get("headers") or {}, body


def test_an_api_call_is_turned_away_once_only_the_reserve_is_left(monkeypatch):
    held = _busy(monkeypatch)                       # 6 of 8 taken, reserve is 2
    app = rw.track_requests(lambda env, start: start("200 OK", []) or [b"ok"])
    status, headers, body = _status(app, "/api/library/artists")
    assert status.startswith("503") and headers["Retry-After"] == "5"
    assert b'"busy"' in b"".join(body)
    assert len(rw.snapshot()) == 6                  # it never took a thread
    for h in held:
        h.close()


def test_pages_and_the_healthcheck_still_get_the_reserve(monkeypatch):
    held = _busy(monkeypatch)
    app = rw.track_requests(lambda env, start: start("200 OK", []) or [b"ok"])
    for path in ("/", "/static/app.js", "/api/startup-status"):
        assert _status(app, path)[0] == "200 OK", path
    for h in held:
        h.close()


def test_the_log_names_what_holds_the_threads(monkeypatch):
    monkeypatch.setitem(rw._shed, "logged", -1e9)
    held = _busy(monkeypatch)
    said = []
    keep = logging.Handler()
    keep.emit = lambda record: said.append(record.getMessage())
    rw.logger.addHandler(keep)
    try:
        app = rw.track_requests(lambda env, start: start("200 OK", []) or [b"ok"])
        assert _status(app, "/api/library/artists")[0].startswith("503")
    finally:
        rw.logger.removeHandler(keep)
    assert "6 of 8 request threads taken" in said[0]
    assert "6 x GET /api/slow" in said[0] and "oldest: GET /api/slow" in said[0]
    for h in held:
        h.close()


def test_a_request_whose_thread_has_ended_leaves_the_list(monkeypatch):
    """whatever kept its answer from being closed: the live server turned api
    calls away for half an hour behind forty requests that were long over"""
    monkeypatch.setenv("SOULSYNC_REQUEST_THREADS", "16")
    app = rw.track_requests(lambda env, start: _Closable([b""]))
    for _ in range(6):
        thread = threading.Thread(target=_call, args=(app, "/api/slow"))
        thread.start()
        thread.join()
    here = _call(app, "/api/slow")
    assert len(rw.snapshot()) == 7
    rw.check(1000, {"full_since": None, "reported": None}, lambda _text: None)
    assert len(rw.snapshot()) == 1                  # this thread still serves its one
    here.close()


def test_below_the_line_nothing_is_turned_away(monkeypatch):
    held = _busy(monkeypatch, hold=5)
    app = rw.track_requests(lambda env, start: start("200 OK", []) or [b"ok"])
    assert _status(app, "/api/library/artists")[0] == "200 OK"
    for h in held:
        h.close()


def test_the_reserve_grows_with_the_pool(monkeypatch):
    monkeypatch.setenv("SOULSYNC_REQUEST_THREADS", "32")
    assert rw.reserve() == 4
    monkeypatch.setenv("SOULSYNC_REQUEST_THREADS", "4")
    assert rw.reserve() == 1
    monkeypatch.setenv("SOULSYNC_REQUEST_THREADS", "2")
    assert rw.reserve() == 0 and not rw.should_shed("/api/x", 1)


# ── #2816: the heavy reads get half the api's threads, the cheap calls the rest ──

def test_heavy_reads_stop_at_their_budget_and_cheap_calls_get_through(monkeypatch):
    monkeypatch.setenv("SOULSYNC_REQUEST_THREADS", "32")
    assert rw.heavy_budget() == 14                  # (32 - 4 reserve) / 2
    held_app = rw.track_requests(lambda env, start: _Closable([b""]))
    held = [_call(held_app, "/api/player/video-catalog") for _ in range(14)]
    app = rw.track_requests(lambda env, start: start("200 OK", []) or [b"ok"])
    for heavy in ("/api/player/video-catalog", "/api/player/music-channels",
                  "/api/discover/personalized/hidden-gems", "/api/games/player/catalog",
                  "/api/video/dashboard/continue-watching"):
        assert _status(app, heavy)[0].startswith("503"), heavy
    # the player's startup path and the settings' cheap reads still get in
    for cheap in ("/api/security/oidc-only", "/api/status", "/api/profiles", "/api/auth/session",
                  "/api/player/setup", "/api/player/libraries"):
        assert _status(app, cheap)[0] == "200 OK", cheap
    held[0].close()
    assert _status(app, "/api/player/video-catalog")[0] == "200 OK"   # a slot came free
    for h in held[1:]:
        h.close()


def test_a_small_pool_still_fits_one_player_page(monkeypatch):
    monkeypatch.setenv("SOULSYNC_REQUEST_THREADS", "8")
    assert rw.heavy_budget() == 4
    monkeypatch.setenv("SOULSYNC_REQUEST_THREADS", "4")
    assert rw.heavy_budget() == 3                   # never more than the api may take


def test_only_the_heavy_reads_are_heavy():
    for cheap in ("/api/security/oidc-only", "/api/status", "/api/profiles", "/api/player/setup",
                  "/api/startup-status", "/", "/api/library/artists", "/api/discover/layout"):
        assert not rw.is_heavy(cheap), cheap


# ── requests the server sends itself ────────────────────────────────────

def _flask_app():
    from flask import Flask, jsonify
    app = Flask(__name__)

    @app.route("/api/thing")
    def thing():
        return jsonify({"ok": True})

    app.wsgi_app = rw.track_requests(app.wsgi_app)
    return app


def test_an_unclosed_test_client_response_stays_counted():
    """the trap: a test client's response is closed only when the caller
    closes it, so a counted in-process read never left the list (the
    guide's inputs took the count to the shed line, Dec 13)"""
    app = _flask_app()
    for _ in range(5):
        app.test_client().get("/api/thing")
    assert len(rw.snapshot()) == 5


def test_in_process_reads_are_not_counted():
    app = _flask_app()
    for _ in range(50):
        assert rw.in_process_client(app).get("/api/thing").status_code == 200
    assert rw.snapshot() == []


def test_in_process_reads_are_not_turned_away_when_busy(monkeypatch):
    """a busy server still answers its own reads: they hold no thread"""
    monkeypatch.setenv("SOULSYNC_REQUEST_THREADS", "8")
    app = _flask_app()
    for i in range(rw.capacity()):
        rw._active[10_000 + i] = {"path": "/x", "method": "GET", "since": 0, "thread": "t",
                                  "owner": threading.current_thread()}
    assert app.test_client().get("/api/thing").status_code == 503
    assert rw.in_process_client(app).get("/api/thing").status_code == 200


def test_server_code_sends_itself_requests_only_through_the_in_process_client():
    """every app.test_client() outside the tests goes through
    in_process_client: a plain one is counted and, unclosed, never let go"""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    files = list(root.glob("*.py"))
    for folder in ("api", "core", "database", "services", "utils"):
        files += (root / folder).rglob("*.py")
    offenders = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        if rel == "core/request_watchdog.py":
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            code = line.split("#", 1)[0]
            if ".test_client(" in code:
                offenders.append(f"{rel}:{n}")
    assert offenders == [], offenders

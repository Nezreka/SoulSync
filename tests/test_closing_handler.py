"""werkzeug skips close() on an answer whose client hung up. the request
watchdog then counted it as running for good, and what the answer held (a
segment being served, a lock) was never let go."""

import socket
import struct
import threading
import time

import pytest
from flask import Flask, Response, request
from werkzeug.serving import make_server

from core import request_watchdog as rw
from core.closing_handler import ClosingRequestHandler


@pytest.fixture
def served(monkeypatch):
    monkeypatch.setattr(rw, "_ensure_watchdog", lambda: None)
    rw._active.clear()
    app, closed, asked = Flask(__name__), [], threading.Event()

    @app.get("/api/slow")
    def slow():
        asked.set()
        time.sleep(0.2)
        answer = Response(b"x" * 200_000)
        answer.call_on_close(lambda: closed.append(1))
        return answer

    @app.post("/api/body")
    def body():
        return {"got": len(request.get_data())}

    app.wsgi_app = rw.track_requests(app.wsgi_app)
    server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=ClosingRequestHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_port, closed, asked
    server.shutdown()
    thread.join(5)
    server.server_close()
    rw._active.clear()


def _ask(port, payload):
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    sock.sendall(payload)
    return sock


def _until(true):
    end = time.monotonic() + 5
    while not true() and time.monotonic() < end:
        time.sleep(0.02)
    assert true()


def test_a_client_that_hangs_up_leaves_nothing_behind(served):
    port, closed, asked = served
    for _ in range(4):
        asked.clear()
        sock = _ask(port, b"GET /api/slow HTTP/1.1\r\nHost: x\r\n\r\n")
        assert asked.wait(5)
        # gone without a goodbye, as a browser does when the page changes
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh" if hasattr(socket, "SIO_RCVALL") else "ii", 1, 0))
        sock.close()
    _until(lambda: len(closed) == 4)
    _until(lambda: rw.snapshot() == [])


def test_the_app_still_gets_the_whole_body(served):
    port, _closed, _asked = served
    for size in (5, 0, 70_000):
        head = b"POST /api/body HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n" % size
        with _ask(port, head + b"a" * size) as sock, sock.makefile("rb") as answers:
            assert answers.read().endswith(b'{"got":%d}\n' % size)
    _until(lambda: rw.snapshot() == [])


def test_an_upload_that_breaks_off_is_an_error_for_the_app(served):
    """half a body is never taken for the whole one"""
    port, _closed, _asked = served
    sock = _ask(port, b"POST /api/body HTTP/1.1\r\nHost: x\r\nContent-Length: 1000\r\n\r\nabc")
    sock.shutdown(socket.SHUT_WR)
    with sock, sock.makefile("rb") as answers:
        assert answers.readline().split()[1] == b"400"


def test_both_servers_werkzeug_runs_use_it():
    from pathlib import Path

    from core.connect import rendezvous
    server = rendezvous._make_connect_https_server("127.0.0.1", 0, lambda *_: [], ssl_context=None)
    try:
        assert issubclass(server.RequestHandlerClass, ClosingRequestHandler)
    finally:
        server.server_close()
    direct = (Path(__file__).resolve().parent.parent / "web_server.py").read_text(encoding="utf-8")
    assert "request_handler=ClosingRequestHandler)" in direct[direct.index("socketio.run(app,"):][:200]

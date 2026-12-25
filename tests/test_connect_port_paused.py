"""A paused film on the Connect port, the way every phone and tv plays.

The port drops a client that is silent for 30 seconds. A paused player is
silent too: its stream was cut off, and a film the server converts can't go on
from the middle, so it started over when the player ran out of it.
"""

from __future__ import annotations

import http.client
import socket
import ssl
import threading
import time

import pytest

from core.closing_handler import PatientRequestHandler
from core.connect import rendezvous as RV
from core.connect.acme import CertificateStore

PIECE = b"x" * 65536
PIECES = 480  # 30 MB: more than the two ends hold between them


@pytest.fixture
def port(tmp_path, monkeypatch):
    monkeypatch.setattr(RV, "CONNECT_SOCKET_TIMEOUT", 0.4)
    store = CertificateStore(tmp_path)
    store.ensure_local_certificate("abc")
    _kind, chain = store.serving()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(chain), keyfile=str(store.key_path))

    def app(environ, start_response):
        kind = "video/mp4" if environ["PATH_INFO"] == "/film" else "text/html"
        start_response("200 OK", [("Content-Type", kind), ("Content-Length", str(len(PIECE) * PIECES))])
        return (PIECE for _ in range(PIECES))

    server = RV._make_connect_https_server("127.0.0.1", 0, app, ctx)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port
    server.shutdown()
    server.server_close()


def _played(port, path, pause):
    """how much arrives when the player stops reading for a while"""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    raw = socket.socket()
    raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
    raw.settimeout(10)
    raw.connect(("127.0.0.1", port))
    with ctx.wrap_socket(raw) as sock:
        sock.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
        answer = http.client.HTTPResponse(sock)
        answer.begin()
        got = len(answer.read(65536))
        time.sleep(pause)
        try:
            while piece := answer.read(1 << 20):
                got += len(piece)
        except (OSError, http.client.IncompleteRead) as exc:
            got += len(getattr(exc, "partial", b""))
        return got


def test_a_paused_film_goes_on_where_it_was(port):
    assert _played(port, "/film", pause=1.5) == len(PIECE) * PIECES


def test_a_page_nobody_reads_is_still_let_go(port):
    """the port is open to the internet: only what a paired device plays may wait"""
    assert _played(port, "/page", pause=1.5) < len(PIECE) * PIECES


def test_even_a_film_does_not_wait_for_ever(port, monkeypatch):
    monkeypatch.setattr(PatientRequestHandler, "patience", 0.4)
    assert _played(port, "/film", pause=1.5) < len(PIECE) * PIECES

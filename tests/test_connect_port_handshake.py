"""The Connect port's TLS handshakes: one client is never another one's problem.

A pairing on GitHub's machines lost its second connection now and then. The
first one only looks at the certificate and hangs up. That left an error in the
thread that served it, and the next connection on that thread was cut off.
"""

from __future__ import annotations

import http.client
import json
import socket
import ssl
import threading
import time

import pytest

from core.connect import rendezvous as RV
from core.connect.acme import CertificateStore


@pytest.fixture
def port(tmp_path, monkeypatch):
    """the port of a running listener with few threads"""
    monkeypatch.setenv("SOULSYNC_CONNECT_MAX_WORKERS", "4")
    store = CertificateStore(tmp_path)
    store.ensure_local_certificate("abc")
    kind, chain = store.serving()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(chain), keyfile=str(store.key_path))

    def app(_environ, start_response):
        start_response("200 OK", [("Content-Type", "application/json")])
        return [b'{"soulsync": true}']

    server = RV._make_connect_https_server("127.0.0.1", 0, app, ctx)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port
    server.shutdown()
    server.server_close()


def _tls(port):
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    return ctx.wrap_socket(socket.create_connection(("127.0.0.1", port), timeout=5))


def _ask(port, wait=0.0):
    """one request, sent ``wait`` seconds after the handshake: how it looks from
    another town"""
    with _tls(port) as sock:
        time.sleep(wait)
        sock.sendall(b"GET /hello HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        answer = http.client.HTTPResponse(sock)
        answer.begin()
        return answer.status, json.loads(answer.read())


OK = (200, {"soulsync": True})


def test_a_client_that_says_nothing_keeps_nobody_waiting(port):
    with socket.create_connection(("127.0.0.1", port), timeout=5):
        assert _ask(port) == OK


def test_one_that_hung_up_does_not_cost_the_next_its_connection(port):
    """the pairing's own two calls: look at the certificate, then ask"""
    for _ in range(12):
        _tls(port).close()
        assert _ask(port, wait=0.02) == OK


def test_a_silent_client_is_let_go(port, monkeypatch):
    monkeypatch.setattr(RV, "CONNECT_HANDSHAKE_TIMEOUT", 0.2)
    with socket.create_connection(("127.0.0.1", port), timeout=5) as silent:
        assert silent.recv(1) == b""


def test_plain_http_on_the_port_is_hung_up_on(port):
    """a scanner, or an address typed without the s"""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
        try:
            while sock.recv(4096):
                pass
        except ConnectionError:
            pass
    assert _ask(port) == OK

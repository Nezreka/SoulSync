"""asking a console whether it's awake: on windows its refusal of the other
model's probe surfaces as an error on the socket, ahead of its answer."""

from __future__ import annotations

import socket

from core.games import chiaki_protocol as CH

AWAKE = (b"HTTP/1.1 200 Ok\nhost-id:0011223344AA\nhost-type:PS5\nhost-name:PS5-672\n"
         b"host-request-port:997\ndevice-discovery-protocol-version:00030010\n")


class _Sock:
    def __init__(self, script):
        self.script = list(script)

    def setsockopt(self, *a): pass
    def settimeout(self, t): pass
    def sendto(self, data, addr): pass
    def close(self): pass

    def recvfrom(self, n):
        step = self.script.pop(0) if self.script else socket.timeout()
        if isinstance(step, Exception):
            raise step
        return step


def _found(monkeypatch, script):
    monkeypatch.setattr(CH.socket, "socket", lambda *a, **k: _Sock(script))
    return CH.discover_playstation_hosts(timeout=0.2, target="192.168.86.22")


def test_a_refused_ps4_probe_doesnt_hide_the_awake_ps5(monkeypatch):
    refused = ConnectionResetError(10054, "forcibly closed by the remote host")
    hits = _found(monkeypatch, [refused, (AWAKE, ("192.168.86.22", CH.PS5_DISCOVERY_PORT))])
    assert [(h["host"], h["status"]) for h in hits] == [("192.168.86.22", "awake")]


def test_a_socket_that_really_broke_still_ends_it(monkeypatch):
    assert _found(monkeypatch, [OSError("gone"), (AWAKE, ("192.168.86.22", CH.PS5_DISCOVERY_PORT))]) == []

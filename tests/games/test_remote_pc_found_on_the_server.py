"""Sunshine or Apollo on the SoulSync server itself: found by the scan, and
added from the web address people have open for it."""

from __future__ import annotations

import pytest

from core.games import moonlight_protocol as ML
from core.games.remote_hosts import _clean_host_str


@pytest.mark.parametrize("raw, host", [
    ("https://192.168.86.21:47990", "192.168.86.21"),
    ("https://192.168.86.21:47990/pin", "192.168.86.21"),
    ("http://gaming-pc.local", "gaming-pc.local"),
    (" 192.168.86.21 ", "192.168.86.21"),
    ("192.168.86.21:47990", "192.168.86.21"),
    ("gaming-pc:47989", "gaming-pc"),
])
def test_a_pasted_web_address_is_its_host(raw, host):
    assert _clean_host_str(raw) == host


@pytest.mark.parametrize("raw", ["", "https://", "192.168.86.21/pin", "two words"])
def test_rubbish_is_still_refused(raw):
    with pytest.raises(ValueError):
        _clean_host_str(raw)


def test_the_scan_asks_this_machine_too(monkeypatch):
    class _Quiet:
        def setsockopt(self, *a): pass
        def settimeout(self, t): pass
        def sendto(self, *a): pass
        def close(self): pass
        def recvfrom(self, n):
            raise OSError("nothing heard")
    monkeypatch.setattr(ML.socket, "socket", lambda *a, **k: _Quiet())
    monkeypatch.setattr(ML, "_own_addresses", lambda: ["192.168.86.21", "192.168.86.99"])
    monkeypatch.setattr(ML, "_answers", lambda ip, port: ip == "192.168.86.21")
    monkeypatch.setattr(ML, "probe_sunshine_host", lambda ip, http_port, timeout: {"kind": "moonlight", "host": ip, "name": "SERVER"})
    assert [h["host"] for h in ML.discover_sunshine_hosts(timeout=0.2)] == ["192.168.86.21"]

"""#2536: casting connected but nothing played.

the cast-token route built the chromecast's plain http address from a
function that never existed (core.connect.addresses._http_port), so the
import failed, the except swallowed it, and stream_url was always None: the
app cast from its own server address, the connect port's self-signed https,
which a chromecast refuses. and in docker the machine's own address is the
container bridge, which nothing on the lan reaches."""

from __future__ import annotations

import pytest

from core.connect import rendezvous
from core.player import cast_origin as CO


@pytest.fixture(autouse=True)
def no_hint(monkeypatch):
    monkeypatch.setattr(rendezvous, "_lan_hint", None)
    monkeypatch.setenv("SOULSYNC_WEB_BIND_PORT", "8008")


def _origin(**kw):
    kw.setdefault("own_ip", lambda: None)
    return CO.cast_lan_origin(**kw)


def test_the_address_the_phone_used_wins_with_its_own_port():
    """a docker port mapping (9008 on the host) shows in the Host header"""
    assert _origin(request_host="192.168.1.20", request_port=9008, request_scheme="http",
                   own_ip=lambda: "10.0.0.5") == "http://192.168.1.20:9008"


def test_no_port_over_http_is_port_80():
    assert _origin(request_host="192.168.1.20", request_scheme="http") == "http://192.168.1.20:80"


@pytest.mark.parametrize("host, scheme", [
    ("192.168.1.20", "https"),     # the connect port: its port isn't the http one
    ("soulsync.example.com", "http"),  # a name, not an ip
    ("100.101.102.103", "http"),   # tailscale: not on the cast device's network
    ("172.17.0.2", "http"),        # docker's default bridge
    ("127.0.0.1", "http"),
    ("8.8.8.8", "http"),           # not a home address
])
def test_other_request_hosts_fall_through(host, scheme):
    assert _origin(request_host=host, request_port=8443, request_scheme=scheme,
                   own_ip=lambda: "192.168.1.9") == "http://192.168.1.9:8008"


def test_the_saved_browser_hint_beats_the_machines_own_address():
    """in docker the own address is the bridge; the admin's browser reached the real one"""
    cfg = {rendezvous.LAN_HINT_KEY: "192.168.1.50"}
    assert _origin(request_host="sync.example.com", request_scheme="https",
                   config_get=lambda k, d=None: cfg.get(k, d),
                   own_ip=lambda: "192.168.1.9") == "http://192.168.1.50:8008"


def test_a_docker_bridge_own_address_is_never_used(monkeypatch):
    from core.connect import upnp
    monkeypatch.setattr(upnp, "primary_lan_ip", lambda: "172.17.0.3")
    assert CO.cast_lan_origin(request_host="x.example.com", request_scheme="https") is None


def test_a_real_own_address_is_used(monkeypatch):
    from core.connect import upnp
    monkeypatch.setattr(upnp, "primary_lan_ip", lambda: "192.168.1.9")
    monkeypatch.setattr(rendezvous, "_in_docker", lambda: False)
    assert CO.cast_lan_origin() == "http://192.168.1.9:8008"


def test_the_route_answers_a_stream_url_again(monkeypatch):
    """the real route: the address helper used to raise ImportError every time"""
    web_server = pytest.importorskip("web_server")
    from api import player_stream as PS
    with web_server.app.test_request_context("/api/player/cast-token", base_url="http://192.168.1.20:8008"):
        assert PS._cast_lan_http_origin() == "http://192.168.1.20:8008"

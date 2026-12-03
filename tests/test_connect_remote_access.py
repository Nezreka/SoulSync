"""reach from anywhere: a server behind CGNAT (or with no port open) gets
told why, plus two free ways round it. tailscale is found on this machine
and its address goes to the app under the same pinned certificate; a
cloudflare tunnel address is only saved once it proves, with this server's
own key, that it leads here; and requests that come in through a tunnel are
held to the connect port's rules."""

from __future__ import annotations

import json

import pytest

from core.connect import public_url as P
from core.connect import remote_guide as G
from core.connect import rendezvous as RV
from core.connect import tailnet as T
from core.connect.addresses import address_list, warnings
from core.connect.identity import ServerIdentity

ME = ServerIdentity(key=bytes([7] * 32).hex())
OTHER = ServerIdentity(key=bytes([8] * 32).hex())
TS_RUNNING = {"state": "running", "ips": ["100.101.102.103", "fd7a:115c:a1e0::1"],
              "dns_name": "box.tail1234.ts.net", "source": "cli", "cli": True,
              "peers": [], "peer_count": 0}


@pytest.fixture(autouse=True)
def _reset():
    T._set_for_tests(None)
    G._reset_for_tests()
    RV._reset_for_tests()
    yield
    T._set_for_tests(None)
    G._reset_for_tests()
    RV._reset_for_tests()


# ── finding tailscale ────────────────────────────────────────────────────

def test_tailscale_interface_is_found_and_a_carrier_address_is_not():
    found = T.interface_ips({
        "eth0": ["192.168.1.20", "100.70.1.2"],          # a carrier's 100.x: not tailscale
        "tailscale0": ["100.101.102.103", "fd7a:115c:a1e0::1"],
        "utun4": ["100.99.1.1", "fd7a:115c:a1e0::9"],     # mac: no name, the fd7a gives it away
    })
    assert found == ["100.101.102.103", "100.99.1.1", "fd7a:115c:a1e0::1", "fd7a:115c:a1e0::9"]


def test_status_json_is_read_without_the_account():
    raw = {"BackendState": "Running",
           "Self": {"DNSName": "box.tail1234.ts.net.", "TailscaleIPs": ["100.101.102.103", "fd7a:115c:a1e0::1"]},
           "CurrentTailnet": {"Name": "someone@example.com", "MagicDNSEnabled": True},
           "User": {"1": {"LoginName": "someone@example.com"}},
           "Peer": {"a": {"HostName": "desktop", "OS": "windows", "Online": True},
                    "b": {"HostName": "pixel", "OS": "android", "Online": False}}}
    st = T.read_status(raw)
    assert st["dns_name"] == "box.tail1234.ts.net" and st["ips"][0] == "100.101.102.103"
    assert [p["name"] for p in st["peers"]] == ["pixel", "desktop"]  # phones first
    assert "example.com" not in json.dumps(st)


@pytest.mark.parametrize("backend,want", [("Running", "running"), ("NeedsLogin", "needs_login"),
                                          ("Stopped", "stopped")])
def test_detect_states_from_the_cli(backend, want):
    out = T.detect(interfaces={}, cli="/usr/bin/tailscale",
                   run=lambda _c: {"BackendState": backend, "Self": {"TailscaleIPs": ["100.64.0.5"]}})
    assert out["state"] == want
    assert (out["ips"] == ["100.64.0.5"]) == (want == "running")


def test_detect_with_nothing_installed():
    assert T.detect(interfaces={"eth0": ["192.168.1.2"]}, cli="")["state"] == "missing"


def test_a_docker_sidecar_with_no_cli_still_counts():
    out = T.detect(interfaces={"tailscale0": ["100.64.0.9"]}, cli="")
    assert out["state"] == "running" and out["ips"] == ["100.64.0.9"] and out["source"] == "interface"


def test_tests_never_see_the_dev_machines_tailscale():
    assert T.cached()["ips"] == []


# ── the app gets the tailnet address, pinned like the rest ──────────────

def test_the_sealed_answer_carries_the_tailnet_address_after_home(monkeypatch):
    monkeypatch.setattr(RV, "_local_lan_ips", lambda: ["192.168.1.20"])
    T._set_for_tests(TS_RUNNING)
    ips = RV._lan_ips_with_hint(None)
    assert ips[0] == "192.168.1.20" and "100.101.102.103" in ips
    urls = RV.build_address_list(ME, observed_public_ip=None, lan_ips=ips, port=8443)
    dns = RV.dns_id(ME)
    # every candidate is a name under this server's own certificate
    assert urls[0] == f"https://192-168-1-20.{dns}.connect.ssync.net:8443"
    assert f"https://100-101-102-103.{dns}.connect.ssync.net:8443" in urls
    assert all(u.endswith(f".{dns}.connect.ssync.net:8443") for u in urls)


def test_the_address_list_names_the_tailnet_and_doesnt_warn_about_http():
    T._set_for_tests(TS_RUNNING)
    got = address_list({}.get, own_ips=["192.168.1.20"])
    kinds = [(a["kind"], a["url"]) for a in got]
    assert kinds[0] == ("local", "http://192.168.1.20:8008")
    assert ("tailnet", "http://box.tail1234.ts.net:8008") in kinds
    assert ("tailnet", "http://100.101.102.103:8008") in kinds
    assert warnings(got) == []


# ── proving an address is this server ────────────────────────────────────

def _resp(status, body=None, text="", headers=None):
    class R:
        status_code = status

        def json(self):
            if body is None:
                raise ValueError("no json")
            return body
    r = R()
    r.text = text
    r.headers = headers or {}
    return r


def _answering_as(identity, public_url="https://music.example.com", *, replay=None):
    def fetch(url, params=None, **_kw):
        c = replay or params["c"]
        return _resp(200, P.answer(identity, c, public_url))
    return fetch


def test_whoami_round_trip():
    body = P.answer(ME, "c" * 20, "https://music.example.com")
    assert P.verify(ME.public_key_bytes, body, "c" * 20)
    assert "lookup_id" not in body and "public_key" not in body


def test_a_lookalike_cant_pass():
    body = P.answer(OTHER, "c" * 20, "https://music.example.com")
    assert not P.verify(ME.public_key_bytes, body, "c" * 20)
    # a real signature with the address changed afterwards
    good = P.answer(ME, "c" * 20, "https://music.example.com")
    assert not P.verify(ME.public_key_bytes, {**good, "public_url": "https://evil.example"}, "c" * 20)
    # a real signature replayed for another challenge
    assert not P.verify(ME.public_key_bytes, good, "d" * 20)


def test_the_check_passes_only_for_this_server():
    ok = P.check("https://music.example.com", ME, fetch=_answering_as(ME))
    assert ok["ok"] and ok["code"] == "ok"
    other = P.check("https://music.example.com", ME, fetch=_answering_as(OTHER))
    assert not other["ok"] and other["code"] == "other_server" and OTHER.fingerprint in other["words"]
    replay = P.check("https://music.example.com", ME, fetch=_answering_as(ME, replay="x" * 20))
    assert not replay["ok"]


@pytest.mark.parametrize("resp,code", [
    (_resp(530, text="error code: 1033"), "tunnel_down"),
    (_resp(502, text="Bad gateway"), "tunnel_no_origin"),
    (_resp(403, headers={"cf-mitigated": "challenge"}), "challenge"),
    (_resp(302, headers={"Location": "https://me.cloudflareaccess.com/login"}), "blocked"),
    (_resp(200, {"hello": 1}), "not_soulsync"),
])
def test_tunnel_failures_say_what_to_fix(resp, code):
    out = P.check("https://music.example.com", ME, fetch=lambda *a, **k: resp)
    assert not out["ok"] and out["code"] == code and out["words"]


def test_plain_http_is_refused_before_anything_is_fetched():
    def boom(*a, **k):
        raise AssertionError("fetched")
    assert P.check("http://music.example.com", ME, fetch=boom)["code"] == "not_https"


def test_the_tunnels_own_header_is_believed_only_from_home():
    assert P.client_ip("127.0.0.1", {"Cf-Connecting-Ip": "203.0.113.9"}) == "203.0.113.9"
    assert P.client_ip("172.18.0.4", {"Cf-Connecting-Ip": "203.0.113.9"}) == "203.0.113.9"
    assert P.client_ip("198.51.100.1", {"Cf-Connecting-Ip": "192.168.1.2"}) == "198.51.100.1"


# ── the verdict ──────────────────────────────────────────────────────────

UPNP_OFF = {"enabled": False, "active": False, "internal_port": 8443}


def _v(**kw):
    base = dict(router={"ip": None}, public_ip=None, upnp=UPNP_OFF, probe=None,
                tailscale={"state": "missing"}, tunnel=None, remote_url="")
    base.update(kw)
    return G.verdict(**base)


def test_cgnat_is_named():
    v = _v(router={"ip": "100.72.4.5"})
    assert v["state"] == "blocked" and v["reasons"][0]["id"] == "cgnat" and "CGNAT" in v["words"]


def test_a_router_behind_a_router():
    assert _v(router={"ip": "192.168.0.2"})["reasons"][0]["id"] == "double_nat"


def test_router_address_not_the_one_the_internet_sees():
    v = _v(router={"ip": "81.2.69.160"}, public_ip="81.2.69.200")
    assert v["state"] == "blocked" and v["reasons"][0]["id"] == "cgnat"


def test_upnp_on_but_no_router_opened_it():
    v = _v(upnp={"enabled": True, "active": False, "internal_port": 8443})
    assert v["reasons"][0]["id"] == "port_closed"


def test_nothing_set_up():
    v = _v()
    # a hand-made port forward can't be seen from here: a maybe, not a no
    assert v["state"] == "unknown" and v["reasons"][0]["id"] == "upnp_off"


def test_a_phone_from_outside_is_proof():
    probe = {"hits": [{"ip": "198.51.100.7", "via": "outside", "from_home": False}]}
    assert _v(router={"ip": "100.72.4.5"}, probe=probe)["state"] == "direct"


def test_a_tailnet_hit_is_not_outside():
    probe = {"hits": [{"ip": "100.90.1.1", "via": "outside", "from_home": True}]}
    assert _v(probe=probe)["state"] != "direct"


def test_behind_cgnat_with_tailscale_reads_as_through_it():
    v = _v(router={"ip": "100.72.4.5"}, tailscale={"state": "running"})
    assert v["state"] == "via" and v["title"] == "Yes, through Tailscale" and "CGNAT" in v["words"]


def test_a_checked_tunnel_reads_as_through_it():
    v = _v(router={"ip": "100.72.4.5"}, tunnel={"ok": True}, remote_url="https://m.example.com")
    assert v["state"] == "via" and "Cloudflare" in v["title"]


def test_upnp_open_on_a_public_router_says_probably():
    v = _v(router={"ip": "81.2.69.160"}, public_ip="81.2.69.160",
           upnp={"enabled": True, "active": True, "external_port": 8443, "internal_port": 8443})
    assert v["state"] == "unknown" and v["title"].startswith("Probably")


def test_wan_kinds():
    assert G.wan_kind("100.64.0.1") == "cgnat"
    assert G.wan_kind("10.0.0.1") == "private"
    assert G.wan_kind("8.8.8.8") == "public"
    assert G.wan_kind("") == "unknown"

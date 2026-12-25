"""Tests for Phase 1 game & remote streaming hardening.

Covers:
- P0: /telemetry and /idle-check authorization gates, real DB bitrate/GPU
  stats, unified 'soulsync-input' DataChannel label.
- P1: Bounded Connect HTTPS server, server-side remote video bitrate cap,
  multi-URL + RFC 5766 HMAC-SHA1 ephemeral TURN credentials, LAN STUN skip,
  hostname ICE advertise resolution (Tailscale/WAN/LAN), Cloudflare Tunnel
  UDP diagnostic hint, WAN cold-start signaling, and UPnP UDP port forwarding.
- P2: Lightweight /ping preflight RTT probe and /watch/rtc ICE trickle.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time

import pytest

import api.games.sessions as sessions_api
from core.connect import rendezvous as RV
from core.connect import upnp as U
from core.games import stream_network as SN
from core.games.settings import KEY_STREAM_UDP_PORTS, KEY_TURN_SECRET, KEY_TURN_URL
from core.player import auto_quality as AQ
from core.player import hwaccel as HW
from tests.games.test_games_session_control import _app, _session


# ── P0: auth guards, DB stats, DataChannel label ─────────────────────────────


def test_telemetry_and_idle_check_enforce_ownership(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "s-auth", host=7)

    # A random watcher (profile 9) is blocked from both telemetry and idle-check.
    who["profile"] = 9
    who["admin"] = False
    res_tel = client.post("/api/games/sessions/s-auth/telemetry", json={"rtt_ms": 15.0})
    assert res_tel.status_code == 403
    assert res_tel.get_json()["code"] == "not_your_session"

    res_idle = client.post("/api/games/sessions/s-auth/idle-check", json={"idle_seconds": 999})
    assert res_idle.status_code == 403
    assert res_idle.get_json()["code"] == "not_your_session"

    # The host (profile 7) is allowed on both.
    who["profile"] = 7
    assert client.post("/api/games/sessions/s-auth/telemetry", json={"rtt_ms": 12.0}).status_code == 200
    assert client.post("/api/games/sessions/s-auth/idle-check", json={"idle_seconds": 5}).status_code == 200


def test_telemetry_updates_db_bitrate_and_gpu_and_dc_label(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "s-stats", host=7)
    who["profile"] = 7
    who["admin"] = False

    cfg = client.get("/api/games/sessions/s-stats/webrtc/ice-config")
    assert cfg.status_code == 200
    assert cfg.get_json()["webrtc"]["data_channel"]["label"] == "soulsync-input"

    # Live host_stats with libx264 -> gpu_encode_pct = 0.0 and real bitrate persisted.
    monkeypatch.setattr(
        lib.sessions,
        "host_stats",
        lambda sid: {"encoder": "libx264", "bitrate_kbps": 6400, "emu_fps": 60.0, "target_fps": 60.0},
    )
    lib.sessions.update_telemetry("s-stats", {"rtt_ms": 18.0})
    sess = lib.sessions.get_session("s-stats")
    assert sess["bitrate_kbps"] == 6400
    assert sess["gpu_encode_pct"] == 0.0

    # NVENC: the share of its time the video chip spends (4.5 ms of encoding
    # and scaling less 0.5 of scaling, 60 times a second), and the CPU's as measured.
    monkeypatch.setattr(
        lib.sessions,
        "host_stats",
        lambda sid: {"encoder": "h264_nvenc", "bitrate_kbps": 14500, "emu_fps": 60.0, "target_fps": 60.0,
                     "sent_fps": 60.0, "encode_ms": 4.5, "scale_ms": 0.5, "cpu_pct": 3.5},
    )
    lib.sessions.update_telemetry("s-stats", {"rtt_ms": 8.0})
    sess = lib.sessions.get_session("s-stats")
    assert sess["bitrate_kbps"] == 14500
    assert sess["gpu_encode_pct"] == 24.0
    assert sess["cpu_cost_pct"] == 3.5
    # an answer without them leaves the last ones
    monkeypatch.setattr(lib.sessions, "host_stats", lambda sid: {"encoder": "h264_nvenc"})
    lib.sessions.update_telemetry("s-stats", {"rtt_ms": 8.0})
    sess = lib.sessions.get_session("s-stats")
    assert (sess["bitrate_kbps"], sess["gpu_encode_pct"], sess["cpu_cost_pct"]) == (14500, 24.0, 3.5)


# ── P1: TURN multi-URL + HMAC ephemeral credentials + LAN STUN skip ──────────


def test_ice_servers_ephemeral_turn_and_lan_stun_skip(tmp_path, monkeypatch):
    _, lib, _, _ = _app(tmp_path, monkeypatch)

    # Default with no TURN: WAN gets Google STUN; LAN skips external STUN.
    wan_default = lib.settings.ice_servers(client_is_lan=False)
    assert any("stun.l.google.com" in str(e.get("urls")) for e in wan_default)
    assert lib.settings.ice_servers(client_is_lan=True) == []

    # Multi-URL TURN + coturn shared secret mints RFC 5766 HMAC-SHA1 credentials.
    lib.settings.update({
        KEY_TURN_URL: "turn:turn1.example.com:3478, turns:turn2.example.com:5349?transport=tcp",
        KEY_TURN_SECRET: "super-secret-key",
    })
    summary = lib.settings.play_settings()
    assert summary["turn_secret_configured"] is True
    assert "super-secret-key" not in str(summary)

    now = int(time.time())
    ice = lib.settings.ice_servers(client_is_lan=False, ttl_seconds=1800)
    turn_entries = [e for e in ice if "turn" in str(e.get("urls"))]
    assert len(turn_entries) == 1
    urls = turn_entries[0]["urls"]
    assert urls == ["turn:turn1.example.com:3478", "turns:turn2.example.com:5349?transport=tcp"]

    username = turn_entries[0]["username"]
    credential = turn_entries[0]["credential"]
    ts_str, tag = username.split(":", 1)
    assert tag == "soulsync"
    assert now + 1700 <= int(ts_str) <= now + 1900
    expected = base64.b64encode(
        hmac.new(b"super-secret-key", username.encode("utf-8"), hashlib.sha1).digest()
    ).decode("ascii")
    assert credential == expected


# ── P1: WAN NAT advertise address resolution & Cloudflare diagnostic hint ────


def test_resolve_advertise_address_handles_hostnames(monkeypatch):
    monkeypatch.setattr("core.connect.tailnet.hint_ips", lambda: ["100.64.10.5"])
    monkeypatch.setattr(RV, "_best_public_ip", lambda observed=None: "203.0.113.42")
    monkeypatch.setattr(U, "primary_lan_ip", lambda: "192.168.1.50")

    # 1. Explicit advertise address wins over everything.
    assert SN.resolve_advertise_address("198.51.100.9", "foo.ts.net", client_ip="100.64.10.2") == "198.51.100.9"
    # 2. Direct IPv4 Host header is preserved.
    assert SN.resolve_advertise_address("", "192.168.1.99:8008", client_ip="192.168.1.20") == "192.168.1.99"
    # 3. Tailscale hostname / tailnet client resolves server's Tailscale IPv4.
    assert SN.resolve_advertise_address("", "nas.tail123.ts.net", client_ip="100.64.10.2") == "100.64.10.5"
    # 4. WAN hostname (Connect / custom domain) resolves observed public IPv4.
    assert SN.resolve_advertise_address("", "abc.connect.ssync.net:8443", client_ip="203.0.113.99") == "203.0.113.42"
    # 5. Local mDNS hostname resolves server's non-Docker LAN IPv4.
    assert SN.resolve_advertise_address("", "soulsync.local:8008", client_ip="192.168.1.25") == "192.168.1.50"


def test_cloudflare_game_hint_and_wan_offer_flag(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "s-wan", host=7)
    who["profile"] = 7

    sample_sdp = (
        "v=0\r\n"
        "a=candidate:1 1 udp 2122260223 172.17.0.2 50001 typ host\r\n"
    )
    # Via Cloudflare with no TURN and no UDP ports -> explicit Cloudflare hint.
    ans = lib.sessions.reachable_answer(
        {"ok": True, "sdp": sample_sdp},
        client_address="",
        host_header="play.example.com",
        client_ip="203.0.113.7",
        via_cloudflare=True,
    )
    assert ans["network_hint"] == SN.CLOUDFLARE_GAME_HINT

    # Once TURN is configured, Cloudflare hint is no longer shown.
    lib.settings.update({KEY_TURN_URL: "turn:turn.example.com:3478", KEY_TURN_SECRET: "k"})
    ans_turn = lib.sessions.reachable_answer(
        {"ok": True, "sdp": sample_sdp},
        client_address="",
        host_header="play.example.com",
        client_ip="203.0.113.7",
        via_cloudflare=True,
    )
    assert ans_turn.get("network_hint") != SN.CLOUDFLARE_GAME_HINT

    # WAN offer forwards wan=True to host RPC; LAN offer omits it.
    seen_calls = []

    class _FakeHost:
        is_native = True
        player_rtc = True
        has_stopped = False

        def encode_config(self):
            return None

        def negotiate_webrtc_offer(self, sdp, sdp_type="offer", **kwargs):
            seen_calls.append(kwargs)
            return {"ok": True, "sdp": sample_sdp, "type": "answer"}

    lib.sessions._hosts["s-wan"] = _FakeHost()
    lib.sessions.negotiate_webrtc_offer("s-wan", sdp="v=0\r\n", client_ip="203.0.113.9")
    assert seen_calls[-1].get("wan") is True

    lib.sessions.negotiate_webrtc_offer("s-wan", sdp="v=0\r\n", client_ip="192.168.1.44")
    assert "wan" not in seen_calls[-1]


# ── P1: UPnP UDP port-range mapping & Connect HTTPS bounded server ───────────


def test_upnp_maps_and_cleans_udp_port_range(monkeypatch):
    added = []
    deleted = []

    monkeypatch.setattr(U, "primary_lan_ip", lambda: "192.168.1.10")
    monkeypatch.setattr(U, "_ssdp_discover", lambda local_ip, timeout=2.0: [("192.168.1.1", "http://192.168.1.1/root.xml")])
    monkeypatch.setattr(
        U,
        "_find_upnp_control",
        lambda desc_url, timeout=2.0: ("http://192.168.1.1/ctl", "urn:schemas-upnp-org:service:WANIPConnection:1"),
    )
    monkeypatch.setattr(U, "_upnp_get_external_ip", lambda c, s, timeout=2.0: "203.0.113.10")

    def fake_add(ctrl, svc, *, external_port, internal_port, internal_ip, lease_seconds, description="", protocol="TCP", timeout=2.0):
        added.append((protocol, external_port, internal_port))
        return True

    def fake_del(ctrl, svc, external_port, protocol="TCP", timeout=2.0):
        deleted.append((protocol, external_port))

    monkeypatch.setattr(U, "_upnp_add_mapping", fake_add)
    monkeypatch.setattr(U, "_upnp_delete_mapping", fake_del)

    mapper = U.UpnpPortMapper(8443, udp_range_provider=lambda: (50000, 50003))
    m = mapper.map_once()
    assert m is not None
    assert mapper.udp_ports == [50000, 50001, 50002, 50003]
    assert ("TCP", 8443, 8443) in added
    for p in range(50000, 50004):
        assert ("UDP", p, p) in added

    mapper.stop()
    for p in range(50000, 50004):
        assert ("UDP", p) in deleted
    assert ("TCP", 8443) in deleted


def test_upnp_stops_udp_loop_on_first_refusal(monkeypatch):
    udp_attempts = []

    monkeypatch.setattr(U, "primary_lan_ip", lambda: "192.168.1.10")
    monkeypatch.setattr(U, "_ssdp_discover", lambda local_ip, timeout=2.0: [("192.168.1.1", "http://192.168.1.1/root.xml")])
    monkeypatch.setattr(
        U,
        "_find_upnp_control",
        lambda desc_url, timeout=2.0: ("http://192.168.1.1/ctl", "urn:schemas-upnp-org:service:WANIPConnection:1"),
    )
    monkeypatch.setattr(U, "_upnp_get_external_ip", lambda c, s, timeout=2.0: "203.0.113.10")

    def fake_add(ctrl, svc, *, external_port, internal_port, internal_ip, lease_seconds, description="", protocol="TCP", timeout=2.0):
        if protocol == "UDP":
            udp_attempts.append(external_port)
            return False
        return True

    monkeypatch.setattr(U, "_upnp_add_mapping", fake_add)
    mapper = U.UpnpPortMapper(8443, udp_range_provider=lambda: (50000, 50019))
    assert mapper.map_once() is not None
    # Refused on the very first UDP port: never burns 20 sequential SOAP calls.
    assert udp_attempts == [50000]
    assert mapper.udp_ports == []


def test_ipv6_same_slash64_treated_as_lan(monkeypatch):
    import ipaddress

    monkeypatch.setattr(SN, "_local_ipv6_prefixes", lambda: (ipaddress.IPv6Network("2001:db8:abcd:1::/64"),))
    assert SN.is_lan_client("2001:db8:abcd:1::42") is True
    assert SN.is_lan_client("2001:db8:abcd:2::42") is False
    assert SN.is_lan_client("2001:db8:abcd:1::42", via_cloudflare=True) is False


def test_bounded_connect_https_server_sheds_when_saturated():
    from flask import Flask

    app = Flask("connect_test")
    srv = RV._make_connect_https_server("127.0.0.1", 0, app, ssl_context=None)
    try:
        # Exhaust every inflight permit to verify immediate shedding.
        acquired = 0
        while srv._inflight.acquire(blocking=False):
            acquired += 1
        assert acquired >= RV.CONNECT_MAX_WORKERS

        dropped = []
        srv.shutdown_request = lambda req: dropped.append(req)
        srv.process_request("dummy_sock", ("127.0.0.1", 12345))
        assert dropped == ["dummy_sock"]

        for _ in range(acquired):
            srv._inflight.release()
    finally:
        srv.server_close()


# ── P1: Server-side remote video bitrate cap ─────────────────────────────────


def test_remote_bitrate_cap_setting_and_auto_quality(monkeypatch):
    stored = {}

    class _Cfg:
        def get(self, key, default=None):
            return stored.get(key, default)

        def set(self, key, value):
            stored[key] = value

    import core.settings as cs

    monkeypatch.setattr(cs, "config_manager", _Cfg())
    assert HW.remote_cap_kbps() is None

    saved = HW.save_settings({"remote_bitrate_mbps": 6.5})
    assert saved["remote_bitrate_mbps"] == 6.5
    assert HW.remote_cap_kbps() == 6500

    # Auto quality honours remote_cap_kbps even when measured client kbps is much higher.
    caps = AQ.Caps(max_height=2160, kbps=50000, codecs={"h264"}, remote_cap_kbps=4000)
    assert AQ.target_height(caps) <= 720

    # Manual-cap / remote detection helpers in api.player_stream.
    from flask import Flask
    import api.player_stream as PS

    app = Flask("remote_cap_test")
    with app.test_request_context("/", environ_base={"REMOTE_ADDR": "192.168.1.25"}):
        assert PS._is_remote_request() is False
    with app.test_request_context("/", environ_base={"REMOTE_ADDR": "127.0.0.1"}, headers={"Cf-Ray": "abc"}):
        assert PS._is_remote_request() is True
    with app.test_request_context("/", environ_base={"REMOTE_ADDR": "100.64.5.12"}):
        assert PS._is_remote_request() is True
    with app.test_request_context("/", environ_base={"REMOTE_ADDR": "203.0.113.50"}):
        assert PS._is_remote_request() is True


# ── P2: Preflight /ping and /watch/rtc ICE trickle ───────────────────────────


def test_ping_and_watch_rtc_ice_trickle(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "s-watch", host=7)

    # /ping succeeds for an allowed watcher with Cache-Control: no-store.
    who["profile"] = 9
    who["admin"] = False
    monkeypatch.setattr(sessions_api, "_watch_rating_ok", lambda lib_, sess: True)
    res_ping = client.get("/api/games/sessions/s-watch/ping")
    assert res_ping.status_code == 200
    assert res_ping.get_json() == {"ok": True}
    assert res_ping.headers.get("Cache-Control") == "no-store"

    # /ping respects watch_denied.
    monkeypatch.setattr(lib.sessions, "get_permissions", lambda pid: {"can_watch": False})
    assert client.get("/api/games/sessions/s-watch/ping").status_code == 403

    # /watch/rtc action="ice" forwards trickled candidates to the native host.
    monkeypatch.setattr(
        lib.sessions,
        "get_permissions",
        lambda pid: {"can_watch": True, "can_request_control": False, "can_join_coop": False},
    )
    rpcs = []

    class _FakeWatchHost:
        is_native = True
        watch_rtc = True
        has_stopped = False

        def encode_config(self):
            return None

        def send_rpc(self, cmd, **kwargs):
            rpcs.append((cmd, kwargs))
            return {"ok": True}

        def set_watchers(self, n):
            pass

    lib.sessions._hosts["s-watch"] = _FakeWatchHost()
    tok = "a" * 32

    # Not yet joined as a WebRTC viewer -> 403.
    res_unjoined = client.post(
        "/api/games/sessions/s-watch/watch/rtc",
        json={"action": "ice", "token": tok, "candidate": "candidate:1 1 udp 1 1.2.3.4 5000 typ srflx", "sdpMid": "0"},
    )
    assert res_unjoined.status_code == 403

    # Join with prefer_rtc=True, then trickle ICE -> forwarded to watch_rtc RPC.
    join = client.post("/api/games/sessions/s-watch/watch/join", json={"prefer_rtc": True})
    assert join.status_code == 200
    rpcs.clear()
    res_ice = client.post(
        "/api/games/sessions/s-watch/watch/rtc",
        json={"action": "ice", "token": tok, "candidate": "candidate:1 1 udp 1 1.2.3.4 5000 typ srflx", "sdpMid": "0"},
    )
    assert res_ice.status_code == 200
    assert rpcs == [
        ("watch_rtc", {
            "viewer": f"9:{tok}",
            "action": "ice",
            "candidate": "candidate:1 1 udp 1 1.2.3.4 5000 typ srflx",
            "mid": "0",
        })
    ]

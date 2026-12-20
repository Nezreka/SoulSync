"""Tests for combined one-click PC/Steam (Moonlight/Sunshine) + PS5/PS4 (Chiaki) bridges.

Covers:
- One-click SHA-256 verified remote bridge installer (core/games/bridge_install.py)
- Moonlight/Sunshine RSA+AES Gen-7 5-step pairing, applist, launch, cancel, WoL
- Chiaki/PS5/PS4 PSN Account ID normalization, discovery parsing, AES-CBC RP-Regist
  pairing over a real local TCP socket, and standby UDP WAKEUP packet
- Strict admin-only enforcement on all setup/host/launch/driver routes
- Watch-only spectator support (no DataChannel, no co-op, no handoff) + secret isolation
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import socket
import ssl
import struct
import threading
import zipfile

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from core.games import bridge_install as BI
from core.games import chiaki_protocol as CH
from core.games import moonlight_protocol as ML
from tests.games.test_games_session_control import _app


# ── 1. One-click remote bridge binary installer ──────────────────────────────


def test_bridge_install_fingerprint_and_verified_install(tmp_path, monkeypatch):
    # LF vs CRLF produces identical fingerprint; content change flips it.
    for tag, nl in (("lf", b"\n"), ("crlf", b"\r\n")):
        root = tmp_path / tag
        for rel in BI.SOURCE_FILES:
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"line1" + nl + b"line2" + nl)
    assert BI.source_fingerprint(tmp_path / "lf") == BI.source_fingerprint(tmp_path / "crlf")
    (tmp_path / "lf" / BI.SOURCE_FILES[0]).write_bytes(b"changed\n")
    assert BI.source_fingerprint(tmp_path / "lf") != BI.source_fingerprint(tmp_path / "crlf")

    fp = BI.source_fingerprint()
    assert BI.release_tag(fp) == f"remote-bridge-{fp}"

    # Build a valid zip archive containing the binary and install with checksum verification.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(BI.binary_name(), b"fake-bridge-binary")
    blob = buf.getvalue()
    digest = hashlib.sha256(blob).hexdigest()

    dest = tmp_path / "installed_bridge"
    monkeypatch.setattr(BI, "install_dir", lambda: dest)
    monkeypatch.setattr(BI, "probe_caps", lambda exe=None: {"webrtc": True, "moonlight": True, "chiaki": True})

    def fake_fetch(url: str) -> bytes:
        return f"{digest}  {BI.asset_name()}\n".encode() if url.endswith(".sha256") else blob

    st = BI.install(fetch=fake_fetch, dest=dest)
    assert st["installed"] is True
    assert st["outdated"] is False
    assert st["caps"] == {"webrtc": True, "moonlight": True, "chiaki": True}
    assert (dest / "FINGERPRINT").read_text(encoding="ascii").strip() == fp

    # Bad checksum is rejected cleanly.
    with pytest.raises(BI.BridgeInstallError, match="Checksum mismatch"):
        BI.install(
            fetch=lambda u: (f"{'0' * 64}  x.zip\n".encode() if u.endswith(".sha256") else blob),
            dest=tmp_path / "bad_sha",
        )

    # Path traversal inside zip is rejected.
    evil = io.BytesIO()
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../escape.exe", b"nope")
    evil_blob = evil.getvalue()
    evil_sha = hashlib.sha256(evil_blob).hexdigest()
    with pytest.raises(BI.BridgeInstallError, match="Unsafe path"):
        BI.install(
            fetch=lambda u: (f"{evil_sha}  x.zip\n".encode() if u.endswith(".sha256") else evil_blob),
            dest=tmp_path / "evil",
        )


# ── 2. Moonlight / Sunshine real-crypto 5-step pairing + control ─────────────


def test_moonlight_full_pairing_handshake_and_applist(monkeypatch):
    server_ident = ML.generate_client_identity()
    server_cert = x509.load_pem_x509_certificate(server_ident["cert_pem"].encode("ascii"))
    server_fp = server_cert.fingerprint(hashes.SHA256()).hex().lower()
    server_key = serialization.load_pem_private_key(server_ident["key_pem"].encode("ascii"), password=None)
    pin = "4829"
    state = {"pinned_fps": []}

    class _Resp:
        def __init__(self, text: str):
            self.text = text

        def raise_for_status(self):
            pass

    def fake_get(url, params=None, cert=None, verify=False, timeout=5.0):
        params = params or {}
        if url.endswith("/serverinfo"):
            return _Resp(
                '<root status_code="200"><hostname>GamingPC</hostname><HttpsPort>47984</HttpsPort>'
                '<mac>AA:BB:CC:DD:EE:FF</mac><PairStatus>1</PairStatus><gputype>RTX 4080</gputype>'
                '<appversion>7.1.431.0</appversion><GfeVersion>3.28.0.100</GfeVersion>'
                '<ServerCodecModeSupport>257</ServerCodecModeSupport></root>'
            )
        if url.endswith("/applist"):
            assert cert is not None
            return _Resp(
                '<root status_code="200">'
                '<App><ID>101</ID><AppTitle>Steam Big Picture</AppTitle><IsHdrSupported>1</IsHdrSupported></App>'
                '<App><ID>102</ID><AppTitle>Desktop</AppTitle><IsHdrSupported>0</IsHdrSupported></App>'
                '</root>'
            )
        if url.endswith("/launch"):
            assert cert is not None
            assert params["appid"] == "101"
            return _Resp('<root status_code="200"><sessionUrl0>rtsp://192.168.1.50:48010</sessionUrl0></root>')
        if url.endswith("/cancel"):
            return _Resp('<root status_code="200"><cancel>1</cancel></root>')
        if url.endswith("/pair"):
            if params.get("phrase") == "getservercert":
                salt = bytes.fromhex(params["salt"])
                state["aes_key"] = hashlib.sha256(salt + pin.encode("ascii")).digest()[:16]
                client_pem = bytes.fromhex(params["clientcert"])
                state["client_cert"] = x509.load_pem_x509_certificate(client_pem)
                return _Resp(
                    f'<root status_code="200"><paired>1</paired>'
                    f'<plaincert>{server_ident["cert_pem"].encode("ascii").hex()}</plaincert></root>'
                )
            if "clientchallenge" in params:
                client_ch = ML._aes_ecb_decrypt(state["aes_key"], bytes.fromhex(params["clientchallenge"]))[:16]
                state["server_secret"] = os.urandom(16)
                state["server_challenge"] = os.urandom(16)
                srv_hash = hashlib.sha256(client_ch + server_cert.signature + state["server_secret"]).digest()
                enc = ML._aes_ecb_encrypt(state["aes_key"], srv_hash + state["server_challenge"])
                return _Resp(f'<root status_code="200"><paired>1</paired><challengeresponse>{enc.hex()}</challengeresponse></root>')
            if "serverchallengeresp" in params:
                sig = server_key.sign(state["server_secret"], padding.PKCS1v15(), hashes.SHA256())
                return _Resp(
                    f'<root status_code="200"><paired>1</paired>'
                    f'<pairingsecret>{(state["server_secret"] + sig).hex()}</pairingsecret></root>'
                )
            if "clientpairingsecret" in params:
                return _Resp('<root status_code="200"><paired>1</paired></root>')
            if params.get("phrase") == "pairchallenge":
                assert cert is not None
                return _Resp('<root status_code="200"><paired>1</paired></root>')
        raise AssertionError(f"Unexpected URL {url} params={params}")

    class _FakeSession:
        def mount(self, prefix, adapter):
            assert prefix == "https://"
            assert isinstance(adapter, ML._PinnedCertAdapter)
            state["pinned_fps"].append(adapter._fp)

        def get(self, url, params=None, cert=None, verify=False, timeout=5.0):
            return fake_get(url, params=params, cert=cert, verify=verify, timeout=timeout)

        def close(self):
            pass

    monkeypatch.setattr(ML.requests, "get", fake_get)
    monkeypatch.setattr(ML.requests, "Session", _FakeSession)

    paired = ML.pair_sunshine_host("192.168.1.50", pin)
    assert paired["paired"] is True
    assert paired["server_cert_sha256"] == server_fp
    assert paired["server_info"]["name"] == "GamingPC"
    assert paired["server_info"]["mac_address"] == "AA:BB:CC:DD:EE:FF"
    assert paired["server_info"]["app_version"] == "7.1.431.0"
    assert paired["server_info"]["gfe_version"] == "3.28.0.100"
    assert paired["server_info"]["server_codec_mode_support"] == 257

    # Missing TLS pin is refused (never falls back to unpinned verify=False).
    with pytest.raises(ML.MoonlightError, match="pin"):
        ML.fetch_applist("192.168.1.50", paired["identity"])

    apps = ML.fetch_applist("192.168.1.50", paired["identity"], pinned_cert_sha256=server_fp)
    assert [a["title"] for a in apps] == ["Steam Big Picture", "Desktop"]
    assert apps[0]["hdr_supported"] is True

    launched = ML.launch_app("192.168.1.50", paired["identity"], "101", pinned_cert_sha256=server_fp)
    assert launched["session_url"] == "rtsp://192.168.1.50:48010"
    assert len(bytes.fromhex(launched["rikey"])) == 16
    assert ML.cancel_app("192.168.1.50", paired["identity"], pinned_cert_sha256=server_fp) is True
    # Every HTTPS request (pairchallenge, applist, launch, cancel) mounted the pinned cert adapter!
    assert len(state["pinned_fps"]) == 4
    assert set(state["pinned_fps"]) == {server_fp}

    # Invalid PIN / MAC are rejected cleanly.
    with pytest.raises(ML.MoonlightError):
        ML.pair_sunshine_host("192.168.1.50", "12")
    with pytest.raises(ML.MoonlightError):
        ML.send_wol("not-a-mac")


def test_moonlight_tls_certificate_pinning_real_socket(tmp_path):
    """Real loopback TLS socket: matching SHA-256 pin passes; wrong cert (MITM) is rejected."""
    ident = ML.generate_client_identity()
    fp = ML.cert_sha256_fingerprint(ident["cert_pem"])
    cert_file = tmp_path / "srv.pem"
    key_file = tmp_path / "srv.key"
    cert_file.write_text(ident["cert_pem"], encoding="ascii")
    key_file.write_text(ident["key_pem"], encoding="ascii")

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(cert_file), str(key_file))
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]

    def serve_two():
        body = b'<root status_code="200"><ok>1</ok></root>'
        resp = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
        for _ in range(2):
            try:
                conn, _ = srv.accept()
            except OSError:
                break
            try:
                with ctx.wrap_socket(conn, server_side=True) as tls:
                    tls.recv(2048)
                    tls.sendall(resp)
            except Exception:
                pass
        srv.close()

    t = threading.Thread(target=serve_two, daemon=True)
    t.start()
    try:
        root = ML._http_get(f"https://127.0.0.1:{port}/applist", pinned_fingerprint=fp, timeout=3.0)
        assert ML._xml_text(root, "ok") == "1"
        with pytest.raises(ML.MoonlightError):
            ML._http_get(f"https://127.0.0.1:{port}/applist", pinned_fingerprint="00" * 32, timeout=3.0)
    finally:
        srv.close()
        t.join(timeout=3.0)


# ── 3. Chiaki / PS5 & PS4 protocol tests ─────────────────────────────────────


def test_chiaki_psn_account_id_discovery_pairing_and_wakeup(monkeypatch):
    # Decimal uint64 -> 8-byte little-endian base64, and round-trip validation.
    b64 = CH.normalize_psn_account_id("1234567890123456789")
    assert len(base64.b64decode(b64)) == 8
    assert struct.unpack("<Q", base64.b64decode(b64))[0] == 1234567890123456789
    assert CH.normalize_psn_account_id(b64) == b64
    with pytest.raises(CH.ChiakiError):
        CH.normalize_psn_account_id("short")

    # Discovery response parsing (PS5 standby 620 + PS4 awake 200).
    ps5_raw = (
        b"HTTP/1.1 620 Server Standby\n"
        b"host-id:ABCDEF123456\n"
        b"host-type:PS5\n"
        b"host-name:Living Room PS5\n"
        b"system-version:09000001\n"
    )
    parsed = CH._parse_discovery_response(ps5_raw, "192.168.1.77", "PS5")
    assert parsed is not None
    assert parsed["host_type"] == "PS5"
    assert parsed["status"] == "standby"
    assert parsed["name"] == "Living Room PS5"

    # Real local TCP RP-Regist pairing handshake against a mock PS5 socket!
    pin = "12345678"
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def serve_once():
        conn, _ = srv.accept()
        with conn:
            data = conn.recv(8192)
            sep = data.find(b"\r\n\r\n")
            body = data[sep + 4 :]
            amb = body[0:16]
            enc_req = body[480:]
            key, iv, _ = CH.derive_regist_key_iv(pin, is_ps5=True, nonce=amb)
            plain_req = CH._aes_cbc_decrypt(key, iv, enc_req).decode("utf-8")
            assert f"Np-AccountId: {b64}" in plain_req
            resp_plain = (
                "RP-Key: 00112233445566778899aabbccddeeff\r\n"
                "RP-RegistKey: 01020304\r\n"
                "Host-Id: ABCDEF123456\r\n"
                "Host-Name: Living Room PS5\r\n"
                "PS5-Mac: 11:22:33:44:55:66\r\n"
            ).encode("utf-8")
            enc_resp = CH._aes_cbc_encrypt(key, iv, resp_plain)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(enc_resp)).encode() + b"\r\n\r\n" + enc_resp)
        srv.close()

    t = threading.Thread(target=serve_once, daemon=True)
    t.start()
    paired = CH.pair_playstation_host("127.0.0.1", pin, b64, is_ps5=True, port=port, timeout=5.0)
    t.join(timeout=5.0)
    assert paired["paired"] is True
    assert paired["rp_key"] == "00112233445566778899aabbccddeeff"
    assert paired["regist_key"] == "01020304"
    assert paired["host_name"] == "Living Room PS5"

    # Wakeup packet format verification.
    sent = []

    class _FakeUdp:
        def sendto(self, pkt, addr):
            sent.append((pkt.decode("ascii"), addr))

        def close(self):
            pass

    monkeypatch.setattr(CH.socket, "socket", lambda *a, **kw: _FakeUdp())
    assert CH.wakeup_playstation_host("192.168.1.77", "01020304", is_ps5=True) is True
    assert sent[0][1] == ("192.168.1.77", CH.PS5_DISCOVERY_PORT)
    assert f"user-credential:{int('01020304', 16)}" in sent[0][0]


# ── 4. Admin-only boundary, watch-only spectators & secret isolation ─────────


def test_remote_routes_admin_only_and_watch_only_spectators(tmp_path, monkeypatch):
    client, lib, _, who = _app(tmp_path, monkeypatch)

    # Ensure admin creates a paired PS5 host (with secrets stored in credentials_json).
    who["profile"] = 1
    who["admin"] = True
    added = client.post(
        "/api/games/remote/hosts",
        json={"kind": "chiaki", "host": "192.168.1.77", "name": "My PS5"},
    )
    assert added.status_code == 201
    host_id = added.get_json()["host"]["id"]

    # Simulate pairing by storing credentials directly via pair_host monkeypatch.
    monkeypatch.setattr(
        CH,
        "pair_playstation_host",
        lambda *a, **kw: {
            "paired": True,
            "host_type": "PS5",
            "rp_key": "secret-rp-key-value",
            "regist_key": "deadbeef",
            "psn_account_id": "AAAAAAAAAAA=",
            "host_id": "PS5ID",
            "host_name": "My PS5",
            "mac_address": "11:22:33:44:55:66",
        },
    )
    paired = client.post(
        f"/api/games/remote/hosts/{host_id}/pair",
        json={"pin": "12345678", "psn_account_id": "AAAAAAAAAAA="},
    )
    assert paired.status_code == 200
    assert paired.get_json()["host"]["paired"] is True
    # Secrets NEVER leak in host responses!
    hosts_resp = client.get("/api/games/remote/hosts")
    assert hosts_resp.status_code == 200
    raw_json = hosts_resp.get_data(as_text=True)
    assert "secret-rp-key-value" not in raw_json
    assert "deadbeef" not in raw_json
    assert "AAAAAAAAAAA=" not in raw_json

    # PlayStation live streaming is honestly reported as 501 until libchiaki is wired.
    monkeypatch.setattr(BI, "resolve_bridge_binary", lambda: None)
    ps_start = client.post(f"/api/games/remote/hosts/{host_id}/sessions", json={})
    assert ps_start.status_code == 501
    assert ps_start.get_json()["code"] == "streaming_not_implemented"

    # Admin pairs a PC (Moonlight/Sunshine) host and starts a session.
    pc_added = client.post(
        "/api/games/remote/hosts",
        json={"kind": "moonlight", "host": "192.168.1.50", "name": "Gaming PC"},
    )
    assert pc_added.status_code == 201
    pc_id = pc_added.get_json()["host"]["id"]
    fake_ident = ML.generate_client_identity()
    fake_fp = ML.cert_sha256_fingerprint(fake_ident["cert_pem"])
    monkeypatch.setattr(
        ML,
        "pair_sunshine_host",
        lambda *a, **kw: {
            "paired": True,
            "identity": fake_ident,
            "server_cert_pem": fake_ident["cert_pem"],
            "server_cert_sha256": fake_fp,
            "server_info": {
                "name": "Gaming PC",
                "mac_address": "AA:BB:CC:DD:EE:FF",
                "app_version": "7.1.431.0",
                "gfe_version": "3.28.0.100",
                "server_codec_mode_support": 257,
            },
        },
    )
    assert client.post(f"/api/games/remote/hosts/{pc_id}/pair", json={"pin": "1234"}).status_code == 200

    # Admin starts a PC remote session (no bridge binary installed -> honest simulated session).
    started = client.post(f"/api/games/remote/hosts/{pc_id}/sessions", json={})
    assert started.status_code == 201
    sid = started.get_json()["session"]["session_id"]
    assert started.get_json()["session"]["can_request_control"] is False
    assert started.get_json()["session"]["can_join_coop"] is False

    # Switch to a NON-ADMIN profile (profile 9): every config/host/launch/driver route is 403!
    who["profile"] = 9
    who["admin"] = False
    for method, path, body in (
        ("get", "/api/games/remote/bridge", None),
        ("post", "/api/games/remote/bridge/install", {}),
        ("get", "/api/games/remote/hosts", None),
        ("post", "/api/games/remote/hosts", {"kind": "moonlight", "host": "10.0.0.5"}),
        ("delete", f"/api/games/remote/hosts/{host_id}", None),
        ("post", "/api/games/remote/discover", {}),
        ("post", f"/api/games/remote/hosts/{host_id}/pair", {"pin": "1234"}),
        ("post", f"/api/games/remote/hosts/{host_id}/wake", {}),
        ("get", f"/api/games/remote/hosts/{host_id}/apps", None),
        ("post", f"/api/games/remote/hosts/{host_id}/sessions", {}),
        ("get", f"/api/games/remote/sessions/{sid}", None),
        ("get", f"/api/games/remote/sessions/{sid}/webrtc/ice-config", None),
        ("post", f"/api/games/remote/sessions/{sid}/webrtc/offer", {"sdp": "v=0"}),
        ("post", f"/api/games/remote/sessions/{sid}/webrtc/ice", {"candidate": "x"}),
        ("post", f"/api/games/remote/sessions/{sid}/end", {}),
    ):
        res = getattr(client, method)(path, json=body) if body is not None else getattr(client, method)(path)
        assert res.status_code == 403, f"Expected 403 for non-admin on {method.upper()} {path}, got {res.status_code}"

    # Non-admin WITH can_watch=True CAN see live stream and join watch-only (no co-op/handoff).
    monkeypatch.setattr(lib.sessions, "get_permissions", lambda pid: {"can_watch": True})
    live = client.get("/api/games/remote/sessions")
    assert live.status_code == 200
    assert len(live.get_json()["sessions"]) == 1

    wj = client.post(f"/api/games/remote/sessions/{sid}/watch/join", json={"prefer_rtc": True})
    assert wj.status_code == 200
    assert wj.get_json()["can_request_control"] is False
    assert wj.get_json()["can_join_coop"] is False

    # Spectator offer attempting to open a DataChannel (m=application) is rejected with 400.
    tok = "b" * 32
    bad_dc = client.post(
        f"/api/games/remote/sessions/{sid}/watch/rtc",
        json={"action": "offer", "token": tok, "sdp": "v=0\r\nm=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"},
    )
    assert bad_dc.status_code == 400

    # Non-admin with can_watch=False sees no remote streams and gets 403 watch_denied.
    monkeypatch.setattr(lib.sessions, "get_permissions", lambda pid: {"can_watch": False})
    assert client.get("/api/games/remote/sessions").get_json()["sessions"] == []
    assert client.post(f"/api/games/remote/sessions/{sid}/watch/join", json={}).status_code == 403
    assert client.post(
        f"/api/games/remote/sessions/{sid}/watch/rtc",
        json={"action": "offer", "token": tok, "sdp": "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n"},
    ).status_code == 403

    # Admin ends the session cleanly.
    who["profile"] = 1
    who["admin"] = True
    assert client.post(f"/api/games/remote/sessions/{sid}/end", json={}).status_code == 200


def test_moonlight_spawn_args_lan_vs_wan_and_hevc(tmp_path, monkeypatch):
    """Verify LAN uses 1392B packets + real server versions + optional HEVC,
    and WAN caps bitrate to remote_bitrate_kbps with 1024B packets + --remote."""
    _, lib, _, _ = _app(tmp_path, monkeypatch)
    fake_ident = ML.generate_client_identity()
    fake_fp = ML.cert_sha256_fingerprint(fake_ident["cert_pem"])
    host = lib.remote_hosts.add_host(kind="moonlight", host="192.168.1.50", name="Apollo PC")
    monkeypatch.setattr(
        ML,
        "pair_sunshine_host",
        lambda *a, **kw: {
            "paired": True,
            "identity": fake_ident,
            "server_cert_pem": fake_ident["cert_pem"],
            "server_cert_sha256": fake_fp,
            "server_info": {
                "name": "Apollo PC",
                "app_version": "7.1.446.0",
                "gfe_version": "3.28.0.100",
                "server_codec_mode_support": 257,
            },
        },
    )
    lib.remote_hosts.pair_host(host["id"], pin="9999")
    monkeypatch.setattr(
        ML,
        "probe_sunshine_host",
        lambda *a, **kw: {
            "app_version": "7.1.446.0",
            "gfe_version": "3.28.0.100",
            "server_codec_mode_support": 257,
        },
    )
    monkeypatch.setattr(
        ML,
        "launch_app",
        lambda *a, **kw: {
            "app_id": "101",
            "session_url": "rtsp://192.168.1.50:48010",
            "rikey": "11" * 16,
            "rikeyid": 0x01020304,
            "width": kw["width"],
            "height": kw["height"],
            "fps": kw["fps"],
            "bitrate_kbps": kw["bitrate_kbps"],
        },
    )

    fake_bin = tmp_path / "soulsync-remote-bridge.exe"
    fake_bin.write_bytes(b"stub")
    monkeypatch.setattr(BI, "resolve_bridge_binary", lambda: fake_bin)
    monkeypatch.setattr(
        BI,
        "probe_caps",
        lambda exe=None: {"webrtc": True, "moonlight": True, "chiaki": False, "hevc": True},
    )

    captured: list[list[str]] = []

    class _FakeProc:
        def __init__(self, argv):
            captured.append(list(argv))
            self.stdin = io.StringIO()
            self.stdout = io.StringIO('{"ready": true, "kind": "moonlight", "video_codec": "hevc", "error": ""}\n')
            self.stderr = io.StringIO()
            self._rc = None

        def poll(self):
            return self._rc

        def terminate(self):
            self._rc = 0

        def wait(self, timeout=None):
            self._rc = 0

        def kill(self):
            self._rc = -9

    import core.games.remote_hosts as RH

    monkeypatch.setattr(RH.subprocess, "Popen", lambda argv, **kw: _FakeProc(argv))

    # 1. LAN with HEVC preference -> 1392B packets, real versions, --prefer-hevc, no --remote
    s_lan = lib.remote_hosts.start_session(
        host["id"],
        host_profile_id=1,
        app_id="101",
        bitrate_kbps=20000,
        client_is_lan=True,
        prefer_hevc=True,
    )
    assert s_lan["bitrate_kbps"] == 20000
    lan_argv = captured[-1]
    assert "--packet-size" in lan_argv and lan_argv[lan_argv.index("--packet-size") + 1] == "1392"
    assert "--app-version" in lan_argv and lan_argv[lan_argv.index("--app-version") + 1] == "7.1.446.0"
    assert "--gfe-version" in lan_argv and lan_argv[lan_argv.index("--gfe-version") + 1] == "3.28.0.100"
    assert "--rtsp-url" in lan_argv and lan_argv[lan_argv.index("--rtsp-url") + 1] == "rtsp://192.168.1.50:48010"
    assert "--server-codec-support" in lan_argv and lan_argv[lan_argv.index("--server-codec-support") + 1] == "257"
    assert "--prefer-hevc" in lan_argv
    assert "--remote" not in lan_argv
    lib.remote_hosts.end_session(s_lan["session_id"])

    # 2. WAN (client_is_lan=False) -> capped to hwaccel.remote_cap_kbps(), 1024B packets, --remote
    from core.player import hwaccel

    monkeypatch.setattr(hwaccel, "remote_cap_kbps", lambda: 6500)
    s_wan = lib.remote_hosts.start_session(
        host["id"],
        host_profile_id=1,
        app_id="101",
        bitrate_kbps=20000,
        client_is_lan=False,
        prefer_hevc=False,
    )
    assert s_wan["bitrate_kbps"] == 6500
    wan_argv = captured[-1]
    assert "--packet-size" in wan_argv and wan_argv[wan_argv.index("--packet-size") + 1] == "1024"
    assert "--remote" in wan_argv
    assert "--prefer-hevc" not in wan_argv
    lib.remote_hosts.end_session(s_wan["session_id"])

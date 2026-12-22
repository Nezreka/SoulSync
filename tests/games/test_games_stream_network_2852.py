"""#2852: a game stream through Docker's bridge network.

Signaling worked but no picture came: the host offered only its container
address on a random port, so a device had nothing it could reach and the
host waited at frame 0. With a published UDP range the answer gains a copy
of each candidate on the address the device reached SoulSync at; with none,
the reply says how to fix it instead of a bare 15 second timeout.
"""

from __future__ import annotations

import pytest

from core.games import stream_network as sn

ANSWER = (
    "v=0\r\n"
    "o=rtc 1 0 IN IP4 127.0.0.1\r\n"
    "m=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
    "a=candidate:1 1 UDP 2122317823 172.18.0.5 50004 typ host\r\n"
    "a=candidate:2 1 UDP 1686052607 203.0.113.9 61000 typ srflx raddr 172.18.0.5 rport 50004\r\n"
    "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
    "a=candidate:1 1 UDP 2122317823 172.18.0.5 50004 typ host\r\n"
    "a=end-of-candidates\r\n"
)


def _hosts(sdp: str) -> list[str]:
    return [line for line in sdp.split("\r\n") if line.startswith("a=candidate:") and " typ host" in line]


# ── the range and the address ──


@pytest.mark.parametrize("raw,want", [
    ("50000-50019", (50000, 50019)),
    (" 50000 : 50019 ", (50000, 50019)),
    ("50000", (50000, 50000)),
    ("", None),
    (None, None),
    ("80-90", None),              # a privileged port
    ("50019-50000", None),        # backwards
    ("50000-70000", None),        # past the last port
    ("10000-20000", None),        # wider than any server needs to publish
    ("fifty", None),
])
def test_a_port_range_reads_as_typed_or_not_at_all(raw, want):
    assert sn.parse_port_range(raw) == want


def test_a_saved_range_and_address_are_clean_or_blank():
    assert sn.normalize_port_range(" 50000 - 50019 ") == "50000-50019"
    assert sn.normalize_port_range("junk") == ""
    assert sn.normalize_address(" 10.10.16.220 ") == "10.10.16.220"
    assert sn.normalize_address("my-nas.local") == ""
    assert sn.normalize_address("fe80::1") == ""


@pytest.mark.parametrize("host,want", [
    ("10.10.16.220:8008", "10.10.16.220"),
    ("192.168.1.5", "192.168.1.5"),
    ("localhost:8008", ""),
    ("127.0.0.1:8008", ""),
    ("soulsync.example.com", ""),
    ("[fe80::1]:8008", ""),
    ("", ""),
    (None, ""),
])
def test_the_address_a_device_used_comes_from_its_host_header(host, want):
    assert sn.request_address(host) == want


# ── the answer ──


def test_each_host_candidate_in_the_range_gets_a_copy_on_the_device_facing_address():
    out = sn.advertise(ANSWER, "10.10.16.220", (50000, 50019))
    hosts = _hosts(out)
    # one copy per media section's candidate, port kept, just under the original
    assert hosts.count("a=candidate:1a 1 UDP 2122317822 10.10.16.220 50004 typ host") == 1
    assert len(hosts) == 3
    # it sits right after its original; everything else is untouched
    lines = out.split("\r\n")
    i = lines.index("a=candidate:1 1 UDP 2122317823 172.18.0.5 50004 typ host")
    assert lines[i + 1].startswith("a=candidate:1a ")
    assert "typ srflx" in out and out.endswith("a=end-of-candidates\r\n")


@pytest.mark.parametrize("address,ports", [
    ("", (50000, 50019)),                  # no address: nothing to add
    ("10.10.16.220", None),                # no range: the random port isn't published
    ("10.10.16.220", (51000, 51019)),      # the candidate isn't in the published range
    ("172.18.0.5", (50000, 50019)),        # already the address
    ("not-an-ip", (50000, 50019)),
])
def test_no_copy_without_a_published_port_and_a_different_address(address, ports):
    assert sn.advertise(ANSWER, address, ports) == ANSWER


def test_a_bridge_only_answer_with_no_range_says_how_to_fix_it():
    assert sn.unreachable_hint(ANSWER, "10.10.16.220", None) == sn.NETWORK_HINT
    assert "50000-50019/udp" in sn.NETWORK_HINT and "network_mode: host" in sn.NETWORK_HINT


@pytest.mark.parametrize("sdp,client,ports", [
    (ANSWER, "10.10.16.220", (50000, 50019)),                  # a range is set: the copies are the path
    (ANSWER.replace("172.18.0.5", "192.168.1.20"), "192.168.1.20", None),  # host networking
    (ANSWER, "172.18.0.9", None),                              # a device inside the Docker network
    (ANSWER, "172.18.0.5", None),
    ("", "10.10.16.220", None),
])
def test_no_hint_when_the_device_can_reach_the_stream(sdp, client, ports):
    assert sn.unreachable_hint(sdp, client, ports) is None


# ── settings, env and the session's answer ──


def test_the_settings_save_clean_and_an_env_var_fills_a_blank(library, monkeypatch):
    monkeypatch.delenv(sn.ENV_UDP_PORTS, raising=False)
    monkeypatch.delenv(sn.ENV_ADVERTISE, raising=False)
    s = library.settings
    assert s.stream_udp_ports is None and s.stream_advertise_address == ""
    s.update({"stream_udp_ports": "50000 - 50019", "stream_advertise_address": " 10.0.0.2 "})
    assert s.stream_udp_ports == (50000, 50019)
    assert s.stream_advertise_address == "10.0.0.2"
    play = s.play_settings()
    assert play["stream_udp_ports"] == "50000-50019" and play["stream_udp_ports_effective"] == "50000-50019"
    # junk never half-saves
    s.update({"stream_udp_ports": "lots", "stream_advertise_address": "nas.local"})
    assert s.stream_udp_ports is None and s.stream_advertise_address == ""
    # a compose file's env var stands in for a blank setting, the setting wins over it
    monkeypatch.setenv(sn.ENV_UDP_PORTS, "52000-52009")
    monkeypatch.setenv(sn.ENV_ADVERTISE, "10.0.0.3")
    assert s.stream_udp_ports == (52000, 52009) and s.stream_advertise_address == "10.0.0.3"
    assert s.play_settings()["stream_udp_ports"] == ""
    assert s.play_settings()["stream_udp_ports_effective"] == "52000-52009"
    s.update({"stream_udp_ports": "50000-50019"})
    assert s.stream_udp_ports == (50000, 50019)


def test_the_answer_a_device_gets_is_reachable_or_says_why(library, monkeypatch):
    monkeypatch.delenv(sn.ENV_UDP_PORTS, raising=False)
    monkeypatch.delenv(sn.ENV_ADVERTISE, raising=False)
    sessions = library.sessions
    ok = {"ok": True, "sdp": ANSWER, "type": "answer"}

    # no range: the answer stands, with the fix spelled out
    res = sessions.reachable_answer(dict(ok), "10.10.16.220")
    assert res["sdp"] == ANSWER and res["network_hint"] == sn.NETWORK_HINT

    # a range: copies on the address the device used, no hint
    library.settings.update({"stream_udp_ports": "50000-50019"})
    res = sessions.reachable_answer(dict(ok), "10.10.16.220")
    assert "10.10.16.220 50004 typ host" in res["sdp"] and "network_hint" not in res

    # a set address wins over the request's (a reverse proxy in front, say)
    library.settings.update({"stream_advertise_address": "192.168.7.7"})
    res = sessions.reachable_answer(dict(ok), "10.10.16.220")
    assert "192.168.7.7 50004 typ host" in res["sdp"] and "10.10.16.220" not in res["sdp"]

    # a failed or simulated answer passes through untouched
    failed = {"ok": False, "error": "no host"}
    assert sessions.reachable_answer(failed, "10.10.16.220") is failed


def test_the_host_streams_from_the_published_range(library, monkeypatch):
    """the range reaches the host's offer RPC (libdatachannel's portRangeBegin/End)"""
    from core.games.emu_host import EmuHostHandle

    class _Live:
        def poll(self):
            return None

    sent = {}
    host = EmuHostHandle(session_id="s", system_code="snes", core_id="c", core_path="c", rom_launch_path="r",
                         native_proc=_Live())
    monkeypatch.setattr(host, "send_rpc", lambda cmd, **kw: sent.update(cmd=cmd, **kw) or {"ok": True})
    host.negotiate_webrtc_offer("v=0\r\n", port_range=(50000, 50019))
    assert sent["cmd"] == "webrtc_offer" and sent["port_range"] == [50000, 50019]
    sent.clear()
    host.negotiate_webrtc_offer("v=0\r\n")
    assert "port_range" not in sent

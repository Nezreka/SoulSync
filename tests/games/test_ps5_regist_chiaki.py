"""PS5 / PS4 Remote Play registration, held to chiaki-ng.

the first port made its own key schedule (sha256 of a made-up mix, AES-CBC,
Client-Type VR), so a real PS5 could not read the request and answered 403
whatever PIN or account was typed. the vectors below are chiaki-ng's own unit
tests (test/rpcrypt.c); the fake console decodes a request the way the console
does: the ambassador back out of the aeropause, the key from the PIN."""

from __future__ import annotations

import base64
import errno
import socket
import threading
from contextlib import ExitStack

import pytest

from core.games import chiaki_protocol as CH
from core.games import chiaki_regist_keys as K

ACCOUNT = base64.b64encode(bytes(range(1, 9))).decode()


# chiaki-ng test/rpcrypt.c: test_bright_regist_ps5 / _ps4 (key_0_off 0x1e, pin 78703893)
@pytest.mark.parametrize("is_ps5, expected", [
    (True, "e29d644c141b9d617431a56d34cfc17f"),
    (False, "edfc1dc5a2fe2d7f09198575336c1316"),
])
def test_the_registration_key_matches_chiaki_ng(is_ps5, expected):
    assert CH.regist_bright(is_ps5, 0x1E, 78703893).hex() == expected


# chiaki-ng test/rpcrypt.c: test_iv_regist_ps5 / _ps4 (counter 0)
@pytest.mark.parametrize("is_ps5, expected", [
    (True, "9044408273f8044dca767b5a16394d64"),
    (False, "ac489977f92ac55bb9093c33b6113c46"),
])
def test_the_registration_iv_matches_chiaki_ng(is_ps5, expected):
    amb = bytes.fromhex("3e7e7a825973adab2f694346bd44dab5")
    assert CH.regist_iv(is_ps5, amb, 0).hex() == expected


def test_the_cipher_is_aes_cfb128_without_padding():
    # NIST SP 800-38A F.3.13, CFB128-AES128.Encrypt, first block, plus a short tail
    key = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
    iv = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    plain = bytes.fromhex("6bc1bee22e409f96e93d7e117393172a")
    assert CH.regist_crypt(key, iv, plain, encrypt=True).hex() == "3b3fd92eb72dad20333449f8e83cfb4a"
    assert len(CH.regist_crypt(key, iv, b"abc", encrypt=True)) == 3


def _decode_request(data: bytes, pin: int, is_ps5: bool = True):
    """what the console does with a registration request"""
    head, payload = data.split(b"\r\n\r\n", 1)
    buf = payload[:0x1E0]
    key_0_off, key_1_off = buf[0x18D] & 0x1F, buf[0] >> 3
    aeropause = buf[0x191:0x199] + buf[0xC7:0xCF]
    keys_1 = K.PS5_KEYS_1 if is_ps5 else K.PS4_KEYS_1
    wurzelbert = (-0x2D if is_ps5 else 0x29) & 0xFF
    amb = bytes(((aeropause[i] - wurzelbert - i) & 0xFF) ^ keys_1[i * 0x20 + key_1_off] for i in range(16))
    bright = CH.regist_bright(is_ps5, key_0_off, pin)
    iv = CH.regist_iv(is_ps5, amb, 0)
    inner = CH.regist_crypt(bright, iv, payload[0x1E0:], encrypt=False).decode(errors="replace")
    return head.decode(), inner, bright, iv


def _console_sockets():
    # A free TCP port can be occupied or reserved for UDP on Windows.
    # Keep both sockets bound on success and close both on any failed attempt.
    for attempt in range(10):
        with ExitStack() as sockets:
            srv = sockets.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            udp = sockets.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            srv.bind(("127.0.0.1", 0))
            try:
                udp.bind(srv.getsockname())
            except OSError as exc:
                unavailable = exc.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(exc, "winerror", None) in (10013, 10048)
                if attempt == 9 or not unavailable:
                    raise
                continue
            srv.listen(1)
            sockets.pop_all()
            return srv, udp


def test_console_retries_a_port_reserved_for_udp(monkeypatch):
    bind = socket.socket.bind
    rejected = []

    def reserve_first(self, address):
        if self.type == socket.SOCK_DGRAM and not rejected:
            rejected.append(self)
            raise PermissionError(errno.EACCES, "reserved UDP port")
        return bind(self, address)

    monkeypatch.setattr(socket.socket, "bind", reserve_first)
    srv, udp = _console_sockets()
    with srv, udp:
        assert rejected[0].fileno() == -1
        assert srv.getsockname() == udp.getsockname()


def serve_fake_console(pin: str, *, status: str = "200 OK", reason: str = "", seen=None, search=True):
    """a one-shot PS5 on localhost; returns its port"""
    srv, udp = _console_sockets()
    port = srv.getsockname()[1]
    udp.settimeout(5)
    searched = []

    def serve():
        if search:
            data, addr = udp.recvfrom(64)
            searched.append(data)
            udp.sendto(b"RES3\x00", addr)
        udp.close()
        srv.settimeout(5)
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            srv.close()
            return
        if seen is not None:
            seen.append(("searched", list(searched)))
        with conn:
            data = b""
            while b"\r\n\r\n" not in data:
                data += conn.recv(4096)
            head = data.split(b"\r\n\r\n", 1)[0].decode()
            size = int(head.split("Content-Length: ", 1)[1].split("\r\n", 1)[0])
            while len(data.split(b"\r\n\r\n", 1)[1]) < size:
                data += conn.recv(4096)
            head, inner, bright, iv = _decode_request(data, int(pin))
            if seen is not None:
                seen.append((head, inner))
            if not status.startswith("200"):
                extra = f"RP-Application-Reason: {reason}\r\n" if reason else ""
                conn.sendall(f"HTTP/1.1 {status}\r\n{extra}Content-Length: 0\r\n\r\n".encode())
                return
            answer = (
                "AP-Ssid: none\r\n"
                f"PS5-RegistKey: {'a1b2c3d4'.encode().hex()}\r\n"
                "RP-KeyType: 2\r\n"
                "RP-Key: 00112233445566778899aabbccddeeff\r\n"
                "PS5-Mac: a1b2c3d4e5f6\r\n"
                "PS5-Nickname: Living Room PS5\r\n"
            ).encode()
            body = CH.regist_crypt(bright, iv, answer, encrypt=True)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
        srv.close()

    threading.Thread(target=serve, daemon=True).start()
    return port


def test_a_ps5_reads_the_request_and_pairs():
    seen = []
    port = serve_fake_console("12345678", seen=seen)
    paired = CH.pair_playstation_host("127.0.0.1", "12345678", ACCOUNT, port=port, timeout=5.0)
    assert seen[0] == ("searched", [b"SRC3\x00"])   # searched before the request
    head, inner = seen[1]
    assert head.startswith("POST /sie/ps5/rp/sess/rgst HTTP/1.1\r\n")
    assert "RP-Version: 1.0" in head and "User-Agent: remoteplay Windows" in head
    assert inner == f"Client-Type: {CH._REGIST_CLIENT_TYPE}\r\nNp-AccountId: {ACCOUNT}\r\n"
    assert paired["rp_key"] == "00112233445566778899aabbccddeeff"
    # the wakeup credential is the key's text read as hex, as chiaki-ng does
    assert paired["regist_key"] == "a1b2c3d4"
    assert paired["mac_address"] == "A1B2C3D4E5F6" and paired["host_name"] == "Living Room PS5"


def test_a_wrong_pin_cannot_be_read_by_the_console():
    request, _, _ = CH.build_regist_request("12345678", ACCOUNT)
    _, inner, _, _ = _decode_request(request, 87654321)
    assert "Np-AccountId" not in inner


def test_a_refusal_says_why_the_console_gave():
    port = serve_fake_console("12345678", status="403 Forbidden", reason="80108b09")
    with pytest.raises(CH.ChiakiError, match="reason 80108b09"):
        CH.pair_playstation_host("127.0.0.1", "12345678", ACCOUNT, port=port, timeout=5.0)


@pytest.mark.parametrize("pin", ["1234567", "abcdefgh", ""])
def test_a_pin_must_be_eight_digits(pin):
    with pytest.raises(CH.ChiakiError, match="8 digits"):
        CH.build_regist_request(pin, ACCOUNT)


def test_a_console_that_does_not_answer_the_search_is_not_sent_a_request(monkeypatch):
    monkeypatch.setattr(CH, "REGIST_SEARCH_TIMEOUT", 0.5)
    seen = []
    port = serve_fake_console("12345678", seen=seen, search=False)
    with pytest.raises(CH.ChiakiError, match="did not answer the registration search|refused the registration search"):
        CH.pair_playstation_host("127.0.0.1", "12345678", ACCOUNT, port=port, timeout=0.5)

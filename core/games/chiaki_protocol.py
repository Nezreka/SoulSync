# SPDX-License-Identifier: AGPL-3.0-only WITH LicenseRef-OpenSSL-exception
# Derived from chiaki-ng (https://github.com/streetpea/chiaki-ng), AGPL-3.0-only with the
# OpenSSL exception. This file is AGPL, not MIT: see THIRD_PARTY_NOTICES.md.
"""PlayStation 5 / PlayStation 4 Remote Play discovery, pairing & wakeup (Chiaki protocol).

Pure-Python control plane matching libchiaki / chiaki-ng wire formats:
- UDP broadcast discovery on port 9302 (PS5, protocol 00030010) and port 987 (PS4, 00020020)
- PSN Account ID normalization (accepts either 8-byte base64 or decimal PSN user ID)
- RP-Regist 8-digit PIN console pairing over TCP port 9295 (ported from chiaki-ng regist.c / rpcrypt.c)
- Standby wakeup via UDP ``WAKEUP * HTTP/1.1`` packet with ``regist_key``
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import re
import socket
import struct
import time
from typing import Any

from cryptography.hazmat.decrepit.ciphers.modes import CFB
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms

from utils.logging_config import get_logger

logger = get_logger("games_chiaki")

PS5_DISCOVERY_PORT = 9302
PS4_DISCOVERY_PORT = 987
REGIST_PORT = 9295

PS5_DISCOVERY_VERSION = "00030010"
PS4_DISCOVERY_VERSION = "00020020"



class ChiakiError(RuntimeError):
    """Raised when PS5/PS4 discovery, pairing, or wakeup fails."""


def normalize_psn_account_id(raw: str) -> str:
    """Normalize a PSN Account ID to the 8-byte base64 form required by Remote Play.

    Accepts either:
    - an 8-byte base64 string (e.g. from chiaki's PSN login helper), or
    - a decimal unsigned 64-bit PSN account ID (encoded as little-endian uint64 -> base64).
    """
    text = str(raw or "").strip()
    if not text:
        raise ChiakiError("PSN Account ID is required to pair with PlayStation Remote Play.")
    if text.isdigit():
        val = int(text)
        if not (0 <= val < (1 << 64)):
            raise ChiakiError("Decimal PSN Account ID is out of 64-bit range.")
        return base64.b64encode(struct.pack("<Q", val)).decode("ascii")
    try:
        decoded = base64.b64decode(text, validate=True)
    except Exception as exc:
        raise ChiakiError("PSN Account ID must be an 8-byte base64 string or decimal user ID.") from exc
    if len(decoded) != 8:
        raise ChiakiError(f"PSN Account ID must decode to 8 bytes (got {len(decoded)}).")
    return base64.b64encode(decoded).decode("ascii")


def _parse_discovery_response(data: bytes, sender_ip: str, default_type: str) -> dict[str, Any] | None:
    try:
        text = data.decode("utf-8", errors="replace")
    except Exception:
        return None
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines or not lines[0].startswith("HTTP/1.1"):
        return None
    parts = lines[0].split(" ", 2)
    try:
        status_code = int(parts[1])
    except (IndexError, ValueError):
        return None
    headers: dict[str, str] = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    host_type = headers.get("host-type", default_type).upper()
    if host_type not in ("PS5", "PS4"):
        host_type = default_type
    return {
        "kind": "chiaki",
        "host": sender_ip,
        "port": REGIST_PORT,
        "host_id": headers.get("host-id", ""),
        "name": headers.get("host-name") or f"{host_type} ({sender_ip})",
        "host_type": host_type,
        "system_version": headers.get("system-version", ""),
        "status": "awake" if status_code == 200 else ("standby" if status_code == 620 else f"http_{status_code}"),
        "online": status_code in (200, 620),
        # a PS4 names what's running. a PS5 mostly leaves it empty
        "running": headers.get("running-app-name", "")[:120],
        "mac_address": "",
        "paired": False,
    }


def discover_playstation_hosts(timeout: float = 1.5, *, target: str = "255.255.255.255") -> list[dict[str, Any]]:
    """Broadcast PS5 (UDP 9302) and PS4 (UDP 987) discovery probes on the LAN,
    or ask one console (target): that one's answer is all there is to wait for"""
    probes = (
        (PS5_DISCOVERY_PORT, f"SRCH * HTTP/1.1\ndevice-discovery-protocol-version:{PS5_DISCOVERY_VERSION}\n", "PS5"),
        (PS4_DISCOVERY_PORT, f"SRCH * HTTP/1.1\ndevice-discovery-protocol-version:{PS4_DISCOVERY_VERSION}\n", "PS4"),
    )
    found: dict[str, dict[str, Any]] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(0.25)
        for port, payload, _kind in probes:
            with contextlib.suppress(OSError):
                sock.sendto(payload.encode("ascii"), (target, port))
        deadline = time.monotonic() + max(0.2, float(timeout))
        while time.monotonic() < deadline:
            try:
                data, (sender_ip, sender_port) = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except ConnectionResetError:
                # windows: a console refusing the other model's probe (a PS5
                # has no PS4 port) comes back as an error on the next read.
                # it isn't the end: the answer is right behind it. stopping
                # here hid every awake PS5, and each start waited out the
                # whole 35 s wake
                continue
            except OSError:
                break
            default_type = "PS5" if sender_port == PS5_DISCOVERY_PORT else "PS4"
            parsed = _parse_discovery_response(data, sender_ip, default_type)
            if parsed:
                key = parsed.get("host_id") or sender_ip
                found[key] = parsed
                if sender_ip == target:
                    break
    finally:
        sock.close()
    return sorted(found.values(), key=lambda h: (h["host_type"], h["name"]))


# ---------------------------------------------------------------------------
# RP-Regist: a port of chiaki-ng's lib/src/regist.c and lib/src/rpcrypt.c for
# the PS4 (firmware 10+) and PS5 registration. The console decrypts what we
# send with the same derivation, so every constant and offset here mirrors
# chiaki-ng exactly; tests hold it to chiaki-ng's own unit-test vectors.
# ---------------------------------------------------------------------------

_KEY_SIZE = 0x10
# chiaki-ng regist.c: the Client-Type of every PS4 10+ / PS5 registration
_REGIST_CLIENT_TYPE = "dabfa2ec873de5839bee8d3f4c0239c4282c07c25c6077a2931afcf0adc0d34f"
# chiaki-ng uses 10.0.2.15 as the local address in the HOST header
_REGIST_LOCAL_ADDR = "10.0.2.15"
_INNER_HEADER_OFF = 0x1E0
_REGIST_RESPONSE_MAX = 0x10000


def _pin_number(pin: str) -> int:
    pin_str = str(pin or "").strip()
    if not re.fullmatch(r"\d{8}", pin_str):
        raise ChiakiError("PlayStation Remote Play PIN must be exactly 8 digits.")
    return int(pin_str)


def regist_bright(is_ps5: bool, key_0_off: int, pin: int) -> bytes:
    """chiaki_rpcrypt_init_regist: the AES key of a registration."""
    from core.games import chiaki_regist_keys as K

    if not 0 <= key_0_off < 0x20:
        raise ChiakiError("Registration key offset out of range.")
    keys_0 = K.PS5_KEYS_0 if is_ps5 else K.PS4_KEYS_0
    bright = bytearray(keys_0[i * 0x20 + key_0_off] for i in range(_KEY_SIZE))
    bright[0xC] ^= (pin >> 0x18) & 0xFF
    bright[0xD] ^= (pin >> 0x10) & 0xFF
    bright[0xE] ^= (pin >> 0x08) & 0xFF
    bright[0xF] ^= pin & 0xFF
    return bytes(bright)


def regist_aeropause(is_ps5: bool, key_1_off: int, ambassador: bytes) -> bytes:
    """chiaki_rpcrypt_aeropause: how the ambassador travels in the payload."""
    from core.games import chiaki_regist_keys as K

    keys_1 = K.PS5_KEYS_1 if is_ps5 else K.PS4_KEYS_1
    wurzelbert = (-0x2D if is_ps5 else 0x29) & 0xFF
    return bytes(((ambassador[i] ^ keys_1[i * 0x20 + key_1_off]) + wurzelbert + i) & 0xFF
                 for i in range(_KEY_SIZE))


def regist_iv(is_ps5: bool, ambassador: bytes, counter: int = 0) -> bytes:
    """chiaki_rpcrypt_generate_iv: HMAC-SHA256(ambassador + counter), first 16 bytes."""
    import hmac

    from core.games import chiaki_regist_keys as K

    key = K.HMAC_KEY_PS5 if is_ps5 else K.HMAC_KEY_PS4
    return hmac.new(key, bytes(ambassador) + struct.pack(">Q", counter), hashlib.sha256).digest()[:_KEY_SIZE]


def regist_crypt(bright: bytes, iv: bytes, data: bytes, *, encrypt: bool) -> bytes:
    """chiaki_rpcrypt_crypt: AES-128-CFB128, no padding."""
    cipher = Cipher(algorithms.AES(bright), CFB(iv))
    ctx = cipher.encryptor() if encrypt else cipher.decryptor()
    return ctx.update(data) + ctx.finalize()


def build_regist_request(pin: str, psn_account_id: str, *, is_ps5: bool = True,
                         ambassador: bytes | None = None) -> tuple[bytes, bytes, bytes]:
    """The registration request, and the key + iv its answer is encrypted with.

    chiaki_regist_request_payload_format + the request head of regist_thread_func."""
    pin_int = _pin_number(pin)
    account_b64 = normalize_psn_account_id(psn_account_id)
    amb = bytes(ambassador) if ambassador is not None else os.urandom(_KEY_SIZE)
    if len(amb) != _KEY_SIZE:
        raise ChiakiError("Ambassador nonce must be 16 bytes.")

    buf = bytearray(b"A" * _INNER_HEADER_OFF)  # "can be random" in chiaki-ng
    key_0_off = buf[0x18D] & 0x1F
    key_1_off = buf[0] >> 3
    bright = regist_bright(is_ps5, key_0_off, pin_int)
    aeropause = regist_aeropause(is_ps5, key_1_off, amb)
    buf[0xC7:0xC7 + 8] = aeropause[8:16]
    buf[0x191:0x191 + 8] = aeropause[0:8]

    inner = f"Client-Type: {_REGIST_CLIENT_TYPE}\r\nNp-AccountId: {account_b64}\r\n".encode("ascii")
    iv = regist_iv(is_ps5, amb, 0)
    payload = bytes(buf) + regist_crypt(bright, iv, inner, encrypt=True)

    path = "/sie/ps5/rp/sess/rgst" if is_ps5 else "/sie/ps4/rp/sess/rgst"
    rp_version = "1.0" if is_ps5 else "10.0"
    # the doubled " HTTP/1.1" line is in chiaki-ng's request_head_fmt as well
    head = (
        f"POST {path} HTTP/1.1\r\n HTTP/1.1\r\n"
        f"HOST: {_REGIST_LOCAL_ADDR}\r\n"
        f"User-Agent: remoteplay Windows\r\n"
        f"Connection: close\r\n"
        f"Content-Length: {len(payload)}\r\n"
        f"RP-Version: {rp_version}\r\n"
        f"\r\n"
    ).encode("ascii")
    return head + payload, bright, iv


REGIST_SEARCH_TIMEOUT = 3.0
SEARCH_REQUEST_SLEEP = 0.1


def regist_search(host: str, *, is_ps5: bool = True, port: int = REGIST_PORT,
                  timeout: float = REGIST_SEARCH_TIMEOUT) -> str:
    """chiaki-ng regist_search: ``SRC3`` (PS4: ``SRC2``) over udp to the
    registration port, wait for ``RES3`` / ``RES2``. the console only takes a
    registration it was searched for first; without it a PS5 answers 403
    with reason 80108bff. returns the address that answered."""
    src, res = (b"SRC3", b"RES3") if is_ps5 else (b"SRC2", b"RES2")
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_DGRAM)
    try:
        sock.settimeout(0.25)
        deadline = time.monotonic() + max(0.2, float(timeout))
        sock.sendto(src + b"\x00", (host, int(port)))
        while time.monotonic() < deadline:
            try:
                data, addr = sock.recvfrom(0x100)
            except socket.timeout:
                continue
            except OSError as exc:  # windows: connection reset when the port is closed
                raise ChiakiError(
                    f"PlayStation at {host} refused the registration search: is Remote Play turned on?"
                ) from exc
            if data.startswith(res):
                return addr[0]
    finally:
        sock.close()
    raise ChiakiError(
        f"PlayStation at {host} did not answer the registration search. Is it on (not in rest mode), "
        "on this network, with Remote Play turned on?"
    )


def _http_headers(text: str) -> dict[str, str]:
    """``Key: value`` lines, keys lowercased (chiaki_http_header_parse)."""
    found: dict[str, str] = {}
    for line in text.replace("\r\n", "\n").split("\n"):
        if ":" in line:
            key, value = line.split(":", 1)
            found[key.strip().lower()] = value.strip()
    return found


def _read_regist_response(sock: socket.socket) -> tuple[str, dict[str, str], bytes]:
    raw = b""
    while b"\r\n\r\n" not in raw:
        chunk = sock.recv(4096)
        if not chunk:
            break
        raw += chunk
        if len(raw) > _REGIST_RESPONSE_MAX:
            raise ChiakiError("PlayStation registration response is too large.")
    sep = raw.find(b"\r\n\r\n")
    if sep < 0:
        raise ChiakiError("Invalid registration response from PlayStation console.")
    head_text = raw[:sep].decode("utf-8", errors="replace")
    status_line = head_text.split("\r\n", 1)[0]
    headers = _http_headers(head_text.split("\r\n", 1)[1] if "\r\n" in head_text else "")
    body = raw[sep + 4:]
    try:
        size = int(headers.get("content-length") or 0)
    except ValueError:
        size = 0
    while size and len(body) < size:
        chunk = sock.recv(size - len(body))
        if not chunk:
            break
        body += chunk
    return status_line, headers, body[:size] if size else body


def _regist_key_text(value: str) -> str:
    """PS5-RegistKey is hex of the key's own text; chiaki-ng keeps that text
    (rp_regist_key) and reads it as hex for the wakeup credential."""
    try:
        raw = bytes.fromhex(value)
    except ValueError as exc:
        raise ChiakiError("PlayStation sent an invalid RegistKey.") from exc
    text = raw.split(b"\x00", 1)[0].decode("ascii", errors="replace")
    try:
        int(text, 16)
    except ValueError as exc:
        raise ChiakiError("PlayStation sent a RegistKey that is not a credential.") from exc
    return text


def pair_playstation_host(
    host: str,
    pin: str,
    psn_account_id: str,
    *,
    is_ps5: bool = True,
    port: int = REGIST_PORT,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Pair with a PS5 or PS4 (firmware 10+) using its 8-digit Remote Play PIN and PSN Account ID."""
    request, bright, iv = build_regist_request(pin, psn_account_id, is_ps5=is_ps5)
    account_b64 = normalize_psn_account_id(psn_account_id)
    answered = regist_search(host, is_ps5=is_ps5, port=port, timeout=min(float(timeout), REGIST_SEARCH_TIMEOUT))
    time.sleep(SEARCH_REQUEST_SLEEP)  # chiaki-ng: the console doesn't take the request at once
    try:
        with socket.create_connection((answered, int(port)), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(request)
            status_line, headers, body = _read_regist_response(sock)
    except OSError as exc:
        raise ChiakiError(f"Could not connect to PlayStation at {host}:{port}: {exc}") from exc

    if " 200 " not in f"{status_line} ":
        reason = headers.get("rp-application-reason")
        raise ChiakiError(
            f"PlayStation rejected registration ({status_line.strip()}"
            f"{', reason ' + reason if reason else ''}). "
            "Check that the 8-digit PIN is still on the console's screen (it expires) "
            "and that the PSN Account ID belongs to the account signed in on the console."
        )
    if not body:
        raise ChiakiError("PlayStation registration response had no content.")

    parsed = _http_headers(regist_crypt(bright, iv, body, encrypt=False).decode("utf-8", errors="replace"))
    prefix = "ps5" if is_ps5 else "ps4"
    regist_value = parsed.get(f"{prefix}-registkey") or ""
    rp_key = parsed.get("rp-key") or ""
    mac = parsed.get(f"{prefix}-mac") or ""
    if not regist_value or not rp_key or not mac:
        raise ChiakiError("PlayStation pairing response did not include RegistKey / RP-Key / Mac.")
    try:
        if len(bytes.fromhex(rp_key)) != _KEY_SIZE:
            raise ValueError
    except ValueError as exc:
        raise ChiakiError("PlayStation sent an invalid RP-Key.") from exc

    host_type = "PS5" if is_ps5 else "PS4"
    return {
        "paired": True,
        "host_type": host_type,
        "rp_key": rp_key.lower(),
        "regist_key": _regist_key_text(regist_value),
        "rp_key_type": parsed.get("rp-keytype") or "",
        "psn_account_id": account_b64,
        "host_id": mac.upper(),
        "host_name": parsed.get(f"{prefix}-nickname") or f"{host_type} ({host})",
        "mac_address": mac.upper(),
    }


def wakeup_playstation_host(host: str, regist_key: str, *, is_ps5: bool = True) -> bool:
    """Send a PlayStation Remote Play UDP standby wakeup packet."""
    rk = str(regist_key or "").strip()
    if not rk:
        raise ChiakiError("PlayStation host has no saved regist_key — pair it first.")
    try:
        cred_int = int(rk, 16)
    except ValueError as exc:
        raise ChiakiError("Saved regist_key is not valid hex.") from exc
    port = PS5_DISCOVERY_PORT if is_ps5 else PS4_DISCOVERY_PORT
    version = PS5_DISCOVERY_VERSION if is_ps5 else PS4_DISCOVERY_VERSION
    packet = (
        f"WAKEUP * HTTP/1.1\n"
        f"client-type:vr\n"
        f"auth-type:R\n"
        f"model:w\n"
        f"app-type:r\n"
        f"user-credential:{cred_int}\n"
        f"device-discovery-protocol-version:{version}\n"
    ).encode("ascii")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.sendto(packet, (host, port))
        return True
    finally:
        sock.close()

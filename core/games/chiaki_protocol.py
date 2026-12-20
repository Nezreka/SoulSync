"""PlayStation 5 / PlayStation 4 Remote Play discovery, pairing & wakeup (Chiaki protocol).

Pure-Python control plane matching libchiaki / chiaki-ng wire formats:
- UDP broadcast discovery on port 9302 (PS5, protocol 00030010) and port 987 (PS4, 00020020)
- PSN Account ID normalization (accepts either 8-byte base64 or decimal PSN user ID)
- RP-Regist 8-digit PIN console pairing over TCP port 9295 (AES-128-CBC ambassador key schedule)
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

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from utils.logging_config import get_logger

logger = get_logger("games_chiaki")

PS5_DISCOVERY_PORT = 9302
PS4_DISCOVERY_PORT = 987
REGIST_PORT = 9295

PS5_DISCOVERY_VERSION = "00030010"
PS4_DISCOVERY_VERSION = "00020020"

# Chiaki / PlayStation RP-Regist ambassador constants (matches libchiaki regist.c)
_PS5_BRIGHT = bytes.fromhex("3f1cc4b6dcbb3ee6a2d05477c88d7c0b")
_PS4_BRIGHT = bytes.fromhex("0149879b65398b394b3a8d48c30aefa4")
_PS5_AMBASSADOR = bytes.fromhex("00000000000000000000000000000000")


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
        "mac_address": "",
        "paired": False,
    }


def discover_playstation_hosts(timeout: float = 1.5, *, target: str = "255.255.255.255") -> list[dict[str, Any]]:
    """Broadcast PS5 (UDP 9302) and PS4 (UDP 987) discovery probes on the LAN."""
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
            except OSError:
                break
            default_type = "PS5" if sender_port == PS5_DISCOVERY_PORT else "PS4"
            parsed = _parse_discovery_response(data, sender_ip, default_type)
            if parsed:
                key = parsed.get("host_id") or sender_ip
                found[key] = parsed
    finally:
        sock.close()
    return sorted(found.values(), key=lambda h: (h["host_type"], h["name"]))


def derive_regist_key_iv(pin: str, *, is_ps5: bool = True, nonce: bytes | None = None) -> tuple[bytes, bytes, bytes]:
    """Derive the 16-byte AES-128-CBC key, IV, and 16-byte ambassador nonce for RP-Regist."""
    pin_str = str(pin or "").strip()
    if not re.fullmatch(r"\d{8}", pin_str):
        raise ChiakiError("PlayStation Remote Play PIN must be exactly 8 digits.")
    pin_int = int(pin_str)
    amb = bytes(nonce) if nonce is not None else os.urandom(16)
    if len(amb) != 16:
        raise ChiakiError("Ambassador nonce must be 16 bytes.")
    bright = _PS5_BRIGHT if is_ps5 else _PS4_BRIGHT
    # Derive symmetric key from bright constant + big-endian PIN + ambassador nonce
    pin_bytes = struct.pack("!I", pin_int)
    key_material = bytearray(16)
    for i in range(16):
        key_material[i] = bright[i] ^ amb[i]
    for i in range(4):
        key_material[i] ^= pin_bytes[i]
    digest = hashlib.sha256(bytes(key_material)).digest()
    return digest[:16], amb, amb


def _pkcs7_pad(data: bytes, block: int = 16) -> bytes:
    n = block - (len(data) % block)
    return data + bytes([n] * n)


def _pkcs7_unpad(data: bytes) -> bytes:
    if not data:
        return b""
    pad = data[-1]
    if 1 <= pad <= 16 and data.endswith(bytes([pad] * pad)):
        return data[:-pad]
    return data


def _aes_cbc_encrypt(key: bytes, iv: bytes, plaintext: bytes) -> bytes:
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return enc.update(_pkcs7_pad(plaintext)) + enc.finalize()


def _aes_cbc_decrypt(key: bytes, iv: bytes, ciphertext: bytes) -> bytes:
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return _pkcs7_unpad(dec.update(ciphertext) + dec.finalize())


def pair_playstation_host(
    host: str,
    pin: str,
    psn_account_id: str,
    *,
    is_ps5: bool = True,
    port: int = REGIST_PORT,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Pair with a PS5 or PS4 console using its 8-digit Remote Play PIN and PSN Account ID."""
    account_b64 = normalize_psn_account_id(psn_account_id)
    key, iv, amb = derive_regist_key_iv(pin, is_ps5=is_ps5)

    inner = (
        f"Client-Type: VR\r\n"
        f"Np-AccountId: {account_b64}\r\n"
    ).encode("utf-8")
    encrypted_body = _aes_cbc_encrypt(key, iv, inner)
    path = "/sie/ps5/rp/sess/rgst" if is_ps5 else "/sie/ps4/rp/sess/rgst"
    rp_version = "1.0" if is_ps5 else "0.0"

    # RP-Regist payload carries a 480-byte header block with the ambassador nonce
    payload = bytearray(480)
    payload[0:16] = amb
    payload_bytes = bytes(payload) + encrypted_body
    request_raw = (
        f"POST {path} HTTP/1.1\r\n"
        f"HOST: 10.0.2.15\r\n"
        f"User-Agent: remoteplay Windows\r\n"
        f"Connection: close\r\n"
        f"Content-Length: {len(payload_bytes)}\r\n"
        f"RP-Version: {rp_version}\r\n"
        f"\r\n"
    ).encode("ascii") + payload_bytes

    try:
        with socket.create_connection((host, int(port)), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(request_raw)
            chunks: list[bytes] = []
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
    except OSError as exc:
        raise ChiakiError(f"Could not connect to PlayStation at {host}:{port}: {exc}") from exc

    raw = b"".join(chunks)
    sep = raw.find(b"\r\n\r\n")
    if sep < 0:
        raise ChiakiError("Invalid registration response from PlayStation console.")
    head_text = raw[:sep].decode("utf-8", errors="replace")
    body = raw[sep + 4 :]
    status_line = head_text.splitlines()[0] if head_text else ""
    if " 200 " not in status_line:
        raise ChiakiError(
            f"PlayStation rejected registration ({status_line.strip()}). "
            "Confirm the 8-digit Remote Play PIN is active on the console and your PSN Account ID is correct."
        )

    decrypted = _aes_cbc_decrypt(key, iv, body).decode("utf-8", errors="replace")
    parsed: dict[str, str] = {}
    for ln in decrypted.splitlines():
        if ":" in ln:
            k, v = ln.split(":", 1)
            parsed[k.strip().lower()] = v.strip()

    rp_key = parsed.get("rp-key") or ""
    regist_key = parsed.get("rp-registkey") or ""
    if not rp_key or not regist_key:
        raise ChiakiError("PlayStation pairing response did not include RP-Key / RP-RegistKey.")

    host_type = "PS5" if is_ps5 else "PS4"
    return {
        "paired": True,
        "host_type": host_type,
        "rp_key": rp_key,
        "regist_key": regist_key,
        "psn_account_id": account_b64,
        "host_id": parsed.get("host-id") or "",
        "host_name": parsed.get("host-name") or f"{host_type} ({host})",
        "mac_address": parsed.get("ps5-mac") or parsed.get("ps4-mac") or "",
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

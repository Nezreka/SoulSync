"""Sunshine / Apollo (Moonlight GameStream) discovery, pairing, app listing & launch.

Pure-Python control plane using ``cryptography`` and ``requests`` (no extra
dependencies). Handles:
- mDNS (``_nvstream._tcp.local.``) + direct HTTP ``/serverinfo`` discovery
- Persistent RSA-2048 client cert/key identity per paired host
- Gen-7+ Sunshine/Apollo 4-digit PIN mutual-TLS pairing handshake
- Authenticated ``/applist``, ``/launch``, ``/resume``, and ``/cancel`` RPCs
- Standard Wake-on-LAN (UDP port 9) magic packet
"""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import os
import re
import secrets
import socket
import ssl
import struct
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import requests
import urllib3
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.x509.oid import NameOID
from requests.adapters import HTTPAdapter

from utils.logging_config import get_logger

logger = get_logger("games_moonlight")

DEFAULT_HTTP_PORT = 47989
DEFAULT_HTTPS_PORT = 47984
_MDNS_ADDR = ("224.0.0.251", 5353)
_MAC_RE = re.compile(r"^[0-9a-fA-F]{2}(?:[:-]?[0-9a-fA-F]{2}){5}$")


class MoonlightError(RuntimeError):
    """Raised when Sunshine / Apollo pairing or control fails."""


def generate_client_identity() -> dict[str, str]:
    """Generate a persistent RSA-2048 client cert + key + 16-hex uniqueid."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.datetime.now(datetime.timezone.utc)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "NVIDIA GameStream Client")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650 * 2))
        .sign(key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    return {
        "cert_pem": cert_pem,
        "key_pem": key_pem,
        "uniqueid": secrets.token_hex(8),
    }


def _aes_ecb_encrypt(key: bytes, data: bytes) -> bytes:
    pad_len = (-len(data)) % 16
    padded = data + (b"\x00" * pad_len)
    enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return enc.update(padded) + enc.finalize()


def _aes_ecb_decrypt(key: bytes, data: bytes) -> bytes:
    dec = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    return dec.update(data) + dec.finalize()


def _parse_xml(raw: str) -> ET.Element:
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise MoonlightError(f"Invalid XML response from Sunshine/Apollo host: {exc}") from exc


def _xml_text(root: ET.Element, tag: str, default: str = "") -> str:
    node = root.find(tag)
    return (node.text or "").strip() if node is not None else default


@contextlib.contextmanager
def _client_cert_files(identity: dict[str, str]):
    """Write client cert + key to private temporary files for mutual-TLS requests."""
    with tempfile.TemporaryDirectory(prefix="ss-ml-") as td:
        cert_path = Path(td) / "client.pem"
        key_path = Path(td) / "client.key"
        cert_path.write_text(identity["cert_pem"], encoding="ascii")
        key_path.write_text(identity["key_pem"], encoding="ascii")
        yield (str(cert_path), str(key_path))


def cert_sha256_fingerprint(cert_pem: str) -> str:
    """Return the lowercase 64-hex SHA-256 fingerprint of a PEM X.509 certificate."""
    cert = x509.load_pem_x509_certificate(cert_pem.encode("ascii"))
    return cert.fingerprint(hashes.SHA256()).hex().lower()


def resolve_pinned_fingerprint(
    pinned_cert_sha256: str | None = None,
    server_cert_pem: str | None = None,
) -> str:
    """Resolve and validate a host's pinned SHA-256 certificate fingerprint."""
    fp = str(pinned_cert_sha256 or "").strip().lower().replace(":", "")
    if not fp and server_cert_pem:
        fp = cert_sha256_fingerprint(server_cert_pem)
    if len(fp) != 64 or any(c not in "0123456789abcdef" for c in fp):
        raise MoonlightError(
            "Paired host TLS certificate pin is missing or invalid — re-pair this PC to pin its certificate."
        )
    return fp


class _PinnedCertAdapter(HTTPAdapter):
    """Requests HTTPS adapter pinning the server's exact SHA-256 TLS certificate."""

    def __init__(self, fingerprint_sha256: str):
        self._fp = fingerprint_sha256.lower()
        super().__init__()

    def init_poolmanager(self, *args, **kwargs):
        kwargs["assert_fingerprint"] = self._fp
        kwargs["assert_hostname"] = False
        kwargs["cert_reqs"] = ssl.CERT_NONE
        return super().init_poolmanager(*args, **kwargs)


def _no_answer(exc: requests.RequestException) -> MoonlightError:
    """why the PC didn't answer, in words that fit a TV. a port that opens and
    then says nothing is a hung Apollo, often a second copy left running
    beside the real one; a refused one means it isn't running."""
    # the kind only: the text of some of these carries the whole launch url,
    # and that has the stream's key in it
    logger.info("the PC's streaming app didn't answer: %s", type(exc).__name__)
    if isinstance(exc, requests.exceptions.ReadTimeout):
        return MoonlightError("The PC is on, but Apollo or Sunshine isn't responding. Restart it on the PC "
                              "(if two copies are running, close both first), then try again.")
    if isinstance(exc, requests.exceptions.SSLError):
        return MoonlightError("The PC's identity changed or couldn't be checked. If Apollo or Sunshine was "
                              "reinstalled, pair this PC again in Settings.")
    if isinstance(exc, requests.exceptions.HTTPError):
        return MoonlightError("Apollo or Sunshine refused the request. Check on the PC that SoulSync is "
                              "still paired.")
    return MoonlightError("Couldn't reach the PC. Check that it's on and that Apollo or Sunshine is running.")


def _http_get(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    cert: tuple[str, str] | None = None,
    pinned_fingerprint: str | None = None,
    timeout: float = 5.0,
) -> ET.Element:
    is_https = url.lower().startswith("https://")
    if is_https:
        fp = resolve_pinned_fingerprint(pinned_fingerprint)
        # Sunshine/Apollo uses self-signed TLS certs: verify strictly by pinned SHA-256 fingerprint.
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        session = requests.Session()
        session.mount("https://", _PinnedCertAdapter(fp))
        try:
            resp = session.get(url, params=params, cert=cert, verify=False, timeout=timeout)  # noqa: S501
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise _no_answer(exc) from exc
        finally:
            session.close()
    else:
        try:
            resp = requests.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise _no_answer(exc) from exc
    root = _parse_xml(resp.text)
    if root.attrib.get("status_code") not in (None, "200"):
        msg = root.attrib.get("status_message") or "Host rejected request"
        raise MoonlightError(f"Sunshine/Apollo error ({root.attrib.get('status_code')}): {msg}")
    return root


def probe_sunshine_host(
    host: str,
    *,
    http_port: int = DEFAULT_HTTP_PORT,
    uniqueid: str = "0123456789abcdef",
    timeout: float = 2.5,
) -> dict[str, Any]:
    """Query ``/serverinfo`` on a Sunshine/Apollo/GameStream PC."""
    root = _http_get(
        f"http://{host}:{int(http_port)}/serverinfo",
        params={"uniqueid": uniqueid, "uuid": uuid.uuid4().hex},
        timeout=timeout,
    )
    https_port = int(_xml_text(root, "HttpsPort") or DEFAULT_HTTPS_PORT)
    return {
        "kind": "moonlight",
        "host": host,
        "port": int(http_port),
        "https_port": https_port,
        "name": _xml_text(root, "hostname") or host,
        "uniqueid": _xml_text(root, "uniqueid"),
        "mac_address": _xml_text(root, "mac"),
        "app_version": _xml_text(root, "appversion"),
        "gfe_version": _xml_text(root, "GfeVersion"),
        "server_codec_mode_support": int(_xml_text(root, "ServerCodecModeSupport") or 0),
        "gpu_type": _xml_text(root, "gputype"),
        "current_game": int(_xml_text(root, "currentgame") or 0),
        "paired": _xml_text(root, "PairStatus") == "1",
        "online": True,
    }


def paired_mac(
    host: str,
    identity: dict[str, str],
    *,
    https_port: int = DEFAULT_HTTPS_PORT,
    pinned_cert_sha256: str | None = None,
    server_cert_pem: str | None = None,
    timeout: float = 3.0,
) -> str:
    """the PC's own network address, to wake it with. Sunshine and Apollo say
    it only over the secure connection of somebody they're paired with: the
    open one answers with zeros. '' when it doesn't say"""
    if not identity or not identity.get("cert_pem") or not identity.get("key_pem"):
        return ""
    fp = resolve_pinned_fingerprint(pinned_cert_sha256, server_cert_pem)
    with _client_cert_files(identity) as cert_pair:
        root = _http_get(
            f"https://{host}:{int(https_port)}/serverinfo",
            params={"uniqueid": identity["uniqueid"], "uuid": uuid.uuid4().hex},
            cert=cert_pair,
            pinned_fingerprint=fp,
            timeout=timeout,
        )
    mac = _xml_text(root, "mac")
    return mac if real_mac(mac) else ""


def real_mac(mac: str | None) -> bool:
    """an address a wake-up can be sent to (zeros are nobody's)"""
    text = str(mac or "").strip()
    return bool(_MAC_RE.match(text)) and bool(text.strip("0:-"))


def _build_mdns_ptr_query(service: str) -> bytes:
    header = struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0)
    qname = b"".join(bytes([len(p)]) + p.encode("ascii") for p in service.strip(".").split(".")) + b"\x00"
    return header + qname + struct.pack("!HH", 12, 1)  # QTYPE=PTR(12), QCLASS=IN(1)


def _extract_mdns_ips_and_ports(packet: bytes) -> tuple[set[str], set[int]]:
    """Extract IPv4 A records (type 1) and SRV ports (type 33) from an mDNS response."""
    ips: set[str] = set()
    ports: set[int] = set()
    if len(packet) < 12:
        return ips, ports
    _tid, _flags, qdcount, ancount, nscount, arcount = struct.unpack("!HHHHHH", packet[:12])
    pos = 12

    def skip_name(idx: int) -> int:
        jumps = 0
        while idx < len(packet) and jumps < 16:
            length = packet[idx]
            if length == 0:
                return idx + 1
            if (length & 0xC0) == 0xC0:
                return idx + 2
            idx += 1 + length
            jumps += 1
        return len(packet)

    for _ in range(qdcount):
        pos = skip_name(pos) + 4
        if pos > len(packet):
            return ips, ports
    for _ in range(ancount + nscount + arcount):
        pos = skip_name(pos)
        if pos + 10 > len(packet):
            break
        rtype, _rclass, _ttl, rdlen = struct.unpack("!HHIH", packet[pos : pos + 10])
        pos += 10
        rdata = packet[pos : pos + rdlen]
        pos += rdlen
        if rtype == 1 and rdlen == 4:
            ips.add(socket.inet_ntoa(rdata))
        elif rtype == 33 and rdlen >= 6:
            _prio, _weight, port = struct.unpack("!HHH", rdata[:6])
            if 1024 <= port <= 65535:
                ports.add(port)
    return ips, ports


def _own_addresses() -> list[str]:
    """this machine's LAN addresses (the one a route out uses, and its name's)"""
    out: list[str] = []
    with contextlib.suppress(OSError):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))  # nothing is sent: this only picks the route
            out.append(s.getsockname()[0])
        finally:
            s.close()
    with contextlib.suppress(OSError):
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            out.append(info[4][0])
    return [ip for ip in dict.fromkeys(out) if ip and not ip.startswith(("127.", "169.254."))]


def _answers(ip: str, port: int) -> bool:
    with contextlib.suppress(OSError):
        with socket.create_connection((ip, int(port)), timeout=0.3):
            return True
    return False


def discover_sunshine_hosts(timeout: float = 1.5) -> list[dict[str, Any]]:
    """Discover Sunshine / Apollo PCs on the local LAN via mDNS ``_nvstream._tcp.local.``."""
    found_ips: dict[str, int] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(0.25)
        query = _build_mdns_ptr_query("_nvstream._tcp.local")
        with contextlib.suppress(OSError):
            sock.sendto(query, _MDNS_ADDR)
        deadline = time.monotonic() + max(0.2, float(timeout))
        while time.monotonic() < deadline:
            try:
                data, (sender_ip, _port) = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if b"nvstream" not in data.lower():
                continue
            ips, ports = _extract_mdns_ips_and_ports(data)
            http_port = next((p for p in ports if p != DEFAULT_HTTPS_PORT), DEFAULT_HTTP_PORT)
            for ip in ips or {sender_ip}:
                if ip and not ip.startswith("127."):
                    found_ips.setdefault(ip, http_port)
    finally:
        sock.close()
    # a machine never hears its own announcement: Sunshine or Apollo on the
    # SoulSync server itself is asked for directly
    for ip in _own_addresses():
        if ip not in found_ips and _answers(ip, DEFAULT_HTTP_PORT):
            found_ips[ip] = DEFAULT_HTTP_PORT

    hosts: list[dict[str, Any]] = []
    for ip, port in sorted(found_ips.items()):
        try:
            hosts.append(probe_sunshine_host(ip, http_port=port, timeout=1.5))
        except MoonlightError:
            hosts.append({
                "kind": "moonlight",
                "host": ip,
                "port": port,
                "https_port": DEFAULT_HTTPS_PORT,
                "name": ip,
                "mac_address": "",
                "paired": False,
                "online": True,
            })
    return hosts


def pair_sunshine_host(
    host: str,
    pin: str,
    *,
    identity: dict[str, str] | None = None,
    http_port: int = DEFAULT_HTTP_PORT,
    https_port: int = DEFAULT_HTTPS_PORT,
    timeout: float = 15.0,
    pin_wait: float = 120.0,
) -> dict[str, Any]:
    """Execute the Gen-7+ Sunshine / Apollo 4-digit PIN pairing handshake."""
    pin_str = str(pin or "").strip()
    if not re.fullmatch(r"\d{4}", pin_str):
        raise MoonlightError("PIN must be exactly 4 digits.")

    ident = dict(identity) if identity and identity.get("cert_pem") and identity.get("key_pem") else generate_client_identity()
    uid = ident["uniqueid"]
    base_http = f"http://{host}:{int(http_port)}/pair"
    client_cert = x509.load_pem_x509_certificate(ident["cert_pem"].encode("ascii"))
    client_key = serialization.load_pem_private_key(ident["key_pem"].encode("ascii"), password=None)
    assert isinstance(client_key, rsa.RSAPrivateKey)

    salt = os.urandom(16)
    aes_key = hashlib.sha256(salt + pin_str.encode("ascii")).digest()[:16]

    def pair_call(extra: dict[str, str], wait: float | None = None) -> ET.Element:
        params = {
            "devicename": "SoulSync",
            "updateState": "1",
            "uniqueid": uid,
            "uuid": uuid.uuid4().hex,
            **extra,
        }
        return _http_get(base_http, params=params, timeout=wait or timeout)

    # Step 1: Exchange salt + client cert -> receive server cert
    # Sunshine / Apollo answer this one only once the PIN is typed on their
    # own page: someone has to switch windows and type it first
    r1 = pair_call({
        "phrase": "getservercert",
        "salt": salt.hex(),
        "clientcert": ident["cert_pem"].encode("ascii").hex(),
    }, wait=pin_wait)
    if _xml_text(r1, "paired") != "1":
        raise MoonlightError("Host refused pairing (check if another device is pairing or PIN prompt timed out).")
    plaincert_hex = _xml_text(r1, "plaincert")
    if not plaincert_hex:
        raise MoonlightError("Host did not return its certificate during pairing.")
    server_cert_pem = bytes.fromhex(plaincert_hex).decode("ascii")
    server_cert = x509.load_pem_x509_certificate(server_cert_pem.encode("ascii"))
    server_cert_sha256 = server_cert.fingerprint(hashes.SHA256()).hex().lower()
    server_pub = server_cert.public_key()
    assert isinstance(server_pub, rsa.RSAPublicKey)

    # Step 2: Encrypted client challenge -> server response hash + server challenge
    client_challenge = os.urandom(16)
    r2 = pair_call({"clientchallenge": _aes_ecb_encrypt(aes_key, client_challenge).hex()})
    if _xml_text(r2, "paired") != "1":
        raise MoonlightError("Pairing failed at challenge step (wrong PIN?).")
    resp_enc_hex = _xml_text(r2, "challengeresponse")
    decrypted = _aes_ecb_decrypt(aes_key, bytes.fromhex(resp_enc_hex))
    # SHA-256 hash (32 bytes) + 16-byte server challenge
    if len(decrypted) < 48:
        raise MoonlightError("Unexpected challenge response length from host.")
    server_hash = decrypted[:32]
    server_challenge = decrypted[32:48]

    # Step 3: Send client challenge response -> verify server pairing secret
    client_secret = os.urandom(16)
    client_resp_hash = hashlib.sha256(server_challenge + client_cert.signature + client_secret).digest()
    r3 = pair_call({"serverchallengeresp": _aes_ecb_encrypt(aes_key, client_resp_hash).hex()})
    if _xml_text(r3, "paired") != "1":
        raise MoonlightError("Pairing failed at server challenge verification (wrong PIN?).")
    pairing_secret = bytes.fromhex(_xml_text(r3, "pairingsecret"))
    if len(pairing_secret) <= 16:
        raise MoonlightError("Host returned an incomplete pairing secret.")
    server_secret = pairing_secret[:16]
    server_sig = pairing_secret[16:]
    try:
        server_pub.verify(server_sig, server_secret, padding.PKCS1v15(), hashes.SHA256())
    except Exception as exc:
        raise MoonlightError("Host certificate signature verification failed (possible MITM or wrong PIN).") from exc
    expected_server_hash = hashlib.sha256(client_challenge + server_cert.signature + server_secret).digest()
    if expected_server_hash != server_hash:
        raise MoonlightError("PIN mismatch — server challenge hash did not match.")

    # Step 4: Send signed client pairing secret
    client_sig = client_key.sign(client_secret, padding.PKCS1v15(), hashes.SHA256())
    r4 = pair_call({"clientpairingsecret": (client_secret + client_sig).hex()})
    if _xml_text(r4, "paired") != "1":
        raise MoonlightError("Host rejected client pairing secret.")

    # Step 5: Mutual-TLS final confirmation on HTTPS port (pinned to server_cert_sha256)
    with _client_cert_files(ident) as cert_pair:
        r5 = _http_get(
            f"https://{host}:{int(https_port)}/pair",
            params={
                "devicename": "SoulSync",
                "updateState": "1",
                "phrase": "pairchallenge",
                "uniqueid": uid,
                "uuid": uuid.uuid4().hex,
            },
            cert=cert_pair,
            pinned_fingerprint=server_cert_sha256,
            timeout=timeout,
        )
    if _xml_text(r5, "paired") != "1":
        raise MoonlightError("Host did not confirm mutual-TLS pairing.")

    info: dict[str, Any] = {}
    with contextlib.suppress(MoonlightError):
        info = probe_sunshine_host(host, http_port=http_port, uniqueid=uid, timeout=2.5)
    return {
        "paired": True,
        "identity": ident,
        "server_cert_pem": server_cert_pem,
        "server_cert_sha256": server_cert_sha256,
        "server_info": info,
    }


def fetch_applist(
    host: str,
    identity: dict[str, str],
    *,
    https_port: int = DEFAULT_HTTPS_PORT,
    pinned_cert_sha256: str | None = None,
    server_cert_pem: str | None = None,
    timeout: float = 5.0,
) -> list[dict[str, Any]]:
    """Fetch the list of streamable apps/games from a paired Sunshine/Apollo host."""
    if not identity or not identity.get("cert_pem") or not identity.get("key_pem"):
        raise MoonlightError("Host is not paired.")
    fp = resolve_pinned_fingerprint(pinned_cert_sha256, server_cert_pem)
    with _client_cert_files(identity) as cert_pair:
        root = _http_get(
            f"https://{host}:{int(https_port)}/applist",
            params={"uniqueid": identity["uniqueid"], "uuid": uuid.uuid4().hex},
            cert=cert_pair,
            pinned_fingerprint=fp,
            timeout=timeout,
        )
    apps: list[dict[str, Any]] = []
    for node in root.findall("App"):
        app_id = _xml_text(node, "ID")
        title = _xml_text(node, "AppTitle")
        if not app_id:
            continue
        apps.append({
            "id": app_id,
            "title": title or f"App {app_id}",
            "hdr_supported": _xml_text(node, "IsHdrSupported") == "1",
        })
    return apps


def fetch_app_art(
    host: str,
    identity: dict[str, str],
    app_id: str,
    *,
    https_port: int = DEFAULT_HTTPS_PORT,
    pinned_cert_sha256: str | None = None,
    server_cert_pem: str | None = None,
    timeout: float = 5.0,
) -> bytes | None:
    """an app's own box art from the PC, or None when it has none to give"""
    if not identity or not identity.get("cert_pem") or not identity.get("key_pem"):
        raise MoonlightError("Host is not paired.")
    fp = resolve_pinned_fingerprint(pinned_cert_sha256, server_cert_pem)
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    session = requests.Session()
    session.mount("https://", _PinnedCertAdapter(fp))
    try:
        with _client_cert_files(identity) as cert_pair:
            resp = session.get(
                f"https://{host}:{int(https_port)}/appasset",
                params={"uniqueid": identity["uniqueid"], "uuid": uuid.uuid4().hex,
                        "appid": str(app_id), "AssetType": 2, "AssetIdx": 0},
                cert=cert_pair, verify=False, timeout=timeout)  # noqa: S501 - pinned above
        data = resp.content if resp.ok else b""
    except requests.RequestException as exc:
        raise _no_answer(exc) from exc
    finally:
        session.close()
    return data if 0 < len(data) <= 8 * 1024 * 1024 else None


# which speakers there are, and how many (Limelight.h's own numbers)
SURROUND_AUDIO_INFO = {2: 0x3 << 16 | 2, 6: 0x3F << 16 | 6, 8: 0x63F << 16 | 8}
# the words Moonlight asks for an HDR picture with
HDR_LAUNCH = {
    "hdrMode": "1",
    "clientHdrCapVersion": "0",
    "clientHdrCapSupportedFlagsInUint32": "0",
    "clientHdrCapMetaDataId": "NV_STATIC_METADATA_TYPE_1",
    "clientHdrCapDisplayData": "0x0x0x0x0x0x0x0x0x0x0",
}
# ServerCodecModeSupport: this PC's graphics card makes HEVC in 10 bits
CODEC_HEVC_MAIN10 = 0x200


def launch_app(
    host: str,
    identity: dict[str, str],
    app_id: str,
    *,
    https_port: int = DEFAULT_HTTPS_PORT,
    pinned_cert_sha256: str | None = None,
    server_cert_pem: str | None = None,
    width: int = 1920,
    height: int = 1080,
    fps: int = 60,
    bitrate_kbps: int = 15000,
    resume: bool = False,
    hdr: bool = False,
    audio_channels: int = 2,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Launch (or resume) an app on a paired Sunshine/Apollo PC and return RTSP session details.

    It can take a good ten seconds: when the PC's screens changed since the
    last time (another one, HDR on or off, a new driver), Sunshine and Apollo
    try out every encoder before they answer."""
    if not identity or not identity.get("cert_pem") or not identity.get("key_pem"):
        raise MoonlightError("Host is not paired.")
    fp = resolve_pinned_fingerprint(pinned_cert_sha256, server_cert_pem)
    rikey = os.urandom(16)
    rikeyid = struct.unpack("!I", os.urandom(4))[0] & 0x7FFFFFFF
    verb = "resume" if resume else "launch"
    with _client_cert_files(identity) as cert_pair:
        root = _http_get(
            f"https://{host}:{int(https_port)}/{verb}",
            params={
                "uniqueid": identity["uniqueid"],
                "uuid": uuid.uuid4().hex,
                "appid": str(app_id),
                "mode": f"{int(width)}x{int(height)}x{int(fps)}",
                "additionalStates": "1",
                "sops": "0",
                "rikey": rikey.hex(),
                "rikeyid": str(rikeyid),
                "localAudioPlayMode": "0",
                "surroundAudioInfo": str(SURROUND_AUDIO_INFO.get(int(audio_channels), SURROUND_AUDIO_INFO[2])),
                **(HDR_LAUNCH if hdr else {}),
                "remoteControllersBitmap": "1",
                "gcmap": "1",
                "gcpersist": "0",
            },
            cert=cert_pair,
            pinned_fingerprint=fp,
            timeout=timeout,
        )
    session_url = _xml_text(root, "sessionUrl0") or f"rtsp://{host}:48010"
    return {
        "app_id": str(app_id),
        "session_url": session_url,
        "rikey": rikey.hex(),
        "rikeyid": rikeyid,
        "width": int(width),
        "height": int(height),
        "fps": int(fps),
        "bitrate_kbps": int(bitrate_kbps),
    }


def cancel_app(
    host: str,
    identity: dict[str, str],
    *,
    https_port: int = DEFAULT_HTTPS_PORT,
    pinned_cert_sha256: str | None = None,
    server_cert_pem: str | None = None,
    timeout: float = 5.0,
) -> bool:
    """Ask Sunshine/Apollo to stop the currently running streamed app."""
    if not identity or not identity.get("cert_pem") or not identity.get("key_pem"):
        return False
    try:
        fp = resolve_pinned_fingerprint(pinned_cert_sha256, server_cert_pem)
        with _client_cert_files(identity) as cert_pair:
            root = _http_get(
                f"https://{host}:{int(https_port)}/cancel",
                params={"uniqueid": identity["uniqueid"], "uuid": uuid.uuid4().hex},
                cert=cert_pair,
                pinned_fingerprint=fp,
                timeout=timeout,
            )
        return _xml_text(root, "cancel") == "1"
    except MoonlightError:
        return False


def send_wol(mac_address: str, *, broadcast: str = "255.255.255.255", port: int = 9) -> bool:
    """Broadcast a standard 102-byte Wake-on-LAN magic packet."""
    mac = str(mac_address or "").strip()
    if not _MAC_RE.match(mac):
        raise MoonlightError(f"Invalid MAC address for Wake-on-LAN: {mac!r}")
    raw_mac = bytes.fromhex(re.sub(r"[:-]", "", mac))
    packet = b"\xff" * 6 + raw_mac * 16
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, (broadcast, int(port)))
        return True
    finally:
        sock.close()

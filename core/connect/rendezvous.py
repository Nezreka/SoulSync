"""The rendezvous glue — DESIGN-CONNECT v0, step 7.

Wires the presence client, the certificate machinery and the CT watch
to the rest of SoulSync: the server identity from
:mod:`core.connect.server_key`, the live invite codes from the device
invite table (code_hash is stored there for exactly this), the web
port and LAN addresses from here, and the certificate store in the
connect state dir.

Presence starts once the server has a certificate it can serve: a
sealed answer the app cannot pin is worse than no answer, so until
there is one, start() is a no-op that logs why. Starting is
idempotent — the devices blueprint's configure() calls it and later
calls return the running client.

nothing here waits for let's encrypt. the https listener comes up on a
local self-signed certificate (same key as the public one) at first
start, and every sealed answer, home or relayed, pins whichever one is
served. the app only ever trusts the pin, never a CA, so it works from
anywhere on the local one. what needs the public certificate is a
browser or a third-party client on the connect name, and those get a
certificate warning until it's issued (the port gate refuses tokenless
browsers either way).
"""
from __future__ import annotations

import ipaddress
import logging
import os
import socket
import ssl
import threading
import time

from . import answer as connect_answer
from . import dns_labels
from .acme import CertificateStore, Dns01Broker, RateLimited, RequestsHttp, ensure_certificate as _acme_ensure
from .ctwatch import check_ct_log
from .identity import ServerIdentity
from .presence import PresenceClient

from core.devices_i18n import _t

log = logging.getLogger("soulsync.connect.rendezvous")

DEFAULT_SERVICE_URL = "https://connect.ssync.net"
ZONE = "connect.ssync.net"
DEFAULT_TLS_PORT = 8443
UPNP_CONFIG_KEY = "connect.upnp_enabled"
# the home address the admin's browser used to make a code (#2328): inside
# docker the container only sees its own bridge address, which no phone can
# reach, so the host's address comes from the browser instead
LAN_HINT_KEY = "connect.lan_hint"
_RENEW_INTERVAL_SECONDS = 12 * 3600

_LIVE_SQL = "used_at IS NULL AND cancelled_at IS NULL AND locked_at IS NULL AND expires_at > ?"

_client: PresenceClient | None = None
_https_server = None
_upnp_mapper = None
_runtime_thread: threading.Thread | None = None
_runtime_lock = threading.Lock()
# why setup or the https listener last failed, for Settings > Devices
_runtime_error: str | None = None
_listener_error: str | None = None
_lan_hint: str | None = None
# what the listener serves right now: "public", "local" or "" (not running)
_serving_kind: str = ""
_serving_fp: str = ""
# the 429 the public certificate is waiting out ({until, source, detail})
_public_wait: dict | None = None


def connect_tls_port(config_manager=None) -> int:
    """Port for the dedicated Connect HTTPS listener (default 8443)."""
    env_val = os.environ.get("SOULSYNC_CONNECT_TLS_PORT")
    if env_val:
        try:
            return int(env_val)
        except ValueError:
            pass
    if config_manager is not None:
        try:
            cfg = config_manager.get("connect.tls_port", None)
            if cfg:
                return int(cfg)
        except Exception as exc:  # noqa: BLE001
            log.debug("connect_tls_port config lookup failed: %s", exc)
    return DEFAULT_TLS_PORT


def published_port(config_manager=None) -> int | None:
    """the host side of a docker port mapping for the pairing port, when one
    is set (SOULSYNC_CONNECT_PUBLISHED_PORT or connect.published_port)"""
    env_val = os.environ.get("SOULSYNC_CONNECT_PUBLISHED_PORT")
    if env_val:
        try:
            port = int(env_val)
            if 0 < port < 65536:
                return port
        except ValueError:
            pass
    if config_manager is not None:
        try:
            cfg = int(config_manager.get("connect.published_port", 0) or 0)
            if 0 < cfg < 65536:
                return cfg
        except Exception as exc:  # noqa: BLE001
            log.debug("published port config lookup failed: %s", exc)
    return None


def advertised_tls_port(config_manager=None) -> int:
    """the port apps are told to dial: the pairing port as the network sees
    it. in docker the container listens on 8443 but compose may publish it as
    another host port ("28443:8443"); the answer said 8443 and the app found
    the server but couldn't connect (app issue #1). set SOULSYNC_CONNECT_PUBLISHED_PORT
    (or connect.published_port) to the host side; unset, it's the listener's"""
    return published_port(config_manager) or connect_tls_port(config_manager)


def dns_id(identity: ServerIdentity) -> str:
    """The DNS/cert form of the server's identity: lookup_id[:32] (a
    DNS label holds at most 63 chars; the full lookup_id is 64)."""
    return identity.lookup_id[:32]


def build_address_list(
    identity: ServerIdentity,
    *,
    observed_public_ip: str | None,
    lan_ips: list[str],
    port: int,
    external_port: int | None = None,
) -> list[str]:
    """Ordered candidate URLs for one sealed answer: every candidate
    an HTTPS URL under the server's own certificate name
    (``<ip-label>.<dns_id>.connect.ssync.net``) so the app can pin the
    certificate fingerprint whichever one it reaches. LAN IPv4 first,
    then the observed public IPv4 (using ``external_port`` if UPnP/NAT-PMP
    mapped a different WAN port), then IPv6 forms. No raw-IP or
    plain-HTTP candidates: an address the app cannot verify against
    the pinned fingerprint has no place in the list."""
    server_dns_id = dns_id(identity)
    urls: list[str] = []
    seen: set[str] = set()
    wan_port = external_port if external_port else port

    def add(ip_text: str, use_port: int) -> None:
        try:
            addr = ipaddress.ip_address(ip_text)
        except ValueError:
            return
        if isinstance(addr, ipaddress.IPv4Address):
            label = dns_labels.encode_ipv4_label(str(addr))
        else:
            label = dns_labels.encode_ipv6_label(str(addr))
        host = f"{label}.{server_dns_id}.{ZONE}"
        url = f"https://{host}:{use_port}" if use_port != 443 else f"https://{host}"
        if url not in seen:
            seen.add(url)
            urls.append(url)

    def is_v4(ip_text: str) -> bool:
        try:
            return isinstance(ipaddress.ip_address(ip_text), ipaddress.IPv4Address)
        except ValueError:
            return True  # unparseable entries sort as v4; add() drops them anyway

    for ip in [i for i in lan_ips if is_v4(i)]:
        add(ip, port)
    if observed_public_ip:
        add(observed_public_ip, wan_port)
    for ip in [i for i in lan_ips if not is_v4(i)]:
        add(ip, port)
    return urls


def _is_public_ip(ip_text: str | None) -> bool:
    """True only for globally routable public IPs (rejects RFC1918/Docker proxy IPs like 172.16.x.x)."""
    if not ip_text:
        return False
    try:
        return ipaddress.ip_address(ip_text.strip()).is_global
    except ValueError:
        return False


def _best_public_ip(observed: str | None = None) -> str | None:
    """Pick the real globally routable WAN IP (UPnP IGD external IP or broker observed_ip)."""
    upnp_ip = (
        _upnp_mapper.mapping.external_ip
        if (_upnp_mapper is not None and _upnp_mapper.mapping is not None)
        else None
    )
    if _is_public_ip(upnp_ip):
        return upnp_ip
    if _is_public_ip(observed):
        return observed
    if _client is not None and _is_public_ip(_client.observed_public_ip):
        return _client.observed_public_ip
    return None


def _in_docker() -> bool:
    """True when running inside a Docker/OCI container."""
    return os.path.exists("/.dockerenv") or bool(os.environ.get("DOCKER_CONTAINER"))


def _docker_bridge(ip_text: str, *, in_docker: bool | None = None) -> bool:
    """docker's bridge networks: 172.17.0.0/16 always, plus any container-only
    172.16.0.0/12 bridge (Docker Compose allocates 172.18–172.31/16) when
    running inside a container (#2328, #2348)."""
    try:
        addr = ipaddress.ip_address(ip_text)
    except ValueError:
        return False
    if addr in ipaddress.ip_network("172.17.0.0/16"):
        return True
    inside = _in_docker() if in_docker is None else in_docker
    if inside and addr in ipaddress.ip_network("172.16.0.0/12"):
        return True
    return False


def usable_lan_hint(host: str | None) -> str | None:
    """a browser's host when it is a home ip a phone could reach: private
    or tailnet, not loopback, not docker's default bridge. names are left out."""
    text = (host or "").strip().strip("[]")
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return None
    if addr.is_loopback or addr.is_link_local or addr.is_unspecified or _docker_bridge(text, in_docker=False):
        return None
    from .addresses import is_home_address

    return str(addr) if is_home_address(str(addr)) else None


def remember_lan_hint(host: str | None, config_manager=None) -> None:
    """keep the browser's home address for the sealed answers (#2328)."""
    global _lan_hint
    ip = usable_lan_hint(host)
    if not ip or ip == _lan_hint:
        return
    _lan_hint = ip
    if config_manager is not None:
        try:
            if config_manager.get(LAN_HINT_KEY, "") != ip:
                config_manager.set(LAN_HINT_KEY, ip)
        except Exception:  # noqa: BLE001 - the hint is a nicety
            log.debug("could not save the lan hint", exc_info=True)


def _lan_ips_with_hint(config_manager=None) -> list[str]:
    ips = _local_lan_ips()
    hint = _lan_hint
    if hint is None and config_manager is not None:
        try:
            hint = usable_lan_hint(config_manager.get(LAN_HINT_KEY, "") or "")
        except Exception:  # noqa: BLE001
            hint = None
    if hint:
        # The address the admin's browser actually reached goes first (#2348)
        ips = [hint] + [ip for ip in ips if ip != hint]
    # tailscale on this server: the app tries it after the home ones, under
    # the same pinned certificate (core/connect/tailnet.py)
    from .tailnet import hint_ips

    ips += [ip for ip in hint_ips() if ip not in ips]
    return ips


def _local_lan_ips() -> list[str]:
    ips: set[str] = set()
    try:  # the primary outbound address, the LAN IP other devices use
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 80))  # TEST-NET-1: no traffic is sent (UDP)
            ips.add(sock.getsockname()[0])
    except OSError:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None):
            ip = info[4][0].split("%", 1)[0]
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                continue
            # Skip loopback and IPv6 link-local (fe80::) which aren't usable cross-host
            if addr.is_loopback or addr.is_link_local:
                continue
            ips.add(str(addr))
    except OSError:
        pass
    # docker's bridge address can't be reached from a phone (#2328)
    return sorted(ip for ip in ips if not _docker_bridge(ip))


# -- invite store providers ---------------------------------------------------


def _registrations(db) -> list[tuple[str, int]]:
    now = time.time()
    try:
        with db._get_connection() as conn:  # noqa: SLF001 - same pattern as invite_codes
            rows = conn.execute(
                "SELECT code_hash, expires_at FROM device_invite_codes "
                f"WHERE {_LIVE_SQL}",  # noqa: S608 - a constant
                (now,),
            ).fetchall()
    except Exception:  # noqa: BLE001 - table may not exist on a fresh install
        return []
    return [(r["code_hash"], max(1, int(float(r["expires_at"]) - now))) for r in rows]


def _is_live(db, code_hash_hex: str) -> bool:
    try:
        with db._get_connection() as conn:  # noqa: SLF001
            row = conn.execute(
                "SELECT 1 FROM device_invite_codes "
                f"WHERE code_hash = ? AND {_LIVE_SQL}",  # noqa: S608 - a constant
                (code_hash_hex, time.time()),
            ).fetchone()
    except Exception:  # noqa: BLE001
        return False
    return row is not None


# -- pairing on the home network, no connect service ------------------------------
#
# an app on the same network asks this server directly for the sealed answer the
# connect service would have relayed: the same build_sealed_answer, so the app
# runs the same verification (signature, lookup_id, code_hash inside the payload,
# hpke info bound to the code_hash) and the code stays the authorisation.
#
# nothing that identifies the code crosses the network: the app names it by a
# one-way selector of its code_hash, and only something that knows the
# code_hash can seal an answer the app will open. a box on the network that
# answers instead cannot. the raw code is still only ever sent to /redeem, over
# the pinned https the answer sets up.

LOCAL_SELECTOR_LABEL = b"soulsync-connect-local-selector-v1\n"


def local_selector(code_hash_hex: str) -> str:
    """the name an app gives a code on the home network: 32 hex chars of
    SHA-256(label || code_hash). it reveals neither the code nor its hash."""
    import hashlib

    return hashlib.sha256(LOCAL_SELECTOR_LABEL + str(code_hash_hex).encode("ascii")).hexdigest()[:32]


def local_hello(get_database, config_manager) -> dict | None:
    """what a probe on the home network learns: that this is a SoulSync that
    can pair, and its public fingerprint for the human compare. None until the
    server has a certificate (an answer the app can't pin is worse than none).
    the local one counts: home pairing never waits on Let's Encrypt."""
    identity, store = _identity_and_store(get_database, config_manager)
    if not store.serving_fingerprint():
        return None
    return {"soulsync": True, "v": 1, "fingerprint": identity.fingerprint,
            "lookup_id": identity.lookup_id, "https_port": advertised_tls_port(config_manager)}


def local_answer(get_database, config_manager, selector: str, reply_key: bytes) -> bytes | None:
    """the sealed answer for the live code ``selector`` names, sealed to the
    app's one-time key; None for no such live code, a bad key, or no certificate."""
    import hmac

    sel = str(selector or "").strip().lower()
    if len(sel) != 32 or len(reply_key or b"") != 32:
        return None
    identity, store = _identity_and_store(get_database, config_manager)
    fingerprint = store.serving_fingerprint()
    if not fingerprint:
        return None
    for code_hash_hex, _ttl in _registrations(get_database()):
        if hmac.compare_digest(local_selector(code_hash_hex), sel):
            addresses = build_address_list(
                identity,
                observed_public_ip=_best_public_ip(None),
                lan_ips=_lan_ips_with_hint(config_manager),
                port=advertised_tls_port(config_manager),
                external_port=_upnp_mapper.external_port if _upnp_mapper else None,
            )
            return connect_answer.build_sealed_answer(identity, code_hash_hex, addresses, fingerprint, reply_key)
    return None


# -- lifecycle ------------------------------------------------------------------


def _identity_and_store(get_database, config_manager):
    from .server_key import server_identity, state_dir

    identity = server_identity(get_database(), config_manager)
    return identity, CertificateStore(state_dir())


def start(get_database, config_manager, *, port: int | None = None) -> PresenceClient | None:
    """Start presence if the server has a certificate to serve (the public
    one, or the local one until it's issued). Idempotent."""
    global _client
    if _client is not None:
        return _client
    identity, store = _identity_and_store(get_database, config_manager)
    if not store.serving_fingerprint():
        log.info("connect rendezvous: no TLS certificate yet; presence not started")
        return None
    tls_port = port if port is not None else connect_tls_port(config_manager)
    # what apps dial: the published port when docker maps it elsewhere
    dial_port = published_port(config_manager) or tls_port

    from core.friends import links as friend_links

    db = get_database()
    _client = PresenceClient(
        service_url(config_manager),
        identity,
        registrations_provider=lambda: _registrations(db),
        is_live=lambda code_hash: _is_live(db, code_hash),
        address_provider=lambda observed: build_address_list(
            identity,
            observed_public_ip=_best_public_ip(observed),
            lan_ips=_lan_ips_with_hint(config_manager),
            port=dial_port,
            external_port=_upnp_mapper.external_port if _upnp_mapper else None,
        ),
        # follows the listener: the local one, then the public one once issued
        cert_fingerprint_provider=store.serving_fingerprint,
        links_provider=friend_links.live_hashes,
        is_link=friend_links.is_ours,
        on_link_registered=friend_links.registered,
    )
    _client.start()
    log.info("connect rendezvous: presence started for %s (https port %s)", identity.fingerprint, tls_port)
    return _client


CONNECT_ENVIRON_KEY = "soulsync.via_connect"


def mark_connect(app):
    """the listener's requests, marked so the web app can tell them from a
    home visit (web_server._connect_port_gate): this port is open to the
    internet, so a browser with no paired device must not get the profile
    picker here"""
    def wrapped(environ, start_response):
        environ[CONNECT_ENVIRON_KEY] = True
        return app(environ, start_response)
    return wrapped


CONNECT_MAX_WORKERS = 32
CONNECT_MAX_INFLIGHT = 64
CONNECT_SOCKET_TIMEOUT = 30.0
CONNECT_HANDSHAKE_TIMEOUT = 10.0


def _connect_max_workers() -> int:
    raw = os.environ.get("SOULSYNC_CONNECT_MAX_WORKERS", "").strip()
    if raw:
        try:
            return max(4, min(256, int(raw)))
        except ValueError:
            pass
    return CONNECT_MAX_WORKERS


def _make_connect_https_server(host: str, port: int, wsgi_app, ssl_context: ssl.SSLContext):
    """Bounded thread-pool HTTPS WSGI server for the internet-facing Connect
    listener. Replaces raw werkzeug make_server(threaded=True), which spawned
    an unbounded OS thread per incoming socket with no timeout or shedding."""
    from concurrent.futures import ThreadPoolExecutor
    from werkzeug.serving import ThreadedWSGIServer

    from core.closing_handler import PatientRequestHandler

    max_workers = _connect_max_workers()
    max_inflight = max(max_workers, CONNECT_MAX_INFLIGHT)

    class _BoundedConnectHTTPSServer(ThreadedWSGIServer):
        allow_reuse_address = True
        daemon_threads = True
        request_queue_size = 64

        def __init__(self, *args, **kwargs):
            self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="ConnectHttps")
            self._inflight = threading.BoundedSemaphore(max_inflight)
            super().__init__(*args, **kwargs)
            if isinstance(self.socket, ssl.SSLSocket):
                # in the worker, not in accept(): see shake_hands
                self.socket.do_handshake_on_connect = False

        def shake_hands(self, request, client_address) -> bool:
            """The TLS handshake, on the thread that serves the connection.
            accept() did it for all of them, and one client that connected and
            said nothing kept everybody else waiting. It also clears what the
            last client left behind: OpenSSL keeps its errors per thread, the
            threads here serve many clients, and Python forgot to clear the
            one of a client that hung up (gh-158313, never fixed in 3.11). The
            next phone on that thread was cut off for it."""
            if not isinstance(request, ssl.SSLSocket):
                return True
            try:
                request.settimeout(CONNECT_HANDSHAKE_TIMEOUT)
                request.do_handshake()
                request.settimeout(CONNECT_SOCKET_TIMEOUT)
            except OSError as exc:  # gone, silent, or not tls at all
                log.debug("connect https: no handshake with %s: %s", client_address[0], exc)
                return False
            return True

        def process_request(self, request, client_address):
            if not self._inflight.acquire(blocking=False):
                log.warning("connect https: concurrency limit (%d) reached; dropping %s",
                            max_inflight, client_address[0] if client_address else "?")
                self.shutdown_request(request)
                return
            try:
                request.settimeout(CONNECT_SOCKET_TIMEOUT)
            except OSError:
                pass

            def _run():
                try:
                    if self.shake_hands(request, client_address):
                        self.process_request_thread(request, client_address)
                    else:
                        self.shutdown_request(request)
                finally:
                    self._inflight.release()

            try:
                self._pool.submit(_run)
            except RuntimeError:
                self._inflight.release()
                self.shutdown_request(request)

        def server_close(self):
            try:
                super().server_close()
            finally:
                self._pool.shutdown(wait=False, cancel_futures=True)

    return _BoundedConnectHTTPSServer(host, port, wsgi_app, handler=PatientRequestHandler, ssl_context=ssl_context)


def _start_https_listener(app, store: CertificateStore, host: str, port: int) -> None:
    """Start (or restart on cert renewal) the dedicated Connect HTTPS listener,
    on the public certificate when there is one, the local one until then."""
    global _https_server, _listener_error, _serving_kind, _serving_fp
    kind, chain_path = store.serving()
    if chain_path is None:
        raise RuntimeError("no certificate to serve yet")
    fingerprint = store.serving_fingerprint()
    if _https_server is not None:
        try:
            _https_server.shutdown()
            _https_server.server_close()
        except Exception as exc:  # noqa: BLE001
            log.debug("connect https listener shutdown failed: %s", exc)
        _https_server = None
        _serving_kind, _serving_fp = "", ""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(chain_path), keyfile=str(store.key_path))

    try:
        srv = _make_connect_https_server(host, port, mark_connect(app), ctx)
    except OSError as exc:
        _listener_error = _t("pairing.listenerError", f"port {port} could not be opened: {exc}",
                             port=port, exc=exc)[:200]
        raise
    _listener_error = None
    _https_server = srv
    _serving_kind, _serving_fp = kind, fingerprint
    threading.Thread(target=srv.serve_forever, daemon=True, name="ConnectHttpsListener").start()
    log.info("connect https: listening on https://%s:%s (%s cert %s)", host, port, kind, fingerprint[:12])


def _serve_current(app, store: CertificateStore, host: str, port: int) -> None:
    """(re)start the listener when what it should serve changed: first start,
    the public certificate arriving, a renewal, a remade local one."""
    if _https_server is None or store.serving_fingerprint() != _serving_fp:
        _start_https_listener(app, store, host, port)


def upnp_enabled(config_manager=None) -> bool:
    """Whether automatic UPnP IGD / NAT-PMP port forwarding is opted in (default: False)."""
    if config_manager is None:
        return False
    try:
        return bool(config_manager.get(UPNP_CONFIG_KEY, False))
    except Exception:  # noqa: BLE001
        return False


def _game_udp_range() -> tuple[int, int] | None:
    """Configured game-streaming UDP port range for UPnP forwarding, if any."""
    try:
        from core.data_dir import games_db_path
        from core.games.stream_network import env_port_range, parse_port_range

        db_path = games_db_path()
        if db_path and os.path.isfile(db_path):
            import contextlib
            import sqlite3

            with contextlib.closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)) as conn:
                row = conn.execute(
                    "SELECT value FROM game_settings WHERE key = ?",
                    ("stream_udp_ports",),
                ).fetchone()
            if row and row[0]:
                parsed = parse_port_range(row[0])
                if parsed:
                    return parsed
        return env_port_range()
    except Exception:  # noqa: BLE001
        return None


def upnp_status(config_manager=None) -> dict:
    """Live status of automatic UPnP / NAT-PMP port forwarding for Settings > Devices."""
    enabled = upnp_enabled(config_manager)
    tls_port = connect_tls_port(config_manager)
    m = _upnp_mapper.mapping if _upnp_mapper is not None else None
    udp_ports = _upnp_mapper.udp_ports if (enabled and _upnp_mapper is not None) else []
    return {
        "enabled": enabled,
        "active": bool(enabled and m is not None),
        "method": m.method if (enabled and m is not None) else None,
        "external_ip": m.external_ip if (enabled and m is not None) else None,
        "external_port": m.external_port if (enabled and m is not None) else None,
        "internal_port": tls_port,
        "udp_ports": udp_ports,
        # turned on, but nothing listens yet to open the router for
        "waiting_for_certificate": bool(enabled and _upnp_mapper is None and not _serving_kind),
    }


def set_upnp_enabled(enabled: bool, get_database, config_manager) -> dict:
    """Toggle automatic UPnP / NAT-PMP port forwarding immediately and persist."""
    global _upnp_mapper
    want = bool(enabled)
    config_manager.set(UPNP_CONFIG_KEY, want)
    tls_port = connect_tls_port(config_manager)
    if want:
        _, store = _identity_and_store(get_database, config_manager)
        if not store.serving_fingerprint():
            # nothing listens yet: the runtime opens it once something does
            return upnp_status(config_manager)
        if _upnp_mapper is None:
            from .upnp import UpnpPortMapper

            _upnp_mapper = UpnpPortMapper(
                tls_port,
                cert_fingerprint_provider=store.serving_fingerprint,
                udp_range_provider=_game_udp_range,
            )
            _upnp_mapper.start()
        elif _upnp_mapper.mapping is None:
            _upnp_mapper.map_once()
    else:
        if _upnp_mapper is not None:
            _upnp_mapper.stop()
            _upnp_mapper = None
    return upnp_status(config_manager)


def start_runtime(app, get_database, config_manager) -> None:
    """Background Connect bootstrap: obtain/renew the wildcard TLS cert, start
    the dedicated HTTPS listener, and connect the rendezvous WebSocket.

    Safe to call once from start_runtime_services(); never blocks startup and
    skips automatically inside pytest or when SOULSYNC_CONNECT_DISABLE=1.
    """
    global _runtime_thread
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("SOULSYNC_CONNECT_DISABLE") == "1":
        return
    with _runtime_lock:
        if _runtime_thread is not None:
            return

        def _worker() -> None:
            host = os.environ.get("SOULSYNC_WEB_BIND_HOST", "0.0.0.0")
            tls_port = connect_tls_port(config_manager)
            backoff = _FIRST_BACKOFF
            while True:
                pause, backoff = runtime_step(app, get_database, config_manager, host, tls_port, backoff)
                time.sleep(pause)

        _runtime_thread = threading.Thread(target=_worker, daemon=True, name="ConnectRuntime")
        _runtime_thread.start()


_FIRST_BACKOFF = 15
_MAX_BACKOFF = 3600


def runtime_step(app, get_database, config_manager, host: str, tls_port: int,
                 backoff: float) -> tuple[float, float]:
    """one pass of the connect runtime. returns (seconds to sleep, next backoff).

    the local certificate and the listener first, then the app's way in from
    anywhere (upnp, presence), none of which wait on let's encrypt: the app
    pins. then the public certificate, which the listener swaps to when it
    lands. a 429 sleeps until its retry time, never in a 15 second loop."""
    global _runtime_error, _public_wait
    try:
        identity, store = _identity_and_store(get_database, config_manager)
    except Exception as exc:  # noqa: BLE001
        _runtime_error = (str(exc).strip() or type(exc).__name__)[:200]
        log.warning("connect runtime: no server identity yet (%s); retrying in %ss", exc, backoff)
        return backoff, min(backoff * 2, _MAX_BACKOFF)
    try:
        store.ensure_local_certificate(dns_id(identity))
        _serve_current(app, store, host, tls_port)
    except Exception as exc:  # noqa: BLE001 - the public half still gets its go
        log.warning("connect: home pairing listener not up (%s)", exc)
    if _https_server is not None:
        try:
            _start_app_reach(get_database, config_manager, store, tls_port)
        except Exception as exc:  # noqa: BLE001 - retried next pass
            log.warning("connect: presence/upnp not started (%s)", exc)

    def pause(seconds: float) -> float:
        # a listener that didn't open gets another try soon, whatever else waits
        return min(seconds, backoff) if _https_server is None else seconds

    try:
        ensure_certificate(get_database, config_manager)
        if store.fingerprint():
            _serve_current(app, store, host, tls_port)
            _start_app_reach(get_database, config_manager, store, tls_port)
        _runtime_error = None
        _public_wait = None
        return pause(_RENEW_INTERVAL_SECONDS), _FIRST_BACKOFF
    except RateLimited as exc:
        _public_wait = {"until": exc.until, "source": exc.source, "detail": str(exc)[:300]}
        _runtime_error = (str(exc).strip() or "rate limited")[:200]
        wait = max(60.0, min(exc.until - time.time(), _RENEW_INTERVAL_SECONDS))
        return pause(wait), _FIRST_BACKOFF
    except Exception as exc:  # noqa: BLE001
        _runtime_error = (str(exc).strip() or type(exc).__name__)[:200]
        log.warning("connect runtime: setup attempt failed (%s); retrying in %ss", exc, backoff)
        return backoff, min(backoff * 2, _MAX_BACKOFF)


def _start_app_reach(get_database, config_manager, store: CertificateStore, tls_port: int) -> None:
    """upnp (when turned on) and presence, on whatever certificate is served."""
    global _upnp_mapper
    if upnp_enabled(config_manager) and _upnp_mapper is None:
        from .upnp import UpnpPortMapper

        _upnp_mapper = UpnpPortMapper(
            tls_port,
            cert_fingerprint_provider=store.serving_fingerprint,
            udp_range_provider=_game_udp_range,
        )
        _upnp_mapper.start()
    start(get_database, config_manager, port=tls_port)


def serving_kind() -> str:
    """"public", "local", or "" when the listener isn't up."""
    return _serving_kind if _https_server is not None else ""


def public_address(get_database, config_manager) -> str | None:
    """this server's address from the internet, for any browser: only while the
    connect port serves a certificate browsers trust. whether the router lets
    anyone in is another question (core/connect/remote_guide.py)."""
    if serving_kind() != "public":
        return None
    observed = _best_public_ip()
    if not observed:
        return None
    try:
        identity, _store = _identity_and_store(get_database, config_manager)
        urls = build_address_list(
            identity, observed_public_ip=observed, lan_ips=[], port=advertised_tls_port(config_manager),
            external_port=_upnp_mapper.external_port if _upnp_mapper else None)
    except Exception:  # noqa: BLE001 - no address is an answer
        log.debug("no public address", exc_info=True)
        return None
    return urls[0] if urls else None


def current_addresses(get_database, config_manager) -> list[str]:
    """Return the server's live LAN + WAN Connect candidate URLs (for /api/devices/me)."""
    try:
        identity, store = _identity_and_store(get_database, config_manager)
        if not store.serving_fingerprint():
            return []
        tls_port = advertised_tls_port(config_manager)
        observed = _best_public_ip()
        ext_port = _upnp_mapper.external_port if _upnp_mapper else None
        return build_address_list(
            identity,
            observed_public_ip=observed,
            lan_ips=_lan_ips_with_hint(config_manager),
            port=tls_port,
            external_port=ext_port,
        )
    except Exception:  # noqa: BLE001
        return []


def _wait_words(wait: dict | None, *, now: float | None = None) -> str:
    """the 429 in plain words: who said wait, until when, and that it's automatic."""
    if not wait:
        return ""
    import datetime as _dt

    now = time.time() if now is None else now
    left = max(0.0, float(wait["until"]) - now)
    when = _dt.datetime.fromtimestamp(float(wait["until"]), _dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if left >= 5400:
        hours = round(left / 3600)
        span = _t("pairing.status.wait.spanHours", f"about {hours} hours", hours=hours)
    elif left >= 90:
        minutes = round(left / 60)
        span = _t("pairing.status.wait.spanMinutes", f"about {minutes} minutes", minutes=minutes)
    else:
        span = _t("pairing.status.wait.spanMinute", "a minute")
    if wait.get("source") == "broker":
        who = _t("pairing.status.wait.who.broker",
                 "The pairing service asked SoulSync to slow down getting its public certificate")
    else:
        who = _t("pairing.status.wait.who.letsEncrypt",
                 "Let's Encrypt's weekly limit for new ssync.net certificates was reached")
    return _t("pairing.status.wait.sentence",
              f"{who}, so SoulSync asks again in {span} ({when}). It does that by itself.",
              who=who, span=span, when=when)


def service_url(config_manager) -> str:
    """the connect service this server uses: production unless
    connect.service_url names another (staging)."""
    try:
        return config_manager.get("connect.service_url", "") or DEFAULT_SERVICE_URL
    except Exception:  # noqa: BLE001 - config shape varies in tests
        return DEFAULT_SERVICE_URL


def serving_certificate(get_database, config_manager) -> str | None:
    """the fingerprint of the certificate the connect port serves now."""
    _, store = _identity_and_store(get_database, config_manager)
    return store.serving_fingerprint()


def _require_login(config_manager) -> bool:
    try:
        return bool(config_manager.get("security.require_login", False)) if config_manager is not None else False
    except Exception:  # noqa: BLE001
        return False


def browser_from_outside(config_manager, certificate: str | None, waiting: str = "") -> dict:
    """what a browser away from home still needs, only the missing part.

    the port gate (web_server._connect_port_gate) refuses tokenless browsers
    on the connect port unless Require sign-in is on, and a browser checks CA
    trust, so it also needs the public certificate. the app needs neither:
    it pins."""
    login = _require_login(config_manager)
    public = certificate == "public"
    if login and public:
        return {"ready": True, "words": ""}
    if not login:
        words = _t("pairing.status.browser.signIn",
                   "To use a browser from outside, turn on Require sign-in in Settings > Security.")
        if not public:
            words += _t("pairing.status.browser.needsCert",
                        " A browser also needs the public certificate, which isn't issued yet")
            if waiting:
                words += (_t("pairing.status.browser.warningThenWithWait",
                             " (until then it shows a certificate warning). ") + waiting)
            else:
                words += _t("pairing.status.browser.warningThen",
                            " (until then it shows a certificate warning).")
        return {"ready": False, "words": words.strip()}
    words = _t("pairing.status.browser.waitingForCert",
               "Browser access from outside waits for the public certificate "
               "(until then a browser shows a certificate warning).")
    if waiting:
        words += " " + waiting
    return {"ready": False, "words": words}


def pairing_status(get_database, config_manager) -> dict:
    """where pairing stands, in words, for Settings > Devices (#2328).

    state is one of: connected, connecting (no link to the pairing
    service right now), setting_up (no certificate to serve yet), displaced
    (another copy of this server took over), off (turned off, or the
    pairing runtime never started). ``ready`` is true only when a phone can
    find this server with a code through the pairing service right now.
    ``home_ready`` is true when a phone at home can pair directly (the
    listener is up, on the public or the local certificate). ``certificate``
    says which one it serves. ``listening`` says whether the https port the
    app connects to is open on this machine. ``public_wait_until`` is set
    while a 429 is being waited out."""
    tls_port = connect_tls_port(config_manager)
    listening = _https_server is not None
    wait = _public_wait
    store = None
    try:
        _, store = _identity_and_store(get_database, config_manager)
        if wait is None:
            wait = store.wait()
    except Exception:  # noqa: BLE001
        store = None
    base = {"tls_port": tls_port, "listening": listening,
            "listener_error": _listener_error, "error": None,
            "home_ready": listening and bool(_serving_kind),
            "certificate": (_serving_kind or None) if listening else None,
            "public_wait_until": float(wait["until"]) if wait else None,
            "public_wait_source": (wait.get("source") or None) if wait else None}
    if os.environ.get("SOULSYNC_CONNECT_DISABLE") == "1":
        return {**base, "state": "off", "ready": False, "home_ready": False,
                "words": _t("pairing.status.offDisabled",
                            "Pairing is turned off on this server (SOULSYNC_CONNECT_DISABLE=1). "
                            "Remove that setting and restart SoulSync.")}
    waiting = _wait_words(wait)
    browser = browser_from_outside(config_manager, base["certificate"], waiting)
    base["browser_ready"] = browser["ready"]
    local_note = ""
    if base["certificate"] == "local":
        local_note = _t("pairing.status.localNoteAppAnywhere", " The app works from anywhere now.")
    if browser["words"] and base["certificate"]:
        local_note += " " + browser["words"]
    if _client is not None:
        st = _client.state()
        if st["state"] == "connected":
            return {**base, "state": "connected", "ready": True,
                    "words": _t("pairing.status.connected", "Connected to the pairing service.") + local_note}
        if st["state"] == "displaced":
            return {**base, "state": "displaced", "ready": False,
                    "words": _t("pairing.status.displaced",
                                "Another copy of this server took over pairing (a restored backup "
                                "running alongside this one?). Stop the other copy, then restart SoulSync.")}
        home = (_t("pairing.status.connectingHome", " At home the app still finds it directly.")
                if base["home_ready"] else "")
        return {**base, "state": "connecting", "ready": False, "error": st.get("error"),
                "words": _t("pairing.status.connecting",
                            "Not connected to the pairing service right now, so away from home the app "
                            "can't find this server. SoulSync keeps trying; codes made now start working "
                            "once it connects. Check this server can reach connect.ssync.net.")
                         + home + local_note}
    has_cert = False
    try:
        has_cert = bool(store and store.fingerprint())
    except Exception:  # noqa: BLE001
        has_cert = False
    if _runtime_thread is None and not has_cert and not base["home_ready"]:
        return {**base, "state": "off", "ready": False,
                "words": _t("pairing.status.notStarted",
                            "Pairing hasn't started on this server. Restart SoulSync.")}
    if base["home_ready"] and base["certificate"] == "local":
        # presence is starting (or retrying) on the local certificate
        return {**base, "state": "setting_up", "ready": False, "error": _runtime_error,
                "words": _t("pairing.status.usingLocalCert",
                            "Home pairing works now. It uses a local certificate until the public one "
                            "is issued.") + local_note}
    if waiting:
        return {**base, "state": "setting_up", "ready": False, "error": _runtime_error,
                "words": waiting}
    return {**base, "state": "setting_up", "ready": False, "error": _runtime_error,
            "words": _t("pairing.status.settingUp",
                        "Still setting up pairing: getting this server's certificate. This takes a "
                        "minute after the first start; it needs to reach connect.ssync.net.")}


def app_targets(config_manager) -> list[dict]:
    """the addresses a paired app will try, as plain ip and port, home ones
    first: what the sealed answer carries, for the admin to read (#2328)."""
    tls_port = advertised_tls_port(config_manager)
    out: list[dict] = []
    for ip in _lan_ips_with_hint(config_manager):
        try:
            if isinstance(ipaddress.ip_address(ip), ipaddress.IPv6Address):
                continue  # the v4 ones are the readable, likely ones
        except ValueError:
            continue
        out.append({"ip": ip, "port": tls_port, "home": True})
    public = _best_public_ip()
    if public:
        ext = _upnp_mapper.external_port if _upnp_mapper else None
        out.append({"ip": public, "port": ext or tls_port, "home": False})
    return out


def register_created(code_hash_hex: str, ttl_seconds: int) -> None:
    if _client is not None:
        _client.register_code(code_hash_hex, ttl_seconds)


def report_redeemed(code_hash_hex: str) -> None:
    if _client is not None:
        _client.report_redeemed(code_hash_hex)


# -- section 11: device-started short codes (core/connect/device_link.py) -------

def device_codes_available() -> bool:
    """the service is connected and says it hands out short codes"""
    return _client is not None and _client.device_codes_available()


def claim_short_code(short_code: str) -> dict | None:
    return _client.claim(short_code) if _client is not None else None


def approve_short_code(request_id: str, short_code: str, session_hash_hex: str,
                       device_public_raw: bytes, grant: str) -> bool:
    if _client is None:
        return False
    sealed = _client.seal_for_device(session_hash_hex, device_public_raw, grant)
    _client.approve(request_id, short_code, sealed)
    return True


def deny_short_code(short_code: str) -> None:
    if _client is not None:
        _client.deny(short_code)


# -- section 12: friend servers (core/friends/links.py) ---------------------------

def server_links_available() -> bool:
    """the service is connected and keeps link registrations"""
    return _client is not None and _client.server_links_available()


def register_link(link_hash_hex: str) -> None:
    if _client is not None:
        _client.register_link(link_hash_hex)


def unregister_link(link_hash_hex: str) -> None:
    if _client is not None:
        _client.unregister_link(link_hash_hex)


def ensure_certificate(get_database, config_manager) -> bool:
    """Obtain/renew the wildcard certificate (under 30 days left)."""
    identity, store = _identity_and_store(get_database, config_manager)
    http = RequestsHttp()
    broker = Dns01Broker(service_url(config_manager), identity, http)
    return _acme_ensure(
        store,
        dns_id_value=dns_id(identity),
        broker=broker,
        http=http,
        account_key=store.load_account_key(),
    )


def check_ct(get_database, config_manager) -> list[dict]:
    """CT-watch this server's own name; returns unexpected certs."""
    identity, store = _identity_and_store(get_database, config_manager)
    http = RequestsHttp()
    return check_ct_log(dns_id(identity), store.known_serials(), http.get)


def _reset_for_tests() -> None:
    global _client, _lan_hint, _runtime_error, _listener_error, _serving_kind, _serving_fp, _public_wait
    global _https_server, _upnp_mapper
    _client = None
    _upnp_mapper = None
    _lan_hint = None
    _runtime_error = None
    _listener_error = None
    _public_wait = None
    if _https_server is not None:
        try:
            _https_server.shutdown()
        except Exception:  # noqa: BLE001
            log.debug("test listener shutdown failed", exc_info=True)
    _https_server = None
    _serving_kind = ""
    _serving_fp = ""

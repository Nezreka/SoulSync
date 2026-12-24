"""How a game stream reaches a device across Docker's bridge network (#2852).

In Docker's default bridge network the game host only knows its container
address (172.x) and picks a random UDP port per stream, so the WebRTC answer
offers a device nothing it can reach: signaling works, no media flows, and
the host waits at frame 0 for a viewer that never connects.

The fix is the usual one for a WebRTC server in a container: a fixed UDP
port range the user publishes (-p 50000-50019:50000-50019/udp) and, on each
host candidate in that range, a copy carrying the address the device
already reaches SoulSync at (the request's own host, or one the user sets).
Docker's port mapping keeps the port, so the copy is the path that works.

When neither is set and the answer only has addresses the device can't
reach, the offer reply carries a plain-words hint the player shows in place
of a bare timeout.
"""

from __future__ import annotations

import contextlib
import ipaddress
import os
import re
import socket
import time

# the env twins of the two settings, for compose files (the setting wins when both are set)
ENV_UDP_PORTS = "SOULSYNC_GAMES_UDP_PORTS"
ENV_ADVERTISE = "SOULSYNC_GAMES_ADVERTISE_ADDRESS"

# a range wide enough for every stream at once, narrow enough to publish
MAX_RANGE_SPAN = 1000

_CANDIDATE = re.compile(
    r"^a=candidate:(?P<foundation>\S+) (?P<component>\d+) (?P<transport>\S+) (?P<priority>\d+) "
    r"(?P<address>\S+) (?P<port>\d+) typ (?P<type>\S+)(?P<rest>.*)$"
)

# Docker's default address pools: the bridge (172.17.0.0/16) and compose networks
_DOCKER_POOLS = (ipaddress.ip_network("172.16.0.0/12"),)

NETWORK_HINT = (
    "The stream couldn't reach your device. SoulSync looks to be running in Docker's bridge network, "
    "so the game host only offers its container address. Publish a UDP port range on the container "
    "(for example -p 50000-50019:50000-50019/udp), then set Settings > Connections > Games > Stream UDP "
    "ports to 50000-50019. Or run the container with network_mode: host."
)

CLOUDFLARE_GAME_HINT = (
    "Cloudflare Tunnel only carries HTTP/TCP and cannot relay WebRTC game media (UDP). "
    "To stream games remotely, connect over Tailscale, configure a TURN server in Settings > Connections > Games, "
    "or forward your Stream UDP ports directly on your router."
)


def parse_port_range(raw: object) -> tuple[int, int] | None:
    """'50000-50019' (or one port, '50000') as (first, last); None when blank or invalid"""
    s = str(raw or "").strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d{1,5})\s*(?:[-:]\s*(\d{1,5}))?", s)
    if not m:
        return None
    first = int(m.group(1))
    last = int(m.group(2) or m.group(1))
    if not (1024 <= first <= last <= 65535) or last - first + 1 > MAX_RANGE_SPAN:
        return None
    return first, last


def normalize_port_range(raw: object) -> str:
    """the stored form: 'first-last', or '' when blank or invalid (invalid never half-saves)"""
    rng = parse_port_range(raw)
    return f"{rng[0]}-{rng[1]}" if rng else ""


def normalize_address(raw: object) -> str:
    """an IPv4 address as typed, or '' (a hostname or IPv6 can't stand in an ICE candidate copy here)"""
    s = str(raw or "").strip()
    return s if _ipv4(s) is not None else ""


def env_port_range() -> tuple[int, int] | None:
    return parse_port_range(os.environ.get(ENV_UDP_PORTS))


def env_address() -> str:
    return normalize_address(os.environ.get(ENV_ADVERTISE))


def request_address(host_header: str | None) -> str:
    """the IPv4 the device used to reach SoulSync (its Host header), or '' for a name or localhost"""
    host = str(host_header or "").strip()
    if not host or host.startswith("["):
        return ""
    host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    ip = _ipv4(host)
    if ip is None or ip.is_loopback or ip.is_unspecified:
        return ""
    return host


# Explicit local-network ranges (avoid Python 3.12 ip.is_private, which
# returns True for RFC 5737 documentation/reserved nets and CGNAT).
_LAN_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


_IPV6_PREFIX_CACHE: tuple[float, tuple[ipaddress.IPv6Network, ...]] = (0.0, ())
_IPV6_PREFIX_TTL = 60.0


def _local_ipv6_prefixes() -> tuple[ipaddress.IPv6Network, ...]:
    """Server's local global IPv6 /64 prefixes (cached 60 s) so dual-stack
    home devices reaching the server over their ISP-delegated IPv6 /64 are
    recognized as LAN clients rather than remote WAN traffic."""
    global _IPV6_PREFIX_CACHE
    now = time.monotonic()
    ts, cached = _IPV6_PREFIX_CACHE
    if ts and now - ts < _IPV6_PREFIX_TTL:
        return cached
    prefixes: list[ipaddress.IPv6Network] = []
    seen: set[str] = set()
    with contextlib.suppress(OSError):
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET6):
            raw = str(info[4][0]).split("%", 1)[0]
            try:
                addr = ipaddress.IPv6Address(raw)
            except ValueError:
                continue
            if addr.is_loopback or addr.is_link_local or addr.is_private or addr.is_multicast:
                continue
            net = ipaddress.IPv6Network(f"{addr}/64", strict=False)
            key = str(net)
            if key not in seen:
                seen.add(key)
                prefixes.append(net)
    result = tuple(prefixes)
    _IPV6_PREFIX_CACHE = (now, result)
    return result


def is_lan_client(client_ip: str | None, *, via_cloudflare: bool = False) -> bool:
    """True when the connecting client is on the local private LAN (not WAN,
    not Cloudflare Tunnel, and not Tailscale). Includes dual-stack global IPv6
    clients sharing a /64 prefix with one of the server's own interfaces."""
    if via_cloudflare or not client_ip:
        return False
    text = str(client_ip).strip().strip("[]").split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_link_local:
        return True
    with contextlib.suppress(Exception):
        from core.connect.tailnet import is_tailnet_ip
        if is_tailnet_ip(text):
            return False
    if any(ip in net for net in _LAN_NETS):
        return True
    if isinstance(ip, ipaddress.IPv6Address):
        return any(ip in net for net in _local_ipv6_prefixes())
    return False


def resolve_advertise_address(
    explicit_address: str | None,
    host_header: str | None,
    *,
    client_ip: str = "",
    via_cloudflare: bool = False,
) -> str:
    """Pick the IPv4 address to advertise in rewritten Docker ICE candidates.

    Order:
    1. Explicit ``stream_advertise_address`` setting / env var.
    2. Raw IPv4 in the HTTP ``Host`` header (existing LAN direct-IP path).
    3. When ``Host`` is a hostname (``*.ts.net``, ``*.connect.ssync.net``,
       custom domain, ``soulsync.local``):
       - Tailscale client / ``.ts.net`` host -> server's Tailscale IPv4.
       - Remote client (public IP or Cloudflare) -> server's observed public IPv4.
       - Local LAN client -> server's primary non-Docker LAN IPv4.
    """
    explicit = normalize_address(explicit_address)
    if explicit:
        return explicit
    direct = request_address(host_header)
    if direct:
        return direct
    host_name = str(host_header or "").strip().lower()
    if ":" in host_name and not host_name.startswith("["):
        host_name = host_name.rsplit(":", 1)[0]
    with contextlib.suppress(Exception):
        from core.connect.tailnet import hint_ips, is_tailnet_ip
        if host_name.endswith(".ts.net") or is_tailnet_ip(client_ip or ""):
            for tip in hint_ips():
                if _ipv4(tip) is not None:
                    return tip
    if not is_lan_client(client_ip, via_cloudflare=via_cloudflare):
        with contextlib.suppress(Exception):
            from core.connect import rendezvous as RV
            pub = RV._best_public_ip()  # noqa: SLF001
            if pub and _ipv4(pub) is not None:
                return pub
    with contextlib.suppress(Exception):
        from core.connect.upnp import primary_lan_ip
        lan = primary_lan_ip()
        ip = _ipv4(lan) if lan else None
        if ip is not None and not any(ip in pool for pool in _DOCKER_POOLS):
            return str(ip)
    return ""


def _ipv4(s: str):
    try:
        ip = ipaddress.ip_address(s)
    except ValueError:
        return None
    return ip if ip.version == 4 else None


def _host_candidates(sdp: str):
    for line in sdp.splitlines():
        m = _CANDIDATE.match(line.strip())
        if m and m.group("type") == "host":
            yield m


def advertise(sdp: str, address: str, ports: tuple[int, int] | None) -> str:
    """the answer with a copy of each host candidate in the published range, on ``address``.

    The copy keeps the port (Docker maps it one to one) and ranks just under
    its original, so a device that can reach the container directly still
    uses that. Nothing changes without both an address and a range, or when
    the candidate already carries the address.
    """
    if not sdp or not ports or _ipv4(address) is None:
        return sdp
    first, last = ports
    newline = "\r\n" if "\r\n" in sdp else "\n"
    out: list[str] = []
    seen: set[tuple[str, str, str]] = set()
    for line in sdp.split(newline):
        out.append(line)
        m = _CANDIDATE.match(line)
        if not m or m.group("type") != "host" or _ipv4(m.group("address")) is None:
            continue
        port = int(m.group("port"))
        if not (first <= port <= last) or m.group("address") == address:
            continue
        key = (m.group("component"), m.group("transport").lower(), m.group("port"))
        if key in seen:
            continue
        seen.add(key)
        priority = max(1, int(m.group("priority")) - 1)
        out.append(
            f"a=candidate:{m.group('foundation')}a {m.group('component')} {m.group('transport')} "
            f"{priority} {address} {port} typ host{m.group('rest')}"
        )
    return newline.join(out)


def unreachable_hint(sdp: str, client_address: str, ports: tuple[int, int] | None) -> str | None:
    """the plain-words fix when the answer only offers Docker bridge addresses, else None.

    Only when no range is set (with one, the copies are the path), every host
    candidate sits in Docker's pools, and the device reached SoulSync on some
    other address. A server on the host network, or a device inside the same
    Docker network, gets no hint.
    """
    if ports or not sdp:
        return None
    addresses = [m.group("address") for m in _host_candidates(sdp)]
    ips = [ip for ip in (_ipv4(a) for a in addresses) if ip is not None]
    if not ips or not all(any(ip in pool for pool in _DOCKER_POOLS) for ip in ips):
        return None
    if client_address and client_address in addresses:
        return None
    client = _ipv4(client_address) if client_address else None
    if client is not None and any(client in pool for pool in _DOCKER_POOLS):
        return None
    return NETWORK_HINT

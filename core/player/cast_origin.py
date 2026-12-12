"""the plain http address a chromecast streams from (#2536).

a chromecast refuses the connect port's self-signed certificate, so the app
casts from SoulSync's plain http listener on the home network. that address
has to be one the cast device can reach, which is harder than it looks:

- in docker, the machine's own outbound address is the container's bridge
  (172.17.x.x, or a compose 172.18-31 network): nothing on the lan reaches it
- a tailscale address (100.64.0.0/10) isn't on the cast device's network
- the port the container listens on isn't always the one the host publishes

so, in order:
  1. the address the phone used for this very request, when it is a home ip
     reached over plain http (that's a host and port that work from the lan)
  2. the address the admin's browser last reached (connect's lan hint, #2328)
  3. this machine's own outbound address, unless it's a docker bridge
and the port is the request's own when (1) applies, else the web port.
None when nothing fits: the app then falls back to its own server address.
"""

from __future__ import annotations

import ipaddress
from typing import Any, Callable, Optional

_TAILNET = ipaddress.ip_network("100.64.0.0/10")


def _castable(ip: Optional[str]) -> Optional[str]:
    """a home ipv4 a cast device on the lan could reach, else None"""
    from core.connect.rendezvous import usable_lan_hint
    ok = usable_lan_hint(ip)
    if not ok:
        return None
    try:
        addr = ipaddress.ip_address(ok)
    except ValueError:
        return None
    if addr.version != 4 or addr in _TAILNET:
        return None
    return ok


def _own_ip() -> Optional[str]:
    from core.connect.rendezvous import _docker_bridge
    from core.connect.upnp import primary_lan_ip
    ip = primary_lan_ip()
    if not ip or _docker_bridge(ip):
        return None
    return _castable(ip)


def _saved_hint(config_get: Optional[Callable[..., Any]]) -> Optional[str]:
    from core.connect import rendezvous
    hint = rendezvous._lan_hint  # noqa: SLF001 - the live copy of the saved hint
    if not hint and config_get is not None:
        try:
            hint = config_get(rendezvous.LAN_HINT_KEY, "") or ""
        except Exception:  # noqa: BLE001 - the hint is a nicety
            hint = ""
    return _castable(hint)


def cast_lan_origin(*, request_host: Optional[str] = None, request_port: Optional[int] = None,
                    request_scheme: str = "", config_get: Optional[Callable[..., Any]] = None,
                    own_ip: Optional[Callable[[], Optional[str]]] = None) -> Optional[str]:
    """``http://<home ip>:<port>`` for a chromecast, or None"""
    from core.connect.addresses import web_port
    if request_scheme == "http":
        ip = _castable(request_host)
        if ip:
            # no port in the Host header over http is port 80 (a lan proxy, say)
            return f"http://{ip}:{int(request_port or 80)}"
    ip = _saved_hint(config_get) or (own_ip or _own_ip)()
    if not ip:
        return None
    return f"http://{ip}:{web_port()}"


__all__ = ["cast_lan_origin"]

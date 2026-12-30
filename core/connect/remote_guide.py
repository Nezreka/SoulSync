"""can the outside world reach this server, and if not, why, in words.

for Settings > Devices > Reach from anywhere. everything here is a guess
built from what this server can see on its own:

* the router's own internet address, asked of the router (UPnP
  GetExternalIPAddress or NAT-PMP, read-only: nothing is opened). an
  address in 100.64.0.0/10 means the internet provider shares one public
  address between many homes (CGNAT), a private one means a second router
  in front. either way no port forward can work.
* the public address the pairing service saw this server come from. when
  the router's address isn't that one, something else sits in between.
* the phone check (core/connect/reachability.py): a phone on mobile data
  that reached the one-time link is the only real proof.
* tailscale on this server (core/connect/tailnet.py) and a checked tunnel
  address (core/connect/public_url.py): ways in that need no open port.

``verdict`` is pure, so every case is tested without a router.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import socket
import struct
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.devices_i18n import _t

log = logging.getLogger("soulsync.connect.remote_guide")

CGNAT = ipaddress.ip_network("100.64.0.0/10")
ROUTER_CACHE_SECONDS = 10 * 60

_lock = threading.Lock()
_router_cache: Optional[Tuple[float, Dict[str, Any]]] = None


def _ip(text: Optional[str]):
    try:
        return ipaddress.ip_address(str(text or "").strip())
    except ValueError:
        return None


def wan_kind(ip_text: Optional[str]) -> str:
    """what kind of address the router has on the internet side:
    public, cgnat, private (a router in front of the router) or unknown."""
    ip = _ip(ip_text)
    if ip is None or ip.is_unspecified:
        return "unknown"
    if isinstance(ip, ipaddress.IPv4Address) and ip in CGNAT:
        return "cgnat"
    if ip.is_private or ip.is_link_local or ip.is_loopback:
        return "private"
    return "public" if ip.is_global else "unknown"


# ── asking the router (read-only) ────────────────────────────────────────

def _natpmp_external(gateway: str, local_ip: str, timeout: float = 1.5) -> Optional[str]:
    """NAT-PMP opcode 0, the external address. maps nothing."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind((local_ip, 0))
        sock.settimeout(timeout)
        sock.sendto(b"\x00\x00", (gateway, 5351))
        resp, _ = sock.recvfrom(64)
        if len(resp) >= 12 and resp[1] == 128 and struct.unpack("!H", resp[2:4])[0] == 0:
            return socket.inet_ntoa(resp[8:12])
    except OSError:
        return None
    finally:
        sock.close()
    return None


def ask_router() -> Dict[str, Any]:
    """{ip, method}: the router's internet address, or ip None when no
    router answered (docker's bridge network, UPnP off on the router)."""
    from core.connect import upnp

    local_ip = upnp.primary_lan_ip()
    if not local_ip:
        return {"ip": None, "method": None}
    try:
        for _gw, desc in upnp._ssdp_discover(local_ip, timeout=1.5):  # noqa: SLF001 - same package
            control = upnp._find_upnp_control(desc)  # noqa: SLF001
            if control:
                ip = upnp._upnp_get_external_ip(*control)  # noqa: SLF001
                if ip:
                    return {"ip": ip, "method": "upnp"}
    except Exception:  # noqa: BLE001
        log.debug("upnp external address lookup failed", exc_info=True)
    gateway = upnp._guess_gateway_ip(local_ip)  # noqa: SLF001
    ip = _natpmp_external(gateway, local_ip) if gateway else None
    return {"ip": ip, "method": "natpmp" if ip else None}


_asking = threading.Event()


def _ask_soon(asker: Callable[[], Dict[str, Any]]) -> None:
    """one router lookup on a thread, never two at once"""
    if _asking.is_set():
        return
    _asking.set()

    def run() -> None:
        global _router_cache
        try:
            found = asker()
        except Exception:  # noqa: BLE001
            log.debug("router lookup failed", exc_info=True)
            found = {"ip": None, "method": None}
        finally:
            _asking.clear()
        with _lock:
            _router_cache = (time.time(), found)
    threading.Thread(target=run, name="router-refresh", daemon=True).start()


def router_wan(*, fresh: bool = False, mapped_ip: Optional[str] = None, now: Optional[float] = None,
               asker: Optional[Callable[[], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """the router's internet address, kept ten minutes. a live UPnP mapping
    already knows it. never asked inside pytest unless a test brings its own."""
    global _router_cache
    if mapped_ip:
        return {"ip": mapped_ip, "method": "mapping"}
    now = time.time() if now is None else now
    with _lock:
        hit = _router_cache
    if hit and not fresh and now - hit[0] < ROUTER_CACHE_SECONDS:
        return hit[1]
    if asker is None:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return hit[1] if hit else {"ip": None, "method": None}
        asker = ask_router
    if hit and not fresh:
        # an old answer and a page waiting: show it, ask the router on a
        # thread (discovery waits on a timeout, it held Settings > Devices)
        _ask_soon(asker)
        return hit[1]
    try:
        found = asker()
    except Exception:  # noqa: BLE001
        log.debug("router lookup failed", exc_info=True)
        found = {"ip": None, "method": None}
    with _lock:
        _router_cache = (now, found)
    return found


# ── the verdict ──────────────────────────────────────────────────────────

def _outside_hit(probe: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    from core.connect.tailnet import is_tailnet_ip

    for hit in reversed((probe or {}).get("hits") or []):
        if hit.get("via") == "outside" and not hit.get("from_home") and not is_tailnet_ip(hit.get("ip", "")):
            return hit
    return None


def outside_hit(probe: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """the visit from outside the home that proved the internet gets in"""
    return _outside_hit(probe)


def _tailnet_hit(probe: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    from core.connect.tailnet import is_tailnet_ip

    for hit in reversed((probe or {}).get("hits") or []):
        if hit.get("via") == "outside" and is_tailnet_ip(hit.get("ip", "")):
            return hit
    return None


def verdict(*, router: Dict[str, Any], public_ip: Optional[str], upnp: Dict[str, Any],
            probe: Optional[Dict[str, Any]], tailscale: Dict[str, Any],
            tunnel: Optional[Dict[str, Any]], remote_url: str = "") -> Dict[str, Any]:
    """{state, title, words, reasons:[{id, words}], via:[...]}.

    state: direct (the internet gets in), via (only through tailscale or a
    tunnel), blocked (it can't, and why), unknown (not proven either way)."""
    reasons: List[Dict[str, str]] = []
    router_ip = router.get("ip")
    kind = wan_kind(router_ip)
    pub = _ip(public_ip)
    if kind == "cgnat":
        reasons.append({"id": "cgnat", "words": _t(
            "reach.reasons.cgnat",
            "Your internet provider shares one public address between many homes "
            "(CGNAT: your router's internet address is {{router_ip}}). Opening a port "
            "on your router can't help. Ask your provider for a public IPv4 address, "
            "or use one of the free ways below.",
            router_ip=router_ip)})
    elif kind == "private":
        reasons.append({"id": "double_nat", "words": _t(
            "reach.reasons.doubleNat",
            "Your router sits behind another router (its internet address is "
            "{{router_ip}}, a home one). A port opened on yours stops at the one in "
            "front. Put the front one in bridge mode, open the port on both, or use "
            "one of the free ways below.",
            router_ip=router_ip)})
    elif (kind == "public" and isinstance(pub, ipaddress.IPv4Address) and pub.is_global
          and str(pub) != str(router_ip)):
        reasons.append({"id": "cgnat", "words": _t(
            "reach.reasons.sharedAddress",
            "Your router's internet address ({{router_ip}}) isn't the one the internet "
            "sees ({{public_ip}}), so something in between shares it. A port forward "
            "can't get through that. Use one of the free ways below.",
            router_ip=router_ip, public_ip=public_ip)})
    if upnp.get("enabled") and not upnp.get("active") and not reasons:
        reasons.append({"id": "port_closed", "words": _t(
            "reach.reasons.portClosed",
            "Automatic remote access is on, but no router opened port "
            "{{port}}. Forward it yourself, or use one "
            "of the free ways below.",
            port=upnp.get('internal_port') or 8443)})
    if not upnp.get("enabled") and not remote_url and not reasons:
        reasons.append({"id": "upnp_off", "words": _t(
            "reach.reasons.upnpOff",
            "Nothing opens a way in yet: automatic remote access is off and no remote "
            "address is saved. Turn it on above, forward port "
            "{{port}}, or use one of the free ways below.",
            port=upnp.get('internal_port') or 8443)})

    via: List[str] = []
    if tailscale.get("state") == "running":
        via.append("tailscale")
    if tunnel and tunnel.get("ok"):
        via.append("tunnel")

    outside = _outside_hit(probe)
    if outside:
        return {"state": "direct",
                "title": _t("reach.direct.title", "Yes, it reaches this server"),
                "words": _t(
                    "reach.direct.words",
                    "A phone reached this server from {{ip}}, outside your "
                    "network. The app and your browser can get in from anywhere.",
                    ip=outside.get('ip')),
                "reasons": [], "via": via}
    blocking = [r for r in reasons if r["id"] in ("cgnat", "double_nat")]
    if via:
        names = {"tailscale": "Tailscale",
                 "tunnel": _t("reach.via.name.tunnel", "your Cloudflare Tunnel")}
        joined = _t("reach.via.join", " and ").join(names[v] for v in via)
        short = {
            "cgnat": _t("reach.short.cgnat", "your internet provider shares its public address (CGNAT)"),
            "double_nat": _t("reach.short.doubleNat", "a second router sits in front of yours"),
        }
        why = (_t("reach.via.notDirectly", "Not directly, since {{short}}. ",
                  short=short[blocking[0]['id']]) if blocking else "")
        return {"state": "via",
                "title": _t("reach.via.title", "Yes, through {{names}}", names=joined),
                "words": why + _t("reach.via.tail", "Devices that use it get in from anywhere."),
                "reasons": blocking, "via": via}
    if blocking:
        return {"state": "blocked",
                "title": _t("reach.blocked.title", "No, not from outside your home"),
                "words": blocking[0]["words"], "reasons": reasons, "via": via}
    if kind == "public" and upnp.get("active"):
        return {"state": "unknown",
                "title": _t("reach.unknown.portOpen.title", "Probably, check from your phone"),
                "words": _t(
                    "reach.unknown.portOpen.words",
                    "Your router opened port {{port}} on {{router_ip}}. "
                    "Open the test link on your phone with wifi off to be sure.",
                    port=upnp.get('external_port'), router_ip=router_ip),
                "reasons": reasons, "via": via}
    # no port open that we know of. a port forwarded by hand is invisible from
    # here, so this stays a maybe until a phone says otherwise
    return {"state": "unknown",
            "title": (_t("reach.unknown.notChecked.title", "Not checked yet") if not reasons
                      else _t("reach.unknown.probablyNot.title", "Probably not, check from your phone")),
            "words": reasons[0]["words"] if reasons else
            _t("reach.unknown.phoneHint",
               "Open the test link on your phone with wifi off and this says for sure."),
            "reasons": reasons, "via": via}


_SAVED_ANSWERED = re.compile(r"^(?P<url>\S+) answered as this server in (?P<ms>\d+) ms\.$")


def tunnel_state(get, remote_url: str) -> Optional[Dict[str, Any]]:
    """the last tunnel check, when it was for the address saved now."""
    from core.connect.public_url import VERIFIED_KEY

    saved = get(VERIFIED_KEY, None) or None
    if not isinstance(saved, dict) or not remote_url or saved.get("url") != remote_url:
        return None
    words = str(saved.get("words") or "")
    match = _SAVED_ANSWERED.match(words)
    if match:
        words = _t("reach.tunnel.answered", "{{url}} answered as this server in {{ms}} ms.",
                   url=match.group("url"), ms=int(match.group("ms")))
    return {"url": saved.get("url"), "ok": bool(saved.get("ok")), "at": saved.get("at"),
            "words": words}


def environment() -> Dict[str, Any]:
    """where SoulSync runs, for the setup notes: docker, and which os."""
    import platform

    from core.connect.addresses import _in_docker

    system = platform.system().lower()
    return {"docker": _in_docker(), "os": {"darwin": "mac"}.get(system, system or "linux")}


def _reset_for_tests() -> None:
    global _router_cache
    with _lock:
        _router_cache = None


__all__ = ["wan_kind", "ask_router", "router_wan", "verdict", "tunnel_state", "environment"]

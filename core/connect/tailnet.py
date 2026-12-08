"""tailscale on this server, found without asking anyone.

two local looks, both read-only:

1. this machine's own network interfaces (psutil). a tailscale address is
   100.64.0.0/10 (the shared carrier range tailscale borrows) or
   fd7a:115c:a1e0::/48 (tailscale's own ipv6 block). a 100.x address alone
   could be a carrier's, so it only counts when the interface is named like
   tailscale's or carries the fd7a address too.
2. ``tailscale status --json`` when the cli is on this machine. it talks to
   the local tailscaled over its socket, never the internet, and gives the
   MagicDNS name and whether it is signed in.

no tailscale api, no keys, no account. the addresses found go into the
sealed answer (core/connect/rendezvous.py) and the address list
(core/connect/addresses.py), so the app tries them after the home ones.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

log = logging.getLogger("soulsync.connect.tailnet")

TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
CACHE_SECONDS = 5 * 60
CLI_TIMEOUT = 3.0
MAX_PEERS = 12
# phones, tablets and tvs: the devices the guide asks about
_HANDHELD_OS = {"android", "ios", "tvos", "ipados"}
_WINDOWS_CLI = r"C:\Program Files\Tailscale\tailscale.exe"
_MAC_CLI = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"

_lock = threading.Lock()
_cache: Optional[Tuple[float, Dict[str, Any]]] = None


def is_tailnet_ip(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(str(text or "").strip().strip("[]").split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv4Address):
        return ip in TAILNET_V4
    return ip in TAILNET_V6


def _named_like_tailscale(name: str) -> bool:
    low = (name or "").lower()
    return low.startswith("tailscale") or low.startswith("ts-") or low == "ts0"


def _psutil_interfaces() -> Dict[str, List[str]]:
    import psutil

    out: Dict[str, List[str]] = {}
    for name, addrs in psutil.net_if_addrs().items():
        for a in addrs:
            if a.family in (socket.AF_INET, socket.AF_INET6):
                out.setdefault(name, []).append(str(a.address).split("%", 1)[0])
    return out


def interface_ips(interfaces: Optional[Dict[str, List[str]]] = None) -> List[str]:
    """tailnet addresses on this machine's own interfaces. a 100.x address
    counts only on an interface that looks like tailscale's."""
    if interfaces is None:
        try:
            interfaces = _psutil_interfaces()
        except Exception:  # noqa: BLE001 - no psutil, odd platform: nothing found
            log.debug("could not list network interfaces", exc_info=True)
            return []
    v4: List[str] = []
    v6: List[str] = []
    for name, addrs in interfaces.items():
        has_ts_v6 = any(_in(a, TAILNET_V6) for a in addrs)
        sure = has_ts_v6 or _named_like_tailscale(name)
        for a in addrs:
            if _in(a, TAILNET_V6) and a not in v6:
                v6.append(a)
            elif sure and _in(a, TAILNET_V4) and a not in v4:
                v4.append(a)
    return v4 + v6


def _in(text: str, net) -> bool:
    try:
        return ipaddress.ip_address(text) in net
    except ValueError:
        return False


def find_cli(which: Callable[[str], Optional[str]] = shutil.which,
             exists: Callable[[str], bool] = os.path.exists) -> Optional[str]:
    found = which("tailscale")
    if found:
        return found
    for path in (_WINDOWS_CLI, _MAC_CLI):
        if exists(path):
            return path
    return None


def _run_cli(cli: str) -> Optional[Dict[str, Any]]:
    kwargs: Dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run([cli, "status", "--json"], capture_output=True, timeout=CLI_TIMEOUT,
                              check=False, **kwargs)
    except (OSError, subprocess.SubprocessError):
        log.debug("tailscale status failed", exc_info=True)
        return None
    try:
        data = json.loads(done.stdout.decode("utf-8", errors="replace") or "null")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def read_status(status: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """the parts of ``tailscale status --json`` the guide uses. never the
    account's login names or emails."""
    if not status:
        return {}
    me = status.get("Self") if isinstance(status.get("Self"), dict) else {}
    state = str(status.get("BackendState") or "")
    ips = [str(i) for i in (me.get("TailscaleIPs") or []) if is_tailnet_ip(str(i))]
    dns_name = str(me.get("DNSName") or "").rstrip(".")
    peers = []
    raw_peers = status.get("Peer") if isinstance(status.get("Peer"), dict) else {}
    for p in raw_peers.values():
        if not isinstance(p, dict):
            continue
        os_name = str(p.get("OS") or "")
        peers.append({"name": str(p.get("HostName") or p.get("DNSName") or "").rstrip(".")[:64],
                      "os": os_name, "online": bool(p.get("Online")),
                      "handheld": os_name.lower() in _HANDHELD_OS})
    peers.sort(key=lambda p: (not p["handheld"], not p["online"], p["name"].lower()))
    tailnet = status.get("CurrentTailnet") if isinstance(status.get("CurrentTailnet"), dict) else {}
    return {"state": state, "ips": ips, "dns_name": dns_name,
            "magic_dns": bool(tailnet.get("MagicDNSEnabled", bool(dns_name))),
            "peers": peers[:MAX_PEERS], "peer_count": len(peers)}


def detect(*, interfaces: Optional[Dict[str, List[str]]] = None,
           cli: Optional[str] = None, run: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None,
           use_cli: bool = True) -> Dict[str, Any]:
    """{state, ips, dns_name, source, cli, peers, peer_count}. state is one of
    running, needs_login (installed, not signed in), stopped, missing."""
    if_ips = interface_ips(interfaces)
    status: Dict[str, Any] = {}
    cli_path = None
    if use_cli:
        cli_path = cli if cli is not None else find_cli()
        if cli_path:
            status = read_status((run or _run_cli)(cli_path))
    backend = status.get("state", "")
    ips = list(status.get("ips") or [])
    for ip in if_ips:
        if ip not in ips:
            ips.append(ip)
    if backend == "Running" or (not backend and ips):
        state = "running"
    elif backend in ("NeedsLogin", "NeedsMachineAuth"):
        state = "needs_login"
    elif backend in ("Stopped", "Starting", "NoState") or cli_path:
        state = "stopped"
    else:
        state = "missing"
    if state != "running":
        ips = []
    return {"state": state, "ips": ips, "dns_name": status.get("dns_name", "") if state == "running" else "",
            "source": "cli" if backend else ("interface" if if_ips else "none"),
            "cli": bool(cli_path), "peers": status.get("peers", []) if state == "running" else [],
            "peer_count": status.get("peer_count", 0) if state == "running" else 0}


def cached(*, fresh: bool = False, now: Optional[float] = None,
           detector: Optional[Callable[[], Dict[str, Any]]] = None,
           background: bool = False) -> Dict[str, Any]:
    """detect(), kept a few minutes. inside pytest nothing is looked at
    unless a test hands in its own detector (tests must not see the dev
    machine's tailscale)."""
    global _cache
    now = time.time() if now is None else now
    with _lock:
        hit = _cache
    if hit and not fresh and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    if detector is None:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return hit[1] if hit else detect(interfaces={}, use_cli=False)
        detector = detect
    if not fresh and background:
        # a page is waiting: the last answer now (or the interfaces alone,
        # no cli, the first time), and the cli asked on a thread. running
        # `tailscale status` here held Settings > Devices up to 3 s
        _refresh_soon(detector)
        return hit[1] if hit else detect(interfaces=None, use_cli=False)
    try:
        found = detector()
    except Exception:  # noqa: BLE001 - a nicety, never an error
        log.debug("tailnet detection failed", exc_info=True)
        found = detect(interfaces={}, use_cli=False)
    with _lock:
        _cache = (now, found)
    return found


_refreshing = threading.Event()


def _refresh_soon(detector: Callable[[], Dict[str, Any]]) -> None:
    """one detection on a thread, never two at once"""
    global _cache
    if _refreshing.is_set():
        return
    _refreshing.set()

    def run() -> None:
        global _cache
        try:
            found = detector()
        except Exception:  # noqa: BLE001 - a nicety, never an error
            log.debug("tailnet detection failed", exc_info=True)
            found = detect(interfaces={}, use_cli=False)
        finally:
            _refreshing.clear()
        with _lock:
            _cache = (time.time(), found)
    threading.Thread(target=run, name="tailnet-refresh", daemon=True).start()


def hint_ips() -> List[str]:
    """this server's tailnet addresses for the app to try, v4 first."""
    return list(cached(background=True).get("ips") or [])


def urls(port: int, found: Optional[Dict[str, Any]] = None) -> List[str]:
    """http addresses on the tailnet for a browser or a music app: the
    MagicDNS name first, then the 100.x one. the tailnet is encrypted end to
    end by tailscale, so plain http is fine here."""
    found = cached(background=True) if found is None else found
    out: List[str] = []
    if found.get("dns_name"):
        out.append(f"http://{found['dns_name']}:{port}")
    for ip in found.get("ips") or []:
        host = f"[{ip}]" if ":" in ip else ip
        url = f"http://{host}:{port}"
        if url not in out:
            out.append(url)
    return out


def _set_for_tests(found: Optional[Dict[str, Any]], now: Optional[float] = None) -> None:
    global _cache
    with _lock:
        _cache = None if found is None else (time.time() if now is None else now, found)


__all__ = ["TAILNET_V4", "TAILNET_V6", "is_tailnet_ip", "interface_ips", "find_cli", "read_status",
           "detect", "cached", "hint_ips", "urls"]

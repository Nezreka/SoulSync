"""reach from anywhere: the guided setup for a server the internet can't
get to (CGNAT, no port forward). Settings > Devices.

* GET  /api/devices/remote-access: can the outside reach this server, why
  not, and what tailscale and a tunnel look like from here.
* POST /api/devices/remote-access/tunnel: check a tunnel's https address
  answers as this server (core/connect/public_url.py), and save it as the
  remote address when it does. DELETE forgets it.
* POST /api/devices/remote-access/phone-test: a one-time link for the
  phone, on the tailnet or through the tunnel.
* GET  /api/devices/whoami: the signed answer the two checks above (and
  the app) ask for. public: it proves who this is and says nothing else.

all of it looks only at this machine. no tailscale or cloudflare api is
ever called and no account of theirs is touched.
"""

from __future__ import annotations

import time

from flask import Blueprint, jsonify, request

from core.permissions import public
from core.profile_context import admin_only
from core.devices_i18n import _t
from utils.logging_config import get_logger

logger = get_logger("api.remote_access")

bp = Blueprint("remote_access", __name__)

get_database = None
config_manager = None
_require_login_enabled = lambda: False  # noqa: E731 - injected


def configure(*, get_database, config_manager, require_login_enabled=None):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager
    if require_login_enabled is not None:
        globals()["_require_login_enabled"] = require_login_enabled


def create_blueprint():
    return bp


def _identity():
    from core.connect.server_key import server_identity
    return server_identity(get_database(), config_manager)


def _remote_url() -> str:
    from core.connect.addresses import configured
    return configured(config_manager.get)["remote_url"] or ""


def _login_required() -> bool:
    try:
        return bool(_require_login_enabled())
    except Exception:  # noqa: BLE001
        return False


def _probe_urls(probe, ts, remote_url):
    """the one-time link as the phone opens it: on the tailnet, and through
    the tunnel (or remote address)."""
    if not probe:
        return {}
    from core.connect.addresses import web_port
    out = {}
    ips = [ip for ip in (ts.get("ips") or []) if ":" not in ip]
    if ips:
        out["tailscale"] = f"http://{ips[0]}:{web_port()}{probe['path']}"
    if remote_url:
        out["tunnel"] = remote_url.rstrip("/") + probe["path"]
    direct = _direct_url()
    if direct:
        out["direct"] = direct + probe["path"]
    return out


def _direct_url():
    """this server's public connect address (the app's away one), when the
    pairing service has seen its public ip: the link a phone on mobile data
    opens to prove the open port works."""
    from core.connect import rendezvous as RV
    try:
        pub = RV._best_public_ip()  # noqa: SLF001
        if not pub:
            return None
        ext = RV.upnp_status(config_manager).get("external_port")
        urls = RV.build_address_list(_identity(), observed_public_ip=pub, lan_ips=[],
                                     port=RV.connect_tls_port(config_manager), external_port=ext)
        return urls[0] if urls else None
    except Exception:  # noqa: BLE001
        logger.debug("no direct test address", exc_info=True)
        return None


def _probe_view(probe, ts, remote_url):
    if not probe:
        return None
    from core.connect.tailnet import is_tailnet_ip
    hits = [{**h, "tailnet": is_tailnet_ip(h.get("ip", ""))} for h in probe.get("hits") or []]
    return {"nonce": probe["nonce"], "seconds_left": probe["seconds_left"], "hits": hits,
            "urls": _probe_urls(probe, ts, remote_url)}


def status_payload(*, fresh: bool = False) -> dict:
    from core.connect import reachability as R
    from core.connect import remote_guide as G
    from core.connect import rendezvous as RV
    from core.connect import tailnet as T
    from core.connect.addresses import web_port

    upnp = RV.upnp_status(config_manager)
    mapped = upnp.get("external_ip") if upnp.get("active") else None
    router = G.router_wan(fresh=fresh, mapped_ip=mapped)
    try:
        public_ip = RV._best_public_ip()  # noqa: SLF001 - same feature, one source of truth
    except Exception:  # noqa: BLE001
        public_ip = None
    ts = T.cached(fresh=fresh, background=not fresh)
    remote_url = _remote_url()
    tunnel = G.tunnel_state(config_manager.get, remote_url)
    probe = R.latest()
    verdict = G.verdict(router=router, public_ip=public_ip, upnp=upnp, probe=probe,
                        tailscale=ts, tunnel=tunnel, remote_url=remote_url)
    return {
        "verdict": verdict,
        "router": {**router, "kind": G.wan_kind(router.get("ip"))},
        "public_ip": public_ip,
        "upnp": upnp,
        "tailscale": {**ts, "urls": T.urls(web_port(), ts)},
        "tunnel": {"url": remote_url, "check": tunnel},
        "require_login": _login_required(),
        "env": G.environment(),
        "web_port": web_port(),
        "tls_port": RV.connect_tls_port(config_manager),
        "probe": _probe_view(probe, ts, remote_url),
    }


@bp.route("/api/devices/remote-access", methods=["GET"])
@admin_only
def remote_access_view():
    """the card's whole state. ?fresh=1 asks the router and tailscale again."""
    fresh = request.args.get("fresh") in ("1", "true")
    return jsonify({"success": True, **status_payload(fresh=fresh)})


@bp.route("/api/devices/remote-access/tunnel", methods=["POST"])
@admin_only
def check_tunnel():
    """{url}: fetch the address's whoami from here and check this server
    signed it. a good one is saved as the remote address (invites, pairing
    links and the app use it); a bad one changes nothing."""
    from core.connect import public_url as P
    from core.connect.addresses import REMOTE_KEY, clean_url

    body = request.get_json(silent=True) or {}
    raw = str(body.get("url") or "").strip()
    url, why = clean_url(raw)
    if why or not url:
        return jsonify({"success": False, "error": why or _t(
            "reach.tunnel.typeAddress", "Type the tunnel's address first.")}), 400
    result = P.check(url, _identity())
    if result.get("ok"):
        config_manager.set(REMOTE_KEY, url)
        config_manager.set(P.VERIFIED_KEY, {"url": url, "ok": True, "at": time.time(),
                                            "words": result["words"]})
    return jsonify({"success": True, "result": result, "saved": bool(result.get("ok")),
                    **status_payload()})


@bp.route("/api/devices/remote-access/tunnel", methods=["DELETE"])
@admin_only
def forget_tunnel():
    """stop using the tunnel's address: the remote address is cleared."""
    from core.connect import public_url as P
    from core.connect.addresses import REMOTE_KEY

    config_manager.set(REMOTE_KEY, "")
    config_manager.set(P.VERIFIED_KEY, {})
    return jsonify({"success": True, **status_payload()})


@bp.route("/api/devices/remote-access/phone-test", methods=["POST"])
@admin_only
def phone_test():
    """a fresh one-time link, with the addresses a phone opens it at."""
    from core.connect import reachability as R
    from core.connect import tailnet as T

    probe = R.start()
    return jsonify({"success": True,
                    "probe": _probe_view(probe, T.cached(), _remote_url())})


@bp.route("/api/devices/whoami", methods=["GET"])
@public
def whoami():
    """{c} -> this server's signature over the challenge and its saved
    public address. what it proves is who answered; the fingerprint is
    already public (certificate logs) and nothing else is said."""
    from core.connect import public_url as P

    challenge = P.clean_challenge(request.args.get("c"))
    if not challenge:
        return jsonify({"success": False, "error": "bad_challenge"}), 400
    try:
        out = P.answer(_identity(), challenge, _remote_url())
    except Exception:  # noqa: BLE001 - a damaged key says nothing
        logger.debug("whoami failed", exc_info=True)
        return jsonify({"success": False, "error": "unavailable"}), 503
    resp = jsonify({"success": True, **out})
    resp.headers["Cache-Control"] = "no-store"
    return resp

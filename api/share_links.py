"""one-time share links (core/player/share_links.py).

* making them: /api/share-links, for people with "Share links" (an admin says
  who). each sees and ends their own; an admin everyone's.
* opening them, with no account: /share/<token> is the page, and
  /api/shared/<token> what it shows before Play. GETs never use a link up, so
  a chat app's preview doesn't: only the POST to open does.
"""

from __future__ import annotations

import time
from html import escape

from flask import Blueprint, g, jsonify, make_response, request

from core.connect.device_access import device_playback
from core.permissions import public, requires
from core.player import share_links as SL
from core.security.rate_limit import AttemptLimiter
from utils.logging_config import get_logger

logger = get_logger("api.share_links")

bp = Blueprint("share_links", __name__)

get_database = None
config_manager = None
_require_login_enabled = None

# a token is 24 random bytes, so nobody guesses one; this is for noise
_wrong = AttemptLimiter(max_attempts=30, window_seconds=300)

ENTRY = "src/share/main.tsx"
_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
        "media-src 'self' blob:; font-src 'self' data:; connect-src 'self' blob:; worker-src 'self' blob:; "
        "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def configure(*, get_database, config_manager, require_login_enabled):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager
    globals()["_require_login_enabled"] = require_login_enabled


def create_blueprint():
    return bp


def _shut(e: SL.Shut):
    return jsonify({"success": False, "error": e.code, "message": e.words}), e.status


def _secret() -> bytes:
    from api.player_stream import _cast_secret
    return _cast_secret()


def _names():
    """{profile id: name}"""
    from core.profile_context import all_profiles
    return {int(p["id"]): p.get("name") or "" for p in all_profiles()}


# ── making them ──────────────────────────────────────────────────────────

def _reach():
    """{url, from}: the address the link is made with, and who can open it:
    anywhere (known to work), maybe (the outside address, never tried from
    outside) or home (this network only)"""
    from core.connect import rendezvous as RV
    from core.connect.addresses import configured
    own = configured(config_manager.get)["remote_url"] or ""
    if own.startswith("https://"):
        return {"url": own.rstrip("/"), "from": "anywhere"}
    outside = RV.public_address(get_database, config_manager)
    if outside:
        return {"url": outside, "from": "anywhere" if _tried_from_outside() else "maybe"}
    return {"url": request.host_url.rstrip("/"), "from": "home"}


def _tried_from_outside() -> bool:
    try:
        from core.connect import reachability as R
        from core.connect.remote_guide import outside_hit
        return bool(outside_hit(R.latest()))
    except Exception:  # noqa: BLE001 - not known is said as not known
        logger.debug("reachability unknown", exc_info=True)
        return False


def _mine_or_admin(row) -> bool:
    return bool(row) and (bool(g.get("is_admin")) or int(row["profile_id"]) == int(g.profile_id))


def _view(row, names=None):
    about = SL.about(row)
    now = time.time()
    out = {"id": row["id"], "kind": row["kind"], "title": about["title"], "subtitle": about["subtitle"],
           "count": about["count"], "state": SL.state(row, now), "created_at": row["created_at"],
           "open_by": row["open_by"], "opened_at": row["opened_at"], "watch_until": row["visit_until"],
           "ref_id": row["ref_id"], "season": row["season"], "art": SL.plain_picture(about["art"]), "playing": None}
    if names is not None:
        out["by"] = names.get(int(row["profile_id"]), "")
    if out["state"] == "open":
        at = SL.playing(row["id"])
        if at:
            out["playing"] = next((i["title"] for i in SL.items(row) if (i["type"], i["id"]) == at), None)
    return out


@bp.route("/api/share-links", methods=["GET"])
@requires(SL.PERMISSION)
@device_playback
def list_links():
    everyone = bool(g.get("is_admin"))
    rows = SL.listed(get_database(), None if everyone else int(g.profile_id))
    names = _names() if everyone else None
    return jsonify({"success": True, "links": [_view(r, names) for r in rows]})


@bp.route("/api/share-links", methods=["POST"])
@requires(SL.PERMISSION)
@device_playback
def create_link():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"success": False, "error": "bad_request", "message": "Say what to share."}), 400
    try:
        row, token = SL.create(get_database(), int(g.profile_id), str(body.get("kind") or ""), body.get("id"),
                               body.get("season"))
    except SL.Shut as e:
        return _shut(e)
    reach = _reach()
    # a way in from outside with nothing to sign in to: whoever has the link
    # has the server's address too
    open_door = reach["from"] != "home" and reach["url"] != "" and not _require_login_enabled() and \
        not _is_connect_port(reach["url"])
    return jsonify({"success": True, "link": _view(row), "url": f"{reach['url']}/share/{token}",
                    "path": f"/share/{token}", "reach": reach["from"], "no_login": open_door}), 201


def _is_connect_port(url: str) -> bool:
    """the paired apps' own port turns every other browser away already"""
    from core.connect import rendezvous as RV
    return url == RV.public_address(get_database, config_manager)


@bp.route("/api/share-links/<int:link_id>", methods=["DELETE"])
@requires(SL.PERMISSION)
@device_playback
def end_link(link_id):
    if not _mine_or_admin(SL.by_id(get_database(), link_id)):
        return jsonify({"success": False, "error": "not_found", "message": "There's no such link."}), 404
    SL.end(get_database(), link_id)
    return jsonify({"success": True})


# ── opening them ─────────────────────────────────────────────────────────

def _client() -> str:
    from core.connect.public_url import client_ip
    return client_ip(request.remote_addr or "", request.headers) or "unknown"


def _guarded(work):
    """a token's answer, with too many wrong ones from one place slowed down"""
    who, now = _client(), time.time()
    locked, retry = _wrong.is_locked(who, now)
    if locked:
        return jsonify({"success": False, "error": "slow_down", "message": "Too many tries. Wait a few minutes."}), \
            429, {"Retry-After": str(retry)}
    try:
        return work()
    except SL.Shut as e:
        if e.code == "gone":
            _wrong.record_failure(who, now)
        return _shut(e)
    except Exception:  # noqa: BLE001
        logger.exception("a share link couldn't be opened")
        return jsonify({"success": False, "error": "failed", "message": "Something went wrong. Try again."}), 500


def _card(row):
    about = SL.about(row)
    key = SL.picture_key(_secret(), row["id"])
    return {"kind": row["kind"], "title": about["title"], "subtitle": about["subtitle"],
            "overview": about["overview"], "count": about["count"], "art": SL.picture_url(about["art"], key),
            "wide": SL.picture_url(about["wide"], key, wide=True), "by": _names().get(int(row["profile_id"]), "")}


@bp.route("/api/shared/<token>", methods=["GET"])
@public
def look_at_link(token):
    def work():
        row = SL.look(g, get_database(), token)
        return jsonify({"success": True, **_card(row), "open_by": row["open_by"]})
    return _guarded(work)


@bp.route("/api/shared/<token>/open", methods=["POST"])
@public
def open_link(token):
    def work():
        row, key = SL.open_link(g, get_database(), token)
        logger.info("share link %s opened", row["id"])
        return jsonify({"success": True, "key": key, **_visit(row)})
    return _guarded(work)


def _visit(row):
    key = SL.picture_key(_secret(), row["id"])
    queue = [{**{k: v for k, v in i.items() if k not in ("art", "wide", "home") and v is not None},
              "artwork": SL.picture_url(i["art"], key), "backdrop": SL.picture_url(i["wide"], key, wide=True)}
             for i in SL.items(row)]
    return {**_card(row), "items": queue, "watch_until": row["visit_until"], "pictures": key}


@bp.route("/api/shared/visit", methods=["GET"])
@public
def visit():
    """the page was refreshed: the same titles, for the tab that opened them.
    the gate has already checked the visit key"""
    here = SL.current()
    if here is None:
        return _shut(SL.Shut(404, "gone", "This link doesn't work."))
    return jsonify({"success": True, **_visit(SL.by_id(get_database(), here["id"]))})


@bp.route("/share/<token>", methods=["GET"])
@public
def page(token):
    """the page alone: no manager, no player app, and nothing from the link
    but its name and picture for the chat it was sent in"""
    from core.webui import build_webui_vite_assets
    from core.webui.assets import load_webui_vite_manifest
    try:
        built = bool((load_webui_vite_manifest() or {}).get(ENTRY))
    except Exception:  # noqa: BLE001 - no manifest: whatever mode the server runs in
        built = False
    dev = False if built else None
    base = request.script_root
    head = ""
    try:
        row = SL.look(g, get_database(), token)
        card = _card(row)
        art = f'<meta property="og:image" content="{escape(request.host_url.rstrip("/") + card["art"])}">' \
            if card["art"] else ""
        head = (f'<title>{escape(card["title"])}</title><meta property="og:title" content="{escape(card["title"])}">'
                f'<meta property="og:description" content="{escape(card["subtitle"] or "")}">{art}')
    except SL.Shut:
        head = "<title>SoulSync</title>"
    except Exception:  # noqa: BLE001 - the page says what's wrong itself
        logger.exception("share page head")
        head = "<title>SoulSync</title>"
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
        f'<meta name="robots" content="noindex, nofollow"><meta name="soulsync-url-base" content="{escape(base)}">'
        f'{head}<link rel="icon" type="image/png" href="{escape(base)}/static/favicon.png">'
        f'<link rel="stylesheet" href="{escape(base)}/static/tokens.css">'
        + build_webui_vite_assets('head', dev=dev, entry=ENTRY)
        + '</head><body><div id="share-root"></div>'
        + build_webui_vite_assets('body', dev=dev, entry=ENTRY)
        + '</body></html>'
    )
    response = make_response(html)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if built:
        response.headers["Content-Security-Policy"] = _CSP
    return response

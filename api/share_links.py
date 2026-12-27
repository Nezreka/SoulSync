"""share links (core/player/share_links.py): one-time ones, and standing
playlist ones.

* making them: /api/share-links, for people with "Share links" (an admin says
  who). each sees and ends their own; an admin everyone's. a playlist link
  also turns: POST /api/share-links/<id>/rotate gives it a new address and
  kills the old one.
* opening them, with no account: /share/<token> is the page, and
  /api/shared/<token> what it shows before Play. GETs never use a link up, so
  a chat app's preview doesn't: only the POST to open does. a playlist link
  opens every time, each opening a visit of its own; its songs as plain data
  are at /api/shared/<token>/tracks, for a server building its own copy.
* claiming one, as a server: POST /api/shared/<token>/claim, signed with the
  claiming server's connect identity. the first claim wins, and from then on
  /tracks wants that server's signature; the page a person opens never does.
  the maker clears a claim from the same list that ends and turns links:
  POST /api/share-links/<id>/clear-claim.
"""

from __future__ import annotations

import json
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
           "ref_id": row["ref_id"], "season": row["season"], "art": SL.plain_picture(about["art"]), "playing": None,
           "mode": row.get("mode"), "persistent": SL.is_playlist(row), "claim": SL.claimed(row)}
    if SL.is_playlist(row):
        # a playlist is renamed and grows after its link is made: say it as
        # it stands, not as it was
        playlist = get_database().get_mirrored_playlist(int(row["ref_id"]))
        if playlist:
            from core.playlists.naming import effective_mirrored_name
            out["title"] = effective_mirrored_name(playlist)
            out["count"] = len(get_database().get_mirrored_playlist_tracks(
                int(row["ref_id"]), profile_id=int(row["profile_id"])) or [])
            out["subtitle"] = f"{out['count']} song" + ("s" if out["count"] != 1 else "")
    if names is not None:
        out["by"] = names.get(int(row["profile_id"]), "")
    if out["state"] == "open":
        at = SL.playing(row["id"])
        if at:
            out["playing"] = next((i["title"] for i in SL.live_items(get_database(), row)
                                   if (i["type"], i["id"]) == at), None)
    return out


@bp.route("/api/share-links", methods=["GET"])
@requires(SL.PERMISSION)
@device_playback
def list_links():
    everyone = bool(g.get("is_admin"))
    rows = SL.listed(get_database(), None if everyone else int(g.profile_id))
    names = _names() if everyone else None
    return jsonify({"success": True, "links": [_view(r, names) for r in rows]})


def _made(row, token, status=201):
    reach = _reach()
    # a way in from outside with nothing to sign in to: whoever has the link
    # has the server's address too
    open_door = reach["from"] != "home" and reach["url"] != "" and not _require_login_enabled() and \
        not _is_connect_port(reach["url"])
    return jsonify({"success": True, "link": _view(row), "url": f"{reach['url']}/share/{token}",
                    "path": f"/share/{token}", "reach": reach["from"], "no_login": open_door}), status


@bp.route("/api/share-links", methods=["POST"])
@requires(SL.PERMISSION)
@device_playback
def create_link():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"success": False, "error": "bad_request", "message": "Say what to share."}), 400
    try:
        if str(body.get("kind") or "") == SL.PLAYLIST_KIND:
            row, token = SL.create_playlist(get_database(), int(g.profile_id), body.get("id"),
                                             str(body.get("mode") or "mirror"))
        else:
            row, token = SL.create(get_database(), int(g.profile_id), str(body.get("kind") or ""), body.get("id"),
                                   body.get("season"))
    except SL.Shut as e:
        return _shut(e)
    return _made(row, token)


@bp.route("/api/share-links/<int:link_id>/rotate", methods=["POST"])
@requires(SL.PERMISSION)
@device_playback
def rotate_link(link_id):
    """a standing link's new address: the old one dies where it stands"""
    row = SL.by_id(get_database(), link_id)
    if not _mine_or_admin(row) or not SL.is_playlist(row):
        return jsonify({"success": False, "error": "not_found", "message": "There's no such link."}), 404
    try:
        row, token = SL.rotate(get_database(), link_id)
    except SL.Shut as e:
        return _shut(e)
    return _made(row, token, status=200)


def _is_connect_port(url: str) -> bool:
    """the paired apps' own port turns every other browser away already"""
    from core.connect import rendezvous as RV
    return url == RV.public_address(get_database, config_manager)


@bp.route("/api/share-links/<int:link_id>/clear-claim", methods=["POST"])
@requires(SL.PERMISSION)
@device_playback
def clear_claim(link_id):
    """the maker lets a server's claim go: the link's machine door opens to
    any server again"""
    if not _mine_or_admin(SL.by_id(get_database(), link_id)):
        return jsonify({"success": False, "error": "not_found", "message": "There's no such link."}), 404
    SL.clear_claim(get_database(), link_id)
    return jsonify({"success": True})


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
    if SL.is_playlist(row):
        # said as the playlist stands now, with its songs named: the list is
        # the public part of either kind of playlist link
        meta = SL.playlist_metadata(get_database(), row)
        key = SL.picture_key(_secret(), row["id"])
        art = None
        if row["mode"] == "stream":
            live = SL.playlist_items(get_database(), row)
            art = SL.picture_url(live[0]["art"], key) if live else None
        return {"kind": "playlist", "mode": row["mode"], "title": meta["name"],
                "subtitle": f"{meta['count']} song" + ("s" if meta["count"] != 1 else ""),
                "overview": meta["description"], "count": meta["count"], "art": art, "wide": None,
                "by": _names().get(int(row["profile_id"]), ""), "tracks": meta["tracks"]}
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
             for i in SL.live_items(get_database(), row)]
    return {**_card(row), "items": queue, "watch_until": row["visit_until"], "pictures": key}


def _standing_row(db, token):
    """the playlist link behind a token, while it stands. every way it can
    have fallen answers the same no, so nothing can be mapped by asking"""
    row = SL.by_token(db, token)
    if row is None or not SL.is_playlist(row) or row["ended_at"] is not None:
        raise SL.Shut(404, "gone", "This link doesn't work. It may have ended, or it was never here.")
    SL.standing(db, row)
    return row


def _server_fingerprint():
    """this server's connect fingerprint, so a server following the link
    can say whose it is. informational only: nothing trusts it"""
    try:
        from core.connect.server_key import server_identity
        return server_identity(get_database(), config_manager).fingerprint
    except Exception:  # noqa: BLE001 - no identity at hand: the list still serves
        logger.debug("server fingerprint unavailable", exc_info=True)
        return None


@bp.route("/api/shared/<token>/tracks", methods=["GET"])
@public
def link_tracks(token):
    """a playlist link as plain data: the songs' names and the ids other
    services know them by, so another server can build its own copy. the
    list is all it gives: no addresses, nothing that plays. a claimed
    link's list answers only its claimer's signed asks"""
    def work():
        db = get_database()
        row = _standing_row(db, token)
        if not SL.server_may_read(row, request.headers, request.path):
            raise SL.Shut(404, "gone", "This link doesn't work. It may have ended, or it was never here.")
        return jsonify({"success": True, "kind": "playlist", "mode": row["mode"],
                        "server": _server_fingerprint(),
                        **SL.playlist_metadata(db, row)})
    return _guarded(work)


@bp.route("/api/shared/<token>/claim", methods=["POST"])
@public
def claim_link(token):
    """a server claims this link's machine door: the ask is signed with
    the claiming server's connect identity and carries its public key in
    the body, so the signature can be checked against the name it claims.
    the first claim wins; every refusal is the same no a dead link gives,
    so a refused server can't tell a claimed link from a gone one"""
    def work():
        db = get_database()
        row = _standing_row(db, token)
        body = request.get_data(cache=True) or b""
        try:
            asked = json.loads(body) if body else {}
        except ValueError:
            asked = {}
        key = str(asked.get("public_key") or "") if isinstance(asked, dict) else ""
        lookup_id = str(request.headers.get("X-Server-Id") or "")
        if not key or not SL.verify_server(request.headers, key, "POST", request.path, body):
            raise SL.Shut(404, "gone", "This link doesn't work. It may have ended, or it was never here.")
        try:
            signed_at = int(str(request.headers.get("X-Server-Timestamp") or ""))
        except ValueError:
            signed_at = None
        if not SL.claim(db, row["id"], lookup_id, key, signed_at=signed_at):
            raise SL.Shut(404, "gone", "This link doesn't work. It may have ended, or it was never here.")
        logger.info("share link %s claimed by server %s", row["id"], lookup_id[:12])
        return jsonify({"success": True, "claimed": True, "fingerprint": lookup_id[:12]})
    return _guarded(work)


@bp.route("/api/shared/visit", methods=["GET"])
@public
def visit():
    """the page was refreshed: the same titles, for the tab that opened them.
    the gate has already checked the visit key. what it stands on can still
    fall between the gate and here (the playlist deleted, the right to share
    lost): that answers the same clean no as every other dead link, never a
    bare failure"""
    here = SL.current()
    row = SL.by_id(get_database(), here["id"]) if here else None
    if row is None:
        return _shut(SL.Shut(404, "gone", "This link doesn't work."))
    try:
        return jsonify({"success": True, **_visit(row)})
    except SL.Shut as e:
        return _shut(e)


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

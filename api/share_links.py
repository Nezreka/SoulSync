"""share links (core/player/share_links.py): one-time ones, and standing
playlist ones.

* making them: /api/share-links, for people with "Share links" (an admin says
  who). each sees and ends their own; an admin everyone's. a playlist link
  also turns: POST /api/share-links/<id>/rotate gives it a new address and
  kills the old one.
* opening them, with no account: /share/<token> is the page, and
  /api/shared/<token> what it shows before Play. GETs never use a link up, so
  a chat app's preview doesn't: only the POST to open does. a playlist link
  opens every time, each opening a visit of its own.
* a listening party's link (core/player/party_links.py) lets someone into the
  room by name: POST {"name"} to open it, then /api/shared/party and what's
  below it, with the visit key.
* following one, as a server (core/player/playlist_follows.py): its songs as
  plain data are at /api/shared/<token>/tracks. POST /api/shared/<token>/claim,
  signed with that server's connect identity, makes it the only one that may
  follow. a refused server hears why ("claimed", "clock"), so it doesn't take a
  link that's fine for one that has ended. the maker clears a claim with
  POST /api/share-links/<id>/clear-claim.
"""

from __future__ import annotations

import json
import time
from html import escape
from urllib.parse import quote

from flask import Blueprint, Response, g, jsonify, make_response, request

from core.connect.device_access import device_playback
from core.library2.album_zip import zip_headers, zip_length, zip_stream
from core.permissions import can, public, requires
from core.player import party_links as PL
from core.player import share_cover as SC
from core.player import share_files as SF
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
# a party's pin is four digits, so it's the tries that keep it: these from one
# place, and these at one link from everywhere together
_pins = AttemptLimiter(max_attempts=5, window_seconds=300)
_pins_anywhere = AttemptLimiter(max_attempts=50, window_seconds=300)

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


def _catalog_sync(row) -> None:
    """best-effort: a link change re-pushes its catalog state, and a
    catalog failure never fails the link change itself"""
    try:
        if row and SL.is_playlist(row):
            from core.player import playlist_catalog as CAT
            CAT.sync_playlist(get_database(), config_manager, int(row["profile_id"]), int(row["ref_id"]))
    except Exception:  # noqa: BLE001
        logger.debug("catalog sync after a link change failed", exc_info=True)


def _mine_or_admin(row) -> bool:
    return bool(row) and (bool(g.get("is_admin")) or int(row["profile_id"]) == int(g.profile_id))


def _view(row, names=None):
    about = SL.about(row)
    now = time.time()
    out = {"id": row["id"], "kind": row["kind"], "title": about["title"], "subtitle": about["subtitle"],
           "count": about["count"], "state": SL.state(row, now), "created_at": row["created_at"],
           "open_by": row["open_by"], "opened_at": row["opened_at"], "watch_until": row["visit_until"],
           "ref_id": row["ref_id"], "season": row["season"], "art": SL.plain_picture(about["art"]), "playing": None,
           "mode": row.get("mode"), "persistent": SL.is_playlist(row), "claim": SL.claimed(row),
           # may its files be downloaded. null: it has none to give
           "files": SF.allowed(get_database(), row) if SF.possible(row) else None}
    if SL.is_party(row):
        out["count"] = PL.guests_here(row, now) if row["ended_at"] is None else 0
        out["pin"] = PL.pin_of(_secret(), row)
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
    if SL.is_playlist(row):
        try:
            from core.player import playlist_catalog as CAT
            out["catalog"] = CAT.state_of(get_database(), int(row["profile_id"]), int(row["ref_id"]))
        except Exception:  # noqa: BLE001 - catalog state is decoration on the list
            out["catalog"] = {"published": False, "last_error": None}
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
    if PL.forget_over(get_database(), rows):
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
    if body.get("files") is True and not can(None, SF.PERMISSION):
        return _no_files_right()
    try:
        if str(body.get("kind") or "") == SL.PLAYLIST_KIND:
            row, token = SL.create_playlist(get_database(), int(g.profile_id), body.get("id"),
                                             str(body.get("mode") or "mirror"))
        elif str(body.get("kind") or "") == SL.PARTY_KIND:
            row, token = PL.create(get_database(), int(g.profile_id), body.get("id"), _secret())
        else:
            row, token = SL.create(get_database(), int(g.profile_id), str(body.get("kind") or ""), body.get("id"),
                                   body.get("season"))
        if body.get("files") is True:
            row = SF.allow(get_database(), row, True)
    except SL.Shut as e:
        return _shut(e)
    _catalog_sync(row)
    return _made(row, token)


def _no_files_right():
    return jsonify({"success": False, "error": "not_allowed",
                    "message": "Letting people download files isn't part of your profile."}), 403


@bp.route("/api/share-links/<int:link_id>/files", methods=["POST"])
@requires(SL.PERMISSION)
@device_playback
def link_files(link_id):
    """{"on": true}: whoever opens this music link may download its files"""
    row = SL.by_id(get_database(), link_id)
    if not _mine_or_admin(row) or row["ended_at"] is not None:
        return jsonify({"success": False, "error": "not_found", "message": "There's no such link."}), 404
    body = request.get_json(silent=True)
    on = body.get("on") if isinstance(body, dict) else None
    if not isinstance(on, bool):
        return jsonify({"success": False, "error": "bad_request", "message": "Say if downloads are on or off."}), 400
    if on and not can(None, SF.PERMISSION):
        return _no_files_right()
    try:
        return jsonify({"success": True, "link": _view(SF.allow(get_database(), row, on))})
    except SL.Shut as e:
        return _shut(e)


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
    _catalog_sync(row)
    return _made(row, token, status=200)


@bp.route("/api/share-links/<int:link_id>/pin", methods=["POST"])
@requires(SL.PERMISSION)
@device_playback
def link_pin(link_id):
    """{"on": true}: guests of this party type four digits to come in. again:
    other digits. {"on": false}: the link alone is enough"""
    row = SL.by_id(get_database(), link_id)
    if not _mine_or_admin(row) or not SL.is_party(row) or row["ended_at"] is not None:
        return jsonify({"success": False, "error": "not_found", "message": "There's no such link."}), 404
    body = request.get_json(silent=True)
    on = body.get("on") if isinstance(body, dict) else None
    if not isinstance(on, bool):
        return jsonify({"success": False, "error": "bad_request", "message": "Say if the PIN is on or off."}), 400
    return jsonify({"success": True, "link": _view(PL.set_pin(get_database(), row, on, _secret()))})


def _is_connect_port(url: str) -> bool:
    """the paired apps' own port turns every other browser away already"""
    from core.connect import rendezvous as RV
    return url == RV.public_address(get_database, config_manager)


@bp.route("/api/share-links/<int:link_id>/clear-claim", methods=["POST"])
@requires(SL.PERMISSION)
@device_playback
def clear_claim(link_id):
    """any server may follow the link again"""
    if not _mine_or_admin(SL.by_id(get_database(), link_id)):
        return jsonify({"success": False, "error": "not_found", "message": "There's no such link."}), 404
    SL.clear_claim(get_database(), link_id)
    return jsonify({"success": True})


@bp.route("/api/share-links/<int:link_id>", methods=["DELETE"])
@requires(SL.PERMISSION)
@device_playback
def end_link(link_id):
    row = SL.by_id(get_database(), link_id)
    if not _mine_or_admin(row):
        return jsonify({"success": False, "error": "not_found", "message": "There's no such link."}), 404
    SL.end(get_database(), link_id)
    _catalog_sync(row)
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
        token = SL.token_of(None, row) if meta["cover"] else None
        art = f"/api/shared/{token}/cover?v={meta['cover']}" if token else None
        if art is None and row["mode"] == "stream":
            live = SL.playlist_items(get_database(), row)
            art = SL.picture_url(live[0]["art"], SL.picture_key(_secret(), row["id"])) if live else None
        return {"kind": "playlist", "mode": row["mode"], "title": meta["name"],
                "subtitle": f"{meta['count']} song" + ("s" if meta["count"] != 1 else ""),
                "overview": meta["description"], "count": meta["count"], "art": art, "wide": None,
                "by": _names().get(int(row["profile_id"]), ""), "tracks": meta["tracks"],
                "files": SF.allowed(get_database(), row)}
    if SL.is_party(row):
        # who's in there and what's on is for who comes in, and behind a pin
        # its name too
        locked = PL.is_locked(row)
        return {"kind": SL.PARTY_KIND, "title": "Listening party" if locked else SL.about(row)["title"], "pin": locked,
                "subtitle": "" if locked else "Listening party", "overview": "",
                "count": 0, "art": None, "wide": None, "by": _names().get(int(row["profile_id"]), "")}
    about = SL.about(row)
    key = SL.picture_key(_secret(), row["id"])
    return {"kind": row["kind"], "title": about["title"], "subtitle": about["subtitle"],
            "overview": about["overview"], "count": about["count"], "art": SL.picture_url(about["art"], key),
            "wide": SL.picture_url(about["wide"], key, wide=True), "by": _names().get(int(row["profile_id"]), ""),
            "files": SF.allowed(get_database(), row)}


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
        body = request.get_json(silent=True) if (request.content_length or 0) <= SL.SAID_LONG else None
        body = body if isinstance(body, dict) else {}
        _past_the_pin(SL.by_token(get_database(), token), body.get("pin"))
        row, key = SL.open_link(g, get_database(), token, name=body.get("name"))
        logger.info("share link %s opened", row["id"])
        return jsonify({"success": True, "key": key, **_visit(row)})
    return _guarded(work)


def _past_the_pin(row, said) -> None:
    """raises Shut until a party's pin is right. said without one, it's only
    asked for: that costs no try"""
    if row is None or row["ended_at"] is not None or not SL.is_party(row) or not PL.is_locked(row):
        return
    if not str(said or "").strip():
        raise SL.Shut(403, "pin", "This party has a PIN. Ask whoever sent you the link.")
    now, here, all_of_it = time.time(), f"{row['id']}:{_client()}", str(row["id"])
    if _pins.is_locked(here, now)[0] or _pins_anywhere.is_locked(all_of_it, now)[0]:
        raise SL.Shut(429, "slow_down", "Too many tries. Wait a few minutes.")
    if not PL.right_pin(_secret(), row, said):
        _pins.record_failure(here, now)
        _pins_anywhere.record_failure(all_of_it, now)
        raise SL.Shut(403, "pin", "That's not the PIN. Try again.")


def _visit(row):
    key = SL.picture_key(_secret(), row["id"])
    if SL.is_party(row):
        return {**_card(row), "items": [], "watch_until": row["visit_until"], "pictures": key, "party": _room(row)}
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
    """this server's connect fingerprint, for the one following to show.
    nothing trusts it"""
    try:
        from core.connect.server_key import server_identity
        return server_identity(get_database(), config_manager).fingerprint
    except Exception:  # noqa: BLE001 - no identity at hand: the list still serves
        logger.debug("server fingerprint unavailable", exc_info=True)
        return None


@bp.route("/api/shared/<token>/tracks", methods=["GET"])
@public
def link_tracks(token):
    """a playlist link as plain data, for a server that follows it: the songs'
    names, what the music services call them, and on a link that plays the id
    each one plays by"""
    def work():
        db = get_database()
        row = _standing_row(db, token)
        SL.server_may_read(row, request.headers, request.path)
        return jsonify({"success": True, "kind": "playlist", "mode": row["mode"],
                        "server": _server_fingerprint(),
                        **SL.playlist_metadata(db, row, for_server=True)})
    return _guarded(work)


@bp.route("/api/shared/<token>/cover", methods=["GET"])
@public
@device_playback
def link_cover(token):
    """a playlist link's picture: for its page, for the chat it was sent in,
    for a server that follows it or found it in the catalog, and for the apps,
    where your own playlist stands in the catalog too"""
    def work():
        db = get_database()
        data = SC.picture(SL.playlist_row(db, _standing_row(db, token)))
        if data is None:
            return jsonify({"success": False, "error": "no_cover", "message": "This playlist has no picture."}), 404
        response = make_response(data)
        response.headers["Content-Type"] = "image/jpeg"
        response.headers["Cache-Control"] = "private, max-age=3600"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
    return _guarded(work)


@bp.route("/api/shared/<token>/claim", methods=["POST"])
@public
def claim_link(token):
    """a server asks to be the only one that follows this link. signed with its
    connect identity, its public key in the body to check that with. the first
    one wins"""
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
            raise SL.Shut(403, "signature", "That isn't signed by the server it says it's from.")
        if not SL.claim(db, row["id"], lookup_id, key, signed_at=SL.signed_at(request.headers)):
            raise SL.taken()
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
    row = {**row, "visit_until": here["visit_until"], "visit_id": here["visit_id"]} if SL.is_party(row) else row
    try:
        return jsonify({"success": True, **_visit(row)})
    except SL.Shut as e:
        return _shut(e)


# ── taking the files along ───────────────────────────────────────────────

@bp.route("/api/shared/files", methods=["GET"])
@public
def link_song_files():
    """what a visit may download, each with an address of its own: every song
    as the file it is, and all of them in one zip. ``busy``: not right now"""
    visit = SL.current()
    row = SL.by_id(get_database(), visit["id"]) if visit else None
    if row is None:
        return _shut(SL.Shut(404, "gone", "This link doesn't work."))
    if not SF.allowed(get_database(), row):
        return _shut(SL.Shut(403, "no_files", "The music in this link can be played, not downloaded."))
    try:
        found = SF.songs(get_database(), visit)
    except SL.Shut as e:
        return _shut(e)
    if not found:
        return _shut(SL.Shut(404, "nothing_here", "None of these files are here right now."))
    secret, one = _secret(), len(found) == 1
    name, whole = (None, None) if one else SF.whole(get_database(), row, found)
    return jsonify({
        "success": True, "busy": not SF.room(row["id"]),
        "all": None if one else {"url": SF.address(secret, visit, SF.ALL), "name": f"{name}.zip",
                                 "size": zip_length(whole)},
        "songs": [{"id": s.id, "title": s.title, "artist": s.artist, "album": s.album, "album_artist": s.album_artist,
                   "disc": s.disc, "number": s.number, "year": s.year, "duration_ms": s.duration_ms, "size": s.size,
                   "name": SF.song_name(s), "url": SF.address(secret, visit, s.id)} for s in found]})


@bp.route("/api/shared/get/<key>", methods=["GET"])
@public
def link_download(key):
    """one song's file, or all of them as a zip: a browser's plain download,
    so everything it needs to be let in is in the address"""
    db = get_database()
    try:
        row, what = SF.opened(db, _secret(), key)
        if not SF.allowed(db, row):
            raise SL.Shut(403, "no_files", "The music in this link can be played, not downloaded.")
        SL.become(g, db, row)
        found = SF.songs(db, g.share_visit, None if what == SF.ALL else int(what))
        if not found:
            raise SL.Shut(404, "nothing_here", "That file isn't here right now.")
        name, whole = SF.whole(db, row, found) if what == SF.ALL else (None, None)
        size = zip_length(whole) if whole else found[0].size
        start, end = (0, size - 1) if whole else _part_asked(size)
        chunks = zip_stream(whole) if whole else SF.a_file(found[0].path, start, end)
        sending = SF.Sending(row["id"], chunks)
    except SL.Shut as e:
        return _shut(e)
    except SF.Busy:
        return _shut(SL.Shut(503, "busy", "Too many downloads at once. Try again in a few minutes."))
    until = row["visit_until"] if row.get("mode") is not None else None
    response = Response(SL.while_open(sending, db, row["id"], until=until), direct_passthrough=True)
    response.call_on_close(sending.close)
    if whole:
        response.mimetype = "application/zip"
        response.headers.update(zip_headers(name, size))
    else:
        from core.player.sources.music import audio_mime
        response.mimetype = audio_mime(found[0].path)
        response.headers.update({"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1),
                                 "Cache-Control": "no-store", "Content-Disposition":
                                 f"attachment; filename*=UTF-8''{quote(SF.song_name(found[0]), safe='')}"})
        if (start, end) != (0, size - 1):
            response.status_code = 206
            response.headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _part_asked(size):
    """(first, last) byte for a download that goes on where it stopped"""
    asked = request.range
    if asked is None or asked.units != "bytes" or len(asked.ranges) != 1:
        return 0, size - 1
    at = asked.range_for_length(size)
    if at is None:
        raise SL.Shut(416, "past_the_end", "There's nothing left of that file.")
    return at[0], at[1] - 1


# ── in the room, as a guest ──────────────────────────────────────────────

def _here():
    """(the link, the guest's number, the party's id) of this request. the gate
    let only a party link's visitor through to here"""
    at = SL.current()
    row = SL.by_id(get_database(), at["id"]) if at else None
    if row is None or not SL.is_party(row) or at.get("visit_id") is None:
        raise SL.Shut(404, "gone", "This link doesn't work.")
    PL.standing(get_database(), row)
    return row, PL.guest_id(at["visit_id"]), PL.party_id(row)


_ROOM = ("id", "title", "status", "position", "position_at", "resume_at", "server_now", "control_mode", "can_control",
         "is_host", "is_member", "created_at", "item_type", "item_id")
_SONG = ("id", "track_id", "title", "artist", "album", "album_id", "artwork", "duration_ms", "may_play", "asked")


def _as_guest(party, key):
    """the room as a guest gets it: names, no numbers of anyone here"""
    def who(p):
        return {k: p[k] for k in ("name", "avatar_color", "guest") if p and p.get(k)}

    def song(s):
        out = {k: s.get(k) for k in _SONG}
        out.update(profile=who(s.get("profile")), added_by=0, yours=bool(s.get("yours")),
                   artwork=SL.picture_url(["album", "album", s["album_id"]], key) if s.get("album_id") else None)
        return out

    music = party["music"]
    out = {k: party.get(k) for k in _ROOM}
    out.update(
        host_profile=who(party.get("host_profile")), host_profile_id=0,
        members=[{"profile_id": n, "is_host": m["is_host"], "you": m["you"], "ready": True, "status": m["status"],
                  "joined_at": m["joined_at"], "seen_at": m["seen_at"], "profile": who(m.get("profile"))}
                 for n, m in enumerate(party["members"])],
        messages=[{"id": m["id"], "profile_id": 0, "kind": m["kind"], "body": m["body"], "created_at": m["created_at"],
                   "you": m["you"], "profile": who(m.get("profile"))} for m in party["messages"]],
        music={**{k: music[k] for k in ("song_id", "adds", "sound", "plays", "finished", "rev", "can_add") if k in music},
               **{k: [song(s) for s in music[k]] for k in ("songs", "suggestions") if k in music}})
    return out


def _shown(party, row, guest):
    from api.player import _hydrate_party_profiles, _profiles_by_id
    for s in [*party["music"].get("songs", []), *party["music"].get("suggestions", [])]:
        s["yours"] = s["added_by"] == guest
    return _as_guest(_hydrate_party_profiles(party, _profiles_by_id()), SL.picture_key(_secret(), row["id"]))


def _room(row, rev=None):
    from api.player import player_db
    from core.player import parties
    guest = PL.guest_id(row["visit_id"])
    party = parties.get_party(player_db(), PL.party_id(row), guest, music_rev=rev)
    if not party or party["status"] == "ended" or not party.get("music"):
        raise SL.Shut(404, "gone", "This listening party is over.")
    if not party["is_member"]:
        party = parties.join_party(player_db(), PL.party_id(row), guest, ready=True)
    return _shown(party, row, guest)


def _in_room(work):
    from core.player.parties import PartyError
    try:
        return work(*_here())
    except SL.Shut as e:
        return _shut(e)
    except PartyError as e:
        return jsonify({"success": False, "error": "not_now", "message": str(e)}), 400


@bp.route("/api/shared/party", methods=["GET"])
@public
def party_room():
    """the room as it is now. ``rev``: the queue they already have"""
    return _in_room(lambda row, guest, party: jsonify({"success": True, "party": _room(
        {**row, "visit_id": PL.visit_of(guest)}, request.args.get("rev", type=int))}))


@bp.route("/api/shared/party/chat", methods=["POST"])
@public
def party_say():
    def work(row, guest, party):
        from api.player import player_db
        from core.player import parties
        if not PL.may_say(guest):
            raise parties.PartyError("Slow down a little")
        said = parties.post_message(player_db(), party, guest, request.get_json(silent=True))
        return jsonify({"success": True, "message": {**said, "profile_id": 0, "profile": {"name": "You"}}})
    return _in_room(work)


@bp.route("/api/shared/party/find", methods=["GET"])
@public
def party_find():
    """songs a guest could ask for, where the host lets others add"""
    def work(row, guest, party):
        from contextlib import closing

        from api.player_listening import songs_of
        from core.library2.quick_search import quick_search
        if not PL.may_look(get_database(), row):
            raise SL.Shut(403, "host_only", "Only the host adds songs here.")
        q = str(request.args.get("q") or "").strip()[:100]
        if len(q) < 2:
            return jsonify({"success": True, "songs": []})
        with closing(get_database()._get_connection()) as conn:
            found = quick_search(conn, q, artists=0, albums=0, songs=60)["songs"]
        return jsonify({"success": True, "songs": _for_guest(row, songs_of([s["id"] for s in found])[:25])})
    return _in_room(work)


def _for_guest(row, songs):
    return [{**{k: s.get(k) for k in ("track_id", "title", "artist", "album", "duration_ms")},
             "artwork": _cover(row, s.get("album_id"))} for s in songs]


def _cover(row, album_id):
    return SL.picture_url(["album", "album", album_id], SL.picture_key(_secret(), row["id"])) if album_id else None


@bp.route("/api/shared/party/browse", methods=["GET"])
@public
def party_browse():
    """the host's library for a guest who may ask for songs: the artists by
    name (``page``), one ``artist``'s albums, or one ``album``'s songs"""
    def work(row, guest, party):
        from contextlib import closing

        from api.player_listening import songs_of
        from core.player import party_browse as B
        if not PL.may_look(get_database(), row):
            raise SL.Shut(403, "host_only", "Only the host adds songs here.")
        album, artist = request.args.get("album", type=int), request.args.get("artist", type=int)
        with closing(get_database()._get_connection()) as conn:
            if album is not None:
                got = B.songs_on(conn, album)
            elif artist is not None:
                got = B.albums_of(conn, artist)
            else:
                got = B.artists(conn, request.args.get("page", 1, type=int))
        if got is None:
            raise SL.Shut(404, "not_here", "That isn't here any more.")
        if album is not None:
            got = {"album": {**got["album"], "artwork": _cover(row, album)}, "songs": _for_guest(row, songs_of(got["ids"]))}
        elif artist is not None:
            got["albums"] = [{**a, "artwork": _cover(row, a["id"])} for a in got["albums"]]
        else:
            got["artists"] = [{"id": a["id"], "name": a["name"], "artwork": _cover(row, a["album_id"])}
                              for a in got["artists"]]
        return jsonify({"success": True, **got})
    return _in_room(work)


@bp.route("/api/shared/party/events", methods=["GET"])
@public
def party_events():
    """says when to ask /api/shared/party again (core/player/party_bell.py)"""
    from core.player import party_bell
    return _in_room(lambda row, guest, party: party_bell.answer(party))


@bp.route("/api/shared/party/songs", methods=["POST"])
@public
def party_add():
    """one song into the queue, or up as a suggestion, by what the host allows"""
    def work(row, guest, party):
        from api.player import player_db
        from api.player_listening import songs_of
        from core.player import listening
        body = request.get_json(silent=True)
        wanted = body.get("tracks") if isinstance(body, dict) else None
        got = listening.add(player_db(), party, guest, songs_of((wanted if isinstance(wanted, list) else [])[:1]))
        added = got.pop("added", None)
        return jsonify({"success": True, "added": added, "party": _shown(got, row, guest)})
    return _in_room(work)


@bp.route("/api/shared/party/songs/<int:song_id>", methods=["POST"])
@public
def party_take_back(song_id):
    """a song of their own that hasn't played yet"""
    def work(row, guest, party):
        from api.player import player_db
        from core.player import listening, parties
        body = request.get_json(silent=True)
        action = body.get("action") if isinstance(body, dict) else None
        if action not in ("remove", "dismiss"):
            raise parties.PartyError("Only the host can do that")
        return jsonify({"success": True, "party": _shown(
            listening.change_song(player_db(), party, guest, song_id, action), row, guest)})
    return _in_room(work)


@bp.route("/api/shared/party/leave", methods=["POST"])
@public
def party_leave():
    def work(row, guest, party):
        PL.put_out(get_database(), party, PL.visit_of(guest))
        return jsonify({"success": True})
    return _in_room(work)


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

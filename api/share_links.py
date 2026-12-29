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

from flask import Blueprint, Response, g, jsonify, make_response, request, stream_with_context

from core.connect.device_access import device_playback
from core.permissions import public, requires
from core.player import party_links as PL
from core.player import share_downloads as SD
from core.player import share_links as SL
from core.profile_context import admin_only
from core.security.rate_limit import AttemptLimiter
from utils.logging_config import get_logger

logger = get_logger("api.share_links")

bp = Blueprint("share_links", __name__)

get_database = None
config_manager = None
_require_login_enabled = None

# a token is 24 random bytes, so nobody guesses one; this is for noise
_wrong = AttemptLimiter(max_attempts=30, window_seconds=300)
# strict 4-digit party PIN brute-force limiter: 5 failures / 5 minutes per IP
_pin_limiter = AttemptLimiter(max_attempts=5, window_seconds=300)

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
           "mode": row.get("mode"), "persistent": SL.is_playlist(row), "claim": SL.claimed(row)}
    if SL.is_party(row):
        out["count"] = PL.guests_here(row, now) if row["ended_at"] is None else 0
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
    try:
        if str(body.get("kind") or "") == SL.PLAYLIST_KIND:
            row, token = SL.create_playlist(get_database(), int(g.profile_id), body.get("id"),
                                             str(body.get("mode") or "mirror"))
        elif str(body.get("kind") or "") == SL.PARTY_KIND:
            row, token = PL.create(get_database(), int(g.profile_id), body.get("id"), _secret())
        else:
            row, token = SL.create(get_database(), int(g.profile_id), str(body.get("kind") or ""), body.get("id"),
                                   body.get("season"))
    except SL.Shut as e:
        return _shut(e)
    _catalog_sync(row)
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
    _catalog_sync(row)
    return _made(row, token, status=200)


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
        key = SL.picture_key(_secret(), row["id"])
        art = None
        if row["mode"] == "stream":
            live = SL.playlist_items(get_database(), row)
            art = SL.picture_url(live[0]["art"], key) if live else None
        return {"kind": "playlist", "mode": row["mode"], "title": meta["name"],
                "subtitle": f"{meta['count']} song" + ("s" if meta["count"] != 1 else ""),
                "overview": meta["description"], "count": meta["count"], "art": art, "wide": None,
                "by": _names().get(int(row["profile_id"]), ""), "tracks": meta["tracks"]}
    if SL.is_party(row):
        # who's in there and what's on is for who comes in
        return {"kind": SL.PARTY_KIND, "title": SL.about(row)["title"], "subtitle": "Listening party", "overview": "",
                "count": 0, "art": None, "wide": None, "by": _names().get(int(row["profile_id"]), "")}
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
        body = request.get_json(silent=True) if (request.content_length or 0) <= SL.SAID_LONG else None
        row, key = SL.open_link(g, get_database(), token, name=body.get("name") if isinstance(body, dict) else None)
        logger.info("share link %s opened", row["id"])
        return jsonify({"success": True, "key": key, **_visit(row)})
    return _guarded(work)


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
        key = SL.picture_key(_secret(), row["id"])
        songs = [{**{k: s.get(k) for k in ("track_id", "title", "artist", "album", "duration_ms")},
                  "artwork": SL.picture_url(["album", "album", s["album_id"]], key) if s.get("album_id") else None}
                 for s in songs_of([s["id"] for s in found])[:25]]
        return jsonify({"success": True, "songs": songs})
    return _in_room(work)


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
        PL.party_events.publish(party, "member_left", {"party_id": party})
        return jsonify({"success": True})
    return _in_room(work)


@bp.route("/api/shared/party/join", methods=["POST"])
@public
def party_join_with_pin():
    """Join a listening party share link, verifying an optional 4-digit PIN
    with constant-time compare and 5-failures/5m per-IP rate limiting."""
    body = request.get_json(silent=True) or {}
    token = str(body.get("token") or "").strip()
    name = body.get("name") or "Guest"
    pin = body.get("pin")
    if not token:
        return jsonify({"success": False, "error": "missing_token", "message": "Share token is required."}), 400
    ip, now = request.remote_addr or "unknown", time.time()
    locked, retry = _pin_limiter.is_locked(ip, now)
    if locked:
        return jsonify({"success": False, "error": "rate_limited", "message": "Too many PIN attempts."}), 429, {
            "Retry-After": str(retry)
        }
    try:
        row = SL.look(g, get_database(), token)
    except SL.Shut as e:
        return _shut(e)
    if not SL.is_party(row):
        return jsonify({"success": False, "error": "not_a_party", "message": "That link is not a listening party."}), 400
    pid = PL.party_id(row)
    if not PL.verify_party_pin(get_database(), pid, pin):
        _pin_limiter.record_failure(ip, now)
        return jsonify({"success": False, "error": "invalid_pin", "message": "Incorrect 4-digit access PIN."}), 403
    try:
        opened, key = PL.open_link(g, get_database(), row, name, now=now)
    except SL.Shut as e:
        return _shut(e)
    PL.party_events.publish(pid, "member_joined", {"party_id": pid})
    return jsonify({"success": True, "visit_key": key, "party": _room(opened)})


@bp.route("/api/shared/party/events", methods=["GET"])
@public
def party_events_sse():
    """Real-time SSE event stream for Listen Together guests with 20s heartbeats."""
    try:
        row, guest, party = _here()
    except SL.Shut as e:
        return _shut(e)
    once = request.args.get("once") in ("1", "true")

    def generate():
        pid, pair = PL.party_events.subscribe(party)
        ev, q = pair
        try:
            init_payload = json.dumps({"party_id": pid, "ts": time.time()})
            yield f"event: connected\ndata: {init_payload}\n\n"
            if once:
                return
            while True:
                fired = ev.wait(timeout=PL.SSE_HEARTBEAT_SECONDS)
                if not fired:
                    yield ": heartbeat\n\n"
                    continue
                ev.clear()
                while q:
                    msg = q.popleft()
                    yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'])}\n\n"
        finally:
            PL.party_events.unsubscribe(pid, pair)

    resp = Response(stream_with_context(generate()), mimetype="text/event-stream")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["X-Accel-Buffering"] = "no"
    return resp


@bp.route("/api/shared/party/artists", methods=["GET"])
@public
def party_browse_artists():
    """Browse artists in the host's library when guest adds/suggestions are enabled."""
    def work(row, guest, party):
        from contextlib import closing
        if not PL.may_look(get_database(), row):
            raise SL.Shut(403, "host_only", "Only the host browses songs here.")
        q = str(request.args.get("q") or "").strip()[:100]
        limit = max(1, min(int(request.args.get("limit", 40) or 40), 100))
        with closing(get_database()._get_connection()) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            table = "lib2_artists" if "lib2_artists" in tables else ("artists" if "artists" in tables else None)
            if not table:
                return jsonify({"success": True, "artists": []})
            if q:
                rows = conn.execute(
                    f"SELECT id, name FROM {table} WHERE LOWER(name) LIKE ? ORDER BY name ASC LIMIT ?",  # noqa: S608
                    (f"%{q.lower()}%", limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT id, name FROM {table} ORDER BY name ASC LIMIT ?",  # noqa: S608
                    (limit,),
                ).fetchall()
        return jsonify({"success": True, "artists": [{"id": r[0], "name": r[1]} for r in rows]})
    return _in_room(work)


@bp.route("/api/shared/party/albums", methods=["GET"])
@public
def party_browse_albums():
    """Browse albums in the host's library when guest adds/suggestions are enabled."""
    def work(row, guest, party):
        from contextlib import closing
        if not PL.may_look(get_database(), row):
            raise SL.Shut(403, "host_only", "Only the host browses albums here.")
        q = str(request.args.get("q") or "").strip()[:100]
        artist_id = request.args.get("artist_id", type=int)
        limit = max(1, min(int(request.args.get("limit", 40) or 40), 100))
        with closing(get_database()._get_connection()) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            table = "lib2_albums" if "lib2_albums" in tables else ("albums" if "albums" in tables else None)
            if not table:
                return jsonify({"success": True, "albums": []})
            clauses: list[str] = []
            params: list = []
            if q:
                clauses.append("LOWER(title) LIKE ?")
                params.append(f"%{q.lower()}%")
            if artist_id is not None:
                clauses.append("artist_id = ?")
                params.append(artist_id)
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(limit)
            rows = conn.execute(
                f"SELECT id, title, artist_id FROM {table} {where} ORDER BY title ASC LIMIT ?",  # noqa: S608
                tuple(params),
            ).fetchall()
        key = SL.picture_key(_secret(), row["id"])
        albums = [
            {
                "id": r[0],
                "title": r[1],
                "artist_id": r[2],
                "artwork": SL.picture_url(["album", "album", r[0]], key),
            }
            for r in rows
        ]
        return jsonify({"success": True, "albums": albums})
    return _in_room(work)


@bp.route("/api/share-links/<int:link_id>/download-policy", methods=["POST"])
@admin_only
def set_share_download_policy(link_id: int):
    """Admin-gated opt-in toggle for public ZIP64 downloads on a share link (off by default)."""
    body = request.get_json(silent=True) or {}
    allow = bool(body.get("allow_download", False))
    result = SD.set_allow_download(get_database(), link_id, allow)
    return jsonify({"success": True, **result})


@bp.route("/api/shared/<token>/download.zip", methods=["GET"])
@public
def download_shared_zip64(token: str):
    """Stream an uncompressed ZIP64 archive when ``allow_download`` is explicitly enabled."""
    try:
        row = SL.look(g, get_database(), token)
    except SL.Shut as e:
        return _shut(e)
    if not SD.is_download_allowed(get_database(), int(row["id"])):
        return jsonify({"success": False, "error": "downloads_disabled",
                        "message": "Downloads are not enabled for this share link."}), 403
    entries = []
    if SL.is_playlist(row):
        tracks = get_database().get_mirrored_playlist_tracks(
            int(row["ref_id"]), profile_id=int(row["profile_id"])
        ) or []
        for idx, tr in enumerate(tracks, start=1):
            fp = tr.get("file_path") or tr.get("path")
            if fp:
                entries.append({
                    "path": fp,
                    "arcname": f"{idx:02d} - {tr.get('artist', 'Unknown')} - {tr.get('title', 'Track')}",
                })
    if not entries:
        return jsonify({"success": False, "error": "no_files", "message": "No downloadable files found."}), 404
    about = SL.about(row)
    safe_zip_name = SD.sanitize_archive_name(about.get("title") or "soulsync_share", "soulsync_share") + ".zip"
    resp = Response(stream_with_context(SD.stream_zip64_chunks(entries)), mimetype="application/zip")
    resp.headers["Content-Disposition"] = f'attachment; filename="{safe_zip_name}"'
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/api/player/music/shares/import-files", methods=["POST"])
@requires("music.access")
def import_shared_music_files():
    """Direct file-copy import of shared audio files, reusing existing local copies."""
    body = request.get_json(silent=True) or {}
    target_dir = str(body.get("target_dir") or "").strip()
    entries = body.get("entries")
    if not target_dir or not isinstance(entries, list):
        return jsonify({"success": False, "error": "target_dir and entries are required"}), 400
    existing_hashes = set(body.get("existing_hashes") or ())
    result = SD.import_shared_files(target_dir, entries, existing_hashes=existing_hashes)
    return jsonify({"success": True, **result})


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

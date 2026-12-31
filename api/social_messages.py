"""messages with friends, the HTTP side (core/social/messages.py does the work).

* GET  /api/social/messages                      the conversations, and how messages stand
* GET  /api/social/messages/unread               how many are unread. what the badges ask
* GET  /api/social/messages/with/<handle>        one conversation, the newest 50 (?before=n: older)
* POST /api/social/messages/send                 {handle, text, id}
* POST /api/social/messages/again                {id}: one that didn't go out
* POST /api/social/messages/read                 {handle, n}: read up to there
* POST /api/social/messages/clear                {handle}: this server's copy
* POST /api/social/messages/settings             {on, read_receipts, new_key}
* POST /api/social/messages/report               {handle, ids, reason, note}: only the messages named go along

always the profile that's signed in, for an admin too: nobody reads somebody
else's by naming them, and no api key gets in at all.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Optional, Tuple

from flask import Blueprint, g, jsonify, request

from api.social import _body, _color, _no, _picture, _said, _text, rules_first
from core.connect.device_access import device_playback
from core.permissions import requires
from core.social import boxes, message_worker, reports
from core.social import messages as M
from core.social import metasync_social as MS
from core.social.access import PERMISSION
from core.social.message_store import UNDELIVERED_DAYS, Store
from utils.logging_config import get_logger

logger = get_logger("api.social_messages")

bp = Blueprint("social_messages", __name__)

get_database = None
config_manager = None
get_player_database = None

_PAGE = 50

STATES = {
    "no_metasync": "Messages need MetaSync. An admin can connect it in Settings, under Connections.",
    "no_profile": "Make your profile first. Then your friends can write to you.",
    "no_library": M.LIBRARY_MISSING,
    "off": "Messages are off for you.",
    "waits": "MetaSync hasn't taken your key yet, so messages can't go out. SoulSync keeps trying.",
}


def configure(*, get_database, config_manager, get_player_database=None):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager
    if get_player_database is None:
        from database.player_database import get_player_database as _gpd
        get_player_database = _gpd
    globals()["get_player_database"] = get_player_database


def create_blueprint():
    return bp


def start() -> None:
    """at the server's start (web_server.py)"""
    message_worker.begin(get_player_database, get_database, config_manager)


def _me() -> Tuple[Optional[int], Any]:
    from api.auth import matched_api_key
    from core.profile_context import get_current_profile_id

    if getattr(g, "profile_key", None) or matched_api_key() is not None:
        return None, _no("messages can't be read or sent with an API key", 403)
    pid = get_current_profile_id()
    return (None, _no("sign in first", 401)) if pid is None else (int(pid), None)


# ── what the pages get ───────────────────────────────────────────────────

def _person(peer: Dict[str, Any]) -> Dict[str, Any]:
    can = ("not_friends" if not peer.get("friend")
           else "yes" if boxes.public_bytes(peer.get("enc_public_key")) else "off")
    return {"profile_id": str(peer.get("peer_id") or ""), "handle": _text(peer.get("handle"), 64),
            "display_name": _text(peer.get("display_name"), 64) or "Somebody",
            "avatar_data_url": _picture(peer.get("avatar_data_url")),
            "avatar_color": _color(peer.get("avatar_color")),
            "can": can, "why_not": None if can == "yes" else M.why(can)}


def _message(m: Dict[str, Any]) -> Dict[str, Any]:
    out = {"id": m["id"], "n": m["n"], "mine": m["direction"] == "out", "kind": m["kind"], "text": m["body"],
           "at": m["sent_at"], "state": None, "why_not": None,
           "unread": m["direction"] == "in" and not m["read_at"]}
    if out["mine"]:
        state = ("read" if m["read_at"] else "delivered" if m["delivered_at"] else m["state"])
        if state == "sent" and time.time() - m["sent_at"] > UNDELIVERED_DAYS * 86400:
            state = "gone"
        out.update(state=state, why_not=M.why(m["reason"]) if state == "failed" else None)
    return out


def _peer(pid: int, handle: Any, *, ask: bool = True) -> Optional[Dict[str, Any]]:
    handle = MS.clean_handle(handle)
    if not handle:
        return None
    db = get_player_database()
    store = Store(db)
    found = store.by_handle(pid, handle)
    # a friend this server hasn't noted yet, or not for a while
    if ask and (found is None or time.time() - found["noted_at"] > 300) and MS.CAT.configured(config_manager):
        MS.friends(db, config_manager, pid)
        found = store.by_handle(pid, handle)
    return found


def _standing(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    state = M.state(row, config_manager)
    return {"state": state, "words": STATES.get(state), "read_receipts": bool((row or {}).get("read_receipts", True)),
            "text_max": M.TEXT_MAX}


# ── routes ───────────────────────────────────────────────────────────────

@bp.route("/api/social/messages", methods=["GET"])
@requires(PERMISSION)
@device_playback
def conversations():
    pid, err = _me()
    if err is not None:
        return err
    message_worker.seen(pid)
    db = get_player_database()
    store = Store(db)
    talks = store.conversations(pid)
    return jsonify({**_standing(db.get_social_profile(pid)),
                    "unread": sum(t["unread"] for t in talks),
                    "conversations": [{**_person(t["peer"]), "unread": t["unread"], "last": _message(t["last"])}
                                      for t in talks],
                    "friends": [_person(p) for p in store.friends(pid)]})


@bp.route("/api/social/messages/unread", methods=["GET"])
@requires(PERMISSION)
@device_playback
def unread():
    pid, err = _me()
    if err is not None:
        return err
    message_worker.seen(pid)
    db = get_player_database()
    on = M.state(db.get_social_profile(pid), config_manager) in ("on", "waits")
    return jsonify({"on": on, "unread": sum(Store(db).unread(pid).values()) if on else 0})


@bp.route("/api/social/messages/with/<handle>", methods=["GET"])
@requires(PERMISSION)
@device_playback
def conversation(handle: str):
    pid, err = _me()
    if err is not None:
        return err
    message_worker.seen(pid)
    peer = _peer(pid, handle)
    if peer is None:
        return _no("that profile wasn't found", 404)
    db = get_player_database()
    row = db.get_social_profile(pid)
    before = request.args.get("before", type=int)
    found = Store(db).page(pid, peer["peer_id"], before=before, limit=_PAGE + 1)
    return jsonify({**_standing(row), "person": _person(peer),
                    "messages": [_message(m) for m in found[-_PAGE:]], "more": len(found) > _PAGE,
                    "safety_code": boxes.safety_code(str((row or {}).get("enc_public_key") or ""),
                                                     str(peer.get("enc_public_key") or "")),
                    "key_changed_at": peer.get("key_changed_at")})


@bp.route("/api/social/messages/send", methods=["POST"])
@requires(PERMISSION)
@device_playback
def send():
    pid, err = _me()
    if err is not None:
        return err
    body, db = _body(), get_player_database()
    row = db.get_social_profile(pid)
    state = M.state(row, config_manager)
    if state not in ("on", "waits"):
        return _no(STATES[state], 409)
    peer = _peer(pid, body.get("handle"))
    if peer is None:
        return _no("that profile wasn't found", 404)
    if (first := rules_first(pid)) is not None:
        return first
    try:
        kept = M.write(db, config_manager, pid, peer, body.get("text"), body.get("id"))
    except M.Refused as e:
        return _no(str(e), 400)
    message_worker.seen(pid)
    if kept["state"] == "waiting":
        message_worker.soon(pid)
    return jsonify({"ok": True, "message": _message(kept)})


@bp.route("/api/social/messages/again", methods=["POST"])
@requires(PERMISSION)
@device_playback
def again():
    pid, err = _me()
    if err is not None:
        return err
    db, wanted = get_player_database(), str(_body().get("id") or "")
    store = Store(db)
    if not store.try_again(pid, wanted, time.time()):
        return _no("that message isn't waiting to be sent again", 404)
    MS.friends(db, config_manager, pid)     # it may have failed because of who they were then
    M.flush(db, config_manager, pid, wait=4.0)
    return jsonify({"ok": True, "message": _message(store.message(pid, wanted))})


@bp.route("/api/social/messages/read", methods=["POST"])
@requires(PERMISSION)
@device_playback
def read():
    pid, err = _me()
    if err is not None:
        return err
    body = _body()
    peer, upto = _peer(pid, body.get("handle"), ask=False), body.get("n")
    if peer is None or not isinstance(upto, int) or isinstance(upto, bool) or not 0 < upto < 1 << 62:
        return _no("that conversation wasn't found", 404)
    if Store(get_player_database()).mark_read(pid, peer["peer_id"], upto, time.time()):
        message_worker.soon(pid)
    return jsonify({"ok": True})


@bp.route("/api/social/messages/clear", methods=["POST"])
@requires(PERMISSION)
@device_playback
def clear():
    pid, err = _me()
    if err is not None:
        return err
    peer = _peer(pid, _body().get("handle"), ask=False)
    if peer is None:
        return _no("that conversation wasn't found", 404)
    return jsonify({"ok": True, "cleared": Store(get_player_database()).clear(pid, peer["peer_id"])})


@bp.route("/api/social/messages/report", methods=["POST"])
@requires(PERMISSION)
@device_playback
def report():
    pid, err = _me()
    if err is not None:
        return err
    body, db = _body(), get_player_database()
    peer = _peer(pid, body.get("handle"), ask=False)
    if peer is None:
        return _no("that profile wasn't found", 404)
    try:
        return _said(reports.messages(db, config_manager, pid, peer, body.get("ids"),
                                      body.get("reason"), body.get("note")))
    except reports.Bad as e:
        return _no(str(e), 400)


@bp.route("/api/social/messages/settings", methods=["POST"])
@requires(PERMISSION)
@device_playback
def settings():
    pid, err = _me()
    if err is not None:
        return err
    body, db = _body(), get_player_database()
    row = db.get_social_profile(pid)
    if not row or not row.get("enabled"):
        return _no(STATES["no_profile"], 409)
    for key in ("on", "read_receipts", "new_key"):
        if key in body and not isinstance(body[key], bool):
            return _no(f"{key} must be true or false", 400)
    said: Dict[str, Any] = {"ok": True}
    try:
        if "read_receipts" in body:
            row = M.set_receipts(db, row, body["read_receipts"])
        if "on" in body:
            row = M.turn(db, config_manager, row, body["on"])
        if body.get("new_key"):
            row = M.renew_key(db, config_manager, row)
    except M.Refused as e:
        return _no(str(e), 409)
    if "on" in body or body.get("new_key"):
        said = MS.sync_profile(db, get_database(), config_manager, pid)
        if said.get("ok") and row["messages_on"]:
            MS.friends(db, config_manager, pid)
        message_worker.on(pid)
        row = db.get_social_profile(pid)
    out = {"ok": True, **_standing(row)}
    if said.get("messages_wait"):
        out["words"] = M.why("no_social")
    elif said.get("ok") is False:
        out["words"] = f"{STATES['waits']} Reason: {re.sub(r'[.]$', '', str(said.get('error') or ''))}."
    return jsonify(out)


__all__ = ["bp", "configure", "create_blueprint", "start"]

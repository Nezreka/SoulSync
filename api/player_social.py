"""the social layer (/api/player/social/*): reactions while watching, the
heat on the seek bar, reactions and replies on comments, and "send to".

every route is the caller's own (@self_only): a profile reacts as itself,
sends as itself, reads what was sent to it. what a title is, and whether a
profile may see it, follows the same rules as watching it
(api/player.py _may_see_title for the caller, ``title_allowed_for`` for a
recipient). the guest takes no part. see core/player/social.py.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from flask import Blueprint, g, jsonify, request

from core.connect.device_access import device_playback
from core.permissions import self_only
from core.player import notes, social
from utils.logging_config import get_logger

logger = get_logger("player_social")

bp = Blueprint("player_social", __name__)


def create_blueprint():
    return bp


def _db():
    from api.player import player_db
    return player_db()


def _me() -> Optional[int]:
    from api.player import _profile
    return _profile()


def _guest(pid: Optional[int]) -> bool:
    if pid is None:
        return False
    try:
        from core.guest import is_guest
        return bool(is_guest(pid))
    except Exception:  # noqa: BLE001
        return False


def _capped() -> bool:
    """a profile with a rating cap (a kid's) sends no free text"""
    if getattr(g, "is_admin", False):
        return False
    try:
        from api.video.kids import video_cap
        cap = video_cap()
    except Exception:  # noqa: BLE001 - can't tell: capped
        return True
    return cap is not None and (getattr(cap, "movie", None) is not None
                                or getattr(cap, "show", None) is not None)


def _bad(e):
    return jsonify({"success": False, "error": "bad_request", "message": str(e)}), 400


def _gone():
    return jsonify({"success": False, "error": "not_found", "message": "Nothing here."}), 404


def _signed_out():
    return jsonify({"success": False, "error": "signed_out"}), 401


def _no_guest():
    return jsonify({"success": False, "error": "guest_plays_only",
                    "message": "Guests can watch and listen. Ask for your own profile to do more."}), 403


def _may_see(item_type: str, item_id: str) -> bool:
    from api.player import _may_see_title
    return _may_see_title(str(item_type), str(item_id))


def _people() -> Dict[int, Dict[str, Any]]:
    from api.player import _profiles_by_id
    return _profiles_by_id()


def _who(pid: Any) -> Dict[str, Any]:
    try:
        return _people().get(int(pid), {"name": "Someone"})
    except (TypeError, ValueError):
        return {"name": "Someone"}


def title_allowed_for(profile_id: int, item_type: str, item_id: str) -> bool:
    """may ``profile_id`` (not the caller) see this title: its media access,
    its rating cap and hidden libraries. fails closed"""
    from core.permission_store import context_for
    from core.permissions import can
    from core.player.presence import KIND_PERMISSIONS
    from database.music_database import get_database
    from api.player import NOTE_PERMISSIONS
    ctx = context_for(get_database(), profile_id)
    if ctx.get("is_admin"):
        return True
    if ctx.get("perms") is None:
        return False
    need = NOTE_PERMISSIONS.get(item_type) or KIND_PERMISSIONS.get(item_type, ())
    if not need or not any(can(ctx, p) for p in need):
        return False
    if item_type not in ("movie", "show", "episode", "season"):
        return True
    try:
        from api.video import get_video_db
        from api.video.kids import _with_hidden_libraries, cap_from_perms, library_title_allowed
        cap = _with_hidden_libraries(cap_from_perms(ctx.get("perms"), is_admin=False), ctx)
        if cap is None:
            return True
        db = get_video_db()
        if item_type in ("episode", "season"):
            table = "episodes" if item_type == "episode" else "seasons"
            with db._get_connection() as conn:
                row = conn.execute(f"SELECT show_id FROM {table} WHERE id = ?", (int(item_id),)).fetchone()  # noqa: S608
            return bool(row) and library_title_allowed(db, "show", int(row[0]), cap)
        return library_title_allowed(db, item_type, int(item_id), cap)
    except Exception:  # noqa: BLE001 - can't tell: no
        return False


def link_for(share: Dict[str, Any]) -> str:
    """where a notification about a share opens: the share itself, which
    the apps show as a card (the title, the note, play from the moment)"""
    return f"/player/shares/{int(share['id'])}"


def _notify(profile_id: int, kind: str, title: str, body: str = "", *, image=None, link=None,
            group_key=None, replace=False, data=None) -> None:
    try:
        from core.player import notifications
        notifications.deliver(_db(), profile_id, kind, title, body, image=image, link=link,
                              group_key=group_key, replace=replace, data=data)
    except Exception:  # noqa: BLE001 - the share stands without its notification
        logger.exception("social: couldn't notify profile %s (%s)", profile_id, kind)


# ── the catalogue and prefs ──────────────────────────────────────────────

@bp.route("/api/player/social", methods=["GET"])
@device_playback
@self_only
def social_home():
    """the reactions, this profile's choices, and what it may do"""
    pid = _me()
    if pid is None:
        return _signed_out()
    guest = _guest(pid)
    out = social.catalogue()
    out.update({"success": True, "enabled": not guest, "capped": (not guest) and _capped(),
                "prefs": social.get_prefs(_db(), pid) if not guest else {"see": "off", "tell_sender": False,
                                                                      "rate_prompt": False}})
    if not guest:
        try:
            out["unseen"] = sum(1 for s in social.inbox(_db(), pid) if not s["seen"])
        except Exception:  # noqa: BLE001
            out["unseen"] = 0
    return jsonify(out)


@bp.route("/api/player/social/prefs", methods=["PUT"])
@device_playback
@self_only
def social_prefs():
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    try:
        prefs = social.put_prefs(_db(), pid, request.get_json(silent=True))
    except social.SocialError as e:
        return _bad(e)
    return jsonify({"success": True, "prefs": prefs})


# ── moments: reactions while watching ────────────────────────────────────

@bp.route("/api/player/social/moments/<item_type>/<path:item_id>", methods=["GET"])
@device_playback
@self_only
def social_moments(item_type, item_id):
    """?duration=&buckets=: the reactions this viewer sees on a title, a
    heat line for the seek bar and the moments people reacted to most"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if not _may_see(item_type, item_id):
        return _gone()
    try:
        got = social.moments(_db(), pid, item_type, item_id, duration=request.args.get("duration"),
                             buckets=request.args.get("buckets"),
                             see="off" if _guest(pid) else None)
    except (social.SocialError, notes.NoteError) as e:
        return _bad(e)
    who = _people()
    for r in got["reactions"]:
        p = who.get(int(r["profile_id"]), {"name": "Someone"})
        r["name"], r["avatar_color"] = p.get("name"), p.get("avatar_color")
    got["line"] = social.activity_line(got["activity"])
    got["success"] = True
    return jsonify(got)


@bp.route("/api/player/social/react/<item_type>/<path:item_id>", methods=["POST"])
@device_playback
@self_only
def social_react(item_type, item_id):
    """{at, emoji}: a reaction at a moment"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    if not _may_see(item_type, item_id):
        return _gone()
    body = request.get_json(silent=True) or {}
    try:
        r = social.react_at(_db(), pid, item_type, item_id, body.get("at"), body.get("emoji"))
    except (social.SocialError, notes.NoteError) as e:
        return _bad(e)
    return jsonify({"success": True, "reaction": {"id": r["id"], "at": r["at"], "emoji": r["emoji"],
                                                  "mine": True, "merged": bool(r.get("merged"))}})


# ── reactions on comments ────────────────────────────────────────────────

@bp.route("/api/player/note/<int:note_id>/react", methods=["POST"])
@device_playback
@self_only
def social_react_note(note_id):
    """{emoji}: add or take back a reaction on a comment or a reply"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    db = _db()
    notes.ensure_schema(db)
    with db._get_connection() as conn:
        row = notes._get(conn, note_id)
    if not row or not _may_see(row[2], row[3]):
        return _gone()
    try:
        got = social.toggle_note_reaction(db, pid, note_id, (request.get_json(silent=True) or {}).get("emoji"))
    except social.SocialError as e:
        return _bad(e)
    if got is None:
        return _gone()
    author = got.pop("author")
    if got["added"] and author != pid and notes.review_flag_of(db, note_id) == notes.REVIEW_BODY:
        # the words of a review: the author hears it about their review
        from api.player_reviews import notify_review_reaction, review_by_note
        r = review_by_note(note_id)
        if r:
            notify_review_reaction(r, pid, got["emoji"])
    elif got["added"] and author != pid:
        me = _who(pid).get("name") or "Someone"
        char = dict((r[0], r[2]) for r in social.REACTIONS).get(got["emoji"], "")
        _notify(author, "comment_reply", f"{me} reacted {char} to your comment", _clip(row[5], 120),
                link=_title_link(row[2], row[3]), group_key=f"note-react:{note_id}:{pid}", replace=True)
    return jsonify({"success": True, "reactions": got["counts"], "my_reactions": got["mine"]})


def _clip(v: Any, n: int) -> str:
    s = " ".join(str(v or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _title_link(item_type: str, item_id: str) -> str:
    """the title page a comment is on, as the apps route it"""
    try:
        if item_type == "movie":
            return f"/player/movies/{int(item_id)}"
        if item_type == "show":
            return f"/player/tv/{int(item_id)}"
        if item_type == "episode":
            from api.video import get_video_db
            with get_video_db()._get_connection() as conn:
                row = conn.execute("SELECT show_id FROM episodes WHERE id = ?", (int(item_id),)).fetchone()
            if row:
                return f"/player/tv/{int(row[0])}/episode/{int(item_id)}"
        if item_type == "album":
            return f"/player/music/album/{int(item_id)}"
        if item_type == "youtube":
            # its channel, on that video. the youtube home was a dead end
            from api.video import get_video_db
            from core.player import youtube
            conn = get_video_db()._get_connection()
            try:
                channel = youtube.channel_ids(conn, [item_id]).get(str(item_id))
            finally:
                conn.close()
            href = youtube.video_href(str(item_id), channel)
            if href:
                return href
    except Exception as e:  # noqa: BLE001
        logger.debug("social: no title link for %s %s: %s", item_type, item_id, e)
    return "/player"


def notify_reply(parent_row, reply: Dict[str, Any], replier: int) -> None:
    """a reply tells the comment's author (not themselves)"""
    author = int(parent_row[1])
    if author == int(replier):
        return
    if notes.review_flag_of(_db(), parent_row[0]) == notes.REVIEW_BODY:
        # a reply on a review that came through the comments route
        from api.player_reviews import notify_review_reply, review_by_note
        r = review_by_note(parent_row[0])
        if r:
            notify_review_reply(r, reply, replier)
        return
    me = _who(replier).get("name") or "Someone"
    _notify(author, "comment_reply", f"{me} replied to your comment", _clip(reply.get("body"), 200),
            link=_title_link(parent_row[2], parent_row[3]), group_key=f"reply:{reply['id']}")


# ── send to ──────────────────────────────────────────────────────────────

@bp.route("/api/player/social/people", methods=["GET"])
@device_playback
@self_only
def social_people():
    """who this profile can send to: everyone else on the server, not the guest"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return jsonify({"success": True, "people": []})
    try:
        from core.guest import guest_ids
        guests = set(guest_ids())
    except Exception:  # noqa: BLE001
        guests = set()
    recent: Dict[int, float] = {}
    try:
        for s in social.sent(_db(), pid, limit=200):
            recent.setdefault(int(s["to_profile"]), s["created_at"])
    except Exception as e:  # noqa: BLE001 - the list still works unordered
        logger.debug("social: sent history unreadable: %s", e)
    people = [{"id": i, "name": p.get("name"), "avatar_color": p.get("avatar_color"),
               "avatar_url": p.get("avatar_url"), "last_sent": recent.get(i)}
              for i, p in _people().items() if i != pid and i not in guests]
    # the people you send to most recently first, then by name
    people.sort(key=lambda p: (-(p["last_sent"] or 0), (p["name"] or "").lower()))
    return jsonify({"success": True, "people": people})


@bp.route("/api/player/social/send", methods=["POST"])
@device_playback
@self_only
def social_send():
    """{to: [profile ids], item: {item_type, item_id, title, subtitle?,
    artwork?, parent_id?}, at?, message?, emoji?}"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    body = request.get_json(silent=True) or {}
    item = body.get("item") if isinstance(body.get("item"), dict) else {}
    itype, iid = str(item.get("item_type") or ""), str(item.get("item_id") or "")
    if not itype or not iid or not _may_see(itype, iid):
        return _gone()
    to = body.get("to") if isinstance(body.get("to"), list) else []
    try:
        from core.guest import guest_ids
        guests = set(guest_ids())
    except Exception:  # noqa: BLE001
        guests = set()
    known = _people()
    ok_to: List[int] = []
    skipped: List[str] = []
    for t in to:
        try:
            t = int(t)
        except (TypeError, ValueError):
            return _bad("recipients are profile ids")
        if t == pid or t in ok_to:
            continue
        if t not in known or t in guests:
            return _bad("that person isn't on this server")
        # someone who can't see it (a kid and an R film) is left out, by name
        if title_allowed_for(t, itype, iid):
            ok_to.append(t)
        else:
            skipped.append(known[t].get("name") or "Someone")
    if not ok_to:
        if skipped:
            return jsonify({"success": False, "error": "nobody_can_see",
                            "message": f"{', '.join(skipped)} can't watch this one.", "skipped": skipped}), 400
        return _bad("pick who to send it to")
    capped = _capped()
    try:
        rows = social.send(_db(), pid, ok_to, item, at=body.get("at"), message=body.get("message"),
                           emoji=body.get("emoji"), capped=capped)
    except (social.SocialError, notes.NoteError) as e:
        return _bad(e)
    me = _who(pid).get("name") or "Someone"
    for s in rows:
        moment = f" at {social.fmt_time(s['at'])}" if s["at"] is not None else ""
        what = f"a moment in {s['title']}{moment}" if s["at"] is not None else s["title"]
        char = dict((r[0], r[2]) for r in social.REACTIONS).get(s["emoji"] or "", "")
        title = f"{me} sent you {what}" + (f" {char}" if char else "")
        _notify(s["to_profile"], "share", title, s["message"] or (s.get("subtitle") or ""),
                image=s["artwork"], link=link_for(s), group_key=f"share:{s['id']}",
                data={"share_id": s["id"], "item_type": s["item_type"], "item_id": s["item_id"],
                      "at": s["at"]})
    return jsonify({"success": True, "sent": len(rows), "skipped": skipped,
                    "to": [known[t].get("name") for t in ok_to]})


def _dress(rows: List[Dict[str, Any]], *, filter_visible: bool) -> List[Dict[str, Any]]:
    out = []
    for s in rows:
        if filter_visible and not _may_see(s["item_type"], s["item_id"]):
            continue
        s["from"] = _who(s["from_profile"])
        s["to"] = _who(s["to_profile"])
        s["link"] = link_for(s)
        out.append(s)
    return out


@bp.route("/api/player/social/inbox", methods=["GET"])
@device_playback
@self_only
def social_inbox():
    """what people sent this profile and it hasn't watched yet, newest
    first (?all=1: watched ones too)"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return jsonify({"success": True, "shares": [], "unseen": 0})
    rows = _dress(social.inbox(_db(), pid, include_finished=request.args.get("all") == "1"),
                  filter_visible=True)
    return jsonify({"success": True, "shares": rows, "unseen": sum(1 for s in rows if not s["seen"])})


@bp.route("/api/player/social/sent", methods=["GET"])
@device_playback
@self_only
def social_sent():
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return jsonify({"success": True, "shares": []})
    return jsonify({"success": True, "shares": _dress(social.sent(_db(), pid), filter_visible=False)})


def _share_for_me(share_id) -> Optional[Dict[str, Any]]:
    pid = _me()
    s = social.get_share(_db(), share_id)
    if not s or pid is None or pid not in (int(s["to_profile"]), int(s["from_profile"])):
        return None
    if int(s["to_profile"]) == pid and not _may_see(s["item_type"], s["item_id"]):
        return None
    return s


@bp.route("/api/player/social/share/<int:share_id>", methods=["GET"])
@device_playback
@self_only
def social_share(share_id):
    """one share, sent to or by this profile. opening it marks it seen"""
    pid = _me()
    if pid is None:
        return _signed_out()
    s = _share_for_me(share_id)
    if s is None:
        return _gone()
    if int(s["to_profile"]) == pid and not s["seen"]:
        social.mark_seen(_db(), pid, [share_id])
        s["seen"] = True
    return jsonify({"success": True, "share": _dress([s], filter_visible=False)[0],
                    "mine": int(s["from_profile"]) == pid})


@bp.route("/api/player/social/seen", methods=["POST"])
@device_playback
@self_only
def social_seen():
    """{ids?}: mark shares seen (all of this profile's without ids)"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return jsonify({"success": True, "marked": 0})
    ids = (request.get_json(silent=True) or {}).get("ids")
    n = social.mark_seen(_db(), pid, ids if isinstance(ids, list) else None)
    return jsonify({"success": True, "marked": n})


@bp.route("/api/player/social/share/<int:share_id>/reply", methods=["POST"])
@device_playback
@self_only
def social_reply(share_id):
    """{emoji}: answer what was sent with a reaction; the sender hears it"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    if _share_for_me(share_id) is None:
        return _gone()
    try:
        s = social.reply(_db(), pid, share_id, (request.get_json(silent=True) or {}).get("emoji"))
    except social.SocialError as e:
        return _bad(e)
    if s is None:
        return _gone()
    if not s["cleared"]:
        me = _who(pid).get("name") or "Someone"
        char = dict((r[0], r[2]) for r in social.REACTIONS).get(s["reply_emoji"] or "", "")
        _notify(int(s["from_profile"]), "share_reply", f"{me} reacted {char} to {s['title']}",
                "What you sent them.", image=s["artwork"], link=link_for(s),
                group_key=f"share-reply:{s['id']}", replace=True)
    return jsonify({"success": True, "share": _dress([s], filter_visible=False)[0]})


@bp.route("/api/player/social/share/<int:share_id>", methods=["DELETE"])
@device_playback
@self_only
def social_hide(share_id):
    """take one off this profile's Sent to you"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    if not social.hide(_db(), pid, share_id):
        return _gone()
    return jsonify({"success": True})


# ── the progress hook ────────────────────────────────────────────────────

def after_progress(pid: Optional[int], item_type: Any, item_id: Any, finished: bool,
                   parent_id: Any = None) -> None:
    """called by the progress routes: what was sent for this title is
    opened, or finished, and a sender hears it (if the watcher allows)"""
    if pid is None or _guest(pid):
        return
    try:
        db = _db()
        done = social.on_progress(db, pid, item_type, item_id, bool(finished), parent_id=parent_id)
        if not done or not social.get_prefs(db, pid)["tell_sender"]:
            return
        me = _who(pid).get("name") or "Someone"
        verb = "listened to" if str(item_type) in ("track", "album", "audiobook", "podcast_episode") else "watched"
        for s in done:
            _notify(int(s["from_profile"]), "share_reply", f"{me} {verb} {s['title']}",
                    "You sent it to them.", image=s["artwork"], link=link_for(s),
                    group_key=f"share-done:{s['id']}")
    except Exception:  # noqa: BLE001 - progress is saved either way
        logger.exception("social: progress hook failed for profile %s", pid)

"""one-time links to a movie, show, season, episode, album or song.

someone with no account here opens the link, presses Play, and gets a page with
the player and nothing else. pressing Play uses the link up: that browser tab
gets a key of its own, and nobody opens the link again. 24 hours to open it, 24
hours to watch from then.

a visitor is a *virtual* profile, as a friend's server is (core/friends/
sharing.py): an id below zero that exists only on its own requests, in no table,
recorded nowhere. it sees through the eyes of whoever made the link, narrowed to
playing, and only the titles in the link. whatever that person loses (a library,
a rating, the right to share), the link loses with it.

three things open anything, each only its own:
* the visit key (a header, so it is in no address): the routes in VISIT_ROUTES
* the picture key (in a picture's address): the pictures of the link's titles
* a signed stream address (api/player_stream.py): the one title it was made for

only hashes of the link and the visit key are kept.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple

from core.player import share_items as I
from utils.logging_config import get_logger

logger = get_logger("player.share_links")

HEADER = "X-Share-Key"
PICTURE_ARG = "share_pic"
PERMISSION = "share.links"
OPEN_FOR = 24 * 3600
WATCH_FOR = 24 * 3600
KEPT_FOR = 7 * 24 * 3600        # an ended link stays in the list this long
MAX_WAITING = 100               # links one person can have open at once
CHECK_EVERY = 10.0              # a long download asks if its link still stands
_FIRST_ID = 1_000_000           # friends' servers have the ids above this

# what an opened link may ask for, and how each address names its title
VISIT_ROUTES: Dict[str, Any] = {
    "/api/shared/visit": None,
    "/api/player/speedtest": None,
    "/api/player/playable/<item_type>/<path:item_id>": lambda a: (a["item_type"], str(a["item_id"])),
    "/api/player/tracks/<item_type>/<path:item_id>": lambda a: (a["item_type"], str(a["item_id"])),
    "/api/player/subtitle/<item_type>/<path:item_id>": lambda a: (a["item_type"], str(a["item_id"])),
    "/api/player/lyrics/track/<int:track_id>": lambda a: ("track", str(a["track_id"])),
}
PICTURE_ROUTES: Dict[str, Any] = {
    "/api/video/poster/<kind>/<int:item_id>": lambda a: (a["kind"], int(a["item_id"])),
    "/api/video/backdrop/<kind>/<int:item_id>": lambda a: (a["kind"], int(a["item_id"])),
    "/api/library/v2/artwork/<kind>/<int:eid>": lambda a: (a["kind"], int(a["eid"])),
    "/api/player/chapter-thumb/<item_type>/<path:item_id>/<int:index>": lambda a: (a["item_type"], a["item_id"]),
}
# what a visitor takes from the person who made the link: playing, and their limits
_PLAYING = ("movies.access", "tv.access", "anime.access", "video.library", "music.access", "music.library",
            "music.hide_explicit", "movies.max_rating", "tv.max_rating", "anime.max_rating")


class Shut(Exception):
    """not theirs to have. the words are safe to show"""

    def __init__(self, status: int, code: str, words: str):
        super().__init__(code)
        self.status, self.code, self.words = status, code, words


def _gone(code: str = "gone") -> Shut:
    return Shut(404, code, "This link doesn't work. It may have ended, or it was never here.")


# ── the links ────────────────────────────────────────────────────────────

def ensure_tables(cursor) -> None:
    # AUTOINCREMENT: an old link's number is never given to a new one
    cursor.execute("CREATE TABLE IF NOT EXISTS share_links ("
                   "id INTEGER PRIMARY KEY AUTOINCREMENT, token_hash TEXT NOT NULL UNIQUE, profile_id INTEGER NOT NULL, "
                   "kind TEXT NOT NULL, ref_id INTEGER NOT NULL, season INTEGER, about_json TEXT NOT NULL, "
                   "created_at REAL NOT NULL, open_by REAL NOT NULL, opened_at REAL, visit_hash TEXT UNIQUE, "
                   "visit_until REAL, items_json TEXT, ended_at REAL)")


_COLUMNS = ("id", "token_hash", "profile_id", "kind", "ref_id", "season", "about_json", "created_at", "open_by",
            "opened_at", "visit_hash", "visit_until", "items_json", "ended_at")
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM share_links"  # noqa: S608 - literals


def _hash(key: Any) -> str:
    return hashlib.sha256(str(key or "").encode("utf-8", "replace")).hexdigest()


def _rows(db, tail: str, args: tuple = ()) -> List[Dict[str, Any]]:
    with db._get_connection() as conn:
        return [dict(zip(_COLUMNS, tuple(r), strict=True)) for r in conn.execute(f"{_SELECT} {tail}", args).fetchall()]


def _one(db, tail: str, args: tuple) -> Optional[Dict[str, Any]]:
    rows = _rows(db, tail, args)
    return rows[0] if rows else None


def by_id(db, link_id: Any) -> Optional[Dict[str, Any]]:
    return _one(db, "WHERE id = ?", (int(link_id),))


def by_token(db, token: Any) -> Optional[Dict[str, Any]]:
    return _one(db, "WHERE token_hash = ?", (_hash(token),)) if token else None


def by_visit(db, key: Any) -> Optional[Dict[str, Any]]:
    return _one(db, "WHERE visit_hash = ?", (_hash(key),)) if key else None


def state(row: Mapping[str, Any], now: Optional[float] = None) -> str:
    """waiting (not opened yet), open (someone has it), or ended"""
    now = time.time() if now is None else now
    if row["ended_at"] is not None:
        return "ended"
    if row["opened_at"] is not None:
        return "open" if now < row["visit_until"] else "ended"
    return "waiting" if now < row["open_by"] else "ended"


def create(db, profile_id: int, kind: str, ref_id: Any, season: Any = None, *,
           now: Optional[float] = None) -> Tuple[Dict[str, Any], str]:
    """(the link, its one-time token). runs as the person making it"""
    now = time.time() if now is None else now
    if kind not in I.KINDS:
        raise Shut(400, "bad_kind", "That can't be shared.")
    found = I.build(kind, ref_id, season)
    if found is None:
        raise Shut(404, "nothing_to_play", "There's nothing there to play yet, so there's nothing to share.")
    mine = [r for r in _rows(db, "WHERE profile_id = ? AND ended_at IS NULL", (int(profile_id),))
            if state(r, now) != "ended"]
    if len(mine) >= MAX_WAITING:
        raise Shut(429, "too_many", f"You have {MAX_WAITING} links going. End some first.")
    token = secrets.token_urlsafe(24)
    about = {k: found[k] for k in ("title", "subtitle", "overview", "art", "wide")}
    about["count"] = len(found["items"])
    with db._get_connection() as conn:
        conn.execute("DELETE FROM share_links WHERE COALESCE(ended_at, visit_until, open_by) < ?", (now - KEPT_FOR,))
        cur = conn.execute(
            "INSERT INTO share_links (token_hash, profile_id, kind, ref_id, season, about_json, created_at, open_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (_hash(token), int(profile_id), kind, int(ref_id), int(season) if kind == "season" else None,
             json.dumps(about), now, now + OPEN_FOR))
        conn.commit()
        link_id = cur.lastrowid
    return by_id(db, link_id), token


def listed(db, profile_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """newest first; everyone's for None"""
    if profile_id is None:
        return _rows(db, "ORDER BY id DESC")
    return _rows(db, "WHERE profile_id = ? ORDER BY id DESC", (int(profile_id),))


def end(db, link_id: int, *, now: Optional[float] = None) -> bool:
    with db._get_connection() as conn:
        done = conn.execute("UPDATE share_links SET ended_at = ? WHERE id = ? AND ended_at IS NULL",
                            (time.time() if now is None else now, int(link_id))).rowcount
        conn.commit()
    with _seen_lock:
        _seen.pop(int(link_id), None)
    return bool(done)


def about(row: Mapping[str, Any]) -> Dict[str, Any]:
    return json.loads(row["about_json"])


def items(row: Mapping[str, Any]) -> List[Dict[str, Any]]:
    return json.loads(row["items_json"]) if row["items_json"] else []


# ── who a visitor is ─────────────────────────────────────────────────────

def virtual_id(link_id: int) -> int:
    return -(_FIRST_ID + int(link_id))


def link_id_of(profile_id: Any) -> Optional[int]:
    """the link a virtual profile belongs to, None for anyone else"""
    pid = int(profile_id)
    return -pid - _FIRST_ID if pid < -_FIRST_ID else None


def current() -> Optional[Dict[str, Any]]:
    """the visit this request is for, or None"""
    try:
        from flask import g, has_request_context
        return g.get("share_visit") if has_request_context() else None
    except RuntimeError:
        return None


def _sharer(db, profile_id: int) -> Tuple[Dict[str, Any], bool]:
    """(the permissions, is an admin) of whoever made the link, now. raises
    Shut when they're gone, switched off or may not share any more"""
    from core import permission_store
    from core.permissions import can
    profile = db.get_profile(int(profile_id))
    if not profile or profile.get("disabled"):
        raise _gone()
    ctx = permission_store.context_for(db, int(profile_id))
    if not isinstance(ctx.get("perms"), dict) or not can(ctx, PERMISSION):
        raise _gone()
    return ctx["perms"], bool(ctx.get("is_admin"))


def become(g, db, row: Mapping[str, Any]) -> None:
    """this request is the link's visitor from here on: a paired player whose
    profile exists nowhere else, never an admin, whatever cookie came along"""
    from core.player.libraries import hidden_for
    from database.player_database import get_player_database
    full, admin = _sharer(db, row["profile_id"])
    hidden = frozenset() if admin else hidden_for(get_player_database(), int(row["profile_id"]))
    pid = virtual_id(row["id"])
    g.share_visit = {"id": int(row["id"]), "profile_id": int(row["profile_id"]), "hidden": hidden,
                     "items": {(i["type"], i["id"]): i for i in items(row)}}
    g.device_auth = True
    g.device = {"id": None, "name": "Shared link", "platform": "", "app": "Shared link", "kind": "player",
                "profile_id": pid, "scope": "playback"}
    g.profile_id = pid
    g.profile_name = "Shared link"
    g.is_admin = False
    g.can_download = False
    g.allowed_sides = "both"
    g.perms = {k: full.get(k, False) for k in _PLAYING}
    g.perms_source = "share"
    for made_before in ("_video_cap",):
        if hasattr(g, made_before):
            delattr(g, made_before)


def check_item(visit: Mapping[str, Any], item_type: Any, item_id: Any) -> Dict[str, Any]:
    """the title, when it's one of the link's and its sharer can still see it"""
    item = visit["items"].get((str(item_type), str(item_id)))
    if item is None or not I.still_sees(item):
        raise Shut(404, "not_in_link", "That isn't part of this link.")
    return item


def play_as(g, db, profile_id: int, item_type: str, item_id: str) -> bool:
    """a signed stream address made for a visitor: good while its link is open"""
    link_id = link_id_of(profile_id)
    row = by_id(db, link_id) if link_id is not None else None
    if row is None or state(row) != "open":
        return False
    try:
        become(g, db, row)
        check_item(g.share_visit, item_type, item_id)
    except Shut:
        return False
    note(link_id, item_type, item_id)
    return True


# ── opening it ───────────────────────────────────────────────────────────

def look(g, db, token: Any) -> Dict[str, Any]:
    """the link behind a token that can still be opened, as its visitor would
    see it. looking never uses it up (a chat app looks before a person does)"""
    row = by_token(db, token)
    if row is None or row["ended_at"] is not None:
        raise _gone()
    if row["opened_at"] is not None:
        raise Shut(410, "used", "This link has already been opened. Each one opens once: ask for a new one.")
    if state(row) != "waiting":
        raise Shut(410, "expired", "This link has run out. Ask for a new one.")
    become(g, db, row)
    return row


def open_link(g, db, token: Any, *, now: Optional[float] = None) -> Tuple[Dict[str, Any], str]:
    """(the link, the visit key), once. what it plays is settled here"""
    now = time.time() if now is None else now
    row = look(g, db, token)
    found = I.build(row["kind"], row["ref_id"], row["season"])
    if found is None:
        raise Shut(404, "nothing_to_play", "What was shared isn't here any more.")
    key = secrets.token_urlsafe(32)
    with db._get_connection() as conn:
        # two people pressing Play at once: one of them gets it
        won = conn.execute(
            "UPDATE share_links SET opened_at = ?, visit_until = ?, visit_hash = ?, items_json = ? "
            "WHERE id = ? AND opened_at IS NULL AND ended_at IS NULL AND open_by > ?",
            (now, now + WATCH_FOR, _hash(key), json.dumps(found["items"]), row["id"], now)).rowcount
        conn.commit()
    if not won:
        raise Shut(410, "used", "This link has already been opened. Each one opens once: ask for a new one.")
    return by_id(db, row["id"]), key


# ── pictures ─────────────────────────────────────────────────────────────

def picture_key(secret: bytes, link_id: int) -> str:
    """opens the pictures of this link's titles while the link lasts"""
    made = hmac.new(secret, f"share-pictures:{int(link_id)}".encode("ascii"), hashlib.sha256).hexdigest()[:32]
    return f"{int(link_id)}.{made}"


def _by_picture_key(db, secret: bytes, key: str) -> Optional[Dict[str, Any]]:
    number = key.partition(".")[0]
    if not (number.isascii() and number.isdigit() and len(number) < 16 and key.isascii()):
        return None
    if not hmac.compare_digest(picture_key(secret, int(number)), key):
        return None
    return by_id(db, int(number))


def _pictures(row: Mapping[str, Any]) -> set:
    """(kind, id) of every picture the link's pages show"""
    out = set()
    for thing in [about(row), *items(row)]:
        for art in (thing.get("art"), thing.get("wide")):
            if art:
                out.add((art[1], int(art[2])))
    return out


def plain_picture(art: Optional[List[Any]]) -> Optional[str]:
    """the same picture for someone signed in"""
    url = picture_url(art, "")
    return url.partition(f"&{PICTURE_ARG}=")[0] if url else None


def picture_url(art: Optional[List[Any]], key: str, *, wide: bool = False) -> Optional[str]:
    if not art:
        return None
    where, kind, ident = art
    if where == "album":
        return f"/api/library/v2/artwork/album/{ident}?size={'full' if wide else 'thumb'}&{PICTURE_ARG}={key}"
    width = 780 if where == "backdrop" else 500 if kind == "episode" else 342
    return f"/api/video/{where}/{kind}/{ident}?w={width}&{PICTURE_ARG}={key}"


# ── the gate ─────────────────────────────────────────────────────────────

def asks(request) -> bool:
    return request.headers.get(HEADER) is not None or PICTURE_ARG in request.args


def enter(g, request, db, secret: bytes) -> None:
    """a request carrying one of a link's keys: made its visitor's, or refused.
    raises Shut for every route and every title that isn't the link's"""
    rule = request.url_rule.rule if request.url_rule else None
    args = request.view_args or {}
    if request.method not in ("GET", "HEAD"):
        raise _gone("not_shared")
    key = request.headers.get(HEADER)
    if key is not None:
        if rule not in VISIT_ROUTES:
            raise _gone("not_shared")
        row = by_visit(db, key)
        if row is None or state(row) != "open":
            raise Shut(410, "over", "This link has ended.")
        become(g, db, row)
        names = VISIT_ROUTES[rule]
        if names is not None:
            item = check_item(g.share_visit, *names(args))
            note(row["id"], item["type"], item["id"])
        return
    if rule not in PICTURE_ROUTES:
        raise _gone("not_shared")
    row = _by_picture_key(db, secret, str(request.args.get(PICTURE_ARG) or ""))
    if row is None or state(row) == "ended":
        raise _gone("not_shared")
    become(g, db, row)
    kind, ident = PICTURE_ROUTES[rule](args)
    if "index" in args:                        # a frame of the title itself
        check_item(g.share_visit, kind, ident)
    elif (kind, ident) not in _pictures(row):
        raise _gone("not_shared")


# ── what leaves ──────────────────────────────────────────────────────────

_UNSIGNED = ("url", "fallback_url", "transcode_url", "stream_url", "stream_fallback_url", "stream_transcode_url")


def tidy(rule: str, data: Any) -> Any:
    """an answer as a visitor gets it: no folders or people, and only
    addresses signed for this link"""
    from core.friends.sharing import scrub
    if rule == "/api/player/playable/<item_type>/<path:item_id>" and isinstance(data, dict) and "mode" in data:
        out = {k: v for k, v in data.items() if k not in _UNSIGNED}
        if not data.get("stream_url"):
            return {"success": False, "error": "not_shared", "message": "That can't be played from a link."}
        out["url"] = data["stream_url"]
        for plain, signed in (("fallback_url", "stream_fallback_url"), ("transcode_url", "stream_transcode_url")):
            if data.get(signed):
                out[plain] = data[signed]
        data = out
    if rule == "/api/player/tracks/<item_type>/<path:item_id>" and isinstance(data, dict):
        data = {k: data[k] for k in ("success", "audio", "subtitles", "chapters", "markers", "error", "message")
                if k in data}
    return scrub(data)


def while_open(chunks: Iterable[bytes], db, link_id: int, *, every: float = CHECK_EVERY,
               clock=time.monotonic) -> Iterator[bytes]:
    """a long download stops soon after its link ends: a whole film can come
    down one connection, which nothing else would ask again"""
    asked = clock()
    try:
        for chunk in chunks:
            if clock() - asked >= every:
                asked = clock()
                row = by_id(db, link_id)
                if row is None or state(row) != "open":
                    return
            yield chunk
    finally:
        close = getattr(chunks, "close", None)
        if close:
            close()


# ── being watched now (memory only) ──────────────────────────────────────

_seen: Dict[int, Tuple[float, str, str]] = {}
_seen_lock = threading.Lock()
SEEN_FOR = 90.0


def note(link_id: int, item_type: str, item_id: str) -> None:
    with _seen_lock:
        _seen[int(link_id)] = (time.monotonic(), str(item_type), str(item_id))


def playing(link_id: int) -> Optional[Tuple[str, str]]:
    with _seen_lock:
        at = _seen.get(int(link_id))
    return (at[1], at[2]) if at and time.monotonic() - at[0] < SEEN_FOR else None


__all__ = ["HEADER", "PICTURE_ARG", "PERMISSION", "VISIT_ROUTES", "PICTURE_ROUTES", "Shut", "ensure_tables", "by_id",
           "by_token", "by_visit", "state", "create", "listed", "end", "about", "items", "virtual_id", "link_id_of",
           "current", "become", "check_item", "play_as", "look", "open_link", "picture_key", "picture_url",
           "plain_picture", "asks", "enter", "tidy", "while_open", "note", "playing"]

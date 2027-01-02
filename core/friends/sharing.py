"""what a linked friend's server may see and play here, and the gate its
requests come through.

a friend's request to an ordinary player route runs as a *virtual* profile:
an id below zero that exists only on that request. it is in no table, so it
is in no picker, no list of people and no statistics, and the id reads as a
guest (core/guest.py), so nothing it does is recorded. everything that limits
a person limits it the same way: which kinds, the age limit (api/video/kids),
the libraries (core/player/libraries.hidden_for), the bitrate cap
(api/player_stream._remote_cap_kbps).

nothing is shared until the admin says so, and a library made later isn't
either: the share names what is in, not what is out.

a friend reads and plays. the routes are the ones named in ROUTES, GET only.
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import quote, unquote

from core.devices_i18n import _t
from core.friends import copies_out as C
from core.friends import music as M
from core.friends import store as S
from core.friends import wire as W

VIEWER_HEADER = "X-Friend-Viewer"
_ENCODED = "UTF-8''"
AGES = ("G", "PG", "PG-13", "R", "any")
DEFAULT_KBPS = 8000
MAX_KBPS = 200_000
MAX_STREAMS = 20
# a play that asked for nothing in this long is over
STREAM_QUIET = 60.0

NOTHING: Dict[str, Any] = {"libraries": [], "music": False, "max_rating": "any", "max_kbps": DEFAULT_KBPS, "streams": 2,
                           **C.clean({})}

# every rule a friend's server may ask for. tests/test_friend_sharing.py holds
# this to routes that exist, read only
ROUTES = frozenset({
    "/api/player/video-catalog",
    "/api/player/libraries",
    "/api/player/collections",
    "/api/player/collections/<int:collection_id>/poster",
    "/api/player/playable/<item_type>/<path:item_id>",
    "/api/player/stream/<item_type>/<path:item_id>",
    "/api/player/transcode/<item_type>/<path:item_id>",
    "/api/player/transcode/<item_type>/<path:item_id>/start",
    "/api/player/token-transcode/<item_type>/<path:item_id>/index.m3u8",
    "/api/player/token-transcode/<item_type>/<path:item_id>/master.m3u8",
    "/api/player/token-transcode/<item_type>/<path:item_id>/media.m3u8",
    "/api/player/token-transcode/<item_type>/<path:item_id>/sub/<sub_id>/index.m3u8",
    "/api/player/token-transcode/<item_type>/<path:item_id>/sub/<sub_id>/seg/<int:seg_idx>.vtt",
    "/api/player/token-transcode/<item_type>/<path:item_id>/seg/<int:seg_idx>.ts",
    "/api/player/token-transcode/<item_type>/<path:item_id>",
    "/api/player/token-transcode/<item_type>/<path:item_id>/start",
    "/api/player/token-stream/<item_type>/<path:item_id>",
    "/api/player/tracks/<item_type>/<path:item_id>",
    "/api/player/markers/<item_type>/<path:item_id>",
    "/api/player/chapters/<item_type>/<path:item_id>",
    "/api/player/chapter-thumb/<item_type>/<path:item_id>/<int:index>",
    "/api/player/subtitle/<item_type>/<path:item_id>",
    "/api/player/versions/<kind>/<int:item_id>",
    "/api/player/up-next/<item_type>/<int:item_id>",
    "/api/player/episode/<int:episode_id>/context",
    "/api/player/logos",
    "/api/player/speedtest",
    "/api/video/detail/show/<int:show_id>",
    "/api/video/detail/movie/<int:movie_id>",
    "/api/video/poster/<kind>/<int:item_id>",
    "/api/video/backdrop/<kind>/<int:item_id>",
    "/api/video/banner/show/<int:show_id>",
    "/api/video/img",
    "/api/player/shared",
    "/api/player/shared/songs",
    "/api/player/copy/shelf/<kind>",
    "/api/player/copy/file/<copy_id>",
}) | M.ROUTES
KINDS = ("movie", "episode", "track")
PLAY_PREFIXES = ("/api/player/stream/", "/api/player/transcode/", "/api/player/token-")


# ── the share ────────────────────────────────────────────────────────────

def ensure_tables(cursor) -> None:
    cursor.execute("CREATE TABLE IF NOT EXISTS friend_shares ("
                   "lookup_id TEXT PRIMARY KEY, share_json TEXT NOT NULL)")


class ShareError(ValueError):
    """the message is safe to show"""


def clean(raw: Any, libraries: List[Mapping[str, Any]]) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ShareError(_t("friends.share.notObject", "Send what to share."))
    known = {int(lib["id"]) for lib in libraries if lib.get("kind") in ("movie", "show")}
    try:
        ids = sorted({int(i) for i in raw.get("libraries") or []})
        kbps, streams = int(raw.get("max_kbps") or 0), int(raw.get("streams") or 0)
    except (TypeError, ValueError):
        raise ShareError(_t("friends.share.notNumber",
                            "That share has something that isn't a number.")) from None
    if not set(ids) <= known:
        raise ShareError(_t("friends.share.libraryGone", "One of those libraries isn't here any more."))
    if raw.get("max_rating", "any") not in AGES:
        raise ShareError(_t("friends.share.ageLimit", "Pick an age limit from the list."))
    if not 0 <= kbps <= MAX_KBPS or (0 < kbps < 500):
        raise ShareError(_t("friends.share.speedLimit",
                            "The speed limit is 0.5 to 200 Mbps, or none."))
    if not 1 <= streams <= MAX_STREAMS:
        raise ShareError(_t("friends.share.streamsRange",
                            f"1 to {MAX_STREAMS} streams at once.", max=MAX_STREAMS))
    try:
        copies = C.clean(raw)
    except ValueError as exc:
        raise ShareError(str(exc)) from None
    return {"libraries": ids, "music": raw.get("music") is True, "max_rating": raw.get("max_rating", "any"),
            "max_kbps": kbps, "streams": streams, **copies}


def share_of(db, lookup_id: str) -> Dict[str, Any]:
    with db._get_connection() as conn:
        row = conn.execute("SELECT share_json FROM friend_shares WHERE lookup_id = ?", (lookup_id,)).fetchone()
    try:
        saved = json.loads(row[0]) if row else {}
    except (TypeError, ValueError):
        saved = {}
    return {**NOTHING, **(saved if isinstance(saved, dict) else {})}


def save_share(db, lookup_id: str, share: Mapping[str, Any]) -> None:
    with db._get_connection() as conn:
        conn.execute("INSERT OR REPLACE INTO friend_shares (lookup_id, share_json) VALUES (?, ?)",
                     (lookup_id, json.dumps(dict(share), sort_keys=True)))
        conn.commit()


def forget(db, lookup_id: str) -> None:
    """unlinked: linking again starts from nothing shared."""
    with db._get_connection() as conn:
        conn.execute("DELETE FROM friend_shares WHERE lookup_id = ?", (lookup_id,))
        conn.commit()
    C.forget(db, lookup_id)


def perms(share: Mapping[str, Any], libraries: List[Mapping[str, Any]]) -> Dict[str, Any]:
    """the virtual profile's permissions. can() refuses whatever isn't here."""
    picked = set(share["libraries"])
    kinds = {lib["kind"] for lib in libraries if lib["id"] in picked}
    music = share.get("music") is True
    return {"movies.access": "movie" in kinds, "tv.access": "show" in kinds, "video.library": bool(kinds),
            "music.access": music, "music.library": music,
            # an age limit is about explicit songs too
            "music.hide_explicit": share["max_rating"] not in ("R", "any"),
            "movies.max_rating": share["max_rating"], "tv.max_rating": "follow"}


# ── the request ──────────────────────────────────────────────────────────

class Turned(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


def asks(headers: Mapping[str, str], path: str) -> bool:
    """is this a friend's server asking for a player route (its links and
    hellos go to their own routes, core/friends/links.py). a server following
    a share link signs the same way and is nobody's friend: its routes
    (core/player/share_links.py) check it themselves"""
    return bool(headers.get("X-Server-Signature")) and not path.startswith(W.PEER) \
        and not path.startswith("/api/shared/")


def signed_path(request) -> str:
    """the path and query exactly as sent: what the friend signed"""
    query = request.query_string.decode("latin-1")
    return request.path + (f"?{query}" if query else "")


def enter(request, *, is_connect: bool, rule: Optional[str], player_db, db, identity):
    """who is asking and as what. (friend row, share, hidden libraries, perms).
    raises Turned; a stranger, an ended link and a route that isn't shared
    learn nothing from the difference."""
    if not is_connect or request.method not in ("GET", "HEAD") or rule not in ROUTES:
        raise Turned(404, "not_found")
    row = S.by_lookup_id(db, str(request.headers.get("X-Server-Id") or ""))
    if row is None or row["state"] != S.LINKED:
        raise Turned(403, "not_linked")
    if not W.signed_by(request.headers, row["public_key"], identity.lookup_id, signed_path(request), b"",
                       method="GET"):
        raise Turned(403, "not_linked")
    kind = (request.view_args or {}).get("item_type")
    if kind is not None and kind not in KINDS:
        raise Turned(404, "not_found")
    return rights(row, player_db=player_db, db=db)


def write_viewer(name: str) -> str:
    """a name for VIEWER_HEADER. a header can only hold latin-1 and the request
    never leaves with anything else in it, so other names go percent-encoded,
    marked the way filename* is"""
    try:
        name.encode("latin-1")
        plain = name.isprintable() and not name.startswith(_ENCODED)
    except UnicodeEncodeError:
        plain = False
    return name if plain else _ENCODED + quote(name, errors="replace")


def read_viewer(header: str) -> str:
    """the name write_viewer was given. an older server sends it as it is"""
    if not header.startswith(_ENCODED):
        return header
    return "".join(c for c in unquote(header[len(_ENCODED):]) if c >= " " and c != "\x7f")


def rights(row: Mapping[str, Any], *, player_db, db):
    """(friend row, share, hidden libraries, perms) of a friend who has shown
    who it is. raises Turned when nothing is shared with it"""
    from core.player import libraries as libs
    share = share_of(db, row["lookup_id"])
    every = libs.libraries(player_db)
    picked = set(share["libraries"])
    if not picked and share.get("music") is not True:
        raise Turned(403, "nothing_shared")
    hidden = frozenset(int(lib["id"]) for lib in every if lib["id"] not in picked)
    return row, share, hidden, perms(share, every)


def become(g, row: Mapping[str, Any], share: Mapping[str, Any], hidden: frozenset, perms: Mapping[str, Any], *,
           viewer: str = "", limited: bool = False) -> None:
    """this request is the friend's from here on: a paired device with a
    profile that exists nowhere else, never an admin"""
    g.friend_server = {"id": row["id"], "name": row["name"], "lookup_id": row["lookup_id"], "share": share,
                       "hidden": hidden, "limited": limited, "viewer": viewer[:80]}
    g.device_auth = True
    g.device = {"id": None, "name": row["name"], "platform": "", "app": "Friend server", "kind": "player",
                "profile_id": virtual_id(row["id"]), "scope": "playback"}
    g.profile_id = virtual_id(row["id"])
    g.profile_name = row["name"]
    g.is_admin = False
    g.can_download = False
    g.allowed_sides = "both" if perms["music.access"] and perms["video.library"] else (
        "music" if perms["music.access"] else "video")
    g.perms, g.perms_source = perms, "friend"


def virtual_id(friend_id: int) -> int:
    return -(1000 + int(friend_id))


def current() -> Optional[Dict[str, Any]]:
    """the friend this request is for: {id, name, viewer, share, hidden}, or None"""
    try:
        from flask import g, has_request_context
        return g.get("friend_server") if has_request_context() else None
    except RuntimeError:
        return None


def cap_kbps() -> Optional[int]:
    friend = current()
    return (friend["share"]["max_kbps"] or None) if friend else None


# ── streams at once ──────────────────────────────────────────────────────

_plays: Dict[int, Dict[tuple, float]] = {}
_plays_lock = threading.Lock()


def admit_play(friend: Mapping[str, Any], item_type: Any, item_id: Any, *, now: Optional[float] = None) -> bool:
    """count this play among the friend's; False when they are all taken. one
    play is one viewer on one title: every range and segment of it is the
    same one."""
    now = time.monotonic() if now is None else now
    key = (str(friend.get("viewer") or ""), str(item_type), str(item_id))
    with _plays_lock:
        mine = _plays.setdefault(int(friend["id"]), {})
        for k in [k for k, at in mine.items() if now - at > STREAM_QUIET]:
            del mine[k]
        if key not in mine:
            # the same viewer moving on to another title gives up the last one
            for k in [k for k in mine if key[0] and k[0] == key[0]]:
                del mine[k]
            if len(mine) >= int(friend["share"]["streams"]):
                return False
        mine[key] = now
    return True


def _reset_for_tests() -> None:
    with _plays_lock:
        _plays.clear()


# ── what leaves ──────────────────────────────────────────────────────────

_PRIVATE_KEY = re.compile(r"(^|_)(path|paths|folder|folders|root|roots|dir|directory|file_?name|filename|"
                          r"rating_key|server_id|server_url|token|requested_by|watched_by|profile_id)$", re.I)
_LOOKS_LIKE_A_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|/(?!api/|static/|/))")


def scrub(value: Any) -> Any:
    """a payload without where the files are or who lives here. these answers
    were written for the household; a friend's server has no use for either."""
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items() if not _PRIVATE_KEY.search(str(k))}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, str) and _LOOKS_LIKE_A_PATH.match(value):
        return None
    return value


TITLES = frozenset({"/api/video/detail/show/<int:show_id>", "/api/video/detail/movie/<int:movie_id>"})
# how this household keeps a title, not what the title is
_HOUSEKEEPING = frozenset({"monitored", "episode_monitored", "wanted", "hands_off", "locked_fields", "manual_aliases",
                           "pack_preference", "preferred_sources", "release_group_allow", "release_group_block"})


def title_page(data: Any) -> Any:
    """a movie's or show's page as a friend sees it: what can be played here.
    the episodes and seasons that are missing go, with the wishlist and the
    download rules, which are the household's own"""
    if not isinstance(data, dict):
        return data

    def plain(row):
        return {k: v for k, v in row.items() if k not in _HOUSEKEEPING}
    out = plain(data)
    if isinstance(out.get("seasons"), list):
        seasons = []
        for season in out["seasons"]:
            owned = [plain(e) for e in season.get("episodes") or [] if e.get("owned")]
            if owned:
                seasons.append({**plain(season), "episodes": owned,
                                "episode_total": len(owned), "episode_owned": len(owned)})
        # specials apart, as on the household's own page (#3031)
        special = sum(len(s["episodes"]) for s in seasons if s.get("season_number") == 0)
        have = sum(len(s["episodes"]) for s in seasons) - special
        if not have:
            have, special = special, 0
        out.update(seasons=seasons, season_count=len(seasons), episode_total=have, episode_owned=have,
                   special_total=special, special_owned=special)
    return out


__all__ = ["TITLES", "title_page", "VIEWER_HEADER", "AGES", "NOTHING", "ROUTES", "KINDS", "PLAY_PREFIXES", "ensure_tables", "ShareError",
           "clean", "share_of", "save_share", "forget", "perms", "rights", "become", "Turned", "asks", "signed_path", "enter",
           "write_viewer", "read_viewer",
           "virtual_id", "current", "cap_kbps", "admit_play", "scrub"]

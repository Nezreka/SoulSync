"""one-time links to a movie, show, season, episode, album or song.

someone with no account here opens the link, presses Play, and gets a page with
the player and nothing else. pressing Play uses the link up: that browser tab
gets a key of its own, and nobody opens the link again. 24 hours to open it, 24
hours to watch from then.

a playlist link stands instead of opening once: it doesn't run out and
opening it uses nothing up. it stands until its maker ends it (or replaces
it, or turns it for a new address), and each opening is a visit of its own
with the same 24 hours to watch. a playlist link is one of two kinds:
``mirror`` shares the list of songs and nothing that plays, so another
server can build its own copy; ``stream`` plays the playlist's songs from
here, through the same visitor gate as any other link. a playlist link's
songs are settled fresh on every visit, never frozen at its making.

a visitor is a *virtual* profile, as a friend's server is (core/friends/
sharing.py): an id below zero that exists only on its own requests, in no table,
recorded nowhere. it sees through the eyes of whoever made the link, narrowed to
playing, and only the titles in the link. whatever that person loses (a library,
a rating, the right to share), the link loses with it.

a listening party's link stands too, for as long as the party does: whoever
opens it is a guest in the room (core/player/party_links.py). it plays the
songs in the room's queue.

another server can *claim* a playlist link: the first one to sign a claim with
its connect identity (core/connect/identity.py) is the only one that may follow
it. every other server that asks for the list is told so. it's about following
only: the page a person opens works the same, and so does playing from it, so a
link that got out is ended or turned, not claimed. the maker can clear a claim,
and ending or turning the link clears it too.

three things open anything, each only its own:
* the visit key (a header, so it is in no address): the routes in VISIT_ROUTES
* the picture key (in a picture's address): the pictures of the link's titles
* a signed stream address (api/player_stream.py): the one title it was made
  for, and no longer than the visit it was made under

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
PLAYLIST_KIND = "playlist"
PARTY_KIND = "party"            # its mode too
# a playlist link's two kinds: the list of songs only, or playing from here.
# a row with no mode is a one-time link
MODES = ("mirror", "stream")
OPEN_FOR = 24 * 3600
WATCH_FOR = 24 * 3600
KEPT_FOR = 7 * 24 * 3600        # an ended link stays in the list this long
SAID_LONG = 4096                # what a party's guest may send at once
MAX_WAITING = 100               # links one person can have open at once
CHECK_EVERY = 10.0              # a long download asks if its link still stands
_FIRST_ID = 1_000_000           # friends' servers have the ids above this

# what an opened link may ask for, and how each address names its title
VISIT_ROUTES: Dict[str, Any] = {
    "/api/shared/visit": None,
    "/api/shared/files": None,
    "/api/player/speedtest": None,
    "/api/player/playable/<item_type>/<path:item_id>": lambda a: (a["item_type"], str(a["item_id"])),
    "/api/player/tracks/<item_type>/<path:item_id>": lambda a: (a["item_type"], str(a["item_id"])),
    "/api/player/subtitle/<item_type>/<path:item_id>": lambda a: (a["item_type"], str(a["item_id"])),
    "/api/player/lyrics/track/<int:track_id>": lambda a: ("track", str(a["track_id"])),
    "/api/player/beatmap/track/<int:track_id>": lambda a: ("track", str(a["track_id"])),
}
# and what a party link's visitor may ask of the room they're in
PARTY_ROUTES: Dict[str, Tuple[str, ...]] = {
    "/api/shared/party": ("GET", "HEAD"),
    "/api/shared/party/events": ("GET", "HEAD"),
    "/api/shared/party/find": ("GET", "HEAD"),
    "/api/shared/party/browse": ("GET", "HEAD"),
    "/api/shared/party/chat": ("POST",),
    "/api/shared/party/songs": ("POST",),
    "/api/shared/party/songs/<int:song_id>": ("POST",),
    "/api/shared/party/leave": ("POST",),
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
                   "visit_until REAL, items_json TEXT, ended_at REAL, mode TEXT, "
                   "claimed_by TEXT, claimed_key TEXT, claimed_at REAL, claim_cleared_at REAL, token_sealed TEXT, "
                   "pin INTEGER, files INTEGER)")
    kept = {r[1] for r in cursor.execute("PRAGMA table_info(share_links)").fetchall()}
    if "mode" not in kept:
        cursor.execute("ALTER TABLE share_links ADD COLUMN mode TEXT")
    if "pin" not in kept:           # a party link's: which of its pins is on (party_links.pin_of)
        cursor.execute("ALTER TABLE share_links ADD COLUMN pin INTEGER")
    if "files" not in kept:         # a music link's: 1 when its files may be downloaded (share_files.py)
        cursor.execute("ALTER TABLE share_links ADD COLUMN files INTEGER")
    if "token_sealed" not in kept:
        cursor.execute("ALTER TABLE share_links ADD COLUMN token_sealed TEXT")
    # the server a playlist link is claimed by, and the key it signs with
    for column in ("claimed_by", "claimed_key", "claimed_at", "claim_cleared_at"):
        if column not in kept:
            cursor.execute(f"ALTER TABLE share_links ADD COLUMN {column} "
                           + ("REAL" if column.endswith("_at") else "TEXT"))
    # a standing link's visits: each opening is one, with its own day
    cursor.execute("CREATE TABLE IF NOT EXISTS share_link_visits ("
                   "id INTEGER PRIMARY KEY AUTOINCREMENT, link_id INTEGER NOT NULL, "
                   "visit_hash TEXT NOT NULL UNIQUE, created_at REAL NOT NULL, visit_until REAL NOT NULL, name TEXT)")
    if "name" not in {r[1] for r in cursor.execute("PRAGMA table_info(share_link_visits)").fetchall()}:
        cursor.execute("ALTER TABLE share_link_visits ADD COLUMN name TEXT")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_share_link_visits_link ON share_link_visits (link_id)")


_COLUMNS = ("id", "token_hash", "profile_id", "kind", "ref_id", "season", "about_json", "created_at", "open_by",
            "opened_at", "visit_hash", "visit_until", "items_json", "ended_at", "mode",
            "claimed_by", "claimed_key", "claimed_at", "claim_cleared_at", "token_sealed", "pin", "files")
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM share_links"  # noqa: S608 - literals


def _hash(key: Any) -> str:
    return hashlib.sha256(str(key or "").encode("utf-8", "replace")).hexdigest()


def _seal(token: str) -> Optional[str]:
    """the token sealed for later rebuilding of its address (the catalog
    needs the address after making day), or None when it can't be sealed:
    the link itself still stands, it just can't be published until it's
    turned for a fresh one"""
    try:
        from core.settings import config_manager
        sealed = config_manager._encrypt_value(token)
    except Exception:  # noqa: BLE001 - unsealable is a state, not a failure
        return None
    return str(sealed) if sealed and str(sealed).startswith("gAAAAA") else None


def token_of(db, row: Mapping[str, Any]) -> Optional[str]:
    """a standing link's token in the clear, None for a link made before
    tokens were sealed (turn it once and the new one seals)"""
    raw = (row or {}).get("token_sealed")
    if not raw:
        return None
    try:
        from core.settings import config_manager
        value = config_manager._decrypt_value(raw)
    except Exception:  # noqa: BLE001
        return None
    return value if isinstance(value, str) and value and value != raw else None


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
    if not key:
        return None
    row = _one(db, "WHERE visit_hash = ?", (_hash(key),))
    if row is not None:
        return row
    # a standing link's visits live in their own table, one per opening; the
    # link wears this visit's hours, so state() judges the visit, not the link
    with db._get_connection() as conn:
        hit = conn.execute("SELECT link_id, created_at, visit_until, id FROM share_link_visits WHERE visit_hash = ?",
                           (_hash(key),)).fetchone()
    if hit is None:
        return None
    row = by_id(db, hit[0])
    return {**row, "opened_at": hit[1], "visit_until": hit[2], "visit_id": hit[3]} if row is not None else None


def is_standing(row: Mapping[str, Any]) -> bool:
    """a link that opens as often as it's asked: a playlist's or a party's"""
    return row.get("mode") is not None


def is_playlist(row: Mapping[str, Any]) -> bool:
    return row.get("mode") in MODES


def is_party(row: Mapping[str, Any]) -> bool:
    return row.get("mode") == PARTY_KIND


def state(row: Mapping[str, Any], now: Optional[float] = None) -> str:
    """waiting (not opened yet), open (someone has it), live (a standing
    playlist link nobody has open right now), or ended"""
    now = time.time() if now is None else now
    if row["ended_at"] is not None:
        return "ended"
    if is_standing(row):
        if row["opened_at"] is not None and row["visit_until"] is not None and now < row["visit_until"]:
            return "open"
        return "live"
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
            if not is_standing(r) and state(r, now) != "ended"]
    if len(mine) >= MAX_WAITING:
        raise Shut(429, "too_many", f"You have {MAX_WAITING} links going. End some first.")
    token = secrets.token_urlsafe(24)
    about = {k: found[k] for k in ("title", "subtitle", "overview", "art", "wide")}
    about["count"] = len(found["items"])
    with db._get_connection() as conn:
        # standing links are swept by their own ending, never by this clock:
        # an unopened one has nothing in the columns this reads
        conn.execute("DELETE FROM share_links WHERE mode IS NULL AND "
                     "COALESCE(ended_at, visit_until, open_by) < ?", (now - KEPT_FOR,))
        conn.execute("DELETE FROM share_links WHERE mode IS NOT NULL AND ended_at IS NOT NULL AND ended_at < ?",
                     (now - KEPT_FOR,))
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
    """ending a link ends it everywhere at once: its visits die with it,
    and so does any server's claim on it"""
    at = time.time() if now is None else now
    row = by_id(db, link_id)
    with db._get_connection() as conn:
        done = conn.execute("UPDATE share_links SET ended_at = ?, claimed_by = NULL, claimed_key = NULL, "
                            "claimed_at = NULL, claim_cleared_at = ? WHERE id = ? AND ended_at IS NULL",
                            (at, float(int(at)), int(link_id))).rowcount
        conn.execute("DELETE FROM share_link_visits WHERE link_id = ?", (int(link_id),))
        conn.commit()
    with _seen_lock:
        _seen.pop(int(link_id), None)
    if done and row is not None and is_party(row):
        from core.player import party_links
        party_links.everyone_out(row)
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
    # visit_until is the end of the visit this request rides on: the row the
    # gate settled (by_visit) wears that visit's own hours, so anything
    # minted under it can be held to that visit's day, not the link's last
    g.share_visit = {"id": int(row["id"]), "profile_id": int(row["profile_id"]), "hidden": hidden,
                     "kind": row["kind"], "mode": row.get("mode"), "visit_until": row.get("visit_until"),
                     "visit_id": row.get("visit_id"),
                     "items": {(i["type"], i["id"]): i for i in live_items(db, row)}}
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
    """a signed stream address made for a visitor: good while its link is
    open. the address itself carries the end of the visit it was minted
    under (api/player_stream.py caps the token there), so this is the
    backstop: the link standing, with a visit of its own still in its day"""
    link_id = link_id_of(profile_id)
    row = by_id(db, link_id) if link_id is not None else None
    if row is None:
        return False
    if is_standing(row):
        # a standing link has no single visit to be open: the address is good
        # while the link stands and some visit it made is still in its day
        if row["ended_at"] is not None or row["mode"] not in ("stream", PARTY_KIND):
            return False
        with db._get_connection() as conn:
            live = conn.execute("SELECT 1 FROM share_link_visits WHERE link_id = ? AND visit_until > ? LIMIT 1",
                                (row["id"], time.time())).fetchone()
        if live is None:
            return False
    elif state(row) != "open":
        return False
    try:
        become(g, db, row)
        check_item(g.share_visit, item_type, item_id)
    except Shut:
        return False
    note(link_id, item_type, item_id)
    return True


# ── playlist links ───────────────────────────────────────────────────────

def playlist_row(db, row: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """the playlist a playlist link points at, while it's still its maker's
    and still a playlist to listen to. a request list is a download tool,
    not something to share; someone else's reads as not there at all"""
    found = db.get_mirrored_playlist(int(row["ref_id"]), profile_id=int(row["profile_id"]))
    if not found or found.get("is_request_list"):
        return None
    return found


def standing(db, row: Mapping[str, Any]) -> None:
    """a playlist link stands while its maker may still share and the
    playlist is still there, a party's while the party goes on. raises Shut
    when it has fallen"""
    if is_party(row):
        from core.player import party_links
        return party_links.standing(db, row)
    _sharer(db, row["profile_id"])
    if playlist_row(db, row) is None:
        raise _gone()


def playlist_items(db, row: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """the playlist's songs as its maker can play them: edits show up on the
    next ask, never frozen at the link's making. every picture and every play
    asks, so an unchanged playlist is only looked up again after LIST_FOR"""
    return _playable(db, row)[0]


def _playable(db, row: Mapping[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[int, str]]:
    """(playlist_items, {place in the playlist, from 0: the id it plays by})"""
    from core.library_scope import library_scope_for_profile
    from core.player import playlists as PL
    perms, _admin = _sharer(db, row["profile_id"])
    hide = bool(perms.get("music.hide_explicit"))
    with db._get_connection() as conn:
        stamp = (int(row["profile_id"]), int(row["ref_id"]), hide,
                 *conn.execute("SELECT COUNT(*), MAX(id), SUM(id * position) FROM mirrored_playlist_tracks "
                               "WHERE playlist_id = ?", (int(row["ref_id"]),)).fetchone())
    now = time.monotonic()
    with _lists_lock:
        kept = _lists.get(int(row["id"]))
    if kept and kept[0] == stamp and now - kept[1] < LIST_FOR:
        return kept[2], kept[3]
    found = PL.detail(db, int(row["profile_id"]), int(row["ref_id"]),
                      scope=library_scope_for_profile(int(row["profile_id"])), hide_explicit=hide)
    if not found:
        return [], {}
    out: List[Dict[str, Any]] = []
    places: Dict[int, str] = {}
    for song in found["songs"]:
        if song.get("track_id") is None:
            continue
        album_id = song.get("album_id")
        places[int(song["position"]) - 1] = str(song["track_id"])
        out.append({"type": "track", "id": str(song["track_id"]), "title": song["title"] or "",
                    "subtitle": song["artist"] or None,
                    "duration": round(song["duration_ms"] / 1000) if song.get("duration_ms") else None,
                    "art": ["album", "album", album_id] if album_id else None, "wide": None,
                    "parentId": str(album_id) if album_id else None, "parentTitle": song["album"] or ""})
        if len(out) >= I.MAX_ITEMS:
            break
    with _lists_lock:
        for ident in [k for k, v in _lists.items() if now - v[1] >= LIST_FOR]:
            del _lists[ident]
        _lists[int(row["id"])] = (stamp, now, out, places)
    return out, places


LIST_FOR = 20.0                 # a new file or a changed match shows up this late at most
_lists: Dict[int, Tuple[tuple, float, List[Dict[str, Any]], Dict[int, str]]] = {}
_lists_lock = threading.Lock()

# whose ids a playlist's songs carry, by its source or by who matched them
_ID_OF = {"spotify": "spotify_id", "spotify_public": "spotify_id", "deezer": "deezer_id", "tidal": "tidal_id",
          "qobuz": "qobuz_id", "itunes": "itunes_id", "itunes_link": "itunes_id", "musicbrainz": "musicbrainz_id"}


def _song_ids(source: Any, r: Mapping[str, Any], extra: Mapping[str, Any]) -> Dict[str, str]:
    """what the music services call this song: its own id when it came from one,
    and the id of what it was matched to here. a guessed match isn't sent"""
    ids: Dict[str, str] = {}
    match = extra.get("matched_data")
    if extra.get("discovered") and not extra.get("wing_it_fallback") and isinstance(match, dict):
        ids[_ID_OF.get(str(extra.get("provider") or ""), "")] = str(match.get("id") or "")
    native = str(r.get("source_track_id") or "").split("::", 1)[0]
    if native and not native.startswith("file:"):
        ids[_ID_OF.get(str(source or ""), "")] = native
    return {k: v for k, v in ids.items() if k and v}


def playlist_metadata(db, row: Mapping[str, Any], *, for_server: bool = False) -> Dict[str, Any]:
    """the playlist as a list of songs: their names and nothing more.
    ``for_server``: with what another server needs to follow it, the ids the
    music services know them by, and on a link that plays, the id each song
    plays by (none: the maker can't play it either)"""
    from core.player.share_cover import stamp
    from core.playlists.naming import effective_mirrored_name
    from core.playlists.source_refs import said_about
    from core.playlists.track_status import parse_extra
    playlist = playlist_row(db, row)
    if playlist is None:
        raise _gone()
    rows = db.get_mirrored_playlist_tracks(int(row["ref_id"]), profile_id=int(row["profile_id"])) or []
    plays = _playable(db, row)[1] if for_server and row["mode"] == "stream" else {}
    tracks = []
    for n, r in enumerate(rows):
        song = {"title": r.get("track_name") or "", "artist": r.get("artist_name") or "",
                "album": r.get("album_name") or "", "duration_ms": int(r.get("duration_ms") or 0)}
        if for_server:
            song["ids"] = _song_ids(playlist.get("source"), r, parse_extra(r.get("extra_data")))
            if row["mode"] == "stream":
                song["id"] = plays.get(n)
        tracks.append(song)
    return {"name": effective_mirrored_name(playlist), "description": said_about(playlist),
            "source": playlist.get("source"), "count": len(tracks), "tracks": tracks, "cover": stamp(playlist)}


def live_items(db, row: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """what a link plays, settled now: a one-time link's were frozen when it
    opened; a playlist link's are the playlist as it stands. a mirror link
    plays nothing at all"""
    if is_party(row):
        from core.player import party_links
        return party_links.items(db, row)
    if not is_playlist(row):
        return items(row)
    return playlist_items(db, row) if row["mode"] == "stream" else []


def create_playlist(db, profile_id: int, playlist_id: Any, mode: Any, *,
                    now: Optional[float] = None) -> Tuple[Dict[str, Any], str]:
    """(the link, its token): a standing link to one of the maker's own or
    mirrored playlists. it doesn't run out and opening it uses nothing up;
    it stands until it's ended. making one where one stands replaces it, so
    asking for a link always hands back an address that works"""
    from core.playlists.source_refs import said_about
    now = time.time() if now is None else now
    if mode not in MODES:
        raise Shut(400, "bad_mode", "Say whether people play it from here, or take the list of songs.")
    try:
        playlist_id = int(playlist_id)
    except (TypeError, ValueError):
        raise Shut(404, "nothing_to_play", "There's no playlist there to share.") from None
    probe = {"profile_id": int(profile_id), "ref_id": playlist_id}
    playlist = playlist_row(db, probe)
    if playlist is None:
        raise Shut(404, "nothing_to_play", "There's no playlist there to share.")
    for old in _rows(db, "WHERE profile_id = ? AND kind = ? AND ref_id = ? AND ended_at IS NULL",
                     (int(profile_id), PLAYLIST_KIND, playlist_id)):
        end(db, old["id"], now=now)
    count = len(db.get_mirrored_playlist_tracks(playlist_id, profile_id=int(profile_id)) or [])
    about = {"title": playlist.get("name") or "", "subtitle": f"{count} song" + ("s" if count != 1 else ""),
             "overview": said_about(playlist), "art": None, "wide": None, "count": count}
    token = secrets.token_urlsafe(24)
    with db._get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO share_links (token_hash, profile_id, kind, ref_id, season, about_json, created_at, open_by, mode, token_sealed) "
            "VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)",
            (_hash(token), int(profile_id), PLAYLIST_KIND, playlist_id, json.dumps(about), now, now, str(mode), _seal(token)))
        conn.commit()
        link_id = cur.lastrowid
    return by_id(db, link_id), token


def rotate(db, link_id: int, *, now: Optional[float] = None) -> Tuple[Dict[str, Any], str]:
    """(the link, its new token): the old address and every visit it ever
    made die where they stand. a link that has already fallen (its playlist
    gone, its maker no longer allowed to share) can't be turned into a
    fresh address that reads as gone everywhere it lands.

    it's a new link in the old one's place, with a number of its own: a play
    address and the picture key name the link they were made for, and with the
    same number they came back to life when somebody opened the new address.
    the new link starts unclaimed: a claim was made on the old address, and
    the columns that carry it are not among the ones copied over"""
    row = by_id(db, link_id)
    if row is None or not is_playlist(row) or row["ended_at"] is not None:
        raise _gone()
    standing(db, row)
    token = secrets.token_urlsafe(24)
    with db._get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO share_links (token_hash, profile_id, kind, ref_id, season, about_json, created_at, open_by, mode, files, token_sealed) "
            "SELECT ?, profile_id, kind, ref_id, season, about_json, created_at, open_by, mode, files, ? FROM share_links "
            "WHERE id = ?", (_hash(token), _seal(token), int(link_id)))
        turned = cur.lastrowid
        conn.execute("DELETE FROM share_link_visits WHERE link_id = ?", (int(link_id),))
        conn.execute("DELETE FROM share_links WHERE id = ?", (int(link_id),))
        conn.commit()
    with _seen_lock:
        _seen.pop(int(link_id), None)
    return by_id(db, turned), token


# ── claims: one server holds the machine door ────────────────────────────

CLAIM_WINDOW = 300              # a signed ask's clock may be this far off, in seconds


def claimed(row: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """who holds this link's claim, as its maker may be told: the claimer's
    fingerprint (the first 12 of its lookup id) and when it claimed"""
    if not row.get("claimed_by"):
        return None
    return {"fingerprint": str(row["claimed_by"])[:12], "lookup_id": str(row["claimed_by"]),
            "at": row.get("claimed_at")}


def claim(db, link_id: int, lookup_id: str, public_key: str, *, now: Optional[float] = None,
          signed_at: Optional[float] = None) -> bool:
    """the first claim wins. the same server claiming again is told it
    holds it; a different server is refused.

    a claim signed before the maker last let a claim go is refused too:
    a signed ask lives for its whole window, and a captured one replayed
    after a clearing must not quietly take back what the maker just let
    go. an honest claim is signed when it's made, so the fresh path is
    untouched — only the stale signature dies. the letting-go is kept
    in whole seconds, the grain signatures are stamped in, so a claim
    signed in the very second of a clearing still counts as fresh"""
    now = time.time() if now is None else now
    args: List[Any] = [str(lookup_id), str(public_key), now, int(link_id), str(lookup_id)]
    fresh = ""
    if signed_at is not None:
        fresh = " AND (claim_cleared_at IS NULL OR claim_cleared_at <= ?)"
        args.append(float(signed_at))
    with db._get_connection() as conn:
        done = conn.execute(
            "UPDATE share_links SET claimed_by = ?, claimed_key = ?, claimed_at = ? "
            f"WHERE id = ? AND ended_at IS NULL AND (claimed_by IS NULL OR claimed_by = ?){fresh}",
            tuple(args)).rowcount
        conn.commit()
    return bool(done)


def clear_claim(db, link_id: int, *, now: Optional[float] = None) -> bool:
    """the maker lets go of the claim: the machine door opens to any server
    again, until another claims it. the letting-go is remembered
    (claim_cleared_at), so an ask signed before it can't take the claim
    back — see claim()"""
    with db._get_connection() as conn:
        done = conn.execute("UPDATE share_links SET claimed_by = NULL, claimed_key = NULL, claimed_at = NULL, "
                            "claim_cleared_at = ? WHERE id = ? AND claimed_by IS NOT NULL",
                            (float(int(time.time() if now is None else now)), int(link_id))).rowcount
        conn.commit()
    return bool(done)


def signed_at(headers: Mapping[str, str]) -> Optional[int]:
    try:
        return int(str(headers.get("X-Server-Timestamp") or ""))
    except ValueError:
        return None


def verify_server(headers: Mapping[str, str], public_key: str, method: str, path: str, body: bytes,
                  *, now: Optional[float] = None) -> bool:
    """this ask was signed by the key it names, over connect's canonical
    string (core/connect/identity.py): the lookup id it carries is that
    key's own hash, so a key can't be swapped for another server's name.
    raises Shut when it was, and only its clock is wrong"""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    from core.connect.identity import b64url_decode, canonical_request_string
    try:
        raw = b64url_decode(str(public_key or ""))
        if len(raw) != 32 or hashlib.sha256(raw).hexdigest() != headers.get("X-Server-Id"):
            return False
        stamp = str(headers.get("X-Server-Timestamp") or "")
        nonce = str(headers.get("X-Server-Nonce") or "")
        off = abs((time.time() if now is None else now) - int(stamp))
        if not nonce:
            return False
        Ed25519PublicKey.from_public_bytes(raw).verify(
            b64url_decode(str(headers.get("X-Server-Signature") or "")),
            canonical_request_string(method, path, stamp, nonce, body).encode("utf-8"))
    except (InvalidSignature, ValueError, TypeError):
        return False
    if off > CLAIM_WINDOW:
        raise Shut(403, "clock", "Your server's clock and this one's are too far apart.")
    return True


def taken() -> Shut:
    return Shut(403, "claimed", "Another server follows this link.")


def server_may_read(row: Mapping[str, Any], headers: Mapping[str, str], path: str) -> None:
    """the list for servers: open to any until the link is claimed, then only
    to the one that claimed it. raises Shut"""
    if row.get("claimed_by") and not verify_server(headers, str(row.get("claimed_key") or ""), "GET", path, b""):
        raise taken()


def _open_playlist(g, db, row: Mapping[str, Any], *, now: float) -> Tuple[Dict[str, Any], str]:
    """(the link wearing this visit's hours, the visit key): a standing
    link opens as often as it's asked; each opening is a visit of its own
    with a day to watch, and the songs are settled as it opens"""
    if row["ended_at"] is not None:
        raise _gone()
    if row["mode"] != "stream":
        raise Shut(400, "view_only", "This link shares the list of songs, not the playing. "
                                     "There's nothing to press Play on.")
    standing(db, row)
    become(g, db, row)
    if not g.share_visit["items"]:
        raise Shut(404, "nothing_to_play", "None of these songs are here to play right now.")
    key = secrets.token_urlsafe(32)
    until = now + WATCH_FOR
    with db._get_connection() as conn:
        # a link can stand for years: visits that are over go when the next one comes
        conn.execute("DELETE FROM share_link_visits WHERE visit_until < ?", (now,))
        conn.execute("INSERT INTO share_link_visits (link_id, visit_hash, created_at, visit_until) "
                     "VALUES (?, ?, ?, ?)", (row["id"], _hash(key), now, until))
        conn.execute("UPDATE share_links SET opened_at = COALESCE(opened_at, ?), "
                     "visit_until = MAX(COALESCE(visit_until, 0), ?) WHERE id = ?", (now, until, row["id"]))
        conn.commit()
    return {**by_id(db, row["id"]), "opened_at": now, "visit_until": until}, key


# ── opening it ───────────────────────────────────────────────────────────

def look(g, db, token: Any) -> Dict[str, Any]:
    """the link behind a token that can still be opened, as its visitor would
    see it. looking never uses it up (a chat app looks before a person does)"""
    row = by_token(db, token)
    if row is None or row["ended_at"] is not None:
        raise _gone()
    if is_standing(row):
        # a standing link is never used up and never runs out: it looks the
        # same the hundredth time as the first
        standing(db, row)
        become(g, db, row)
        return row
    if row["opened_at"] is not None:
        raise Shut(410, "used", "This link has already been opened. Each one opens once: ask for a new one.")
    if state(row) != "waiting":
        raise Shut(410, "expired", "This link has run out. Ask for a new one.")
    become(g, db, row)
    return row


def open_link(g, db, token: Any, *, now: Optional[float] = None, name: Any = None) -> Tuple[Dict[str, Any], str]:
    """(the link, the visit key). a one-time link opens once, and what it
    plays is settled here; a standing one opens every time. ``name``: who's
    coming, for a party"""
    now = time.time() if now is None else now
    found = by_token(db, token)
    if found is not None and is_playlist(found):
        return _open_playlist(g, db, found, now=now)
    if found is not None and is_party(found):
        from core.player import party_links
        return party_links.open_link(g, db, found, name, now=now)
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


def _pictures(row: Mapping[str, Any], extra: Iterable[Dict[str, Any]] = ()) -> set:
    """(kind, id) of every picture the link's pages show. a playlist link's
    are its songs' covers as they stand, not a frozen set"""
    out = set()
    for thing in [about(row), *items(row), *extra]:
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
    key = request.headers.get(HEADER)
    if key is not None and rule in PARTY_ROUTES:
        # the room takes a few words from its guests, never a big body
        long = request.content_length
        if request.method not in PARTY_ROUTES[rule] or \
                (request.method == "POST" and (long is None or long > SAID_LONG)):
            raise _gone("not_shared")
        row = by_visit(db, key)
        if row is None or state(row) != "open":
            raise Shut(410, "over", "You're not in this listening party any more.")
        if not is_party(row):
            raise _gone("not_shared")
        become(g, db, row)
        return
    if request.method not in ("GET", "HEAD"):
        raise _gone("not_shared")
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
    elif (kind, ident) not in _pictures(row, g.share_visit["items"].values()):
        if is_party(row) and kind == "album":
            from core.player import party_links
            if party_links.album_shows(db, row, ident):
                return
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
        data = {k: data[k] for k in ("success", "audio", "subtitles", "chapters", "markers", "pick", "error", "message")
                if k in data}
    return scrub(data)


def while_open(chunks: Iterable[bytes], db, link_id: int, *, until: Optional[float] = None,
               every: float = CHECK_EVERY, clock=time.monotonic) -> Iterator[bytes]:
    """a long download stops soon after its link ends: a whole film can come
    down one connection, which nothing else would ask again. ``until`` is
    the end of the one visit the download rides on: a standing link's row
    only knows the last visit it made, so without it a download would run
    on any later visit's day"""
    asked = clock()
    try:
        for chunk in chunks:
            if clock() - asked >= every:
                asked = clock()
                row = by_id(db, link_id)
                if row is None or state(row) != "open":
                    return
                if until is not None and time.time() >= until:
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


__all__ = ["HEADER", "PICTURE_ARG", "PERMISSION", "PLAYLIST_KIND", "PARTY_KIND", "MODES", "VISIT_ROUTES",
           "PARTY_ROUTES", "PICTURE_ROUTES", "Shut", "ensure_tables", "by_id", "by_token", "by_visit", "state",
           "is_standing", "is_playlist", "is_party", "create", "listed",
           "end", "about", "items", "live_items", "virtual_id", "link_id_of", "current", "become", "check_item",
           "play_as", "playlist_row", "standing", "playlist_items", "playlist_metadata", "create_playlist",
           "rotate", "claimed", "claim", "clear_claim", "signed_at", "taken", "verify_server", "server_may_read",
           "CLAIM_WINDOW",
           "look", "open_link", "picture_key", "picture_url", "plain_picture", "asks", "enter", "tidy", "token_of",
           "while_open", "note", "playing"]

"""a friend's place, seen from this server: what the people here may visit,
and how a request for it is answered.

a client visiting a friend uses ``/api/friends/<id>`` as its server address:
``/api/friends/3/api/player/video-catalog``. ids are the friend's own and
never mix with this server's. what each path is:

  * the friend's: a route the friend shares (core/friends/sharing.ROUTES) is
    fetched from it, signed by this server, the answer streamed back as it
    comes (a seek is a Range like any other);
  * kept here: where you are in their movies, and the songs you play there. stored on this server under
    item types of their own, ``f3_movie``, so the friend never learns it and
    this server's own rails never show it;
  * everything else: nothing.

who here may visit: everyone, unless the admin keeps someone out.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional, Set

from core.friends import store as S

KEPT = ("/api/player/progress", "/api/player/progress/finish", "/api/player/progress/lookup",
        "/api/player/continue", "/api/player/watched", "/api/library/log-play")
PASS_HEADERS = ("content-type", "content-length", "content-range", "accept-ranges", "cache-control",
                "last-modified", "etag", "content-disposition")
_KEPT_TYPE = re.compile(r"^f(\d+)_([a-z][a-z0-9_]{0,24})$")


def ensure_tables(cursor) -> None:
    # who here is kept out of a friend's place. everyone else may visit, people
    # added later included: the admin unticks, never has to remember to tick
    cursor.execute("CREATE TABLE IF NOT EXISTS friend_kept_out ("
                   "friend_id INTEGER NOT NULL, profile_id INTEGER NOT NULL, "
                   "PRIMARY KEY (friend_id, profile_id))")


def _people(db) -> List[int]:
    from core.guest import is_guest
    return [int(p["id"]) for p in db.get_all_profiles() if not is_guest(p["id"])]


def _kept_out(db, friend_id: int) -> Set[int]:
    with db._get_connection() as conn:
        return {int(r[0]) for r in conn.execute(
            "SELECT profile_id FROM friend_kept_out WHERE friend_id = ?", (int(friend_id),))}


def visitors(db, friend_id: int) -> Set[int]:
    return set(_people(db)) - _kept_out(db, friend_id)


def set_visitors(db, friend_id: int, profile_ids: List[int]) -> None:
    """these may visit; everyone else here is kept out"""
    wanted = {int(p) for p in profile_ids}
    with db._get_connection() as conn:
        conn.execute("DELETE FROM friend_kept_out WHERE friend_id = ?", (int(friend_id),))
        conn.executemany("INSERT INTO friend_kept_out (friend_id, profile_id) VALUES (?, ?)",
                         [(int(friend_id), p) for p in _people(db) if p not in wanted])
        conn.commit()


def forget(db, friend_id: int) -> None:
    with db._get_connection() as conn:
        conn.execute("DELETE FROM friend_kept_out WHERE friend_id = ?", (int(friend_id),))
        conn.commit()


def visible_to(db, profile_id: Optional[int]) -> List[Dict[str, Any]]:
    """the friends this profile may visit"""
    from core.guest import is_guest
    if profile_id is None or int(profile_id) < 0 or is_guest(profile_id):
        return []
    with db._get_connection() as conn:
        out = {int(r[0]) for r in conn.execute(
            "SELECT friend_id FROM friend_kept_out WHERE profile_id = ?", (int(profile_id),))}
    return [r for r in S.every(db) if r["id"] not in out and r["state"] == S.LINKED]


def may_visit(db, profile_id: Optional[int], friend_id: int) -> Optional[Dict[str, Any]]:
    return next((r for r in visible_to(db, profile_id) if r["id"] == int(friend_id)), None)


def viewer_name(profile: Optional[Dict[str, Any]], *, tell: bool) -> str:
    """who is watching, as the friend's admin sees it: the name, or a stand-in
    that stays the same for one person"""
    if not profile:
        return "Someone"
    if tell:
        return str(profile.get("name") or "Someone")[:60]
    return "Someone " + hashlib.sha256(f"viewer:{profile.get('id')}".encode()).hexdigest()[:4]


# ── kept here ────────────────────────────────────────────────────────────

def kept_type(friend_id: int, item_type: Any) -> str:
    return f"f{int(friend_id)}_{str(item_type or '').strip().lower()}"


def their_type(item_type: str, friend_id: int) -> Optional[str]:
    m = _KEPT_TYPE.match(str(item_type or ""))
    return m.group(2) if m and int(m.group(1)) == int(friend_id) else None


# what a friend's server said last: its share is empty. checked on every
# visit, so it holds only until they share something again
_shares_nothing: Set[int] = set()


def note_answer(friend_id: int, status: int, error: Optional[str]) -> None:
    if status == 403 and error == "nothing_shared":
        _shares_nothing.add(int(friend_id))
    elif 200 <= status < 300:
        _shares_nothing.discard(int(friend_id))


def forget_titles(player_db, friend_id: int, item_type: Optional[str] = None, item_id: Optional[str] = None,
                  profile_id: Optional[int] = None) -> int:
    """the places kept here for a friend's titles: all of them (unpaired), or
    one title that's gone there"""
    from core.player import progress
    progress.ensure_schema(player_db)
    sql = f"DELETE FROM {progress.TABLE} WHERE item_type GLOB ?"
    args: List[Any] = [f"f{int(friend_id)}_*"]
    if item_type:
        sql, args = f"DELETE FROM {progress.TABLE} WHERE item_type = ?", [kept_type(friend_id, item_type)]
    if item_id is not None:
        sql += " AND item_id = ?"
        args.append(str(item_id))
    if profile_id is not None:
        sql += " AND profile_id = ?"
        args.append(int(profile_id))
    with player_db._get_connection() as conn:
        n = conn.execute(sql, args).rowcount
        conn.commit()
    return n or 0


def home_rows(db, player_db, profile_id: int, limit: Any = None) -> List[Dict[str, Any]]:
    """the friends' titles you're part way through, for this server's own
    Continue rail: marked with where they are, their pictures and links
    pointing at the friend's place. a friend that's offline keeps its cards,
    said so; one that shares nothing now shows none"""
    from urllib.parse import quote

    from core.friends.links import view
    from core.player import progress
    out: List[Dict[str, Any]] = []
    for friend in visible_to(db, profile_id):
        if friend["id"] in _shares_nothing:
            continue
        online = view(friend)["online"]
        fid, base = friend["id"], f"/api/friends/{friend['id']}"
        for row in progress.continue_list(player_db, profile_id, [kept_type(fid, k) for k in ("movie", "episode")],
                                          limit):
            meta = dict(row.get("meta") or {})
            if not meta.get("backdrop"):
                # a player that kept only the poster: the wide picture beside it
                poster = re.match(r"/api/video/poster/(movie|show)/(\d+)", str(meta.get("artwork") or ""))
                if poster:
                    meta["backdrop"] = f"/api/video/backdrop/{poster[1]}/{poster[2]}"
            for key in ("artwork", "backdrop"):
                if str(meta.get(key) or "").startswith("/api/"):
                    meta[key] = base + meta[key]
            where = f"at {friend['name']}" + ("" if online else ", offline")
            meta["subtitle"] = " · ".join(x for x in (meta.get("subtitle"), where) if x)
            if meta.get("href"):
                meta["href"] = f"/player?visit={fid}&to={quote(str(meta['href']), safe='')}"
            out.append({**row, "meta": meta, "kind": their_type(row["item_type"], fid),
                        "friend": {"id": fid, "name": friend["name"], "online": online}})
    return out


__all__ = ["note_answer", "forget_titles", "home_rows", "KEPT", "PASS_HEADERS", "ensure_tables", "visitors", "set_visitors", "forget", "visible_to",
           "may_visit", "viewer_name", "kept_type", "their_type"]

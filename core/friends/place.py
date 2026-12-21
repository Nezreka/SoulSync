"""a friend's place, seen from this server: what the people here may visit,
and how a request for it is answered.

a client visiting a friend uses ``/api/friends/<id>`` as its server address:
``/api/friends/3/api/player/video-catalog``. ids are the friend's own and
never mix with this server's. what each path is:

  * the friend's: a route the friend shares (core/friends/sharing.ROUTES) is
    fetched from it, signed by this server, the answer streamed back as it
    comes (a seek is a Range like any other);
  * kept here: where you are in their movies. stored on this server under
    item types of their own, ``f3_movie``, so the friend never learns it and
    this server's own rails never show it;
  * everything else: nothing.

who here may visit is the admin's choice, per profile. nobody until it's made.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional, Set

from core.friends import store as S

KEPT = ("/api/player/progress", "/api/player/progress/finish", "/api/player/progress/lookup",
        "/api/player/continue", "/api/player/watched")
PASS_HEADERS = ("content-type", "content-length", "content-range", "accept-ranges", "cache-control",
                "last-modified", "etag", "content-disposition")
_KEPT_TYPE = re.compile(r"^f(\d+)_([a-z][a-z0-9_]{0,24})$")


def ensure_tables(cursor) -> None:
    cursor.execute("CREATE TABLE IF NOT EXISTS friend_visitors ("
                   "friend_id INTEGER NOT NULL, profile_id INTEGER NOT NULL, "
                   "PRIMARY KEY (friend_id, profile_id))")


def visitors(db, friend_id: int) -> Set[int]:
    with db._get_connection() as conn:
        return {int(r[0]) for r in conn.execute(
            "SELECT profile_id FROM friend_visitors WHERE friend_id = ?", (int(friend_id),))}


def set_visitors(db, friend_id: int, profile_ids: List[int]) -> None:
    with db._get_connection() as conn:
        conn.execute("DELETE FROM friend_visitors WHERE friend_id = ?", (int(friend_id),))
        conn.executemany("INSERT INTO friend_visitors (friend_id, profile_id) VALUES (?, ?)",
                         [(int(friend_id), int(p)) for p in dict.fromkeys(profile_ids)])
        conn.commit()


def forget(db, friend_id: int) -> None:
    with db._get_connection() as conn:
        conn.execute("DELETE FROM friend_visitors WHERE friend_id = ?", (int(friend_id),))
        conn.commit()


def visible_to(db, profile_id: Optional[int]) -> List[Dict[str, Any]]:
    """the friends this profile may visit"""
    if profile_id is None or int(profile_id) < 0:
        return []
    with db._get_connection() as conn:
        ids = {int(r[0]) for r in conn.execute(
            "SELECT friend_id FROM friend_visitors WHERE profile_id = ?", (int(profile_id),))}
    return [r for r in S.every(db) if r["id"] in ids and r["state"] == S.LINKED]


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


__all__ = ["KEPT", "PASS_HEADERS", "ensure_tables", "visitors", "set_visitors", "forget", "visible_to",
           "may_visit", "viewer_name", "kept_type", "their_type"]

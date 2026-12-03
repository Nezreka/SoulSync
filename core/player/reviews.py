"""reviews: your rating plus what you thought, in player.db.

one per profile per title. the stars are your rating (core/player/ratings.py,
the same one the title page and the music apps set), never a copy. the words
are a note (core/player/notes.py, review = 1), so replies and emoji reactions
are the comments' own: a reply is a note on that note (review = 2), a
reaction is a row in player_note_reactions. neither shows with the comments.

  * spoiler: the words are blurred until someone taps them
  * shared: everyone on the server who can see the title reads it (the
    default), or it's yours alone
  * helpful: one tap from anyone but the author, for "most helpful"

who may see a title is the caller's call (api/player_reviews.py), the same
rules as comments. the guest never writes one; a kid's has no words unless
the admin allows it (server setting ``kids_text``).
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Iterable, List, Optional

from core.player import notes

TABLE = "player_reviews"
HELPFUL = "player_review_helpful"
SETTINGS = "player_review_settings"

MAX_TEXT = 5000
MAX_REPLY = notes.MAX_BODY
WRITES_PER_DAY = 40          # new reviews and edits, together
REPLIES_PER_DAY = 100
SORTS = ("newest", "helpful", "friends")
SERVER_SETTINGS = {"kids_text": False}

_ready: set = set()


class ReviewError(ValueError):
    pass


def ensure_schema(db: Any) -> None:
    key = str(getattr(db, "database_path", id(db)))
    if key in _ready:
        return
    notes.ensure_schema(db)
    with db._get_connection() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id INTEGER NOT NULL,
                item_type TEXT NOT NULL,
                item_id TEXT NOT NULL,
                note_id INTEGER NOT NULL,
                spoiler INTEGER NOT NULL DEFAULT 0,
                shared INTEGER NOT NULL DEFAULT 1,
                created_at REAL NOT NULL,
                edited_at REAL,
                UNIQUE (profile_id, item_type, item_id)
            )""")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {TABLE}_item ON {TABLE} (item_type, item_id, created_at)")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {TABLE}_recent ON {TABLE} (shared, created_at)")
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {HELPFUL} (
                review_id INTEGER NOT NULL,
                profile_id INTEGER NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY (review_id, profile_id)
            )""")
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {SETTINGS} (
                key TEXT PRIMARY KEY,
                value INTEGER NOT NULL
            )""")
        conn.commit()
    _ready.add(key)


# ── server settings (the admin's) ────────────────────────────────────────

def get_settings(db: Any) -> Dict[str, Any]:
    ensure_schema(db)
    out = dict(SERVER_SETTINGS)
    with db._get_connection() as conn:
        for k, v in conn.execute(f"SELECT key, value FROM {SETTINGS}").fetchall():
            if k in out:
                out[k] = bool(v)
    return out


def put_settings(db: Any, changes: Any) -> Dict[str, Any]:
    if not isinstance(changes, dict) or not changes:
        raise ReviewError("nothing to change")
    for k, v in changes.items():
        if k not in SERVER_SETTINGS:
            raise ReviewError(f"no setting called {k}")
        if not isinstance(v, bool):
            raise ReviewError(f"{k} is true or false")
    ensure_schema(db)
    with db._get_connection() as conn:
        for k, v in changes.items():
            conn.execute(f"INSERT INTO {SETTINGS} (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (k, int(v)))
        conn.commit()
    return get_settings(db)


# ── the words ────────────────────────────────────────────────────────────

def clean_text(v: Any) -> str:
    """paragraphs kept, runs of blank lines and trailing spaces not"""
    if v is None:
        return ""
    if not isinstance(v, str):
        raise ReviewError("the review is text")
    text = v.replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > MAX_TEXT:
        raise ReviewError(f"keep it under {MAX_TEXT} characters")
    return text


COLS = ("r.id, r.profile_id, r.item_type, r.item_id, r.note_id, r.spoiler, r.shared, r.created_at, "
        "r.edited_at, n.body")


def _row(r, viewer_id: Optional[int]) -> Dict[str, Any]:
    return {"id": r[0], "profile_id": r[1], "item_type": r[2], "item_id": r[3], "note_id": r[4],
            "spoiler": bool(r[5]), "shared": bool(r[6]), "created_at": r[7], "edited_at": r[8],
            "body": r[9] or "", "mine": viewer_id is not None and int(r[1]) == int(viewer_id)}


def _select(conn, where: str, args: Iterable[Any]) -> List[Any]:
    return conn.execute(f"SELECT {COLS} FROM {TABLE} r LEFT JOIN {notes.TABLE} n ON n.id = r.note_id "
                        f"WHERE {where}", list(args)).fetchall()


def get(db: Any, review_id: Any, viewer_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    try:
        rid = int(review_id)
    except (TypeError, ValueError):
        return None
    ensure_schema(db)
    with db._get_connection() as conn:
        rows = _select(conn, "r.id = ?", (rid,))
    return _row(rows[0], viewer_id) if rows else None


def mine_for(db: Any, profile_id: int, item_type: str, item_id: str) -> Optional[Dict[str, Any]]:
    ensure_schema(db)
    with db._get_connection() as conn:
        rows = _select(conn, "r.profile_id = ? AND r.item_type = ? AND r.item_id = ?",
                       (int(profile_id), str(item_type), str(item_id)))
    return _row(rows[0], profile_id) if rows else None


def writes_today(db: Any, profile_id: int, *, now: Optional[float] = None) -> int:
    t = time.time() if now is None else now
    ensure_schema(db)
    with db._get_connection() as conn:
        return int(conn.execute(
            f"SELECT COUNT(*) FROM {TABLE} WHERE profile_id = ? AND MAX(created_at, COALESCE(edited_at, 0)) > ?",
            (int(profile_id), t - 86400)).fetchone()[0])


def replies_today(db: Any, profile_id: int, *, now: Optional[float] = None) -> int:
    t = time.time() if now is None else now
    ensure_schema(db)
    with db._get_connection() as conn:
        return int(conn.execute(
            f"SELECT COUNT(*) FROM {notes.TABLE} WHERE profile_id = ? AND review = ? AND created_at > ?",
            (int(profile_id), notes.REVIEW_REPLY, t - 86400)).fetchone()[0])


def write(db: Any, profile_id: int, item_type: Any, item_id: Any, *, body: Any = None,
          spoiler: Any = None, shared: Any = None, words_allowed: bool = True,
          now: Optional[float] = None) -> Dict[str, Any]:
    """post your review of a title, or change it. only what's given changes.
    ``words_allowed`` False (a kid, unless the admin allows it): stars only.
    returns the review, with ``created`` when it's new"""
    kind, ident = notes._kind(item_type, item_id)
    for name, v in (("spoiler", spoiler), ("shared", shared)):
        if v is not None and not isinstance(v, bool):
            raise ReviewError(f"{name} is true or false")
    text = clean_text(body) if body is not None else None
    if text and not words_allowed:
        raise ReviewError("reviews on this profile are stars only")
    t = time.time() if now is None else now
    ensure_schema(db)
    have = mine_for(db, profile_id, kind, ident)
    # changing one already counted today doesn't count again
    counted = have is not None and max(have["created_at"], have["edited_at"] or 0) > t - 86400
    if not counted and writes_today(db, profile_id, now=t) >= WRITES_PER_DAY:
        raise ReviewError("that's a lot of reviews for one day. try again tomorrow")
    with db._get_connection() as conn:
        if have is None:
            share = True if shared is None else shared
            cur = conn.execute(
                f"INSERT INTO {notes.TABLE} (profile_id, item_type, item_id, at_seconds, body, shared, "
                "created_at, review) VALUES (?, ?, ?, NULL, ?, ?, ?, ?)",
                (int(profile_id), kind, ident, text or "", int(share), t, notes.REVIEW_BODY))
            note_id = cur.lastrowid
            cur = conn.execute(
                f"INSERT INTO {TABLE} (profile_id, item_type, item_id, note_id, spoiler, shared, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (int(profile_id), kind, ident, note_id, int(bool(spoiler)), int(share), t))
            rid = cur.lastrowid
            conn.commit()
            out = get(db, rid, profile_id)
            out["created"] = True
            return out
        new_text = have["body"] if text is None else text
        if not words_allowed:
            new_text = ""
        new_spoiler = have["spoiler"] if spoiler is None else spoiler
        new_shared = have["shared"] if shared is None else shared
        if (new_text, new_spoiler, new_shared) == (have["body"], have["spoiler"], have["shared"]):
            out = dict(have)
            out["created"] = False
            return out
        # edited means the words changed; a switch flipped isn't an edit
        edited = t if new_text != have["body"] else have["edited_at"]
        conn.execute(f"UPDATE {notes.TABLE} SET body = ?, shared = ?, edited_at = ? WHERE id = ?",
                     (new_text, int(new_shared), edited, have["note_id"]))
        conn.execute(f"UPDATE {TABLE} SET spoiler = ?, shared = ?, edited_at = ? WHERE id = ?",
                     (int(new_spoiler), int(new_shared), edited, have["id"]))
        conn.commit()
    out = get(db, have["id"], profile_id)
    out["created"] = False
    return out


def remove(db: Any, profile_id: int, review_id: Any, *, moderator: bool = False) -> Optional[Dict[str, Any]]:
    """take a review down: your own, or any shared one for an admin. its
    replies, reactions and helpful taps go with it. the rating stays (it's
    yours, and the title page still shows it). returns what was removed"""
    r = get(db, review_id)
    if not r:
        return None
    if int(r["profile_id"]) != int(profile_id) and not (moderator and r["shared"]):
        return None
    with db._get_connection() as conn:
        conn.execute(f"DELETE FROM {TABLE} WHERE id = ?", (r["id"],))
        conn.execute(f"DELETE FROM {HELPFUL} WHERE review_id = ?", (r["id"],))
        conn.commit()
    notes.remove(db, int(r["profile_id"]), r["note_id"], review_body=True)
    return r


# ── helpful ──────────────────────────────────────────────────────────────

def toggle_helpful(db: Any, profile_id: int, review_id: Any, *,
                   now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """None: no such review this profile can read. your own can't be helpful"""
    r = get(db, review_id, profile_id)
    if not r or (not r["shared"] and not r["mine"]):
        return None
    if r["mine"]:
        raise ReviewError("that's your own review")
    with db._get_connection() as conn:
        had = conn.execute(f"SELECT 1 FROM {HELPFUL} WHERE review_id = ? AND profile_id = ?",
                           (r["id"], int(profile_id))).fetchone()
        if had:
            conn.execute(f"DELETE FROM {HELPFUL} WHERE review_id = ? AND profile_id = ?",
                         (r["id"], int(profile_id)))
        else:
            conn.execute(f"INSERT INTO {HELPFUL} (review_id, profile_id, created_at) VALUES (?, ?, ?)",
                         (r["id"], int(profile_id), time.time() if now is None else now))
        conn.commit()
        n = conn.execute(f"SELECT COUNT(*) FROM {HELPFUL} WHERE review_id = ?", (r["id"],)).fetchone()[0]
    return {"review": r, "helpful": int(n), "mine": not had, "added": not had}


def _helpful(conn, ids: List[int], viewer_id: int) -> Dict[int, List[int]]:
    """{review id: [count, 1 if the viewer tapped it]}"""
    out: Dict[int, List[int]] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for rid, pid in conn.execute(f"SELECT review_id, profile_id FROM {HELPFUL} WHERE review_id IN (%s)"
                                     % ",".join("?" for _ in chunk), chunk).fetchall():
            d = out.setdefault(int(rid), [0, 0])
            d[0] += 1
            if int(pid) == int(viewer_id):
                d[1] = 1
    return out


# ── a title's reviews ────────────────────────────────────────────────────

def list_for(db: Any, viewer_id: int, item_type: Any, item_id: Any, *, sort: str = "newest",
             friends: Iterable[int] = (), limit: int = 100) -> Dict[str, Any]:
    """the reviews of a title this viewer may read (theirs, and shared ones),
    each with its replies and helpful count. the viewer's own is ``mine``,
    apart from the list. ``friends`` puts those people first (sort=friends)"""
    kind, ident = notes._kind(item_type, item_id)
    if sort not in SORTS:
        raise ReviewError("sort is newest, helpful or friends")
    ensure_schema(db)
    with db._get_connection() as conn:
        rows = [_row(r, viewer_id) for r in _select(
            conn, "r.item_type = ? AND r.item_id = ? AND (r.profile_id = ? OR r.shared = 1) "
                  "ORDER BY r.created_at DESC LIMIT 1000", (kind, ident, int(viewer_id)))]
        ids = [r["id"] for r in rows]
        helpful = _helpful(conn, ids, viewer_id)
        note_ids = [r["note_id"] for r in rows]
        replies: Dict[int, List[Dict[str, Any]]] = {}
        for i in range(0, len(note_ids), 500):
            chunk = note_ids[i:i + 500]
            for n in conn.execute(
                    f"SELECT {notes.COLS} FROM {notes.TABLE} WHERE parent_id IN (%s) AND review = ? "
                    "AND (profile_id = ? OR shared = 1) ORDER BY created_at"
                    % ",".join("?" for _ in chunk), [*chunk, notes.REVIEW_REPLY, int(viewer_id)]).fetchall():
                row = notes._row(n, viewer_id)
                replies.setdefault(int(row["parent_id"]), []).append(row)
    for r in rows:
        h = helpful.get(r["id"], [0, 0])
        r["helpful"], r["my_helpful"] = h[0], bool(h[1])
        r["replies"] = replies.get(int(r["note_id"]), [])
    mine = next((r for r in rows if r["mine"]), None)
    others = [r for r in rows if not r["mine"]]
    total = len(others)
    friendly = {int(f) for f in friends}
    if sort == "helpful":
        others.sort(key=lambda r: (-r["helpful"], -r["created_at"]))
    elif sort == "friends":
        others.sort(key=lambda r: (0 if int(r["profile_id"]) in friendly else 1, -r["created_at"]))
    for r in others:
        r["friend"] = int(r["profile_id"]) in friendly
    return {"mine": mine, "reviews": others[:max(1, min(int(limit), 500))], "total": total}


def recent_shared(db: Any, *, limit: int = 60, exclude_profile: Optional[int] = None,
                  since: Optional[float] = None) -> List[Dict[str, Any]]:
    """the newest shared reviews on the server (for Home), newest first"""
    ensure_schema(db)
    where = "r.shared = 1"
    args: List[Any] = []
    if exclude_profile is not None:
        where += " AND r.profile_id != ?"
        args.append(int(exclude_profile))
    if since is not None:
        where += " AND r.created_at > ?"
        args.append(float(since))
    with db._get_connection() as conn:
        rows = _select(conn, where + " ORDER BY r.created_at DESC LIMIT ?", [*args, max(1, min(int(limit), 300))])
    return [_row(r, exclude_profile) for r in rows]


def counts(db: Any, item_type: str, item_id: str, viewer_id: int) -> int:
    ensure_schema(db)
    with db._get_connection() as conn:
        return int(conn.execute(f"SELECT COUNT(*) FROM {TABLE} WHERE item_type = ? AND item_id = ? "
                                "AND (profile_id = ? OR shared = 1)",
                                (str(item_type), str(item_id), int(viewer_id))).fetchone()[0])


def forget_profile(db: Any, profile_id: int) -> None:
    """a deleted profile takes its reviews (and their replies) and its taps"""
    ensure_schema(db)
    pid = int(profile_id)
    with db._get_connection() as conn:
        mine = [r[0] for r in conn.execute(f"SELECT id FROM {TABLE} WHERE profile_id = ?", (pid,)).fetchall()]
    for rid in mine:
        remove(db, pid, rid)
    with db._get_connection() as conn:
        conn.execute(f"DELETE FROM {HELPFUL} WHERE profile_id = ?", (pid,))
        conn.commit()


__all__ = ["MAX_TEXT", "REPLIES_PER_DAY", "SORTS", "WRITES_PER_DAY", "ReviewError", "clean_text", "counts",
           "ensure_schema", "forget_profile", "get", "get_settings", "list_for", "mine_for", "put_settings",
           "recent_shared", "remove", "replies_today", "toggle_helpful", "write"]

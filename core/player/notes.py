"""what people say about what they watch and listen to, in player.db:

  * a comment: about a title as a whole (a movie, a show, an album). seen
    by everyone on the server who can see that title
  * a mark: a moment in a video or a song, with a note if you like (a
    bookmark: "the scene", "this solo"). yours alone unless you share it.
    marks show on the seek bar; a hover reads them, a click goes there
  * a reaction: a mark with an emoji (core/player/social.py), shared
  * a reply: a comment on a comment, one level deep (``parent_id``)

one table, one shape: a mark is a note with a time. whether a viewer may
see the title at all is the caller's call (the same rules as watching now).
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

TABLE = "player_notes"
KINDS = ("movie", "show", "season", "episode", "track", "album", "audiobook", "youtube", "podcast_episode")
REVIEW_BODY, REVIEW_REPLY = 1, 2
MAX_BODY = 1000
MAX_PER_TITLE = 500

_ready: set = set()


class NoteError(ValueError):
    pass


def ensure_schema(db: Any) -> None:
    key = str(getattr(db, "database_path", id(db)))
    if key in _ready:
        return
    with db._get_connection() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id INTEGER NOT NULL,
                item_type TEXT NOT NULL,
                item_id TEXT NOT NULL,
                at_seconds REAL,
                body TEXT NOT NULL DEFAULT '',
                shared INTEGER NOT NULL DEFAULT 1,
                created_at REAL NOT NULL,
                edited_at REAL
            )""")
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({TABLE})").fetchall()}
        if "emoji" not in cols:
            conn.execute(f"ALTER TABLE {TABLE} ADD COLUMN emoji TEXT")
        if "parent_id" not in cols:
            conn.execute(f"ALTER TABLE {TABLE} ADD COLUMN parent_id INTEGER")
        # 1: the words of a review (core/player/reviews.py), 2: a reply on
        # one. both live in the Reviews section, not with the comments
        if "review" not in cols:
            conn.execute(f"ALTER TABLE {TABLE} ADD COLUMN review INTEGER NOT NULL DEFAULT 0")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {TABLE}_item ON {TABLE} (item_type, item_id, created_at)")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {TABLE}_profile ON {TABLE} (profile_id)")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {TABLE}_parent ON {TABLE} (parent_id)")
        conn.commit()
    _ready.add(key)


def _kind(item_type: Any, item_id: Any) -> tuple:
    kind = str(item_type or "")
    ident = str(item_id or "").strip()[:200]
    if kind not in KINDS or not ident:
        raise NoteError("that isn't something notes can be on")
    return kind, ident


def _body(v: Any, *, need: bool) -> str:
    text = " ".join(str(v or "").split()) if v is not None else ""
    if len(text) > MAX_BODY:
        raise NoteError(f"keep it under {MAX_BODY} characters")
    if need and not text:
        raise NoteError("say something")
    return text


def _at(v: Any) -> Optional[float]:
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v < 0 or v > 1e6:
        raise NoteError("a mark needs a time in seconds")
    return round(float(v), 2)


def _row(r, viewer_id: int) -> Dict[str, Any]:
    return {"id": r[0], "profile_id": r[1], "item_type": r[2], "item_id": r[3], "at": r[4],
            "body": r[5], "shared": bool(r[6]), "created_at": r[7], "edited_at": r[8],
            "mine": int(r[1]) == int(viewer_id), "emoji": r[9], "parent_id": r[10]}


COLS = "id, profile_id, item_type, item_id, at_seconds, body, shared, created_at, edited_at, emoji, parent_id"


def list_for(db: Any, viewer_id: int, item_type: Any, item_id: Any) -> List[Dict[str, Any]]:
    """a title's notes the viewer may read: its own, and others' shared
    ones. comments newest first, their replies oldest first, then marks in
    time order. reactions (marks with an emoji) come from
    core/player/social.py moments(), not here: a busy film has thousands"""
    kind, ident = _kind(item_type, item_id)
    ensure_schema(db)
    with db._get_connection() as conn:
        rows = conn.execute(
            f"SELECT {COLS} FROM {TABLE} WHERE item_type = ? AND item_id = ? AND emoji IS NULL "
            "AND review = 0 AND (profile_id = ? OR shared = 1) ORDER BY created_at DESC LIMIT ?",
            (kind, ident, int(viewer_id), MAX_PER_TITLE)).fetchall()
    notes = [_row(r, viewer_id) for r in rows]
    comments = [n for n in notes if n["at"] is None and n["parent_id"] is None]
    replies = sorted((n for n in notes if n["parent_id"] is not None), key=lambda n: n["created_at"])
    marks = sorted((n for n in notes if n["at"] is not None), key=lambda n: n["at"])
    return comments + replies + marks


def add(db: Any, profile_id: int, item_type: Any, item_id: Any, body: Any = None,
        at: Any = None, shared: Any = None, *, emoji: Optional[str] = None,
        parent_id: Any = None, now: Optional[float] = None) -> Dict[str, Any]:
    """a comment (no time: shared, and it has to say something), a mark (a
    time: a note is optional, yours alone unless shared), a reaction (a mark
    with an emoji, checked by the caller) or a reply (a comment on a comment
    of the same title, one level)"""
    kind, ident = _kind(item_type, item_id)
    when = _at(at)
    text = _body(body, need=when is None)
    share = True if when is None else bool(shared)
    if emoji is not None and when is None:
        raise NoteError("a reaction needs a moment")
    parent = None
    if parent_id not in (None, ""):
        if when is not None:
            raise NoteError("a reply has no moment")
        try:
            parent = int(parent_id)
        except (TypeError, ValueError):
            raise NoteError("reply to what?") from None
    ensure_schema(db)
    t = time.time() if now is None else now
    review = 0
    with db._get_connection() as conn:
        if parent is not None:
            p = _get(conn, parent)
            # only a comment (no moment, not itself a reply) on this title
            if not p or p[2] != kind or p[3] != ident or p[4] is not None or p[10] is not None:
                raise NoteError("that comment isn't there any more")
            # a reply on a review stays with the review
            if review_flag(conn, parent) == REVIEW_BODY:
                review = REVIEW_REPLY
        count = conn.execute(f"SELECT COUNT(*) FROM {TABLE} WHERE profile_id = ? AND item_type = ? "
                             "AND item_id = ?", (int(profile_id), kind, ident)).fetchone()[0]
        if count >= MAX_PER_TITLE:
            raise NoteError("that's a lot of notes on one title: take some out first")
        cur = conn.execute(
            f"INSERT INTO {TABLE} (profile_id, item_type, item_id, at_seconds, body, shared, created_at, "
            "emoji, parent_id, review) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (int(profile_id), kind, ident, when, text, int(share), t, emoji, parent, review))
        conn.commit()
        row = conn.execute(f"SELECT {COLS} FROM {TABLE} WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row(row, profile_id)


def _get(conn, note_id: Any):
    try:
        nid = int(note_id)
    except (TypeError, ValueError):
        return None
    return conn.execute(f"SELECT {COLS} FROM {TABLE} WHERE id = ?", (nid,)).fetchone()


def review_flag_of(db: Any, note_id: Any) -> int:
    ensure_schema(db)
    with db._get_connection() as conn:
        return review_flag(conn, note_id)


def review_flag(conn, note_id: Any) -> int:
    """0 a plain note, 1 a review's words, 2 a reply on a review"""
    try:
        r = conn.execute(f"SELECT review FROM {TABLE} WHERE id = ?", (int(note_id),)).fetchone()
    except (TypeError, ValueError):
        return 0
    return int(r[0] or 0) if r else 0


def edit(db: Any, profile_id: int, note_id: Any, body: Any = None, shared: Any = None,
         *, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """change your own note; None: no such note of yours"""
    ensure_schema(db)
    with db._get_connection() as conn:
        r = _get(conn, note_id)
        if not r or int(r[1]) != int(profile_id):
            return None
        # a review's words change through the review (its own length, spoiler)
        if review_flag(conn, r[0]) == REVIEW_BODY:
            return None
        is_mark = r[4] is not None
        text = r[5] if body is None else _body(body, need=not is_mark)
        share = bool(r[6]) if shared is None or not is_mark else bool(shared)
        conn.execute(f"UPDATE {TABLE} SET body = ?, shared = ?, edited_at = ? WHERE id = ?",
                     (text, int(share), time.time() if now is None else now, r[0]))
        conn.commit()
        return _row(_get(conn, r[0]), profile_id)


def remove(db: Any, profile_id: int, note_id: Any, *, moderator: bool = False,
           review_body: bool = False) -> bool:
    """take a note down: your own, or anyone's for a moderator (a shared one).
    a review's words only go with the review (``review_body``, reviews.py)"""
    ensure_schema(db)
    with db._get_connection() as conn:
        r = _get(conn, note_id)
        if not r:
            return False
        if review_flag(conn, r[0]) == REVIEW_BODY and not review_body:
            return False
        if int(r[1]) != int(profile_id) and not (moderator and r[6]):
            return False
        # a comment takes its replies along
        gone = [r[0]] + [x[0] for x in conn.execute(f"SELECT id FROM {TABLE} WHERE parent_id = ?", (r[0],))]
        conn.execute(f"DELETE FROM {TABLE} WHERE id IN (%s)" % ",".join("?" for _ in gone), gone)
        conn.commit()
    try:
        from core.player import social
        social.forget_note(db, gone)
    except Exception:  # noqa: BLE001 - a stale reaction count is harmless
        import logging
        logging.getLogger("player.notes").debug("reactions on %s not cleared", gone, exc_info=True)
    return True

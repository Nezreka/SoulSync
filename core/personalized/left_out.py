"""what your recommendations shouldn't be judged by: a song, an artist, a
playlist or a mix you left out.

its plays are plays like any other: in your history, your stats, your
scrobbles. they just don't shape mixes, radio favourites or recommendations.
(a private playlist, listening_privacy.py, keeps its plays out of everything.)

the plays that match are listed in taste_out_plays, and whoever reads history
to learn someone's taste reads the taste_plays view, which skips them. the
history rows aren't touched, so its indexes still answer those reads alone.
putting something back brings its plays back, old ones too.

a listening pile several people share (core/listening_scope.py) has one
taste, so what one of them leaves out is left out for all of them.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from utils.logging_config import get_logger

logger = get_logger("personalized.left_out")

KINDS = ("artist", "track", "playlist", "mix")
VIEW, TABLE = "taste_plays", "listening_history"


def ensure_schema(cursor: Any) -> None:
    cols = {r[1] for r in cursor.execute(f"PRAGMA table_info({TABLE})").fetchall()}
    if not cols:
        return
    if "context" not in cols:
        # where a play was started from, "playlist:12" or "mix:mood-sleep"
        cursor.execute(f"ALTER TABLE {TABLE} ADD COLUMN context TEXT DEFAULT NULL")
    cursor.execute(
        "CREATE TABLE IF NOT EXISTS taste_left_out ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER NOT NULL, kind TEXT NOT NULL,"
        " key TEXT NOT NULL, name TEXT NOT NULL, artist TEXT DEFAULT NULL,"
        " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE (profile_id, kind, key))")
    cursor.execute("CREATE TABLE IF NOT EXISTS taste_out_plays (play_id INTEGER PRIMARY KEY)")
    cursor.execute(f"CREATE VIEW IF NOT EXISTS {VIEW} AS SELECT * FROM {TABLE} "
                   "WHERE id NOT IN (SELECT play_id FROM taste_out_plays)")


# ── reading ─────────────────────────────────────────────────────────────────

def plays_from(conn: Any) -> str:
    """what a reader of taste selects from: history without the plays left
    out. the plain table when there are none, or before the view exists"""
    try:
        if conn.execute("SELECT 1 FROM taste_out_plays LIMIT 1").fetchone():
            return VIEW
    except sqlite3.Error:
        pass
    return TABLE


def ids(conn: Any) -> Set[int]:
    """the plays left out, for a reader that needs the others and these"""
    try:
        return {int(r[0]) for r in conn.execute("SELECT play_id FROM taste_out_plays")}
    except sqlite3.Error:
        return set()


def items(database: Any, profile_id: Any) -> List[Dict[str, Any]]:
    """what this profile left out, newest first"""
    with database._get_connection() as conn:
        try:
            rows = conn.execute("SELECT id, kind, key, name, artist, created_at FROM taste_left_out "
                                "WHERE profile_id = ? ORDER BY id DESC", (int(profile_id or 1),)).fetchall()
        except sqlite3.Error:
            return []
    return [{"id": int(r[0]), "kind": r[1], "key": r[2], "name": r[3], "artist": r[4], "created_at": r[5]}
            for r in rows]


def fingerprint(database: Any, profile_id: Any) -> str:
    """changes when this profile's taste does by what is left out, for the
    caches of what was made from it"""
    from core.listening_scope import listening_owner
    with database._get_connection() as conn:
        rules = _rules(conn, listening_owner(database, profile_id))
    return json.dumps(sorted(rules)) if rules else ""


def artists(database: Any, profile_id: Any) -> Set[str]:
    """the names of the artists left out, folded"""
    from core.listening_scope import listening_owner
    with database._get_connection() as conn:
        return {key for kind, key in _rules(conn, listening_owner(database, profile_id)) if kind == "artist"}


# "your artists" that came from play counts, not from following somebody
_COUNTED = {"lastfm", "listenbrainz", "listening_history"}


def only_played(database: Any, conn: Any, profile_id: Any) -> List[int]:
    """the rows of Your Artists (liked_artists_pool) that are there for their
    plays alone, by an artist left out. one you follow somewhere stays"""
    from core.personalized.daily_mixes import _norm
    names = artists(database, profile_id)
    if not names:
        return []
    out = []
    for row_id, name, services in conn.execute(
            "SELECT id, artist_name, source_services FROM liked_artists_pool WHERE profile_id = ?",
            (int(profile_id or 1),)):
        try:
            came_from = set(json.loads(services or "[]"))
        except (TypeError, ValueError):
            continue
        if _norm(name) in names and came_from and came_from <= _COUNTED:
            out.append(int(row_id))
    return out


# ── what a play matches ─────────────────────────────────────────────────────

def context_of(context: Any) -> Optional[str]:
    """{"type": "playlist", "id": 12} -> "playlist:12". only the kinds a
    person can leave out; anything else isn't worth keeping"""
    from core.personalized.listening_privacy import playlist_of
    playlist = playlist_of(context)
    if playlist:
        return f"playlist:{playlist}"
    if isinstance(context, dict) and context.get("type") == "mix":
        # the player writes "on-repeat", discover "on_repeat"
        key = str(context.get("id") or "").strip().replace("_", "-")
        return f"mix:{key}" if 0 < len(key) <= 120 else None
    return None


def key_of(kind: str, name: Any, artist: Any = None, key: Any = None) -> Optional[str]:
    from core.personalized.daily_mixes import _norm, song_key
    if kind == "artist":
        return _norm(name) or None
    if kind == "track":
        return song_key(_first(artist), name) if _norm(name) and _norm(artist) else None
    if kind in ("playlist", "mix"):
        return (context_of({"type": kind, "id": key}) or ":").split(":", 1)[1] or None
    return None


def _first(credit: Any) -> str:
    """the artist a play is counted for, of "Drake feat. 21 Savage" """
    from core.matching.artist_credit import split_names
    names = split_names(str(credit or ""), conjunctions=False)
    return names[0] if names else str(credit or "")


def _rules(conn: Any, owner: int) -> Set[Tuple[str, str]]:
    """what is left out of a pile: by everyone who plays into it"""
    from core.listening_scope import SHARED_OWNER, _owns_pile_sql
    try:
        if not conn.execute("SELECT 1 FROM taste_left_out LIMIT 1").fetchone():
            return set()
        if int(owner) != SHARED_OWNER:
            rows = conn.execute("SELECT kind, key FROM taste_left_out WHERE profile_id = ?", (int(owner),))
        else:
            rows = conn.execute("SELECT kind, key FROM taste_left_out WHERE profile_id = ? OR profile_id IN "
                                f"(SELECT id FROM profiles WHERE NOT ({_owns_pile_sql(conn)}))", (SHARED_OWNER,))
        return {(r[0], r[1]) for r in rows}
    except sqlite3.Error as e:
        logger.debug("left out: rules of pile %s unreadable: %s", owner, e)
        return set()


def _is_artist(conn: Any, credit: Any) -> bool:
    """a credit that is one name here: "Earth, Wind & Fire" isn't a play of Earth"""
    from core.library2.importer import normalize_name
    try:
        return conn.execute("SELECT 1 FROM lib2_artists WHERE name_key = ? LIMIT 1",
                            (normalize_name(str(credit or "")),)).fetchone() is not None
    except sqlite3.Error:
        return False


def _matcher(conn: Any, rules: Set[Tuple[str, str]]) -> Callable[[Any, Any, Any], bool]:
    """(artist, title, context) -> left out. the same song is asked about
    over and over, so its answer is kept"""
    from core.personalized.daily_mixes import _norm, song_key
    by_song = any(kind in ("artist", "track") for kind, _key in rules)
    seen: Dict[Tuple[Any, Any], bool] = {}

    def song(artist: Any, title: Any) -> bool:
        said = seen.get((artist, title))
        if said is None:
            whole, first = _norm(artist), _norm(_first(artist))
            said = seen[(artist, title)] = (
                ("artist", whole) in rules or any(("track", song_key(n, title)) in rules for n in {whole, first})
                or (("artist", first) in rules and not _is_artist(conn, artist)))
        return said

    def out(artist: Any, title: Any, context: Any) -> bool:
        if context and tuple(str(context).split(":", 1)) in rules:
            return True
        return by_song and bool(artist) and song(artist, title)
    return out


# ── changing it ─────────────────────────────────────────────────────────────

def mark(conn: Any, owner: int, plays: Sequence[Tuple[int, Any, Any, Any]]) -> None:
    """list the new plays (id, artist, title, context) that match. part of
    the insert's own transaction"""
    rules = _rules(conn, owner) if plays else set()
    if rules:
        out = _matcher(conn, rules)
        conn.executemany("INSERT OR IGNORE INTO taste_out_plays (play_id) VALUES (?)",
                         [(int(i),) for i, artist, title, context in plays if out(artist, title, context)])


def again(database: Any, owner: int) -> int:
    """go through a pile once more, after what is left out changed or plays
    moved into it. how many of its plays are left out"""
    with database._get_connection() as conn:
        rules = _rules(conn, owner)
        top = int(conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {TABLE}").fetchone()[0])
        found: List[int] = []
        if rules:
            out = _matcher(conn, rules)
            found = [int(r[0]) for r in conn.execute(
                f"SELECT id, artist, title, context FROM {TABLE} WHERE profile_id = ? AND id <= ?", (int(owner), top))
                if out(r[1], r[2], r[3])]
        # read first: the write lock is only held for the writing
        had = {int(r[0]) for r in conn.execute(
            f"SELECT o.play_id FROM taste_out_plays o LEFT JOIN {TABLE} h ON h.id = o.play_id "
            "WHERE (h.profile_id = ? OR h.id IS NULL) AND o.play_id <= ?", (int(owner), top))}
        want = set(found)
        if want != had:
            conn.executemany("DELETE FROM taste_out_plays WHERE play_id = ?", [(i,) for i in had - want])
            conn.executemany("INSERT OR IGNORE INTO taste_out_plays (play_id) VALUES (?)",
                             [(i,) for i in want - had])
            conn.commit()
    return len(want)


def leave_out(database: Any, profile_id: Any, kind: str, name: Any, *, artist: Any = None,
              key: Any = None) -> Optional[Dict[str, Any]]:
    """{"id", "plays"}: how many plays that leaves out. None when it doesn't
    say what to leave out"""
    from core.listening_scope import listening_owner
    name = str(name or "").strip()[:300]
    made = key_of(kind, name, artist, key) if kind in KINDS and name else None
    if not made:
        return None
    pid = int(profile_id or 1)
    with database._get_connection() as conn:
        ensure_schema(conn.cursor())
        conn.execute("INSERT INTO taste_left_out (profile_id, kind, key, name, artist) VALUES (?, ?, ?, ?, ?) "
                     "ON CONFLICT (profile_id, kind, key) DO UPDATE SET name = excluded.name",
                     (pid, kind, made, name, str(artist or "").strip()[:300] or None))
        row = conn.execute("SELECT id FROM taste_left_out WHERE profile_id = ? AND kind = ? AND key = ?",
                           (pid, kind, made)).fetchone()
        conn.commit()
    owner = listening_owner(database, pid)
    again(database, owner)
    with database._get_connection() as conn:
        out = _matcher(conn, {(kind, made)})
        plays = sum(1 for r in conn.execute(
            f"SELECT h.artist, h.title, h.context FROM taste_out_plays o JOIN {TABLE} h ON h.id = o.play_id "
            "WHERE h.profile_id = ?", (owner,)) if out(r[0], r[1], r[2]))
    return {"id": int(row[0]), "plays": plays}


def put_back(database: Any, profile_id: Any, item_id: int) -> bool:
    from core.listening_scope import listening_owner
    pid = int(profile_id or 1)
    with database._get_connection() as conn:
        gone = conn.execute("DELETE FROM taste_left_out WHERE id = ? AND profile_id = ?", (int(item_id), pid)).rowcount
        conn.commit()
    if gone:
        again(database, listening_owner(database, pid))
    return bool(gone)


__all__ = ["KINDS", "again", "artists", "context_of", "ensure_schema", "fingerprint", "ids", "items", "key_of",
           "leave_out", "mark", "only_played", "plays_from", "put_back"]

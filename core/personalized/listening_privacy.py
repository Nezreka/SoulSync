"""who may see your listening, and a private session that keeps plays out.

share listening: off for everyone until they turn it on, existing profiles
included. a blend ("You + Them") only exists when both piles share, and a
pile shares only when every profile that plays into it said yes: the shared
pile (owner 1) holds the plays of every profile without an account of its
own, so one yes can't speak for the others (core.listening_scope).

the For You shelf asks once ("asked" remembers the answer, yes or no).

show what i play is a second yes, off until it's given: people here can open
what you've played most and lately as playlists (core/player/people.py). a
blend never shows whose plays are whose, this does, so one doesn't imply the
other. the same rule for a pile several people play into.

private session: while it's on, the web player's plays aren't recorded at all,
so they never reach taste, blends, mixes, stats or a scrobble. it turns itself
off after PRIVATE_SESSION_HOURS so a forgotten switch doesn't eat a month of
history.

a playlist can do the same for itself ("don't count plays from this
playlist", mirrored_playlists.private_plays): a play that says it came from
one is kept out the same way (private_context). verification plays from
quarantine or unverified review are kept out the same way so checking whether
a downloaded file is the right song never pollutes stats or scrobbles.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

from utils.logging_config import get_logger

logger = get_logger("personalized.listening_privacy")

PRIVATE_SESSION_HOURS = 6

COLUMNS = (
    ("share_listening", "INTEGER DEFAULT 0"),
    ("share_listening_asked", "INTEGER DEFAULT 0"),
    ("private_session_until", "TEXT DEFAULT NULL"),
    ("share_plays", "INTEGER DEFAULT 0"),
)


def ensure_schema(cursor) -> None:
    """add the columns; every existing profile starts not sharing"""
    try:
        cols = {r[1] for r in cursor.execute("PRAGMA table_info(profiles)").fetchall()}
    except sqlite3.Error:
        return
    if not cols:
        return
    for col, decl in COLUMNS:
        if col not in cols:
            try:
                cursor.execute(f"ALTER TABLE profiles ADD COLUMN {col} {decl}")
            except sqlite3.OperationalError:
                pass  # added by a parallel boot


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _stamp(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _pid(profile_id: Any) -> Optional[int]:
    try:
        return int(profile_id)
    except (TypeError, ValueError):
        return None


def _cols(conn) -> Set[str]:
    return {r[1] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()}


def get_privacy(database, profile_id: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    """{share_listening, asked, share_plays, private_session, private_until} for one profile"""
    out = {"share_listening": False, "asked": False, "share_plays": False,
           "private_session": False, "private_until": None}
    pid = _pid(profile_id)
    if pid is None:
        return out
    conn = database._get_connection()
    try:
        cols = _cols(conn)
        if "share_listening" not in cols:
            return out
        shows = "share_plays" if "share_plays" in cols else "0"
        row = conn.execute(
            f"SELECT share_listening, share_listening_asked, private_session_until, {shows} "
            "FROM profiles WHERE id = ?", (pid,)).fetchone()
    finally:
        conn.close()
    if not row:
        return out
    until = row[2] or None
    live = bool(until and until > _stamp(now or _now()))
    out.update(share_listening=bool(row[0]), asked=bool(row[1]), share_plays=bool(row[3]),
               private_session=live, private_until=until if live else None)
    return out


def _update(database, profile_id: Any, sql: str, args: List[Any]) -> bool:
    pid = _pid(profile_id)
    if pid is None:
        return False
    conn = database._get_connection()
    try:
        ensure_schema(conn.cursor())
        cur = conn.execute(f"UPDATE profiles SET {sql} WHERE id = ?", [*args, pid])
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def set_share_listening(database, profile_id: Any, on: bool) -> bool:
    """turning it on or off also counts as having answered the ask"""
    return _update(database, profile_id,
                   "share_listening = ?, share_listening_asked = 1", [1 if on else 0])


def set_share_plays(database, profile_id: Any, on: bool) -> bool:
    return _update(database, profile_id, "share_plays = ?", [1 if on else 0])


def mark_asked(database, profile_id: Any) -> bool:
    """"not now": stop asking, change nothing else"""
    return _update(database, profile_id, "share_listening_asked = 1", [])


def set_private_session(database, profile_id: Any, on: bool,
                        now: Optional[datetime] = None) -> Optional[str]:
    """start or end a private session. returns when it ends, None when off"""
    until = _stamp((now or _now()) + timedelta(hours=PRIVATE_SESSION_HOURS)) if on else None
    _update(database, profile_id, "private_session_until = ?", [until])
    return until


def in_private_session(database, profile_id: Any, now: Optional[datetime] = None, *,
                       unsure: bool = False) -> bool:
    """``unsure``: the answer when it can't be told. False records the play as
    before this existed; what others get to see says True"""
    # the Guest records nothing: always private
    from core.guest import is_guest
    if is_guest(profile_id, database):
        return True
    try:
        return bool(get_privacy(database, profile_id, now)["private_session"])
    except Exception as e:  # noqa: BLE001 - can't tell
        logger.debug("private session lookup failed for %s: %s", profile_id, e)
        return unsure


def playlist_of(context: Any) -> Optional[int]:
    """the playlist a play says it came from: {"playlist_id": 12}, or the
    {"type": "playlist", "id": 12} the player queues carry. None otherwise."""
    if not isinstance(context, dict):
        return None
    raw = context.get("playlist_id")
    if raw is None and str(context.get("type") or "") == "playlist":
        raw = context.get("id")
    if isinstance(raw, bool):
        return None
    pid = _pid(raw)
    return pid if pid and pid > 0 else None


NON_COUNTING_CONTEXT_TYPES = frozenset({"quarantine", "review"})


def private_context(database, profile_id: Any, context: Any) -> bool:
    """a play that must stay out of listening history, stats and scrobbles:
    - a quarantine or review playback (checking whether a downloaded file is
      the right song), or
    - a play started from a playlist set to "don't count plays from this
      playlist" (a sleep or a kids playlist).

    only a playlist this profile can open counts (its own, or one shared with
    it), so a made-up id can't be used to ask about someone else's. can't
    tell: the play counts, as before the switch existed."""
    if isinstance(context, dict):
        ctx_type = str(context.get("type") or "").strip().lower()
        if ctx_type in NON_COUNTING_CONTEXT_TYPES:
            return True
    playlist_id = playlist_of(context)
    if playlist_id is None:
        return False
    try:
        conn = database._get_connection()
        try:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(mirrored_playlists)").fetchall()}
            if "private_plays" not in cols:
                return False
            row = conn.execute("SELECT private_plays, profile_id FROM mirrored_playlists WHERE id = ?",
                               (playlist_id,)).fetchone()
            if not row or not row[0]:
                return False
            me = _pid(profile_id) or 1
            if (_pid(row[1]) or 1) == me:
                return True
            member = conn.execute(
                "SELECT 1 FROM playlist_members WHERE playlist_id = ? AND profile_id = ?",
                (playlist_id, me)).fetchone()
            return bool(member)
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.debug("playlist privacy lookup failed for %s: %s", playlist_id, e)
        return False


def sharing_piles(database) -> Set[int]:
    """the listening piles another profile may blend with: every profile that
    plays into the pile (turned-off ones aside) has share listening on"""
    return _piles_that_said_yes(database, "share_listening")


def showing_piles(database) -> Set[int]:
    """the piles whose plays another profile may look at (show what i play)"""
    return _piles_that_said_yes(database, "share_plays")


def _piles_that_said_yes(database, switch: str) -> Set[int]:
    from core.listening_scope import SHARED_OWNER, _owns_pile_sql
    conn = database._get_connection()
    try:
        cols = _cols(conn)
        if switch not in cols:
            return set()
        disabled = "COALESCE(disabled, 0)" if "disabled" in cols else "0"
        rows = conn.execute(
            f"SELECT id, COALESCE({switch}, 0), {disabled}, "
            f"CASE WHEN ({_owns_pile_sql(conn)}) THEN 1 ELSE 0 END FROM profiles").fetchall()
    finally:
        conn.close()
    verdict: Dict[int, bool] = {}
    for pid, share, off, owns in rows:
        pid = int(pid)
        pile = pid if (owns or pid == SHARED_OWNER) else SHARED_OWNER
        if off and pid != SHARED_OWNER:
            continue
        verdict[pile] = verdict.get(pile, True) and bool(share)
    return {pile for pile, ok in verdict.items() if ok}


def global_shelf_piles(database) -> List[int]:
    """the piles an install-wide shelf (seasonal rewind) may read: the shared
    pile, as it always did, plus own piles whose people share listening"""
    from core.listening_scope import SHARED_OWNER
    try:
        piles = sharing_piles(database)
    except Exception as e:  # noqa: BLE001 - can't tell: the shared pile only
        logger.debug("sharing piles lookup failed: %s", e)
        piles = set()
    return sorted({SHARED_OWNER} | piles)


__all__ = [
    "PRIVATE_SESSION_HOURS", "ensure_schema", "get_privacy", "set_share_listening",
    "set_share_plays", "showing_piles",
    "mark_asked", "set_private_session", "in_private_session", "sharing_piles",
    "global_shelf_piles",
]

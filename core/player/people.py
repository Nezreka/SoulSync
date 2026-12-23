"""what people on this server play, for the ones who chose to show it.

two playlists for each of them, on everyone else's player: what they've played
most in the last 30 days, and what they heard lately, in order. they open,
play, shuffle, download and get saved as a playlist like any other.

"show what i play" is its own switch, off until a person turns it on: share
listening only says yes to a blend, which mixes two people's plays and never
shows whose is whose. like it, a pile several people play into shows only when
every one of them said yes (core/personalized/listening_privacy.py), and a
private session's plays were never recorded.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from utils.logging_config import get_logger

logger = get_logger("player.people")

DAYS = 30
SONGS = 50
FEWEST = 5
KEY_RE = re.compile(r"^person-(\d+)(-lately)?$")


def piles(db: Any, profile_id: int) -> List[int]:
    """whose plays this profile may look at: not its own"""
    from core.listening_scope import listening_owner
    from core.personalized.listening_privacy import showing_piles
    return sorted(showing_piles(db) - {listening_owner(db, profile_id)})


def _rows(conn, pile: int, *, lately: bool, days: int = DAYS, limit: int = SONGS) -> List[Dict[str, Any]]:
    from core.listening_scope import owner_clause
    order = "last DESC" if lately else "plays DESC, last DESC"
    rows = conn.execute(
        f"""SELECT h.title, h.artist, h.album, h.lib2_track_id, h.plays, h.last, t.album_id
              FROM (SELECT title, artist, album, MAX(lib2_track_id) AS lib2_track_id, COUNT(*) AS plays,
                           MAX(played_at) AS last
                      FROM listening_history
                     WHERE {owner_clause(pile)} AND played_at >= datetime('now', ?)
                       AND title IS NOT NULL AND title != '' AND artist IS NOT NULL AND artist != ''
                     GROUP BY LOWER(title), LOWER(artist)) h
              LEFT JOIN lib2_tracks t ON t.id = h.lib2_track_id
             ORDER BY {order} LIMIT ?""", (f"-{int(days)} days", int(limit))).fetchall()
    return [{"track_name": r[0], "artist_name": r[1], "album_name": r[2] or "", "lib2_track_id": r[3],
             "album_id": r[6], "owned": r[3] is not None, "plays": r[4], "played_at": r[5]} for r in rows]


def _mostly(rows: Sequence[Dict[str, Any]], blocked: Any) -> str:
    """"Mostly Low, Burial and Grouper", off the plays behind the playlist"""
    plays: Dict[str, List[Any]] = {}
    for r in rows:
        if not blocked.blocks_work(r):
            plays.setdefault(r["artist_name"].lower(), [r["artist_name"], 0])[1] += r["plays"]
    names = [n for n, _ in sorted(plays.values(), key=lambda x: -x[1])[:3]]
    if not names:
        return ""
    return "Mostly " + (names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}")


def playlists(db: Any, profile_id: int, only: Optional[str] = None) -> List[Tuple[str, str, str, List[Dict[str, Any]]]]:
    """(key, name, blurb, songs) for everyone who shows what they play. a
    person who hardly played anything lately has none"""
    from core.discovery.blocked import BlockedArtists
    want = KEY_RE.match(only) if only else None
    if only and not want:
        return []
    them = [p for p in piles(db, profile_id) if want is None or p == int(want.group(1))]
    if not them:
        return []
    blocked = BlockedArtists.load(db, int(profile_id))
    out = []
    conn = db._get_connection()
    try:
        names = {int(r[0]): r[1] for r in conn.execute("SELECT id, name FROM profiles").fetchall()}
        for pile in them:
            name = names.get(pile) or "Someone"
            most = _rows(conn, pile, lately=False)
            if len(most) < FEWEST:
                continue
            blocked.prime(r["artist_name"] for r in most)
            key = f"person-{pile}"
            if only in (None, key):
                out.append((key, f"What {name} plays", _mostly(most, blocked) or f"The last {DAYS} days", most))
            if only in (None, f"{key}-lately"):
                out.append((f"{key}-lately", f"{name} lately", f"What {name} heard last, newest first",
                            _rows(conn, pile, lately=True)))
    finally:
        conn.close()
    return out


__all__ = ["DAYS", "KEY_RE", "piles", "playlists"]

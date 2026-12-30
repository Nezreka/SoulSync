"""playlists followed on someone else's soulsync server, by the link they gave
out (core/player/share_links.py). the asking is core/player/follow_origin.py.

two kinds, the link's own two:
* mirror: a mirrored playlist here with the source ``shared``. it's read
  through core/playlists/sources/shared.py like any other source's, so the
  daily refresh, matching, downloads and the card's "deleted there" are the
  ones every mirror has.
* stream: nothing is kept. the list is read when it's looked at and a song
  plays from there, by that server's own id for it.

a follow only goes when the person lets it go. a link that has ended, or that
another server has claimed, says so and stays.
the link is a password for the other server, so it's kept encrypted.
"""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any, Dict, List, Mapping, Optional

from core.player import follow_origin as O
from utils.logging_config import get_logger

logger = get_logger("player.playlist_follows")

SOURCE = "shared"
STATES = ("ok", O.UNREACHABLE, O.CLAIMED, O.CLOCK, O.GONE)
UNREADABLE = "unreadable"       # the link can't be decrypted: the database came back without its key


# ── kept ─────────────────────────────────────────────────────────────────

def ensure_tables(cursor) -> None:
    cursor.execute("CREATE TABLE IF NOT EXISTS playlist_follows ("
                   "id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER NOT NULL, "
                   "origin TEXT NOT NULL, token_sealed TEXT NOT NULL, mode TEXT NOT NULL, "
                   "name TEXT NOT NULL DEFAULT '', source TEXT, origin_fingerprint TEXT, "
                   "claimed INTEGER NOT NULL DEFAULT 0, playlist_id INTEGER, follow_key TEXT NOT NULL, "
                   "state TEXT NOT NULL DEFAULT 'ok', track_count INTEGER NOT NULL DEFAULT 0, "
                   "last_synced_at REAL, created_at REAL NOT NULL)")
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_playlist_follows_key "
                   "ON playlist_follows (profile_id, follow_key)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_playlist_follows_link ON playlist_follows (follow_key)")


_COLUMNS = ("id", "profile_id", "origin", "token_sealed", "mode", "name", "source", "origin_fingerprint",
            "claimed", "playlist_id", "follow_key", "state", "track_count", "last_synced_at", "created_at")
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM playlist_follows"  # noqa: S608 - literals


def _rows(db, tail: str, args: tuple = ()) -> List[Dict[str, Any]]:
    with db._get_connection() as conn:
        return [dict(zip(_COLUMNS, tuple(r), strict=True)) for r in conn.execute(f"{_SELECT} {tail}", args).fetchall()]


def get(db, follow_id: int, profile_id: int) -> Optional[Dict[str, Any]]:
    rows = _rows(db, "WHERE id = ? AND profile_id = ?", (int(follow_id), int(profile_id)))
    return rows[0] if rows else None


def for_profile(db, profile_id: int) -> List[Dict[str, Any]]:
    return _rows(db, "WHERE profile_id = ? ORDER BY id", (int(profile_id),))


def by_key(db, profile_id: int, follow_key: str) -> Optional[Dict[str, Any]]:
    rows = _rows(db, "WHERE profile_id = ? AND follow_key = ?", (int(profile_id), follow_key))
    return rows[0] if rows else None


def by_link(db, follow_key: str) -> List[Dict[str, Any]]:
    """everybody's here who follows this link"""
    return _rows(db, "WHERE follow_key = ? ORDER BY id", (str(follow_key),))


def add(db, profile_id: int, *, origin: str, token: str, found: Mapping[str, Any], claimed: bool) -> Dict[str, Any]:
    """``found``: what the link said (follow_origin.read_list). adding the same
    link again is the follow there already is, up to date"""
    now, key = time.time(), O.link_key(origin, token)
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO playlist_follows (profile_id, origin, token_sealed, mode, name, source, origin_fingerprint, "
            "claimed, follow_key, track_count, last_synced_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (profile_id, follow_key) DO UPDATE SET token_sealed = excluded.token_sealed",
            (int(profile_id), origin, _seal(token), found["mode"], found["name"], found["source"], found["server"],
             1 if claimed else 0, key, len(found["songs"]), now, now))
        if claimed:
            # the claim is this server's, whoever here follows it
            conn.execute("UPDATE playlist_follows SET claimed = 1 WHERE follow_key = ?", (key,))
        conn.commit()
    _heard(db, key, "ok", found)
    return by_key(db, profile_id, key)


def set_playlist(db, follow_id: int, playlist_id: int) -> None:
    with db._get_connection() as conn:
        conn.execute("UPDATE playlist_follows SET playlist_id = ? WHERE id = ?", (int(playlist_id), int(follow_id)))
        conn.commit()


def _heard(db, follow_key: str, state: str, found: Optional[Mapping[str, Any]] = None) -> None:
    """what the link said last, for everyone here who follows it"""
    with db._get_connection() as conn:
        if found is None:
            conn.execute("UPDATE playlist_follows SET state = ? WHERE follow_key = ?", (state, follow_key))
        else:
            conn.execute("UPDATE playlist_follows SET state = ?, name = ?, source = ?, origin_fingerprint = ?, "
                         "track_count = ?, last_synced_at = ? WHERE follow_key = ?",
                         (state, found["name"], found["source"], found["server"], len(found["songs"]), time.time(),
                          follow_key))
        conn.commit()
    if found is not None:
        from core.player import shared_covers
        shared_covers.changed(follow_key, found.get("cover"))


def remove(db, follow: Mapping[str, Any]) -> None:
    """let it go. a mirror's playlist stays with its songs and matches, as one
    of your own: there's nothing left to refresh it from"""
    with db._get_connection() as conn:
        if follow["playlist_id"]:
            conn.execute("UPDATE mirrored_playlists SET source = 'soulsync', source_playlist_id = ?, "
                         "source_problem = NULL WHERE id = ? AND source = ? AND profile_id = ?",
                         (uuid.uuid4().hex, int(follow["playlist_id"]), SOURCE, int(follow["profile_id"])))
        conn.execute("DELETE FROM playlist_follows WHERE id = ?", (int(follow["id"]),))
        conn.commit()
    _forget_visit(str(follow["follow_key"]))


def playlist_deleted(cursor, playlist_id: int) -> None:
    """its playlist was deleted here, so the follow has nothing to keep up"""
    cursor.execute("DELETE FROM playlist_follows WHERE playlist_id = ?", (int(playlist_id),))


# ── the link, encrypted ──────────────────────────────────────────────────

def _config():
    from core.settings import config_manager
    return config_manager


def _seal(token: str) -> str:
    sealed = _config()._encrypt_value(token)
    if not sealed or not str(sealed).startswith("gAAAAA"):
        raise RuntimeError("the link could not be encrypted")
    return str(sealed)


def _token(follow: Mapping[str, Any]) -> str:
    raw = follow.get("token_sealed")
    value = _config()._decrypt_value(raw) if raw else None
    if not isinstance(value, str) or not value or value == raw:
        raise O.NotRead(UNREADABLE)
    return value


def may_ask_home(db, profile_id: int) -> bool:
    """an admin may follow a server on their own network"""
    from core.profile_context import is_admin_profile
    return is_admin_profile(profile_id, database=db)


# ── reading it ───────────────────────────────────────────────────────────

def read(db, follow: Mapping[str, Any], identity) -> Dict[str, Any]:
    """the playlist as it stands there. ``identity``: () -> this server's own,
    only asked for when it has claimed the link. raises follow_origin.NotRead,
    and either way the follow knows how it went"""
    try:
        token = _token(follow)
        found = O.read_list(str(follow["origin"]), token, identity=identity() if follow["claimed"] else None,
                            home=may_ask_home(db, follow["profile_id"]))
    except O.NotRead as e:
        _heard(db, follow["follow_key"], e.why if e.why in STATES else O.UNREACHABLE)
        raise
    _heard(db, follow["follow_key"], "ok", found)
    return found


def read_mirror(db, follow_key: str, identity) -> Optional[Dict[str, Any]]:
    """a mirror's list for a refresh, by the key its playlist is kept under.
    None: there's no follow behind it any more"""
    rows = _rows(db, "WHERE follow_key = ? AND mode = 'mirror' ORDER BY claimed DESC, id LIMIT 1", (str(follow_key),))
    return read(db, rows[0], identity) if rows else None


# ── playing from it ──────────────────────────────────────────────────────

class _Visit:
    """a stream link opened for a day, and the songs looked up in it"""

    def __init__(self, key: str, until: float):
        self.key, self.until = key, until
        self.songs: Dict[str, Dict[str, Any]] = {}


_visits: Dict[str, _Visit] = {}
_visits_lock = threading.Lock()
_SONGS_KEPT = 500


def _forget_visit(follow_key: str) -> None:
    with _visits_lock:
        _visits.pop(follow_key, None)


def _visit(follow: Mapping[str, Any], home: bool) -> _Visit:
    key = str(follow["follow_key"])
    with _visits_lock:
        for old in [k for k, v in _visits.items() if time.time() > v.until - 60]:
            del _visits[old]
        kept = _visits.get(key)
    if kept is not None:
        return kept
    made = _Visit(*O.open_visit(str(follow["origin"]), _token(follow), home=home))
    with _visits_lock:
        return _visits.setdefault(key, made)


def song(db, follow: Mapping[str, Any], song_id: str) -> Optional[Dict[str, Any]]:
    """{path, mime, duration, loudness} of one song, or None when it isn't in
    the playlist any more. raises follow_origin.NotRead"""
    home = may_ask_home(db, follow["profile_id"])
    for again in (False, True):
        visit = _visit(follow, home)
        kept = visit.songs.get(song_id)
        if kept is None:
            kept = O.find_song(str(follow["origin"]), visit.key, song_id, home=home)
        if kept is not None:
            if len(visit.songs) >= _SONGS_KEPT:
                visit.songs.clear()
            visit.songs[song_id] = kept
            return kept
        if not again:
            _forget_visit(str(follow["follow_key"]))    # the visit may be over there: once with a new one
    return None


def sound(db, follow: Mapping[str, Any], song_id: str, range_header: Optional[str]):
    """(the other server's answer with the song's bytes, what kind of sound), or
    None when the song isn't there. close the answer"""
    home = may_ask_home(db, follow["profile_id"])
    for again in (False, True):
        found = song(db, follow, song_id)
        if found is None:
            return None
        resp = O.sound(str(follow["origin"]), found["path"], range_header, home=home)
        if resp.status_code in (200, 206, 416):
            return resp, found["mime"]
        resp.close()
        if again or resp.status_code not in (401, 403, 404, 410):
            raise O.NotRead(O.UNREACHABLE, f"HTTP {resp.status_code} for the sound")
        _forget_visit(str(follow["follow_key"]))        # its address has run out
    return None


__all__ = ["SOURCE", "STATES", "UNREADABLE", "ensure_tables", "get", "for_profile", "by_key", "by_link", "add", "set_playlist",
           "remove", "playlist_deleted", "may_ask_home", "read", "read_mirror", "song", "sound"]

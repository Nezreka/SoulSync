"""Personal libraries on a shared file pool (#2652).

In shared library mode every profile reads one library. A profile set to
``personal`` sees only the tracks that are its own, while the files stay one
pool on disk (a song two people want is stored once):

  * what it acquired: downloads it asked for (track_downloads.profile_id);
  * what it likes: its Liked Songs and Subsonic stars (a starred album
    brings its tracks);
  * what is in its playlists: its own and mirrored ones, and shared
    playlists it is a member of;
  * what it played in the last ``played_days`` days.

The set lives in ``personal_library_tracks`` and is rebuilt on a schedule
and when the setting changes. A track that stops qualifying stays for
``grace_days`` before it leaves. Visibility only: no file, no row of the
library is touched.

How it reaches every read: ``core.library_scope`` hands a personal profile
a :class:`PersonalScope`, which equals ``'shared'`` (so everything that
decides on the shared library behaves as before) and makes the ownership
predicate (``core.library2.sql_util.owner_clause``) also require the track
to be in the profile's set. The web player, the Subsonic API and the mixes
all read the library through that predicate.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Set

from utils.logging_config import get_logger

logger = get_logger("library.personal")

SETTINGS_KEY = "personal_library"
TABLE = "personal_library_tracks"
DEFAULTS = {"profiles": {}, "played_days": 90, "grace_days": 14}

_cache: Dict[str, Any] = {"at": 0.0, "conf": None}
_lock = threading.Lock()
_TTL = 30.0


class PersonalScope(str):
    """the shared library, seen through one profile's personal set. equal to
    'shared' everywhere a decision is made on the shared library; its str()
    names the profile so a cache keyed by the scope keeps profiles apart."""

    def __new__(cls, profile_id: int):
        obj = super().__new__(cls, "shared")
        obj.profile_id = int(profile_id)
        return obj

    def __str__(self) -> str:
        return f"personal:{self.profile_id}"

    __repr__ = __str__

    def __hash__(self) -> int:
        return hash(("personal", self.profile_id))

    def __reduce__(self):
        # pickle and copy rebuild it from the profile, not from 'shared'
        return (PersonalScope, (self.profile_id,))


def normalize(raw: Any) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    out = {"profiles": {}, "played_days": DEFAULTS["played_days"], "grace_days": DEFAULTS["grace_days"]}
    for pid, mode in (raw.get("profiles") or {}).items():
        try:
            if mode == "personal" and int(pid) > 1:
                out["profiles"][str(int(pid))] = "personal"
        except (TypeError, ValueError):
            continue
    for key, lo, hi in (("played_days", 0, 3650), ("grace_days", 0, 365)):
        try:
            out[key] = max(lo, min(hi, int(raw.get(key, out[key]))))
        except (TypeError, ValueError):
            pass
    return out


def load(db) -> Dict[str, Any]:
    try:
        return normalize(json.loads(db.get_metadata(SETTINGS_KEY) or "{}"))
    except (TypeError, ValueError):
        return normalize({})


def save(db, changes: Dict[str, Any]) -> Dict[str, Any]:
    conf = load(db)
    if isinstance(changes.get("profiles"), dict):
        profiles = dict(conf["profiles"])
        for pid, mode in changes["profiles"].items():
            if mode == "personal":
                profiles[str(pid)] = "personal"
            else:
                profiles.pop(str(pid), None)
        conf["profiles"] = profiles
    for key in ("played_days", "grace_days"):
        if key in changes:
            conf[key] = changes[key]
    conf = normalize(conf)
    # the ownership predicate names the table: it exists before anyone is
    # personal, or every library read of that profile would fail
    with db._get_connection() as conn:
        ensure_table(conn)
        conn.commit()
    db.set_metadata(SETTINGS_KEY, json.dumps(conf))
    forget()
    try:
        from core.library_scope import invalidate_library_scope_cache
        invalidate_library_scope_cache()
    except Exception:  # noqa: BLE001 - the cache times out on its own
        logger.debug("scope cache not cleared", exc_info=True)
    return conf


def forget() -> None:
    with _lock:
        _cache.update(at=0.0, conf=None)


def _conf() -> Dict[str, Any]:
    with _lock:
        if _cache["conf"] is not None and time.monotonic() - _cache["at"] < _TTL:
            return _cache["conf"]
    try:
        from database.music_database import get_database
        conf = load(get_database())
    except Exception:  # noqa: BLE001 - no database: nobody is personal
        conf = normalize({})
    with _lock:
        _cache.update(at=time.monotonic(), conf=conf)
    return conf


def is_personal(profile_id: Optional[int]) -> bool:
    """is this profile set to see only its own tracks"""
    if not profile_id or int(profile_id) <= 1:
        return False
    return _conf()["profiles"].get(str(int(profile_id))) == "personal"


def ensure_table(conn) -> None:
    conn.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} ("
                 "profile_id INTEGER NOT NULL, track_id INTEGER NOT NULL, reasons TEXT, "
                 "first_seen TEXT, last_seen TEXT, PRIMARY KEY (profile_id, track_id))")


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _ids(rows: Iterable[Any]) -> Set[int]:
    out: Set[int] = set()
    for r in rows:
        try:
            if r[0] is not None:
                out.add(int(r[0]))
        except (TypeError, ValueError):
            continue
    return out


def _has_column(conn, table: str, column: str) -> bool:
    try:
        return column in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    except Exception:  # noqa: BLE001 - no table: no column
        return False


def gather(db, profile_id: int, *, now: Optional[datetime] = None) -> Dict[int, Set[str]]:
    """track id -> why it is this profile's (acquired, liked, playlist, played)"""
    pid = int(profile_id)
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    conf = load(db)
    found: Dict[int, Set[str]] = {}

    def add(ids: Iterable[int], why: str) -> None:
        for t in ids:
            found.setdefault(int(t), set()).add(why)

    with db._get_connection() as conn:
        # acquired: the downloads it asked for (recorded since #2652)
        if _has_column(conn, "track_downloads", "profile_id"):
            add(_ids(conn.execute(
                "SELECT CAST(track_id AS INTEGER) FROM track_downloads "
                "WHERE profile_id = ? AND track_id_kind = 'lib2' AND track_id IS NOT NULL", (pid,))), "acquired")
        # liked and starred (subsonic): a starred album brings its tracks
        try:
            add(_ids(conn.execute(
                "SELECT item_id FROM subsonic_stars WHERE profile_id = ? AND kind = 'tr'", (pid,))), "liked")
            add(_ids(conn.execute(
                "SELECT t.id FROM subsonic_stars s JOIN lib2_tracks t ON t.album_id = s.item_id "
                "WHERE s.profile_id = ? AND s.kind = 'al'", (pid,))), "liked")
        except Exception:  # noqa: BLE001 - no subsonic tables yet
            logger.debug("no subsonic stars to read", exc_info=True)
        # played lately
        days = int(conf["played_days"])
        if days > 0:
            add(_ids(conn.execute(
                "SELECT DISTINCT lib2_track_id FROM listening_history WHERE profile_id = ? "
                "AND lib2_track_id IS NOT NULL AND played_at >= ?",
                (pid, _iso(now - timedelta(days=days))))), "played")
        # its playlists (liked songs is one), and the shared ones it is in
        lists = [r[0] for r in conn.execute("SELECT id FROM mirrored_playlists WHERE profile_id = ?", (pid,))]
        try:
            lists += [r[0] for r in conn.execute(
                "SELECT playlist_id FROM playlist_members WHERE profile_id = ?", (pid,))]
        except Exception:  # noqa: BLE001 - no shared playlists table
            logger.debug("no shared playlist members to read", exc_info=True)
        rows: List[Dict[str, Any]] = []
        for lid in dict.fromkeys(lists):
            rows += [dict(r) for r in conn.execute(
                "SELECT track_name, artist_name, album_name, extra_data FROM mirrored_playlist_tracks "
                "WHERE playlist_id = ?", (lid,))]
        if rows:
            add(_playlist_track_ids(db, conn, rows), "playlist")
    return found


def _playlist_track_ids(db, conn, rows: List[Dict[str, Any]]) -> Set[int]:
    """the library tracks playlist rows are, the way the player matches them"""
    from core.subsonic.library import Library, stamped_tracks
    ids = stamped_tracks(conn, rows)
    todo = [n for n, t in enumerate(ids) if t is None]
    if todo:
        lib = Library(conn, db_key=str(getattr(db, "database_path", id(db))), scope="shared",
                      hide_explicit=False)
        try:
            found = lib.find_tracks([(rows[n].get("track_name") or "", rows[n].get("artist_name") or "",
                                      rows[n].get("album_name") or "") for n in todo])
        except Exception:  # noqa: BLE001 - unmatched songs never sink the set
            logger.debug("personal library: matching playlist songs failed", exc_info=True)
            found = [None] * len(todo)
        for n, t in zip(todo, found, strict=True):
            ids[n] = t
    return {int(t) for t in ids if t}


def rebuild(db, profile_id: int, *, now: Optional[datetime] = None) -> Dict[str, int]:
    """rebuild one profile's set: what qualifies now is stamped seen; what
    stopped qualifying leaves after the grace days. {tracks, added, removed}"""
    pid = int(profile_id)
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    conf = load(db)
    found = gather(db, pid, now=now)
    stamp = _iso(now)
    with db._get_connection() as conn:
        ensure_table(conn)
        before = {r[0] for r in conn.execute(f"SELECT track_id FROM {TABLE} WHERE profile_id = ?", (pid,))}
        for tid, why in found.items():
            conn.execute(
                f"INSERT INTO {TABLE} (profile_id, track_id, reasons, first_seen, last_seen) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(profile_id, track_id) DO UPDATE SET "
                "reasons = excluded.reasons, last_seen = excluded.last_seen",
                (pid, tid, ",".join(sorted(why)), stamp, stamp))
        cutoff = _iso(now - timedelta(days=int(conf["grace_days"])))
        gone = conn.execute(f"DELETE FROM {TABLE} WHERE profile_id = ? AND last_seen < ?", (pid, cutoff)).rowcount
        conn.commit()
    added = len(set(found) - before)
    logger.info("personal library for profile %s: %d tracks (%d new, %d gone)", pid, len(found), added, gone)
    return {"tracks": len(found), "added": added, "removed": int(gone or 0)}


def rebuild_all(db) -> Dict[str, Any]:
    out = {}
    for pid in load(db)["profiles"]:
        try:
            out[pid] = rebuild(db, int(pid))
        except Exception:  # noqa: BLE001 - one profile never stops the rest
            logger.exception("personal library rebuild for profile %s failed", pid)
    return out


def track_ids(db, profile_id: int) -> List[int]:
    with db._get_connection() as conn:
        ensure_table(conn)
        return [r[0] for r in conn.execute(
            f"SELECT track_id FROM {TABLE} WHERE profile_id = ? ORDER BY track_id", (int(profile_id),))]


def membership_sql(profile_id: int, track_column: str) -> str:
    """the predicate half: the track is in the profile's set"""
    return (f" AND {track_column} IN (SELECT track_id FROM {TABLE} "
            f"WHERE profile_id = {int(profile_id)})")


# ── keeping the sets fresh ────────────────────────────────────────────────

STALE_AFTER_S = 6 * 3600.0
_built: Dict[int, float] = {}
_running: Set[int] = set()


def rebuild_soon(profile_id: int, *, force: bool = False) -> bool:
    """rebuild a profile's set on a thread of its own when it is older than
    a few hours (or forced). the profile reads its last set meanwhile.
    True when a rebuild started"""
    pid = int(profile_id)
    with _lock:
        if pid in _running:
            return False
        if not force and time.monotonic() - _built.get(pid, -1e12) < STALE_AFTER_S:
            return False
        _running.add(pid)

    def run():
        try:
            from database.music_database import get_database
            rebuild(get_database(), pid)
        except Exception:  # noqa: BLE001 - the next read tries again
            logger.exception("personal library rebuild for profile %s failed", pid)
        finally:
            with _lock:
                _running.discard(pid)
                _built[pid] = time.monotonic()

    threading.Thread(target=run, name=f"personal-library-{pid}", daemon=True).start()
    return True


def summary(db, profile_id: int) -> Dict[str, Any]:
    """{mode, tracks, by_reason} for the people editor"""
    pid = int(profile_id)
    counts: Dict[str, int] = {}
    total = 0
    with db._get_connection() as conn:
        ensure_table(conn)
        for (reasons,) in conn.execute(f"SELECT reasons FROM {TABLE} WHERE profile_id = ?", (pid,)):
            total += 1
            for r in str(reasons or "").split(","):
                if r:
                    counts[r] = counts.get(r, 0) + 1
    conf = load(db)
    return {"mode": conf["profiles"].get(str(pid), "all"), "tracks": total, "by_reason": counts,
            "played_days": conf["played_days"], "grace_days": conf["grace_days"]}

"""the Guest profile: for people the admin hasn't made a profile for yet.

one built-in profile, marked ``profiles.is_guest``. it is turned on or off
(``disabled``), never deleted. it plays and records nothing: no progress,
watched marks, listening history, scrobbles or recommendations learning. it
asks for nothing, edits nothing and has no pin or password.

made once at startup. it starts on when signing in isn't required and off
when it is, so an install behind a reverse proxy isn't opened to anyone with
the address. every guard keys on the one flag, so no other profile changes.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Optional

from utils.logging_config import get_logger

logger = get_logger("guest")

GUEST_NAME = "Guest"
GUEST_COLOR = "#64748b"
_MARKER = "guest_profile_v1"

# what a guest can't do, on top of the adult template (all libraries)
GUEST_OFF = {
    "movies.get": "none", "tv.get": "none", "anime.get": "none", "music.get": "none", "books.get": "none",
    "podcasts.get": "none",
    "chat.use": False, "automations.personal": False, "account.connect": False,
    "account.own_library": False, "share.links": False, "share.files": False, "music.playlist_sync": False, "music.import": False,
    "music.watchlist": False, "music.wishlist": False, "music.downloads": False,
    "music.sample_studio": False, "music.plugins": False, "video.watchlist": False, "video.wishlist": False,
    "video.downloads": False,
}

# ── is this the guest ──────────────────────────────────────────────────────

_lock = threading.Lock()
_cache: dict = {"ids": None, "at": 0.0}
_TTL = 30.0


def _db():
    from database.music_database import get_database
    return get_database()


def guest_ids(db: Any = None, *, fresh: bool = False) -> frozenset:
    """the guest profile's id (a set, so an empty one reads as "no guest")"""
    now = time.monotonic()
    with _lock:
        if not fresh and _cache["ids"] is not None and now - _cache["at"] < _TTL:
            return _cache["ids"]
    ids: frozenset = frozenset()
    try:
        conn = (db or _db())._get_connection()
        try:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(profiles)")}
            if "is_guest" in cols:
                ids = frozenset(int(r[0]) for r in conn.execute("SELECT id FROM profiles WHERE is_guest = 1"))
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001 - unknown reads as no guest, as before this existed
        logger.debug("guest lookup failed: %s", e)
        with _lock:
            return _cache["ids"] or frozenset()
    with _lock:
        _cache.update(ids=ids, at=now)
    return ids


def forget() -> None:
    with _lock:
        _cache.update(ids=None, at=0.0)


def is_guest(profile_id: Any, db: Any = None) -> bool:
    try:
        pid = int(profile_id)
    except (TypeError, ValueError):
        return False
    # below zero: a friend's server (core/friends/sharing.py). it plays and
    # records nothing, like the guest
    return pid < 0 or pid in guest_ids(db)


def guest_profile_id(db: Any = None) -> Optional[int]:
    ids = guest_ids(db)
    return min(ids) if ids else None


# ── schema + the one-time make ────────────────────────────────────────────

def ensure_column(cursor) -> None:
    cols = {r[1] for r in cursor.execute("PRAGMA table_info(profiles)").fetchall()}
    if cols and "is_guest" not in cols:
        cursor.execute("ALTER TABLE profiles ADD COLUMN is_guest INTEGER DEFAULT 0")


def _free_name(conn) -> str:
    taken = {str(r[0]).strip().lower() for r in conn.execute("SELECT name FROM profiles")}
    for name in (GUEST_NAME, "Guests", "Visitor", "Guest profile"):
        if name.lower() not in taken:
            return name
    n = 2
    while f"{GUEST_NAME} {n}".lower() in taken:
        n += 1
    return f"{GUEST_NAME} {n}"


def ensure_guest(db: Any, *, login_required: bool) -> Optional[int]:
    """make the guest once. later starts leave it alone (the admin's on/off
    and limits stand). returns its id."""
    conn = db._get_connection()
    try:
        ensure_column(conn.cursor())
        conn.commit()
        row = conn.execute("SELECT id FROM profiles WHERE is_guest = 1 ORDER BY id LIMIT 1").fetchone()
        if row:
            return int(row[0])
        done = conn.execute("SELECT value FROM metadata WHERE key = ?", (_MARKER,)).fetchone()
        if done:
            return None  # made once before and its row is gone: don't bring it back
        name = _free_name(conn)
    finally:
        conn.close()
    pid = db.create_profile(name, avatar_color=GUEST_COLOR, is_admin=False, can_download=False,
                            allowed_sides="both")
    if not pid:
        logger.warning("guest profile not made")
        return None
    conn = db._get_connection()
    try:
        conn.execute("UPDATE profiles SET is_guest = 1, disabled = ? WHERE id = ?",
                     (1 if login_required else 0, pid))
        conn.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES (?, '1')", (_MARKER,))
        conn.commit()
    finally:
        conn.close()
    forget()
    try:
        from core import permission_store as store
        tpl = next((t for t in db.list_permission_templates() if t.get("slug") == "adult"), None)
        if tpl:
            store.change_profile(db, db.get_profile(pid), {"template_id": tpl["id"], "set": dict(GUEST_OFF)})
    except Exception as e:  # noqa: BLE001 - the columns it was made with (no downloads) still hold
        logger.warning("guest permissions not placed: %s", e)
    logger.info("Made the %s profile (%s)", name, "off: signing in is required" if login_required else "on")
    return pid


# ── following sign-in ─────────────────────────────────────────────────────

def follow_login_mode(db: Any, *, before: bool, after: bool) -> dict:
    """sign-in just changed. turning it on turns the guest off with it, so the
    address isn't open to anyone (the admin can turn it back on for a
    "continue as guest" button). turning it off offers the guest back.
    returns what the settings save answers: {} or {'guest_turned_off': name}
    or {'guest_offer': {'id', 'name'}}"""
    if bool(before) == bool(after):
        return {}
    pid = guest_profile_id(db)
    if pid is None:
        return {}
    prof = db.get_profile(pid) or {}
    name = prof.get("name") or GUEST_NAME
    if after:
        if prof.get("disabled"):
            return {}
        if not db.update_profile(pid, disabled=1):
            logger.warning("guest not turned off with sign-in")
            return {}
        # anyone in as the guest right now is signed out, same as a turned-off profile
        db.bump_profile_session_epoch(pid)
        from core.security.session_epoch import forget as _forget_epoch
        _forget_epoch(pid)
        logger.info("Sign-in turned on: %s turned off", name)
        return {"guest_turned_off": name}
    if prof.get("disabled"):
        return {"guest_offer": {"id": pid, "name": name}}
    return {}


# ── what a guest may write ────────────────────────────────────────────────

# writes a guest makes while playing. everything else that changes something
# is refused (or, for the record-keeping ones below, answered and dropped)
_PLAY_WRITES = (
    "/api/player/presence", "/api/player/progress/lookup", "/api/player/cast-token",
    "/api/player/hls/", "/api/live/tune/", "/api/live/leave/", "/api/live/heartbeat/",
    "/api/player/parties/", "/api/devices/me/", "/api/devices/local/lookup",
    "/api/devices/reachability", "/api/profiles/select", "/api/profiles/logout",
    "/api/profiles/verify-launch-pin", "/api/auth/",
    "/api/library/log-play",
    # in a listening party by link: that link's own gate has the short list
    "/api/shared/party/",
)
# kept for nobody: said yes to, saved nowhere, so a player doesn't show an error
_DROPPED = (
    "/api/player/progress", "/api/player/progress/finish", "/api/player/watched",
    "/api/player/subtitle-delay/", "/api/player/track-pick/", "/api/player/settings", "/api/player/home-layout",
    "/api/player/page-layout/", "/api/player/notifications/read",
)

_PARTY_OK = ("/join", "/leave")


def write_verdict(method: str, path: str) -> Optional[str]:
    """for a guest's request: None (go ahead), "drop" (answer ok, save
    nothing) or "refuse" """
    if method in ("GET", "HEAD", "OPTIONS"):
        return None
    if path.startswith("/api/player/notes/"):
        return "refuse"  # no comments or marks from a guest
    if path.startswith("/api/player/parties/"):
        return None if path.endswith(_PARTY_OK) else "refuse"
    for p in _DROPPED:
        if path == p or (p.endswith("/") and path.startswith(p)):
            return "drop"
    for p in _PLAY_WRITES:
        if path == p or (p.endswith("/") and path.startswith(p)):
            return None
    return "refuse"


__all__ = ["GUEST_NAME", "GUEST_OFF", "ensure_column", "ensure_guest", "follow_login_mode", "forget",
           "guest_ids", "guest_profile_id", "is_guest", "write_verdict"]

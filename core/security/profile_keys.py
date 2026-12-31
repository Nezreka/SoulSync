"""per-profile api keys.

a key a profile makes for itself (a script, a home dashboard), that acts as
that profile and never as anyone more. separate from the admin keys in
Settings > API keys (``sk_``, api/auth.py), which keep working exactly as
before.

- shown once, only its sha-256 is stored (table ``profile_api_keys``; its
  ``profile_id`` column means deleting the profile deletes its keys)
- starts with ``spk_`` and is only read from a header (``X-API-Key`` or
  ``Authorization: Bearer``), never ``?api_key=``: a key in a url ends up
  in logs
- one of four scopes:
    read      look around as the profile: GET on the routes paired apps use
    playback  read, plus playing: progress, queue, favorites, playlists
    requests  playback, plus asking for things (subject to the profile's
              own request rights and limits, like in the app)
    admin     everything, as that admin. only an admin can make one
- never above the profile: the scope has to be one the profile could hold
  when the key is made AND on every request. a member made a non-admin, a
  profile turned off or deleted, or one that lost "use the apps", and the
  key stops at once. the routes still check the profile's own permissions
  on top
- non-admin keys get the routes paired apps get (core/connect/device_access
  marks, deny by default). /api/v1 was built for admin keys and acts for any
  profile, so of that they only get V1_OWN: their own wishlist and watchlist,
  and the searches that find what to add. they never reach music apps (/rest)
  or the device routes
- members only make keys when the admin turns that on
  (``security.profile_api_keys``, off by default). admins always can
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from utils.behind import write_behind
from utils.logging_config import get_logger

logger = get_logger("security.profile_keys")

PREFIX = "spk_"
READ = "read"
PLAYBACK = "playback"
REQUESTS = "requests"
ADMIN = "admin"
SCOPES = (READ, PLAYBACK, REQUESTS, ADMIN)
SETTING_MEMBERS = "security.profile_api_keys"
MAX_PER_PROFILE = 20
LABEL_MAX = 80
TOUCH_EVERY = 15 * 60

_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})

# routes a paired app may call that ask for something. a playback key
# can't; a requests key can. tests/test_profile_api_keys.py holds every
# device route whose path says request or wish to being listed here or in
# NOT_ASKS, so a new one can't slip into playback unnoticed
ASKS = frozenset({
    ("POST", "/api/video/requests"),
    ("POST", "/api/player/music/request-track"),
    ("POST", "/api/hear/wishlist"),
})
# device routes that look like asking but aren't: offline wishes put
# things you can already play on your own device
NOT_ASKS = frozenset({
    ("POST", "/api/player/offline/wishes"),
    ("GET", "/api/player/offline/wishes"),
    ("GET", "/api/video/requests/options"),
    ("POST", "/api/social/friends/request"),     # a friend, not a song
})

# never for a profile key, whatever its scope (except admin, which goes
# everywhere an admin key from settings would not: see the module doc)
NEVER_PREFIXES = ("/rest", "/api/devices/", "/api/v1/", "/mcp", "/lidarr/", "/api/seerr",
                  "/api/social/messages")     # what friends write to each other

# the /api/v1 routes a member's key may use (#3064): the least scope, and the
# permission the web asks for the same thing. a route listed here has to read
# its profile with api.helpers.parse_profile_id, which answers with the key's
# own; tests/test_profile_keys_v1.py tries each one with two members' lists
V1_OWN = {
    ("GET", "/api/v1/wishlist"): (READ, "music.access"),
    ("GET", "/api/v1/watchlist"): (READ, "music.access"),
    # lookups, though they're a POST
    ("POST", "/api/v1/search/tracks"): (READ, "music.access"),
    ("POST", "/api/v1/search/albums"): (READ, "music.access"),
    ("POST", "/api/v1/search/artists"): (READ, "music.access"),
    ("POST", "/api/v1/wishlist"): (REQUESTS, "music.access"),
    ("DELETE", "/api/v1/wishlist/<track_id>"): (REQUESTS, "music.access"),
    ("POST", "/api/v1/watchlist"): (REQUESTS, "music.watchlist"),
    ("PATCH", "/api/v1/watchlist/<artist_id>"): (REQUESTS, "music.watchlist"),
    ("DELETE", "/api/v1/watchlist/<artist_id>"): (REQUESTS, "music.watchlist"),
}

_REQUEST_PERMS = ("music.get", "movies.get", "tv.get", "anime.get", "books.get", "podcasts.get")

_touched: Dict[str, float] = {}
_touch_lock = threading.Lock()


def ensure_tables(cursor) -> None:
    """the table, idempotent. called from the music database's migrations"""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS profile_api_keys (
            id TEXT PRIMARY KEY,
            profile_id INTEGER NOT NULL,
            label TEXT,
            key_hash TEXT NOT NULL UNIQUE,
            key_prefix TEXT,
            scope TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_used_at TIMESTAMP
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_profile_api_keys_profile ON profile_api_keys (profile_id)")


def hash_key(raw: str) -> str:
    return hashlib.sha256((raw or "").encode("utf-8")).hexdigest()


def looks_like_key(value: str) -> bool:
    return bool(value) and value.startswith(PREFIX) and len(value) <= 128


def request_key(headers) -> str:
    """the profile key a request carries in a header, or "". the query
    string is never read for these"""
    scheme, _, rest = (headers.get("Authorization") or "").partition(" ")
    rest = rest.strip()
    if scheme.lower() == "bearer" and looks_like_key(rest):
        return rest
    value = (headers.get("X-API-Key") or "").strip()
    return value if looks_like_key(value) else ""


def query_key(args) -> bool:
    """a profile key sent as ?api_key=. refused, not ignored, so the caller
    finds out instead of getting the anonymous answer"""
    return looks_like_key((args.get("api_key") or "").strip())


# -- what a profile may hold --

def _usable(profile: Optional[Dict[str, Any]]) -> bool:
    if not profile:
        return False
    if profile.get("is_guest"):
        return False
    if profile.get("disabled") and not profile.get("is_admin"):
        return False
    return True


def scopes_for(db, profile: Optional[Dict[str, Any]]) -> List[str]:
    """the scopes this profile may hold right now. fails closed"""
    if not _usable(profile):
        return []
    from core.permissions import is_admin_row
    if is_admin_row(profile):
        return list(SCOPES)
    from core.connect import device_tokens as T
    from core.connect.pick import may_use
    try:
        if not may_use(db, profile, T.KIND_PLAYER):
            return []
        from core import permission_store
        from core.permissions import CATALOGUE, can
        ctx = permission_store.context_for(db, profile.get("id"))
        asks = any(can(ctx, p) for p in _REQUEST_PERMS if p in CATALOGUE)
    except Exception as e:  # noqa: BLE001
        logger.warning("profile keys: no permissions for profile %s: %s", (profile or {}).get("id"), e)
        return []
    return [READ, PLAYBACK] + ([REQUESTS] if asks else [])


def may_make_keys(profile: Optional[Dict[str, Any]], config_get) -> Tuple[bool, str]:
    """(may this profile make keys at all, why not)"""
    if not _usable(profile):
        return False, "This profile can't have API keys."
    from core.permissions import is_admin_row
    if is_admin_row(profile):
        return True, ""
    try:
        on = bool(config_get(SETTING_MEMBERS, False))
    except Exception:  # noqa: BLE001 - unreadable is off
        on = False
    if not on:
        return False, "Your admin hasn't turned on API keys for members."
    return True, ""


# -- the store --

def public_view(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": row.get("id"), "label": row.get("label") or "", "key_prefix": row.get("key_prefix") or "",
            "scope": row.get("scope"), "created_at": row.get("created_at"),
            "last_used_at": row.get("last_used_at")}


def create(db, profile_id: int, label: str, scope: str) -> Tuple[str, Dict[str, Any]]:
    """(raw key, row). the caller has checked the scope is allowed"""
    if scope not in SCOPES:
        raise ValueError("scope must be one of: " + ", ".join(SCOPES))
    raw = PREFIX + secrets.token_urlsafe(32)
    row = {"id": str(uuid.uuid4()), "profile_id": int(profile_id),
           "label": str(label or "").strip()[:LABEL_MAX], "key_hash": hash_key(raw),
           "key_prefix": raw[:12], "scope": scope}
    with db._get_connection() as conn:
        cur = conn.cursor()
        ensure_tables(cur)
        count = cur.execute("SELECT COUNT(*) FROM profile_api_keys WHERE profile_id = ?",
                            (int(profile_id),)).fetchone()[0]
        if count >= MAX_PER_PROFILE:
            raise OverflowError(f"A profile can have {MAX_PER_PROFILE} keys. Revoke one first.")
        cur.execute("INSERT INTO profile_api_keys (id, profile_id, label, key_hash, key_prefix, scope) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (row["id"], row["profile_id"], row["label"], row["key_hash"], row["key_prefix"], scope))
        got = cur.execute("SELECT created_at FROM profile_api_keys WHERE id = ?", (row["id"],)).fetchone()
        conn.commit()
    row["created_at"] = got[0] if got else None
    row["last_used_at"] = None
    return raw, row


def list_for(db, profile_id: int) -> List[Dict[str, Any]]:
    with db._get_connection() as conn:
        cur = conn.cursor()
        ensure_tables(cur)
        rows = cur.execute("SELECT id, profile_id, label, key_prefix, scope, created_at, last_used_at "
                           "FROM profile_api_keys WHERE profile_id = ? ORDER BY created_at, id",
                           (int(profile_id),)).fetchall()
    return [public_view(dict(r)) for r in rows]


def revoke(db, profile_id: int, key_id: str) -> bool:
    """drop one of this profile's keys. another profile's id is no match"""
    with db._get_connection() as conn:
        cur = conn.cursor()
        ensure_tables(cur)
        cur.execute("DELETE FROM profile_api_keys WHERE id = ? AND profile_id = ?", (str(key_id), int(profile_id)))
        conn.commit()
        return cur.rowcount > 0


def find(db, raw: str) -> Optional[Dict[str, Any]]:
    """the row for a raw key, or None. raises on a read error"""
    if not looks_like_key(raw):
        return None
    wanted = hash_key(raw)
    with db._get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'profile_api_keys'")
        if not cur.fetchone():
            return None
        row = cur.execute("SELECT id, profile_id, label, key_hash, key_prefix, scope, created_at, last_used_at "
                          "FROM profile_api_keys WHERE key_hash = ?", (wanted,)).fetchone()
    if not row:
        return None
    row = dict(row)
    # the lookup was by hash; compare again in constant time anyway
    if not hmac.compare_digest(str(row.get("key_hash") or "").encode(), wanted.encode()):
        return None
    return row


def touch(db, key_id: str, *, now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    with _touch_lock:
        if now - _touched.get(key_id, 0.0) < TOUCH_EVERY:
            return
        _touched[key_id] = now

    def note():
        with db._get_connection() as conn:
            conn.execute("UPDATE profile_api_keys SET last_used_at = CURRENT_TIMESTAMP WHERE id = ?", (key_id,))
            conn.commit()

    write_behind(("profile key", key_id), note)


# -- the gate --

OK = "ok"


def is_ask(method: str, rule: str) -> bool:
    return ((method or "").upper(), rule or "") in ASKS


def v1_own(method: str, rule: str) -> Optional[Tuple[str, str]]:
    """(least scope, permission) of a v1 route a member's key may use, or None"""
    method = (method or "").upper()
    return V1_OWN.get(("GET" if method == "HEAD" else method, rule or ""))


def decide(row: Optional[Dict[str, Any]], profile: Optional[Dict[str, Any]], allowed: List[str],
           access: Optional[str], method: str, path: str, rule: str) -> Tuple[Any, Optional[str], Optional[str]]:
    """may this key make this request? ``allowed`` is scopes_for(profile)
    right now, ``access`` the route's device mark (PICK/PLAYBACK/None)."""
    from core.connect.device_access import PLAYBACK as DEVICE_PLAYBACK
    if row is None:
        return 401, "api_key_invalid", "This API key isn't valid."
    if not _usable(profile):
        return 401, "api_key_invalid", "This API key's profile can't sign in any more."
    scope = row.get("scope")
    if scope not in SCOPES:
        # a scope this code doesn't know gets nothing
        return 403, "api_key_scope", "This API key can't do that."
    if scope not in allowed:
        return 403, "api_key_above_profile", "This API key asks for more than its profile is allowed now."
    if scope == ADMIN:
        return OK, None, None
    own = v1_own(method, rule)
    if own is not None:
        # SCOPES goes from the least to the most
        if SCOPES.index(scope) >= SCOPES.index(own[0]):
            return OK, None, None
        return 403, "api_key_scope", "This API key can only look. Make one with the requests scope to change your lists."
    path = path or ""
    for prefix in NEVER_PREFIXES:
        if path == prefix.rstrip("/") or path.startswith(prefix):
            return 403, "api_key_scope", "This API key can't do that. Use an admin key from Settings."
    if access != DEVICE_PLAYBACK:
        return 403, "api_key_scope", "This API key can't do that."
    method = (method or "GET").upper()
    if scope == READ:
        if method in _SAFE:
            return OK, None, None
        return 403, "api_key_scope", "This API key is read only."
    if scope == PLAYBACK and is_ask(method, rule):
        return 403, "api_key_scope", "This API key can't ask for things. Make one with the requests scope."
    return OK, None, None


def names_another_profile(headers, args, profile_id) -> bool:
    """an X-Profile-Id header or ?profile_id that isn't the key's own"""
    for raw in (headers.get("X-Profile-Id"), args.get("profile_id")):
        if raw in (None, ""):
            continue
        try:
            if int(str(raw).strip()) != int(profile_id):
                return True
        except (TypeError, ValueError):
            return True
    return False


def _reset_for_tests() -> None:
    with _touch_lock:
        _touched.clear()


__all__ = ["PREFIX", "READ", "PLAYBACK", "REQUESTS", "ADMIN", "SCOPES", "SETTING_MEMBERS", "ASKS", "NOT_ASKS",
           "ensure_tables", "hash_key", "looks_like_key", "request_key", "query_key", "scopes_for",
           "may_make_keys", "public_view", "create", "list_for", "revoke", "find", "touch", "decide",
           "V1_OWN", "v1_own",
           "names_another_profile", "OK"]

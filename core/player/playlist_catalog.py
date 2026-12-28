"""publishing a playlist link to the MetaSync catalog (Phase 3).

a maker may publish one of their standing playlist links to the shared
catalog other SoulSync servers search. SoulSync never talks to a pool
itself: every catalog ask goes to the local MetaSync node, with the
node's local key, and the node does the pool calls.

publishing is an intent kept here (``playlist_catalog``). the push to
the node is best-effort: a node that can't be reached leaves the intent
standing with ``last_error`` saying what happened. the one hard failure
is no MetaSync at all (no node address): then nothing is recorded,
because there is nowhere a catalog could come from.

taking a playlist out is a promise: a row that's off but still has a
``last_error`` may still be listed somewhere, and is asked for again
every day until it's gone. a link that ended (or fell) takes its listing
with it for good: the next link is somebody's own to hand out, and goes
in the catalog only when its maker says so again.

the share URL a publish carries is rebuilt from the link's sealed
token (core/player/share_links.py seals playlist tokens for exactly
this). a link made before sealing has none: publishing it asks its
maker to turn it once, which seals a fresh token.
"""

from __future__ import annotations

import hashlib
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

from core.player import share_links as SL
from utils.logging_config import get_logger

logger = get_logger("player.playlist_catalog")

TIMEOUT = 10.0
# link changes (publish/unpublish) run inside a person's request, so
# they get a short leash; a search is the asker's own wait and keeps 10s,
# and so does the switch itself
WRITE_TIMEOUT = 3.0
# the daily pass keeps nobody waiting: (to find the node, to hear from it)
REFRESH_TIMEOUT = (3.0, 60.0)

# node error codes a person would not understand, said in words instead;
# unknown codes are kept as-is
ERROR_WORDS = {
    "no_pool_configured": "the catalog pool is not set up on the MetaSync node yet",
    "metasync_not_configured": "MetaSync isn't set up on this server yet",
    "node_unreachable": "MetaSync didn't answer",
    "no_catalog": "the catalog takes a newer MetaSync than this one",
}


def _err(answer: Dict[str, Any]) -> str:
    """the node's failure as last_error should store it"""
    code = str(answer.get("error") or "node_unreachable")
    # the node hands a pool's refusal on whole, address and body
    refused = re.search(r"failed: HTTP (\d+)", code)
    if refused:
        return f"the catalog refused it ({refused[1]})"
    return ERROR_WORDS.get(code, code[:200])


LEGACY_WORDS = ("This link was made before catalog publishing existed. "
                "Turn it for a new link once (Settings, Shared links, New link), then publish again.")
NOT_CONFIGURED = "metasync_not_configured"
NO_CATALOG = "no_catalog"
TAKING_DOWN = "it's being taken out"


def ensure_tables(cursor) -> None:
    cursor.execute("CREATE TABLE IF NOT EXISTS playlist_catalog ("
                   "id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER NOT NULL, "
                   "playlist_id INTEGER NOT NULL, entry_key TEXT UNIQUE, "
                   "published INTEGER NOT NULL DEFAULT 0, share_url TEXT, "
                   "last_published_at REAL, last_error TEXT, "
                   "created_at REAL NOT NULL, updated_at REAL NOT NULL, "
                   "UNIQUE(profile_id, playlist_id))")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_playlist_catalog_playlist "
                   "ON playlist_catalog (profile_id, playlist_id)")


def entry_key(profile_id: int, playlist_id: int) -> str:
    return hashlib.sha256(f"playlist:{int(profile_id)}:{int(playlist_id)}".encode("utf-8")).hexdigest()


# ── config / node ────────────────────────────────────────────────────────

def _get(config: Any, key: str, default: Any = None) -> Any:
    """config_manager (an object with .get) or a plain callable, either way"""
    if config is None:
        return default
    if callable(config):
        return config(key, default)
    getter = getattr(config, "get", None)
    return getter(key, default) if callable(getter) else default


def _node(config: Any) -> Tuple[str, str]:
    return (str(_get(config, "metasync.node_url", "") or "").strip().rstrip("/"),
            str(_get(config, "metasync.local_api_key", "") or "").strip())


def configured(config: Any) -> bool:
    return bool(_node(config)[0])


def _call(config: Any, method: str, path: str, *, timeout: Any = TIMEOUT,
          **kw: Any) -> Tuple[bool, Dict[str, Any]]:
    """one ask of the node: (ok, its answer). never raises"""
    node_url, local_key = _node(config)
    if not node_url:
        return False, {"error": NOT_CONFIGURED}
    try:
        resp = requests.request(method, f"{node_url}{path}",
                                headers={"Authorization": f"Bearer {local_key}",
                                         "Accept": "application/json"},
                                timeout=timeout, **kw)
    except requests.RequestException as e:
        return False, {"error": "node_unreachable", "message": str(e)}
    try:
        parsed = resp.json()
    except ValueError:
        # a node from before the catalog has no such address and answers with
        # a page: 404, or 400 for a post. one that has it always says json
        if resp.status_code in (400, 404):
            return False, {"error": NO_CATALOG}
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {"value": parsed}
    if resp.status_code != 200:
        return False, parsed if parsed.get("error") else {"error": f"http_{resp.status_code}"}
    return True, parsed


def publish_entry(config: Any, payload: Dict[str, Any], *,
                  timeout: Any = WRITE_TIMEOUT) -> Tuple[bool, Dict[str, Any]]:
    return _call(config, "POST", "/local/catalog/publish", json=payload, timeout=timeout)


def unpublish_entry(config: Any, key: str, *, timeout: Any = WRITE_TIMEOUT) -> Tuple[bool, Dict[str, Any]]:
    return _call(config, "POST", "/local/catalog/unpublish", json={"entry_key": key}, timeout=timeout)


def search_catalog(config: Any, q: str, limit: int, offset: int) -> Tuple[bool, Dict[str, Any]]:
    return _call(config, "GET", "/local/catalog/search",
                 params={"q": q or "", "limit": int(limit), "offset": int(offset)})


# ── the intent rows ──────────────────────────────────────────────────────

_COLUMNS = ("id", "profile_id", "playlist_id", "entry_key", "published", "share_url",
            "last_published_at", "last_error", "created_at", "updated_at")
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM playlist_catalog"  # noqa: S608 - literals


def _rows(db, tail: str, args: tuple = ()) -> List[Dict[str, Any]]:
    # a db too busy to answer is not an empty one: whoever asked says so
    with db._get_connection() as conn:
        return [dict(zip(_COLUMNS, tuple(r), strict=True))
                for r in conn.execute(f"{_SELECT} {tail}", args).fetchall()]


def for_playlist(db, profile_id: int, playlist_id: int) -> Optional[Dict[str, Any]]:
    rows = _rows(db, "WHERE profile_id = ? AND playlist_id = ?", (int(profile_id), int(playlist_id)))
    return rows[0] if rows else None


def state_of(db, profile_id: int, playlist_id: int) -> Dict[str, Any]:
    # no share_url here: the stored URL carries the sealed share token,
    # and this state rides in list views other profiles may see. the
    # column stays for rebuilding the URL inside this module only
    row = for_playlist(db, profile_id, playlist_id)
    if row is None:
        return {"published": False, "last_error": None}
    return {"published": bool(row["published"]), "last_error": row["last_error"]}


def _save(db, profile_id: int, playlist_id: int, *, published: bool,
          share_url: Optional[str], last_error: Optional[str],
          published_at: Optional[float] = None) -> Dict[str, Any]:
    now = time.time()
    key = entry_key(profile_id, playlist_id)
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO playlist_catalog (profile_id, playlist_id, entry_key, published, share_url, "
            "last_published_at, last_error, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(profile_id, playlist_id) DO UPDATE SET published = excluded.published, "
            "share_url = excluded.share_url, last_error = excluded.last_error, "
            "last_published_at = COALESCE(excluded.last_published_at, playlist_catalog.last_published_at), "
            "updated_at = excluded.updated_at",
            (int(profile_id), int(playlist_id), key, 1 if published else 0, share_url,
             published_at, last_error, now, now))
        conn.commit()
    return state_of(db, profile_id, playlist_id)


# ── payload ──────────────────────────────────────────────────────────────

def _live_link(db, profile_id: int, playlist_id: int) -> Optional[Dict[str, Any]]:
    for row in SL.listed(db, int(profile_id)):
        if (SL.is_playlist(row) and int(row["ref_id"]) == int(playlist_id)
                and row["ended_at"] is None):
            return row
    return None


# what the catalog takes (MetaSync, src/sin/logic.ts). it turns the whole
# list away for one song it won't have, and lists from YouTube are full of
# songs with no artist
MOST_SONGS = 5000
LONGEST_SONG_MS = 86_400_000


def _cut(value: Any, most: int) -> str:
    """at most this long, counted the way the catalog counts (an emoji is two)"""
    return str(value or "").strip().encode("utf-16-le", "ignore")[:2 * most].decode("utf-16-le", "ignore").strip()


def build_payload(db, row: Dict[str, Any], share_url: str) -> Dict[str, Any]:
    """the publish body for one standing link, from its live metadata"""
    # for_server: on current dev the track ids (the mbid among them) are
    # only carried on the server-facing form of the metadata
    meta = SL.playlist_metadata(db, row, for_server=True)
    tracks = []
    for t in meta.get("tracks") or []:
        title = _cut(t.get("title"), 512)
        if not title:
            continue
        track: Dict[str, Any] = {"title": title, "artist": _cut(t.get("artist"), 512) or "Unknown artist",
                                 "album": _cut(t.get("album"), 512),
                                 "duration_ms": min(max(0, int(t.get("duration_ms") or 0)), LONGEST_SONG_MS)}
        mbid = str((t.get("ids") or {}).get("musicbrainz_id") or "")
        if 0 < len(mbid) <= 64:
            track["mbid"] = mbid
        tracks.append(track)
        if len(tracks) >= MOST_SONGS:
            break
    try:
        profile = db.get_profile(int(row["profile_id"])) or {}
        owner = str(profile.get("name") or "")
    except Exception:  # noqa: BLE001
        owner = ""
    server = ""
    try:
        from core.player import setup as player_setup
        server = str(player_setup.get(db).get("server_name") or "")
    except Exception:  # noqa: BLE001 - a name is decoration on the entry
        server = ""
    return {"entry_key": entry_key(int(row["profile_id"]), int(row["ref_id"])),
            "name": _cut(meta.get("name"), 200) or "Untitled playlist",
            "description": _cut(meta.get("description"), 2000),
            "owner_name": _cut(owner, 120) or "Someone", "server_name": _cut(server, 120) or "SoulSync",
            "mode": row.get("mode"), "tracks": tracks, "share_url": share_url}


def public_address(db, config: Any) -> Optional[str]:
    """this server's address as the world has it, None when it has none. a
    link made at home carries the home network's, and that's no use to
    anyone out there and nobody's business"""
    try:
        from core.connect import rendezvous as RV
        from core.connect.addresses import configured as addresses
        own = addresses(lambda key, default=None: _get(config, key, default))["remote_url"] or ""
        if own.startswith("https://"):
            return own.rstrip("/")
        return RV.public_address(lambda: db, config) or None
    except Exception:  # noqa: BLE001 - not known is said as not known
        logger.debug("this server's address isn't known", exc_info=True)
        return None


def _share_url(row: Dict[str, Any], origin: Optional[str],
               stored: Optional[str]) -> Optional[str]:
    token = SL.token_of(None, row)
    if not token:
        return None
    if origin:
        return f"{str(origin).rstrip('/')}/share/{token}"
    if stored and "/share/" in stored:
        return f"{stored.rsplit('/share/', 1)[0]}/share/{token}"
    return None


# ── publishing ───────────────────────────────────────────────────────────

class CatalogError(Exception):
    """words a person can be told, and the error name to tell them with"""

    def __init__(self, code: str, words: str):
        super().__init__(words)
        self.code, self.words = code, words


def set_published(db, config_manager: Any, profile_id: int, playlist_id: int, on: bool,
                  *, origin: Optional[str] = None) -> Dict[str, Any]:
    """record the intent and push it to the node, best-effort.

    returns the catalog state {published, last_error}.
    raises CatalogError when turning on has no MetaSync to go through, no
    live link (or only a legacy, unsealed one), or no address outside.
    turning off always takes"""
    prior = for_playlist(db, profile_id, playlist_id)
    if not on:
        if prior is None:
            return state_of(db, profile_id, playlist_id)
        return _take_down(db, config_manager, profile_id, playlist_id, timeout=TIMEOUT)
    if not configured(config_manager):
        raise CatalogError(NOT_CONFIGURED,
                           "MetaSync isn't set up on this server yet. An admin can connect it "
                           "in Settings, under Connections, MetaSync.")
    row = _live_link(db, profile_id, playlist_id)
    if row is None:
        raise CatalogError("no_live_link", "Make a share link for this playlist first, then publish it.")
    if SL.token_of(None, row) is None:
        raise CatalogError("legacy_link", LEGACY_WORDS)
    share_url = _share_url(row, origin or public_address(db, config_manager), None)
    if not share_url:
        raise CatalogError("no_origin", "This server can't be reached from outside yet, so nobody could follow it. "
                                        "An admin can set that up in Settings, under Devices.")
    payload = build_payload(db, row, share_url)
    ok, answer = publish_entry(config_manager, payload, timeout=TIMEOUT)
    return _save(db, profile_id, playlist_id, published=True, share_url=share_url,
                 last_error=None if ok else _err(answer),
                 published_at=time.time() if ok else None)


def _take_down(db, config_manager: Any, profile_id: int, playlist_id: int, *,
               timeout: Any = WRITE_TIMEOUT) -> Dict[str, Any]:
    """out of the catalog, and it stays wanted out: what can't be taken
    down now is tried again every day (refresh_published)"""
    prior = for_playlist(db, profile_id, playlist_id)
    # written down first: a push on its way sees it and takes itself back.
    # the stored URL goes with the listing: it carries the token
    _save(db, profile_id, playlist_id, published=False, share_url=None, last_error=TAKING_DOWN)
    ok, answer = unpublish_entry(config_manager, entry_key(profile_id, playlist_id), timeout=timeout)
    # a node without a catalog can't have put it in one
    never_in = answer.get("error") == NO_CATALOG and not (prior or {}).get("last_published_at")
    if not ok and not never_in:
        return _save(db, profile_id, playlist_id, published=False, share_url=None, last_error=_err(answer))
    with db._get_connection() as conn:
        conn.execute("DELETE FROM playlist_catalog WHERE profile_id = ? AND playlist_id = ? AND published = 0",
                     (int(profile_id), int(playlist_id)))
        conn.commit()
    return state_of(db, profile_id, playlist_id)


def profile_deleted(cursor, profile_id: int) -> None:
    """its playlists leave the catalog too, at the next daily pass: a row
    that went with its person could never be taken down"""
    cursor.execute("UPDATE playlist_catalog SET published = 0, share_url = NULL, last_error = ? WHERE profile_id = ?",
                   (TAKING_DOWN, int(profile_id)))


def sync_playlist(db, config_manager: Any, profile_id: int, playlist_id: int,
                  *, origin: Optional[str] = None, timeout: Any = WRITE_TIMEOUT) -> None:
    """re-push one playlist's desired state. best-effort, never raises"""
    try:
        row = for_playlist(db, profile_id, playlist_id)
        if row is None:
            return
        if not row["published"]:
            if row["last_error"]:
                _take_down(db, config_manager, profile_id, playlist_id, timeout=timeout)
            return
        link = _live_link(db, profile_id, playlist_id)
        try:
            # its maker may not share any more, or the playlist is gone
            if link is not None:
                SL.standing(db, link)
        except SL.Shut:
            link = None
        # a token that can't be unsealed names no link either
        share_url = _share_url(link, origin or public_address(db, config_manager), row["share_url"]) if link else None
        if not share_url:
            _take_down(db, config_manager, profile_id, playlist_id, timeout=timeout)
            return
        if not configured(config_manager):
            return
        payload = build_payload(db, link, share_url)
        ok, answer = publish_entry(config_manager, payload, timeout=timeout)
        # the node call above is slow: if the owner unpublished while it was
        # in flight, their word stands. this push may have landed after theirs
        fresh = for_playlist(db, profile_id, playlist_id)
        if fresh is None or not fresh["published"]:
            _take_down(db, config_manager, profile_id, playlist_id, timeout=timeout)
            return
        _save(db, profile_id, playlist_id, published=True, share_url=share_url,
              last_error=None if ok else _err(answer),
              published_at=time.time() if ok else None)
    except Exception:  # noqa: BLE001 - a catalog failure never breaks a link
        logger.debug("catalog sync failed for playlist %s", playlist_id, exc_info=True)


def refresh_published(db, config_manager: Any) -> None:
    """re-push every published playlist, and take down what still has to
    go. best-effort, never raises"""
    if not configured(config_manager):
        return
    try:
        for row in _rows(db, "WHERE published = 1 OR last_error IS NOT NULL"):
            sync_playlist(db, config_manager, int(row["profile_id"]), int(row["playlist_id"]),
                          timeout=REFRESH_TIMEOUT)
    except Exception:  # noqa: BLE001
        logger.debug("catalog refresh failed", exc_info=True)


__all__ = ["CatalogError", "LEGACY_WORDS", "NOT_CONFIGURED", "NO_CATALOG", "build_payload", "configured",
           "ensure_tables", "entry_key", "for_playlist", "profile_deleted", "public_address", "publish_entry", "refresh_published",
           "search_catalog", "set_published", "state_of", "sync_playlist", "unpublish_entry"]

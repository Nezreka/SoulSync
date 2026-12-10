"""artists and albums you don't own, for music apps (#2564).

a music app (feishin, tempus) could find and play songs you don't own on the
fly (#2422), but never an artist or an album you don't own: search gave a few
songs and nothing to open, an artist page listed only what you have.

this is a read-only catalogue from deezer (no key, no account) behind its own
switch (``music_apps.show_unowned_catalogue``, off by default), for profiles
that may get unowned songs at all:

- search lists deezer's artists and albums after the library's, never one the
  library already has
- an unowned artist has a page: picture, releases, top songs, similar artists
- an unowned album has its tracklist, each song played on the fly; a song you
  own (as a single, on another edition) plays from your copy instead
- a library artist's page lists the releases you don't own too

opening anything here never downloads and never touches the library or the
watchlist: no lib2 rows, no discography sync. only this module's own table
(``subsonic_catalogue``), so ids stay valid while an app holds them.

provider calls go through their own small pool with a timeout, apart from the
on-the-fly song search's, and answers are cached: apps search while you type
and an artist page fans out into an album call per release.
"""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import Any, Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("subsonic.catalogue")

SWITCH = "music_apps.show_unowned_catalogue"
XARTIST, XALBUM = "xar", "xal"
PROVIDER = "deezer"
TIMEOUT_S = 6.0
ENTITY_TTL_S = 24 * 3600
SEARCH_TTL_S = 30 * 60
_SEARCH_CACHE_MAX = 256

_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="subsonic-catalogue")
_search_cache: Dict[Tuple[str, str, int], Tuple[float, Any]] = {}
_cache_lock = threading.Lock()
_ensured: set = set()

# tests swap this for a fake: (method name, *args) -> answer
_client_factory: Optional[Callable[[], Any]] = None


def enabled(cfg_get: Callable[..., Any]) -> bool:
    try:
        return bool(cfg_get(SWITCH, False))
    except Exception:  # noqa: BLE001
        return False


def _client():
    if _client_factory is not None:
        return _client_factory()
    from core.metadata.registry import get_deezer_client
    return get_deezer_client()


def _call(fn: Callable[[], Any], default: Any) -> Any:
    """one provider call, bounded. a slow or failing one answers ``default``"""
    try:
        return _pool.submit(fn).result(timeout=TIMEOUT_S)
    except FutureTimeout:
        logger.debug("catalogue call timed out")
    except Exception as e:  # noqa: BLE001 - an app answer never fails on the provider
        logger.debug("catalogue call failed: %s", e)
    return default


def _cached(key: Tuple[str, str, int], fn: Callable[[], Any], default: Any) -> Any:
    now = time.time()
    with _cache_lock:
        hit = _search_cache.get(key)
        if hit and now - hit[0] < SEARCH_TTL_S:
            return hit[1]
    value = _call(fn, default)
    with _cache_lock:
        if len(_search_cache) >= _SEARCH_CACHE_MAX:
            _search_cache.pop(next(iter(_search_cache)))
        _search_cache[key] = (now, value)
    return value


# ── the table ───────────────────────────────────────────────────────────

def ensure_table(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS subsonic_catalogue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,                 -- artist | album
            provider TEXT NOT NULL,
            provider_id TEXT NOT NULL,
            name TEXT NOT NULL,
            artist_name TEXT,
            artist_provider_id TEXT,
            image_url TEXT,
            release_date TEXT,
            release_type TEXT,
            track_count INTEGER,
            data_json TEXT,                     -- the tracklist, once asked for
            fetched_at REAL,
            created_at REAL NOT NULL,
            UNIQUE(kind, provider, provider_id)
        )""")


def _conn(db):
    conn = db._get_connection()
    key = str(getattr(db, "database_path", "") or id(db))
    if key not in _ensured:
        ensure_table(conn)
        conn.commit()
        _ensured.add(key)
    return conn


def _remember(db, kind: str, _provider_id: Any, **facts) -> Dict[str, Any]:
    """the row for one provider artist or album, made or refreshed"""
    pid = str(_provider_id)
    facts.pop("provider_id", None)
    conn = _conn(db)
    try:
        conn.execute(
            "INSERT INTO subsonic_catalogue (kind, provider, provider_id, name, artist_name, "
            " artist_provider_id, image_url, release_date, release_type, track_count, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(kind, provider, provider_id) DO UPDATE SET "
            " name=excluded.name, "
            " artist_name=COALESCE(excluded.artist_name, subsonic_catalogue.artist_name), "
            " artist_provider_id=COALESCE(excluded.artist_provider_id, subsonic_catalogue.artist_provider_id), "
            " image_url=COALESCE(excluded.image_url, subsonic_catalogue.image_url), "
            " release_date=COALESCE(excluded.release_date, subsonic_catalogue.release_date), "
            " release_type=COALESCE(excluded.release_type, subsonic_catalogue.release_type), "
            " track_count=COALESCE(excluded.track_count, subsonic_catalogue.track_count)",
            (kind, PROVIDER, pid, facts.get("name") or "Unknown", facts.get("artist_name"),
             str(facts["artist_provider_id"]) if facts.get("artist_provider_id") else None,
             facts.get("image_url"), facts.get("release_date"), facts.get("release_type"),
             facts.get("track_count"), time.time()))
        conn.commit()
        row = conn.execute("SELECT * FROM subsonic_catalogue WHERE kind=? AND provider=? AND provider_id=?",
                           (kind, PROVIDER, pid)).fetchone()
        return dict(row)
    finally:
        conn.close()


def get(db, kind: str, n: int) -> Optional[Dict[str, Any]]:
    conn = _conn(db)
    try:
        row = conn.execute("SELECT * FROM subsonic_catalogue WHERE id=? AND kind=?", (int(n), kind)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _norm(text: Any) -> str:
    """a name as the library compares it (``fold``), so an owned Дом or
    Sigur Rós is the catalogue's too (#2574). a name that folds to nothing
    keeps its casefold, so it never matches every other such name"""
    from core.library2.song_search import fold
    raw = str(text or "")
    return " ".join((fold(raw) or raw.casefold()).split())


# ── from deezer's shapes ────────────────────────────────────────────────

def _artist_facts(a: Any) -> Optional[Dict[str, Any]]:
    """an Artist dataclass or a raw dict -> facts"""
    get_ = (lambda k: a.get(k)) if isinstance(a, dict) else (lambda k: getattr(a, k, None))
    pid = get_("id")
    name = get_("name")
    if not pid or not name:
        return None
    image = get_("image_url") or get_("picture_xl") or get_("picture_big") or get_("picture_medium")
    return {"provider_id": pid, "name": name, "image_url": image}


def _album_facts(al: Any, artist: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    get_ = (lambda k: al.get(k)) if isinstance(al, dict) else (lambda k: getattr(al, k, None))
    pid = get_("id")
    name = get_("name") or get_("title")
    if not pid or not name:
        return None
    artists = get_("artists") or []
    first = artists[0] if artists else None
    a_name = (first if isinstance(first, str) else (first or {}).get("name")) if first else None
    raw_artist = get_("artist")
    if isinstance(raw_artist, dict):
        a_name = a_name or raw_artist.get("name")
    a_id = (raw_artist or {}).get("id") if isinstance(raw_artist, dict) else None
    image = get_("image_url") or get_("cover_xl") or get_("cover_big") or get_("cover_medium")
    return {"provider_id": pid, "name": name,
            "artist_name": a_name or (artist or {}).get("name"),
            "artist_provider_id": a_id or (artist or {}).get("provider_id"),
            "image_url": image, "release_date": get_("release_date"),
            "release_type": get_("album_type") or get_("record_type"),
            "track_count": get_("total_tracks") or get_("nb_tracks")}


# ── what apps see ───────────────────────────────────────────────────────

_RELEASE_TYPES = {"album": "Album", "single": "Single", "ep": "EP", "compile": "Compilation",
                  "compilation": "Compilation"}


def artist_id3(row: Dict[str, Any], album_count: Optional[int] = None) -> Dict[str, Any]:
    out = {"id": "%s-%s" % (XARTIST, row["id"]), "name": row["name"],
           "coverArt": "%s-%s" % (XARTIST, row["id"]), "albumCount": album_count or 0}
    if row.get("image_url"):
        out["artistImageUrl"] = row["image_url"]
    return out


def album_id3(row: Dict[str, Any], artist_id: Optional[str] = None,
              songs: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    date = str(row.get("release_date") or "")
    out: Dict[str, Any] = {
        "id": "%s-%s" % (XALBUM, row["id"]), "name": row["name"], "title": row["name"],
        "album": row["name"], "isDir": True, "coverArt": "%s-%s" % (XALBUM, row["id"]),
        "artist": row.get("artist_name") or "", "songCount": int(row.get("track_count") or 0),
        "duration": 0, "created": (date + "T00:00:00.000Z") if len(date) == 10 else None,
    }
    if artist_id:
        out["artistId"] = artist_id
        out["parent"] = artist_id
        out["albumArtists"] = [{"id": artist_id, "name": out["artist"]}]
    if date[:4].isdigit():
        out["year"] = int(date[:4])
    parts = date.split("-")
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        out["releaseDate"] = {"year": int(parts[0]), "month": int(parts[1]), "day": int(parts[2])}
    kind = _RELEASE_TYPES.get(_norm(row.get("release_type")))
    if kind:
        out["releaseTypes"] = [kind]
    if songs is not None:
        out["songCount"] = len(songs)
        out["duration"] = sum(int(s.get("duration") or 0) for s in songs)
    return {k: v for k, v in out.items() if v is not None}


def search(db, query: str, *, artist_count: int, album_count: int,
           owned_artists: set, owned_albums: set) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """deezer artists and albums for a search, none the library has.
    ``owned_artists`` normalised names, ``owned_albums`` (artist, album)"""
    q = (query or "").strip().strip('"')
    if len(q) < 2 or (artist_count <= 0 and album_count <= 0):
        return [], []
    artists_raw = _cached(("artists", _norm(q), artist_count),
                          lambda: _client().search_artists(q, limit=min(25, artist_count + 5)), []) \
        if artist_count > 0 else []
    albums_raw = _cached(("albums", _norm(q), album_count),
                         lambda: _client().search_albums(q, limit=min(25, album_count + 5)), []) \
        if album_count > 0 else []
    artists, albums = [], []
    for a in artists_raw or []:
        facts = _artist_facts(a)
        if not facts or _norm(facts["name"]) in owned_artists:
            continue
        artists.append(artist_id3(_remember(db, "artist", facts["provider_id"], **facts)))
        if len(artists) >= artist_count:
            break
    for al in albums_raw or []:
        facts = _album_facts(al)
        if not facts or (_norm(facts.get("artist_name")), _norm(facts["name"])) in owned_albums:
            continue
        row = _remember(db, "album", facts["provider_id"], **facts)
        artist_id = None
        if facts.get("artist_provider_id"):
            arow = _remember(db, "artist", facts["artist_provider_id"], name=facts.get("artist_name"))
            artist_id = "%s-%s" % (XARTIST, arow["id"])
        albums.append(album_id3(row, artist_id))
        if len(albums) >= album_count:
            break
    return artists, albums


def releases(db, artist_row: Dict[str, Any], *, skip: set,
             artist_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """an artist's releases on deezer as album entries, minus ``skip``
    (normalised titles the library already has for them)"""
    pid = artist_row["provider_id"]
    raw = _cached(("releases", str(pid), 0),
                  lambda: _client().get_artist_albums_list(str(pid), album_type="album,single"), [])
    out, seen = [], set()
    me = {"name": artist_row["name"], "provider_id": pid}
    for al in raw or []:
        facts = _album_facts(al, me)
        if not facts:
            continue
        key = _norm(facts["name"])
        if key in skip or key in seen:
            continue
        seen.add(key)
        facts["artist_name"] = facts.get("artist_name") or artist_row["name"]
        row = _remember(db, "album", facts["provider_id"], **facts)
        out.append(album_id3(row, artist_id or "%s-%s" % (XARTIST, artist_row["id"])))
    out.sort(key=lambda a: (str(a.get("releaseDate", {}).get("year", "")) if isinstance(
        a.get("releaseDate"), dict) else ""), reverse=True)
    return out


def tracklist(db, album_row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """the album's tracks: [{title, artist, track, disc, duration_ms, provider_id}],
    stored on the row once read"""
    if album_row.get("data_json") and time.time() - float(album_row.get("fetched_at") or 0) < ENTITY_TTL_S:
        try:
            return json.loads(album_row["data_json"])
        except (TypeError, ValueError):
            pass
    raw = _call(lambda: _client().get_album_tracks_raw(album_row["provider_id"]), None)
    if raw is None:
        try:
            return json.loads(album_row.get("data_json") or "[]")
        except (TypeError, ValueError):
            return []
    tracks = []
    for t in raw or []:
        if not isinstance(t, dict):
            continue
        artist = t.get("artist") if isinstance(t.get("artist"), dict) else {}
        tracks.append({"title": t.get("title") or t.get("name") or "",
                       "artist": artist.get("name") or album_row.get("artist_name") or "",
                       "track": t.get("track_position") or t.get("track_number"),
                       "disc": t.get("disk_number") or t.get("disc_number") or 1,
                       "duration_ms": int(t.get("duration") or 0) * 1000
                       if int(t.get("duration") or 0) < 10000 else int(t.get("duration") or 0),
                       "provider_id": str(t.get("id") or "")})
    tracks = [t for t in tracks if t["title"]]
    conn = _conn(db)
    try:
        conn.execute("UPDATE subsonic_catalogue SET data_json=?, fetched_at=?, track_count=? WHERE id=?",
                     (json.dumps(tracks), time.time(), len(tracks), album_row["id"]))
        conn.commit()
    finally:
        conn.close()
    return tracks


def top_tracks(artist_row: Dict[str, Any], limit: int) -> List[Dict[str, Any]]:
    raw = _cached(("top", str(artist_row["provider_id"]), limit),
                  lambda: _client().get_artist_top_tracks(str(artist_row["provider_id"]), limit=limit), [])
    out = []
    for t in raw or []:
        if not isinstance(t, dict):
            continue
        album = t.get("album") if isinstance(t.get("album"), dict) else {}
        artist = t.get("artist") if isinstance(t.get("artist"), dict) else {}
        out.append({"title": t.get("title") or t.get("name") or "",
                    "artist": artist.get("name") or artist_row["name"],
                    "album": album.get("title") or album.get("name") or "",
                    "album_provider_id": album.get("id"),
                    "image_url": album.get("cover_xl") or album.get("cover_big") or album.get("cover_medium"),
                    "duration_ms": int(t.get("duration") or 0) * 1000,
                    "provider_id": str(t.get("id") or "")})
    return [t for t in out if t["title"]]


def find_artist(db, name: str) -> Optional[Dict[str, Any]]:
    """the deezer artist for a name (a library artist with no deezer id yet)"""
    n = _norm(name)
    if not n:
        return None
    hits = _cached(("artist-by-name", n, 1), lambda: _client().search_artists(name, limit=5), [])
    for a in hits or []:
        facts = _artist_facts(a)
        if facts and _norm(facts["name"]) == n:
            return _remember(db, "artist", facts["provider_id"], **facts)
    return None


def find_album(db, artist: str, album: str) -> Optional[Dict[str, Any]]:
    """the deezer album an artist's release name is, or None: a searched song
    by an artist the library doesn't have links to it (#2574). the title and
    the artist both have to match, so a near miss links nothing"""
    a, t = _norm(artist), _norm(album)
    if not a or not t:
        return None
    hits = _cached(("album-by-name", a + "\x00" + t, 1),
                   lambda: _client().search_albums(f"{artist} {album}", limit=5), [])
    for al in hits or []:
        facts = _album_facts(al)
        if facts and _norm(facts["name"]) == t and _norm(facts.get("artist_name")) == a:
            return _remember(db, "album", facts["provider_id"], **facts)
    return None


def album_row_for(db, provider_id: Any, **facts) -> Dict[str, Any]:
    return _remember(db, "album", provider_id, **facts)


def artist_for_provider_id(db, provider_id: Any, name: str) -> Dict[str, Any]:
    return _remember(db, "artist", provider_id, name=name)


__all__ = ["SWITCH", "XARTIST", "XALBUM", "enabled", "get", "search", "releases", "tracklist",
           "top_tracks", "find_artist", "find_album", "artist_for_provider_id", "album_row_for", "artist_id3",
           "album_id3"]

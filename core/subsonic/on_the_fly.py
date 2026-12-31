"""on-the-fly virtual tracks for Subsonic music apps (#2341, #2422-#2425).

when enabled, songs in mirrored/discover playlists, Daily Mixes, search results,
or radio/instant-mix responses that aren't in the local library yet are exposed
with synthetic ``otf-<id>`` ids.

first playback resolves a direct HTTPS audio stream URL so music apps receive
their first bytes within seconds (#2423) while a background worker fills the
local temp cache for instant replays and wishlist promotion. unplayed rows and
expired temp files are pruned after the configured TTL.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
import hashlib
import json
import os
import re
import unicodedata
import random
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from core.matching.recording_length import same_length
from utils.logging_config import get_logger

logger = get_logger("subsonic.on_the_fly")

DEFAULT_TTL_DAYS = 7
MIN_TTL_DAYS = 1
MAX_TTL_DAYS = 90
_PRUNE_INTERVAL_S = 3600.0
_MIN_EXTERNAL_QUERY_LEN = 2
# what a song nobody played yet will most likely be: _default_downloader asks
# for m4a first. it said mp3 at 192 (#3123)
LIKELY_SUFFIX = "m4a"
LIKELY_KBPS = 128
# songs one search can find, and how many deezer hands out at once (#3124)
_SEARCH_MOST = 300
_SEARCH_PAGE = 100
_DEFAULT_SEARCH_TIMEOUT_S = 4.0
_STREAM_CACHE_TTL_S = 20 * 60.0
_MISS_CACHE_TTL_S = 5 * 60.0
_STREAM_CACHE_MAX = 256
_MAX_AVAILABLE_WAIT_S = 15.0

_PROVIDER_PREFIX = {
    "spotify": "sp",
    "deezer": "dz",
    "itunes": "it",
    "youtube": "yt",
    "ytmusic": "yt",
    "youtube_music": "yt",
    "tidal": "td",
    "qobuz": "qb",
    "musicbrainz": "mb",
    "discogs": "dg",
    "bandcamp": "bc",
    "jiosaavn": "js",
}

_EXT_TO_MIME = {
    "opus": "audio/ogg",
    "ogg": "audio/ogg",
    "webm": "audio/webm",
    "m4a": "audio/mp4",
    "mp4": "audio/mp4",
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
    "aac": "audio/aac",
}

_track_locks: Dict[int, threading.Lock] = {}
_bg_inflight: Set[int] = set()
_locks_guard = threading.Lock()
_ensured_dbs: Set[str] = set()
_last_prune_ts = 0.0

_stream_cache_lock = threading.Lock()
_stream_cache: Dict[int, Tuple[float, Optional["ResolvedOtfStream"]]] = {}


def _cache_get(otf_id: int, now: float) -> Tuple[bool, Optional["ResolvedOtfStream"]]:
    with _stream_cache_lock:
        hit = _stream_cache.get(otf_id)
        if not hit:
            return False, None
        ts, val = hit
        ttl = _STREAM_CACHE_TTL_S if val is not None else _MISS_CACHE_TTL_S
        if now - ts < ttl:
            return True, val
        return False, None


def _cache_put(otf_id: int, value: Optional["ResolvedOtfStream"], now: float) -> None:
    with _stream_cache_lock:
        if len(_stream_cache) >= _STREAM_CACHE_MAX:
            expired = [
                k for k, (ts, v) in _stream_cache.items()
                if now - ts >= (_STREAM_CACHE_TTL_S if v is not None else _MISS_CACHE_TTL_S)
            ]
            for k in expired:
                _stream_cache.pop(k, None)
            if len(_stream_cache) >= _STREAM_CACHE_MAX:
                oldest = min(_stream_cache.items(), key=lambda kv: kv[1][0])[0]
                _stream_cache.pop(oldest, None)
        _stream_cache[otf_id] = (now, value)


_search_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="otf-search")


@dataclass(frozen=True)
class ResolvedOtfStream:
    url: str
    content_type: str
    headers: Dict[str, str]
    suffix: str = "webm"
    file_size: int = 0
    bitrate: int = 128
    video_url: str = ""
    available_at: float = 0.0


def clamp_ttl_days(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return DEFAULT_TTL_DAYS
    return max(MIN_TTL_DAYS, min(MAX_TTL_DAYS, n))


def enabled(cfg_get: Callable[..., Any]) -> bool:
    return bool(cfg_get("music_apps.on_the_fly_enabled", False))


def ttl_days(cfg_get: Callable[..., Any]) -> int:
    return clamp_ttl_days(cfg_get("music_apps.on_the_fly_ttl_days", DEFAULT_TTL_DAYS))


def promote_wishlist(cfg_get: Callable[..., Any]) -> bool:
    return bool(cfg_get("music_apps.on_the_fly_promote_wishlist", True))


def ensure_table(cursor) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS subsonic_otf_tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            track_key TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            artist TEXT NOT NULL,
            album TEXT DEFAULT '',
            duration_ms INTEGER DEFAULT 0,
            spotify_id TEXT,
            provider TEXT,
            provider_id TEXT,
            track_number INTEGER,
            disc_number INTEGER,
            release_year INTEGER,
            cover_url TEXT,
            file_path TEXT,
            file_size INTEGER DEFAULT 0,
            bitrate INTEGER DEFAULT 0,
            suffix TEXT DEFAULT 'mp3',
            play_count INTEGER NOT NULL DEFAULT 0,
            promoted INTEGER NOT NULL DEFAULT 0,
            last_played_at REAL,
            last_play_source TEXT,
            created_at REAL NOT NULL
        )
    """)
    cols = {r[1] for r in cursor.execute("PRAGMA table_info(subsonic_otf_tracks)").fetchall()}
    if "provider" not in cols:
        cursor.execute("ALTER TABLE subsonic_otf_tracks ADD COLUMN provider TEXT")
    if "provider_id" not in cols:
        cursor.execute("ALTER TABLE subsonic_otf_tracks ADD COLUMN provider_id TEXT")
    if "last_play_source" not in cols:
        cursor.execute("ALTER TABLE subsonic_otf_tracks ADD COLUMN last_play_source TEXT")
    if "ext_album_id" not in cols:
        # #2564: a song of an album you don't own, shown from the catalogue
        # (core/subsonic/catalogue): its album and artist there
        cursor.execute("ALTER TABLE subsonic_otf_tracks ADD COLUMN ext_album_id INTEGER")
    if "lib2_track_id" not in cols:
        # #2563: an album's missing slot shown in a music app is THAT track
        # row: its own on-the-fly row (two editions with one title don't
        # share one), and a promotion wants the row instead of a new wish
        cursor.execute("ALTER TABLE subsonic_otf_tracks ADD COLUMN lib2_track_id INTEGER")
    if "artists" not in cols:
        # #2497: every artist of the song, a JSON list. `artist` is the joined
        # display string, so a collab promoted to the wishlist became one
        # artist named 'BABYMETAL, Electric Callboy'
        cursor.execute("ALTER TABLE subsonic_otf_tracks ADD COLUMN artists TEXT")
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_subsonic_otf_promoted_time "
        "ON subsonic_otf_tracks (promoted, last_played_at, created_at)"
    )
    # a liked song saved before it carried its id is found again by name (#2753)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_subsonic_otf_title ON subsonic_otf_tracks (title)")


def _db_cache_key(db) -> Optional[str]:
    p = getattr(db, "database_path", None) or getattr(db, "db_path", None)
    return str(p) if p else None


def _ensure_once(db, conn) -> None:
    key = _db_cache_key(db)
    if key and key in _ensured_dbs:
        return
    ensure_table(conn.cursor())
    if key:
        _ensured_dbs.add(key)


def _conn(db):
    return db._get_connection()


def _lock_for(otf_id: int) -> threading.Lock:
    with _locks_guard:
        lock = _track_locks.get(otf_id)
        if lock is None:
            lock = threading.Lock()
            _track_locks[otf_id] = lock
        return lock


def _provider_prefix(provider: Optional[str]) -> str:
    p = str(provider or "").strip().lower()
    if not p:
        return "ext"
    return _PROVIDER_PREFIX.get(p, p[:4])


def _parse_year(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, int):
        return value if 1000 <= value <= 2999 else None
    s = str(value).strip()
    if len(s) >= 4 and s[:4].isdigit():
        y = int(s[:4])
        if 1000 <= y <= 2999:
            return y
    return None


def _make_key(
    title: str,
    artist: str,
    album: str = "",
    spotify_id: Optional[str] = None,
    provider: Optional[str] = None,
    provider_id: Optional[str] = None,
    lib2_track_id: Optional[int] = None,
) -> str:
    if lib2_track_id:
        return f"lib2:{int(lib2_track_id)}"
    pid = str(provider_id).strip() if provider_id else ""
    prov = str(provider or "").strip().lower()
    if prov and pid:
        return f"{_provider_prefix(prov)}:{pid}"
    if spotify_id and str(spotify_id).strip():
        return "sp:" + str(spotify_id).strip()
    norm = f"{artist.strip().lower()}|{title.strip().lower()}|{album.strip().lower()}"
    return "meta:" + hashlib.sha1(norm.encode("utf-8"), usedforsecurity=False).hexdigest()[:20]


def key_for(
    *,
    title: str,
    artist: str,
    album: str = "",
    spotify_id: Optional[str] = None,
    provider: Optional[str] = None,
    provider_id: Optional[str] = None,
    lib2_track_id: Optional[int] = None,
    **_ignored: Any,
) -> str:
    """the track_key ``register_track`` files these under, without filing"""
    clean_prov = str(provider or "").strip().lower() or None
    clean_pid = str(provider_id).strip() if provider_id else None
    clean_sp = str(spotify_id).strip() if spotify_id else None
    if clean_prov == "spotify" and clean_pid and not clean_sp:
        clean_sp = clean_pid
    elif clean_sp and not clean_prov:
        clean_prov = "spotify"
        clean_pid = clean_sp
    return _make_key(str(title or "").strip() or "Unknown Title", str(artist or "").strip() or "Unknown Artist",
                     str(album or "").strip(), spotify_id=clean_sp, provider=clean_prov,
                     provider_id=clean_pid, lib2_track_id=lib2_track_id)


def get_tracks(db, otf_ids: List[int]) -> List[Dict[str, Any]]:
    """rows for these ids, in one query a chunk"""
    ids = sorted({int(i) for i in otf_ids})
    out: List[Dict[str, Any]] = []
    with _conn(db) as conn:
        _ensure_once(db, conn)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            out.extend(dict(r) for r in conn.execute(
                "SELECT * FROM subsonic_otf_tracks WHERE id IN (%s)" % ",".join("?" for _ in chunk), chunk))
    return out


def ids_for_keys(db, keys: List[str]) -> Dict[str, int]:
    """{track_key: row id} for the keys that have a row"""
    out: Dict[str, int] = {}
    keys = [k for k in dict.fromkeys(keys) if k]
    with _conn(db) as conn:
        _ensure_once(db, conn)
        for i in range(0, len(keys), 500):
            chunk = keys[i:i + 500]
            for r in conn.execute("SELECT id, track_key FROM subsonic_otf_tracks WHERE track_key IN (%s)"
                                  % ",".join("?" for _ in chunk), chunk).fetchall():
                out[r["track_key"]] = int(r["id"])
    return out


def find_by_names(db, songs: List[Tuple[str, str, str]], *,
                  not_provider: Optional[str] = None) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    """{(title, artist, album): row} for the songs an on-the-fly row has with
    that exact title, artist and album and a real id (not ``not_provider``'s),
    the oldest row first: the song a playlist entry saved by its name only
    was added from (#2753). one with no id anywhere, a friend's, is known by
    its names alone (#3121). one query on the title index"""
    want = {(str(t or "").strip(), str(a or "").strip(), str(al or "").strip()) for t, a, al in songs}
    want = {w for w in want if w[0]}
    out: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    if not want:
        return out
    titles = sorted({w[0] for w in want})
    with _conn(db) as conn:
        _ensure_once(db, conn)
        for i in range(0, len(titles), 500):
            chunk = titles[i:i + 500]
            rows = conn.execute(
                "SELECT * FROM subsonic_otf_tracks WHERE title IN (%s) AND (provider IS NULL AND lib2_track_id IS NULL "
                "OR provider IS NOT NULL AND provider_id IS NOT NULL AND provider IS NOT ?) ORDER BY provider IS NULL, id"
                % ",".join("?" for _ in chunk), (*chunk, not_provider)).fetchall()
            for r in rows:
                k = (r["title"], r["artist"], r["album"] or "")
                if k in want:
                    out.setdefault(k, dict(r))
    return out


def register_track(
    db,
    *,
    title: str,
    artist: str,
    album: str = "",
    duration_ms: int = 0,
    spotify_id: Optional[str] = None,
    provider: Optional[str] = None,
    provider_id: Optional[str] = None,
    track_number: Optional[int] = None,
    disc_number: Optional[int] = None,
    release_year: Optional[int] = None,
    cover_url: Optional[str] = None,
    artists: Optional[List[Any]] = None,
    lib2_track_id: Optional[int] = None,
    ext_album_id: Optional[int] = None,
) -> Dict[str, Any]:
    """return the existing or newly created virtual track row.

    ``artists`` is the song's own artist list when the source gave one (names
    or ``{name}`` dicts); ``artist`` stays the display string."""
    clean_title = str(title or "").strip() or "Unknown Title"
    clean_artist = str(artist or "").strip() or "Unknown Artist"
    clean_album = str(album or "").strip()
    clean_prov = str(provider or "").strip().lower() or None
    clean_pid = str(provider_id).strip() if provider_id else None
    clean_sp = str(spotify_id).strip() if spotify_id else None
    if clean_prov == "spotify" and clean_pid and not clean_sp:
        clean_sp = clean_pid
    elif clean_sp and not clean_prov:
        clean_prov = "spotify"
        clean_pid = clean_sp
    clean_cover = str(cover_url).strip() if cover_url else None
    clean_year = _parse_year(release_year)
    # one rule for the key, shared with key_for (a lookup without filing)
    key = key_for(title=clean_title, artist=clean_artist, album=clean_album, spotify_id=clean_sp,
                  provider=clean_prov, provider_id=clean_pid, lib2_track_id=lib2_track_id)
    now = time.time()
    with _conn(db) as conn:
        _ensure_once(db, conn)
        conn.execute(
            """
            INSERT INTO subsonic_otf_tracks
                (track_key, title, artist, album, duration_ms, spotify_id,
                 provider, provider_id, track_number, disc_number, release_year,
                 cover_url, created_at, artists, lib2_track_id, ext_album_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(track_key) DO UPDATE SET
                -- listed again (a playlist, a mix, search, radio): it's still in
                -- use, so the stale-row prune counts from now (#2432)
                created_at = MAX(subsonic_otf_tracks.created_at, excluded.created_at),
                cover_url = COALESCE(NULLIF(subsonic_otf_tracks.cover_url, ''), excluded.cover_url),
                release_year = COALESCE(subsonic_otf_tracks.release_year, excluded.release_year),
                -- a song first listed without its place (top songs) takes it
                -- from the album that lists it later; it never healed (#2866)
                track_number = COALESCE(subsonic_otf_tracks.track_number, excluded.track_number),
                disc_number = COALESCE(subsonic_otf_tracks.disc_number, excluded.disc_number),
                provider = COALESCE(subsonic_otf_tracks.provider, excluded.provider),
                provider_id = COALESCE(subsonic_otf_tracks.provider_id, excluded.provider_id),
                -- a list with deezer's ids is the song's own (#3162)
                artists = CASE WHEN excluded.artists LIKE '%"deezer_id"%' THEN excluded.artists
                    ELSE COALESCE(NULLIF(subsonic_otf_tracks.artists, ''), excluded.artists) END,
                ext_album_id = COALESCE(subsonic_otf_tracks.ext_album_id, excluded.ext_album_id)
            """,
            (
                key,
                clean_title,
                clean_artist,
                clean_album,
                int(duration_ms or 0),
                clean_sp,
                clean_prov,
                clean_pid,
                int(track_number) if track_number is not None else None,
                int(disc_number) if disc_number is not None else None,
                clean_year,
                clean_cover,
                now,
                _artists_to_keep(artists),
                int(lib2_track_id) if lib2_track_id else None,
                int(ext_album_id) if ext_album_id else None,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM subsonic_otf_tracks WHERE track_key = ?", (key,)
        ).fetchone()
        return dict(row)


def artist_names(value: Any) -> List[str]:
    """a clean list of artist names from a list of names or ``{name}`` dicts"""
    out: List[str] = []
    for a in value if isinstance(value, (list, tuple)) else ():
        name = str((a.get("name") if isinstance(a, dict) else a) or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def artist_ids(value: Any) -> Dict[str, str]:
    """{name: deezer's id} for the ones in a list that carry it (#3162)"""
    return {str(a.get("name") or "").strip(): str(a["deezer_id"])
            for a in (value if isinstance(value, (list, tuple)) else ())
            if isinstance(a, dict) and a.get("deezer_id")}


def _artists_to_keep(artists: Any) -> Optional[str]:
    """the JSON a row keeps: names, with deezer's ids when it gave them. None
    while the one name there is may not be all of them"""
    names, ids = artist_names(artists), artist_ids(artists)
    if names and all(n in ids for n in names):
        return json.dumps([{"name": n, "deezer_id": ids[n]} for n in names])
    return json.dumps(names) if len(names) > 1 else None


def learn_artists(db, row: Dict[str, Any], budget: Any = None) -> Dict[str, Any]:
    """the row with everybody on the song: deezer's lists name the main artist
    only, the song's own page its guests. asked once (#3162). ``artist``, the
    line an app has shown already, stays"""
    if row.get("provider") != "deezer" or not row.get("provider_id") or row.get("artists"):
        return row
    from core.subsonic import catalogue
    kept = _artists_to_keep(catalogue.song_artists(row["provider_id"], budget))
    if not kept:
        return row
    with _conn(db) as conn:
        conn.execute("UPDATE subsonic_otf_tracks SET artists = ? WHERE id = ?", (kept, int(row["id"])))
        conn.commit()
    return {**row, "artists": kept}


def stored_source_artists(row: Dict[str, Any]) -> List[str]:
    """the song's artist list from the source data a row keeps as JSON (a
    mirrored playlist's extra_data, a discovery pool row's track_data_json),
    [] when it has none (#2497)"""
    for key in ("artists", "extra_data", "track_data_json"):
        raw = row.get(key)
        if not raw:
            continue
        data = raw
        if isinstance(raw, str):
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                continue
        if isinstance(data, list):
            names = artist_names(data)
        elif isinstance(data, dict):
            # a mirrored row keeps the match it was given under matched_data
            # (core/playlists/sources/base.py, api/mirrored_playlists.py) or
            # the public embed's spotify_hint; a pool row the track itself
            names = []
            for holder in (data.get("matched_data"), data.get("spotify_hint"), data):
                if isinstance(holder, dict):
                    names = artist_names(holder.get("artists"))
                    if names:
                        break
        else:
            names = []
        if names:
            return names
    return []


def row_artists(row: Dict[str, Any]) -> List[str]:
    """an on-the-fly row's artists: its stored list, else its one artist.
    an older row (no list) keeps its display string whole: a name with a
    comma in it ('Earth, Wind & Fire') is one artist"""
    raw = row.get("artists")
    if raw:
        try:
            names = artist_names(json.loads(raw))
            if names:
                return names
        except (TypeError, ValueError):
            pass
    name = str(row.get("artist") or "").strip()
    return [name] if name else []


def row_artist_ids(row: Dict[str, Any]) -> Dict[str, str]:
    """{name: deezer's id} for a row's artists that have it"""
    try:
        return artist_ids(json.loads(row.get("artists") or "[]"))
    except (TypeError, ValueError):
        return {}


def link_ext_album(db, otf_id: int, ext_album_id: int) -> None:
    """remember the catalogue album an on-the-fly song belongs to, so getSong
    links it too (#2574). a link it has already is kept"""
    with _conn(db) as conn:
        _ensure_once(db, conn)
        conn.execute("UPDATE subsonic_otf_tracks SET ext_album_id = ? "
                     "WHERE id = ? AND ext_album_id IS NULL", (int(ext_album_id), int(otf_id)))
        conn.commit()


def get_track(db, otf_id: int) -> Optional[Dict[str, Any]]:
    with _conn(db) as conn:
        _ensure_once(db, conn)
        row = conn.execute(
            "SELECT * FROM subsonic_otf_tracks WHERE id = ?", (int(otf_id),)
        ).fetchone()
        return dict(row) if row else None


def lookup_library_ids(conn, artist_name: str, album_name: str = "") -> Dict[str, int]:
    """Resolve existing library artist/album IDs by name so OTF songs can link there."""
    out: Dict[str, int] = {}
    if conn is None:
        return out
    raw_artist = str(artist_name or "").strip()
    raw_album = str(album_name or "").strip()
    if raw_artist:
        try:
            # SQLite LOWER() folds only A-Z, so LOWER(name) = 'пилОт'.lower()
            # misses ПилОт. The catalogue name_key is the folded form.
            if raw_artist.isascii():
                row = conn.execute(
                    "SELECT id FROM lib2_artists WHERE LOWER(name) = ? LIMIT 1",
                    (raw_artist.lower(),),
                ).fetchone()
            else:
                from core.text.normalize import artist_name_key
                key = artist_name_key(raw_artist)
                row = conn.execute(
                    "SELECT id FROM lib2_artists WHERE name_key = ? LIMIT 1",
                    (key,),
                ).fetchone() if key else None
            if row:
                out["artist_id"] = int(row["id"])
        except Exception as exc:  # noqa: BLE001
            logger.debug("library artist lookup skipped for %r: %s", raw_artist, exc)
    if raw_album:
        try:
            # only an album of the artist that matched: by title alone an
            # unowned "Greatest Hits" linked to your Queen one (#2436)
            row = None
            if "artist_id" in out and raw_album.isascii():
                row = conn.execute(
                    "SELECT id FROM lib2_albums WHERE primary_artist_id = ? AND LOWER(title) = ? LIMIT 1",
                    (out["artist_id"], raw_album.lower()),
                ).fetchone()
            elif "artist_id" in out:
                wanted = raw_album.casefold()
                for candidate in conn.execute(
                    "SELECT id, title FROM lib2_albums WHERE primary_artist_id = ?",
                    (out["artist_id"],),
                ):
                    if str(candidate["title"] or "").casefold() == wanted:
                        row = candidate
                        break
            if row:
                out["album_id"] = int(row["id"])
        except Exception as exc:  # noqa: BLE001
            logger.debug("library album lookup skipped for %r: %s", raw_album, exc)
    return out


def to_subsonic_song(
    row: Dict[str, Any],
    *,
    library_ids: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """format a virtual track row in the standard Subsonic song shape."""
    from core.subsonic import library as L

    # a new row says mp3 from the column's default: only its first play or its
    # copy knows, and both store a size or a bitrate with it (#3123)
    known = row.get("file_size") or row.get("bitrate") or row.get("file_path")
    suffix = ((row.get("suffix") if known else None) or LIKELY_SUFFIX).lower().lstrip(".")
    mime = L.AUDIO_MIME.get(suffix, _EXT_TO_MIME.get(suffix, "audio/mpeg"))
    duration_s = max(0, int(round(int(row.get("duration_ms") or 0) / 1000.0)))
    cover_art = L.sid(L.OTF, row["id"]) if row.get("cover_url") else None
    out: Dict[str, Any] = {
        "id": L.sid(L.OTF, row["id"]),
        "isDir": False,
        "title": row.get("title") or "Unknown Title",
        "artist": row.get("artist") or "Unknown Artist",
        "album": row.get("album") or "",
        "duration": duration_s,
        "suffix": suffix,
        "contentType": mime,
        "type": "music",
        "isVideo": False,
        "size": int(row.get("file_size") or 0),
        "bitRate": int(row.get("bitrate") or LIKELY_KBPS),
        "coverArt": cover_art,
    }
    if library_ids:
        if library_ids.get("artist_id"):
            out["artistId"] = L.sid(L.ARTIST, library_ids["artist_id"])
        if library_ids.get("album_id"):
            out["albumId"] = L.sid(L.ALBUM, library_ids["album_id"])
    if row.get("track_number"):
        out["track"] = int(row["track_number"])
    if row.get("disc_number"):
        out["discNumber"] = int(row["disc_number"])
    if row.get("release_year"):
        out["year"] = int(row["release_year"])
    if row.get("play_count"):
        out["playCount"] = int(row["play_count"])
    return out


def default_cache_dir(db) -> str:
    """dedicated temp cache folder next to the DB so real music folders stay clean."""
    db_path = getattr(db, "database_path", None) or getattr(db, "db_path", None)
    base = Path(db_path).resolve().parent if db_path else Path("data").resolve()
    cache = base / "subsonic_otf_cache"
    cache.mkdir(parents=True, exist_ok=True)
    return str(cache)


def _video_for(row: Dict[str, Any], ydl_factory) -> Optional[str]:
    """the youtube video for this song: the one the fast start already
    checked and chose, or the same checked search (#2434) when it hasn't run"""
    otf_id = int(row["id"])
    hit, cached = _cache_get(otf_id, time.monotonic())
    if hit:
        if cached is None:
            return None
        if getattr(cached, "video_url", ""):
            return cached.video_url
    title, artist = str(row.get("title") or "").strip(), str(row.get("artist") or "").strip()
    query = f"{artist} - {title}".strip(" -")
    if not query:
        return None
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True,
            "extract_flat": "in_playlist", "socket_timeout": 12}
    with ydl_factory(opts) as ydl:
        found = ydl.extract_info(f"ytsearch5:{query}", download=False)
    entries = [e for e in ((found or {}).get("entries") or [found]) if isinstance(e, dict)]
    best = _best_candidate(entries, title, artist, int(row.get("duration_ms") or 0))
    if best is None:
        _cache_put(otf_id, None, time.monotonic())
        return None
    return best.get("webpage_url") or best.get("url") or (
        f"https://www.youtube.com/watch?v={best['id']}" if best.get("id") else None)


def _default_downloader(row: Dict[str, Any], cache_dir: str, *, ydl_factory=None) -> Optional[str]:
    """download this song's audio for the cache: the video the fast start
    picked, fetched by yt-dlp into a staging dir and moved into cache_dir in
    one step, so a partial file never lands there. it went through
    YouTubeClient.search_and_download_best, which called the async search with
    an argument it doesn't take and never downloaded anything (#2431)"""
    if ydl_factory is None:
        try:
            import yt_dlp
        except ImportError:
            logger.debug("yt_dlp not installed; on-the-fly download skipped")
            return None
        ydl_factory = yt_dlp.YoutubeDL
    os.makedirs(cache_dir, exist_ok=True)
    stage_dir = tempfile.mkdtemp(prefix=f"otf-{row['id']}-", dir=cache_dir)
    try:
        url = _video_for(row, ydl_factory)
        if not url:
            logger.debug("on-the-fly download: no close match for otf-%s", row.get("id"))
            return None
        opts = {"quiet": True, "no_warnings": True, "noplaylist": True,
                "format": "bestaudio[ext=m4a]/bestaudio/best", "socket_timeout": 20,
                "outtmpl": os.path.join(stage_dir, "%(id)s.%(ext)s")}
        with ydl_factory(opts) as ydl:
            ydl.extract_info(url, download=True)
        files = [os.path.join(stage_dir, f) for f in os.listdir(stage_dir)
                 if not f.endswith((".part", ".ytdl", ".tmp"))]
        files = [f for f in files if os.path.isfile(f) and os.path.getsize(f) > 0]
        if not files:
            return None
        downloaded = max(files, key=os.path.getsize)
        ext = os.path.splitext(downloaded)[1].lower() or ".m4a"
        final_path = os.path.join(cache_dir, f"otf-{row['id']}{ext}")
        os.replace(downloaded, final_path)
        return final_path
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)


# "english" alone dropped every upload with "English Lyrics" or "Eng Sub" in
# its title, the song itself with subtitles (#2754): only an english version
# is another take
_ODD_TAKES = (
    "live", "cover", "karaoke", "remix", "slowed", "sped up",
    "reverb", "8d", "instrumental", "nightcore", "english ver", "eng ver",
)


def _fold(text: Any) -> str:
    """lowercased words, any script: kana, kanji, hangul and cyrillic stay
    (an a-z only fold turned a japanese title into nothing, #2437)"""
    return re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", str(text or "")).casefold()).strip()


def lead_artist(credit: Any) -> str:
    """the first name of a credit, however it's joined: your library writes
    "A; B", a source "A, B", "A & B" or "A feat. B" (#3117, #3137). only for
    comparing two credits, both cut the same way: "Earth, Wind & Fire" is
    "Earth" on both sides and still finds itself. an & with no space on a side
    is part of the name: "AT&T" is nobody called "AT" (#3139)"""
    from core.matching.artist_credit import tokens
    return next(iter(tokens(re.sub(r"(?<=\S)&|&(?=\S)", "\ue000", str(credit or "")))[0]), "")


class _Seen:
    """the songs a list has already, by first artist and title. your library
    writes "A; B", a playlist only "A" and the catalogue "A, B", so a song you
    own with a guest was listed again as one you don't (#3117)"""

    def __init__(self, pairs: Iterable[tuple] = ()):
        self._pairs: Set[tuple] = set()
        for artist, title in pairs or ():
            self.add(artist, title)

    def add(self, artist: Any, title: Any) -> bool:
        """True when it's new"""
        from core.musicbrainz_service import strip_featuring_credit
        keys = {(str(artist or "").lower(), str(title or "").lower())}
        lead = _fold(lead_artist(artist))
        if lead and _fold(title):
            keys.add(("lead", lead, _fold(title)))
            # and the title without a guest written into it: "side by side
            # (feat. FUWAMOCO)" is the "side by side" you own. versions stay
            keys.add(("lead", lead, _fold(strip_featuring_credit(str(title)))))
        new = not keys & self._pairs
        self._pairs |= keys
        return new


def _words(text: str) -> set:
    return set(text.split())


def _best_candidate(
    entries,
    title: str,
    artist: str,
    duration_ms: int,
    *,
    strict_artist: bool = True,
) -> Optional[Dict[str, Any]]:
    """the search result that is this song, or None (#2434): its title holds
    the song's, the artist is in its title or channel, its length is within
    15s or 10% when both are known, and it isn't a live take, cover, remix,
    sped-up or english version unless the song itself says so"""
    entries = list(entries)
    want_t = _fold(title)
    # the upload often leaves out the song's featuring credit: "Sunset Kiss"
    # for "Sunset Kiss (feat. Polyphia)" on the artist's own channel (#2884)
    from core.musicbrainz_service import strip_featuring_credit
    bare_t = _fold(strip_featuring_credit(title))
    # a collab's credit ("Daft Punk, Pharrell Williams") matches on any of its
    # names: a Topic upload carries only the first (#2437)
    names = [n for n in (_fold(x) for x in re.split(r",|&|\bfeat\.?\b|\bft\.?\b|\bx\b", str(artist or ""), flags=re.I)) if n]
    best, best_score = None, 0.0
    for e in entries:
        got_t = _fold(e.get("title"))
        where = got_t + " " + _fold(e.get("channel") or e.get("uploader"))
        use_t = want_t
        if want_t and want_t not in got_t:
            if not (bare_t and bare_t != want_t and bare_t in got_t):
                continue
            use_t = bare_t      # the live/cover check below reads this title
        if names and not any(n in where for n in names):
            exact_length = same_length(float(e.get("duration") or 0) * 1000, duration_ms)
            if strict_artist or not exact_length:
                continue
        # whole words only: "live" isn't in "oliver", "cover" isn't in "discovery"
        title_words, want_words = _words(got_t), _words(use_t)
        if any(w in title_words and w not in want_words for w in _ODD_TAKES if " " not in w) \
                or any(w in got_t and w not in use_t for w in _ODD_TAKES if " " in w):
            continue
        if not want_t and not (duration_ms and e.get("duration")):
            continue            # nothing to go by: a title that folds to nothing needs the length
        # an upload with the whole title, credit and all, beats one without
        score = 1.0 if use_t == want_t else 0.75
        dur = e.get("duration")
        if duration_ms and dur:
            diff = abs(float(dur) - duration_ms / 1000.0)
            if diff > max(15.0, duration_ms / 1000.0 * 0.10):
                continue
            score += 1.0 - min(diff, 15.0) / 15.0
        if "topic" in _fold(e.get("channel") or e.get("uploader")):
            score += 0.5            # youtube music's own upload of the track
        if score > best_score:
            best, best_score = e, score
    if best is None and strict_artist and names and want_t:
        # the artist written another way (e.g. 柊マグネタイト / Hiiragi Magnetite):
        # the title and a length within 2 s still pin the song down
        best = _best_candidate(entries, title, artist, duration_ms, strict_artist=False)
        if best is None:
            # the title written another way: "*Asterisk" for "＊〜アスタリスク〜"
            # (#2515), or "メタり！！" for "METALI!!" (#2754)
            best = _other_script_title_upload(entries, want_t, names, duration_ms)
    return best


def _has_other_script(text: str) -> bool:
    """letters outside latin (kana, kanji, hangul, cyrillic, ...): the songs
    whose official upload is often titled in romaji or english"""
    return any(ch.isalpha() and not unicodedata.name(ch, "").startswith("LATIN")
               for ch in str(text or ""))


def _other_script_title_upload(entries, want_t: str, names, duration_ms: int):
    """the song's title and its upload's in different scripts: the artist's
    own channel and the song's length pin it down. a title in
    another script whose upload is romanized or english (#2515), or a
    romanized title whose official upload is in its own script (#2754: the
    catalogue's "METALI!!" is "メタり！！" on BABYMETAL's channel). never a live
    take, cover, remix and so on, and two different uploads that both fit is
    too close to call"""
    if not duration_ms or not names:
        return None
    ours_other = _has_other_script(want_t)
    fits = []
    for e in entries:
        if not same_length(float(e.get("duration") or 0) * 1000, duration_ms):
            continue
        channel = _fold(e.get("channel") or e.get("uploader"))
        if not any(_is_artist_channel(channel, n) for n in names):
            continue            # the artist's own channel, not a fan or label reupload
        got_t = _fold(e.get("title"))
        if _has_other_script(got_t) == ours_other:
            # the same script as ours and the title isn't in it (the first
            # pass looked): another song. only the other script stands in
            continue
        if any(w in _words(got_t) for w in _ODD_TAKES if " " not in w) \
                or any(w in got_t for w in _ODD_TAKES if " " in w):
            continue
        fits.append((abs(float(e["duration"]) * 1000 - duration_ms), e))
    if not fits:
        return None
    if len({_fold(e.get("title")) for _d, e in fits}) > 1:
        return None             # two different songs both fit: don't guess
    fits.sort(key=lambda f: f[0])
    return fits[0][1]


def _is_artist_channel(channel: str, name: str) -> bool:
    """the channel is the artist's own: the same name, its youtube music
    "Name - Topic", or the name as whole words in it (never "ai" in "aimer")"""
    if not channel or not name:
        return False
    if channel == name or channel == f"{name} topic":
        return True
    have, want = channel.split(), name.split()
    return any(have[i:i + len(want)] == want for i in range(len(have) - len(want) + 1))


def _parse_available_at(*sources: Dict[str, Any]) -> float:
    for src in sources:
        if not isinstance(src, dict):
            continue
        raw = src.get("available_at")
        if raw is None:
            continue
        try:
            val = float(raw)
        except (TypeError, ValueError):
            continue
        if val > 0:
            return val
    return 0.0


def _pick_audio_stream(info: Dict[str, Any]) -> Optional[ResolvedOtfStream]:
    """Select the best direct HTTPS audio-only stream format from yt-dlp info."""
    if not isinstance(info, dict):
        return None
    if info.get("entries"):
        entries = [e for e in info["entries"] if isinstance(e, dict)]
        if not entries:
            return None
        info = entries[0]

    formats = info.get("formats") or []
    candidates: List[Tuple[int, float, Dict[str, Any]]] = []
    for fmt in formats:
        if not isinstance(fmt, dict):
            continue
        url = fmt.get("url")
        if not url or not str(url).startswith(("http://", "https://")):
            continue
        proto = str(fmt.get("protocol") or "").lower()
        if proto and proto not in ("http", "https"):
            continue
        acodec = str(fmt.get("acodec") or "").lower()
        if acodec == "none":
            continue
        vcodec = str(fmt.get("vcodec") or "").lower()
        audio_only = 1 if (not vcodec or vcodec == "none") else 0
        abr = float(fmt.get("abr") or fmt.get("tbr") or 0.0)
        candidates.append((audio_only, abr, fmt))

    if candidates:
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        best = candidates[0][2]
        ext = str(best.get("ext") or "webm").lower().lstrip(".")
        size = int(best.get("filesize") or best.get("filesize_approx") or 0)
        abr = int(round(float(best.get("abr") or best.get("tbr") or 128)))
        raw_headers = best.get("http_headers") or info.get("http_headers") or {}
        headers = {str(k): str(v) for k, v in raw_headers.items() if k and v}
        return ResolvedOtfStream(
            url=str(best["url"]),
            content_type=_EXT_TO_MIME.get(ext, "audio/webm"),
            headers=headers,
            suffix=ext,
            file_size=max(0, size),
            bitrate=max(32, abr),
            video_url=str(info.get("webpage_url") or ""),
            available_at=_parse_available_at(best, info),
        )

    direct_url = info.get("url")
    if direct_url and str(direct_url).startswith(("http://", "https://")):
        ext = str(info.get("ext") or "webm").lower().lstrip(".")
        raw_headers = info.get("http_headers") or {}
        headers = {str(k): str(v) for k, v in raw_headers.items() if k and v}
        return ResolvedOtfStream(
            url=str(direct_url),
            content_type=_EXT_TO_MIME.get(ext, "audio/webm"),
            headers=headers,
            suffix=ext,
            file_size=int(info.get("filesize") or info.get("filesize_approx") or 0),
            bitrate=max(32, int(round(float(info.get("abr") or 128)))),
            video_url=str(info.get("webpage_url") or ""),
            available_at=_parse_available_at(info),
        )
    return None


def resolve_stream(
    db,
    row: Dict[str, Any],
    *,
    ydl_factory: Optional[Callable[[Dict[str, Any]], Any]] = None,
) -> Optional[ResolvedOtfStream]:
    """Resolve a direct HTTPS audio URL for ``row`` without waiting for a full download.

    Results are cached for 20 minutes so Range/seek requests and pre-cached plays
    respond immediately without re-running yt-dlp.
    """
    otf_id = int(row["id"])
    hit, cached = _cache_get(otf_id, time.monotonic())
    if hit:
        return cached

    title = str(row.get("title") or "").strip()
    artist = str(row.get("artist") or "").strip()
    query = f"{artist} - {title}".strip(" -")
    if not query:
        return None

    try:
        if ydl_factory is None:
            import yt_dlp

            def _factory(opts: Dict[str, Any]):
                return yt_dlp.YoutubeDL(opts)

            ydl_factory = _factory
    except ImportError:
        logger.debug("yt_dlp not installed; cannot resolve direct OTF stream")
        return None

    # Let yt-dlp choose working YouTube clients on its own instead of forcing
    # ios/android/web, which can return storyboards only under SABR (#2457).
    opts: Dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "format": "bestaudio[protocol^=http]/bestaudio/best",
        "socket_timeout": 12,
    }
    with _lock_for(otf_id):
        now = time.monotonic()
        hit, cached = _cache_get(otf_id, now)
        if hit:
            return cached

        # the first hit used to play unchecked: a music video with an intro, a
        # live take, a cover or another song (#2434). a few results are scored
        # on title, artist and length; none good enough and the fast start
        # steps aside for the normal download, which picks by confidence
        try:
            with ydl_factory(dict(opts, extract_flat="in_playlist")) as ydl:
                found = ydl.extract_info(f"ytsearch5:{query}", download=False)
            entries = [e for e in ((found or {}).get("entries") or [found]) if isinstance(e, dict)]
            best = _best_candidate(entries, title, artist, int(row.get("duration_ms") or 0))
            if best is None:
                logger.debug("OTF fast start: no result close enough for otf-%s (%s)", otf_id, query)
                _cache_put(otf_id, None, now)
                return None
            info = best
            if not best.get("formats"):
                target = best.get("webpage_url") or best.get("url") or (
                    f"https://www.youtube.com/watch?v={best['id']}" if best.get("id") else None)
                if not target:
                    return None
                with ydl_factory(opts) as ydl:
                    info = ydl.extract_info(target, download=False)
        except Exception as exc:  # noqa: BLE001
            logger.debug("OTF direct stream resolve failed for otf-%s: %s", otf_id, exc)
            return None

        resolved = _pick_audio_stream(info)
        if resolved is None:
            return None

        # Honor yt-dlp's site-required availability delay (e.g. YouTube n-sig
        # / client cooldown) before serving the resolved stream URL (#2457).
        if resolved.available_at > 0:
            wait = min(max(0.0, float(resolved.available_at) - time.time()), _MAX_AVAILABLE_WAIT_S)
            if wait > 0:
                logger.debug(
                    "OTF fast start waiting %.2fs for site-required availability on otf-%s",
                    wait,
                    otf_id,
                )
                time.sleep(wait)

        now = time.monotonic()
        _cache_put(otf_id, resolved, now)

        # Update row metadata (suffix, bitrate, size) only if not yet cached on disk
        try:
            with _conn(db) as conn:
                conn.execute(
                    """
                    UPDATE subsonic_otf_tracks
                    SET suffix = ?, bitrate = ?, file_size = ?
                    WHERE id = ? AND (file_path IS NULL OR file_path = '')
                    """,
                    (resolved.suffix, resolved.bitrate, resolved.file_size, otf_id),
                )
                conn.commit()
        except Exception as exc:  # noqa: BLE001
            logger.debug("OTF stream metadata update skipped for otf-%s: %s", otf_id, exc)

        return resolved


def clear_stream_cache(otf_id: Optional[int] = None) -> None:
    with _stream_cache_lock:
        if otf_id is None:
            _stream_cache.clear()
        else:
            _stream_cache.pop(int(otf_id), None)


def start_background_cache(
    db,
    row: Dict[str, Any],
    *,
    cache_dir: Optional[str] = None,
    downloader: Optional[Callable[[Dict[str, Any], str], Optional[str]]] = None,
) -> bool:
    """Kick off a deduplicated background download to populate the local OTF cache."""
    otf_id = int(row["id"])
    if row.get("file_path") and os.path.isfile(str(row["file_path"])):
        return False
    with _locks_guard:
        if otf_id in _bg_inflight:
            return False
        _bg_inflight.add(otf_id)

    def _run():
        try:
            fetch_audio(db, row, cache_dir=cache_dir, downloader=downloader)
        except Exception as exc:  # noqa: BLE001
            logger.debug("background OTF cache fill failed for otf-%s: %s", otf_id, exc)
        finally:
            with _locks_guard:
                _bg_inflight.discard(otf_id)

    t = threading.Thread(target=_run, name=f"otf-cache-{otf_id}", daemon=True)
    t.start()
    return True


def fetch_audio(
    db,
    row: Dict[str, Any],
    *,
    cache_dir: Optional[str] = None,
    downloader: Optional[Callable[[Dict[str, Any], str], Optional[str]]] = None,
) -> Optional[str]:
    """return a local audio file for ``row``, downloading it on the fly if needed."""
    otf_id = int(row["id"])
    with _lock_for(otf_id):
        fresh = get_track(db, otf_id) or row
        existing = fresh.get("file_path")
        if existing and os.path.isfile(existing):
            return existing

        target_dir = cache_dir or default_cache_dir(db)
        os.makedirs(target_dir, exist_ok=True)
        dl = downloader or _default_downloader
        try:
            path = dl(fresh, target_dir)
        except Exception as exc:  # noqa: BLE001
            logger.warning("on-the-fly download failed for otf-%s: %s", otf_id, exc)
            return None

        if not path or not os.path.isfile(path) or os.path.getsize(path) <= 0:
            return None

        size = os.path.getsize(path)
        suffix = os.path.splitext(path)[1].lstrip(".").lower() or "mp3"
        with _conn(db) as conn:
            conn.execute(
                "UPDATE subsonic_otf_tracks SET file_path = ?, file_size = ?, suffix = ? WHERE id = ?",
                (path, int(size), suffix, otf_id),
            )
            conn.commit()
        return path


def record_play(
    db,
    otf_id: int,
    *,
    same_listen_ok: bool = False,
    source: str = "stream",
    stream_dedup_s: float = 30.0,
) -> Optional[Dict[str, Any]]:
    """count a play.

    ``source='stream'``: a stream start. another one within the song's length
    (``stream_dedup_s`` at least) is a preload, a retry or a restart and counts
    once, so a song is never wished without being heard (#2460, #3115).

    ``source='scrobble'``: a completed listen reported by the app. if this
    song's previous count came from a stream start, settle that listen to
    ``scrobble`` without incrementing again so a preloaded track or the app's
    first scrobble is not double-counted (#2433, #2460). subsequent scrobbles
    always count as replays.

    ``same_listen_ok``: legacy flag kept for direct callers that pass no
    ``source``; suppresses a duplicate within one song length plus a minute.
    """
    now = time.time()
    src = "scrobble" if source == "scrobble" else "stream"
    with _conn(db) as conn:
        ensure_table(conn.cursor())
        cur = conn.execute(
            "SELECT last_played_at, last_play_source, duration_ms "
            "FROM subsonic_otf_tracks WHERE id = ?",
            (int(otf_id),),
        ).fetchone()
        if not cur:
            return None
        last_at = cur["last_played_at"]
        last_src = cur["last_play_source"]
        if src == "scrobble":
            if last_src == "stream":
                conn.execute(
                    "UPDATE subsonic_otf_tracks "
                    "SET last_play_source = 'scrobble', last_played_at = ? WHERE id = ?",
                    (now, int(otf_id)),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM subsonic_otf_tracks WHERE id = ?", (int(otf_id),)
                ).fetchone()
                return dict(row) if row else None
        elif same_listen_ok:
            if last_at:
                window = max(int(cur["duration_ms"] or 0) / 1000.0, 120.0) + 60.0
                if now - float(last_at) <= window:
                    row = conn.execute(
                        "SELECT * FROM subsonic_otf_tracks WHERE id = ?", (int(otf_id),)
                    ).fetchone()
                    return dict(row) if row else None
        elif last_at and last_src == "stream" and (
                now - float(last_at)) <= max(float(stream_dedup_s), int(cur["duration_ms"] or 0) / 1000.0):
            row = conn.execute(
                "SELECT * FROM subsonic_otf_tracks WHERE id = ?", (int(otf_id),)
            ).fetchone()
            return dict(row) if row else None

        conn.execute(
            "UPDATE subsonic_otf_tracks "
            "SET play_count = play_count + 1, last_played_at = ?, last_play_source = ? "
            "WHERE id = ?",
            (now, src, int(otf_id)),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM subsonic_otf_tracks WHERE id = ?", (int(otf_id),)
        ).fetchone()
        return dict(row) if row else None


def mark_promoted(db, otf_id: int) -> bool:
    """mark a virtual track as appreciated/promoted. returns True if newly promoted."""
    with _conn(db) as conn:
        ensure_table(conn.cursor())
        cur = conn.execute(
            "UPDATE subsonic_otf_tracks SET promoted = 1 WHERE id = ? AND promoted = 0",
            (int(otf_id),),
        )
        conn.commit()
        return cur.rowcount > 0


def prune_expired(db, ttl: int = DEFAULT_TTL_DAYS, *, now: Optional[float] = None) -> int:
    """delete temporary audio files and stale unplayed rows for expired unpromoted tracks."""
    cutoff = (now if now is not None else time.time()) - clamp_ttl_days(ttl) * 86400.0
    removed = 0
    with _conn(db) as conn:
        ensure_table(conn.cursor())
        rows = conn.execute(
            """
            SELECT id, file_path FROM subsonic_otf_tracks
            WHERE promoted = 0
              AND file_path IS NOT NULL
              AND file_path != ''
              AND COALESCE(last_played_at, created_at) < ?
            """,
            (cutoff,),
        ).fetchall()
        for r in rows:
            fp = r["file_path"]
            if fp and os.path.isfile(fp):
                try:
                    os.remove(fp)
                except OSError as exc:
                    logger.debug("could not remove expired otf file %s: %s", fp, exc)
            conn.execute(
                "UPDATE subsonic_otf_tracks SET file_path = NULL, file_size = 0 WHERE id = ?",
                (r["id"],),
            )
            removed += 1

        # Also prune stale unplayed rows so search/radio registrations never grow unbounded
        cur = conn.execute(
            """
            DELETE FROM subsonic_otf_tracks
            WHERE promoted = 0
              AND play_count = 0
              AND (file_path IS NULL OR file_path = '')
              AND created_at < ?
            """,
            (cutoff,),
        )
        pruned_rows = cur.rowcount or 0
        if removed or pruned_rows:
            conn.commit()
    return removed + pruned_rows


def maybe_prune(db, cfg_get: Callable[..., Any]) -> None:
    """lazily prune expired temp files and stale unplayed rows at most once an hour."""
    global _last_prune_ts
    now = time.time()
    if now - _last_prune_ts < _PRUNE_INTERVAL_S:
        return
    _last_prune_ts = now
    try:
        prune_expired(db, ttl_days(cfg_get), now=now)
    except Exception as exc:  # noqa: BLE001
        logger.debug("lazy otf prune failed: %s", exc)


def primary_twin(row: Dict[str, Any], *, timeout_s: float = _DEFAULT_SEARCH_TIMEOUT_S) -> Optional[Dict[str, Any]]:
    """the same song on the primary metadata source, for a catalogue
    (deezer) song when the primary is another source (#2868). deezer
    romanises names the primary keeps in their own script (彩糸乃七 is
    "Saishinonana" there), and a wish with deezer's names filed the song
    under a second artist. the same title, within 2 s, and the same artist or
    album; None when there's no such song, or more than one, or no answer in
    time (the deezer names stand then, as before)"""
    if str(row.get("provider") or "").strip().lower() != "deezer":
        return None
    title = str(row.get("title") or "").strip()
    length = int(row.get("duration_ms") or 0)
    if not title or length <= 0:
        return None

    def _run() -> Optional[Dict[str, Any]]:
        from core.library2.song_search import fold
        from core.metadata.registry import get_client_for_source, get_primary_source
        from core.search.sources import search_kind
        primary = get_primary_source()
        if not primary or primary == "deezer":
            return None
        client = get_client_for_source(primary)
        if client is None:
            return None
        want_artists = {fold(a) for a in (row_artists(row) or [row.get("artist") or ""]) if a}
        want_album = fold(row.get("album") or "")
        hits = []
        for item in search_kind(client, title, "tracks", primary, limit=20) or []:
            if not isinstance(item, dict) or fold(item.get("name") or item.get("title")) != fold(title):
                continue
            if not same_length(item.get("duration_ms"), length):
                continue
            album_val = item.get("album")
            album = str(album_val.get("name") or "") if isinstance(album_val, dict) else str(album_val or "")
            names = artist_names(item.get("artists")) or [str(item.get("artist") or "")]
            if not ({fold(n) for n in names} & want_artists or (want_album and fold(album) == want_album)):
                continue
            hits.append({"artists": [n for n in names if n], "album": album,
                         "provider": str(item.get("source") or primary).strip().lower(),
                         "provider_id": str(item.get("id") or "") or None})
        # the same recording listed twice (single and album) still names one artist
        if not hits or len({tuple(h["artists"]) for h in hits}) != 1:
            return None
        return hits[0]

    fut = _search_pool.submit(_run)
    try:
        return fut.result(timeout=max(0.5, float(timeout_s)))
    except FuturesTimeoutError:
        logger.debug("primary twin lookup timed out for %r", title)
    except Exception as exc:  # noqa: BLE001
        logger.debug("primary twin lookup failed for %r: %s", title, exc)
    return None


def default_otf_search(
    query: str,
    limit: int = 10,
    *,
    timeout_s: float = _DEFAULT_SEARCH_TIMEOUT_S,
) -> List[Dict[str, Any]]:
    """Catalogue search hook for Subsonic search3/search2 (#2422).

    Uses the configured primary metadata source (with automatic fallback to
    Deezer/iTunes so it works without Spotify Premium) and runs under a strict
    timeout so music-app search never stalls.

    A source answers one page of 50. A longer list goes on with Deezer, which
    needs no key and pages (#3124): the first 50 stay where they were, so an
    app's next page carries on from its last.
    """
    q = str(query or "").strip()
    if len(q) < _MIN_EXTERNAL_QUERY_LEN or limit <= 0:
        return []

    found: List[Dict[str, Any]] = []        # what there is when the time runs out

    def _run_search() -> None:
        from core.metadata.registry import get_client_for_source, get_primary_source
        from core.search.sources import search_kind

        primary = get_primary_source()
        sources_to_try: List[str] = [primary]
        for fallback in ("deezer", "itunes"):
            if fallback not in sources_to_try:
                sources_to_try.append(fallback)

        for src in sources_to_try:
            try:
                client = get_client_for_source(src)
                if client is None:
                    continue
                # as many as the page needs, with room for the duplicates
                # search_unowned drops: the search stopped at 10 (#2867)
                items = search_kind(client, q, "tracks", src, limit=min(50, limit + 10)) or []
            except Exception as exc:  # noqa: BLE001
                logger.debug("otf catalogue search failed on %s: %s", src, exc)
                continue
            # all of them: search_unowned drops duplicates and stops at its
            # limit. cut here first, a duplicate left the page short
            found.extend(_search_hits(items, src))
            if found:
                break
        if not found or limit + 10 <= 50 or done.is_set():
            return
        deezer = get_client_for_source("deezer")
        more = getattr(deezer, "search_tracks_from", None)
        for start in range(0, _SEARCH_MOST, _SEARCH_PAGE):
            if more is None or done.is_set() or len(found) >= min(_SEARCH_MOST, limit + 10):
                return
            page = more(q, start, _SEARCH_PAGE)
            found.extend(_search_hits(
                [{**vars(t), "artist": ", ".join(t.artists or [])} for t in page], "deezer"))
            if len(page) < _SEARCH_PAGE:
                return

    done = threading.Event()
    fut = _search_pool.submit(_run_search)
    try:
        fut.result(timeout=max(0.5, float(timeout_s)))
    except FuturesTimeoutError:
        logger.debug("otf catalogue search timed out after %.1fs for %r", timeout_s, q)
    except Exception as exc:  # noqa: BLE001
        logger.debug("otf catalogue search error for %r: %s", q, exc)
    done.set()
    return list(found)


def _search_hits(items: Iterable[Any], src: str) -> List[Dict[str, Any]]:
    """a source's search answer as the songs search_unowned files"""
    out: List[Dict[str, Any]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("name") or item.get("title") or "").strip()
        if not title:
            continue
        artist = str(item.get("artist") or "").strip()
        if not artist:
            artists = item.get("artists") or []
            if isinstance(artists, list) and artists:
                first = artists[0]
                artist = str(first.get("name") if isinstance(first, dict) else first).strip()
        item_src = str(item.get("source") or src).strip().lower()
        item_id = str(item.get("id") or "").strip() or None
        album_val = item.get("album")
        album = str(album_val.get("name") or "") if isinstance(album_val, dict) else str(album_val or "")
        cover_url = item.get("image_url") or item.get("cover_url") or item.get("album_cover_url")
        if not cover_url and isinstance(album_val, dict):
            imgs = album_val.get("images") or []
            if isinstance(imgs, list) and imgs and isinstance(imgs[0], dict):
                cover_url = imgs[0].get("url")
        out.append({
            "title": title,
            "artist": artist,
            "artists": artist_names(item.get("artists")),
            "album": album,
            "duration_ms": int(item.get("duration_ms") or 0),
            "provider": item_src,
            "provider_id": item_id,
            "spotify_id": item_id if item_src == "spotify" else None,
            "cover_url": cover_url or None,
            "release_year": _parse_year(item.get("release_date")),
        })
    return out


def search_unowned(
    conn,
    db,
    query: str,
    limit: int = 10,
    *,
    owned_pairs: Optional[Set[tuple]] = None,
    external_search: Optional[Callable[[str, int], List[Dict[str, Any]]]] = None,
    profile_id: Optional[int] = None,
    skip: int = 0,
) -> List[Dict[str, Any]]:
    """find unowned tracks from mirrored playlists (and optional external search)
    matching ``query``, register them as virtual tracks, and return Subsonic song dicts.

    ``limit`` counts from the first hit, ``skip`` leaves out the ones an
    earlier page showed: they're counted, not filed again (#3124)"""
    q = str(query or "").strip()
    if not q or limit <= 0:
        return []
    seen = _Seen(owned_pairs or ())
    results: List[Dict[str, Any]] = []
    skipped = 0
    like = f"%{q}%"

    # 1. unowned rows sitting in mirrored/discover playlists (profile-scoped when available)
    rows = []
    if profile_id is not None:
        try:
            rows = conn.execute(
                """
                SELECT mpt.track_name, mpt.artist_name, mpt.album_name,
                       mpt.duration_ms, mpt.source_track_id, mpt.image_url,
                       mp.source AS provider, MAX(mpt.extra_data) AS extra_data
                FROM mirrored_playlist_tracks mpt
                JOIN mirrored_playlists mp ON mp.id = mpt.playlist_id
                WHERE mp.profile_id = ?
                  AND COALESCE(mp.is_request_list, 0) = 0
                  AND (mpt.track_name LIKE ? OR mpt.artist_name LIKE ? OR mpt.album_name LIKE ?)
                GROUP BY 1, 2, 3, 4, 5, 6, 7
                LIMIT ?
                """,
                (int(profile_id), like, like, like, limit * 3),
            ).fetchall()
        except Exception:  # noqa: BLE001
            rows = []
    if not rows and profile_id is None:
        try:
            rows = conn.execute(
                """
                SELECT DISTINCT track_name, artist_name, album_name, duration_ms,
                                source_track_id, image_url
                FROM mirrored_playlist_tracks
                WHERE (track_name LIKE ? OR artist_name LIKE ? OR album_name LIKE ?)
                LIMIT ?
                """,
                (like, like, like, limit * 3),
            ).fetchall()
        except Exception:  # noqa: BLE001
            try:
                rows = conn.execute(
                    """
                    SELECT DISTINCT track_name, artist_name, album_name, duration_ms, source_track_id
                    FROM mirrored_playlist_tracks
                    WHERE (track_name LIKE ? OR artist_name LIKE ? OR album_name LIKE ?)
                    LIMIT ?
                    """,
                    (like, like, like, limit * 3),
                ).fetchall()
            except Exception:  # noqa: BLE001
                rows = []

    for r in rows:
        rd = dict(r)
        title = (rd.get("track_name") or "").strip()
        artist = (rd.get("artist_name") or "").strip()
        if not title or not seen.add(artist, title):
            continue
        if skipped < skip:
            skipped += 1
            continue
        prov = str(rd.get("provider") or "").strip().lower() or None
        src_id = rd.get("source_track_id")
        otf = register_track(
            db,
            title=title,
            artist=artist,
            album=rd.get("album_name") or "",
            duration_ms=int(rd.get("duration_ms") or 0),
            spotify_id=src_id if (not prov or prov == "spotify") else None,
            provider=prov,
            provider_id=src_id if prov else None,
            cover_url=rd.get("image_url"),
            artists=stored_source_artists(rd),   # its guests, as on the playlist's page (#3118)
        )
        lib_ids = lookup_library_ids(conn, artist, rd.get("album_name") or "")
        results.append(to_subsonic_song(otf, library_ids=lib_ids))
        if skipped + len(results) >= limit:
            return results

    # 2. optional external catalogue search hook
    if external_search and len(q) >= _MIN_EXTERNAL_QUERY_LEN:
        try:
            ext = external_search(q, limit - skipped - len(results)) or []
        except Exception as exc:  # noqa: BLE001
            logger.debug("external otf search failed: %s", exc)
            ext = []
        for item in ext:
            title = str(item.get("title") or item.get("name") or "").strip()
            artist = str(item.get("artist") or "").strip()
            if not title or not seen.add(artist, title):
                continue
            if skipped < skip:
                skipped += 1
                continue
            album = str(item.get("album") or "")
            prov = item.get("provider") or item.get("source")
            pid = item.get("provider_id")
            sp_id = item.get("spotify_id")
            otf = register_track(
                db,
                title=title,
                artist=artist,
                album=album,
                duration_ms=int(item.get("duration_ms") or 0),
                spotify_id=sp_id,
                provider=prov,
                provider_id=pid,
                release_year=item.get("release_year") or item.get("release_date"),
                cover_url=item.get("cover_url") or item.get("image_url"),
                artists=item.get("artists"),
            )
            lib_ids = lookup_library_ids(conn, artist, album)
            results.append(to_subsonic_song(otf, library_ids=lib_ids))
            if skipped + len(results) >= limit:
                break

    return results


def _pool_row_provider_id(row: Dict[str, Any]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    src = str(row.get("source") or "spotify").strip().lower()
    if src == "deezer" and row.get("deezer_track_id"):
        return "deezer", str(row["deezer_track_id"]), None
    if src == "itunes" and row.get("itunes_track_id"):
        return "itunes", str(row["itunes_track_id"]), None
    if row.get("spotify_track_id"):
        return "spotify", str(row["spotify_track_id"]), str(row["spotify_track_id"])
    if row.get("deezer_track_id"):
        return "deezer", str(row["deezer_track_id"]), None
    if row.get("itunes_track_id"):
        return "itunes", str(row["itunes_track_id"]), None
    return src or None, None, None


def similar_unowned(
    conn,
    db,
    *,
    seed_artist_name: str,
    seed_genres: Optional[Iterable[str]] = None,
    profile_id: int = 1,
    limit: int = 10,
    owned_pairs: Optional[Set[tuple]] = None,
) -> List[Dict[str, Any]]:
    """Pick unowned discovery tracks for radio/instant mix from stored DB tables (#2425).

    Zero live network calls:
      Tier 1: discovery_pool tracks by artists in ``similar_artists`` for the seed artist.
      Tier 2: discovery_pool tracks sharing any of the seed's genres.
    """
    if limit <= 0 or conn is None:
        return []
    seen = _Seen(owned_pairs or ())
    candidates: List[Dict[str, Any]] = []
    seed_a = str(seed_artist_name or "").strip().lower()

    # Tier 1: similar_artists -> discovery_pool
    # similar_artists.source_artist_id stores external provider IDs (Spotify/MB/Deezer/iTunes)
    # as well as occasional local IDs, so gather all known IDs for the seed artist.
    if seed_a:
        source_ids: Set[str] = {seed_a}
        try:
            a_rows = conn.execute(
                "SELECT id, spotify_id, musicbrainz_id, external_ids FROM lib2_artists WHERE LOWER(name) = ? LIMIT 5",
                (seed_a,),
            ).fetchall()
            for ar in a_rows:
                ard = dict(ar)
                if ard.get("id") is not None:
                    source_ids.add(str(ard["id"]))
                for col in ("spotify_id", "musicbrainz_id"):
                    v = str(ard.get(col) or "").strip()
                    if v:
                        source_ids.add(v.lower())
                raw_ext = ard.get("external_ids")
                if raw_ext:
                    try:
                        ext_map = json.loads(raw_ext) if isinstance(raw_ext, str) else raw_ext
                        if isinstance(ext_map, dict):
                            for val in ext_map.values():
                                sv = str(val or "").strip()
                                if sv:
                                    source_ids.add(sv.lower())
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("external_ids parse skipped: %s", exc)
        except Exception as exc:  # noqa: BLE001
            logger.debug("similar_unowned artist lookup skipped: %s", exc)

        try:
            ph = ",".join("?" for _ in source_ids)
            sim_rows = conn.execute(
                f"""
                SELECT DISTINCT LOWER(similar_artist_name) AS sim_name
                FROM similar_artists
                WHERE profile_id = ?
                  AND LOWER(source_artist_id) IN ({ph})
                ORDER BY similarity_rank ASC, occurrence_count DESC
                LIMIT 40
                """,
                (int(profile_id), *source_ids),
            ).fetchall()
            sim_names = [r["sim_name"] for r in sim_rows if r["sim_name"]]
        except Exception:  # noqa: BLE001
            sim_names = []

        if sim_names:
            placeholders = ",".join("?" for _ in sim_names)
            try:
                pool_rows = conn.execute(
                    f"""
                    SELECT track_name, artist_name, album_name, album_cover_url,
                           duration_ms, release_date, source,
                           spotify_track_id, deezer_track_id, itunes_track_id, track_data_json
                    FROM discovery_pool
                    WHERE profile_id = ?
                      AND LOWER(artist_name) IN ({placeholders})
                    ORDER BY popularity DESC
                    LIMIT ?
                    """,
                    (int(profile_id), *sim_names, limit * 4),
                ).fetchall()
                tier1 = [dict(r) for r in pool_rows]
                random.shuffle(tier1)
                candidates.extend(tier1)
            except Exception as exc:  # noqa: BLE001
                logger.debug("similar_unowned tier 1 query skipped: %s", exc)

    # Tier 2: discovery_pool matching seed genres
    norm_genres = [str(g).strip().lower() for g in (seed_genres or ()) if str(g).strip()]
    if len(candidates) < limit * 2 and norm_genres:
        try:
            genre_rows = conn.execute(
                """
                SELECT track_name, artist_name, album_name, album_cover_url,
                       duration_ms, release_date, source, artist_genres,
                       spotify_track_id, deezer_track_id, itunes_track_id, track_data_json
                FROM discovery_pool
                WHERE profile_id = ?
                  AND artist_genres IS NOT NULL
                  AND artist_genres != ''
                ORDER BY popularity DESC
                LIMIT 200
                """,
                (int(profile_id),),
            ).fetchall()
            tier2: List[Dict[str, Any]] = []
            genre_set = set(norm_genres)
            for r in genre_rows:
                rd = dict(r)
                raw_g = rd.get("artist_genres") or ""
                try:
                    parsed = json.loads(raw_g)
                    row_genres = {str(x).strip().lower() for x in parsed if str(x).strip()}
                except Exception:  # noqa: BLE001
                    row_genres = {p.strip().lower() for p in str(raw_g).split(",") if p.strip()}
                if row_genres & genre_set:
                    tier2.append(rd)
            random.shuffle(tier2)
            candidates.extend(tier2)
        except Exception as exc:  # noqa: BLE001
            logger.debug("similar_unowned tier 2 query skipped: %s", exc)

    results: List[Dict[str, Any]] = []
    for item in candidates:
        title = str(item.get("track_name") or "").strip()
        artist = str(item.get("artist_name") or "").strip()
        if not title or not artist or not seen.add(artist, title):
            continue
        prov, pid, sp_id = _pool_row_provider_id(item)
        album = str(item.get("album_name") or "")
        otf = register_track(
            db,
            title=title,
            artist=artist,
            album=album,
            duration_ms=int(item.get("duration_ms") or 0),
            spotify_id=sp_id,
            provider=prov,
            provider_id=pid,
            release_year=item.get("release_date"),
            cover_url=item.get("album_cover_url"),
            artists=stored_source_artists(item),   # every artist, for a promote (#2497)
        )
        lib_ids = lookup_library_ids(conn, artist, album)
        results.append(to_subsonic_song(otf, library_ids=lib_ids))
        if len(results) >= limit:
            break
    return results

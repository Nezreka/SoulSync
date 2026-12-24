"""Wishlist controller helpers for Flask-style endpoints."""

from __future__ import annotations

import json
import pickle
import re
import sqlite3
import threading
import time
import functools
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from core.metadata import normalize_image_url
from core.metadata.artwork import is_internal_image_host, is_soulsync_image_url
from core.wishlist.reporting import count_wishlist_tracks_by_category
from core.wishlist.selection import prepare_wishlist_tracks_for_display
from core.wishlist.service import get_wishlist_service
from core.wishlist.state import get_wishlist_cycle as _get_wishlist_cycle
from core.wishlist.state import set_wishlist_cycle as _set_wishlist_cycle
from utils.logging_config import get_logger


module_logger = get_logger("wishlist.routes")
logger = module_logger


@dataclass
class WishlistRouteRuntime:
    """Dependencies needed to service wishlist HTTP endpoints outside the controller."""

    get_music_database: Callable[[], Any]
    profile_id: int
    download_batches: Dict[str, Dict[str, Any]]
    download_tasks: Dict[str, Dict[str, Any]]
    tasks_lock: Any
    is_wishlist_actually_processing: Callable[[], bool]
    reset_wishlist_processing_state: Callable[[], None]
    add_activity_item: Callable[[Any, Any, Any, Any], Any]
    active_server: str
    logger: Any = module_logger
    get_next_run_seconds: Callable[[str], int] | None = None
    thread_factory: Callable[..., Any] = threading.Thread


def _bare_wishlist_track_id(value: Any) -> str:
    return str(value or "").split("::", 1)[0]


def _wishlist_descriptors_for_ids(
    tracks: list[dict[str, Any]], track_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Return pre-delete rows represented by the requested wishlist keys.

    A composite ``track::album`` request is exact. A legacy bare request keeps
    its historical all-releases behavior because the database removal method
    still treats it as a wildcard.
    """
    wanted = [str(track_id or "") for track_id in track_ids or []]
    descriptors = []
    for track in tracks:
        if not isinstance(track, dict):
            continue
        row_key = str(
            track.get("spotify_track_id") or track.get("track_id") or track.get("id")
        )
        matches = track_ids is None or any(
            row_key == requested if "::" in requested
            else _bare_wishlist_track_id(row_key) == _bare_wishlist_track_id(requested)
            for requested in wanted
        )
        if matches:
            descriptors.append(track)
    return descriptors


def _load_wishlist_descriptors(service: Any, profile_id: int) -> list[dict[str, Any]]:
    loader = getattr(service, "get_wishlist_tracks_for_download", None)
    if not callable(loader):
        return []
    try:
        return [
            row for row in loader(profile_id=profile_id)
            if isinstance(row, dict)
        ]
    except Exception:  # noqa: BLE001 - removal must remain fail-open
        return []


def _sync_user_wishlist_removal(
    runtime: WishlistRouteRuntime,
    service: Any,
    descriptors: list[dict[str, Any]],
) -> None:
    """Best-effort Library-v2 reverse edge for HTTP/user removals only."""
    if not descriptors:
        return
    db = getattr(service, "database", None)
    if db is None:
        getter = getattr(runtime, "get_music_database", None)
        db = getter() if callable(getter) else None
    if db is None:
        return
    try:
        from core.settings import config_manager
        from core.library2.monitor_sync import sync_wishlist_removal
        sync_wishlist_removal(
            db,
            config_manager,
            descriptors,
            profile_id=runtime.profile_id,
        )
    except Exception as exc:  # noqa: BLE001
        runtime.logger.debug("wishlist reverse-sync skipped: %s", exc)


def _build_album_images(album: Dict[str, Any]) -> list[dict[str, Any]]:
    if isinstance(album.get("images"), list) and album.get("images"):
        return list(album["images"])
    if album.get("image_url"):
        return [{"url": album["image_url"], "height": 640, "width": 640}]
    return []


def _build_track_data(track: Dict[str, Any], album: Dict[str, Any]) -> Dict[str, Any]:
    """Project a wishlist-modal add payload into the canonical
    wishlist track shape.

    Pre-fix this used default values (``track_number=1``,
    ``disc_number=1``, ``total_tracks=1``, ``release_date=''``) when
    the upstream UI omitted a field. That silently poisoned every
    wishlist row added from the library "add to wishlist" modal:
    track_number locked to 1 regardless of source position, year
    dropped from folder paths because release_date was empty. The
    library modal flow is what's used for "add this album's missing
    tracks to wishlist" and "add this playlist to wishlist" bulk
    actions — the most common user path, so the regression was
    everywhere.

    Now preserve missing values explicitly (None for numeric
    positions, omit-or-empty for release_date) so the downstream
    import pipeline can detect-and-recover via
    ``core/imports/track_number.py:resolve_track_number`` instead
    of locking to 1.
    """
    album_images = _build_album_images(album)
    return {
        "id": track.get("id"),
        "name": track.get("name"),
        "artists": track.get("artists", []),
        "album": {
            "id": album.get("id"),
            "name": album.get("name"),
            "artists": album.get("artists", []),
            "images": album_images,
            "album_type": album.get("album_type", "album"),
            # the artist page's section, when the modal came from there
            "album_type_locked": bool(album.get("album_type_locked")),
            # release_date stays as whatever the upstream sent
            # (including '' when truly unknown). Path template
            # gracefully omits the year when empty; we don't fake
            # a date.
            "release_date": album.get("release_date", ""),
            # total_tracks=None preserves "we don't know"; UI uses
            # this for category classification + path math. Pre-fix
            # default of 1 mislabelled multi-track albums as singles.
            "total_tracks": album.get("total_tracks"),
        },
        "duration_ms": track.get("duration_ms", 0),
        # Numeric positions: None when missing, not 1.
        "track_number": track.get("track_number"),
        "disc_number": track.get("disc_number"),
        "explicit": track.get("explicit", False),
        "popularity": track.get("popularity", 0),
        "preview_url": track.get("preview_url"),
        "external_urls": track.get("external_urls", {}),
    }


def _build_spotify_track_data(track: Dict[str, Any], album: Dict[str, Any]) -> Dict[str, Any]:
    """Backward-compatible wrapper for `_build_track_data`."""
    return _build_track_data(track, album)


def _load_track_spotify_data(track: Dict[str, Any]) -> Dict[str, Any]:
    spotify_data = track.get("spotify_data", {})
    if isinstance(spotify_data, str):
        try:
            spotify_data = json.loads(spotify_data)
        except Exception:
            spotify_data = {}
    if not isinstance(spotify_data, dict):
        spotify_data = {}
    return spotify_data


def _album_lookup_id(spotify_data: Dict[str, Any]) -> tuple[str | None, Dict[str, Any]]:
    album_data = spotify_data.get("album") or {}
    if not isinstance(album_data, dict):
        album_data = {}

    track_album_id = album_data.get("id")
    if not track_album_id:
        album_name = album_data.get("name", "Unknown Album")
        artists = spotify_data.get("artists", [])
        if isinstance(artists, list) and artists and isinstance(artists[0], dict):
            artist_name = artists[0].get("name", "Unknown Artist")
        elif isinstance(artists, list) and artists and isinstance(artists[0], str):
            artist_name = artists[0]
        else:
            artist_name = "Unknown Artist"
        custom_id = f"{album_name}_{artist_name}"
        track_album_id = re.sub(r"[^a-zA-Z0-9\s_-]", "", custom_id)
        track_album_id = re.sub(r"\s+", "_", track_album_id).lower()

    return track_album_id, album_data


def process_wishlist_api(
    runtime: WishlistRouteRuntime,
    *,
    start_processing: Callable[[], None],
) -> tuple[Dict[str, Any], int]:
    """Trigger wishlist processing in the background."""
    try:
        if runtime.is_wishlist_actually_processing():
            return {"success": False, "error": "Wishlist processing already in progress"}, 409

        thread = runtime.thread_factory(target=start_processing, daemon=True)
        thread.start()
        return {"success": True, "message": "Wishlist processing started"}, 200
    except Exception as exc:
        runtime.logger.error("Error starting wishlist processing: %s", exc)
        return {"success": False, "error": str(exc)}, 500


def get_wishlist_count(runtime: WishlistRouteRuntime) -> tuple[Dict[str, Any], int]:
    """Return the current wishlist count for the active profile."""
    try:
        count = get_wishlist_service().get_wishlist_count(profile_id=runtime.profile_id)
        return {"count": count}, 200
    except Exception as exc:
        runtime.logger.error("Error getting wishlist count: %s", exc)
        return {"error": str(exc)}, 500


# the counts behind /api/wishlist/stats, per profile (#2603). on a big wishlist
# they take a while, and the page, its live poll and the downloads page all
# ask: one read answers everyone asking at once, and it's reused while the
# rows are unchanged. "unchanged" covers more than their count and newest id
# (#2707): a retry, a new failure, a fixed match or an upgrade mark moves the
# retry total, the newest attempt or a column's summed length, all read
# without parsing any json. the photos the page asks for a chunk at a time
# read the whole wishlist again every time the reuse ran out
_STATS_TTL_S = 60.0
_stats_lock = threading.Lock()
_stats_cache: Dict[tuple, tuple] = {}     # (db, profile) -> (at, fingerprint, tracks)
_stats_inflight: Dict[tuple, threading.Event] = {}

# a column's length without reading it (#2649): octet_length takes the size
# from the record header (sqlite 3.43+), where length() reads every row's
# json, hundreds of MB on a big wishlist, on every request
_BYTES = "octet_length" if sqlite3.sqlite_version_info >= (3, 43, 0) else "length"


def _rows_fingerprint(service, profile_id: int) -> Optional[tuple]:
    """what the profile's wishlist rows look like (count, newest id, retry
    total, newest attempt, summed lengths), or None"""
    database = getattr(service, "database", None)
    connect = getattr(database, "_get_connection", None)
    if not callable(connect):
        return None
    try:
        with connect() as conn:
            try:
                row = conn.execute(
                    "SELECT COUNT(*), COALESCE(MAX(id), 0), TOTAL(retry_count), MAX(last_attempted), "
                    f"TOTAL({_BYTES}(spotify_data)), TOTAL({_BYTES}(failure_reason)), "
                    f"TOTAL({_BYTES}(source_info)) "
                    "FROM wishlist_tracks WHERE profile_id = ?", (profile_id,)).fetchone()
            except sqlite3.OperationalError:  # a table without those columns
                row = conn.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM wishlist_tracks "
                                   "WHERE profile_id = ?", (profile_id,)).fetchone()
        return tuple(row) if row else None
    except Exception:  # noqa: BLE001 - no fingerprint: read it fresh
        return None


def _shared_read(kind: str, profile_id: int, read: Any) -> list:
    """one read of a profile's wishlist rows, shared (#2603, #2615).

    ``kind`` names what is read (the stats' rows, the page's rows). everyone
    asking at once waits for one reader, and the answer is reused for a few
    seconds while the rows are unchanged (their count and newest id), so
    switching Albums / Singles or the live poll don't read it all again. a
    change made through these routes forgets it straight away
    (:func:`forget_wishlist_reads`). callers get their own copy.
    """
    service = get_wishlist_service()
    # the db file, not the object: an object's id is reused once it's freed
    database = getattr(service, "database", None)
    where = getattr(database, "database_path", None) or getattr(database, "path", None)
    if where is None:
        return read(service)
    key = (str(where), profile_id, kind)
    while True:
        print_ = _rows_fingerprint(service, profile_id)
        with _stats_lock:
            hit = _stats_cache.get(key)
            if (hit and print_ is not None and hit[1] == print_
                    and time.monotonic() - hit[0] < _STATS_TTL_S):
                snapshot = hit[2]
                break
            snapshot = None
            waiting = _stats_inflight.get(key)
            if waiting is None:
                mine = _stats_inflight[key] = threading.Event()
                break
        # someone is reading it now: wait for theirs. a reader that failed
        # leaves no cache, so the loop reads it itself
        waiting.wait(timeout=120)
    if snapshot is not None:
        # each caller gets its own copy. the rows are kept pickled: one
        # C-level load per caller, where a deepcopy of a 20k-row wishlist in
        # and out of the cache took seconds of every request (#2649)
        return pickle.loads(snapshot)
    try:
        tracks = read(service)
        with _stats_lock:
            frozen = None
            if print_ is not None:
                try:
                    frozen = pickle.dumps(tracks, protocol=pickle.HIGHEST_PROTOCOL)
                except Exception:  # noqa: BLE001 - rows that won't pickle are read fresh
                    frozen = None
            if frozen is not None:
                _stats_cache[key] = (time.monotonic(), print_, frozen)
            else:
                _stats_cache.pop(key, None)
        return tracks
    finally:
        with _stats_lock:
            _stats_inflight.pop(key, None)
        mine.set()


def forget_wishlist_reads(profile_id: Optional[int] = None) -> None:
    """drop the shared reads (one profile's, or all): the rows just changed"""
    with _stats_lock:
        for key in list(_stats_cache):
            if profile_id is None or key[1] == profile_id:
                _stats_cache.pop(key, None)


def _forgets_reads(fn):
    """a route that changes the wishlist forgets the shared reads after it"""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        finally:
            forget_wishlist_reads()
    return wrapper


def _counted_tracks(profile_id: int) -> list:
    def read(service):
        counted = getattr(service, "get_wishlist_tracks_for_count", None)
        return (counted(profile_id=profile_id) if callable(counted)
                else service.get_wishlist_tracks_for_download(profile_id=profile_id))
    return _shared_read("count", profile_id, read)


def _display_tracks(profile_id: int, *, full: bool = False) -> list:
    """the page's rows: slim (no market lists, no album tracklist), or as
    stored with ``full`` (view=full, for a caller that wants them, #2649)"""
    def read(service):
        if full:
            return service.get_wishlist_tracks_for_download(profile_id=profile_id)
        try:
            return service.get_wishlist_tracks_for_download(profile_id=profile_id, slim=True)
        except TypeError:  # a service without the slim read
            return service.get_wishlist_tracks_for_download(profile_id=profile_id)
    return _shared_read("display-full" if full else "display", profile_id, read)


def _compact_display(profile_id: int, db: Any) -> Dict[str, Any]:
    """the page's rows, built once and shared (#2649): every row sanitized,
    its art made renderable, compacted, filed under albums or singles. the
    page reads a category a page at a time, and each page used to unpickle,
    sanitize and classify the whole wishlist again (seconds per page on 20k
    rows); now a page is a slice of this, until the rows change"""
    from core.wishlist.classification import classify_wishlist_track
    from core.wishlist.selection import compact_wishlist_track

    def read(_service):
        raw = _display_tracks(profile_id)
        prepared = prepare_wishlist_tracks_for_display(raw)
        tracks = prepared["tracks"]
        _enrich_wishlist_images(tracks, db, artists=False)
        out: Dict[str, Any] = {"all": [], "albums": [], "singles": [],
                               "stored_rows": len(raw), "duplicates_found": prepared["duplicates_found"]}
        for track in tracks:
            row = compact_wishlist_track(track)
            out["all"].append(row)
            out[classify_wishlist_track(track)].append(row)
        return out
    return _shared_read("compact", profile_id, read)


def _category_counts(profile_id: int) -> Dict[str, int]:
    """{singles, albums, total} for the stats, shared like the rows were.
    sqlite counts them out of the json (#2706); a service that can't, or a
    database without json functions, counts the rows as before."""
    service = get_wishlist_service()
    if callable(getattr(service, "count_wishlist_by_category", None)):
        counts = _shared_read("counts", profile_id,
                              lambda svc: svc.count_wishlist_by_category(profile_id=profile_id))
        if counts is not None:
            return counts
    return count_wishlist_tracks_by_category(_counted_tracks(profile_id))


def get_wishlist_stats(runtime: WishlistRouteRuntime, *, light: bool = False) -> tuple[Dict[str, Any], int]:
    """Return wishlist statistics for the UI. ``light`` leaves out the
    counts: the page's live poll only asks whether a run is going (#2706)."""
    try:
        counts = None if light else _category_counts(int(runtime.profile_id or 1))
        next_run_in_seconds = runtime.get_next_run_seconds("process_wishlist") if runtime.get_next_run_seconds else 0
        is_processing = runtime.is_wishlist_actually_processing()
        current_cycle = _get_wishlist_cycle(runtime.get_music_database)
        active_batches = 0
        with runtime.tasks_lock:
            active_batches = sum(
                1
                for batch in runtime.download_batches.values()
                if batch.get("playlist_id") == "wishlist"
                and batch.get("phase") not in ["complete", "error", "cancelled"]
            )

        payload = {
            **(counts or {}),
            "next_run_in_seconds": next_run_in_seconds,
            "is_auto_processing": is_processing,
            "current_cycle": current_cycle,
        }
        payload["active_batches"] = active_batches
        return payload, 200
    except Exception as exc:
        runtime.logger.error("Error getting wishlist stats: %s", exc)
        return {"error": str(exc)}, 500


def get_wishlist_cycle(runtime: WishlistRouteRuntime) -> tuple[Dict[str, Any], int]:
    """Return the current wishlist cycle."""
    try:
        cycle = _get_wishlist_cycle(runtime.get_music_database)
        return {"cycle": cycle}, 200
    except Exception as exc:
        runtime.logger.error("Error getting wishlist cycle: %s", exc)
        return {"error": str(exc)}, 500


def set_wishlist_cycle(runtime: WishlistRouteRuntime, cycle: str) -> tuple[Dict[str, Any], int]:
    """Persist the wishlist cycle."""
    try:
        if cycle not in ["albums", "singles"]:
            return {"error": "Invalid cycle. Must be 'albums' or 'singles'"}, 400

        _set_wishlist_cycle(runtime.get_music_database, cycle)
        runtime.logger.info("Wishlist cycle set to: %s", cycle)
        return {"success": True, "cycle": cycle}, 200
    except Exception as exc:
        runtime.logger.error("Error setting wishlist cycle: %s", exc)
        return {"error": str(exc)}, 500


def get_retry_profile(runtime: WishlistRouteRuntime) -> tuple[Dict[str, Any], int]:
    """The active wishlist retry profile plus every selectable profile."""
    try:
        from core.wishlist.retry_backoff import (
            get_active_retry_profile, list_retry_profiles, profile_to_json)
        database = runtime.get_music_database()
        profile = get_active_retry_profile(database)
        return {
            "success": True,
            "profile": profile_to_json(profile),
            "profiles": [profile_to_json(p) for p in list_retry_profiles(database)],
        }, 200
    except Exception as exc:
        runtime.logger.error("Error getting wishlist retry profile: %s", exc)
        return {"error": str(exc)}, 500


def set_retry_profile(runtime: WishlistRouteRuntime,
                      payload: Dict[str, Any]) -> tuple[Dict[str, Any], int]:
    """Set the active wishlist retry profile. An invalid body is a 400."""
    try:
        from core.wishlist.retry_backoff import set_active_retry_profile, profile_to_json
        try:
            profile = set_active_retry_profile(runtime.get_music_database(), payload or {})
        except ValueError as exc:
            return {"error": str(exc)}, 400
        runtime.logger.info("Wishlist retry profile set to: %s", profile["name"])
        return {"success": True, "profile": profile_to_json(profile)}, 200
    except Exception as exc:
        runtime.logger.error("Error setting wishlist retry profile: %s", exc)
        return {"error": str(exc)}, 500


def _needs_image_fix(url: str | None) -> bool:
    """True when an image URL won't render in the browser as-is — a media-server RELATIVE
    path (/library/.., /Items/.., /rest/..) or an internal/localhost host. Spotify/iTunes CDN
    URLs render directly and are left untouched, so already-working items never change.

    SoulSync's own endpoints (image proxy/cache, Library-v2 artwork) are already
    browser-facing and are explicitly NOT a fix target — `/api/library/v2/artwork/..`
    otherwise looks like a relative path and would be rewritten into a
    media-server URL by `normalize_image_url`."""
    if not url or not isinstance(url, str):
        return False
    # only a url with /api/ in it can be one of soulsync's own; a wishlist
    # holds tens of thousands of cdn urls, each parsed twice before (#2649)
    if '/api/' in url and is_soulsync_image_url(url):
        return False
    if url.startswith('/') and not url.startswith('//'):
        return True
    if url.startswith('http://') or url.startswith('https://'):
        scheme, _, rest = url.partition('://')
        host = rest.split('/', 1)[0].split('?', 1)[0].split('#', 1)[0]
        return _host_is_internal(scheme + '://' + host)
    return False


@functools.lru_cache(maxsize=4096)
def _host_is_internal(origin: str) -> bool:
    """is_internal_image_host for one scheme://host, asked once per host"""
    return is_internal_image_host(origin + '/')


# How many bind parameters one lookup may use. SQLite's compiled-in limit is
# 999 on older builds, and a wishlist with a few hundred distinct artists was
# close enough to it that a larger library would have started raising
# "too many SQL variables" inside the art enrichment.
_SQL_PARAM_CHUNK = 400


def _chunked(values: list[Any], size: int = _SQL_PARAM_CHUNK):
    for start in range(0, len(values), size):
        yield values[start:start + size]


def _row_source_info(track: dict[str, Any]) -> dict[str, Any]:
    """The row's `source_info`, which reaches us as a dict or as JSON text."""
    raw = track.get('source_info')
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return {}
    return raw if isinstance(raw, dict) else {}


def _first_usable_album_image(album: dict[str, Any]) -> str | None:
    images = album.get('images')
    if not isinstance(images, list):
        return None
    for img in images:
        url = img.get('url') if isinstance(img, dict) else img
        if isinstance(url, str) and url.strip():
            return url
    return None


def _lib2_artist_ids_for_tracks(conn, track_ids: list[int]) -> dict[int, int]:
    """lib2 track id -> its PRIMARY artist id, for the rows that have one."""
    mapping: dict[int, int] = {}
    for chunk in _chunked(track_ids):
        marks = ','.join('?' * len(chunk))
        rows = conn.execute(
            f"""SELECT ta.track_id, ta.artist_id
                  FROM lib2_track_artists ta
                 WHERE ta.track_id IN ({marks})
                 ORDER BY ta.track_id, ta.position""",
            chunk,
        ).fetchall()
        for row in rows:
            mapping.setdefault(int(row['track_id']), int(row['artist_id']))
    return mapping


def _lib2_album_image_urls(conn, album_ids: list[int]) -> dict[int, Any]:
    """lib2 album id -> stored image_url, fetched in bulk.

    Bulk because the alternative is one SELECT per row, and a Library-v2
    wishlist is hundreds of rows long — the production report had 373 of them.
    """
    found: dict[int, Any] = {}
    for chunk in _chunked(album_ids):
        marks = ','.join('?' * len(chunk))
        rows = conn.execute(
            f"SELECT id, image_url FROM lib2_albums WHERE id IN ({marks})", chunk,
        ).fetchall()
        for row in rows:
            found[int(row['id'])] = row['image_url']
    return found


def _lib2_artist_image_urls(conn, artist_ids: list[int]) -> dict[int, Any]:
    """lib2 artist id -> stored image_url, fetched in bulk."""
    found: dict[int, Any] = {}
    for chunk in _chunked(artist_ids):
        marks = ','.join('?' * len(chunk))
        rows = conn.execute(
            f"SELECT id, image_url FROM lib2_artists WHERE id IN ({marks})", chunk,
        ).fetchall()
        for row in rows:
            found[int(row['id'])] = row['image_url']
    return found


def _lib2_artists_by_name(conn, names: list[str]) -> dict[str, tuple[int, Any]]:
    """Folded artist name -> (lib2 artist id, stored image_url).

    Folded on `name_key` (the catalogue's own Unicode-aware key) with a
    lowercase fallback, because the previous exact-`name` match missed every
    artist whose wishlist spelling differed in case or diacritics from the
    catalogue's.
    """
    # `name_key` is additive; a database from before it existed must still get
    # photos rather than silently getting none.
    has_name_key = True
    try:
        has_name_key = any(
            row[1] == 'name_key'
            for row in conn.execute("PRAGMA table_info(lib2_artists)").fetchall()
        )
    except Exception:  # noqa: BLE001
        has_name_key = False

    found: dict[str, tuple[int, Any]] = {}
    for chunk in _chunked(names):
        marks = ','.join('?' * len(chunk))
        if has_name_key:
            # two indexed lookups, merged. third #1062 review G13-5: one OR
            # over LOWER(name) and COALESCE(name_key,'') scanned every artist
            # per 400 names (the COALESCE side has no index)
            seen_ids: set = set()
            rows = []
            for where in (f"LOWER(name) IN ({marks})", f"name_key IN ({marks})"):
                for row in conn.execute(
                        f"SELECT id, name, name_key, image_url FROM lib2_artists WHERE {where}",
                        chunk).fetchall():
                    if row['id'] not in seen_ids:
                        seen_ids.add(row['id'])
                        rows.append(row)
            keys_of = lambda row: (row['name_key'], row['name'])  # noqa: E731
        else:
            rows = conn.execute(
                f"SELECT id, name, image_url FROM lib2_artists "
                f"WHERE LOWER(name) IN ({marks})",
                chunk,
            ).fetchall()
            keys_of = lambda row: (row['name'],)  # noqa: E731
        for row in rows:
            for key in keys_of(row):
                if key:
                    found.setdefault(str(key).lower(), (int(row['id']), row['image_url']))
    return found


def _enrich_wishlist_images(
    tracks: list[dict[str, Any]], db: Any, *, artists: bool = True,
) -> tuple[dict[str, str], dict[str, str]]:
    """Make wishlist art browser-renderable using the library data we already have.

    Three jobs, all done on READ so rows already sitting in the wishlist are
    repaired without rewriting a single stored payload:

      1. Normalize each track's album.images[*].url that needs it (relative/internal only —
         CDN URLs are left as-is to avoid regressing items that already render).
      2. Backfill a cover for Library-v2 rows that have none. Those rows are
         written by ``core.library2.wishlist_mirror`` and, before this, carried
         no ``album.images`` at all — 373 of 611 rows in the production report
         had no album image of any kind, 100% correlated with that origin. The
         cover is resolved from ``source_info.lib2_album_id`` via
         ``core.library2.wishlist_art``.
      3. Build an artist-name -> photo map for the UI. Resolution goes through
         Library-v2 identities (``source_info.lib2_track_id`` -> primary artist,
         else a folded name match) rather than the old exact-name match on
         ``lib2_artists.image_url``, and it never returns a media-server path or
         a known provider placeholder — the two things that produced the
         report's 218 permanently-404ing artist images and its 129 rows showing
         the generic Last.fm star.

    Returns ``(photos, fallbacks)``, both keyed by lowercased artist name.
    ``photos`` holds the local Library-v2 artwork URL — the long-term truth,
    served off disk, no media server involved. ``fallbacks`` holds the provider
    CDN photo where the catalogue has a usable one, which the client paints
    while a cold local build is still running. Same split, and same reasoning,
    as ``image_url``/``remote_image_url`` on the Library v2 pages.
    """
    from core.library2.wishlist_art import (
        album_images, artist_image_url, artist_remote_image_url,
    )

    artist_names: set[str] = set()
    album_artist_names: set[str] = set()
    lib2_album_rows: list[tuple[dict[str, Any], int]] = []
    lib2_track_ids: list[int] = []
    row_track_ids: dict[int, int] = {}      # id(track) -> lib2 track id

    for track in tracks:
        source_info = _row_source_info(track)
        sd = track.get('spotify_data')
        album = sd.get('album') if isinstance(sd, dict) else None
        if isinstance(album, dict):
            images = album.get('images')
            if isinstance(images, list):
                for img in images:
                    if isinstance(img, dict) and _needs_image_fix(img.get('url')):
                        fixed = normalize_image_url(img['url'])
                        if fixed:
                            img['url'] = fixed
            album_id = source_info.get('lib2_album_id')
            if album_id is not None and not _first_usable_album_image(album):
                try:
                    lib2_album_rows.append((album, int(album_id)))
                except (TypeError, ValueError):
                    pass

        track_id = source_info.get('lib2_track_id')
        if track_id is not None:
            try:
                track_id = int(track_id)
            except (TypeError, ValueError):
                track_id = None
            if track_id is not None:
                row_track_ids[id(track)] = track_id
                lib2_track_ids.append(track_id)

        name = track.get('artist_name')
        if name and name != 'Unknown Artist':
            artist_names.add(name)
        # the page files a guest-led album under its album artist (#2300)
        if isinstance(album, dict):
            album_artist = _primary_artist_name(album).strip()
            if album_artist and album_artist != 'Unknown Artist':
                album_artist_names.add(album_artist)

    artist_images: dict[str, str] = {}
    artist_fallbacks: dict[str, str] = {}
    if not artists:
        # the covers only (#2690): the artist photos are their own request
        # now, for the artists on screen (artist_images_for_names)
        artist_names, album_artist_names, lib2_track_ids = set(), set(), []
    if not artist_names and not album_artist_names and not lib2_album_rows:
        return artist_images, artist_fallbacks

    try:
        conn = db._get_connection()
        try:
            # Covers and photos get their own guard each: they read different
            # tables, and a failure in one used to take the other's result down
            # with it silently.
            try:
                stored_covers = (
                    _lib2_album_image_urls(conn, sorted({a for _, a in lib2_album_rows}))
                    if lib2_album_rows else {}
                )
                for album, album_id in lib2_album_rows:
                    album['images'] = album_images(
                        None, album_id, database=db,
                        stored_image_url=stored_covers.get(album_id),
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug("Could not backfill Library wishlist covers: %s", exc)

            if not artists:
                return artist_images, artist_fallbacks
            artist_id_by_track = (
                _lib2_artist_ids_for_tracks(conn, sorted(set(lib2_track_ids)))
                if lib2_track_ids else {}
            )
            by_name = (
                _lib2_artists_by_name(
                    conn, sorted({n.lower() for n in artist_names | album_artist_names}))
                if artist_names or album_artist_names else {}
            )

            # Library-v2 rows resolve through their own track -> artist edge, so
            # a spelling difference between the wishlist payload and the
            # catalogue can no longer cost an artist their photo.
            resolved_ids: dict[str, int] = {}
            for track in tracks:
                name = track.get('artist_name')
                if not name or name == 'Unknown Artist':
                    continue
                key = name.lower()
                if key in resolved_ids:
                    continue
                artist_id = artist_id_by_track.get(row_track_ids.get(id(track), -1))
                if artist_id is None:
                    match = by_name.get(key)
                    if match is None:
                        continue
                    artist_id = match[0]
                resolved_ids[key] = artist_id
            for name in album_artist_names:
                match = by_name.get(name.lower())
                if match is not None:
                    resolved_ids.setdefault(name.lower(), match[0])

            stored_photos = _lib2_artist_image_urls(
                conn, sorted(set(resolved_ids.values())),
            )
            for key, artist_id in resolved_ids.items():
                resolved = artist_image_url(None, artist_id, database=db)
                if resolved:
                    artist_images[key] = resolved
                remote = artist_remote_image_url(
                    None, artist_id,
                    stored_image_url=stored_photos.get(artist_id),
                )
                if remote:
                    artist_fallbacks[key] = remote
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 — art is cosmetic, never fail the tracks endpoint
        logger.debug("Could not build wishlist artist-image map: %s", exc)
    return artist_images, artist_fallbacks


# artist names one artist-images request may ask for (#2690)
ARTIST_IMAGES_MAX_NAMES = 300


def artist_images_for_names(runtime: WishlistRouteRuntime, names: list) -> tuple[Dict[str, Any], int]:
    """the artist photo map of /api/wishlist/tracks for some artists only
    (#2690): the page asks for the artists on screen, a chunk at a time,
    while the list is already up. the same resolution (the wishlist rows'
    own Library-v2 track -> artist edge, else the name), over just their rows"""
    try:
        wanted = {str(n).strip().casefold() for n in (names or [])[:ARTIST_IMAGES_MAX_NAMES]
                  if str(n or '').strip()}
        if not wanted:
            return {"success": True, "artist_images": {}, "artist_images_fallback": {}}, 200
        from core.wishlist.selection import wishlist_track_names
        rows = [t for t in _display_tracks(int(runtime.profile_id or 1))
                if any(n.casefold() in wanted for n in wishlist_track_names(t)[1::2] if n)]
        photos, fallbacks = _enrich_wishlist_images(rows, runtime.get_music_database())
        return {"success": True,
                "artist_images": {k: v for k, v in photos.items() if k in wanted},
                "artist_images_fallback": {k: v for k, v in fallbacks.items() if k in wanted}}, 200
    except Exception as exc:  # noqa: BLE001 - photos are decoration
        runtime.logger.error("Error getting wishlist artist images: %s", exc)
        return {"success": False, "error": str(exc)}, 500


def get_wishlist_tracks(
    runtime: WishlistRouteRuntime,
    *,
    category: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    q: str | None = None,
    failing: bool = False,
    artist: str | None = None,
    compact: bool = False,
    images: bool = True,
    full: bool = False,
) -> tuple[Dict[str, Any], int]:
    """Return wishlist tracks for the modal UI.

    READ-ONLY. This used to open with ``remove_wishlist_duplicates()``, so
    merely looking at the wishlist — or running a diagnostic against it —
    deleted rows. That is wrong on its own terms (a GET must not mutate), and
    it also made the endpoint impossible to reason about: it was the only
    difference between this path and ``/api/wishlist/stats``, so any
    disagreement between the two counts could never be attributed. The cleanup
    still runs where it belongs: the ``cleanup_wishlist`` maintenance
    automation (``core.automation.handlers.maintenance``) and the wishlist
    processing cycle (``core.wishlist.processing``).
    """
    try:
        db = runtime.get_music_database()
        if compact and not images:
            return _compact_page(runtime, db, category=category, limit=limit, offset=offset,
                                 q=q, failing=failing, artist=artist)

        raw_tracks = _display_tracks(int(runtime.profile_id or 1), full=full)
        prepared = prepare_wishlist_tracks_for_display(
            raw_tracks, category=category, limit=limit, offset=offset, q=q, failing=failing,
            artist=artist)

        # Rows the API drops are reported, not just logged. The production
        # report saw `/api/wishlist/count` = 614 and this endpoint = 611 with
        # no way to tell which stage ate the difference; `hidden_rows` names it
        # in the response itself so the next such gap explains itself.
        stored_rows = len(raw_tracks)
        hidden_rows = (stored_rows - len(prepared["tracks"])
                       if not (category or limit or offset or q or failing or artist) else 0)
        if prepared["duplicates_found"] > 0:
            runtime.logger.warning(
                "[API-Wishlist-Tracks] Hid %s duplicate track id(s) during sanitization",
                prepared["duplicates_found"],
            )

        # Make library-sourced art renderable + supply artist photos (see
        # _enrich_wishlist_images; the rows are this request's own copy)
        tracks = prepared["tracks"]
        artist_images, artist_fallbacks = _enrich_wishlist_images(tracks, db, artists=images)
        if compact:
            from core.wishlist.selection import compact_wishlist_track
            tracks = [compact_wishlist_track(t) for t in tracks]

        payload: Dict[str, Any] = {
            "tracks": tracks,
            "total": prepared["total"],
            "artist_images": artist_images,
            # The CDN stand-in a client paints while a cold local build runs —
            # the wishlist's counterpart to `remote_image_url` on the Library
            # v2 pages.
            "artist_images_fallback": artist_fallbacks,
            "stored_rows": stored_rows,
            "hidden_rows": hidden_rows,
            "duplicates_found": prepared["duplicates_found"],
            # the page this is (#2690): total counts every match
            "offset": int(offset or 0),
            "returned": len(tracks),
        }
        if category:
            runtime.logger.info(
                "Wishlist filter: %s/%s tracks in '%s' category (limit: %s)",
                len(prepared["tracks"]),
                prepared["total"],
                category,
                limit or "none",
            )
            payload["category"] = category
        return payload, 200
    except Exception as exc:
        runtime.logger.error("Error getting wishlist tracks: %s", exc)
        return {"error": str(exc)}, 500


def _compact_page(runtime: WishlistRouteRuntime, db: Any, *, category: str | None, limit: int | None,
                  offset: int, q: str | None, failing: bool, artist: str | None) -> tuple[Dict[str, Any], int]:
    """view=compact&images=0, the page's read (#2690): the same answer as the
    full path compacted, sliced out of the shared compact rows (#2649)"""
    from core.wishlist.selection import filter_wishlist_tracks

    built = _compact_display(int(runtime.profile_id or 1), db)
    rows = built.get(category, []) if category else built["all"]
    if q or failing or artist:
        rows = filter_wishlist_tracks(rows, q=q, failing=failing, artist=artist)
    total = len(rows)
    start = max(0, int(offset or 0))
    tracks = rows[start:] if limit is None else rows[start:start + limit]
    stored_rows = built["stored_rows"]
    payload: Dict[str, Any] = {
        "tracks": tracks,
        "total": total,
        "artist_images": {},
        "artist_images_fallback": {},
        "stored_rows": stored_rows,
        "hidden_rows": (stored_rows - len(tracks)
                        if not (category or limit or offset or q or failing or artist) else 0),
        "duplicates_found": built["duplicates_found"],
        "offset": start,
        "returned": len(tracks),
    }
    if category:
        payload["category"] = category
    return payload, 200


@_forgets_reads
def clear_wishlist(runtime: WishlistRouteRuntime) -> tuple[Dict[str, Any], int]:
    """Clear the wishlist and cancel active wishlist batches."""
    try:
        service = get_wishlist_service()
        success = service.clear_wishlist(profile_id=runtime.profile_id)

        if success:
            cancelled_count = 0
            with runtime.tasks_lock:
                for _batch_id, batch_data in runtime.download_batches.items():
                    if int(batch_data.get('profile_id') or 1) != int(runtime.profile_id):
                        continue
                    if batch_data.get("playlist_id") == "wishlist" and batch_data.get("phase") not in (
                        "complete",
                        "error",
                        "cancelled",
                    ):
                        batch_data["phase"] = "cancelled"
                        for task_id in batch_data.get("queue", []):
                            if task_id in runtime.download_tasks and runtime.download_tasks[task_id]["status"] not in (
                                "completed",
                                "failed",
                                "not_found",
                                "cancelled",
                            ):
                                runtime.download_tasks[task_id]["status"] = "cancelled"
                                cancelled_count += 1

            runtime.reset_wishlist_processing_state()

            if cancelled_count > 0:
                runtime.logger.warning("[Wishlist Clear] Cancelled %s active wishlist downloads", cancelled_count)
                runtime.add_activity_item("", "Wishlist Cleared", f"Wishlist cleared and {cancelled_count} downloads cancelled", "Now")

            return {
                "success": True,
                "message": "Wishlist cleared successfully",
                "cancelled_downloads": cancelled_count,
            }, 200

        return {"success": False, "error": "Failed to clear wishlist"}, 500
    except Exception as exc:
        runtime.logger.error("Error clearing wishlist: %s", exc)
        return {"success": False, "error": str(exc)}, 500


@_forgets_reads
def remove_track_from_wishlist(
    runtime: WishlistRouteRuntime,
    spotify_track_id: str | None,
) -> tuple[Dict[str, Any], int]:
    """Remove a single track from the wishlist."""
    try:
        if not spotify_track_id:
            return {"success": False, "error": "No spotify_track_id provided"}, 400

        service = get_wishlist_service()
        _db = getattr(service, "database", None)
        descriptors = _wishlist_descriptors_for_ids(
            _load_wishlist_descriptors(service, runtime.profile_id),
            [spotify_track_id],
        )
        # #874: capture the track's display info BEFORE removal (the row is
        # gone afterwards) so the ignore-list entry carries a human label.
        _ignore_data = None
        try:
            if _db is not None:
                _ignore_data = _db.get_wishlist_spotify_data(
                    spotify_track_id, profile_id=runtime.profile_id)
        except Exception:
            _ignore_data = None

        success = service.remove_track_from_wishlist(
            spotify_track_id,
            profile_id=runtime.profile_id,
        )

        if success:
            # #874: a user-initiated remove means "stop auto-requeuing this".
            # Record a TTL'd ignore so the watchlist/auto-processor doesn't
            # re-add it. Best-effort — never fails the remove.
            from core.wishlist.ignore import ignore_wishlist_track, REASON_REMOVED
            ignore_wishlist_track(_db, runtime.profile_id,
                                  spotify_track_id, REASON_REMOVED, spotify_data=_ignore_data)
            _sync_user_wishlist_removal(runtime, service, descriptors or [{
                "spotify_track_id": spotify_track_id,
                "spotify_data": _ignore_data or {},
            }])
            runtime.logger.info("Successfully removed track from wishlist: %s", spotify_track_id)
            return {"success": True, "message": "Track removed from wishlist"}, 200

        runtime.logger.warning("Failed to remove track from wishlist: %s", spotify_track_id)
        return {"success": False, "error": "Track not found in wishlist"}, 404
    except Exception as exc:
        runtime.logger.error("Error removing track from wishlist: %s", exc)
        return {"success": False, "error": str(exc)}, 500


@_forgets_reads
def remove_album_from_wishlist(
    runtime: WishlistRouteRuntime,
    *,
    album_id: str | None = None,
    album_name_filter: str | None = None,
    artist_name_filter: str | None = None,
) -> tuple[Dict[str, Any], int]:
    """Remove every wishlist track that belongs to the selected album.

    artist_name_filter scopes a name match to one artist. the page files an
    album card under its artist, and a bare name took every artist's
    "Greatest Hits" and ignore-listed their tracks too (review 5 R5-X1-2).
    """
    try:
        if not album_id and not album_name_filter:
            return {"success": False, "error": "No album_id or album_name provided"}, 400

        wishlist_service = get_wishlist_service()
        all_tracks = wishlist_service.get_wishlist_tracks_for_download(profile_id=runtime.profile_id)

        tracks_to_remove = []
        for track in all_tracks:
            spotify_data = _load_track_spotify_data(track)
            track_album_id, album_data = _album_lookup_id(spotify_data)

            matched = False
            if album_id and track_album_id == album_id:
                matched = True
            elif album_name_filter:
                track_album_name = album_data.get("name", "")
                if isinstance(spotify_data.get("album"), str):
                    track_album_name = spotify_data["album"]
                if track_album_name and track_album_name.lower().strip() == album_name_filter.lower().strip():
                    matched = True
                # same default the page groups an artist-less row under. the
                # page files an album under its own artist when a guest leads
                # the track (#2300), so either name is this album's artist
                if matched and artist_name_filter is not None:
                    track_artist = _primary_artist_name(spotify_data) or "Unknown Artist"
                    album_artist = _primary_artist_name(album_data).lower().strip()
                    matched = artist_name_filter.lower().strip() in (
                        {track_artist.lower().strip(), album_artist} - {""})

            if matched:
                spotify_track_id = track.get("track_id") or track.get("spotify_track_id") or track.get("id")
                if spotify_track_id:
                    # Keep the loaded spotify_data alongside the id so the #874
                    # ignore entry can be labelled without a second DB read.
                    tracks_to_remove.append((spotify_track_id, spotify_data, track))

        from core.wishlist.ignore import ignore_wishlist_track, REASON_REMOVED
        _db = getattr(wishlist_service, "database", None)
        removed_count = 0
        removed_descriptors = []
        album_remove_pid = runtime.profile_id
        for spotify_track_id, track_spotify_data, descriptor in tracks_to_remove:
            if wishlist_service.remove_track_from_wishlist(spotify_track_id, profile_id=album_remove_pid):
                removed_count += 1
                removed_descriptors.append(descriptor)
                # #874: user removed the whole album → ignore each track.
                ignore_wishlist_track(_db, album_remove_pid,
                                      spotify_track_id, REASON_REMOVED, spotify_data=track_spotify_data)

        if removed_count > 0:
            _sync_user_wishlist_removal(
                runtime, wishlist_service, removed_descriptors,
            )
            runtime.logger.info("Successfully removed %s tracks from album %s", removed_count, album_id)
            return {
                "success": True,
                "message": f"Removed {removed_count} track(s) from wishlist",
                "removed_count": removed_count,
            }, 200

        runtime.logger.warning("No tracks found for album %s", album_id)
        return {"success": False, "error": "No tracks found for this album"}, 404
    except Exception as exc:
        runtime.logger.error("Error removing album from wishlist: %s", exc)
        return {"success": False, "error": str(exc)}, 500


def _primary_artist_name(spotify_data: Dict[str, Any]) -> str:
    artists = spotify_data.get("artists") or []
    if isinstance(artists, list) and artists:
        first = artists[0]
        if isinstance(first, dict):
            return str(first.get("name") or "")
        return str(first or "")
    return ""


@_forgets_reads
def remove_artist_from_wishlist(
    runtime: WishlistRouteRuntime,
    artist_name: str,
) -> tuple[Dict[str, Any], int]:
    """Remove EVERY wishlist track whose primary artist matches (#1065).

    QT3496: excluding one artist from a big discography wishlist meant
    unchecking / deleting every album one by one. Mirrors the per-album
    removal exactly — each removed track gets an ignore entry (#874) so the
    next watchlist/discography pass doesn't quietly re-add the artist."""
    try:
        artist_name = str(artist_name or "").strip()
        if not artist_name:
            return {"success": False, "error": "Missing artist_name"}, 400
        wanted = artist_name.lower()

        wishlist_service = get_wishlist_service()
        all_tracks = wishlist_service.get_wishlist_tracks_for_download(profile_id=runtime.profile_id)

        tracks_to_remove = []
        for track in all_tracks:
            spotify_data = _load_track_spotify_data(track)
            if _primary_artist_name(spotify_data).lower().strip() != wanted:
                continue
            spotify_track_id = track.get("track_id") or track.get("spotify_track_id") or track.get("id")
            if spotify_track_id:
                tracks_to_remove.append((spotify_track_id, spotify_data))

        from core.wishlist.ignore import ignore_wishlist_track, REASON_REMOVED
        _db = getattr(wishlist_service, "database", None)
        removed_count = 0
        pid = runtime.profile_id
        removed_descriptors = []
        for spotify_track_id, track_spotify_data in tracks_to_remove:
            if wishlist_service.remove_track_from_wishlist(spotify_track_id, profile_id=pid):
                removed_count += 1
                ignore_wishlist_track(_db, pid, spotify_track_id, REASON_REMOVED,
                                      spotify_data=track_spotify_data)
                removed_descriptors.append({"spotify_track_id": spotify_track_id,
                                            "spotify_data": track_spotify_data or {}})
        # the wish goes too, like every other removal: left behind, the
        # hourly reconcile put the artist's tracks back once the ignore aged out
        _sync_user_wishlist_removal(runtime, wishlist_service, removed_descriptors)

        if removed_count > 0:
            runtime.logger.info("Removed %s wishlist track(s) for artist %r",
                                removed_count, artist_name)
            return {
                "success": True,
                "message": f"Removed {removed_count} track(s) by {artist_name}",
                "removed_count": removed_count,
            }, 200
        return {"success": False, "error": "No wishlist tracks found for this artist"}, 404
    except Exception as exc:
        runtime.logger.error("Error removing artist from wishlist: %s", exc)
        return {"success": False, "error": str(exc)}, 500


@_forgets_reads
def remove_batch_from_wishlist(
    runtime: WishlistRouteRuntime,
    spotify_track_ids,
) -> tuple[Dict[str, Any], int]:
    """Remove a batch of tracks from the wishlist."""
    try:
        if not spotify_track_ids or not isinstance(spotify_track_ids, list):
            return {"success": False, "error": "Missing or invalid spotify_track_ids"}, 400

        from core.wishlist.ignore import ignore_wishlist_track, REASON_REMOVED
        service = get_wishlist_service()
        _db = getattr(service, "database", None)
        # matched per requested id, exactly for a composite track::album key:
        # a map keyed by the bare id let a sibling release's row win, and the
        # reverse sync released the release still wanted (review 5 R5-J-4)
        loaded = _load_wishlist_descriptors(service, runtime.profile_id)
        removed = 0
        removed_descriptors = []
        pid = runtime.profile_id
        for track_id in spotify_track_ids:
            # Capture label before the row is deleted (#874).
            _data = None
            try:
                if _db is not None:
                    _data = _db.get_wishlist_spotify_data(track_id, profile_id=pid)
            except Exception:
                _data = None
            if service.remove_track_from_wishlist(track_id, profile_id=pid):
                removed += 1
                removed_descriptors.extend(
                    _wishlist_descriptors_for_ids(loaded, [track_id]) or [{
                        "spotify_track_id": track_id,
                        "spotify_data": _data or {},
                    }]
                )
                ignore_wishlist_track(_db, pid, track_id, REASON_REMOVED, spotify_data=_data)

        _sync_user_wishlist_removal(runtime, service, removed_descriptors)
        runtime.logger.info("Batch removed %s track(s) from wishlist", removed)
        return {
            "success": True,
            "removed": removed,
            "message": f"Removed {removed} track{'s' if removed != 1 else ''} from wishlist",
        }, 200
    except Exception as exc:
        runtime.logger.error("Error batch removing from wishlist: %s", exc)
        return {"success": False, "error": str(exc)}, 500


# ---------------------------------------------------------------------------
# Bulk queue actions (grab / skip / retry)
# ---------------------------------------------------------------------------

BULK_WISHLIST_ACTIONS = ("grab", "skip", "retry")
BULK_WISHLIST_MAX_IDS = 200


def _bulk_ids(track_ids):
    """Validate a bulk track-id list: dedupe, preserve order, cap 200.

    Returns ``(ids, error)`` — ``ids`` is None when the payload is invalid.
    """
    if not isinstance(track_ids, list) or not track_ids:
        return None, "Missing or invalid track_ids"
    ids = []
    for tid in track_ids:
        s = str(tid).strip() if tid is not None else ""
        if s and s not in ids:
            ids.append(s)
    if not ids:
        return None, "Missing or invalid track_ids"
    if len(ids) > BULK_WISHLIST_MAX_IDS:
        return None, f"Too many track_ids (max {BULK_WISHLIST_MAX_IDS})"
    return ids, None


def _bulk_results(ids, outcomes):
    """Fold per-item ``(ok, message)`` outcomes into the bulk payload.

    All-ok → 200; anything less → 207 with per-item results.
    """
    results = [
        {"id": tid, "ok": bool(outcomes[tid][0]), "message": outcomes[tid][1]}
        for tid in ids
    ]
    if all(r["ok"] for r in results):
        return {"success": True, "results": results}, 200
    return {"success": False, "results": results}, 207


@_forgets_reads
def bulk_wishlist_action(runtime: WishlistRouteRuntime, action, track_ids, *,
                         start_batch=None) -> tuple[Dict[str, Any], int]:
    """Apply one bulk action to the selected wishlist tracks.

    ``start_batch`` is the download-runner the API layer injects for
    ``grab`` (it builds the manual-download runtime); the other actions are
    self-contained. Partial per-item failures return HTTP 207 with
    ``[{id, ok, message}]``; all-ok returns 200.
    """
    if action not in BULK_WISHLIST_ACTIONS:
        return {"success": False, "error": f"Unknown bulk action '{action}'"}, 400
    ids, err = _bulk_ids(track_ids)
    if err:
        return {"success": False, "error": err}, 400
    try:
        if action == "grab":
            return _bulk_grab(runtime, ids, start_batch=start_batch)
        if action == "skip":
            return _bulk_skip(runtime, ids)
        return _bulk_retry(runtime, ids)
    except Exception as exc:
        runtime.logger.error("Error running bulk wishlist action '%s': %s", action, exc)
        return {"success": False, "error": str(exc)}, 500


def _bulk_grab(runtime: WishlistRouteRuntime, ids, *, start_batch):
    """Queue the selected tracks for download via the normal manual batch.

    ``start_batch(track_ids)`` must return the same ``(payload, status)``
    shape as ``start_manual_wishlist_download_batch``; it is injected by the
    API layer, which also enforces the download-permission and 409 guards.
    """
    if start_batch is None:
        raise RuntimeError("bulk grab called without a download runner")
    _unblock_failed_files(runtime, ids)
    payload, status = start_batch(ids)
    if status != 200 or not (isinstance(payload, dict) and payload.get("success")):
        error = (payload.get("error") if isinstance(payload, dict)
                 else None) or "Failed to queue download batch"
        return {"success": False, "results": [
            {"id": tid, "ok": False, "message": error} for tid in ids]}, 207
    batch_id = payload.get("batch_id")
    runtime.logger.info("Bulk grabbed %s wishlist track(s) (batch %s)", len(ids), batch_id)
    return {"success": True, "batch_id": batch_id, "results": [
        {"id": tid, "ok": True, "message": "Queued for download"} for tid in ids]}, 200


def _unblock_failed_files(runtime: WishlistRouteRuntime, ids) -> None:
    """Asking for a song again by hand takes the failed-download blocks off its
    files, or the retry would only skip them again. Never fails the retry."""
    from core.downloads.failed_blocklist import first_artist_name, unblock_songs
    db = getattr(get_wishlist_service(), "database", None)
    songs = []
    for tid in ids if db is not None else ():
        try:
            track = db.get_wishlist_spotify_data(tid, profile_id=runtime.profile_id) or {}
            songs.append((first_artist_name(track), track.get("name")))
        except Exception as exc:
            runtime.logger.debug("Could not unblock the files of %s: %s", tid, exc)
    if songs:
        unblock_songs(db, songs)


def _bulk_skip(runtime: WishlistRouteRuntime, ids):
    """Remove the selected tracks, recording a skip intent per track so the
    #874 ignore gate blocks automatic re-adds until the TTL ages out.

    Per-item: a track that is already gone fails alone and doesn't take the
    rest of the selection with it.
    """
    from core.wishlist.ignore import ignore_wishlist_track, REASON_SKIPPED
    service = get_wishlist_service()
    _db = getattr(service, "database", None)
    pid = runtime.profile_id
    outcomes = {}
    removed_descriptors = []
    for tid in ids:
        # Capture label before the row is deleted (#874).
        _data = None
        try:
            if _db is not None:
                _data = _db.get_wishlist_spotify_data(tid, profile_id=pid)
        except Exception:
            _data = None
        try:
            removed = service.remove_track_from_wishlist(tid, profile_id=pid)
        except Exception:
            removed = False
        if removed:
            ignore_wishlist_track(_db, pid, tid, REASON_SKIPPED, spotify_data=_data)
            removed_descriptors.append({"spotify_track_id": tid, "spotify_data": _data or {}})
            outcomes[tid] = (True, "Skipped")
        else:
            outcomes[tid] = (False, "Not in wishlist")
    # a skip drops the wish too, or the reconcile re-adds it after the ignore
    _sync_user_wishlist_removal(runtime, service, removed_descriptors)
    runtime.logger.info(
        "Bulk skipped %s of %s wishlist track(s)",
        sum(1 for ok, _ in outcomes.values() if ok), len(ids))
    return _bulk_results(ids, outcomes)


def _bulk_retry(runtime: WishlistRouteRuntime, ids):
    """Clear the retry backoff on selected tracks that actually carry one.

    Tracks with no failed attempts are reported, not touched — the DB
    helper itself only touches failing rows, so the returned count stays
    honest.
    """
    service = get_wishlist_service()
    _db = getattr(service, "database", None)
    pid = runtime.profile_id
    eligible = []
    outcomes = {}
    for tid in ids:
        row = None
        try:
            if _db is not None:
                row = _db.get_wishlist_track(tid, profile_id=pid)
        except Exception:
            row = None
        if row is None:
            outcomes[tid] = (False, "Not in wishlist")
        elif (row.get("retry_count") or 0) > 0 or row.get("last_attempted"):
            eligible.append(tid)
        else:
            outcomes[tid] = (False, "No failed attempts to clear")
    if eligible:
        changed = _db.reset_wishlist_retry_backoff(eligible, profile_id=pid)
        _unblock_failed_files(runtime, eligible)
        for tid in eligible:
            outcomes[tid] = (True, "Retry clock cleared")
        runtime.logger.info(
            "Bulk retry cleared backoff on %s wishlist track(s)", changed)
    return _bulk_results(ids, outcomes)


# what the server writes on a wish to make it an upgrade of a library file.
# a client never gets to say it (review 5 W2-WD-2)
_SERVER_SOURCE_KEYS = frozenset({
    "job", "original_file_path", "original_file_id", "original_quality",
    "quality_evaluation", "upgrade_policy", "quality_profile_name",
    "quality_profile_source", "quality_profile_source_id",
})


def _client_source_context(source_context: Any) -> Dict[str, Any]:
    """the provenance a client may give a wish: never the upgrade authority
    the download master turns into a sealed intent (review 5 W2-WD-2)"""
    from core.imports.upgrade_intent import sanitize_client_import_metadata
    if not isinstance(source_context, dict):
        return {}
    context = {key: value for key, value in sanitize_client_import_metadata(source_context).items()
               if key not in _SERVER_SOURCE_KEYS}
    if context.get("source") == "library_v2":
        context.pop("source")
    return context


@_forgets_reads
def add_album_track_to_wishlist(
    runtime: WishlistRouteRuntime,
    *,
    track: Dict[str, Any] | None,
    artist: Dict[str, Any] | None,
    album: Dict[str, Any] | None,
    source_type: str = "album",
    source_context: Dict[str, Any] | None = None,
    quality_profile_id: int | None = None,
) -> tuple[Dict[str, Any], int]:
    """Add a single album track to the wishlist.

    ``quality_profile_id`` is the durable acquisition intent chosen in the
    shared "Tracks to Add to Wishlist" dialog. It travels all the way to the
    stored row so the same track gets the same rules regardless of which page
    the user started from (P1-01). ``None`` keeps the app-wide default.
    """
    try:
        if not track or not artist or not album:
            return {"success": False, "error": "Missing required fields: track, artist, album"}, 400

        track_data = _build_track_data(track, album)
        if quality_profile_id is not None:
            track_data["quality_profile_id"] = quality_profile_id

        # #825: don't add a track that's already in the library, unless the user
        # has opted into duplicates. The manual album "add to wishlist" modal
        # otherwise dumped owned tracks straight into the wishlist with no check
        # (carlosjfcasero) — and the auto-cleanup may not reliably remove them.
        # Respects the same wishlist.allow_duplicate_tracks toggle the watchlist
        # scan + cleanup use: OFF → skip owned, ON → add anyway. (The quality
        # re-download flow uses a different endpoint, so it's unaffected.)
        try:
            from core.settings import config_manager as _cfg
            if not _cfg.get('wishlist.allow_duplicate_tracks', True):
                # #1289: via find_owned_match, so a library row that still
                # points into atomic-publish staging does not count as owning
                # the track. Refusing the add on one would leave the user with
                # no wishlist entry and a file no media server can see.
                from core.wishlist.library_match import find_owned_match
                _db = runtime.get_music_database()
                _match = find_owned_match(
                    _db, track.get('name', ''), [artist], album.get('name', ''),
                    runtime.active_server,
                    strict_identity=True, require_album=True, duration_ms=track.get('duration_ms'),
                    log=runtime.logger, log_prefix='[Wishlist Add]')
                if _match:
                    runtime.logger.info(
                        "[Wishlist Add] skipping '%s' by '%s' — already in library "
                        "(allow_duplicate_tracks is off)",
                        track.get('name'), artist.get('name'))
                    return {"success": True, "skipped": True,
                            "message": f"'{track.get('name')}' is already in your library"}, 200
        except Exception as _own_err:
            runtime.logger.debug("Wishlist add ownership check failed (adding anyway): %s", _own_err)

        enhanced_source_context = {
            **_client_source_context(source_context),
            "artist_id": artist.get("id"),
            "artist_name": artist.get("name"),
            "album_id": album.get("id"),
            "album_name": album.get("name"),
            "added_via": "library_wishlist_modal",
        }

        success = get_wishlist_service().add_track_to_wishlist(
            track_data=track_data,
            failure_reason="Added from library (incomplete album)",
            source_type=source_type,
            source_context=enhanced_source_context,
            profile_id=runtime.profile_id,
            # Explicit user click in the album modal — must bypass + clear the
            # ignore-list, even if the user previously cancelled this track
            # (otherwise the add is silently dropped — carlosjfcasero, #897).
            user_initiated=True,
            quality_profile_id=quality_profile_id,
            # picked in the dialog for this track, so it may pin it (review 5 W2-WD-1)
            quality_profile_explicit=quality_profile_id is not None,
        )

        if success:
            runtime.logger.info("Added track '%s' by '%s' to wishlist", track.get("name"), artist.get("name"))
            # §52.8: a confirmed "Add to Wishlist" click is a confirmed
            # acquisition intent — materialize the lib2 Artist/Release/Track
            # now so the entity is readable even if the later download fails,
            # quarantines, or never starts. Best-effort/fail-open (never
            # raises), so it can't affect the already-succeeded wishlist add.
            from core.library2.materialize import materialize_wishlist_intent
            materialized = materialize_wishlist_intent({
                "id": track.get("id"),
                "name": track.get("name"),
                "artists": [artist],
                "album": album,
                "track_number": track.get("track_number"),
                "disc_number": track.get("disc_number"),
            }, profile_id=runtime.profile_id,
               actor_profile_id=runtime.profile_id)
            # The key the row went in under (`<track>::<album>` when releases
            # are kept apart) and the Library v2 release it landed on, so the
            # dialog's "Monitor" can download exactly this row and, when every
            # track of the release was picked, monitor the release itself.
            from core.wishlist.identity import wishlist_key_from_payload
            return {"success": True,
                    "message": f"Added '{track.get('name')}' to wishlist",
                    "wishlist_id": wishlist_key_from_payload(track_data) or None,
                    "lib2_album_id": (materialized or {}).get("album_id")}, 200

        runtime.logger.error("Failed to add track '%s' to wishlist", track.get("name"))
        return {"success": False, "error": "Failed to add track to wishlist"}, 200
    except Exception as exc:
        runtime.logger.error("Error adding track to wishlist: %s", exc)
        import traceback

        traceback.print_exc()
        return {"success": False, "error": str(exc)}, 500


__all__ = [
    "WishlistRouteRuntime",
    "process_wishlist_api",
    "get_wishlist_count",
    "get_wishlist_stats",
    "get_wishlist_cycle",
    "set_wishlist_cycle",
    "get_wishlist_tracks",
    "clear_wishlist",
    "remove_track_from_wishlist",
    "remove_album_from_wishlist",
    "remove_batch_from_wishlist",
    "add_album_track_to_wishlist",
    "BULK_WISHLIST_ACTIONS",
    "BULK_WISHLIST_MAX_IDS",
    "bulk_wishlist_action",
]

"""Media-server-independent artwork for Library v2 (Lidarr-MediaCover style).

Artwork is resolved WITHOUT any media server and cached on local disk:

1. **Embedded cover (primary)** — read the cover embedded in one of the entity's
   own audio files (``core/metadata/art_apply.extract_embedded_art``). Every track
   SoulSync tags carries embedded art, so this works for a pure-SoulSync install
   with no Plex/Jellyfin/Navidrome.
2. **Provider fallback** — artist images (which files rarely embed) come from the
   metadata providers via the stored external IDs
   (``core/metadata/artist_image.get_artist_image_url``).

Resolved bytes are written once into a managed cache dir next to the database
(``<db_dir>/lib2_artwork/<kind>_<id>.jpg``) and served by the
``/api/library/v2/artwork/<kind>/<id>`` endpoint. Nothing here ever touches a media
server. Never raises — callers get ``None``/placeholder behaviour on failure.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

from core.library2 import field_history
from utils.logging_config import get_logger

logger = get_logger("library2.artwork")

MAX_REMOTE_ARTWORK_BYTES = 10 * 1024 * 1024
MAX_ARTWORK_PIXELS = 40_000_000
MAX_ARTWORK_DIMENSION = 12_000
MAX_ARTWORK_REDIRECTS = 4


# The import precache and the HTTP slow path may discover the same uncached
# entity at the same time.  Keep one lock boundary in this module (rather than
# an API-only lock) so every caller shares the same single-flight guarantee.
_build_locks: Dict[tuple[str, str, int], tuple[threading.Lock, int]] = {}
_build_locks_guard = threading.Lock()


@contextmanager
def _build_lock(
    database, kind: str, entity_id: int, *, timeout: Optional[float] = None
) -> Iterator[bool]:
    """Reference-counted per-entity lock; entries disappear when idle.

    A full first import may touch hundreds of thousands of entities, so a
    permanent lock registry would trade the provider stampede for a memory
    leak.  Counting owners + waiters lets us safely prune without allowing a
    third caller to create a second lock while another waiter still exists.

    Yields whether the lock was actually taken.  Without ``timeout`` that is
    always ``True``; with one, a caller that would otherwise queue behind a
    long provider walk can decide to proceed unserialized (dd28-04).
    """
    key = (str(database.database_path), kind, int(entity_id))
    with _build_locks_guard:
        current = _build_locks.get(key)
        lock, references = current if current is not None else (threading.Lock(), 0)
        _build_locks[key] = (lock, references + 1)
    acquired = lock.acquire(timeout=timeout) if timeout is not None else lock.acquire()
    try:
        yield acquired
    finally:
        if acquired:
            lock.release()
        with _build_locks_guard:
            current = _build_locks.get(key)
            if current is not None and current[0] is lock:
                references = current[1] - 1
                if references <= 0:
                    _build_locks.pop(key, None)
                else:
                    _build_locks[key] = (lock, references)


#: Directories this process has already created, so `artwork_dir` stops issuing
#: a `mkdir` on every call. `artwork_file`/`thumb_file` both go through it and
#: the artwork endpoint calls them 3-5 times per request, so a 75-image page was
#: making ~225-375 pointless mkdir syscalls -- 4 us each on tmpfs, but 0.1-1 ms
#: on an overlay or network filesystem (perf-audit PERF-14).
_artwork_dirs: set = set()


def artwork_dir(database) -> Path:
    d = Path(database.database_path).parent / "lib2_artwork"
    key = str(d)
    if key not in _artwork_dirs:
        d.mkdir(parents=True, exist_ok=True)
        _artwork_dirs.add(key)
    return d


def artwork_file(database, kind: str, entity_id: int) -> Path:
    return artwork_dir(database) / f"{kind}_{int(entity_id)}.jpg"


def thumb_file(database, kind: str, entity_id: int) -> Path:
    return artwork_dir(database) / f"{kind}_{int(entity_id)}_t.jpg"


#: Upper bound on the artwork-version memo (see artwork_version). Python dicts
#: preserve insertion order, so trimming from the front is an LRU-by-first-seen.
_MAX_CACHED_VERSIONS = 20000

_entity_versions: Dict[tuple[str, str, int], tuple[int, int]] = {}
_entity_generations: Dict[tuple[str, str, int], int] = {}
_entity_versions_guard = threading.Lock()


def forget_artwork_versions(database, kind: Optional[str] = None, entity_id: Optional[int] = None) -> None:
    """Drop cached mtimes so the next lookup re-stats from disk.

    rev25-09: every drop also bumps that entity's own generation marker,
    checked (under the same lock) by any lookup for the *same entity* that's
    mid-stat when it happens.  A lookup only commits its result to the cache
    if its entity's marker is still what it was when the lookup started — so
    a write racing a concurrent read can never have its invalidation silently
    overwritten by the read's now-stale value, the way a pre-scandir
    directory-mtime snapshot could.  The marker is per entity (not a single
    shared counter) so invalidating one entity can't force every other
    already-cached entity on the same page to re-stat too.

    With ``kind``/``entity_id`` given, drops only that one entry (the normal
    case — every managed write already knows exactly what it touched).
    Without them, drops every entry for this database (bulk operations, e.g.
    a full rescan moving the whole cache directory).
    """
    with _entity_versions_guard:
        if kind is not None and entity_id is not None:
            key = (str(database.database_path), kind, int(entity_id))
            _entity_generations[key] = _entity_generations.get(key, 0) + 1
            _entity_versions.pop(key, None)
        else:
            prefix = str(database.database_path)
            for cache_key in {k for k in _entity_versions if k[0] == prefix} | {
                k for k in _entity_generations if k[0] == prefix
            }:
                _entity_generations[cache_key] = _entity_generations.get(cache_key, 0) + 1
                _entity_versions.pop(cache_key, None)


def artwork_version(database, kind: str, entity_id: int) -> int:
    """Cache-bust token for one entity's artwork, or 0 when it isn't cached.

    rev25-03: a whole-directory scan (the previous implementation) costs more
    syscalls than the handful of entities any single caller actually needs —
    two files per artist/album means tens of thousands of directory entries on
    a large library, and every successful build now forgets the snapshot from
    several call sites (list rendering, autolink, discography-expand), so the
    "reused across renders" premise rarely holds anymore.  Statting only the
    one file this call needs, cached per entity until its own write
    invalidates it, keeps the win without the inversion.
    """
    key = (str(database.database_path), kind, int(entity_id))
    with _entity_versions_guard:
        cached = _entity_versions.get(key)
        marker = _entity_generations.get(key, 0)
    if cached is not None and cached[0] == marker:
        return cached[1]
    try:
        mtime = int(artwork_file(database, kind, entity_id).stat().st_mtime)
    except OSError:
        mtime = 0
    with _entity_versions_guard:
        if _entity_generations.get(key, 0) == marker:
            _entity_versions[key] = (marker, mtime)
            # Bounded. Both dicts only ever grew -- one entry per
            # (db_path, kind, entity_id) ever touched, each holding its own copy
            # of the database-path string. At 320k tracks / 26k albums / 12k
            # artists that is ~640k entries pinned for the lifetime of a
            # long-lived gunicorn worker (perf-audit PERF-15). Dropping the
            # oldest entries only costs a re-stat.
            if len(_entity_versions) > _MAX_CACHED_VERSIONS:
                for stale in list(_entity_versions)[:_MAX_CACHED_VERSIONS // 4]:
                    _entity_versions.pop(stale, None)
                    _entity_generations.pop(stale, None)
    return mtime


def _cached_artwork_filenames(directory: Path) -> set[str]:
    """One-shot bulk listing of every cached ``.jpg`` filename.

    rev25-14: kept as the *one* directory-scan implementation, used only by
    :func:`precache_all_artwork` — a full-library pass over tens of thousands
    of entities is the one case where a single scan legitimately beats a stat
    per entity.  Every other caller wants a handful of specific entities and
    uses :func:`artwork_version` instead.
    """
    try:
        with os.scandir(directory) as entries:
            return {entry.name for entry in entries if entry.name.endswith(".jpg")}
    except OSError as exc:
        logger.debug("artwork directory listing failed for %s: %s", directory, exc)
        return set()


def invalidate_artwork(database, kind: str, entity_id: int) -> int:
    """Remove both managed cache variants for one entity.

    Repair jobs may rewrite embedded art outside the Library-v2 API.  Keeping
    this invalidation in the artwork module gives those bridges the same
    full+thumbnail cache-bust boundary as native refreshes.  The next request
    rebuilds from embedded art/provider fallback.  Missing files are a no-op.
    """
    removed = 0
    with _build_lock(database, kind, int(entity_id)):
        for path in (
            artwork_file(database, kind, int(entity_id)),
            thumb_file(database, kind, int(entity_id)),
        ):
            try:
                path.unlink()
                removed += 1
            except FileNotFoundError:
                pass
            except OSError as exc:
                logger.debug("artwork invalidation failed for %s: %s", path, exc)
    forget_artwork_versions(database, kind, int(entity_id))
    return removed


def is_cached_jpeg(path: Path) -> bool:
    """Cheap fast-path guard for old caches that stored PNG/WEBP as .jpg."""
    try:
        with path.open("rb") as handle:
            return handle.read(3) == b"\xff\xd8\xff"
    except OSError:
        return False


def _public_remote_artwork_url(url: str) -> bool:
    """Allow only HTTP(S) targets whose complete DNS answer is public."""
    from ipaddress import ip_address

    try:
        parsed = urlsplit(str(url or "").strip())
        if parsed.scheme not in {"http", "https"}:
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        host = parsed.hostname
        if not host:
            return False
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        addresses = {
            item[4][0].split("%", 1)[0]
            for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        }
        return bool(addresses) and all(ip_address(value).is_global for value in addresses)
    except (OSError, TypeError, ValueError):
        return False


def _response_peer_is_public(response: Any) -> bool:
    """Reject a DNS-rebound connection when Requests exposes its peer socket."""
    from ipaddress import ip_address

    raw = getattr(response, "raw", None)
    connection = getattr(raw, "_connection", None) or getattr(raw, "connection", None)
    sock = getattr(connection, "sock", None)
    if sock is None:
        return True  # URL DNS validation remains the portable baseline.
    try:
        peer = str(sock.getpeername()[0]).split("%", 1)[0]
        return ip_address(peer).is_global
    except (OSError, TypeError, ValueError):
        return False


# why the last fetch of a url failed, for the picker's error line. small and
# best effort: a stubbed or concurrent fetch just leaves the generic message.
_fetch_failures: dict = {}
_FETCH_FAILURES_KEPT = 64


def _note_fetch_failure(url: str, reason: str) -> None:
    if len(_fetch_failures) >= _FETCH_FAILURES_KEPT:
        _fetch_failures.clear()
    _fetch_failures[str(url or "").strip()] = reason


def remote_artwork_failure(url: str) -> Optional[str]:
    """Why ``url`` could not be used as artwork, in words for the person who
    pasted it. None when nothing more specific than "it failed" is known."""
    return _fetch_failures.pop(str(url or "").strip(), None)


def _download_remote_artwork(
    url: str,
    *,
    max_bytes: int = MAX_REMOTE_ARTWORK_BYTES,
) -> Optional[bytes]:
    """Fetch public artwork with a bounded, revalidated redirect walk."""
    import requests

    from utils.http_identity import APP_USER_AGENT

    asked = str(url or "").strip()
    current = asked
    _fetch_failures.pop(asked, None)
    limit = max(1, int(max_bytes))
    for _redirect in range(MAX_ARTWORK_REDIRECTS + 1):
        if not _public_remote_artwork_url(current):
            _note_fetch_failure(asked, "That link is not a public web address SoulSync can reach.")
            return None
        response = None
        try:
            # a named client: image hosts (Discogs) answer 403 to the bare
            # "python-requests" name, so every Discogs photo failed (#2079)
            response = requests.get(
                current,
                timeout=(3.05, 15),
                stream=True,
                allow_redirects=False,
                headers={"Accept": "image/*", "User-Agent": APP_USER_AGENT},
            )
            if not _response_peer_is_public(response):
                _note_fetch_failure(asked, "That link is not a public web address SoulSync can reach.")
                return None
            if response.status_code in {301, 302, 303, 307, 308}:
                location = str(response.headers.get("Location") or "").strip()
                if not location:
                    _note_fetch_failure(asked, "That link redirects nowhere.")
                    return None
                current = urljoin(current, location)
                continue
            if response.status_code != 200:
                _note_fetch_failure(
                    asked, f"The site refused the download (HTTP {response.status_code}).")
                if response.status_code in (404, 410):
                    _gone_urls.add(asked)
                return None
            content_type = str(response.headers.get("Content-Type") or "").lower()
            if not content_type.startswith("image/"):
                _note_fetch_failure(
                    asked,
                    "That link opens a web page, not an image. Right-click the picture "
                    "and copy the image address." if "html" in content_type
                    else "That link is not an image.")
                return None
            try:
                declared_size = int(response.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                declared_size = 0
            if declared_size < 0 or declared_size > limit:
                _note_fetch_failure(asked, "That image is too large.")
                return None
            body = bytearray()
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                body.extend(chunk)
                if len(body) > limit:
                    _note_fetch_failure(asked, "That image is too large.")
                    return None
            if not body:
                _note_fetch_failure(asked, "The site sent an empty file.")
            return bytes(body) if body else None
        except Exception as exc:  # noqa: BLE001
            logger.debug("remote artwork fetch failed: %s", exc)
            _note_fetch_failure(asked, "SoulSync could not reach that site.")
            return None
        finally:
            if response is not None:
                response.close()
    _note_fetch_failure(asked, "That link redirects too many times.")
    return None


def _normalize_jpeg_variants(data: bytes, thumb_height: int = 256) -> Optional[tuple[bytes, bytes]]:
    """Validate once and encode the full JPEG plus its list thumbnail.

    Keeping both encodes on the same decoded/transposed RGB image avoids
    reopening and decoding the just-written full JPEG for every entity.  The
    P2-04 format boundary remains unchanged: arbitrary source bytes are fully
    decoded, EXIF-transposed and normalized to RGB JPEG.
    """
    try:
        from PIL import Image, ImageOps

        with Image.open(BytesIO(data)) as image:
            width, height = image.size
            if (
                width <= 0 or height <= 0
                or width > MAX_ARTWORK_DIMENSION
                or height > MAX_ARTWORK_DIMENSION
                or width * height > MAX_ARTWORK_PIXELS
            ):
                return None
            image.load()
            image = ImageOps.exif_transpose(image)
            if image.mode in ("RGBA", "LA") or "transparency" in image.info:
                rgba = image.convert("RGBA")
                background = Image.new("RGB", rgba.size, "white")
                background.paste(rgba, mask=rgba.getchannel("A"))
                image = background
            else:
                image = image.convert("RGB")

            thumbnail = image.copy()
            width, height = thumbnail.size
            if height > thumb_height:
                thumbnail = thumbnail.resize(
                    (max(1, int(width * thumb_height / height)), thumb_height),
                    Image.LANCZOS,
                )

            # rev25-13: both variants pay the extra entropy pass.  The full
            # variant is not list-view-only — it's requested on every artist/
            # album detail-page visit and in the cover-pick match dialogs — so
            # the CPU cost (paid once, in a background thread, when the image
            # is first cached) buys back real bytes on every one of those
            # future serves plus a smaller permanent on-disk footprint.
            output = BytesIO()
            image.save(output, "JPEG", quality=90, optimize=True)
            thumb_output = BytesIO()
            thumbnail.save(thumb_output, "JPEG", quality=82, optimize=True)
            return output.getvalue(), thumb_output.getvalue()
    except Exception as exc:  # noqa: BLE001
        logger.debug("artwork image validation failed: %s", exc)
        return None


def _normalize_jpeg(data: bytes) -> Optional[bytes]:
    """Validate arbitrary image bytes and encode the one cache format: JPEG."""
    variants = _normalize_jpeg_variants(data)
    return variants[0] if variants else None


def _unique_tmp_path(dst: Path, suffix: str = ".tmp") -> Path:
    """Per-writer staging path for an atomic ``os.replace`` into ``dst``.

    dd28-24: a fixed ``<name>.tmp`` is only safe when writers to the same
    destination are serialized, and the thumbnail writers are not — two HTTP
    requests for the same artist's thumbnail race each other outside any lock.
    Interleaved writes into one shared staging file produce a spliced JPEG that
    still starts with ``FF D8 FF``, so :func:`is_cached_jpeg` accepts it
    permanently.  A per-writer name makes each ``os.replace`` publish exactly
    the bytes its own writer produced.
    """
    unique = f"{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}"
    return dst.with_name(f"{dst.name}.{unique}{suffix}")


def _discard_tmp_path(tmp: Path) -> None:
    """Remove a staging file that never made it through ``os.replace``."""
    try:
        tmp.unlink()
    except OSError:
        pass


def _write_thumbnail_bytes(dst: Path, data: bytes) -> None:
    tmp = _unique_tmp_path(dst)
    try:
        tmp.write_bytes(data)
        os.replace(tmp, dst)
    except OSError as exc:
        logger.debug("thumbnail generation failed for %s: %s", dst, exc)
    finally:
        _discard_tmp_path(tmp)


def _write_thumbnail(src: Path, dst: Path, height: int = 256) -> None:
    """Write a small JPEG thumbnail (Lidarr-style) for fast list rendering."""
    tmp = _unique_tmp_path(dst)
    try:
        from PIL import Image
        with Image.open(src) as im:
            im = im.convert("RGB")
            w, h = im.size
            if h > height:
                im = im.resize((max(1, int(w * height / h)), height), Image.LANCZOS)
            im.save(tmp, "JPEG", quality=82, optimize=True)
            os.replace(tmp, dst)
    except Exception as e:  # noqa: BLE001
        logger.debug("thumbnail generation failed for %s: %s", src, e)
    finally:
        _discard_tmp_path(tmp)


def _resolve_abs(file_path: str, config_manager) -> Optional[str]:
    try:
        from core.library2.paths import resolve_lib2_path
        return resolve_lib2_path(file_path, config_manager=config_manager)
    except Exception as e:  # noqa: BLE001
        logger.debug("path resolve failed for %s: %s", file_path, e)
        return None


def _embedded_art_for_album(conn, config_manager, album_id: int) -> Optional[bytes]:
    """Extract embedded cover from any track file belonging to the album."""
    from core.library2.track_files import primary_order
    from core.metadata.art_apply import extract_embedded_art
    rows = conn.execute(
        f"""
        SELECT tf.path FROM lib2_track_files tf
        JOIN lib2_tracks t ON t.id = tf.track_id
        WHERE t.album_id = ? AND tf.path IS NOT NULL
          AND COALESCE(tf.file_state,'active')
              NOT IN ('missing_confirmed','deleted')
        ORDER BY t.track_number, t.id, {primary_order('tf')} LIMIT 5
        """,
        (album_id,),
    ).fetchall()
    for row in rows:
        abs_path = _resolve_abs(row["path"], config_manager)
        # resolve_lib2_path already guarantees an existing path.  Avoid a
        # duplicate stat here; it is especially costly on NAS mounts.  The
        # canonical extractor still performs its own file-type guard.
        if abs_path:
            data = extract_embedded_art(abs_path)
            if data:
                return data
    return None


# what a folder's own cover is called, in the order Plex, Jellyfin and
# Navidrome look for one
_ALBUM_FOLDER_STEMS = ("cover", "folder", "front", "album", "albumart")
_ARTIST_FOLDER_STEMS = ("artist", "folder", "poster")
_FOLDER_IMAGE_EXTS = ("jpg", "jpeg", "png", "webp")
_DISC_FOLDER = re.compile(r"^(cd|disc|disk)\s*\d+$", re.I)


def _folder_image(directory: Optional[str], stems: tuple) -> Optional[bytes]:
    """A cover image sitting in ``directory`` under one of ``stems``, read once."""
    if not directory:
        return None
    try:
        names = {name.lower(): name for name in os.listdir(directory)}
    except OSError:
        return None
    for stem in stems:
        for ext in _FOLDER_IMAGE_EXTS:
            found = names.get(f"{stem}.{ext}")
            if not found:
                continue
            path = os.path.join(directory, found)
            try:
                if os.path.getsize(path) > MAX_REMOTE_ARTWORK_BYTES:
                    continue
                with open(path, "rb") as handle:
                    return handle.read()
            except OSError:
                continue
    return None


def _album_folders(conn, config_manager, album_id: int) -> list:
    """The folders an album's files live in; a Disc 1/CD2 folder stands in
    for the release folder above it too."""
    from core.library2.track_files import primary_order
    folders: list = []
    for row in conn.execute(
            f"""SELECT tf.path FROM lib2_track_files tf JOIN lib2_tracks t ON t.id = tf.track_id
                WHERE t.album_id = ? AND tf.path IS NOT NULL
                  AND COALESCE(tf.file_state,'active') NOT IN ('missing_confirmed','deleted')
                ORDER BY t.track_number, t.id, {primary_order('tf')} LIMIT 5""",
            (album_id,)):
        abs_path = _resolve_abs(row["path"], config_manager)
        if not abs_path:
            continue
        folder = os.path.dirname(abs_path)
        for candidate in ((folder, os.path.dirname(folder))
                          if _DISC_FOLDER.match(os.path.basename(folder)) else (folder,)):
            if candidate and candidate not in folders:
                folders.append(candidate)
    return folders


def _folder_art_for_album(conn, config_manager, album_id: int) -> Optional[bytes]:
    for folder in _album_folders(conn, config_manager, album_id):
        data = _folder_image(folder, _ALBUM_FOLDER_STEMS)
        if data:
            return data
    return None


def _folder_art_for_artist(conn, config_manager, artist_id: int) -> Optional[bytes]:
    """artist.jpg (or folder.jpg) in the artist's own folder: the folder above
    a release it fronts, and only when that folder carries the artist's name,
    so a shared Music root's folder.jpg never becomes everyone's portrait."""
    from core.library2.importer import normalize_name
    row = conn.execute("SELECT name FROM lib2_artists WHERE id=?", (artist_id,)).fetchone()
    if not row or not row["name"]:
        return None
    key = normalize_name(row["name"])
    for album in conn.execute("SELECT id FROM lib2_albums WHERE primary_artist_id=? LIMIT 5",
                              (artist_id,)):
        for folder in _album_folders(conn, config_manager, album["id"]):
            parent = os.path.dirname(folder)
            if parent and normalize_name(os.path.basename(parent)) == key:
                data = _folder_image(parent, _ARTIST_FOLDER_STEMS)
                if data:
                    return data
    return None


# remote art that answered 404 / 410: gone for good, not a hiccup (#2383)
_gone_urls: set = set()


def _forget_dead_image_url(conn, kind: str, entity_id: int, url: str) -> None:
    """the stored picture will never load again: stop offering it, so the
    provider walk runs and nothing claims the album has art it doesn't"""
    table = {"artist": "lib2_artists", "album": "lib2_albums"}.get(kind)
    if not table:
        return
    try:
        conn.execute(f"UPDATE {table} SET image_url=NULL WHERE id=? AND image_url=?", (entity_id, url))
        conn.commit()
        logger.info("artwork: %s %s's stored picture is gone (%s), looking elsewhere", kind, entity_id, url)
    except Exception as e:  # noqa: BLE001
        logger.debug("could not clear dead image url (%s %s): %s", kind, entity_id, e)


def _caa_release_group_art(conn, album_id: int, url: str) -> Optional[bytes]:
    """a Cover Art Archive release with no art of its own (bootlegs often have
    none): its release group's cover, when it has one. stored in place of the
    dead link so the library and the next re-tag use it"""
    import re as _re
    m = _re.search(r"coverartarchive\.org/release/([0-9a-fA-F-]{36})", url)
    if not m:
        return None
    try:
        row = conn.execute("SELECT musicbrainz_release_group_id FROM lib2_albums WHERE id=?",
                           (album_id,)).fetchone()
        group = (row[0] if row else None) or None
    except Exception:  # noqa: BLE001 - an older schema: ask musicbrainz
        group = None
    if not group:
        try:
            from core.musicbrainz_service import get_musicbrainz_service
            group = get_musicbrainz_service().lookup_release_group(m.group(1))
        except Exception as e:  # noqa: BLE001
            logger.debug("release group lookup failed for %s: %s", m.group(1), e)
            return None
    if not group:
        return None
    group_url = f"https://coverartarchive.org/release-group/{group}/front-1200"
    try:
        data = _download_remote_artwork(group_url)
    except Exception as e:  # noqa: BLE001
        logger.debug("release group art failed (%s): %s", group_url, e)
        return None
    if data:
        try:
            conn.execute("UPDATE lib2_albums SET image_url=? WHERE id=? AND image_url=?", (group_url, album_id, url))
            conn.commit()
        except Exception as e:  # noqa: BLE001
            logger.debug("could not store release group art url (%s): %s", album_id, e)
    return data


def _heal_media_server_cover(conn, album_id: int, url: str) -> Optional[bytes]:
    """the media server's stored cover id is stale (navidrome gives an album a
    new id when its tags change): find the album there again by title and
    artist, store the new reference, fetch it (#2383)"""
    try:
        from core.media_server.engine import get_media_server_engine
        client = get_media_server_engine().active_client()
        finder = getattr(client, "find_album_cover_ref", None)
        if not callable(finder):
            return None
        row = conn.execute(
            "SELECT al.title, ar.name FROM lib2_albums al "
            "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE al.id=?", (album_id,)).fetchone()
        if not row or not row[0]:
            return None
        fresh = finder(row[1] or "", row[0])
        if not fresh or fresh == url:
            return None
        data = _media_server_image(client, fresh, "album", album_id)
        if data:
            conn.execute("UPDATE lib2_albums SET image_url=? WHERE id=? AND image_url=?", (fresh, album_id, url))
            conn.commit()
            logger.info("artwork: album %s's media server cover moved, now %s", album_id, fresh)
        return data
    except Exception as e:  # noqa: BLE001
        logger.debug("media server cover heal failed (%s): %s", album_id, e)
        return None


def _media_server_image(client, url: str, kind: str, entity_id: int) -> Optional[bytes]:
    """an image from the media server, or None. a subsonic server answers a
    missing cover with 200 and an error body, so only an image counts"""
    hook = getattr(client, "image_fetch_url", None)
    if not callable(hook):
        hook = getattr(client, "image_url", None)
    absolute = hook(url) if callable(hook) else None
    if not absolute or not str(absolute).startswith(("http://", "https://")):
        return None
    try:
        import requests
        response = requests.get(absolute, timeout=10, stream=True)  # the user's own media server
        if response.status_code != 200:
            return None
        headers = getattr(response, "headers", None) or {}
        if not str(headers.get("Content-Type") or "image/").lower().startswith("image/"):
            # subsonic's "Artwork not found" (70) is a final answer
            try:
                err = ((response.json() or {}).get("subsonic-response") or {}).get("error") or {}
                if str(err.get("code")) == "70":
                    _gone_urls.add(url)
            except Exception:  # noqa: BLE001 - an xml body, or no body: not sure, keep it
                logger.debug("media server cover answer unreadable for %s", url)
            return None
        data = response.raw.read(MAX_REMOTE_ARTWORK_BYTES + 1, decode_content=True)
        return data if data and len(data) <= MAX_REMOTE_ARTWORK_BYTES else None
    except Exception as e:  # noqa: BLE001
        logger.debug("media-server image fetch failed (%s %s): %s", kind, entity_id, e)
        return None


def _stored_image(conn, kind: str, entity_id: int) -> Optional[bytes]:
    """The picture the library already had for this row: a media server's own
    image (fetched through the configured server, token and all) or a
    provider image an enrichment worker picked. It is what the page showed
    before the upgrade, so an artist keeps the photo you knew."""
    table = {"artist": "lib2_artists", "album": "lib2_albums"}.get(kind)
    if not table:
        return None
    row = conn.execute(f"SELECT image_url FROM {table} WHERE id=?", (entity_id,)).fetchone()
    url = str((row["image_url"] if row else "") or "").strip()
    if not url:
        return None
    from core.metadata.artwork import is_placeholder_image_url
    if is_placeholder_image_url(url):
        # a provider's "no photo" picture is no picture: the folder, the
        # provider walk and the artist's own covers come next
        return None
    if url.startswith("http") and _public_remote_artwork_url(url):
        try:
            data = _download_remote_artwork(url)
        except Exception as e:  # noqa: BLE001
            logger.debug("stored image download failed (%s %s): %s", kind, entity_id, e)
            return None
        if data or url not in _gone_urls:
            return data
        # gone for good (404): a cover art archive release with no art of
        # its own may have its release group's; else stop offering the link
        if kind == "album":
            data = _caa_release_group_art(conn, entity_id, url)
            if data:
                return data
        _forget_dead_image_url(conn, kind, entity_id, url)
        return None
    try:
        from core.media_server.engine import get_media_server_engine
        client = get_media_server_engine().active_client()
    except Exception as e:  # noqa: BLE001
        logger.debug("media-server client unavailable (%s %s): %s", kind, entity_id, e)
        return None
    # the server's own download address when it has one: image_url may be a
    # link for the browser only (navidrome's cover proxy, #2293)
    data = _media_server_image(client, url, kind, entity_id)
    if data or kind != "album":
        return data
    # the stored cover id may be stale: find the album on the server again
    data = _heal_media_server_cover(conn, entity_id, url)
    if data is None and url in _gone_urls:
        _forget_dead_image_url(conn, kind, entity_id, url)
    return data


def _provider_art_url(
    conn, kind: str, entity_id: int, *, deadline: Optional[float] = None
) -> Optional[str]:
    """Best-effort provider image URL from stored external IDs / names (no media
    server). Artists use the artist-image resolver; albums use the cover-art
    lookup across whatever providers are available (CAA/Deezer/iTunes/Spotify…).

    ``deadline`` bounds the sequential provider walk (dd28-04)."""
    try:
        if kind == "artist":
            row = conn.execute(
                "SELECT id, spotify_id, musicbrainz_id, external_ids, name "
                "FROM lib2_artists WHERE id=?",
                (entity_id,),
            ).fetchone()
            if not row:
                return None
            source_ids = _source_ids(row["external_ids"])
            if row["spotify_id"]:
                source_ids["spotify"] = row["spotify_id"]
            if row["musicbrainz_id"]:
                source_ids["musicbrainz"] = row["musicbrainz_id"]
            from core.library2.metadata_overrides import project_metadata
            effective, _overrides = project_metadata(
                conn,
                entity_type="artist",
                entity_id=row["id"],
                provider_fields=dict(row),
            )
            from core.library2.provider_adapters import fetch_artwork_url
            result = fetch_artwork_url(
                "artist",
                artist_name=effective["name"],
                source_ids=source_ids,
                deadline=deadline,
            )
            return result.url if result else None
        elif kind == "album":
            row = conn.execute(
                """SELECT al.id, al.title, al.spotify_id, al.musicbrainz_id,
                          al.musicbrainz_release_group_id,
                          al.external_ids, ar.id AS artist_id,
                          ar.name AS artist_name,
                          ed.spotify_id AS edition_spotify_id,
                          ed.musicbrainz_id AS edition_musicbrainz_id,
                          ed.external_ids AS edition_external_ids
                   FROM lib2_albums al JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                   LEFT JOIN lib2_release_editions ed
                          ON ed.release_group_id=al.id AND ed.is_default=1
                   WHERE al.id = ?""",
                (entity_id,),
            ).fetchone()
            if not row:
                return None
            source_ids = _source_ids(row["external_ids"])
            source_ids.update(_source_ids(row["edition_external_ids"]))
            for source, value in (
                ("spotify", row["edition_spotify_id"] or row["spotify_id"]),
                ("musicbrainz", row["edition_musicbrainz_id"] or row["musicbrainz_id"]),
            ):
                if value:
                    source_ids[source] = value
            from core.library2.metadata_overrides import project_metadata
            album_effective, _album_overrides = project_metadata(
                conn,
                entity_type="release_group",
                entity_id=row["id"],
                provider_fields=dict(row),
            )
            artist_effective, _artist_overrides = project_metadata(
                conn,
                entity_type="artist",
                entity_id=row["artist_id"],
                provider_fields={"name": row["artist_name"]},
            )
            from core.library2.provider_adapters import fetch_artwork_url
            result = fetch_artwork_url(
                "album",
                artist_name=artist_effective["name"],
                album_title=album_effective["title"],
                source_ids=source_ids,
                deadline=deadline,
                # A different MusicBrainz entity than source_ids['musicbrainz']
                # and a different Cover Art Archive endpoint, so it cannot ride
                # in that provider-keyed mapping.
                release_group_id=row["musicbrainz_release_group_id"],
            )
            return result.url if result else None
    except Exception as e:  # noqa: BLE001
        logger.debug("provider art lookup failed (%s %s): %s", kind, entity_id, e)
    return None


def _source_ids(raw: Any) -> Dict[str, str]:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {
        str(source).strip().lower(): str(provider_id).strip()
        for source, provider_id in value.items()
        if str(source).strip() and str(provider_id).strip()
    }


_OVERRIDE_ENTITY_TYPE = {"album": "release_group", "artist": "artist"}


def _manual_art_override_url(conn, kind: str, entity_id: int) -> Optional[str]:
    """A user-picked cover (docs §49 art picker) always wins over the
    auto-resolved embedded/provider image — mirrors the legacy picker's "a
    manual pick pins the choice" guarantee, but via the existing
    ``lib2_metadata_overrides`` store (``image_url`` field) instead of a
    parallel pin flag."""
    entity_type = _OVERRIDE_ENTITY_TYPE.get(kind)
    if entity_type is None:
        return None
    try:
        from core.library2.metadata_overrides import get_field_overrides
        overrides = get_field_overrides(conn, entity_type=entity_type, entity_id=entity_id)
    except Exception as e:  # noqa: BLE001
        logger.debug("manual art override lookup failed (%s %s): %s", kind, entity_id, e)
        return None
    override = overrides.get("image_url")
    return str(override.value) if override and override.value else None


def manual_art_override_url(conn, kind: str, entity_id: int) -> Optional[str]:
    """Public read of the user-picked artwork override.

    Callers outside the build path need the same answer ``build_artwork`` uses
    when deciding whether artwork *exists* for an entity — e.g. the retag write
    (issues.md T-04/T-05), which must not claim a cover is available when it
    isn't, nor miss one the user pinned by hand. Unlike ``_provider_art_url``
    this is a pure DB read, cheap enough for a per-row check.
    """
    return _manual_art_override_url(conn, kind, entity_id)


_placeholder_sweep_done: set = set()


_SHARED_PICTURE_MIN = 3


def _shared_artist_pictures(database, conn) -> List[int]:
    """Artists whose cached picture is byte for byte the same as two or more
    other artists': a server or provider "no picture" image, built before a
    real one was stored and never rebuilt. Unrelated artists don't share a
    photo; a hand-picked picture is left alone."""
    import hashlib

    groups: Dict[str, List[int]] = {}
    try:
        for path in artwork_dir(database).glob("artist_*_t.jpg"):
            try:
                artist_id = int(path.name[len("artist_"):-len("_t.jpg")])
                digest = hashlib.md5(path.read_bytes()).hexdigest()
            except (ValueError, OSError):
                continue
            groups.setdefault(digest, []).append(artist_id)
    except OSError:
        return []
    shared = [i for ids in groups.values() if len(ids) >= _SHARED_PICTURE_MIN for i in ids]
    if not shared:
        return []
    marks = ",".join("?" * len(shared))
    locked = {int(r[0]) for r in conn.execute(
        f"SELECT id FROM lib2_artists WHERE id IN ({marks}) AND COALESCE(art_locked, 0)=1",
        shared).fetchall()}
    return [i for i in shared if i not in locked]


def _forget_placeholder_artist_art_once(database, conn) -> None:
    """Once per process and database: an artist whose stored picture is a
    provider placeholder (deezer's grey silhouette) loses that url, unless
    someone picked it by hand, and its cached copy, so the next build finds a
    real picture or shows the placeholder card. A cached picture shared by
    unrelated artists goes too (_shared_artist_pictures). After the first run
    there is nothing left to do."""
    key = str(getattr(database, "database_path", "") or id(database))
    if key in _placeholder_sweep_done:
        return
    _placeholder_sweep_done.add(key)
    try:
        from contextlib import closing

        from core.library2.native_enrich import clear_placeholder_artist_images
        # its own connection: the caller's may be mid-transaction
        opener = getattr(database, "_get_connection", None)
        if opener is None:
            return
        with closing(opener()) as own:
            ids = clear_placeholder_artist_images(own)["artist_ids"]
            if ids:
                own.commit()
            ids = sorted(set(ids) | set(_shared_artist_pictures(database, own)))
        if not ids:
            return
        for artist_id in ids:
            for path in (artwork_file(database, "artist", artist_id),
                         thumb_file(database, "artist", artist_id)):
                try:
                    if path.exists():
                        path.unlink()
                except OSError:
                    pass
        logger.info("artwork: dropped placeholder pictures from %d artists", len(ids))
    except Exception as e:  # noqa: BLE001 - a sweep that fails costs nothing
        logger.debug("placeholder artist art sweep failed: %s", e)


# nobody had a picture of this one: not asked again for an hour. a page or a
# music app draws an artist without one over and over, and each time every
# source was searched, seconds long, for the same nothing (#3130). it's asked
# again at once when its name or ids change, and by a refresh. pictures here
# (stored, in the folder, in the files) are looked at every time
NO_PICTURE_FOR_S = 3600.0
_NO_PICTURE_MAX = 20_000
_no_picture: Dict[Tuple[str, str, int], Tuple[float, tuple]] = {}
_no_picture_guard = threading.Lock()


def _asked_for(conn, kind: str, entity_id: int) -> tuple:
    """what a source is asked by"""
    if kind == "artist":
        sql = "SELECT name, spotify_id, musicbrainz_id, external_ids FROM lib2_artists WHERE id = ?"
    else:
        sql = ("SELECT title, primary_artist_id, spotify_id, musicbrainz_id, musicbrainz_release_group_id, "
               "external_ids FROM lib2_albums WHERE id = ?")
    row = conn.execute(sql, (int(entity_id),)).fetchone()
    return tuple(row) if row else ()


def _somebodys_picture(database, conn, kind: str, entity_id: int, *, deadline: float,
                       force: bool) -> Optional[str]:
    """``_provider_art_url``, remembering for a while that there is none"""
    key = (str(getattr(database, "database_path", id(database))), kind, int(entity_id))
    asked = _asked_for(conn, kind, entity_id)
    if not force:
        with _no_picture_guard:
            until, by = _no_picture.get(key, (0.0, ()))
        if by == asked and time.monotonic() < until:
            return None
    url = _provider_art_url(conn, kind, entity_id, deadline=deadline)
    with _no_picture_guard:
        if url:
            _no_picture.pop(key, None)
        elif time.monotonic() < deadline:       # out of time isn't "there is none"
            if len(_no_picture) >= _NO_PICTURE_MAX:
                _no_picture.clear()
            _no_picture[key] = (time.monotonic() + NO_PICTURE_FOR_S, asked)
    return url


def build_artwork(database, conn, config_manager, kind: str, entity_id: int,
                  *, force: bool = False) -> Optional[str]:
    """Resolve + cache artwork for an artist/album; return the on-disk jpg path.

    ``kind`` is 'artist' or 'album'. Returns None when no art could be found.
    Idempotent: a cached file is reused unless ``force`` is set.  Concurrent
    callers for the same database/entity are single-flighted so an immediate
    UI browse cannot duplicate a running background provider/NAS lookup.
    """
    _forget_placeholder_artist_art_once(database, conn)
    with _build_lock(database, kind, entity_id):
        return _build_artwork_unlocked(
            database, conn, config_manager, kind, entity_id, force=force
        )


# dd28-04: a build holds the per-entity lock for its whole provider walk, and
# anything waiting on that lock — including a user's "apply this photo" click —
# waits with it.  Cap the walk so the lock has a knowable worst-case hold time.
PROVIDER_WALK_BUDGET_S = 25.0


def _build_artwork_unlocked(database, conn, config_manager, kind: str, entity_id: int,
                            *, force: bool = False) -> Optional[str]:
    deadline = time.monotonic() + PROVIDER_WALK_BUDGET_S
    out = artwork_file(database, kind, entity_id)
    if out.exists() and not is_cached_jpeg(out):
        # Self-heal caches created before artwork bytes were normalized.
        try:
            out.unlink()
            old_thumb = thumb_file(database, kind, entity_id)
            if old_thumb.exists():
                old_thumb.unlink()
        except OSError:
            return None
    elif out.exists() and not force:
        return str(out)
    # A forced rebuild keeps the cached cover until a new one is in hand. It
    # used to delete it first, so every Refresh & Scan blanked the page's
    # covers until the background build caught up, and a failed lookup lost
    # the cover outright.

    data: Optional[bytes] = None
    override_url = _manual_art_override_url(conn, kind, entity_id)
    if override_url:
        try:
            data = _download_remote_artwork(override_url)
        except Exception as e:  # noqa: BLE001
            logger.debug("manual art override download failed (%s %s): %s", kind, entity_id, e)

    provider_attempted = False
    if not data and kind == "album":
        # the files' own cover, then the folder's, then the cover the library
        # already showed. only then a provider
        data = (_embedded_art_for_album(conn, config_manager, entity_id)
                or _folder_art_for_album(conn, config_manager, entity_id)
                or _stored_image(conn, kind, entity_id))
    elif not data and kind == "artist":
        # the photo the library already showed, then artist.jpg in the
        # artist's folder, before asking any provider
        data = (_stored_image(conn, kind, entity_id)
                or _folder_art_for_artist(conn, config_manager, entity_id))
    if not data and kind == "artist":
        # §52.5: an artist photo is semantically different from an album
        # cover. Prefer the provider's artist image; embedded album art is the
        # resilient fallback for providers/artists without one.
        provider_attempted = True
        url = _somebodys_picture(database, conn, kind, entity_id, deadline=deadline, force=force)
        if url:
            try:
                data = _download_remote_artwork(url)
            except Exception as e:  # noqa: BLE001
                logger.debug("provider image download failed: %s", e)

        # Only a release this artist FRONTS. A cover is a poor portrait at the
        # best of times; the cover of somebody else's record is simply a
        # picture of somebody else — that fallback put "Peace Is The Mission
        # (Extended)" on the artist pages of 2 Chainz, DJ Snake and Dillon
        # Francis, who are guests on it. A guest with no provider photo gets
        # the placeholder, which is the honest answer.
        album = conn.execute(
            """
            SELECT al.id FROM lib2_albums al
            WHERE al.primary_artist_id = ?
               OR al.id IN (SELECT album_id FROM lib2_album_artists
                             WHERE artist_id = ? AND role = 'primary')
            ORDER BY (al.album_type <> 'single') DESC, al.year DESC LIMIT 1
            """,
            (entity_id, entity_id),
        ).fetchone()
        if album:
            if not data:
                data = _embedded_art_for_album(conn, config_manager, album["id"])

    if not data and not provider_attempted:
        url = _somebodys_picture(database, conn, kind, entity_id, deadline=deadline, force=force)
        if url:
            try:
                data = _download_remote_artwork(url)
            except Exception as e:  # noqa: BLE001
                logger.debug("provider image download failed: %s", e)

    if not data:
        return None
    variants = _normalize_jpeg_variants(data)
    if not variants:
        return None
    data, thumbnail = variants
    thumb_out = thumb_file(database, kind, entity_id)
    try:
        unchanged = out.read_bytes() == data
    except OSError:
        unchanged = False
    if unchanged:
        # Same cover: the file and its ?v= stay, so nothing reloads.
        if not thumb_out.exists():
            _write_thumbnail_bytes(thumb_out, thumbnail)
        return str(out)
    tmp = _unique_tmp_path(out, ".writing")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, out)
        _write_thumbnail_bytes(thumb_out, thumbnail)
        forget_artwork_versions(database, kind, entity_id)
        return str(out)
    except OSError as e:
        logger.debug("artwork write failed (%s %s): %s", kind, entity_id, e)
        return None
    finally:
        _discard_tmp_path(tmp)


_background_executor: Optional[ThreadPoolExecutor] = None
_background_executor_workers: int = 0
_background_inflight: set = set()
_background_guard = threading.Lock()
# rev25-08: submit() has no native queue bound — a client abusing the artwork
# endpoint, or repeated renders of a page full of uncached covers, could grow
# the pending queue faster than the pool drains it, each entry eventually
# opening its own DB connection when it runs.  Beyond this many
# scheduled-or-running entities, new requests fall back to the placeholder
# contract instead of queuing (dropped, not queued without bound).
_MAX_BACKGROUND_QUEUE = 500


def drop_borrowed_album_cover_portraits(database, conn) -> list:
    """Delete cached artist portraits that are really a foreign album's cover.

    Narrowing the fallback to releases an artist FRONTS does not un-cache what
    the old rule already produced, and nothing else has a reason to touch those
    rows — 2 Chainz's portrait stayed byte-identical to the cover of "Peace Is
    The Mission (Extended)", a release he only guests on, because his provider
    id is legitimately his own.

    Byte equality with a cached album cover is the exact test: that is what the
    fallback did, so it is what it left behind. A cover cached for a release
    the artist does front is left alone — a weak portrait, but his.

    Returns the artist ids whose cached image was dropped; the next render
    rebuilds them under the current rule.
    """
    directory = artwork_dir(database)
    try:
        entries = list(directory.iterdir())
    except OSError:
        return []

    def _digest(path) -> Optional[str]:
        try:
            return hashlib.md5(path.read_bytes()).hexdigest()  # noqa: S324
        except OSError:
            return None

    albums_by_digest: Dict[str, set] = {}
    artists: Dict[int, str] = {}
    for entry in entries:
        name = entry.name
        if not name.endswith(".jpg") or name.endswith("_t.jpg"):
            continue
        kind, _, rest = name[:-4].partition("_")
        if not rest.isdigit():
            continue
        digest = _digest(entry)
        if digest is None:
            continue
        if kind == "album":
            albums_by_digest.setdefault(digest, set()).add(int(rest))
        elif kind == "artist":
            artists[int(rest)] = digest

    dropped = []
    for artist_id, digest in sorted(artists.items()):
        album_ids = albums_by_digest.get(digest)
        if not album_ids:
            continue
        marks = ",".join("?" for _ in album_ids)
        fronted = conn.execute(
            f"""SELECT 1 FROM lib2_albums al
                 WHERE al.id IN ({marks})
                   AND (al.primary_artist_id = ?
                        OR al.id IN (SELECT album_id FROM lib2_album_artists
                                      WHERE artist_id = ? AND role = 'primary'))
                 LIMIT 1""",
            (*sorted(album_ids), artist_id, artist_id),
        ).fetchone()
        if fronted is not None:
            continue
        if invalidate_artwork(database, "artist", artist_id):
            dropped.append(artist_id)
    if dropped:
        logger.info("dropped %d borrowed album-cover portraits", len(dropped))
    return dropped


def shutdown_background_executor() -> None:
    """Best-effort teardown for the background artwork pool.

    rev25-08: ``ThreadPoolExecutor`` registers a non-daemon ``threading``
    atexit hook that joins its worker threads — an in-flight provider
    download stuck on a slow socket used to delay interpreter exit, and with
    it the container's response to SIGTERM.  Called from the app's own
    shutdown handler, alongside every other pool in ``web_server.py``'s
    ``_shutdown_runtime_components``.  A no-op if the pool was never created.
    Also clears the module reference, so a stray scheduling call afterwards
    builds a fresh pool instead of hitting the shut-down one's ``RuntimeError``.
    """
    global _background_executor
    with _background_guard:
        executor = _background_executor
        _background_executor = None
    if executor is not None:
        executor.shutdown(wait=False, cancel_futures=True)


def schedule_artwork_build(database, config_manager, kind: str, entity_id: int):
    """Resolve one entity's artwork off the caller's thread (perf25-02).

    The cold path costs a provider walk, an HTTP download and two JPEG encodes;
    doing that inside the artwork request pins a web worker per uncached image
    on a page.  Callers instead answer with the placeholder contract right away
    and let this bounded pool fill the cache for the next render.

    Returns the scheduled :class:`~concurrent.futures.Future`, or ``None`` when
    a build for the same entity is already queued/running, or the background
    queue is already saturated.  ``build_artwork`` still owns the per-entity
    single-flight lock, so a concurrent HTTP or precache build can never be
    duplicated either.
    """
    global _background_executor, _background_executor_workers
    key = (str(database.database_path), kind, int(entity_id))
    with _background_guard:
        if key in _background_inflight:
            return None
        if len(_background_inflight) >= _MAX_BACKGROUND_QUEUE:
            logger.debug(
                "background artwork queue full (%d), dropping %s %s",
                len(_background_inflight), kind, entity_id,
            )
            return None
        desired_workers = _precache_max_workers(config_manager)
        if _background_executor is None:
            _background_executor = ThreadPoolExecutor(
                max_workers=desired_workers,
                thread_name_prefix="Lib2ArtworkBg",
            )
            _background_executor_workers = desired_workers
        elif desired_workers != _background_executor_workers and not _background_inflight:
            # rev25-08: the pool's worker count was frozen from whichever
            # caller happened to construct it first — a later change to
            # ``library_v2.artwork_cache_workers``/``auto_import.max_workers``
            # never took effect without a process restart, unlike
            # precache_all_artwork, which reads fresh on every run. Nothing is
            # queued/running right now, so it's safe to replace the pool.
            _background_executor.shutdown(wait=False)
            _background_executor = ThreadPoolExecutor(
                max_workers=desired_workers,
                thread_name_prefix="Lib2ArtworkBg",
            )
            _background_executor_workers = desired_workers
        executor = _background_executor
        _background_inflight.add(key)

    def _run() -> bool:
        # rev25-01: the key must be released no matter which step fails —
        # including connection acquisition itself.  A single finally around
        # the whole body (rather than a separate try/except just for
        # _get_connection) is what guarantees that; a transient connection
        # error used to leak the key and pin this entity to its placeholder
        # for the rest of the process's life.
        conn = None
        try:
            try:
                conn = database._get_connection()
            except Exception as exc:  # noqa: BLE001
                logger.debug("background artwork connection failed: %s", exc)
                return False
            try:
                return bool(
                    build_artwork(database, conn, config_manager, kind, int(entity_id))
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "background artwork build failed (%s %s): %s", kind, entity_id, exc
                )
                return False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("background artwork connection close failed: %s", exc)
            # Released inside the worker, not in a done-callback: the entity
            # must be schedulable again the moment its build is over, and a
            # callback can still be pending when the future already resolved.
            with _background_guard:
                _background_inflight.discard(key)

    try:
        return executor.submit(_run)
    except RuntimeError as exc:  # interpreter/executor shutdown
        logger.debug("background artwork scheduling failed: %s", exc)
        with _background_guard:
            _background_inflight.discard(key)
        return None


def artwork_build_states(database, kind: str, entity_ids) -> Dict[int, Dict[str, Any]]:
    """Report where each entity's artwork stands: ready, pending or nothing.

    rev25-02: the placeholder contract (404 + ``X-Artwork-Pending``) told a
    *browser* nothing an ``<img>`` could act on, and the client's three fixed
    retries regularly expired before a cold provider walk finished — a
    perfectly resolvable cover could stay a placeholder until the next full
    page load.  Callers poll this instead, so the wait is bounded by the real
    build rather than by a constant.

    ``ready`` carries the cache-bust version to request.  ``unavailable`` means
    there is nothing in flight and nothing on disk — deliberately *not* a
    reason to schedule another walk here.
    """
    kind = str(kind or "").strip().lower()
    out: Dict[int, Dict[str, Any]] = {}
    with _background_guard:
        inflight = {
            key for key in _background_inflight
            if key[0] == str(database.database_path) and key[1] == kind
        }
    for raw_id in entity_ids:
        try:
            entity_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        version = artwork_version(database, kind, entity_id)
        if version:
            out[entity_id] = {"state": "ready", "version": version}
        elif (str(database.database_path), kind, entity_id) in inflight:
            out[entity_id] = {"state": "pending"}
        else:
            out[entity_id] = {"state": "unavailable"}
    return out


def schedule_missing_artwork(database, config_manager, targets) -> int:
    """Warm the artwork cache for entities that just joined the library.

    perf25-04/rev25-04: the batch precache job only knows the state of its
    last run, so an artist added by a finished download or a freshly expanded
    discography stayed cold until someone browsed it.  Callers pass
    ``(kind, entity_id)`` pairs after their own commit — typically one album
    plus its artist, never the whole library — so each target is checked with
    its own stat via :func:`artwork_version` instead of a full directory scan;
    a per-download import used to re-scandir the entire cache directory here,
    which is exactly the blocking I/O perf25-04 was meant to remove.  The rest
    are queued on the same bounded background pool.  Never raises — artwork is
    presentation data.
    """
    scheduled = 0
    try:
        seen = set()
        for kind, entity_id in targets or ():
            try:
                key = (str(kind), int(entity_id))
            except (TypeError, ValueError):
                continue
            if key in seen or artwork_version(database, key[0], key[1]) > 0:
                continue
            seen.add(key)
            if schedule_artwork_build(database, config_manager, key[0], key[1]) is not None:
                scheduled += 1
    except Exception as exc:  # noqa: BLE001
        logger.debug("eager artwork scheduling failed: %s", exc)
    return scheduled


def _precache_max_workers(config_manager, default: int = 6) -> int:
    """Return bounded artwork concurrency.

    Artwork is predominantly independent NAS/network I/O, unlike the heavier
    auto-import pipeline.  It therefore gets a dedicated optional knob and a
    higher default, while retaining ``auto_import.max_workers`` as a backwards-
    compatible fallback for installations that already tuned it.  The hard cap
    prevents an accidental setting from stampeding providers or a NAS.
    """
    if config_manager is None:
        return default
    try:
        configured = config_manager.get("library_v2.artwork_cache_workers", None)
        if configured is None:
            configured = config_manager.get("auto_import.max_workers", default)
        return min(16, max(1, int(configured)))
    except Exception:  # noqa: BLE001
        return default


def precache_all_artwork(database, config_manager, *, progress=None) -> Dict[str, int]:
    """Resolve + cache artwork for every artist and album to local disk.

    Runs in the background after an import so the UI serves covers from disk
    (fast) instead of resolving on first view (Lidarr-style). Embedded covers are
    cheap; provider lookups are the slow part (one network call per uncached
    entity), so this dispatches to a bounded ``ThreadPoolExecutor`` — same
    pattern/config key as ``core.auto_import_worker`` — instead of resolving
    one artist/album at a time. Artists/albums already cached are skipped.
    Returns counts. Never raises.
    """
    counts = {"artists": 0, "albums": 0}
    try:
        conn = database._get_connection()
    except Exception:  # noqa: BLE001
        return counts
    try:
        artist_ids = [r[0] for r in conn.execute("SELECT id FROM lib2_artists")]
        # ldp-07: a pure discography row (provider metadata for a release
        # nobody owns or monitors) is served straight from the provider CDN
        # and deliberately never cached locally — see the user decision in
        # issues §28.6 question 2. Caching them here anyway would put the
        # cost right back, just on a background thread: browsing one prolific
        # artist would otherwise pull hundreds of covers onto disk forever.
        album_ids = [r[0] for r in conn.execute(
            "SELECT id FROM lib2_albums "
            "WHERE COALESCE(origin, 'library') <> 'discography' OR monitored = 1")]
    except Exception as e:  # noqa: BLE001
        logger.debug("artwork precache error: %s", e)
        return counts
    finally:
        conn.close()

    total = len(artist_ids) + len(album_ids)
    # rev25-14: one bulk directory listing instead of a per-entity exists()
    # check — a real library's artist+album count can run into the tens of
    # thousands, and this is the one place that's actually cheaper than the
    # per-entity path every other caller uses (see artwork_version).
    cached_names = _cached_artwork_filenames(artwork_dir(database))
    pending = [
        (kind, eid)
        for kind, ids in (("album", album_ids), ("artist", artist_ids))
        for eid in ids
        if f"{kind}_{int(eid)}.jpg" not in cached_names
    ]
    progress_lock = threading.Lock()
    done = [total - len(pending)]
    if progress:
        progress("artwork", done[0], total)

    def _build_one(kind: str, eid: int) -> bool:
        try:
            thread_conn = database._get_connection()
        except Exception:  # noqa: BLE001
            return False
        try:
            return bool(build_artwork(database, thread_conn, config_manager, kind, eid))
        except Exception as e:  # noqa: BLE001
            logger.debug("artwork precache build failed (%s %s): %s", kind, eid, e)
            return False
        finally:
            thread_conn.close()

    try:
        if pending:
            max_workers = min(len(pending), _precache_max_workers(config_manager))
            with ThreadPoolExecutor(
                max_workers=max_workers, thread_name_prefix="Lib2Artwork"
            ) as executor:
                build = field_history.carry(_build_one)
                futures = {
                    executor.submit(build, kind, eid): kind for kind, eid in pending
                }
                for future in as_completed(futures):
                    if future.result():
                        counts[futures[future] + "s"] += 1
                    with progress_lock:
                        done[0] += 1
                        if progress and (done[0] % 25 == 0 or done[0] == total):
                            progress("artwork", done[0], total)
    except Exception as e:  # noqa: BLE001
        logger.debug("artwork precache error: %s", e)
    if progress:
        progress("artwork", total, total)
    logger.info("Library artwork precache: %s", counts)
    return counts


def apply_manual_artwork(
    database, conn, kind: str, entity_id: int, url: str, *, profile_id: int = 1,
) -> bool:
    """Apply a user-picked cover (docs §49 art picker).

    Downloads + validates ``url`` FIRST, then pins it as the entity's
    ``image_url`` metadata override (so a later "Refresh & Scan"/precache
    pass — which calls :func:`build_artwork` again — sees it via
    :func:`_manual_art_override_url` and won't clobber the pick with the
    auto-resolved embedded/provider image), then writes it straight into the
    managed artwork cache file so it's visible immediately, without waiting
    for a background rebuild.

    Returns False (no override set, no write) when the URL doesn't resolve
    to a valid image — the caller surfaces that as a user-facing error.
    Raises :class:`~core.library2.metadata_overrides.MetadataOverrideError`
    when the entity itself doesn't exist (propagated from ``set_field_override``).
    """
    entity_type = _OVERRIDE_ENTITY_TYPE.get(kind)
    if entity_type is None:
        return False

    data = _download_remote_artwork(url)
    if not data:
        return False
    variants = _normalize_jpeg_variants(data)
    if not variants:
        _note_fetch_failure(url, "That file is not an image SoulSync can read.")
        return False
    data, thumbnail = variants

    from core.library2.metadata_overrides import set_field_override

    # dd28-04: take the per-entity build lock BEFORE opening the write
    # transaction, not after.  ``set_field_override`` starts SQLite's write
    # transaction, which the caller only commits once this returns — acquiring
    # the lock afterwards meant the entire application's DB write lock could
    # sit behind a concurrent ``build_artwork``'s provider walk and download.
    # Opening the artist detail page starts exactly such a build for a cold
    # artist, and the picker is opened from that same page, so the collision
    # was the normal case.  Waiting here costs nothing but this request.
    with _build_lock(database, kind, entity_id):
        set_field_override(
            conn, entity_type=entity_type, entity_id=entity_id,
            field_name="image_url", value=url, profile_id=profile_id,
            reason="manual cover pick",
        )
        table = {"artist": "lib2_artists", "album": "lib2_albums"}[kind]
        conn.execute(
            f"UPDATE {table} SET image_url=?, art_locked=1, "
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (url, int(entity_id)),
        )
        out = artwork_file(database, kind, entity_id)
        try:
            tmp = _unique_tmp_path(out, ".writing")
            try:
                tmp.write_bytes(data)
                os.replace(tmp, out)
            finally:
                _discard_tmp_path(tmp)
            _write_thumbnail_bytes(thumb_file(database, kind, entity_id), thumbnail)
        except OSError as e:
            logger.debug("manual artwork write failed (%s %s): %s", kind, entity_id, e)
            return False
    forget_artwork_versions(database, kind, entity_id)
    return True


__all__ = [
    "build_artwork",
    "apply_manual_artwork",
    "artwork_file",
    "artwork_build_states",
    "artwork_version",
    "forget_artwork_versions",
    "thumb_file",
    "artwork_dir",
    "invalidate_artwork",
    "is_cached_jpeg",
    "precache_all_artwork",
    "schedule_artwork_build",
    "schedule_missing_artwork",
    "shutdown_background_executor",
]

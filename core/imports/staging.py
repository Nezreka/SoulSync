"""Shared staging folder and import suggestion helpers."""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.imports.paths import docker_resolve_path
from core.imports.filename import (
    extract_explicit_track_number,
    extract_track_number_from_filename,
)
from utils.logging_config import get_logger

logger = get_logger("imports.staging")

AUDIO_EXTENSIONS = {".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac", ".wav", ".wma", ".aiff", ".aif", ".ape"}

_import_suggestions_cache_lock = threading.Lock()
_import_suggestions_cache: Dict[str, Any] = {
    "suggestions": [],
    "building": False,
    "built": False,
}


def _get_config_manager():
    try:
        from core.settings import config_manager

        return config_manager
    except Exception:
        class _FallbackConfig:
            @staticmethod
            def get(key, default=None):
                return default

        return _FallbackConfig()


def get_staging_path() -> str:
    """Resolve the configured import/staging folder to one canonical absolute
    path, so the value stored, compared and walked is always the same string."""
    from core.imports.paths import config_root_path

    return config_root_path(
        _get_config_manager().get("import.staging_path", "./Staging"), "./Staging")


def get_import_suggestions_cache() -> Dict[str, Any]:
    """Expose the shared import suggestions cache."""
    return _import_suggestions_cache


def get_primary_source() -> str:
    from core.metadata_service import get_primary_source as _get_primary_source

    return _get_primary_source()


def get_primary_source_label() -> str:
    from core.metadata_service import get_primary_source_label as _get_primary_source_label

    return _get_primary_source_label()


def get_source_priority(preferred_source: str):
    from core.metadata_service import get_source_priority as _get_source_priority

    return _get_source_priority(preferred_source)


def get_client_for_source(source: str):
    from core.metadata_service import get_client_for_source as _get_client_for_source

    return _get_client_for_source(source)


def available_import_sources() -> List[Dict[str, Any]]:
    """Source picker options for Import Search — every metadata source with a
    live client, the user's primary source flagged 'active' so the UI selects
    it by default.

    Needed because search_import_albums()'s default (no source_override) walk
    of the priority chain stops at the first source that returns ANY non-empty
    result — a noisy, broad-catalog source ahead of a niche one in the chain
    (e.g. Discogs ahead of Bandcamp) can permanently shadow it for ordinary
    queries. Explicitly picking a source here bypasses that entirely."""
    from core.metadata.registry import METADATA_SOURCE_PRIORITY

    try:
        primary = get_primary_source()
    except Exception:
        primary = None

    out: List[Dict[str, Any]] = []
    seen = set()
    for src in METADATA_SOURCE_PRIORITY:
        if src in seen:
            continue
        seen.add(src)
        try:
            client = get_client_for_source(src)
        except Exception:
            client = None
        if client is None or not hasattr(client, "search_albums"):
            continue
        out.append({
            "source": src,
            "label": src.replace("_", " ").title(),
            "active": src == primary,
        })
    return out


def read_staging_file_metadata(file_path: str, filename: Optional[str] = None, *, filename_fallback: bool = True) -> Dict[str, Any]:
    """Read common audio tag metadata from a staging file.

    Disable filename_fallback when the caller must distinguish embedded values
    from guesses before merging them with request/filename metadata.
    """
    try:
        # AIFF/WAV carry raw ID3 the easy view can't map (#1919)
        from core.metadata.easy_tags import open_easy

        tags = open_easy(file_path)
    except Exception:
        tags = None

    filename = filename or os.path.basename(file_path)
    stem = os.path.splitext(os.path.basename(filename))[0]

    def _first_tag(*keys: str) -> str:
        if not tags:
            return ""
        for key in keys:
            try:
                value = tags.get(key)  # type: ignore[attr-defined]
            except Exception:
                value = None
            if value:
                if isinstance(value, (list, tuple)):
                    value = value[0] if value else ""
                text = str(value).strip()
                if text:
                    return text
        return ""

    title = _first_tag("title")
    artist = _first_tag("artist")
    albumartist = _first_tag("albumartist")
    album = _first_tag("album")

    if not title and filename_fallback:
        title = stem
    from core.text.release_folder import names_a_release
    if not albumartist or names_a_release(albumartist):
        albumartist = artist  # none, or an album folder's name in its place (#2930)

    # Use the strict extractor here: when the filename has no visible
    # track-number prefix, return 0 instead of pretending it's track 1.
    # Downstream consumers (staging match in core/downloads/staging.py)
    # will then fall through to authoritative metadata (track_info from
    # the original Spotify / API source) rather than locking the import
    # to track_number=1 for every file in the bundle.
    track_number = extract_explicit_track_number(filename or file_path) if filename_fallback else 0
    try:
        tag_track_number = _first_tag("tracknumber", "track_number")
        if tag_track_number:
            parsed_tag = int(str(tag_track_number).split("/")[0].strip())
            if parsed_tag > 0:
                track_number = parsed_tag
    except (TypeError, ValueError):
        pass

    disc_number = 1 if filename_fallback else 0
    try:
        tag_disc_number = _first_tag("discnumber", "disc_number")
        if tag_disc_number:
            disc_number = int(str(tag_disc_number).split("/")[0].strip() or 1)
    except (TypeError, ValueError):
        pass

    # off audio.info, not the tags. the file is already open, and the inbox
    # shows duration / bitrate / size per file so a 30s clip or a 96k mp3 is
    # visible before it is imported, not after.
    info = getattr(tags, "info", None)
    try:
        duration_ms = int(round(float(getattr(info, "length", 0) or 0) * 1000))
    except (TypeError, ValueError):
        duration_ms = 0
    try:
        bitrate = int(getattr(info, "bitrate", 0) or 0)
    except (TypeError, ValueError):
        bitrate = 0
    try:
        size = os.path.getsize(file_path)
    except OSError:
        size = 0

    return {
        "title": title,
        "artist": artist,
        "albumartist": albumartist,
        "album": album,
        "track_number": track_number,
        "disc_number": disc_number,
        "duration_ms": duration_ms,
        "bitrate": bitrate,
        "size": size,
    }


def _search_albums_for_source(source: str, client: Any, query: str, limit: int = 5):
    from core.metadata_service import _search_albums_for_source as _metadata_search_albums_for_source

    return _metadata_search_albums_for_source(source, client, query, limit=limit)


def _search_tracks_for_source(source: str, client: Any, query: str, limit: int = 5):
    from core.imports.resolution import search_tracks_for_source

    return search_tracks_for_source(source, client, query, limit=limit)


def _extract_value(value: Any, *names: str, default: Any = None) -> Any:
    if value is None:
        return default

    if isinstance(value, (str, bytes)):
        return default

    for name in names:
        if isinstance(value, dict):
            if name in value and value[name] is not None:
                return value[name]
        else:
            candidate = getattr(value, name, None)
            if candidate is not None:
                return candidate

    return default


def _extract_artist_names(artists: Any) -> List[str]:
    if not artists:
        return []

    if isinstance(artists, (str, bytes)):
        artist = str(artists).strip()
        return [artist] if artist else []

    try:
        items = list(artists)
    except TypeError:
        items = [artists]

    names: List[str] = []
    for artist in items:
        if isinstance(artist, dict):
            name = str(_extract_value(artist, "name", "artist_name", "title", default="") or "").strip()
        else:
            candidate = getattr(artist, "name", None)
            if candidate is None:
                candidate = artist
            name = str(candidate or "").strip()
        if name:
            names.append(name)

    return names


def _normalize_album_result(album: Any, source: str) -> Dict[str, Any]:
    album_id = str(_extract_value(album, "id", "album_id", "release_id", default="") or "").strip()
    album_name = str(_extract_value(album, "name", "title", default="") or "").strip()
    artists = _extract_artist_names(_extract_value(album, "artists", default=[]))
    artist_name = ", ".join(artists) if artists else str(
        _extract_value(album, "artist_name", "artist", default="Unknown Artist") or "Unknown Artist"
    ).strip()
    release_date = str(_extract_value(album, "release_date", "releaseDate", default="") or "").strip()
    album_type = str(_extract_value(album, "album_type", "type", default="album") or "album").strip() or "album"
    release_format = str(_extract_value(album, "format", "release_format", default="") or "").strip()
    country = str(_extract_value(album, "country", default="") or "").strip()
    status = str(_extract_value(album, "status", default="") or "").strip()
    label = str(_extract_value(album, "label", default="") or "").strip()
    disambiguation = str(_extract_value(album, "disambiguation", default="") or "").strip()
    release_group_id = str(_extract_value(album, "release_group_id", "releaseGroupId", default="") or "").strip()

    total_tracks = _extract_value(album, "total_tracks", "track_count", default=0)
    if isinstance(total_tracks, (list, tuple, set)):
        total_tracks = len(total_tracks)
    try:
        total_tracks = int(total_tracks or 0)
    except (TypeError, ValueError):
        total_tracks = 0

    image_url = _extract_value(album, "image_url", "thumb_url", "cover_image", "cover_url", default="")
    if not image_url:
        images = _extract_value(album, "images", default=[]) or []
        if isinstance(images, dict):
            images = [images]
        elif isinstance(images, (str, bytes)):
            images = [images]
        try:
            images = list(images)
        except TypeError:
            images = [images]
        if images:
            first_image = images[0]
            if isinstance(first_image, (str, bytes)):
                image_url = str(first_image).strip()
            else:
                image_url = _extract_value(first_image, "url", "image_url", "src", default="")

    suggestion = {
        "id": album_id or album_name or "unknown-album",
        "name": album_name or album_id or "Unknown Album",
        "artist": artist_name or "Unknown Artist",
        "release_date": release_date,
        "total_tracks": total_tracks,
        "image_url": str(image_url or ""),
        "album_type": album_type,
        "source": source,
    }
    if release_format:
        suggestion["format"] = release_format
    if country:
        suggestion["country"] = country
    if status:
        suggestion["status"] = status
    if label:
        suggestion["label"] = label
    if disambiguation:
        suggestion["disambiguation"] = disambiguation
    if release_group_id:
        suggestion["release_group_id"] = release_group_id
    release_id = _extract_value(album, "musicbrainz_release_id", default="")
    if release_id:
        suggestion["musicbrainz_release_id"] = release_id
    return suggestion


def _album_fingerprint(album: Dict[str, Any]) -> Tuple[str, ...]:
    if album.get("source") == "musicbrainz" and album.get("id"):
        return ("musicbrainz", str(album.get("id", "") or "").strip().casefold())
    return (
        str(album.get("name", "") or "").strip().casefold(),
        str(album.get("artist", "") or "").strip().casefold(),
        str(album.get("release_date", "") or "").strip()[:10].casefold(),
        str(album.get("album_type", "") or "").strip().casefold(),
        str(album.get("total_tracks", "") or "").strip(),
    )


def _normalize_track_result(track: Any, source: str) -> Dict[str, Any]:
    track_id = str(_extract_value(track, "id", "track_id", "trackId", default="") or "").strip()
    track_name = str(_extract_value(track, "name", "title", "track_name", default="") or "").strip()
    artists = _extract_artist_names(_extract_value(track, "artists", default=[]))
    artist_name = ", ".join(artists) if artists else str(
        _extract_value(track, "artist", "artist_name", default="Unknown Artist") or "Unknown Artist"
    ).strip()

    album_value = _extract_value(track, "album", default=None)
    album_name = ""
    album_id = str(_extract_value(track, "album_id", "collectionId", "albumId", default="") or "").strip()
    if isinstance(album_value, dict):
        album_name = str(_extract_value(album_value, "name", "title", default="") or "").strip()
        album_id = album_id or str(_extract_value(album_value, "id", "album_id", "collectionId", default="") or "").strip()
        if not album_name:
            album_name = album_id
    elif isinstance(album_value, (str, bytes)):
        album_name = str(album_value).strip()
    elif album_value is not None:
        album_name = str(_extract_value(album_value, "name", "title", default=album_value) or "").strip()
        if not album_id:
            album_id = str(_extract_value(album_value, "id", "album_id", "collectionId", default="") or "").strip()

    image_url = _extract_value(track, "image_url", "thumb_url", "cover_image", default="")
    if not image_url:
        images = _extract_value(track, "images", default=[]) or []
        if isinstance(images, dict):
            images = [images]
        elif isinstance(images, (str, bytes)):
            images = [images]
        try:
            images = list(images)
        except TypeError:
            images = [images]
        if images:
            first_image = images[0]
            if isinstance(first_image, (str, bytes)):
                image_url = str(first_image).strip()
            else:
                image_url = _extract_value(first_image, "url", "image_url", "src", default="")
    if not image_url and album_value is not None:
        album_images = _extract_value(album_value, "images", default=[]) or []
        if isinstance(album_images, dict):
            album_images = [album_images]
        elif isinstance(album_images, (str, bytes)):
            album_images = [album_images]
        try:
            album_images = list(album_images)
        except TypeError:
            album_images = [album_images]
        if album_images:
            first_album_image = album_images[0]
            if isinstance(first_album_image, (str, bytes)):
                image_url = str(first_album_image).strip()
            else:
                image_url = _extract_value(first_album_image, "url", "image_url", "src", default="")

    duration_ms = _extract_value(track, "duration_ms", "duration", "trackTimeMillis", default=0)
    try:
        duration_ms = int(duration_ms or 0)
    except (TypeError, ValueError):
        duration_ms = 0

    track_number = _extract_value(track, "track_number", "trackNumber", default=1)
    try:
        track_number = int(track_number or 1)
    except (TypeError, ValueError):
        track_number = 1

    return {
        "id": track_id or track_name or "unknown-track",
        "name": track_name or track_id or "Unknown Track",
        "artist": artist_name or "Unknown Artist",
        "album": album_name or "",
        "album_id": album_id or "",
        "duration_ms": duration_ms,
        "image_url": str(image_url or ""),
        "track_number": track_number,
        "source": source,
        # #1536: recording disambiguation from MusicBrainz ("acoustic",
        # "live"). _extract_value reads dataclass attrs as well as dict
        # keys, so the Track.disambiguation field survives normalization.
        "disambiguation": str(_extract_value(track, "disambiguation", default="") or "").strip(),
    }


def _read_staging_audio_tags(file_path: str) -> Tuple[Optional[str], Optional[str]]:
    try:
        from core.metadata.easy_tags import open_easy

        tags = open_easy(file_path)
        if not tags:
            return None, None

        album = (tags.get("album") or [None])[0]
        artist = (tags.get("artist") or (tags.get("albumartist") or [None]))[0]
        album_text = str(album).strip() if album else ""
        artist_text = str(artist).strip() if artist else ""
        return (album_text or None, artist_text or None)
    except Exception:
        return None, None


def _collect_import_suggestion_queries(staging_path: str) -> List[str]:
    tag_albums: Dict[Tuple[str, str], int] = {}
    folder_hints: Dict[str, int] = {}

    for root, _dirs, filenames in os.walk(staging_path):
        audio_files = [f for f in filenames if os.path.splitext(f)[1].lower() in AUDIO_EXTENSIONS]
        if not audio_files:
            continue

        rel_dir = os.path.relpath(root, staging_path)
        if rel_dir != ".":
            top_folder = rel_dir.split(os.sep)[0]
            folder_hints[top_folder] = folder_hints.get(top_folder, 0) + len(audio_files)

        for fname in audio_files:
            full_path = os.path.join(root, fname)
            album, artist = _read_staging_audio_tags(full_path)
            if album:
                key = (album.strip(), (artist or "").strip())
                tag_albums[key] = tag_albums.get(key, 0) + 1

    queries: List[str] = []
    seen_lower = set()

    for (album, artist), _count in sorted(tag_albums.items(), key=lambda item: -item[1]):
        q = f"{album} {artist}".strip() if artist else album
        if q and q.lower() not in seen_lower:
            seen_lower.add(q.lower())
            queries.append(q)

    for folder, _count in sorted(folder_hints.items(), key=lambda item: -item[1]):
        q = folder.replace("_", " ")
        if q and q.lower() not in seen_lower:
            seen_lower.add(q.lower())
            queries.append(q)

    return queries[:5]


def search_import_albums(query: str, limit: int = 12, source_override: Optional[str] = None) -> List[Dict[str, Any]]:
    """Search albums using the configured metadata provider first.

    ``source_override`` searches exactly that one source instead — the
    default priority-chain walk below stops at the first source that
    returns ANY non-empty result, so a source late in the chain (Bandcamp,
    JioSaavn) is effectively unreachable via the default path whenever an
    earlier, broader-catalog source (Discogs) returns something for the
    query, however irrelevant. Explicit selection bypasses that entirely."""
    query = (query or "").strip()
    if not query:
        return []

    results: List[Dict[str, Any]] = []
    seen = set()
    source_chain = [source_override] if source_override else get_source_priority(get_primary_source())

    for source in source_chain:
        client = get_client_for_source(source)
        if not client:
            continue

        source_results = _search_albums_for_source(source, client, query, limit=limit)
        if not source_results:
            continue

        added_for_source = False
        for album in source_results:
            suggestion = _normalize_album_result(album, source)
            fingerprint = _album_fingerprint(suggestion)
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            results.append(suggestion)
            added_for_source = True
            if len(results) >= limit:
                return results[:limit]

        if added_for_source:
            break

    return results[:limit]


def lookup_import_album_link(query: str) -> Optional[Dict[str, Any]]:
    """A pasted release link or MBID, looked up by id (#2203).

    None for ordinary text. Else ``{"source", "albums", "message"}`` with the
    albums in the search's own shape, so the matcher shows the release as a
    candidate like any other."""
    from core.imports.album_link import lookup_album_link

    found = lookup_album_link(query, client_for=get_client_for_source)
    if found is None:
        return None
    source = found["source"]
    found["albums"] = [_normalize_album_result(album, source) for album in found["albums"]]
    return found


def search_import_tracks(query: str, limit: int = 30) -> List[Dict[str, Any]]:
    """Search tracks using the configured metadata provider priority order."""
    query = (query or "").strip()
    if not query:
        return []

    results: List[Dict[str, Any]] = []
    source_chain = get_source_priority(get_primary_source())

    for source in source_chain:
        client = get_client_for_source(source)
        if not client:
            continue

        source_results = _search_tracks_for_source(source, client, query, limit=limit)
        if not source_results:
            continue

        for track in source_results:
            results.append(_normalize_track_result(track, source))
            if len(results) >= limit:
                return results[:limit]
        break

    return results[:limit]


def _build_import_suggestions_background():
    cache = _import_suggestions_cache

    with _import_suggestions_cache_lock:
        if cache["building"]:
            return
        cache["building"] = True

    try:
        staging_path = get_staging_path()
        if not os.path.isdir(staging_path):
            with _import_suggestions_cache_lock:
                cache["suggestions"] = []
                cache["built"] = True
            return

        queries = _collect_import_suggestion_queries(staging_path)
        if not queries:
            with _import_suggestions_cache_lock:
                cache["suggestions"] = []
                cache["built"] = True
            return

        suggestions: List[Dict[str, Any]] = []
        seen = set()
        for query in queries:
            try:
                albums = search_import_albums(query, limit=2)
                for album in albums:
                    fingerprint = _album_fingerprint(album)
                    if fingerprint in seen:
                        continue
                    seen.add(fingerprint)
                    suggestions.append(album)
            except Exception as exc:
                logger.warning("Import suggestion search failed for %r: %s", query, exc)

        with _import_suggestions_cache_lock:
            cache["suggestions"] = suggestions[:8]
            cache["built"] = True

        logger.info(
            "Import suggestions cache built: %s suggestions from %s hints",
            len(cache["suggestions"]),
            len(queries),
        )
    except Exception as exc:
        logger.error("Error building import suggestions cache: %s", exc)
        with _import_suggestions_cache_lock:
            cache["suggestions"] = []
            cache["built"] = True
    finally:
        with _import_suggestions_cache_lock:
            cache["building"] = False


def start_import_suggestions_cache():
    """Start building the import suggestions cache in a background thread."""
    threading.Thread(
        target=_build_import_suggestions_background,
        daemon=True,
        name="import-suggestions-cache",
    ).start()


def refresh_import_suggestions_cache():
    """Invalidate and rebuild the suggestions cache."""
    with _import_suggestions_cache_lock:
        _import_suggestions_cache["built"] = False
    start_import_suggestions_cache()


def collect_staging_files(file_paths: Optional[Iterable[str]] = None,
                          root: Optional[str] = None) -> List[Dict[str, Any]]:
    """Collect audio files from the staging area with normalized metadata.

    ``root`` walks another folder instead. A clients-tab match imports its copy
    from a private folder the auto-import worker never scans, so the two can't
    both import the same files.
    """
    staging_path = root or get_staging_path()
    file_filter: Optional[set[str]] = set(file_paths) if file_paths else None
    staging_files: List[Dict[str, Any]] = []

    if not os.path.isdir(staging_path):
        return staging_files

    for root, _dirs, filenames in os.walk(staging_path):
        for filename in filenames:
            ext = os.path.splitext(filename)[1].lower()
            if ext not in AUDIO_EXTENSIONS:
                continue

            full_path = os.path.join(root, filename)
            if file_filter is not None and full_path not in file_filter:
                continue

            meta = read_staging_file_metadata(full_path, filename)
            staging_files.append(
                {
                    "filename": filename,
                    "full_path": full_path,
                    "title": meta.get("title", ""),
                    "artist": meta.get("albumartist") or meta.get("artist") or "",
                    "album": meta.get("album", ""),
                    "albumartist": meta.get("albumartist") or meta.get("artist") or "",
                    "track_number": meta.get("track_number", 1),
                    "disc_number": meta.get("disc_number", 1),
                    # the matcher shows these beside the release track so a
                    # length mismatch is visible before the import, not after
                    "duration_ms": meta.get("duration_ms", 0),
                    "bitrate": meta.get("bitrate", 0),
                    "size": meta.get("size", 0),
                }
            )

    return staging_files

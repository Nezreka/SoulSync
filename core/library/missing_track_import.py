"""Import an existing library file into a missing album slot.

This module keeps the "I Have This" behavior out of the Flask route layer:
copy the selected source file, post-process it with target album metadata,
inherit album identity tags from target siblings, and write the real DB row.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import os
import re
import shutil
import uuid
from typing import Any, Callable, Dict, Optional

from core.library_reorganize import _build_post_process_context


logger = logging.getLogger("soulsync.library.missing_track_import")


class MissingTrackImportError(Exception):
    """Expected import failure that should be surfaced to the API caller."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class MissingTrackImportDeps:
    database: Any
    config_manager: Any
    post_process_fn: Callable[[str, dict, str], Any]
    resolve_library_file_path_fn: Callable[[Optional[str]], Optional[str]]
    docker_resolve_path_fn: Callable[[str], str]
    sync_tracks_to_server_fn: Optional[Callable[[list, str], Any]] = None
    service_id_columns: Optional[Dict[str, Dict[str, str]]] = None


_ALBUM_IDENTITY_TAGS = {
    "album",
    "albumartist",
    "album_artist",
    "date",
    "year",
    "tracktotal",
    "totaltracks",
    "totaldiscs",
    "musicbrainz_albumid",
    "musicbrainz_albumartistid",
    "musicbrainz_releasegroupid",
    "barcode",
    "catalognumber",
    "originaldate",
    "releasecountry",
    "releasestatus",
    "releasetype",
    "media",
    "script",
    "copyright",
    "spotify_album_id",
    "deezer_album_id",
    "tidal_album_id",
    "qobuz_album_id",
    "itunes_album_id",
    "audiodb_album_id",
}

_ID3_STANDARD_TAGS = {
    "album": "TALB",
    "albumartist": "TPE2",
    "album_artist": "TPE2",
    "date": "TDRC",
    "year": "TDRC",
}

_ID3_TXXX_DESCS = {
    "musicbrainz_albumid": "MusicBrainz Album Id",
    "musicbrainz_albumartistid": "MusicBrainz Album Artist Id",
    "musicbrainz_releasegroupid": "MusicBrainz Release Group Id",
    "barcode": "BARCODE",
    "catalognumber": "CATALOGNUMBER",
    "originaldate": "ORIGINALDATE",
    "releasecountry": "RELEASECOUNTRY",
    "releasestatus": "RELEASESTATUS",
    "releasetype": "RELEASETYPE",
    "media": "MEDIA",
    "script": "SCRIPT",
    "totaldiscs": "TOTALDISCS",
    "tracktotal": "TOTALTRACKS",
    "totaltracks": "TOTALTRACKS",
    "spotify_album_id": "Spotify Album Id",
    "deezer_album_id": "Deezer Album Id",
    "tidal_album_id": "Tidal Album Id",
    "qobuz_album_id": "Qobuz Album Id",
    "itunes_album_id": "iTunes Album Id",
    "audiodb_album_id": "AudioDB Album Id",
}

_MP4_STANDARD_TAGS = {
    "album": "\xa9alb",
    "albumartist": "aART",
    "album_artist": "aART",
    "date": "\xa9day",
    "year": "\xa9day",
}


def import_existing_track_for_album_slot(album_id: str, payload: dict, deps: MissingTrackImportDeps) -> dict:
    source_track_id = payload.get("source_track_id") or payload.get("linked_track_id")
    expected = payload.get("expected_track") or {}
    if not source_track_id:
        raise MissingTrackImportError("source_track_id is required", 400)
    if not expected.get("track_number") or not (expected.get("title") or expected.get("name")):
        raise MissingTrackImportError("expected_track with title and track_number is required", 400)

    database = deps.database
    album_data, source_track = _load_album_and_source_track(database, album_id, source_track_id)
    if album_data.get("server_source") and source_track.get("server_source") and album_data["server_source"] != source_track["server_source"]:
        raise MissingTrackImportError("Selected track belongs to a different library source", 400)

    # #917: "I have this" rebuilds the destination path from album metadata. When the album row
    # has no year, the rebuilt path drops the $year and the copied file lands in a NEW, yearless
    # directory instead of the album's existing folder. Recover the year from a sibling track so
    # the import reuses the same directory.
    if not album_data.get("year"):
        recovered_year = _existing_album_year_from_sibling(
            database, album_id, deps.resolve_library_file_path_fn,
            int(expected.get("disc_number") or 1), int(expected.get("track_number") or 1),
        )
        if recovered_year:
            album_data["year"] = recovered_year
            logger.info("[I Have This] recovered album year %s from existing folder for album %s",
                        recovered_year, album_id)

    source_path = deps.resolve_library_file_path_fn(source_track.get("file_path"))
    if not source_path:
        raise MissingTrackImportError(_file_not_found_message(source_track.get("file_path")), 404)

    return import_file_into_album_slot(
        album_id, source_path, expected, deps, album_data=album_data,
        source_track=source_track, payload=payload,
        task_id=f"existing_import_{source_track_id}")


def import_file_into_album_slot(
    album_id,
    source_path: str,
    expected: dict,
    deps: MissingTrackImportDeps,
    *,
    album_data: Optional[dict] = None,
    source_track: Optional[dict] = None,
    payload: Optional[dict] = None,
    target_track_id: Optional[int] = None,
    context_extra: Optional[dict] = None,
    task_id: Optional[str] = None,
) -> dict:
    """Copy ``source_path`` to staging and run the copy through the normal
    post-processing pipeline as the album's slot: tags, the naming template,
    the move into the library, the catalogue row. The file at ``source_path``
    is never touched. "Copy a track here" hands a library track's file;
    "Use a file I have" hands a file from a configured folder and the exact
    catalogue track it fills (``target_track_id``)."""
    database = deps.database
    payload = payload or {}
    source_track = source_track or {}
    if album_data is None:
        album_data = _load_album(database, album_id)

    # #917: "I have this" rebuilds the destination path from album metadata. When the album row
    # has no year, the rebuilt path drops the $year and the copied file lands in a NEW, yearless
    # directory instead of the album's existing folder. Recover the year from a sibling track so
    # the import reuses the same directory.
    if not album_data.get("year"):
        recovered_year = _existing_album_year_from_sibling(
            database, album_id, deps.resolve_library_file_path_fn,
            int(expected.get("disc_number") or 1), int(expected.get("track_number") or 1),
        )
        if recovered_year:
            album_data["year"] = recovered_year
            logger.info("[I Have This] recovered album year %s from existing folder for album %s",
                        recovered_year, album_id)

    if not source_path or not os.path.isfile(source_path):
        raise MissingTrackImportError(_file_not_found_message(source_path), 404)

    staging_path = _copy_source_to_staging(source_path, album_id, expected, deps)
    metadata_source = (expected.get("source") or payload.get("source") or "").strip().lower() or "library"
    expected_title = expected.get("title") or expected.get("name") or "Unknown Track"
    expected_track_id = _expected_track_id(expected)
    album_source_id = _album_source_id(payload, expected, album_data, album_id)

    api_track = _build_api_track(expected, expected_title, expected_track_id, album_source_id, metadata_source, album_data)
    context = _build_context(payload, album_data, source_path,
                             task_id or f"existing_import_{uuid.uuid4().hex[:8]}",
                             api_track, album_source_id, metadata_source)
    if context_extra:
        context.update(context_extra)

    context_key = f"existing_import_{album_id}_{api_track['disc_number']}_{api_track['track_number']}_{uuid.uuid4().hex[:8]}"
    deps.post_process_fn(context_key, context, staging_path)
    final_path = context.get("_final_processed_path")
    if not final_path or not os.path.exists(final_path):
        _discard_staged_copy(staging_path)
        reason = _rejection_reason(context)
        raise MissingTrackImportError(
            f"The import stopped: {reason}" if reason
            else "Post-processing did not produce a final file", 500)

    if target_track_id:
        _register_like_a_download(database, context, target_track_id, final_path)
    ensure_tracks_disc_number_column(database)
    copy_album_identity_from_target_sibling(
        database,
        album_id,
        final_path,
        api_track["disc_number"],
        api_track["track_number"],
        deps.resolve_library_file_path_fn,
    )

    target_track_id = _upsert_target_track(
        database,
        deps,
        album_id,
        album_data,
        source_track,
        final_path,
        expected_title,
        expected_track_id,
        metadata_source,
        api_track,
        target_track_id=target_track_id,
    )
    _sync_imported_track(deps, target_track_id, expected_title, album_data)

    return {
        "track_id": target_track_id,
        "final_path": final_path,
        "artist_id": album_data.get("target_artist_id"),
    }


def _register_like_a_download(database, context: dict, target_track_id: int, final_path: str) -> None:
    """the pipeline leaves the catalogue to us here (it runs like a reorganize),
    so the row gets what a download's row gets: the quality really in the file,
    the lossy copy beside it, and the replaced file's row taken out"""
    try:
        from core.library2.autolink import link_download_into_library_v2
        if link_download_into_library_v2(context, raise_on_error=True):
            return
    except Exception as exc:  # noqa: BLE001 - the plain row below still lists the file
        logger.warning("could not register %s like a download: %s", final_path, exc)
    replaced = context.get("_replaced_file_paths") or []
    if replaced:
        from core.library2.track_files import retire_replaced_files
        with database._get_connection() as conn:
            retire_replaced_files(conn, int(target_track_id), keep_path=final_path,
                                  removed_paths=replaced)
            conn.commit()


def _discard_staged_copy(staging_path: str) -> None:
    """the staged copy of a failed import: the original was never touched"""
    try:
        if staging_path and os.path.isfile(staging_path):
            os.remove(staging_path)
    except OSError as exc:
        logger.debug("could not remove staged copy %s: %s", staging_path, exc)


def _rejection_reason(context: dict) -> str:
    try:
        from core.imports.pipeline import import_rejection_reason
        return str(import_rejection_reason(context) or "")
    except Exception:  # noqa: BLE001 - the generic message stands
        return ""


def _load_album(database, album_id) -> dict:
    with database._get_connection() as conn:
        row = conn.execute(
            """
            SELECT al.*, ar.name AS artist_name, ar.id AS target_artist_id
            FROM lib2_albums al
            JOIN lib2_artists ar ON ar.id = al.primary_artist_id
            WHERE al.id = ?
            """,
            (album_id,),
        ).fetchone()
    if not row:
        raise MissingTrackImportError("Album not found", 404)
    return _album_fields(dict(row))


def _load_album_and_source_track(database, album_id: str, source_track_id: str) -> tuple[dict, dict]:
    with database._get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT al.*, ar.name AS artist_name, ar.id AS target_artist_id
            FROM lib2_albums al
            JOIN lib2_artists ar ON ar.id = al.primary_artist_id
            WHERE al.id = ?
            """,
            (album_id,),
        )
        album_row = cursor.fetchone()
        if not album_row:
            raise MissingTrackImportError("Album not found", 404)

        cursor.execute(
            """
            SELECT t.*, f.path AS file_path, f.bitrate AS bitrate, f.size AS file_size
              FROM lib2_tracks t
              LEFT JOIN lib2_track_files f
                     ON f.track_id = t.id AND f.is_primary = 1
                    AND COALESCE(f.file_state, 'active') <> 'deleted'
             WHERE t.id = ?
            """, (source_track_id,))
        source_row = cursor.fetchone()
        if not source_row:
            raise MissingTrackImportError("Selected library track not found", 404)

    return _album_fields(dict(album_row)), dict(source_row)


def _album_fields(album: dict) -> dict:
    """the lib2 album row under the names this import reads (3.6.1's albums
    table had them as columns): the release's true track total, its cover and
    each provider's album id. without them the file was tagged 11/10, got no
    cover and carried the catalogue's own row id as its album identity."""
    from core.library2.provider_ids import parse_external_ids
    ids = parse_external_ids(album.get("external_ids"))
    album.setdefault("api_track_count", album.get("expected_track_count") or album.get("track_count"))
    if not album.get("thumb_url"):
        from core.metadata.artwork import usable_remote_image_url
        album["thumb_url"] = (usable_remote_image_url(album.get("image_url"))
                              or (f"/api/library/v2/artwork/album/{int(album['id'])}"
                                  if album.get("id") is not None else ""))
    album.setdefault("spotify_album_id", album.get("spotify_id") or ids.get("spotify"))
    album.setdefault("musicbrainz_release_id", album.get("musicbrainz_id") or ids.get("musicbrainz"))
    for key, source in (("deezer_id", "deezer"), ("itunes_album_id", "itunes"),
                        ("discogs_id", "discogs"), ("tidal_id", "tidal"), ("qobuz_id", "qobuz")):
        album.setdefault(key, ids.get(source))
    return album


def _copy_source_to_staging(source_path: str, album_id: str, expected: dict, deps: MissingTrackImportDeps) -> str:
    download_dir = deps.docker_resolve_path_fn(deps.config_manager.get("soulseek.download_path", "./downloads"))
    staging_root = os.path.join(download_dir, "ssync_existing_import")
    os.makedirs(staging_root, exist_ok=True)
    source_ext = os.path.splitext(source_path)[1] or ".audio"
    staging_name = (
        f"existing_{album_id}_{expected.get('disc_number') or 1}_"
        f"{expected.get('track_number')}_{uuid.uuid4().hex[:8]}{source_ext}"
    )
    staging_path = os.path.join(staging_root, staging_name)
    shutil.copy2(source_path, staging_path)
    return staging_path


def _build_api_track(
    expected: dict,
    expected_title: str,
    expected_track_id: str,
    album_source_id: str,
    metadata_source: str,
    album_data: dict,
) -> dict:
    return {
        "id": expected_track_id,
        "track_id": expected_track_id,
        "name": expected_title,
        "title": expected_title,
        "track_number": int(expected.get("track_number") or 1),
        "disc_number": int(expected.get("disc_number") or 1),
        "duration_ms": int(expected.get("duration") or expected.get("duration_ms") or 0),
        "artists": expected.get("artists") or [album_data.get("artist_name") or ""],
        "source": metadata_source,
        "album_id": album_source_id,
        "spotify_track_id": expected.get("spotify_track_id") or "",
        "deezer_id": expected.get("deezer_id") or "",
        "itunes_track_id": expected.get("itunes_track_id") or "",
        "musicbrainz_recording_id": expected.get("musicbrainz_recording_id") or "",
    }


def _build_context(
    payload: dict,
    album_data: dict,
    source_path: str,
    task_id: str,
    api_track: dict,
    album_source_id: str,
    metadata_source: str,
) -> dict:
    from core.library2.release_dates import album_release_date

    api_album = {
        "id": album_source_id,
        "name": album_data.get("title") or "",
        "title": album_data.get("title") or "",
        "release_date": album_release_date(album_data.get("release_date"), album_data.get("year")),
        "total_tracks": album_data.get("api_track_count") or album_data.get("track_count") or 0,
        "image_url": album_data.get("thumb_url") or "",
        "source": metadata_source,
    }
    context = _build_post_process_context(
        api_album,
        api_track,
        album_data.get("artist_name") or "",
        album_data.get("title") or "",
        int(payload.get("total_discs") or payload.get("expected_track", {}).get("total_discs") or 1),
    )
    context["source"] = metadata_source
    context["source_service"] = "existing_library"
    context["source_filename"] = os.path.basename(source_path)
    context["source_size"] = os.path.getsize(source_path) if os.path.exists(source_path) else 0
    context["explicit_album_context"] = True
    context["from_existing_library_track"] = True
    # the album is in the library: the file joins the library folder its
    # album is in (#2332), never another one a rule would pick by name
    if album_data.get("id") not in (None, ""):
        context["_library_album_id"] = album_data.get("id")
    context["batch_id"] = f"existing_import_{album_data.get('id')}_{uuid.uuid4().hex[:8]}"
    context["task_id"] = task_id
    return context


def _upsert_target_track(
    database,
    deps: MissingTrackImportDeps,
    album_id: str,
    album_data: dict,
    source_track: dict,
    final_path: str,
    expected_title: str,
    expected_track_id: str,
    metadata_source: str,
    api_track: dict,
    target_track_id=None,
):
    file_size, bitrate = _read_file_stats(final_path, source_track)
    server_source = album_data.get("server_source") or source_track.get("server_source") or deps.config_manager.get_active_media_server()

    with database._get_connection() as conn:
        cursor = conn.cursor()

        # The catalogue keeps the path on the FILE row (ADR-03), so "do we
        # already know this file" is a question to lib2_track_files, and the
        # track we fill in is either that file's track or the empty slot at
        # this disc/track number.
        cursor.execute(
            "SELECT track_id FROM lib2_track_files WHERE path = ? LIMIT 1",
            (final_path,))
        existing_by_path = cursor.fetchone()
        cursor.execute(
            """
            SELECT id FROM lib2_tracks
            WHERE album_id = ? AND COALESCE(disc_number, 1) = ? AND track_number = ?
            LIMIT 1
            """,
            (album_id, api_track["disc_number"], api_track["track_number"]),
        )
        existing_target = cursor.fetchone()

        if target_track_id:
            # the caller named the catalogue track this file fills. a row the
            # pipeline registered for the same path under another track joins it
            target_track_id = int(target_track_id)
            if existing_by_path and existing_by_path["track_id"] \
                    and int(existing_by_path["track_id"]) != target_track_id:
                cursor.execute(
                    "UPDATE lib2_track_files SET track_id=?, updated_at=CURRENT_TIMESTAMP"
                    " WHERE path=? AND track_id=?",
                    (target_track_id, final_path, existing_by_path["track_id"]))
        elif existing_by_path and existing_by_path["track_id"]:
            target_track_id = existing_by_path["track_id"]
            cursor.execute(
                """
                UPDATE lib2_tracks
                SET album_id = ?, title = ?, track_number = ?, disc_number = ?,
                    duration = ?, server_source = COALESCE(server_source, ?),
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (album_id, expected_title, api_track["track_number"],
                 api_track["disc_number"], api_track["duration_ms"],
                 server_source, target_track_id),
            )
        elif existing_target:
            target_track_id = existing_target["id"]
            cursor.execute(
                """
                UPDATE lib2_tracks
                SET title = ?, duration = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (expected_title, api_track["duration_ms"], target_track_id),
            )
        else:
            target_track_id = cursor.execute(
                """
                INSERT INTO lib2_tracks (
                    album_id, title, track_number, disc_number, duration,
                    server_source
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (album_id, expected_title, api_track["track_number"],
                 api_track["disc_number"], api_track["duration_ms"], server_source),
            ).lastrowid

        artist_id = album_data.get("target_artist_id")
        if artist_id:
            cursor.execute(
                "INSERT OR IGNORE INTO lib2_track_artists(track_id, artist_id, role, position)"
                " VALUES(?,?,'primary',0)", (target_track_id, artist_id))
        from core.library2.media_server_sync import _upsert_file
        _upsert_file(cursor, target_track_id, final_path, file_size, bitrate,
                     source='missing_track_import')

        if expected_track_id and metadata_source:
            # The provider id this track was matched against — a promoted
            # column for Spotify/MusicBrainz, `external_ids` for the rest.
            from core.imports.side_effects import _fill_external_id
            _fill_external_id(cursor, "lib2_tracks", target_track_id,
                              metadata_source, expected_track_id)

        conn.commit()

    return target_track_id


def ensure_tracks_disc_number_column(database) -> None:
    """No-op: the catalogue has a disc number on every track by construction.

    The legacy tracks table gained the column late, so the import had to
    migrate it on the way in (#927). Kept as a named seam because callers
    outside this module still announce the intent.
    """
    return None


def _read_file_stats(final_path: str, source_track: dict) -> tuple[Optional[int], int]:
    file_size = None
    bitrate = source_track.get("bitrate") or 0
    try:
        file_size = os.path.getsize(final_path)
        from mutagen import File as MutagenFile

        audio = MutagenFile(final_path)
        if audio and getattr(audio, "info", None) and getattr(audio.info, "bitrate", None):
            bitrate = int(audio.info.bitrate / 1000)
    except Exception as meta_err:
        logger.debug("Existing-track import metadata read failed: %s", meta_err)
    return file_size, bitrate


def _sync_imported_track(deps: MissingTrackImportDeps, track_id, expected_title: str, album_data: dict) -> None:
    try:
        active_server = deps.config_manager.get_active_media_server()
        if deps.sync_tracks_to_server_fn and active_server in ("jellyfin", "navidrome"):
            deps.sync_tracks_to_server_fn(
                [
                    {
                        "id": track_id,
                        "title": expected_title,
                        "artist_name": album_data.get("artist_name"),
                        "album_title": album_data.get("title"),
                        "year": album_data.get("year"),
                        "server_source": album_data.get("server_source"),
                    }
                ],
                active_server,
            )
    except Exception as sync_err:
        logger.debug("Existing-track import server sync skipped/failed: %s", sync_err)


def _existing_album_year_from_sibling(
    database,
    album_id: str,
    resolve_library_file_path_fn: Callable[[Optional[str]], Optional[str]],
    target_disc: int,
    target_track: int,
) -> Optional[str]:
    """Find the release year already baked into this album's on-disk folder (#917).

    Read from a sibling track — its own ``year`` column first, else a ``(YYYY)`` /
    ``[YYYY]`` in the album folder name — so an "I have this" import reuses the album's
    existing directory instead of rebuilding a yearless one. Returns the 4-digit year
    string, or None when no signal exists.
    """
    try:
        with database._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT f.path AS file_path, al.year AS year
                  FROM lib2_tracks t
                  JOIN lib2_albums al ON al.id = t.album_id
                  JOIN lib2_track_files f ON f.track_id = t.id
                 WHERE t.album_id = ?
                   AND COALESCE(f.file_state, 'active') <> 'deleted'
                   AND f.path IS NOT NULL AND f.path != ''
                   AND NOT (COALESCE(t.disc_number, 1) = ? AND t.track_number = ?)
                 ORDER BY COALESCE(t.disc_number, 1), t.track_number
                 LIMIT 12
                """,
                (album_id, target_disc, target_track),
            )
            rows = cursor.fetchall()
        for row in rows:
            year = row["year"]
            if year is not None and str(year).strip()[:4].isdigit():
                return str(year).strip()[:4]
            resolved = resolve_library_file_path_fn(row["file_path"])
            if resolved:
                folder = os.path.basename(os.path.dirname(resolved))
                match = re.search(r"[(\[](\d{4})[)\]]", folder)   # "Album (2019)" / "Album [2019]"
                if match:
                    return match.group(1)
    except Exception as exc:
        logger.debug("Could not recover album year from sibling for %s: %s", album_id, exc)
    return None


def copy_album_identity_from_target_sibling(
    database,
    album_id: str,
    final_path: str,
    target_disc: int,
    target_track: int,
    resolve_library_file_path_fn: Callable[[Optional[str]], Optional[str]],
) -> bool:
    try:
        with database._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT f.path AS file_path
                  FROM lib2_tracks t
                  JOIN lib2_track_files f ON f.track_id = t.id
                 WHERE t.album_id = ?
                   AND COALESCE(f.file_state, 'active') <> 'deleted'
                   AND f.path IS NOT NULL AND f.path != ''
                   AND NOT (COALESCE(t.disc_number, 1) = ? AND t.track_number = ?)
                 ORDER BY COALESCE(t.disc_number, 1), t.track_number
                 LIMIT 12
                """,
                (album_id, target_disc, target_track),
            )
            sibling_rows = cursor.fetchall()

        for row in sibling_rows:
            sibling_path = resolve_library_file_path_fn(row["file_path"])
            if not sibling_path or not os.path.exists(sibling_path):
                continue
            tags = read_album_identity_tags(sibling_path)
            if not tags:
                continue
            if write_album_identity_tags(final_path, tags):
                logger.info("Imported track inherited album identity tags from sibling: %s", os.path.basename(sibling_path))
                return True
    except Exception as exc:
        logger.warning("Failed to inherit album identity tags for imported track: %s", exc)
    return False


def read_album_identity_tags(file_path: str) -> dict:
    try:
        from mutagen import File as MutagenFile
        from mutagen.id3 import ID3, TXXX
        from mutagen.mp4 import MP4

        audio = MutagenFile(file_path)
        if not audio:
            return {}

        tags = {}
        if isinstance(getattr(audio, "tags", None), ID3):
            for tag_key, frame_id in _ID3_STANDARD_TAGS.items():
                frames = audio.tags.getall(frame_id)
                if frames and getattr(frames[0], "text", None):
                    tags[tag_key] = str(frames[0].text[0]).strip()
            desc_to_key = {desc: key for key, desc in _ID3_TXXX_DESCS.items()}
            for frame in audio.tags.getall("TXXX"):
                if isinstance(frame, TXXX) and frame.desc in desc_to_key and frame.text:
                    tags[desc_to_key[frame.desc]] = str(frame.text[0]).strip()
        elif isinstance(audio, MP4):
            for tag_key, mp4_key in _MP4_STANDARD_TAGS.items():
                value = _first_tag_value(audio, mp4_key)
                if value:
                    tags[tag_key] = value
            for tag_key, desc in _ID3_TXXX_DESCS.items():
                value = _first_tag_value(audio, f"----:com.apple.iTunes:{desc}")
                if value:
                    tags[tag_key] = value
        else:
            for tag_key in _ALBUM_IDENTITY_TAGS:
                value = _first_tag_value(audio, tag_key)
                if value:
                    tags[tag_key] = value
        return {k: v for k, v in tags.items() if v}
    except Exception as exc:
        logger.debug("Failed reading album identity tags from %s: %s", file_path, exc)
        return {}


def write_album_identity_tags(file_path: str, tags: dict) -> bool:
    if not tags:
        return False
    try:
        from mutagen import File as MutagenFile
        from mutagen.id3 import ID3, TALB, TDRC, TPE2, TXXX
        from mutagen.mp4 import MP4, MP4FreeForm

        audio = MutagenFile(file_path)
        if not audio:
            return False

        tags = {k: str(v).strip() for k, v in tags.items() if k in _ALBUM_IDENTITY_TAGS and str(v).strip()}
        if not tags:
            return False

        if isinstance(getattr(audio, "tags", None), ID3):
            standard_frames = {"TALB": TALB, "TPE2": TPE2, "TDRC": TDRC}
            written_standard = set()
            for tag_key, frame_id in _ID3_STANDARD_TAGS.items():
                value = tags.get(tag_key)
                if not value or frame_id in written_standard:
                    continue
                audio.tags.delall(frame_id)
                audio.tags.add(standard_frames[frame_id](encoding=3, text=[value]))
                written_standard.add(frame_id)
            for tag_key, desc in _ID3_TXXX_DESCS.items():
                value = tags.get(tag_key)
                if not value:
                    continue
                for existing in list(audio.tags.getall("TXXX")):
                    if getattr(existing, "desc", None) == desc:
                        audio.tags.remove(existing.HashKey)
                audio.tags.add(TXXX(encoding=3, desc=desc, text=[value]))
        elif isinstance(audio, MP4):
            for tag_key, mp4_key in _MP4_STANDARD_TAGS.items():
                if tags.get(tag_key):
                    audio[mp4_key] = [tags[tag_key]]
            for tag_key, desc in _ID3_TXXX_DESCS.items():
                if tags.get(tag_key):
                    audio[f"----:com.apple.iTunes:{desc}"] = [MP4FreeForm(tags[tag_key].encode("utf-8"))]
        else:
            for tag_key, value in tags.items():
                audio[tag_key] = [value]

        audio.save()
        return True
    except Exception as exc:
        logger.warning("Failed writing album identity tags to %s: %s", file_path, exc)
        return False


def _first_tag_value(audio, key: str) -> Optional[str]:
    try:
        values = audio.get(key)
        if not values:
            return None
        value = values[0] if isinstance(values, (list, tuple)) else values
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="ignore")
        return str(value).strip() or None
    except Exception:
        return None


def _expected_track_id(expected: dict) -> str:
    return (
        expected.get("track_id")
        or expected.get("id")
        or expected.get("source_track_id")
        or expected.get("spotify_track_id")
        or expected.get("deezer_id")
        or expected.get("itunes_track_id")
        or expected.get("musicbrainz_recording_id")
        or ""
    )


def _album_source_id(payload: dict, expected: dict, album_data: dict, album_id: str) -> str:
    return (
        payload.get("album_source_id")
        or expected.get("album_id")
        or album_data.get("spotify_album_id")
        or album_data.get("deezer_id")
        or album_data.get("itunes_album_id")
        or album_data.get("musicbrainz_release_id")
        or album_data.get("discogs_id")
        or album_data.get("tidal_id")
        or album_data.get("qobuz_id")
        or str(album_id)
    )


def _file_not_found_message(file_path: Optional[str]) -> str:
    if file_path:
        return f"File not found: {file_path}"
    return "Selected library track does not have a file path"

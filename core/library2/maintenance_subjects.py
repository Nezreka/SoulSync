"""Native catalogue subjects shared by Library-v2 maintenance tools.

Every registered catalogue-aware repair job reads through this module in the
post-legacy (P3) architecture.  The rows contain stable Library-v2 identities,
physical-file facts and provider-qualified source-id mappings for artist,
release and track.  No legacy table or legacy back-reference participates in
enumeration.
"""

from __future__ import annotations

import json
from contextlib import closing
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from core.library.path_resolver import is_deleted_quarantine_path
from core.library2.provider_ids import source_ids_from_values
from core.library2.metadata_context import (
    album_metadata_context, prefetch_album_rows, track_metadata_contexts, validate_metadata_purpose,
)


def _table_exists(conn: Any, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _compat_provider_fields(subject: Dict[str, Any]) -> None:
    """Expose legacy-shaped read aliases only at the tool adapter boundary.

    The canonical representation remains ``*_source_ids``.  These aliases let
    mature pure repair algorithms keep their field access while ensuring the
    value always came from the correctly named provider namespace.
    """

    track_ids = subject.get("track_source_ids") or {}
    album_ids = subject.get("album_source_ids") or {}
    artist_ids = subject.get("artist_source_ids") or {}
    for provider in (
        "spotify", "musicbrainz", "deezer", "itunes", "jiosaavn",
        "discogs", "audiodb", "lastfm", "genius", "bandcamp", "tidal",
        "qobuz", "amazon",
    ):
        subject[f"{provider}_track_id"] = track_ids.get(provider)
        subject[f"{provider}_album_id"] = album_ids.get(provider)
        subject[f"{provider}_artist_id"] = artist_ids.get(provider)
    subject["musicbrainz_recording_id"] = track_ids.get("musicbrainz")
    subject["musicbrainz_album_id"] = album_ids.get("musicbrainz")
    subject["musicbrainz_artist_id"] = artist_ids.get("musicbrainz")
    subject["deezer_id"] = track_ids.get("deezer")
    subject["album_thumb"] = subject.get("album_image")
    subject["artist_thumb"] = subject.get("artist_image")
    subject["file_path"] = subject.get("path")


def _display_subject_fields(subject: Dict[str, Any], context: Mapping[str, Any], *, album_subject: bool) -> None:
    """Map the shared effective fields onto the maintenance response aliases."""
    album = context if album_subject else context.get("album_metadata") or {}
    artist = context.get("artist_metadata") or {}
    for source, target in {
        "year": "album_year", "genres": "album_genres", "image_url": "album_image",
        "label": "album_label", "style": "album_style", "mood": "album_mood",
        "explicit": "album_explicit", "album_type": "album_type", "release_date": "release_date",
    }.items():
        if source in album:
            subject[target] = album[source]
    for source, target in {
        "sort_name": "artist_sort_name", "image_url": "artist_image", "genres": "artist_genres",
        "summary": "artist_summary", "style": "artist_style", "mood": "artist_mood",
        "label": "artist_label",
    }.items():
        if source in artist:
            subject[target] = artist[source]
    if not album_subject:
        for source, target in {"style": "track_style", "mood": "track_mood"}.items():
            if source in context:
                subject[target] = context[source]


# columns whose text repeats across a library's files: the release's and the
# artist's facts on every one of their tracks, and short status words. on a
# million-file library each row brought its own copy of every one of them
_SHARED_TEXT = frozenset((
    "format", "quality_tier", "source", "import_status", "processing_status",
    "verification_status", "acoustid_status", "file_state", "file_role",
    "acquired_quality_json", "retention_json", "missing_tags_json",
    "metadata_gaps_json", "pipeline_result_json",
    "track_style", "track_mood", "copyright",
    "album_title", "album_type", "release_date", "album_spotify_id",
    "album_musicbrainz_id", "album_external_ids", "album_image", "album_genres",
    "album_label", "album_upc", "album_style", "album_mood", "artist_name",
    "album_artist_name", "artist_sort_name", "artist_spotify_id",
    "artist_musicbrainz_id", "artist_external_ids", "artist_image", "artist_genres",
    "artist_summary", "artist_style", "artist_mood", "artist_label",
    "artist_banner_url",
))


# files one read may hold at once. Every subject with its metadata contexts is
# about 12 KB, so 1.2M files came to 14 GB and the process was killed before
# the job that asked got to its first file
MAX_WHOLE_READ_FILES = 400_000


class LibraryTooLarge(RuntimeError):
    """A read of every file at once that would not fit in memory."""


def _refuse_oversized_read(conn: Any, state_clause: str) -> None:
    limit = MAX_WHOLE_READ_FILES
    # the ids alone first (a small index): most libraries end here
    if conn.execute("SELECT 1 FROM lib2_track_files LIMIT 1 OFFSET ?", (limit,)).fetchone() is None:
        return
    if conn.execute("SELECT 1 FROM lib2_track_files f WHERE f.path IS NOT NULL AND f.path<>'' "
                    f"AND {state_clause} LIMIT 1 OFFSET ?", (limit,)).fetchone() is None:
        return
    raise LibraryTooLarge(
        f"The library has more than {limit:,} files, too many for this job to load at once. "
        "Nothing was checked or changed.")


def refuse_whole_read(database: Any) -> None:
    """raise LibraryTooLarge where ``active_file_subjects`` of the whole
    library (missing files too) would: a job with a lighter way takes it"""
    with closing(database._get_connection()) as conn:
        if _table_exists(conn, "lib2_track_files"):
            _refuse_oversized_read(conn, "COALESCE(f.file_state,'active')<>'deleted'")


def active_file_subjects(
    database: Any,
    config_manager: Any,
    *,
    include_missing: bool = False,
    purpose: str = "provider_lookup",
    file_ids: Optional[Iterable[Any]] = None,
) -> List[Dict[str, Any]]:
    """Native file facts with explicit lookup, display and protected write values.

    Existing detection jobs use provider identity by default. Callers request
    display or Retag write values explicitly; those subjects also retain their
    lookup context. Read-only scans need not build an unused write projection.

    ``file_ids``: only these file rows. Keep Best on one duplicate group read
    every file in the library (twice per click) to keep two or three of them
    (review 5 R5-E-1).
    """

    validate_metadata_purpose(purpose)
    wanted_ids: Optional[List[int]] = None
    if file_ids is not None:
        wanted_ids = sorted({int(value) for value in file_ids})
        if not wanted_ids:
            return []

    with closing(database._get_connection()) as conn:
        if not _table_exists(conn, "lib2_track_files"):
            return []
        state_clause = (
            "COALESCE(f.file_state,'active')<>'deleted'"
            if include_missing
            else "COALESCE(f.file_state,'active')='active'"
        )
        # The library the run is for (#1199, E-14): a job started by hand in
        # one library walks that library's files; a scheduled run sets no
        # scope and walks all of them. Empty when nothing separates libraries.
        from core.library2.sql_util import owner_clause
        state_clause += owner_clause(column="f.owner_profile_id")
        params: List[Any] = []
        if wanted_ids is None:
            _refuse_oversized_read(conn, state_clause)
        if wanted_ids is not None:
            state_clause += " AND f.id IN (SELECT value FROM json_each(?))"
            params.append(json.dumps(wanted_ids))
        rows_cursor = conn.execute(
            f"""SELECT f.id AS file_id, f.track_id, f.path, f.original_path,
                       f.is_primary, f.primary_manual, f.file_role,
                       f.derived_from_file_id, f.acquired_quality_json,
                       f.retention_json, f.format, f.size, f.bitrate,
                       f.sample_rate, f.bit_depth, f.quality_tier, f.source,
                       f.import_status, f.processing_status,
                       f.verification_status, f.acoustid_status,
                       f.tags_json, f.missing_tags_json, f.metadata_gaps_json,
                       f.pipeline_result_json,
                       f.content_hash, f.file_state, f.owner_profile_id,
                       t.album_id, t.title, t.duration, t.track_number,
                       t.disc_number, t.isrc, t.spotify_id AS track_spotify_id,
                       t.musicbrainz_id AS track_musicbrainz_id,
                       t.external_ids AS track_external_ids,
                       t.bpm, t.explicit, t.genius_lyrics, t.copyright,
                       t.style AS track_style, t.mood AS track_mood,
                       t.play_count, t.last_played, t.monitored AS track_monitored,
                       t.canonical_track_id,
                       al.title AS album_title, al.album_type,
                       al.release_date, al.year AS album_year,
                       al.spotify_id AS album_spotify_id,
                       al.musicbrainz_id AS album_musicbrainz_id,
                       al.external_ids AS album_external_ids,
                       al.image_url AS album_image, al.genres AS album_genres,
                       al.explicit AS album_explicit, al.label AS album_label,
                       al.upc AS album_upc, al.style AS album_style,
                       al.mood AS album_mood, al.track_count AS album_track_count,
                       al.expected_track_count, al.origin AS album_origin,
                       al.monitored AS album_monitored,
                       al.primary_artist_id AS artist_id,
                       COALESCE(
                         (SELECT ar2.name
                            FROM lib2_track_artists ta2
                            JOIN lib2_artists ar2 ON ar2.id=ta2.artist_id
                           WHERE ta2.track_id=t.id
                           ORDER BY CASE ta2.role WHEN 'primary' THEN 0 ELSE 1 END,
                                    ta2.position, ar2.id LIMIT 1),
                         ar.name
                       ) AS artist_name,
                       ar.name AS album_artist_name,
                       ar.sort_name AS artist_sort_name,
                       ar.spotify_id AS artist_spotify_id,
                       ar.musicbrainz_id AS artist_musicbrainz_id,
                       ar.external_ids AS artist_external_ids,
                       ar.image_url AS artist_image, ar.genres AS artist_genres,
                       ar.summary AS artist_summary, ar.style AS artist_style,
                       ar.mood AS artist_mood, ar.label AS artist_label,
                       ar.banner_url AS artist_banner_url,
                       ar.monitored AS artist_monitored
                  FROM lib2_track_files f
                  JOIN lib2_tracks t ON t.id=f.track_id
                  JOIN lib2_albums al ON al.id=t.album_id
             LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id
                 WHERE f.path IS NOT NULL AND f.path<>'' AND {state_clause}
              ORDER BY al.id, COALESCE(t.disc_number,1),
                       COALESCE(t.track_number,2147483647), f.id""",
            params,
        )
        # row by row, each straight into its subject: fetchall() held every
        # row of the library next to the subjects built from it. text the
        # rows repeat (see _SHARED_TEXT) is kept once and shared; str is
        # immutable, so every subject still reads the same value
        shared: Dict[str, str] = {}
        rows: List[Dict[str, Any]] = []
        ids = set()
        for raw in rows_cursor:
            if is_deleted_quarantine_path(raw["path"]):
                continue
            row = dict(raw)
            for key in _SHARED_TEXT.intersection(row):
                value = row[key]
                if isinstance(value, str):
                    row[key] = shared.setdefault(value, value)
            rows.append(row)
            ids.add(int(row["track_id"]))
        del shared
        contexts = {key: track_metadata_contexts(conn, ids, purpose=key)
                    for key in dict.fromkeys(("provider_lookup", purpose))}
        subjects: List[Dict[str, Any]] = []
        for subject in rows:
            subject["track_source_ids"] = source_ids_from_values(
                spotify_id=subject.pop("track_spotify_id", None),
                musicbrainz_id=subject.pop("track_musicbrainz_id", None),
                external_ids=subject.pop("track_external_ids", None),
                isrc=subject.get("isrc"),
            )
            subject["album_source_ids"] = source_ids_from_values(
                spotify_id=subject.pop("album_spotify_id", None),
                musicbrainz_id=subject.pop("album_musicbrainz_id", None),
                external_ids=subject.pop("album_external_ids", None),
                upc=subject.get("album_upc"),
            )
            subject["artist_source_ids"] = source_ids_from_values(
                spotify_id=subject.pop("artist_spotify_id", None),
                musicbrainz_id=subject.pop("artist_musicbrainz_id", None),
                external_ids=subject.pop("artist_external_ids", None),
            )
            for key, values in contexts.items():
                subject[f"{key}_metadata"] = values.get(int(subject["track_id"]), {})
            selected = subject[f"{purpose}_metadata"]
            # Keep physical file facts on the subject; metadata contexts carry
            # the selected edition alongside those facts. artist_id and its
            # source ids stay the release's artist every job links and
            # recomputes; the lead credit's are in the selected context.
            for field in ("title", "duration", "track_number", "disc_number", "bpm",
                          "album_title", "artist_name", "album_artist_id",
                          "album_artist_name", "track_source_ids", "album_source_ids",
                          "album_artist_source_ids", "edition_id",
                          "edition_status", "canonical_locked", "_manual_fields"):
                if field in selected:
                    subject[field] = selected[field]
            subject["metadata_purpose"] = purpose
            if purpose != "provider_lookup":
                _display_subject_fields(subject, selected, album_subject=False)
            _compat_provider_fields(subject)
            subjects.append(subject)
        # #2046: a job that changes tags, art, files or the match never sees
        # the files of an album locked against that
        from core.library2.locks import drop_locked_subjects
        return drop_locked_subjects(conn, subjects)


# files per chunk of whole albums (active_file_subject_chunks). a subject with
# its metadata contexts takes about 35 KB: a job's peak was 170 to 280 MB with
# 5000 of them and is 16 to 68 MB with 500, and the run takes just as long
SUBJECT_CHUNK_FILES = 500


def _album_file_chunks(database: Any, *, include_missing: bool, allowed_paths=None,
                       chunk_files: Optional[int] = None,
                       changes=None) -> Optional[List[List[int]]]:
    """The library's file ids in whole albums of about ``chunk_files`` files,
    album order; with ``allowed_paths`` (scope keys) only the albums holding
    a file in it. None when the database can't be asked this way, or holds
    nothing to split."""
    from core.library2.sql_util import owner_clause
    chunk_files = chunk_files or SUBJECT_CHUNK_FILES
    try:
        conn = database._get_connection()
    except Exception:  # noqa: BLE001 - a test double: no plan
        return None
    try:
        state = ("COALESCE(f.file_state,'active')<>'deleted'" if include_missing
                 else "COALESCE(f.file_state,'active')='active'")
        rows = conn.execute(
            "SELECT t.album_id, f.id, " + ("f.path" if allowed_paths else "NULL") + " "
            "FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id "
            "JOIN lib2_albums al ON al.id=t.album_id "
            f"WHERE f.path IS NOT NULL AND f.path<>'' AND {state}"
            + owner_clause(column="f.owner_profile_id") + " ORDER BY al.id, f.id")
        albums: List[list] = []
        last: Any = object()
        if allowed_paths:
            from core.repair_jobs.base import _file_scope_key
        for album_id, file_id, path in rows:
            if album_id != last:
                # ``changes``: only the albums changed since the job's last
                # run (a whole-library run's; a file scope has none)
                albums.append([[], allowed_paths is None
                               and (changes is None or changes.wanted(album_id))])
                last = album_id
            albums[-1][0].append(int(file_id))
            if allowed_paths and not albums[-1][1] and _file_scope_key(path) in allowed_paths:
                albums[-1][1] = True
    except Exception:  # noqa: BLE001 - no plan: the single read
        return None
    finally:
        # a pooled connection goes back to the pool; any other (a caller's
        # own, maybe shared with the read that follows) is left as it was
        from database.connection_pool import PooledConnection
        if isinstance(conn, PooledConnection):
            conn.close()
    chunks: List[List[int]] = []
    current: List[int] = []
    for file_ids, wanted in albums:
        if not wanted:
            continue
        if current and len(current) + len(file_ids) > chunk_files:
            chunks.append(current)
            current = []
        current.extend(file_ids)
    if current:
        chunks.append(current)
    if not chunks and albums and (changes is not None or allowed_paths is not None):
        # nothing changed since the last run, or none of the run's files is
        # in the library any more: nothing to read (None would mean the
        # single read of everything)
        return []
    return chunks or None


def active_file_subject_chunks(
    database: Any,
    config_manager: Any,
    *,
    include_missing: bool = False,
    purpose: str = "provider_lookup",
    allowed_paths=None,
    chunk_files: Optional[int] = None,
    on_plan=None,
    read=None,
    changes=None,
):
    """``active_file_subjects`` a chunk of whole albums at a time.

    The whole-library list holds every file's subject and metadata context at
    once: past 14 GB on a 1.2M-file library, so a job that asked for it was
    killed before it finished, every time. Per-album rules (the locks here,
    a job's hand-tagged albums) see whole albums in every chunk, so each file
    gets the verdict the single read gave it. ``allowed_paths`` (a run's file
    scope keys) skips the albums holding none of its files. With no plan to
    split by (a test double, an empty library) it yields the single read.
    """
    # a stand-in reader (a test's) gets the single read it was written for
    real = read is None or read is active_file_subjects
    # ``changes`` (a whole-library run's AlbumChanges): only the albums that
    # changed since the job last judged them
    if allowed_paths is not None:
        changes = None
    plan = _album_file_chunks(database, include_missing=include_missing,
                              allowed_paths=allowed_paths, chunk_files=chunk_files,
                              changes=changes) if real else None
    # how many files the chunks hold (None for the single read): a progress
    # bar's end
    if on_plan is not None:
        on_plan(sum(len(c) for c in plan) if plan is not None else None)
    # ``read``: the caller's own name for active_file_subjects, so a job's
    # module-level import (and what a test puts there) is the one asked
    read = read or active_file_subjects
    if plan is None:
        # only the arguments the caller set, as the single read was called
        extra = {}
        if include_missing:
            extra["include_missing"] = True
        if purpose != "provider_lookup":
            extra["purpose"] = purpose
        yield read(database, config_manager, **extra)
        return
    for file_ids in plan:
        wanted = set(file_ids)
        yield [s for s in read(database, config_manager,
                               include_missing=include_missing,
                               purpose=purpose, file_ids=file_ids)
               if s.get("file_id") in wanted]


# albums per chunk of active_album_subject_chunks
ALBUM_CHUNK = 2000


def _album_file_predicate(owner: str, require_active_files: bool) -> str:
    return "" if not require_active_files else f"""
                   AND EXISTS (
                       SELECT 1 FROM lib2_tracks tx
                       JOIN lib2_track_files fx ON fx.track_id=tx.id
                      WHERE tx.album_id=al.id
                        AND COALESCE(fx.file_state,'active')='active'{owner})
        """


def active_album_subject_chunks(
    database: Any,
    config_manager: Any,
    *,
    require_active_files: bool = True,
    purpose: str = "provider_lookup",
    chunk_albums: Optional[int] = None,
    on_plan=None,
    changes=None,
    only=None,
):
    """``active_album_subjects`` about ``chunk_albums`` albums at a time, in
    album order. The whole list holds a dict (with two metadata contexts) per
    album: past 6 GB on a 250k-album library, and growing while the run that
    asked was still reading it. One light id query plans the chunks; each is
    read by id range. ``on_plan(count)`` gets the number of albums.
    ``changes`` (a whole-library run's AlbumChanges): only the albums that
    changed since the job last judged them. ``only``: these album ids (a
    scoped run's)."""
    validate_metadata_purpose(purpose)
    chunk_albums = chunk_albums or ALBUM_CHUNK
    with closing(database._get_connection()) as conn:
        if not _table_exists(conn, "lib2_albums"):
            if on_plan is not None:
                on_plan(0)
            return
        from core.library2.sql_util import owner_clause
        owner = owner_clause(column="fx.owner_profile_id")
        ids = [int(r[0]) for r in conn.execute(
            "SELECT al.id FROM lib2_albums al WHERE al.title IS NOT NULL AND al.title<>'' "
            + _album_file_predicate(owner, require_active_files) + " ORDER BY al.id")]
    if changes is not None:
        ids = [album_id for album_id in ids if changes.wanted(album_id)]
    if only is not None:
        ids = [album_id for album_id in ids if album_id in only]
    if on_plan is not None:
        on_plan(len(ids))
    for start in range(0, len(ids), chunk_albums):
        part = ids[start:start + chunk_albums]
        subjects = active_album_subjects(database, config_manager,
                                         require_active_files=require_active_files,
                                         purpose=purpose, id_range=(part[0], part[-1]))
        if changes is not None or only is not None:
            # the range also holds the other albums between wanted ones
            wanted = set(part)
            subjects = [s for s in subjects if s.get("album_id") in wanted]
        yield subjects


def active_album_subjects(
    database: Any,
    config_manager: Any,
    *,
    require_active_files: bool = True,
    purpose: str = "provider_lookup",
    id_range: Optional[Tuple[int, int]] = None,
) -> List[Dict[str, Any]]:
    """Return native releases with provider IDs and an optional file anchor.
    ``id_range`` (first, last album id) reads only those albums
    (active_album_subject_chunks)."""

    validate_metadata_purpose(purpose)

    with closing(database._get_connection()) as conn:
        if not _table_exists(conn, "lib2_albums"):
            return []
        from core.library2.sql_util import owner_clause
        owner = owner_clause(column="fx.owner_profile_id")
        file_predicate = _album_file_predicate(owner, require_active_files)
        if id_range is not None:
            file_predicate += f" AND al.id BETWEEN {int(id_range[0])} AND {int(id_range[1])} "
        rows = conn.execute(
            f"""SELECT al.id AS album_id, al.primary_artist_id AS artist_id,
                       al.title, al.album_type, al.release_date,
                       al.year AS album_year, al.spotify_id AS album_spotify_id,
                       al.musicbrainz_id AS album_musicbrainz_id,
                       al.external_ids AS album_external_ids,
                       al.image_url AS album_image, al.genres AS album_genres,
                       al.explicit AS album_explicit, al.label AS album_label,
                       al.upc AS album_upc, al.style AS album_style,
                       al.mood AS album_mood, al.track_count AS album_track_count,
                       al.expected_track_count, al.tracklist_json,
                       al.tracklist_status, al.origin AS album_origin,
                       al.monitored AS album_monitored,
                       ar.name AS artist_name, ar.sort_name AS artist_sort_name,
                       ar.spotify_id AS artist_spotify_id,
                       ar.musicbrainz_id AS artist_musicbrainz_id,
                       ar.external_ids AS artist_external_ids,
                       ar.image_url AS artist_image, ar.genres AS artist_genres,
                       ar.monitored AS artist_monitored,
                       (SELECT fx.id FROM lib2_tracks tx JOIN lib2_track_files fx ON fx.track_id=tx.id
                        WHERE tx.album_id=al.id AND COALESCE(fx.file_state,'active')='active'{owner}
                        ORDER BY COALESCE(tx.disc_number,1), COALESCE(tx.track_number,2147483647), fx.id
                        LIMIT 1) AS file_id,
                       (SELECT fx.path FROM lib2_tracks tx
                         JOIN lib2_track_files fx ON fx.track_id=tx.id
                        WHERE tx.album_id=al.id
                          AND COALESCE(fx.file_state,'active')='active'{owner}
                        ORDER BY COALESCE(tx.disc_number,1),
                                 COALESCE(tx.track_number,2147483647), fx.id
                        LIMIT 1) AS rep_path,
                       (SELECT fx.owner_profile_id FROM lib2_tracks tx
                         JOIN lib2_track_files fx ON fx.track_id=tx.id
                        WHERE tx.album_id=al.id
                          AND COALESCE(fx.file_state,'active')='active'{owner}
                        ORDER BY COALESCE(tx.disc_number,1),
                                 COALESCE(tx.track_number,2147483647), fx.id
                        LIMIT 1) AS owner_profile_id
                  FROM lib2_albums al
             LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id
                 WHERE al.title IS NOT NULL AND al.title<>'' {file_predicate}
              ORDER BY al.id"""
        ).fetchall()
        subjects: List[Dict[str, Any]] = []
        # the album, artist and edition rows of the whole range in a few
        # queries, not three per album (prefetch_album_rows)
        prefetched = prefetch_album_rows(conn, [row["album_id"] for row in rows])
        for row in rows:
            subject = dict(row)
            subject["album_source_ids"] = source_ids_from_values(
                spotify_id=subject.pop("album_spotify_id", None),
                musicbrainz_id=subject.pop("album_musicbrainz_id", None),
                external_ids=subject.pop("album_external_ids", None),
                upc=subject.get("album_upc"),
            )
            subject["artist_source_ids"] = source_ids_from_values(
                spotify_id=subject.pop("artist_spotify_id", None),
                musicbrainz_id=subject.pop("artist_musicbrainz_id", None),
                external_ids=subject.pop("artist_external_ids", None),
            )
            subject["track_source_ids"] = {}
            for key in dict.fromkeys(("provider_lookup", purpose)):
                subject[f"{key}_metadata"] = album_metadata_context(
                    conn, subject["album_id"], purpose=key,
                    prefetched=prefetched.get(int(subject["album_id"]))) or {}
            selected = subject[f"{purpose}_metadata"]
            for field in ("title", "album_title", "artist_name", "artist_id",
                          "album_source_ids", "artist_source_ids", "edition_id",
                          "canonical_locked", "_manual_fields"):
                if field in selected:
                    subject[field] = selected[field]
            subject["metadata_purpose"] = purpose
            if purpose != "provider_lookup":
                _display_subject_fields(subject, selected, album_subject=True)
            _compat_provider_fields(subject)
            subjects.append(subject)
        from core.library2.locks import drop_locked_subjects
        return drop_locked_subjects(conn, subjects)


def subject_details(subject: Mapping[str, Any]) -> Dict[str, Any]:
    """Return the stable finding payload for one native subject."""

    linked = {
        "artist_id": subject.get("artist_id"),
        "album_id": subject.get("album_id"),
        "track_id": subject.get("track_id"),
        "file_id": subject.get("file_id"),
    }
    for plural, singular in (
        ("artist_ids", "artist_id"), ("album_ids", "album_id"),
        ("track_ids", "track_id"), ("file_ids", "file_id"),
    ):
        value = linked.get(singular)
        linked[plural] = [int(value)] if value not in (None, "") else []
    return {
        "library_v2_native": True,
        "library_owner_id": subject.get('owner_profile_id'),
        "library_v2": linked,
        "dedup_file": {
            "id": subject.get("file_id"),
            "content_hash": subject.get("content_hash"),
            "size": subject.get("size"),
            "format": subject.get("format"),
            "bitrate": subject.get("bitrate"),
            "sample_rate": subject.get("sample_rate"),
            "bit_depth": subject.get("bit_depth"),
        } if subject.get("file_id") is not None else None,
        "provider_ids": {
            "artist": dict(subject.get("artist_source_ids") or {}),
            "album": dict(subject.get("album_source_ids") or {}),
            "track": dict(subject.get("track_source_ids") or {}),
        },
    }


def count_active_files(database: Any, config_manager: Any) -> int:
    """Cheap native scope count used by job progress estimates."""

    with closing(database._get_connection()) as conn:
        if not _table_exists(conn, "lib2_track_files"):
            return 0
        row = conn.execute(
            "SELECT COUNT(*) FROM lib2_track_files WHERE path IS NOT NULL "
            "AND path<>'' AND COALESCE(file_state,'active')='active'"
        ).fetchone()
        return int(row[0]) if row else 0


def indexed_file_paths(database: Any):
    """Every stored path that is not deleted, read row by row: for a caller
    that only asks which files the library knows."""
    from core.library2.sql_util import owner_clause
    with closing(database._get_connection()) as conn:
        if not _table_exists(conn, "lib2_track_files"):
            return
        for row in conn.execute(
                "SELECT f.path FROM lib2_track_files f WHERE f.path IS NOT NULL AND f.path<>'' "
                "AND COALESCE(f.file_state,'active')<>'deleted'"
                + owner_clause(column="f.owner_profile_id")):
            if not is_deleted_quarantine_path(row[0]):
                yield row[0]


def indexed_file_states(database: Any):
    """``(file id, path, state, source)`` of every stored file that is not
    deleted: for a job that only asks whether the files are there."""
    from core.library2.sql_util import owner_clause
    with closing(database._get_connection()) as conn:
        if not _table_exists(conn, "lib2_track_files"):
            return
        for row in conn.execute(
                "SELECT f.id, f.path, COALESCE(f.file_state,'active'), f.source FROM lib2_track_files f "
                "WHERE f.path IS NOT NULL AND f.path<>'' AND COALESCE(f.file_state,'active')<>'deleted'"
                + owner_clause(column="f.owner_profile_id")):
            if not is_deleted_quarantine_path(row[1]):
                yield int(row[0]), row[1], row[2], row[3]


__all__ = [
    "LibraryTooLarge",
    "active_album_subjects",
    "active_file_subjects",
    "count_active_files",
    "indexed_file_paths",
    "indexed_file_states",
    "subject_details",
]

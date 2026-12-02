"""Artist NFO Backfill Job — writes artist.nfo files for existing folders (#1449).

Companion to the automatic import-time ``artist.nfo`` writer
(``core/library/artist_nfo.py``, gated by ``library.write_artist_nfo``).
This job backfills the nfo for every Library-v2 album artist that has a
MusicBrainz artist ID but no ``artist.nfo`` on disk yet — the "repair job
or button to backfill existing folders" from the feature request.

Running the job explicitly is itself the opt-in for the backfill, so it
does not require ``library.write_artist_nfo`` to be on.

An existing ``artist.nfo`` carrying a *different* MBID is never replaced —
the user may have corrected it by hand (same guarantee as the import path).
"""

import os
from contextlib import closing

from core.library.artist_nfo import spotify_photo_url, ensure_artist_nfo_for_track
from core.library.path_resolver import resolve_library_file_path
from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob
from utils.logging_config import get_logger

logger = get_logger("repair_job.artist_nfo_backfill")


def _write_artwork(folder: str, name: str, mbid: str, *, deezer_id: str = "",
                   fallback_photo: str = "") -> None:
    """#2138: poster.jpg / background.jpg beside the nfo, when the folder has none."""
    from core.library.artist_image import write_artist_artwork

    for kind, (ok, detail) in write_artist_artwork(
            folder, name, mbid, deezer_id=deezer_id, fallback_photo=fallback_photo).items():
        if ok:
            logger.info("Artist NFO backfill: wrote %s %s", kind, detail)
        else:
            logger.debug("Artist NFO backfill: %s skipped for %s: %s", kind, folder, detail)


def _deezer_id(external_ids) -> str:
    import json
    try:
        ids = json.loads(external_ids or "{}")
    except (TypeError, ValueError):
        return ""
    value = str((ids if isinstance(ids, dict) else {}).get("deezer") or "").strip()
    return value if value.isdigit() else ""


@register_job
class ArtistNfoBackfillJob(RepairJob):
    job_id = 'artist_nfo_backfill'
    display_name = 'Artist NFO Backfill'
    description = 'Writes artist.nfo files with MusicBrainz artist IDs, plus poster.jpg and background.jpg'
    help_text = (
        'Backfills a Kodi-format artist.nfo into each artist folder of artists that have '
        'a MusicBrainz artist ID in the database but no artist.nfo on disk yet. The nfo '
        'contains the artist name (matching the ALBUMARTIST tag exactly) and the '
        'MusicBrainz artist ID, so Jellyfin/Kodi/Emby identifies the artist correctly '
        'instead of guessing by name. A folder with no artist photo or background also '
        'gets poster.jpg and background.jpg (fanart.tv, TheAudioDB, Deezer), which Plex '
        'reads as local artwork.\n\n'
        'Only artist folders are touched and nothing already there is replaced: '
        'an artist.nfo with a different MBID, or a photo you picked, stays as it '
        'is. Run this once after enabling "Write artist.nfo" in Settings, '
        'or any time you want existing folders to get the file — future imports write '
        'it automatically when the setting is on.'
    )
    icon = 'repair-icon-backfill'
    default_enabled = False
    default_interval_hours = 168
    default_settings = {}
    auto_fix = True
    # Writes NEW sidecar files into library folders (never moves/rewrites
    # media) — still a real library-file write, so flag it.
    writes_library_files = True

    def estimate_scope(self, context: JobContext) -> int:
        rows = self._candidates(context)
        return len(rows)

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()
        rows = self._candidates(context)
        total = len(rows)
        if context.update_progress:
            context.update_progress(0, total)

        for i, (artist_id, artist_name, mbid, file_path, external_ids, image_url) in enumerate(rows):
            if context.check_stop():
                logger.debug("Artist NFO backfill stopped by user request")
                return result
            if context.wait_if_paused():
                return result
            if context.update_progress:
                context.update_progress(i + 1, total)
            result.scanned += 1
            # #2046: a reviewed artist's folder gets no new file from a job
            from core.library2 import locks
            if locks.blocks('artist', artist_id, 'files', 'Artist NFO backfill'):
                result.skipped += 1
                continue

            try:
                resolved = resolve_library_file_path(
                    file_path,
                    transfer_folder=context.transfer_folder,
                    config_manager=context.config_manager,
                )
                if not resolved or not os.path.isfile(resolved):
                    result.skipped += 1
                    logger.debug(
                        "Artist NFO backfill: no resolvable file for artist %s (%s)",
                        artist_name, artist_id)
                    continue

                # force=True: explicit job run is the opt-in for the backfill
                # (independent of the automatic-import setting).
                # fallback_mbid=db_mbid: files that predate MusicBrainz tag
                # embedding carry no MBID in their tags — the DB row's
                # musicbrainz_id (already queried) covers them, but only
                # when the DB artist name matches the file's ALBUMARTIST.
                # <name> still comes from the file's own ALBUMARTIST tag.
                # #2393: deezer's photo and a spotify one too, for artists
                # fanart.tv and TheAudioDB have nothing for
                ok, detail = ensure_artist_nfo_for_track(
                    resolved, context.config_manager, force=True,
                    fallback_mbid=mbid, fallback_name=artist_name,
                    fallback_deezer_id=_deezer_id(external_ids),
                    fallback_photo=spotify_photo_url(image_url),
                    artwork=_write_artwork)
                if ok:
                    result.auto_fixed += 1
                    logger.info("Artist NFO backfill: wrote %s", detail)
                elif detail == "artist.nfo already exists":
                    # The normal steady state (incl. hand-fixed different
                    # MBID) — not worth a log line per artist.
                    pass
                else:
                    logger.debug(
                        "Artist NFO backfill skipped %s: %s", artist_name, detail)
            except Exception as exc:  # noqa: BLE001 — one artist must not sink the job
                result.errors += 1
                logger.warning(
                    "Artist NFO backfill error for artist %s: %s", artist_name, exc)

        return result

    def _candidates(self, context: JobContext):
        """(artist_id, name, musicbrainz_id, one file path) for album artists
        that have an MBID. One representative file each — the nfo writer reads
        the actual tags from the file, so the name always matches the folder.
        A run started in one library walks that library's files."""
        if context.db is None:
            return []
        from core.library2.sql_util import owner_clause
        try:
            with closing(context.db._get_connection()) as conn:
                # an alias row (another spelling, merged under a canonical
                # artist) still has its own folder. 3.6.1 gave every artist
                # row one; skipping aliases left those folders without. the
                # alias's name is what its folder carries, the mbid comes
                # from the canonical artist when the alias has none
                return conn.execute(f"""
                    SELECT a.id, a.name, mbid, MIN(f.path), a.external_ids, a.image_url
                    FROM (SELECT a.id, a.name, a.external_ids, a.image_url,
                                 COALESCE(NULLIF(TRIM(a.musicbrainz_id), ''),
                                          NULLIF(TRIM(c.musicbrainz_id), '')) AS mbid
                            FROM lib2_artists a
                            LEFT JOIN lib2_artists c ON c.id = a.canonical_artist_id) a
                    JOIN lib2_albums al ON al.primary_artist_id = a.id
                    JOIN lib2_tracks t ON t.album_id = al.id
                    JOIN lib2_track_files f ON f.track_id = t.id
                    WHERE a.mbid IS NOT NULL
                      AND f.path IS NOT NULL AND TRIM(f.path) != ''
                      AND COALESCE(f.file_state, 'active') = 'active'
                      {owner_clause(column="f.owner_profile_id")}
                    GROUP BY a.id, a.name, a.mbid, a.external_ids, a.image_url
                """).fetchall()
        except Exception as exc:  # noqa: BLE001 — old schema etc.
            logger.debug("Artist NFO backfill candidates unavailable: %s", exc)
            return []

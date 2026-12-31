"""Genre Tag Cleanup Job — re-applies the strict genre whitelist to genres
stored BEFORE it was enabled (#1057, follow-up to #321).

Strict genre filtering gates NEW enrichment fetches; anything enriched earlier
keeps its off-whitelist genres in artists.genres / albums.genres, and every
downstream surface (server metadata sync, Write Tags before its own #1057
filter) reproduces them. This job is the mop: when strict mode is ON it scans
stored genres, raises a finding per artist/album whose genre list the whitelist
would shrink, and the fix rewrites the stored list to the kept genres only.

Report-only until approved (auto_fix = False). The fix never invents genres —
it only removes; an entity whose genres are ALL off-whitelist ends up with none
(strict means strict), and the finding says so up front. With strict mode OFF
the scan is a no-op skip, so the job is safe to leave enabled.
"""

import json

from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob, get_scope_entities
from utils.logging_config import get_logger

logger = get_logger("repair_job.genre_cleanup")


def parse_stored_genres(raw):
    """Tolerant parse of a stored genres value: JSON list, JSON string, or a
    comma-separated string (legacy rows). Returns a list of clean strings."""
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(g).strip() for g in raw if str(g).strip()]
    s = str(raw).strip()
    if not s:
        return []
    try:
        v = json.loads(s)
        if isinstance(v, list):
            return [str(g).strip() for g in v if str(g).strip()]
        s = str(v)
    except (ValueError, TypeError):
        pass
    return [g.strip() for g in s.split(',') if g.strip()]


@register_job
class GenreCleanupJob(RepairJob):
    job_id = 'genre_cleanup'
    display_name = 'Genre Tag Cleanup'
    description = 'Removes off-whitelist genres stored before strict genre filtering was enabled'
    help_text = (
        'Strict genre filtering (Settings → Metadata) only applies to NEW metadata as it is '
        'fetched — genres that were stored before you enabled it stay on your artists and '
        'albums, and get pushed to your media server and written into file tags.\n\n'
        'This job re-checks every stored genre list against your whitelist. Each artist or '
        'album that would lose genres becomes a finding showing exactly what would be kept '
        'and what would be removed. Approving the fix rewrites the stored list to the kept '
        'genres only — it never adds or substitutes genres, and if every genre is off the '
        'whitelist the entity is left with none.\n\n'
        'After cleaning, your normal metadata sync pushes the cleaned genres to your server, '
        'and "Write Tags" writes them into the files.\n\n'
        'Every artist and album in your library counts as scanned; entries that have no '
        'stored genres yet (genres arrive via the enrichment workers, or from a media '
        'server that provides them) are skipped — there is nothing to clean on them.\n\n'
        'When strict genre filtering is disabled this job does nothing.'
    )
    icon = 'repair-icon-consistency'
    default_enabled = True
    default_interval_hours = 24 * 7
    auto_fix = False
    supports_file_scope = True

    # --- catalogue boundary -------------------------------------------------
    # Library v2 only. T-11: this used to read artists/albums, which after the P3
    # cutover is a shrinking legacy projection — 9 of 273 albums in the user's real
    # library. The removal-only semantics (#1057) are untouched by that; only the row
    # source and the finding identity ever differed.

    def _genre_rows(self, context: JobContext) -> list:
        # what the library holds, like genre_enrichment: watchlist discography
        # and wishlist rows share these tables, and an alias row is its
        # canonical artist's
        from core.library2.sql_util import ANY_OWNER, owned_sql
        conn = context.db._get_connection()
        try:
            rows = list(conn.execute(
                f"""SELECT 'artist', ar.id, ar.name, ar.genres, ar.image_url,
                          NULL, ar.id, ar.name, ar.image_url
                     FROM lib2_artists ar
                    WHERE ar.canonical_artist_id IS NULL
                      AND {owned_sql('artist', 'ar', scope=ANY_OWNER)}"""
            ).fetchall())
            rows.extend(conn.execute(
                f"""SELECT 'album', al.id, al.title, al.genres, al.image_url,
                          al.image_url, ar.id, ar.name, ar.image_url
                     FROM lib2_albums al
                LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                    WHERE {owned_sql('album', 'al', scope=ANY_OWNER)}"""
            ).fetchall())
            about = get_scope_entities(context, conn)
            return rows if about is None else [r for r in rows if (r[0], r[1]) in about]
        finally:
            conn.close()

    def _finding_identity(self, kind: str, entity_id) -> tuple:
        key = "artist_ids" if kind == "artist" else "album_ids"
        return f"lib2:{entity_id}", {
            "library_v2_native": True,
            "library_v2": {key: [int(entity_id)]},
        }

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()

        cfgm = context.config_manager
        if not (cfgm and cfgm.get('genre_whitelist.enabled', False)):
            if context.report_progress:
                context.report_progress(
                    phase='Skipped — strict genre filtering is off',
                    log_line='Enable strict genre filtering (Settings → Metadata) for this job to have anything to clean.',
                    log_type='info')
            return result

        from core.genre_filter import filter_genres
        from core.genre_tree import explain_rollup, max_genres

        # EVERY artist + album is fetched, not just the ones carrying genres —
        # #1066 (carlosjfcasero): the old genre-carrying-only query made the
        # card read 'Scanned: 16' against a 1,056-artist library, which looks
        # exactly like an incomplete scan. Genre-less rows are cheap skips, and
        # counting them makes the number mean what users think it means. The
        # skip breakdown is logged so 'most of my library has no stored genres'
        # is a diagnosis, not a mystery.
        try:
            rows = self._genre_rows(context)
        except Exception as e:
            logger.error("Error fetching stored genres: %s", e, exc_info=True)
            result.errors += 1
            return result

        total = len(rows)
        no_genres = 0
        with_genres = 0
        if context.update_progress:
            context.update_progress(0, total)
        if context.report_progress:
            context.report_progress(phase=f'Checking {total} artists + albums...', total=total)

        for i, row in enumerate(rows):
            if context.check_stop():
                return result
            if i % 100 == 0 and context.wait_if_paused():
                return result

            kind, entity_id, name, raw_genres, entity_thumb, album_thumb, artist_id, artist_name, artist_thumb = row
            result.scanned += 1

            original = parse_stored_genres(raw_genres)
            if not original:
                no_genres += 1
                continue
            with_genres += 1
            # roll-up and the one Max genres (#2373): what each genre became
            filtered = filter_genres(list(original), cfgm)
            limit = max_genres(cfgm)
            kept = filtered[:limit]
            if kept == original:
                continue

            removed = [g for g in original if g not in kept]
            rolled, dropped = explain_rollup(original, filtered, cfgm)
            capped = filtered[limit:]
            label = 'artist' if kind == 'artist' else 'album'
            emptied = not kept
            if context.report_progress:
                context.report_progress(
                    log_line=f'{name}: {len(removed)} off-whitelist genre(s)'
                             + (' — would be left with none' if emptied else ''),
                    log_type='warning' if emptied else 'info')

            finding_entity_id, extra_details = self._finding_identity(kind, entity_id)
            if context.create_finding:
                try:
                    inserted = context.create_finding(
                        job_id=self.job_id,
                        finding_type='genre_cleanup',
                        severity='info',
                        entity_type=kind,
                        entity_id=finding_entity_id,
                        file_path=None,
                        title=f'Off-whitelist genres: {name}',
                        description=(
                            f'{len(removed)} of {len(original)} stored genre(s) on this {label} '
                            f'are not on your whitelist'
                            + (' — cleaning will leave it with NO genres' if emptied else '')
                        ),
                        details={
                            'entity': kind,
                            'name': name,
                            'original_genres': original,
                            'kept_genres': kept,
                            'removed_genres': removed,
                            'rolled_up': rolled,
                            'dropped_genres': dropped,
                            'over_limit': capped,
                            'artist_id': artist_id,
                            'artist_name': artist_name,
                            'artist_thumb_url': artist_thumb or None,
                            'album_thumb_url': album_thumb or None,
                            'album_title': name if kind == 'album' else None,
                            **extra_details,
                        },
                    )
                    if inserted:
                        result.findings_created += 1
                    else:
                        result.findings_skipped_dedup += 1
                except Exception as e:
                    logger.debug("Error creating genre finding for %s %s: %s", kind, entity_id, e)
                    result.errors += 1

            if context.update_progress and (i + 1) % 200 == 0:
                context.update_progress(i + 1, total)

        if context.update_progress:
            context.update_progress(total, total)
        if context.report_progress:
            context.report_progress(
                phase=f'Done — {result.findings_created} genre list(s) need cleaning',
                log_line=(f'{total} artists + albums checked: {with_genres} carry stored genres, '
                          f'{no_genres} have none (genres only land in the database via '
                          f'enrichment workers or a media server that provides them — '
                          f'rows without stored genres have nothing to clean)'),
                log_type='info')
        return result

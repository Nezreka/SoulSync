"""Complete owned albums through native monitoring and the existing Wishlist."""

import re
from contextlib import closing

from core.repair_jobs import register_job
from core.repair_jobs.base import (
    JobResult, RepairJob, artist_scoped_subjects,
    hand_tagged_path_keys, is_hand_tagged_path,
)
from utils.logging_config import get_logger

logger = get_logger('repair.album_completeness')


def _own_artist_ids(conn, album_id: int, primary) -> list:
    """The artists an album's own songs may be credited to: its primary
    artist, its other primary album artists, and each member named in a
    combined credit ("John Lennon & Yoko Ono" -> John Lennon, Yoko Ono),
    every one with its aliases. A duo's album has songs credited to one
    member alone; those are the album's own, not another artist's (3.6.1
    counted the credit's members). Never a guest: a featured credit is not
    the album's artist."""
    from core.library2.artist_aliases import resolve_alias_group
    from core.library2.importer import normalize_name, split_artist_credits

    if primary is None:
        return []
    ids = {int(primary)}
    ids.update(int(r[0]) for r in conn.execute(
        "SELECT artist_id FROM lib2_album_artists WHERE album_id=? AND role='primary'",
        (int(album_id),)))
    name = conn.execute("SELECT name FROM lib2_artists WHERE id=?", (int(primary),)).fetchone()
    members = split_artist_credits(name[0] or "") if name else []
    if len(members) > 1:
        for member in members:
            ids.update(int(r[0]) for r in conn.execute(
                "SELECT id FROM lib2_artists WHERE name_key=?", (normalize_name(member),)))
    own: set = set()
    for artist_id in ids:
        own.update(int(a) for a in (resolve_alias_group(conn, artist_id) or [artist_id]))
    return sorted(own)


def _gap_description(own: int, guests: int) -> str:
    """What an incomplete-album finding will do when it is fixed."""
    def songs(n):
        return f"{n} missing track{'s' if n != 1 else ''}"
    parts = []
    if own:
        parts.append(f"{songs(own)}. Approve to monitor them; Wanted and the Wishlist take it from there.")
    if guests:
        parts.append(f"{songs(guests)} by other artists, added only when you fix this finding on its own.")
    return " ".join(parts)


@register_job
class AlbumCompletenessJob(RepairJob):
    job_id = 'album_completeness'
    display_name = 'Album Completeness'
    description = 'Monitors missing tracks in albums you already collect.'
    help_text = (
        'Opt-in: checks albums with files in the job\'s library/artist scope, '
        'loads their tracklists with the same catalogue loader as the album page, '
        'and monitors only their missing tracks. Wanted, Wishlist and the existing '
        'automatic search handle acquisition with the effective quality profile. '
        'No separate download batches, replacement downloads or edition changes. '
        'Browsing-only releases and hand-tagged albums are left alone. '
        'Dry Run loads metadata but does not change monitoring. '
        'Min Tracks For Check, Min Completion % and Min Owned Tracks can narrow '
        'the selection. Min Owned Tracks defaults to 3: one or two playlist grabs '
        'are not an album you are collecting (#1572); albums by monitored artists '
        'are always checked.\n\n'
        'Review (the default) files one finding per incomplete album and monitors '
        'its missing tracks when you approve it. Automatic monitors them during '
        'the scan. The Complete Incomplete Albums automation and a single-album '
        'run always act directly.'
    )
    icon = 'repair-icon-completeness'
    default_enabled = False
    default_interval_hours = 168
    default_settings = {
        'min_tracks_for_check': 0, 'min_completion_pct': 0,
        # one or two playlist grabs are not an album the user is collecting (#1572)
        'min_owned_tracks': 3, 'dry_run': False,
        # dev filed incomplete albums for review; acting during the scan is opt-in
        'mode': 'review',
    }
    setting_options = {'mode': ['review', 'automatic']}
    auto_fix = True
    supports_artist_scope = True
    supports_file_scope = True
    runs_in_slices = True

    @staticmethod
    def _worth_loading(context, settings) -> set:
        """the albums a sweep can say anything about: enough songs owned, or
        an artist being watched. The rest were loaded from the catalogue, one
        provider walk each, only to be skipped afterwards"""
        with closing(context.db._get_connection()) as conn:
            return {int(r[0]) for r in conn.execute(
                "SELECT t.album_id FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id "
                "WHERE t.album_id IS NOT NULL AND COALESCE(f.file_state,'active') "
                "NOT IN ('missing_confirmed','deleted') "
                "GROUP BY t.album_id HAVING COUNT(DISTINCT f.track_id)>=? "
                "UNION SELECT al.id FROM lib2_albums al JOIN lib2_artists ar "
                "ON ar.id=al.primary_artist_id WHERE ar.monitored=1",
                (int(settings['min_owned_tracks']),))}

    def scan(self, context):
        from core.library2.completeness import load_album_catalogue
        from core.library2.editions import default_edition_id
        from core.library2.maintenance_subjects import active_file_subject_chunks, active_file_subjects
        from core.repair_jobs.base import get_scope_file_paths
        from core.library2.monitor_rules import (
            PROVENANCE_USER, explicitly_unmonitored_track_ids, record_rules)
        from core.library2.mirror_outbox import drain, enqueue_projected_tracks
        from core.library2.wanted import recompute_wanted
        from core.library2.recording_links import owned_by_recording_sql
        from core.library_scope import library_scope

        result = JobResult()
        settings = dict(self.default_settings)
        if context.config_manager:
            raw = context.config_manager.get(f'repair.jobs.{self.job_id}.settings', {})
            if isinstance(raw, dict):
                settings.update(raw)
        scope = context.scope or {}
        target = str(scope.get('target_album_id') or '').removeprefix('lib2:')
        max_albums = scope.get('max_albums')
        # an automation or a one-album run is the user asking for this album
        # now; a scheduled sweep files findings unless set to automatic
        review = (not target and max_albums is None
                  and str(settings.get('mode') or 'review').strip().lower() != 'automatic')
        keys = hand_tagged_path_keys(context.db)
        # a chunk of whole albums at a time, keeping only the album keys: the
        # whole-library list of subjects did not fit in memory on a big
        # library (past 14 GB at 1.2M files), so the run never finished. A
        # file allowlist reads only the albums holding its files; each album
        # is whole in its chunk, so its hand-tagged lock is the same
        allowed = get_scope_file_paths(context)
        changes = getattr(context, 'album_changes', None)
        # a sweep only asks for the tracklist. the walk through every service
        # that fills an album's other blanks (about 10 s each) is the
        # catalogue backfill's
        sweep = changes is not None and not target and max_albums is None
        # once a pass: the next turn goes on with the same pass, already
        # narrowed (a read of every file, 12 min on a loaded disk per turn)
        if sweep and not getattr(changes, 'narrowed', False):
            changes.only(self._worth_loading(context, settings))
        done_albums = []
        protected = set()

        def album_keys():
            """the albums of each chunk, as it is read (chunks go in album order)"""
            for subjects in active_file_subject_chunks(
                    context.db, context.config_manager, include_missing=True,
                    allowed_paths=allowed or None, read=active_file_subjects,
                    changes=changes, **({'chunk_files': 1000} if sweep else {})):
                protected.update((int(s['album_id']), s.get('owner_profile_id')) for s in subjects
                                 if is_hand_tagged_path(s.get('path'), keys))
                yield from sorted({(int(s['album_id']), s.get('owner_profile_id'))
                                   for s in artist_scoped_subjects(context, subjects)},
                                  key=lambda item: (item[0], item[1] or 0))

        if sweep and changes.album_count is not None:
            # a turn of a long pass starts with its first album, not with a
            # read of every one left
            albums, total = album_keys(), changes.album_count
        else:
            albums = sorted(set(album_keys()), key=lambda item: (item[0], item[1] or 0))
            total = len(albums)
        loaded = set()
        completed = 0
        for album_id, owner in albums:
            if context.check_stop() or context.wait_if_paused():
                break
            if context.slice_over():
                result.end_slice()
                break
            # whole albums only: every owner of this one was judged
            if changes is not None and done_albums and album_id != done_albums[-1] \
                    and len(done_albums) >= 50:
                changes.checked(done_albums)
                done_albums = []
            done_albums.append(album_id)
            if target and str(album_id) != target:
                continue
            if (album_id, owner) in protected:
                result.skipped += 1
                continue
            if max_albums is not None and completed >= int(max_albums):
                break
            profile_id = int(owner) if owner is not None else 1
            try:
                with closing(context.db._get_connection()) as conn:
                    if album_id not in loaded:
                        load_album_catalogue(context.db, context.config_manager, conn, album_id,
                                             inherit_monitoring=False,
                                             **({'enrich': False} if sweep else {}))
                        loaded.add(album_id)
                    edition_id = default_edition_id(conn, album_id)
                    # upstream b12666102/bfe5cd21c: a track credited only to other
                    # artists (a compilation, a soundtrack) is filled only when this
                    # album was asked for; a guest on the artist's own track is fine,
                    # and so is a credit to one of the album artist's aliases
                    primary = conn.execute('SELECT primary_artist_id FROM lib2_albums WHERE id=?',
                                           (album_id,)).fetchone()[0]
                    own = _own_artist_ids(conn, album_id, primary)
                    with library_scope('shared' if owner is None else int(owner)):
                        owned_elsewhere_sql = owned_by_recording_sql(conn, 't')
                    tracks = conn.execute(
                        'SELECT t.id,t.title,'
                        'EXISTS(SELECT 1 FROM lib2_track_artists ta WHERE ta.track_id=t.id) AND NOT EXISTS('
                        'SELECT 1 FROM lib2_track_artists ta WHERE ta.track_id=t.id '
                        f"AND ta.artist_id IN ({','.join('?' * len(own)) or 'NULL'})) AS other_artist,"
                        'EXISTS(SELECT 1 FROM lib2_track_files f '
                        'WHERE f.track_id=t.id AND f.owner_profile_id IS ? '
                        "AND COALESCE(f.file_state,'active') NOT IN ('missing_confirmed','deleted') "
                        "AND COALESCE(f.import_status,'imported')='imported' "
                        "AND TRIM(COALESCE(f.path,''))<>'') AS owned, "
                        # the song on disk under another release (its single):
                        # filling it would copy a song you already have
                        f"{owned_elsewhere_sql} AS owned_elsewhere "
                        'FROM lib2_tracks t WHERE t.album_id=? AND (? IS NULL OR EXISTS('
                        'SELECT 1 FROM lib2_release_tracks rt WHERE rt.track_id=t.id '
                        'AND rt.release_edition_id=?))',
                        (*own, owner, album_id, edition_id, edition_id),
                    ).fetchall()
                    owned = sum(bool(t['owned']) for t in tracks)
                    watched = bool(primary is not None and conn.execute(
                        'SELECT monitored FROM lib2_artists WHERE id=?', (primary,)).fetchone()[0])
                    if (not tracks or len(tracks) < int(settings['min_tracks_for_check'])
                            or (owned < int(settings['min_owned_tracks']) and not target and not watched)
                            or 100 * owned / len(tracks) < float(settings['min_completion_pct'])):
                        result.skipped += 1
                        continue
                    gaps = [t for t in tracks if not t['owned']
                            and not t['owned_elsewhere']
                            and str(t['title'] or '').strip()
                            and not re.fullmatch(r'Track\s+\d+', t['title'], re.I)]
                    existing = {int(r[0]) for r in conn.execute(
                        "SELECT r.entity_id FROM lib2_monitor_rules r JOIN lib2_tracks t ON t.id=r.entity_id WHERE r.entity_type='track' "
                        'AND r.profile_id=? AND r.monitored=1 AND t.album_id=?', (profile_id, album_id))}
                    # a track the user set to unmonitored by hand stays that way:
                    # same veto as discography (review 5 R5-I-1)
                    vetoed = explicitly_unmonitored_track_ids(
                        conn, [int(t['id']) for t in gaps], profile_id=profile_id)
                    gaps = [t for t in gaps if int(t['id']) not in existing
                            and int(t['id']) not in vetoed]
                    missing = [int(t['id']) for t in gaps if target or not t['other_artist']]
                    # other artists' songs (a compilation's, a soundtrack's):
                    # listed on the finding, filled only when that finding is
                    # fixed on its own (3.6.1's explicit "Fill Album")
                    guests = [int(t['id']) for t in gaps if not target and t['other_artist']]
                    if (missing or guests) and review and settings.get('dry_run') is not True:
                        if context.create_finding:
                            title = conn.execute('SELECT al.title, ar.name FROM lib2_albums al '
                                                 'LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id '
                                                 'WHERE al.id=?', (album_id,)).fetchone()
                            created = context.create_finding(
                                job_id=self.job_id, finding_type='incomplete_album', severity='info',
                                entity_type='album', entity_id=f'lib2:{album_id}', file_path=None,
                                title=f"Incomplete album: {title[1] or 'Unknown'} - {title[0]} "
                                      f"({owned}/{len(tracks)})",
                                description=_gap_description(len(missing), len(guests)),
                                details={'lib2_album_id': album_id, 'track_ids': missing,
                                         'guest_track_ids': guests,
                                         'profile_id': profile_id, 'owned': owned,
                                         'total': len(tracks)})
                            if created:
                                result.findings_created += 1
                            else:
                                result.findings_skipped_dedup += 1
                        completed += 1
                    elif missing and settings.get('dry_run') is not True:
                        # This job is an explicit opt-in to collect missing siblings.
                        # The common projection preserves profiles, pins and ignore rules.
                        record_rules(conn, 'track', missing, True, PROVENANCE_USER,
                                     profile_id=profile_id)
                        if profile_id == 1:
                            conn.executemany('UPDATE lib2_tracks SET monitored=1 WHERE id=?',
                                             [(tid,) for tid in missing])
                        recompute_wanted(conn, profile_id=profile_id, track_ids=missing)
                        enqueue_projected_tracks(conn, missing, profile_id=profile_id)
                        conn.commit()
                        result.auto_fixed += len(missing)
                        completed += 1
                        if context.report_change:
                            context.report_change(
                                entity_type='album', entity_id=f'lib2:{album_id}',
                                action='missing_tracks_monitored',
                                details={'lib2_album_id': album_id, 'track_ids': missing,
                                         'profile_id': profile_id}, result={'success': True})
                    else:
                        result.skipped += 1
            except Exception as exc:
                logger.warning('Album completeness failed for %s in profile %s: %s',
                               album_id, profile_id, exc)
                result.errors += 1
                if done_albums:
                    done_albums.pop()   # judged again next time
            result.scanned += 1
            if context.update_progress:
                context.update_progress(result.scanned, total)
        if changes is not None and done_albums:
            changes.checked(done_albums[:-1] if context.check_stop() else done_albums)
        if result.auto_fixed:
            # Replay the same transactional Wishlist intents as the Monitor
            # button. Failed operations stay queued for normal reconciliation.
            drain(context.db)
        return result

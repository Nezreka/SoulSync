"""One Genre per Album (#3217).

An album downloaded before the genre was decided once can have one in SoulSync
and another in its files. Neither side is the better one: the file's were mixed
with the artist's, the library's are one provider's broad word. So this asks
again, by the same rules a download uses now (core/metadata/one_genre.py), and
files what comes out: one finding per album, with what the library says, what
the files say and what both would say.

Never on by itself. Nobody's library changes because SoulSync found a better
way to pick a genre: it is off until somebody runs it, a person applies each
finding, and Undo puts the library and the files back.
"""

from collections import Counter
from contextlib import closing

from core.repair_jobs import register_job
from core.repair_jobs.base import (
    JobContext, JobResult, RepairJob, RunFiles, close_clean_findings,
)
from utils.logging_config import get_logger

logger = get_logger("repair_job.one_genre")

FINDING = 'album_genre_differs'

#: who may have written the library's genres for this very album. a media
#: server reads them off the files, and anything older doesn't say
_KNOWS_THE_ALBUM = frozenset({
    'discogs', 'spotify', 'deezer', 'lastfm', 'itunes', 'audiodb', 'musicbrainz', 'tidal', 'qobuz',
    'bandcamp', 'beatport', 'metasync', 'merged'})
#: how many different genres of the files a finding lists
SHOWN = 4


@register_job
class OneGenreJob(RepairJob):
    job_id = 'one_genre'
    display_name = 'One Genre per Album'
    description = 'Finds albums whose genre in the Library and in the files is not the same, and proposes one for both'
    help_text = (
        'New downloads get one genre, the same in SoulSync and in the files. Albums from before can '
        'still have two: an app that reads your files shows another genre than one that asks SoulSync. '
        'This job finds them.\n\n'
        'For each of those albums it decides once more, the way a download does now: what MusicBrainz and '
        'the other sources matched to the album say, and your preferred genre source alone when it knows '
        'the album. The artist\'s own genres only count when nobody knows the album\'s. Your genre list and '
        'Max genres apply.\n\n'
        'Each album becomes one finding with the genre in the Library, the one in the files and the new one. '
        'Nothing changes until you apply it: then the Library and every file of the album get the new genre. '
        'Undo on the finding puts both back.\n\n'
        'Left alone: albums whose genre you set yourself, locked and hand-tagged albums, and compilations, '
        'whose songs can each have their own. Off by default.\n\n'
        'Settings:\n'
        '- Ask MusicBrainz: look the genres up there for the albums that differ, one request a second. Off, '
        'only what SoulSync already has is used.'
    )
    icon = 'repair-icon-consistency'
    default_enabled = False
    default_interval_hours = 168
    default_settings = {'ask_musicbrainz': True}
    auto_fix = False
    supports_artist_scope = True
    supports_file_scope = True

    def estimate_scope(self, context: JobContext) -> int:
        try:
            from core.library2.maintenance_subjects import count_active_files
            return count_active_files(context.db, context.config_manager)
        except Exception:
            return 0

    def scan(self, context: JobContext) -> JobResult:
        from core.library2.maintenance_subjects import active_file_subjects
        result = JobResult()
        cfg = context.config_manager
        raw = cfg.get('repair.jobs.one_genre.settings', {}) if cfg else {}
        ask = {**self.default_settings, **(raw if isinstance(raw, dict) else {})}['ask_musicbrainz'] is not False
        files = RunFiles(context, active_file_subjects)
        # counted in songs: how many albums there are is only known at the end
        total, done, unanswered = files.total, 0, 0
        if context.update_progress:
            context.update_progress(0, total)
        for index, (album_id, subjects) in enumerate(files.albums()):
            if context.check_stop() or context.wait_if_paused():
                break
            result.scanned += 1
            done = min(done + len(subjects), total)
            if context.update_progress:
                context.update_progress(done, total)
            first = subjects[0]
            if context.report_progress and index % 20 == 0:
                context.report_progress(
                    scanned=done, total=total, phase=f'Comparing genres {done} / {total}',
                    log_line=f"{first.get('album_artist_name') or first.get('artist_name')} "
                             f"— {first.get('album_title')}", log_type='info')
            try:
                found = compare(context, album_id, subjects, ask=ask)
            except Unanswered:
                # what the others say alone would be a worse proposal
                unanswered += 1
                result.skipped += 1
                continue
            except Exception as exc:  # noqa: BLE001
                logger.warning("One genre failed on album %s: %s", album_id, exc, exc_info=True)
                result.errors += 1
                continue
            if found is None:
                close_clean_findings(context.db, self.job_id, FINDING, 'album', [f'lib2:{album_id}'])
            if not found or not context.create_finding:
                result.skipped += 1
                continue
            album_title = first.get('album_title')
            artist_name = first.get('album_artist_name') or first.get('artist_name')
            inserted = context.create_finding(
                job_id=self.job_id, finding_type=FINDING, severity='info',
                entity_type='album', entity_id=f'lib2:{album_id}',
                file_path=next((s.get('path') for s in subjects if s.get('path')), None),
                title=f'Two genres: {album_title} by {artist_name}',
                description=f"The Library says {_words(found['library_genres'])}, "
                            f"the files say {_words(found['file_genres'][0]['genres'])}. "
                            f"New for both: {_words(found['new_genres'])}.",
                details={
                    **found, 'album_id': f'lib2:{album_id}', 'album_title': album_title,
                    'artist_name': artist_name,
                    'library_owner_id': first.get('owner_profile_id') or 1,
                    'library_v2_native': True,
                    'library_v2': {
                        'artist_id': first.get('artist_id'), 'album_id': album_id, 'album_ids': [album_id],
                        'track_ids': sorted({int(s['track_id']) for s in subjects}),
                        'file_ids': sorted({s['file_id'] for s in subjects}),
                    },
                })
            if inserted:
                result.findings_created += 1
            else:
                result.findings_skipped_dedup += 1
        if files.failed is not None:
            logger.warning("One genre could not list the library's files: %s", files.failed)
            result.errors += 1
        if unanswered and context.report_progress:
            context.report_progress(
                phase=f'Done: {result.findings_created} finding(s)', log_type='info',
                log_line=f"MusicBrainz didn't answer for {unanswered} album(s); the next run asks again")
        return result


class Unanswered(Exception):
    """MusicBrainz could not be asked just now"""


def _words(genres) -> str:
    return ', '.join(genres) if genres else 'nothing'


def compare(context: JobContext, album_id: int, subjects, *, ask: bool = True):
    """What an album's genre is on both sides and what it should be. None when
    they agree, {} when it is left alone."""
    from core.library2 import one_genre
    from core.library2.status import _coerce_tags
    from core.library2.validation import album_is_hand_tagged
    from core.metadata.one_genre import ARTIST, OWN, UNKNOWN, decide
    cfg = context.config_manager
    with closing(context.db._get_connection()) as conn:
        album = one_genre.album_row(conn, album_id)
        if (album is None or album['locked'] or _every_song_its_own(album, subjects)
                or one_genre.chosen_by_hand(conn, album_id)
                or album_is_hand_tagged(conn, subjects[0]['track_id'])):
            return {}
        cursor = conn.execute("SELECT * FROM lib2_albums WHERE id=?", (int(album_id),))
        row = dict(zip([c[0] for c in cursor.description], cursor.fetchone(), strict=True))
    names = [album['artist']]
    # as a file would get them: the genre list and Max genres are no difference
    library = decide([(None, OWN, one_genre.genre_names(album['genres']))], _without_order(cfg), names=names)[0]
    in_files = Counter(tuple(one_genre.genre_names(_coerce_tags(s.get('tags_json')).get('genre'))) for s in subjects)
    if all(one_genre.same_genres(genres, library) for genres in in_files):
        return None
    source = str(album['source'] or '').lower()
    said = [('musicbrainz', OWN, _musicbrainz(context, row))] if ask else []
    said += [(album['source'], OWN if source in _KNOWS_THE_ALBUM else ARTIST if source == 'artist' else UNKNOWN,
              one_genre.genre_names(album['genres']))]
    said += _other_sources(context, row)
    # the files' come first among the ones nobody can say the source of: an
    # import asked more sources than the library ever did
    most = next((genres for genres, _ in in_files.most_common() if genres), ())
    said.insert(0, (None, UNKNOWN, most))
    said.append((None, ARTIST, one_genre.genre_names(album['artist_genres'])))
    genres, by = decide(said, cfg, names=names)
    if not genres:
        return {}
    return {'library_genres': library, 'new_genres': genres, 'by': by,
            'file_genres': [{'genres': list(g), 'files': n} for g, n in in_files.most_common(SHOWN)]}


def _every_song_its_own(album, subjects) -> bool:
    """a compilation: its songs are by others than the album is"""
    from core.imports.compilation import is_various_artists_name
    from core.library2.artist_id_names import could_be
    if is_various_artists_name(album['artist']):
        return True
    others = sum(bool(s.get('artist_name')) and not could_be(s['artist_name'], album['artist'] or '')
                 for s in subjects)
    return others * 2 > len(subjects)


def _without_order(cfg):
    class Plain:
        def get(self, key, default=None):
            if key in ('genre_whitelist.source_order', 'genre_whitelist.preferred_source'):
                return default
            return cfg.get(key, default) if cfg is not None else default
    return Plain()


def _other_sources(context: JobContext, row) -> list:
    """what SoulSync already has of this album, by the ids it is matched to"""
    from core.metadata.genre_enrichment import collect_cached_candidates, collect_local_candidates
    from core.metadata.one_genre import OWN
    cached, _ = collect_cached_candidates(context.metadata_cache, row, 'album')
    said = {}
    for item in collect_local_candidates(row) + cached:
        said.setdefault(item['source'], []).append(item['raw_genre'])
    return [(source, OWN, said[source]) for source in ('discogs', 'deezer', 'itunes', 'spotify', 'lastfm', 'audiodb')
            if source in said]


def _musicbrainz(context: JobContext, row) -> list:
    """the album's genres there, by its id: of the release group, where people
    vote, else of the release"""
    release, group = row.get('musicbrainz_id'), row.get('musicbrainz_release_group_id')
    client = context.mb_client
    if client is None or not (release or group):
        return []
    from core.lookup_failures import watch_lookup_failures
    with watch_lookup_failures() as failed:
        if group:
            answers = [client.get_release_group(group, includes=['genres'])]
        else:
            found = client.get_release(release, includes=['release-groups', 'genres']) or {}
            answers = [found.get('release-group'), found]
    if failed.down:
        raise Unanswered()
    for answer in answers:
        genres = (answer or {}).get('genres') or []
        if genres:
            return [g['name'] for g in sorted(genres, key=lambda g: g.get('count', 0), reverse=True) if g.get('name')]
    return []


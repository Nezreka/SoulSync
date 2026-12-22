"""Orphan File Detector Job — finds files not tracked in the DB.

Always scans the transfer/staging folder. Optionally (opt-in setting
``scan_library_folder``, default off so existing installations keep their
current scan cost) also scans every root the admin has explicitly configured
in ``library.music_paths`` (Settings → Music Library Paths) — closing review A4:
the retired legacy ``quality_upgrade_scanner`` used to walk the whole music
library and quality-check files with no DB match (failed imports, files
placed outside SoulSync); its native replacement only reads already-imported
rows via SQL and never touches the disk, so those files stopped getting
checked at all.

``library.music_paths`` — not ``soulseek.download_path``/``transfer_path`` —
is deliberately the ONLY source used for "the real library folder(s)" here:
those two are download-pipeline staging areas, and which folder a given
installation actually treats as its finished library varies (some point
media servers straight at the transfer or staging folder). This mirrors the
existing convention other Library-v2 modules already use for the same
question (``core.library2.file_delete._library_roots``,
``core.library.path_resolver``, ``core.library2.paths
.missing_path_root_is_healthy``) — an explicit, user-declared list, never
guessed from an unrelated download-pipeline path. Empty by default, so this
opt-in setting is a genuine no-op until the admin configures at least one
root.

Rather than add a second job for the same "audio file with no DB match"
concept, every orphan finding (either source) now also carries the file's
real measured quality (mutagen — format/bitrate/sample_rate/bit_depth), so
you can judge what you have before deciding to import or remove it.
"""

import os
import sqlite3
import re
import time

from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob, walk_library
from utils.logging_config import get_logger

logger = get_logger("repair_job.orphan_files")

AUDIO_EXTENSIONS = {'.mp3', '.flac', '.ogg', '.opus', '.m4a', '.aac', '.wav', '.wma', '.aiff', '.aif'}


def _library_folder_setting(context: JobContext) -> bool:
    try:
        settings = context.config_manager.get(
            'repair.jobs.orphan_file_detector.settings', {}) or {}
        return bool(settings.get('scan_library_folder', False)) if isinstance(settings, dict) else False
    except Exception:  # noqa: BLE001
        return False


def _drop_nested_roots(roots: list) -> list:
    """Drop any root that IS, or sits inside, another root in the list.

    Some installs point ``library.music_paths`` at a directory that is an
    ancestor of (or identical to) the transfer/staging folder (module
    docstring above). Without this, both would get walked and every file
    under the overlap would be probed/found twice — wasted work, since
    walking the outer root already covers everything beneath it.
    """
    def _contains(outer: str, inner: str) -> bool:
        if outer == inner:
            return True
        try:
            return os.path.commonpath([outer, inner]) == outer
        except ValueError:
            return False  # e.g. different drives — never nested
    return [
        root for root in roots
        if not any(other != root and _contains(other, root) for other in roots)
    ]


def _scan_roots(context: JobContext) -> list:
    """Folders to walk: transfer always, every configured library.music_paths
    root too when the opt-in setting is on. De-duplicated (including nested
    roots — see ``_drop_nested_roots``)."""
    roots = []
    transfer = context.transfer_folder
    if transfer and os.path.isdir(transfer):
        roots.append(os.path.realpath(transfer))
    else:
        logger.warning("Music library folder does not exist: %s", transfer)

    # Upstream #1504: every own-library root is walked as well.
    from core.repair_jobs.base import all_library_roots
    for root in all_library_roots(context):
        resolved = os.path.realpath(root)
        if os.path.isdir(resolved) and resolved not in roots:
            roots.append(resolved)

    if _library_folder_setting(context) and context.config_manager is not None:
        from core.library2.file_delete import _library_roots
        for resolved in _library_roots(context.config_manager):
            if resolved not in roots:
                roots.append(resolved)

    return _drop_nested_roots(roots)


#: what ``is_tracked_path`` needs at its default depth: a path that matches at
#: three or four folders also matches at album/filename, so the longer
#: suffixes only cost memory (four strings a file, on a million files)
ALBUM_AND_NAME = (2,)


def known_file_suffixes(db, depths=(1, 2, 3, 4)):
    """Snapshot tracked paths using the detector's cross-mount matching rule.

    Ours: every library's catalogue files, a missing one included -- the scan
    not finding it does not make it nobody's.
    """
    conn = db._get_connection()
    try:
        suffixes = set()
        for (file_path,) in conn.execute(
            "SELECT path FROM lib2_track_files WHERE path IS NOT NULL AND path != ''"
            " AND COALESCE(file_state, 'active') <> 'deleted'"
        ):
            parts = file_path.replace('\\', '/').split('/')
            for depth in depths:
                if depth <= len(parts):
                    suffixes.add('/'.join(parts[-depth:]).lower())
        return suffixes
    finally:
        conn.close()


def _read_identity(fpath):
    """what a file says it is: its title and artists from the tags, and the
    title its name carries ("NN - Title [Quality].ext"), lowercase"""
    title, artists, name_title = '', [], ''
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(fpath, easy=True)
        if audio:
            title = ((audio.get('title') or [None])[0] or '').lower().strip()
            file_artist = ((audio.get('artist') or [None])[0] or '').lower().strip()
            file_albumartist = (
                (audio.get('albumartist') or audio.get('album_artist') or [None])[0]
                or ''
            ).lower().strip()
            artists = [a for a in (file_artist, file_albumartist) if a]
    except Exception as e:  # noqa: BLE001 - unreadable tags: the file name may still tell
        logger.debug("tag-based orphan check: %s", e)
    # Strip quality tags like [FLAC 16bit], [MP3-320], then the track number
    name = os.path.splitext(os.path.basename(fpath))[0]
    name = re.sub(r'\s*\[.*?\]\s*$', '', name).strip()
    name_title = re.sub(r'^\d{1,3}\s*[-–.]\s*', '', name).strip().lower()
    return title, artists, name_title


def _strip_extras(s):
    """Strip parentheticals/brackets for normalized comparison."""
    return re.sub(r'\s*[\(\[][^)\]]*[\)\]]', '', s).strip()


def _known_titles(db, wanted, wanted_clean):
    """``(title, artist)`` of the owned tracks titled like one of the files in
    question, exact and normalized. Every title of the library was kept here
    for the few files whose path is not known."""
    titles, titles_clean = set(), set()
    conn = db._get_connection()
    try:
        for title_value, credit_name, primary_name in conn.execute(
                """SELECT t.title, credit.name, primary_artist.name
                     FROM lib2_tracks t
                     JOIN lib2_albums al ON al.id=t.album_id
                LEFT JOIN lib2_artists primary_artist
                       ON primary_artist.id=al.primary_artist_id
                LEFT JOIN lib2_track_artists ta ON ta.track_id=t.id
                LEFT JOIN lib2_artists credit ON credit.id=ta.artist_id
                    WHERE t.title IS NOT NULL AND t.title<>''
                      -- tracks with a file: lib2_tracks also holds wanted
                      -- and discography rows that have none, and a loose
                      -- file matching one of those (a download that never
                      -- imported) is exactly the orphan to report. 3.6.1's
                      -- tracks table was owned files only
                      AND EXISTS (SELECT 1 FROM lib2_track_files f
                                   WHERE f.track_id=t.id
                                     AND COALESCE(f.file_state,'active')<>'deleted')"""):
            title = (title_value or '').lower().strip()
            clean = _strip_extras(title)
            exact, normalized = title in wanted, bool(clean) and clean in wanted_clean
            if not (exact or normalized):
                continue
            for artist_value in (credit_name, primary_name):
                artist = (artist_value or '').lower().strip()
                if exact:
                    titles.add((title, artist))
                if normalized:
                    titles_clean.add((clean, _strip_extras(artist)))
    finally:
        conn.close()
    return titles, titles_clean


def _known_by_title(fpath, identity, titles, titles_clean):
    """whether a file whose path is not tracked is a track the library owns,
    by its tags (exact, then without feat./quality extras) or by its name and
    the folders it sits in"""
    title, artists, name_title = identity
    if title:
        artists = artists or ['']
        # Exact match first (fast path)
        if any((title, artist) in titles for artist in artists):
            return True
        clean_title = _strip_extras(title)
        for artist in artists if clean_title else ():
            clean_artist = _strip_extras(artist)
            # Also try first artist only (handles "Gorillaz, Dennis Hopper" → "Gorillaz")
            first_artist = clean_artist.split(',')[0].strip()
            if (clean_title, clean_artist) in titles_clean or (
                    first_artist and (clean_title, first_artist) in titles_clean):
                return True
    if name_title:
        folder = os.path.dirname(fpath)
        clean_name = _strip_extras(name_title)
        for parent in (folder, os.path.dirname(folder)):
            artist = os.path.basename(parent).lower().strip()
            if (name_title, artist) in titles or (
                    clean_name and (clean_name, _strip_extras(artist)) in titles_clean):
                return True
    return False


def tracked_suffixes_for(db, file_path):
    """The suffixes of the tracked files that could be this one: those with
    its file name. What ``is_tracked_path`` needs to answer for ONE file.

    The fix for a finding rechecks its file, because a file can enter the
    catalogue after the finding was raised. It used ``known_file_suffixes``
    for that, which reads every tracked file and builds four strings for each:
    a million strings on a large library, built and thrown away once per
    finding, so a bulk fix of 700 findings took over ten hours (#2095). Any
    path that matches this file at any depth ends in its file name, so only
    those rows are read. Same rule, same answer.
    """
    name = file_path.replace('\\', '/').split('/')[-1]
    wanted = name.lower()
    if not wanted:
        return set()
    conn = db._get_connection()
    try:
        # the paths come off their own index, never the table: a row carries
        # the file's tags and pipeline detail, and reading every one of those
        # to compare a path was as slow as the snapshot this replaces
        if wanted.isascii():
            # LIKE folds case the way lower() does, for ascii
            escaped = name.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            sql, params = "WHERE path LIKE ? ESCAPE '\\'", ('%' + escaped,)
        else:
            # LIKE does not fold case outside ascii: every path is compared
            # here the way the full snapshot compares them, with nothing kept
            sql, params = "WHERE path IS NOT NULL AND path != ''", ()
        try:
            rows = conn.execute(
                "SELECT id, path FROM lib2_track_files INDEXED BY idx_lib2_track_files_path "
                + sql, params)
            rows = rows.fetchall() if wanted.isascii() else rows
        except sqlite3.OperationalError:
            # a database without that index: the plain read, slower, same answer
            rows = conn.execute("SELECT id, path FROM lib2_track_files " + sql, params)
        matched = {}
        for file_id, path in rows:
            parts = (path or '').replace('\\', '/').split('/')
            if parts[-1].lower() == wanted:
                matched[file_id] = parts
        if not matched:
            return set()
        # only the few rows that share the name are asked whether they are live
        ids = list(matched)
        live = set()
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            live.update(r[0] for r in conn.execute(
                "SELECT id FROM lib2_track_files WHERE id IN (%s) "
                "AND COALESCE(file_state, 'active') <> 'deleted'" % ",".join("?" * len(chunk)),
                chunk))
        suffixes = set()
        for file_id in live:
            parts = matched[file_id]
            for depth in range(1, min(5, len(parts) + 1)):
                suffixes.add('/'.join(parts[-depth:]).lower())
        return suffixes
    finally:
        conn.close()


def is_tracked_path(file_path, suffixes, *, min_depth=2):
    """Match a DB path without conflating unrelated same-named files.

    A filename alone is not evidence of identity: many albums contain files
    such as ``01 - Intro.flac``. Keep that weaker check available to destructive
    fixes so they can stop for manual review rather than act on an uncertain file.
    """
    parts = file_path.replace('\\', '/').split('/')
    return any(
        '/'.join(parts[-depth:]).lower() in suffixes
        for depth in range(min_depth, min(5, len(parts) + 1))
    )


def same_name_library_paths(db, file_path, limit=3):
    """library tracks with this file's name. same name isn't proof it's the
    same song, so a delete shows these and asks first."""
    name = file_path.replace('\\', '/').split('/')[-1].lower()
    conn = db._get_connection()
    try:
        rows = conn.execute(
            "SELECT path FROM lib2_track_files WHERE file_state = 'active'"
            " AND path IS NOT NULL AND path LIKE ?",
            ('%' + name,),
        ).fetchall()
    finally:
        conn.close()
    paths = [row[0] for row in rows if row[0].replace('\\', '/').split('/')[-1].lower() == name]
    return paths[:limit]


@register_job
class OrphanFileDetectorJob(RepairJob):
    job_id = 'orphan_file_detector'
    display_name = 'Orphan File Detector'
    description = 'Finds audio files not tracked in the database'
    help_text = (
        'Walks your music library folder looking for audio files (FLAC, MP3, M4A, OGG, WAV, etc.) '
        'that exist on disk but have no matching entry in the SoulSync database. Each finding '
        "also carries the file's real measured quality (format/bitrate/sample rate/bit depth), "
        'so you know what you have before deciding.\n\n'
        "Optional setting 'scan_library_folder' (off by default) also walks every folder "
        'configured under Settings → Music Library Paths (library.music_paths), not just the '
        'music library folder — catches a failed or partial import, or a file placed there '
        'outside SoulSync entirely. A no-op until at least one library path is configured '
        'there.\n\n'
        'Orphan files can appear after manual folder edits, interrupted downloads, or database '
        'issues. Each orphan is reported as a finding so you can decide whether to import it '
        'into your library or remove it.\n\n'
        'This job only scans and reports — it never moves or deletes files on its own.'
    )
    icon = 'repair-icon-orphan'
    default_enabled = True
    default_interval_hours = 24
    default_settings = {'scan_library_folder': False}
    auto_fix = False

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()

        roots = _scan_roots(context)
        if not roots:
            return result

        # DB may store paths with a different base prefix than the local filesystem
        # (e.g. DB has /mnt/musicBackup/Artist/Album/track.mp3, local disk is
        # H:\\Music\\Artist\\Album\\track.mp3).  We compare album/filename, which covers
        # mount-prefix mismatches without conflating common filenames.
        try:
            known = known_file_suffixes(context.db, ALBUM_AND_NAME)
        except Exception as e:
            logger.error("Error reading known file paths from DB: %s", e, exc_info=True)
            result.errors += 1
            return result

        # Walk every library root, keeping only the files whose path is not
        # known. the walk is most of the run, so it is what reports progress;
        # the catalogue's size stands in for the total until it ends
        expected = len(known)
        unknown = []
        for root_dir in roots:
            for root, _dirs, files in walk_library(root_dir):
                if context.check_stop() or context.wait_if_paused():
                    return result
                for fname in files:
                    if os.path.splitext(fname)[1].lower() not in AUDIO_EXTENSIONS:
                        continue
                    fpath = os.path.join(root, fname)
                    result.scanned += 1
                    if not is_tracked_path(fpath, known):
                        unknown.append(fpath)
                    if result.scanned % 1000 == 0:
                        total = max(expected, result.scanned)
                        if context.update_progress:
                            context.update_progress(result.scanned, total)
                        if context.report_progress:
                            context.report_progress(scanned=result.scanned, total=total,
                                                    phase=f'Checking {result.scanned} / {total}')
        del known
        total = result.scanned
        if context.report_progress:
            context.report_progress(
                scanned=total, total=total,
                phase=f'Checking {len(unknown)} files with an unknown path')

        # Fallback: a file tracked under a different path, by its tags or its
        # name ("NN - Title [Quality].ext" catches files with unreadable tags)
        orphan_files = []
        if unknown:
            identities = {}
            for i, fpath in enumerate(unknown):
                if context.check_stop() or (i % 100 == 0 and context.wait_if_paused()):
                    return result
                identities[fpath] = _read_identity(fpath)
            wanted = {t for title, _artists, name in identities.values() for t in (title, name) if t}
            try:
                titles, titles_clean = _known_titles(
                    context.db, wanted, {c for c in map(_strip_extras, wanted) if c})
            except Exception as e:
                logger.error("Error reading known titles from DB: %s", e, exc_info=True)
                result.errors += 1
                return result
            orphan_files = [fpath for fpath in unknown
                            if not _known_by_title(fpath, identities[fpath], titles, titles_clean)]

        # Imports can register tracks while this (possibly long) filesystem walk
        # is running. Re-read paths before raising findings from the old snapshot.
        try:
            current_suffixes = (known_file_suffixes(context.db, ALBUM_AND_NAME)
                                if orphan_files else set())
        except Exception as e:
            logger.error("Error refreshing tracked paths before orphan findings: %s", e,
                         exc_info=True)
            result.errors += 1
            return result
        orphan_files = [path for path in orphan_files
                        if not is_tracked_path(path, current_suffixes)]

        # Safety: if most files look like orphans, it's almost certainly a path
        # mismatch between the DB and filesystem (remount / Docker volume change),
        # NOT real orphans. Creating findings anyway is dangerous — a user batch-
        # applying "move to staging" / "delete" on them would relocate or wipe the
        # whole library. So we create NO findings here, the same hard skip the
        # stale-removal paths use. Fix the path mismatch and real orphans surface.
        from core.library.stale_guard import is_implausible_orphan_flood
        if is_implausible_orphan_flood(len(orphan_files), total):
            pct = (len(orphan_files) / total * 100) if total else 0
            logger.warning(
                "Mass orphan guard: %d of %d files (%.0f%%) flagged as orphans — "
                "almost certainly a DB↔filesystem path mismatch, not real orphans. "
                "Creating no findings so a batch move/delete can't wipe the library.",
                len(orphan_files), total, pct,
            )
            if context.report_progress:
                context.report_progress(
                    log_line=(f'Skipped: {len(orphan_files)} of {total} files look '
                              'orphaned — likely a DB path mismatch, not real orphans. '
                              'No findings created.'),
                    log_type='skip',
                )
            if context.update_progress:
                context.update_progress(total, total)
            logger.info("Orphan file scan: %d files scanned, mass-orphan guard tripped "
                        "(0 findings)", result.scanned)
            return result

        from core.imports.file_ops import probe_audio_quality
        from core.library2.status import quality_tier

        for fpath in orphan_files:
            if context.report_progress:
                context.report_progress(
                    log_line=f'Orphan: {os.path.basename(fpath)}',
                    log_type='skip'
                )
            try:
                stat = os.stat(fpath)
                ext = os.path.splitext(fpath)[1].lower().lstrip('.')
                quality = probe_audio_quality(fpath)
                q_format = quality.format if quality else None
                q_bitrate = quality.bitrate if quality else None
                q_sample_rate = quality.sample_rate if quality else None
                q_bit_depth = quality.bit_depth if quality else None
                tier = quality_tier(q_format, q_bitrate, q_bit_depth)
                if context.create_finding:
                    inserted = context.create_finding(
                        job_id=self.job_id,
                        finding_type='orphan_file',
                        severity='info',
                        entity_type='file',
                        entity_id=None,
                        file_path=fpath,
                        title=f'Orphan file: {os.path.basename(fpath)}',
                        description=(
                            'Audio file is not tracked in the database. '
                            f'Measured quality: {tier.replace("_", " ")}.'
                        ),
                        details={
                            'file_size': stat.st_size,
                            'format': q_format or ext,
                            'bitrate': q_bitrate,
                            'sample_rate': q_sample_rate,
                            'bit_depth': q_bit_depth,
                            'quality_tier': tier,
                            'modified': time.strftime('%Y-%m-%d %H:%M:%S',
                                                      time.localtime(stat.st_mtime)),
                            'folder': os.path.dirname(fpath),
                        }
                    )
                    if inserted:
                        result.findings_created += 1
                    else:
                        result.findings_skipped_dedup += 1
            except Exception as e:
                logger.debug("Error creating orphan finding for %s: %s", fpath, e)
                result.errors += 1

        if context.update_progress:
            context.update_progress(total, total)

        logger.info("Orphan file scan: %d files scanned, %d orphans found",
                     result.scanned, result.findings_created)
        return result

    def estimate_scope(self, context: JobContext) -> int:
        roots = _scan_roots(context)
        count = 0
        for root_dir in roots:
            for _root, _dirs, files in walk_library(root_dir):
                for fname in files:
                    if os.path.splitext(fname)[1].lower() in AUDIO_EXTENSIONS:
                        count += 1
        return count

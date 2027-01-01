"""Library Re-tag — find files whose embedded tags disagree with the catalogue.

This job existed on the legacy library and read ``albums``/``artists``/
``tracks``. Library v2 removed those tables, and its replacement engine
(``core/library2/retag.py``) came back as an interactive dialog only: no
schedule, no findings, no dry-run-then-apply. Nothing noticed tag drift on its
own any more — you had to open an album and look.

So the job returns, on top of that same engine rather than beside it. Two
things it does differently from the version it replaces:

* **Scoped.** The old scan walked the whole albums table every run, with no
  narrowing at all. That is exactly how "run this for one artist" produced
  library-wide findings that were one Fix All away from touching everything
  else, so this one honours the file allowlist
  (``supports_file_scope``/``scoped_file_subjects``).
* **Honest about hand-set fields.** lib2 keeps a per-field user override layer
  and the engine now projects it, so a title someone corrected IS the value
  that gets written. Where the catalogue wanted something else, the finding
  carries BOTH — the fix takes the hand-set value unless the user explicitly
  releases the field (``fix_action='overwrite_manual'``).

The default scan fills blank tags (``core/library2/tag_fill``, while the
fill setting allows it) and files findings for what differs. Writing every
difference requires an explicit auto_apply setting (or the legacy
dry_run=False opt-in), or the fill setting's ``update`` mode.
"""

from __future__ import annotations

import json

from core.repair_jobs import register_job
from core.library2.retag import RETAG_SOURCES
from core.repair_jobs.base import (
    JobContext, JobResult, RepairJob, close_clean_findings, drop_hand_tagged_albums, scope_findings_only,
    scoped_file_subjects, stop_or_pause,
)
from utils.logging_config import get_logger

logger = get_logger("repair_jobs.library_retag")

#: Preview batch size. The engine's own MAX_TRACKS bounds one query; this
#: bounds how much file I/O happens between two stop checks, so a cancelled
#: run stops promptly on a large library.
_BATCH = 100


def _resolve_clean(db, job_id: str, track_ids: list) -> None:
    close_clean_findings(db, job_id, 'library_retag', 'track', [f"lib2:{t}" for t in track_ids])


def _close_quiet(db, job_id: str) -> None:
    """open findings with nothing in them but a genre or year the settings leave
    alone: there is nothing to apply, so they go (#3215)"""
    from core.library2 import retag

    gone = []
    conn = db._get_connection()
    try:
        # the ones with a quiet field, without reading every finding of a big pile
        for row in conn.execute(
                "SELECT id, details_json FROM repair_findings WHERE job_id=? AND finding_type='library_retag'"
                " AND status='pending' AND details_json LIKE '%\"differs\"%'", (job_id,)):
            try:
                details = json.loads(row[1] or '{}')
            except (TypeError, ValueError):
                continue
            if details.get('diff') and retag.quiet_fields(details) and not retag.without_quiet(details):
                gone.append(row[0])
        for start in range(0, len(gone), 500):
            some = gone[start:start + 500]
            conn.execute("UPDATE repair_findings SET status='resolved', user_action='obsolete',"
                         " resolved_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP"
                         f" WHERE status='pending' AND id IN ({','.join('?' for _ in some)})", some)
            conn.commit()
    finally:
        conn.close()
    if gone:
        logger.info("[Library Re-tag] closed %d findings with nothing to write in them", len(gone))


def judged_files(subjects) -> dict:
    """{album_id: {file ids}} of a chunk's subjects: the files the chunk
    judges, for AlbumChanges.checked to tell its own writes from a file
    added or removed meanwhile"""
    out: dict = {}
    for subject in subjects or ():
        album_id, file_id = subject.get('album_id'), subject.get('file_id')
        if album_id is None or file_id is None:
            continue
        try:
            out.setdefault(int(album_id), set()).add(int(file_id))
        except (TypeError, ValueError):
            continue
    return out


def _describe(entry: dict, manual_fields: list) -> str:
    changed = [d.get("field") for d in entry.get("diff") or [] if d.get("field")]
    head = (f"{len(changed)} tag field(s) differ from the library: "
            f"{', '.join(changed[:6])}")
    if len(changed) > 6:
        head += f" and {len(changed) - 6} more"
    if manual_fields:
        head += (f". {', '.join(manual_fields)} was set by hand — applying keeps "
                 "your value unless you choose to overwrite it")
    return head + "."


@register_job
class LibraryRetagJob(RepairJob):
    job_id = "library_retag"
    display_name = "Library Re-tag"
    description = "Writes SoulSync's info into your files: finds files whose tags are behind the library"
    help_text = (
        "Direction: SoulSync's info goes into your files. Use File Tags goes the other "
        "way (your files' tags into SoulSync); only one of the two can fix itself.\n\n"
        "Compares the tags written in each audio file against what the Library "
        "holds for that track, and reports every field that differs.\n\n"
        "A tag that is blank in the file and known to the library is filled on its own "
        "while Fill empty tags automatically (Settings > Library > Post-Processing) allows "
        "it, which it does by default whenever post-processing writes tags. Every fill is "
        "listed on the Tools page under Filled tags and can be undone, one file or one run "
        "at a time. What differs from the library is filed as a finding, unless that "
        "setting is Fill and update. Auto apply writes every difference on each run of "
        "this job. Applying a finding writes the library's values "
        "into the file — the same engine the Re-tag dialog uses, so the preview "
        "and the finding agree.\n\n"
        "Full depth refreshes the provider metadata in the catalogue first. "
        "Hand-tagged files are excluded. "
        "A field you edited by hand wins by default. Where the catalogue wanted "
        "something else, the finding shows both values, and you can release that "
        "field deliberately. Fill missing keeps existing file values. Cover art "
        "can be replaced, filled only when absent, or skipped; lyrics fetch uses "
        "LRClib and existing sidecars. Full depth updates catalogue provider metadata "
        "even when the run only creates findings. Source selects that provider's own IDs.\n\n"
        "A genre or a year in the file that differs from the library's is not filed as "
        "something to fix unless Flag genre differences or Flag year differences is on: "
        "the file is as often right as the catalogue. A blank tag is always filed. "
        "Fix All only fills blank tags. It never replaces a tag a file already has; "
        "replacing is done on the finding itself, where both values are shown."
    )
    icon = "repair-icon-retag"
    default_enabled = False
    default_interval_hours = 168
    default_settings = {'depth': 'light', 'mode': 'overwrite', 'cover_art': 'fill_missing',
                        'lyrics': 'skip', 'source': 'auto', 'auto_apply': False,
                        # a genre or a year that differs from the library's is
                        # shown, and only filed as something to fix when asked
                        'flag_genre_differences': False, 'flag_year_differences': False}
    setting_options = {'depth': ['light', 'full'], 'mode': ['overwrite', 'fill_missing'],
                       'cover_art': ['replace', 'fill_missing', 'skip'], 'lyrics': ['fetch', 'skip'],
                       'source': list(RETAG_SOURCES)}
    auto_fix = False
    retired_settings = ('dry_run',)   # 3.6.1's switch; auto_apply answers it now
    supports_file_scope = True
    # Moves/rewrites real library files, so a LIVE run is refused when the
    # preflight says this process cannot see the library (upstream 36f13cdd8).
    writes_library_files = True

    def _subjects(self, context: JobContext) -> list:
        from core.library2.maintenance_subjects import active_file_subjects

        # hand-tagged: the user typed this release, retagging from a service
        # would overwrite it with the studio album
        # one hand-tagged file locks its album, as in 3.6.1: retagging the
        # rest from the service would split the release around it
        everything = active_file_subjects(context.db, context.config_manager)
        return drop_hand_tagged_albums(
            context, scoped_file_subjects(context, everything), everything)

    def estimate_scope(self, context: JobContext) -> int:
        try:
            return len(self._subjects(context))
        except Exception:  # noqa: BLE001 - an estimate is never worth failing on
            return 0

    def _subject_chunks(self, context: JobContext, on_plan=None):
        """``_subjects`` one chunk of whole albums at a time
        (``active_file_subject_chunks``): the hand-tagged album rule is per
        album, so every file gets the verdict the single read gave it."""
        from core.library2 import maintenance_subjects
        from core.repair_jobs.base import get_scope_file_paths

        allowed = get_scope_file_paths(context)
        if allowed is not None and not allowed:
            yield []
            return
        for everything in maintenance_subjects.active_file_subject_chunks(
                context.db, context.config_manager, allowed_paths=allowed, on_plan=on_plan,
                changes=getattr(context, 'album_changes', None)):
            # the chunk's albums, for the run to remember as judged once the
            # chunk is done (scan)
            self._chunk_albums = {s.get('album_id') for s in everything}
            subjects = drop_hand_tagged_albums(
                context, scoped_file_subjects(context, everything), everything)
            # the files the chunk judges: an album whose files are still these
            # once the chunk is done is remembered as it is then, with this
            # run's own writes (AlbumChanges.checked)
            self._chunk_files = judged_files(subjects)
            yield subjects

    def scan(self, context: JobContext) -> JobResult:
        # every file's stored path is resolved to disk: the root it maps to
        # is remembered for the run (library2.paths.remembered_roots)
        from core.library2.paths import remembered_roots
        with remembered_roots():
            return self._scan(context)

    def _scan(self, context: JobContext) -> JobResult:
        from core.library2 import retag

        result = JobResult()
        settings = context.config_manager.get('repair.jobs.library_retag.settings', {}) or {}
        try:
            options = retag.retag_options(settings)
        except ValueError as exc:
            logger.warning('Invalid Library Re-tag settings: %s', exc)
            result.errors += 1
            return result
        depth = options['depth']

        # what SoulSync may write on its own (Settings > Library): blanks, or
        # blanks and differences. one batch id for the run, so the run can be
        # listed and undone as one
        from core.library2 import tag_fill
        fill = tag_fill.fill_mode(context.config_manager)
        if scope_findings_only(context):
            # a repair's follow-up: every difference is a finding to apply
            fill = 'off'
            options['auto_apply'] = False
        batch_id = tag_fill.now_batch('job')
        try:
            _close_quiet(context.db, self.job_id)
        except Exception as exc:  # noqa: BLE001 - they are left where they were
            logger.debug("[Library Re-tag] quiet findings not closed: %s", exc)

        # the plan counts files; a track's sibling files make that a little
        # more than the tracks compared. a single read counts as it goes
        progress = {"done": 0, "total": 0, "planned": False}

        def planned(files):
            if files is not None:
                progress.update(total=files, planned=True)

        parts = self._subject_chunks(context, on_plan=planned)
        # a whole pass of a 1.2M-file library takes days: each chunk's albums
        # are remembered as judged when the chunk is done, so a restart or a
        # stop goes on from the next chunk instead of from the first
        changes = getattr(context, 'album_changes', None)
        first = True
        while True:
            try:
                subjects = next(parts)
            except StopIteration:
                break
            except Exception as exc:  # noqa: BLE001
                logger.warning("[Library Re-tag] subject enumeration failed: %s", exc)
                result.errors += 1
                return result
            if not first and stop_or_pause(context):
                return result
            if self._scan_chunk(context, subjects, result, options, depth, fill,
                                batch_id, progress, first=first):
                return result
            if changes is not None:
                changes.checked(getattr(self, '_chunk_albums', None) or (),
                                judged_files=getattr(self, '_chunk_files', None))
            first = False
        return result

    def _scan_chunk(self, context: JobContext, subjects: list, result: JobResult, options: dict,
                    depth: str, fill: str, batch_id: str, progress: dict, *,
                    first: bool) -> bool:
        """Compare one chunk's files; True when the run was stopped."""
        from core.library2 import retag, tag_fill

        by_track = {}
        for subject in subjects:
            if subject.get('track_id'):
                by_track.setdefault(int(subject['track_id']), []).append(subject)
        track_ids = list(by_track)
        total = len(track_ids)
        if not progress["planned"]:
            progress["total"] += total
        if depth == 'full':
            if context.report_progress:
                context.report_progress(phase='Refreshing provider metadata before preview...',
                                        total=progress["total"])
            refreshed = retag.refresh_metadata(context.db, track_ids,
                                               config_manager=context.config_manager,
                                               check_stop=context.check_stop, source=options['source'])
            result.errors += len(refreshed['errors'])
            if refreshed.get('refreshed') and context.report_change:
                # One follow-up per release, not one per track of the scope.
                for album_id in sorted({int(files[0]['album_id']) for files in by_track.values()}):
                    context.report_change(finding_type='library_retag', action='refreshed_catalogue',
                        entity_type='album', entity_id=f'lib2:{album_id}',
                        details={'enrichment_depth': 'full'})
        if first or depth == 'full':
            if first and context.update_progress:
                context.update_progress(0, progress["total"])
            if context.report_progress:
                context.report_progress(
                    phase=f"Comparing tags for {progress['total']} files...", total=progress["total"])

        for start in range(0, total, _BATCH):
            if context.check_stop():
                return True
            if context.wait_if_paused():
                return True
            batch = track_ids[start:start + _BATCH]
            conn = context.db._get_connection()
            try:
                contexts = retag.track_contexts(conn, batch, lyrics=options['lyrics'] == 'fetch')
            finally:
                conn.close()
            clean = []
            for row in contexts:
                files = by_track[row['id']]
                row.update(file_id=files[0].get('file_id'), file_path=files[0]['path'],
                           sibling_files=[{'id': f.get('file_id'), 'path': f['path']} for f in files[1:]])
            for entry in retag.tag_preview(contexts, options=options, on_observation=lambda fid, tags: retag._persist_file_tags(context.db, fid, tags, context.config_manager, self.job_id)):
                progress["done"] += 1
                result.scanned += 1
                files = by_track.get(int(entry.get('track_id') or 0)) or [{}]
                subject = files[0]
                if entry.get("error"):
                    # A finding promises a fix. Nothing can be written to a file
                    # that cannot be read, so raising one would create a row
                    # whose button could only ever fail.
                    logger.debug("[Library Re-tag] %s: %s",
                                 entry.get("file_path"), entry["error"])
                    result.errors += 1
                    continue
                if not entry.get("has_changes") and not entry.get('refiled'):
                    clean.append(int(entry['track_id']))
                    continue
                diff = entry.get("diff") or []
                manual_fields = [d.get("field") for d in diff if d.get("manual")]
                artist = subject.get("artist_name") or "Unknown"
                title = entry.get("title") or subject.get("title") or "Unknown"
                if fill != 'off' and not options['auto_apply']:
                    entry = self._fill(context, entry, files, fill, batch_id, options, result)
                    if not entry.get('has_changes') and not entry.get('refiled'):
                        clean.append(int(entry['track_id']))
                        continue
                    diff = entry.get("diff") or []
                    manual_fields = [d.get("field") for d in diff if d.get("manual")]
                # an album artist "fill missing" may not replace: a finding in
                # that mode too, whatever is written on its own
                refiled = entry.get('refiled') or []
                if options['auto_apply'] and entry.get('has_changes'):
                    # a year or genre the settings leave alone is not written
                    # here either, as for an applied finding (#2955)
                    write_options = options
                    loud = retag.stored_diff_options({'diff': diff, 'validation': entry.get('validation')})
                    if loud is not None:
                        write_options = {**options, 'fields': loud['fields']}
                        if not loud['fields'] and not refiled:
                            clean.append(int(entry['track_id']))
                            continue
                    stats = {} if not write_options.get('fields', True) else retag.write_tags(
                        context.db, [entry['track_id']], options=write_options,
                        protect_hand_tagged=True, file_ids=[f['file_id'] for f in files if f.get('file_id')],
                        lyrics_value=entry.get('lyrics_value'), record_changes=True)
                    result.errors += stats.get('failed', 0)
                    if not stats.get('failed'):
                        result.auto_fixed += stats.get('written', 0)
                        try:
                            # kept like any automatic write: listed, and undone
                            tag_fill.record_job_changes(context.db, stats.get('changes') or [],
                                batch_id=batch_id, mode='apply', track_id=entry['track_id'],
                                album_id=entry.get('album_id'))
                        except Exception as exc:  # noqa: BLE001 - the write stands
                            logger.debug("[Library Re-tag] recording an applied write failed: %s", exc)
                        if stats.get('written') and context.report_change:
                            context.report_change(finding_type='library_retag', action='applied_tags',
                                entity_type='track', entity_id=f"lib2:{entry['track_id']}",
                                file_path=entry.get('file_path'), details={'file_ids': [f.get('file_id') for f in files]})
                        if not refiled:
                            continue
                        entry = {**entry, 'diff': []}
                if not context.create_finding:
                    continue
                # a genre or year the settings leave alone is not filed, alone or
                # beside something else: applying it would write nothing (#3215)
                if retag.quiet_fields(entry):
                    diff = retag.without_quiet({**entry, 'diff': diff})
                    if not diff and not refiled:
                        clean.append(int(entry['track_id']))
                        continue
                    entry = {**entry, 'diff': diff}
                    manual_fields = [d.get("field") for d in diff if d.get("manual")]
                shown = options
                if refiled:
                    shown = retag.refiled_options(options, entry)
                    entry = {**entry, 'diff': [*entry['diff'], *({**d, 'changed': True} for d in refiled)]}
                    diff = entry['diff']
                    manual_fields = [d.get("field") for d in diff if d.get("manual")]
                try:
                    inserted = context.create_finding(
                        job_id=self.job_id,
                        finding_type="library_retag",
                        severity="info",
                        entity_type="track",
                        entity_id=f"lib2:{entry['track_id']}",
                        file_path=entry.get("file_path"),
                        title=f"Tags out of date: {artist} - {title}",
                        description=_describe(entry, manual_fields),
                        details={
                            "track_id": entry["track_id"],
                            "enrichment_depth": depth,
                            "retag_options": shown,
                            "file_ids": [f['file_id'] for f in files if f.get('file_id')],
                            "lyrics_value": entry.get('lyrics_value'),
                            "title": title,
                            "artist": artist,
                            "album": entry.get("album_title"),
                            "diff": diff,
                            "validation": entry.get('validation'),
                            "has_manual_conflict": bool(entry.get("has_manual_conflict")),
                            "manual_fields": manual_fields,
                        },
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.debug("[Library Re-tag] create finding failed for %s: %s",
                                 entry.get("track_id"), exc)
                    result.errors += 1
                    continue
                if inserted:
                    result.findings_created += 1
                else:
                    result.findings_skipped_dedup += 1
            _resolve_clean(context.db, self.job_id, clean)
            if context.update_progress:
                context.update_progress(progress["done"], max(progress["total"], progress["done"]))
        return False

    def _fill(self, context: JobContext, entry: dict, files: list, fill: str, batch_id: str,
              options: dict, result: JobResult) -> dict:
        """Fill what the library knows into this track's files, then compare
        again: what is left is the finding. A file the fill leaves alone (hand
        tagged, locked, in a download folder, read-only) is filed as before."""
        from core.library2 import retag, tag_fill

        filled = []
        for f in files:
            if not f.get('file_id'):
                continue
            outcome = tag_fill.fill_file(context.db, f['file_id'], mode=fill,
                                         config=context.config_manager, batch_id=batch_id, source='job')
            if outcome.get('written') or outcome.get('cover'):
                filled.append(f)
        if not filled:
            return entry
        result.auto_fixed += len(filled)
        if context.report_change:
            context.report_change(finding_type='library_retag', action='filled_tags',
                entity_type='track', entity_id=f"lib2:{entry['track_id']}",
                file_path=entry.get('file_path'), details={'file_ids': [f.get('file_id') for f in filled]})
        from core.library2.status import _coerce_tags
        conn = context.db._get_connection()
        try:
            again = retag.track_contexts(conn, [int(entry['track_id'])], lyrics=options['lyrics'] == 'fetch')
            # the fill re-read the file; the finding carries that check
            row = conn.execute('SELECT tags_json FROM lib2_track_files WHERE id=?',
                               (files[0].get('file_id'),)).fetchone() if files[0].get('file_id') else None
        finally:
            conn.close()
        for item in again:
            item.update(file_id=files[0].get('file_id'), file_path=files[0]['path'],
                        sibling_files=[{'id': f.get('file_id'), 'path': f['path']} for f in files[1:]])
        compared = retag.tag_preview(again, options=options)
        if not compared or compared[0].get('error'):
            return entry
        validation = _coerce_tags(row[0] if row else None).get('_validation') or entry.get('validation')
        return {**compared[0], 'validation': validation}

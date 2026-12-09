"""A torrent or usenet release grabbed straight from search.

one download on these is a whole release, so the basic search can't pin a
file the way it does for soulseek (pinned_batch.RELEASE_LEVEL_SOURCES). they
went down the old direct route: dispatched, a matched context registered, and
nothing else. nothing imported them: the status sweep only picks up soulseek
and the streaming sources, the usenet monitor only imports grabs bound to an
acquisition request, and the torrent plugin only collects the audio files. the
release finished in the client and stayed there.

now the dispatched release is adopted into a one-task batch, so it shows on
the Downloads page, the monitor sees it finish, and post-processing imports
it:

- ``whole``: a plain pick (or an album-scoped Library v2 grab) imports every
  audio file of the release. a plain pick lands as-is, exactly like a soulseek
  as-is pick (the simple download path: its album folder, missing tags filled
  in). an album grab holds each file to the album track it is and imports it
  through the full pipeline; a file that names none of the album's tracks is
  left out, never filed under a wrong track.
- ``requested``: a track-scoped Library v2 grab keeps the requested-track
  import post-processing already does for release tasks.

the release is dispatched inside the request, under the searching profile's
candidate binding, and only then adopted: the background dispatch runs as the
admin profile and would refuse a member's candidate token.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.runtime_state import (
    download_batches,
    download_tasks,
    matched_context_lock,
    matched_downloads_context,
    tasks_lock,
)
from utils.logging_config import get_logger

logger = get_logger("downloads.release_pick")

# one download is a whole release on these (lidarr is its own handoff)
RELEASE_PICK_SOURCES = frozenset({'torrent', 'usenet'})
RELEASE_PICK_KEY = '_release_pick'

MODE_WHOLE = 'whole'
MODE_REQUESTED = 'requested'


def is_release_pick_source(username: Any) -> bool:
    return str(username or '').lower() in RELEASE_PICK_SOURCES


def release_display_name(filename: Any) -> str:
    """the release title the browser saw: candidate filenames are
    ``<token>||<release title>``"""
    text = str(filename or '')
    return text.split('||', 1)[1] if '||' in text else os.path.basename(text.replace('\\', '/'))


def release_pick_plan(lib2_ctx: Optional[Dict[str, Any]], *, album_tracks=None, album_name: str = '',
                      release_artist: str = '', release_album: str = '',
                      skip_checks=None) -> Dict[str, Any]:
    """what the import of this release should do, stored on its context"""
    track_scoped = (lib2_ctx or {}).get('track_id') is not None
    return {
        'mode': MODE_REQUESTED if track_scoped else MODE_WHOLE,
        'album_name': album_name or '',
        'release_artist': release_artist or '',
        'release_album': release_album or album_name or '',
        'lib2_album_tracks': [] if track_scoped else list(album_tracks or []),
        'lib2_album': None if track_scoped else (dict(lib2_ctx) if lib2_ctx else None),
        'skip_checks': list(skip_checks or []),
    }


def adopt_release_grab(*, download_id: str, username: str, filename: str, size: int,
                       context: Dict[str, Any], profile_id: Any, start_monitoring: Callable[[str], None],
                       library_owner_id: Any = None, name: str = '') -> Tuple[str, str]:
    """put an already dispatched release in a one-task batch the monitor
    watches. returns (batch_id, task_id). the context must be registered
    under the legacy key already; it gains the task and batch ids here."""
    from core.downloads import pinned_batch

    display = name or release_display_name(filename)
    candidate = {'username': username, 'filename': filename, 'size': size or 0,
                 'title': display, 'artist': '', 'album': ''}
    track_info = dict(context.get('track_info') or {})
    track_info.setdefault('name', display)
    kwargs = {} if library_owner_id is None else {'library_owner_id': library_owner_id}
    batch_id, task_ids = pinned_batch.create_pinned_batch(
        [pinned_batch.PinnedFile(candidate=candidate, track_info=track_info)],
        name=display, profile_id=profile_id, **kwargs)
    task_id = task_ids[0]
    now = time.time()
    with tasks_lock:
        task = download_tasks.get(task_id)
        if task is not None:
            # already handed to the client: the monitor takes it from here
            task.update({
                'status': 'downloading',
                'download_id': download_id,
                'username': username,
                'filename': filename,
                'status_change_time': now,
                'download_start_time': now,
            })
        batch = download_batches.get(batch_id)
        if batch is not None:
            batch['release_pick'] = True
    context['task_id'] = task_id
    context['batch_id'] = batch_id
    start_monitoring(batch_id)
    logger.info("[Release pick] %s release %r adopted as batch %s", username, display, batch_id[:8])
    return batch_id, task_id


def _file_data(item, *, username: str, plan: Dict[str, Any]) -> Dict[str, Any]:
    stem = Path(item.path).stem
    return {
        'username': username,
        'filename': os.path.basename(item.path),
        'size': _size(item.path),
        'title': item.title or stem,
        'artist': item.artist or plan.get('release_artist') or '',
        'album': item.album or plan.get('release_album') or '',
        'track_number': item.track_number or 0,
        'disc_number': item.disc_number or 0,
        'duration': int(item.duration_ms or 0),
        'quality': Path(item.path).suffix.lstrip('.').upper(),
        'skip_acoustid': 'acoustid' in (plan.get('skip_checks') or []),
    }


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def file_context(parent: Dict[str, Any], item, plan: Dict[str, Any], *, username: str) -> Optional[Dict[str, Any]]:
    """the import context for one audio file of the release, or None when an
    album grab's file names none of the album's tracks"""
    from core.downloads.pinned_batch import simple_track_info

    data = _file_data(item, username=username, plan=plan)
    pipeline_fields: Dict[str, Any] = {}
    file_ctx = None
    album_tracks = plan.get('lib2_album_tracks') or []
    if album_tracks:
        from core.library2.grab_context import build_lib2_import_pipeline_fields, match_album_grab_file
        file_ctx = match_album_grab_file(album_tracks, data)
        if file_ctx is None:
            return None
        pipeline_fields = build_lib2_import_pipeline_fields(data, file_ctx, album_name=plan.get('album_name'))
    simple = pipeline_fields.get('is_simple_download', True)
    ctx: Dict[str, Any] = {
        'search_result': {
            'username': username,
            'filename': data['filename'],
            'size': data['size'],
            'title': data['title'] or 'Unknown',
            'artist': data['artist'] or 'Unknown',
            'album': data['album'],
            'quality': data['quality'] or 'Unknown',
            'is_simple_download': simple,
            **pipeline_fields.get('clean_search', {}),
        },
        'artist': pipeline_fields.get('artist'),
        'album': pipeline_fields.get('album'),
        'track_info': pipeline_fields.get('track_info') or simple_track_info(data, album_name=data['album']),
        '_skip_quarantine_check': plan.get('skip_checks') or None,
        'lib2_entity': file_ctx,
        '_download_username': username,
        '_release_pick_file': True,
    }
    for key in ('profile_id', 'library_owner_id', 'batch_id'):
        if parent.get(key) is not None:
            # batch_id, never task_id: the batch's one scan and its wishlist
            # settling cover every file, and only the release's task reports
            ctx[key] = parent[key]
    return ctx


@dataclass
class WholeReleaseResult:
    total: int = 0
    imported: int = 0
    kept: int = 0
    left_out: List[Tuple[str, str]] = field(default_factory=list)   # not part of the album
    failed: List[Tuple[str, str]] = field(default_factory=list)     # (file, why)

    @property
    def ok(self) -> bool:
        return (self.imported + self.kept) > 0

    @property
    def complete(self) -> bool:
        return not self.failed

    def summary(self) -> str:
        parts = []
        if self.imported:
            parts.append(f"imported {self.imported} of {self.total}")
        if self.kept:
            parts.append(f"{self.kept} already in your library")
        if self.left_out:
            parts.append(f"{len(self.left_out)} not on the album")
        if self.failed:
            first = self.failed[0]
            more = f" (+{len(self.failed) - 1} more)" if len(self.failed) > 1 else ""
            parts.append(f"{len(self.failed)} not imported: {first[0]}: {first[1]}{more}")
        return '; '.join(parts) or 'no audio files'


def _failure_reason(ctx: Dict[str, Any]) -> str:
    if ctx.get('_quarantine_reject_reason'):
        return str(ctx['_quarantine_reject_reason'])
    if ctx.get('_quarantine_entry_id'):
        return 'sent to quarantine'
    return ctx.get('_import_error') or 'the import did not take it'


def import_whole_release(context_key: str, context: Dict[str, Any], audio_files: List[str], transfer_dir: str, *,
                         process_file: Callable, copy_file: Callable, read_file: Optional[Callable] = None
                         ) -> WholeReleaseResult:
    """import every audio file of a grabbed release; each file is its own
    import (the original stays in the client for seeding)"""
    if read_file is None:
        from core.downloads.release_import import read_release_file as read_file
    plan = context.get(RELEASE_PICK_KEY) or {}
    username = (context.get('search_result') or {}).get('username') or context.get('_download_username') or ''
    result = WholeReleaseResult()
    seen = set()
    paths = []
    for path in audio_files:
        real = os.path.normcase(os.path.realpath(str(path)))
        if real not in seen:
            seen.add(real)
            paths.append(str(path))
    paths.sort(key=lambda p: Path(p).name.casefold())
    result.total = len(paths)
    for index, path in enumerate(paths):
        name = os.path.basename(path)
        if not os.path.isfile(path):
            result.failed.append((name, 'the file was gone from the client'))
            continue
        try:
            item = read_file(path)
        except Exception as exc:  # noqa: BLE001 - one unreadable file never stops the rest
            result.failed.append((name, f"couldn't read it: {exc}"))
            continue
        ctx = file_context(context, item, plan, username=username)
        if ctx is None:
            result.left_out.append((name, 'names none of the album tracks'))
            continue
        copy = copy_file(path, transfer_dir)
        if not copy:
            result.failed.append((name, "couldn't copy it out of the client's folder"))
            continue
        key = f"{context_key}::release-file:{index}"
        with matched_context_lock:
            matched_downloads_context[key] = ctx
        try:
            process_file(key, ctx, copy)
        except Exception as exc:  # noqa: BLE001 - recorded as this file's failure
            ctx['_import_error'] = str(exc)
            logger.warning("[Release pick] Import of %s failed: %s", name, exc)
        finally:
            with matched_context_lock:
                matched_downloads_context.pop(key, None)
            published = ctx.get('_final_processed_path') or ctx.get('_final_path')
            took_copy = (ctx.get('_pipeline_import_succeeded') and published
                         and os.path.normcase(os.path.realpath(copy)) == os.path.normcase(os.path.realpath(published)))
            from core.downloads.atomic_album_publish import discard_unused_copy, drop_release_copy_folder
            if os.path.exists(copy) and not took_copy:
                # the staging rules: only a copy soulsync made, and only
                # while the client still has the original
                discard_unused_copy(copy, original=path)
            else:
                # moved into the library: its emptied staging folder goes
                drop_release_copy_folder(copy)
        if ctx.get('_kept_existing_library_file'):
            result.kept += 1
        elif ctx.get('_pipeline_import_succeeded'):
            result.imported += 1
        else:
            result.failed.append((name, _failure_reason(ctx)))
    logger.info("[Release pick] %s: %s", context_key, result.summary())
    return result

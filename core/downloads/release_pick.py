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
it, once (``_release_pick_done`` keeps the monitor and the status fallback
from running a settled release again):

- ``whole``: a plain pick (or an album-scoped Library v2 grab) imports the
  audio files of the release.
  - a plain pick lands as-is, like a soulseek as-is pick (the simple download
    path), but under ``<artist>/<album>``, never loose at the library root:
    the files are grouped per album (tag, else folder) and each album takes
    its own artist, so a discography or a mixed release lands as its albums.
    a release too big for that (MAX_AS_IS_FILES) is refused with a note to
    grab it as an album instead.
  - an album grab holds each file to the album track it is (the disc breaks
    ties) and imports it through the full pipeline. files from another album
    of the release, files that name none of its tracks and second copies of
    a track (a FLAC+MP3 release keeps the FLAC) are left out, never filed
    under a wrong track.
  - a CUE-split image (one audio file of a whole disc plus a .cue sheet) is
    skipped with the reason: imported whole it would be one hour-long track.
- ``requested``: a track-scoped Library v2 grab keeps the requested-track
  import post-processing already does for release tasks.

the files are COPIED into the library's hidden staging folder and imported
from there; the originals keep seeding. a hardlink would save the space but
the import writes tags into its file in place, which on a hardlink rewrites
the seeding file and breaks the torrent. free space is checked first, and the
release is claimed (``is_claimed``) while it imports so the seeding sweep
never removes its data mid-copy.

the release is dispatched inside the request, under the searching profile's
candidate binding, and only then adopted: the background dispatch runs as the
admin profile and would refuse a member's candidate token.
"""

from __future__ import annotations

import os
import re
import shutil
import threading
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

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
DONE_KEY = '_release_pick_done'

MODE_WHOLE = 'whole'
MODE_REQUESTED = 'requested'

# an as-is pick bigger than this is a collection, not an album: it's refused
# with a note instead of filing hundreds of files by guesswork
MAX_AS_IS_FILES = 300
# room left free on the library's drive after the copies
FREE_SPACE_MARGIN = 256 * 1024 * 1024

_LOSSLESS = {'.flac', '.wav', '.aiff', '.aif', '.ape', '.wv', '.dsf', '.dff', '.alac'}
_LEADING_NUMBER = re.compile(r'^\s*(?:\d{1,2}[-.]?)?\d{1,3}\s*(?:[-._)]\s*|\s+)')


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
                '_release_pick': True,
            })
        batch = download_batches.get(batch_id)
        if batch is not None:
            batch['release_pick'] = True
    context['task_id'] = task_id
    context['batch_id'] = batch_id
    start_monitoring(batch_id)
    logger.info("[Release pick] %s release %r adopted as batch %s", username, display, batch_id[:8])
    return batch_id, task_id


# ---------------------------------------------------------------------------
# the seeding claim
# ---------------------------------------------------------------------------

_claims: set = set()
_claims_lock = threading.Lock()


@contextmanager
def claim_release(key: Optional[str]) -> Iterator[None]:
    """hold a release (its torrent hash) while it imports; the seeding sweep
    leaves a claimed torrent alone until the claim is let go"""
    if not key:
        yield
        return
    with _claims_lock:
        _claims.add(str(key))
    try:
        yield
    finally:
        with _claims_lock:
            _claims.discard(str(key))


def is_claimed(key: Any) -> bool:
    with _claims_lock:
        return str(key) in _claims


def torrent_hash_for(orchestrator: Any, download_id: Any) -> Optional[str]:
    try:
        plugin = orchestrator.client('torrent') if orchestrator is not None else None
        row = (getattr(plugin, 'active_downloads', None) or {}).get(download_id) or {}
        return row.get('torrent_hash') or None
    except Exception:  # noqa: BLE001 - no claim is the old behaviour
        return None


# ---------------------------------------------------------------------------
# planning the import: which file goes where, and why the rest don't
# ---------------------------------------------------------------------------

def _text(value: Any) -> str:
    return "".join(c.casefold() for c in str(value or "") if c.isalnum())


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def clean_title(item) -> str:
    """the file's title; an untagged file's name loses its track number"""
    title = item.title or Path(item.path).stem
    if not getattr(item, 'tagged', False):
        stripped = _LEADING_NUMBER.sub('', title, count=1).strip()
        title = stripped or title
    return title


def _is_cue_image(path: str) -> bool:
    """one audio file of a whole disc with its .cue sheet next to it"""
    p = Path(path)
    if p.with_suffix('.cue').exists() or Path(str(p) + '.cue').exists():
        return True
    try:
        siblings = list(p.parent.iterdir())
    except OSError:
        return False
    cues = [s for s in siblings if s.suffix.lower() == '.cue']
    if not cues:
        return False
    for cue in cues:
        try:
            if p.name.casefold() in cue.read_text(errors='ignore').casefold():
                return True
        except OSError:
            continue
    return False


def _album_key(item, root: Optional[Path]) -> str:
    if getattr(item, 'tagged', False) and item.album:
        return item.album
    parent = Path(item.path).parent
    if root is not None and parent != root:
        return parent.name
    return ''


def _rank(path: str) -> Tuple[int, int]:
    """lossless first, then the bigger file"""
    return (0 if Path(path).suffix.lower() in _LOSSLESS else 1, -_size(path))


@dataclass
class PlannedFile:
    item: Any
    data: Dict[str, Any]
    lib2_track: Optional[Dict[str, Any]] = None


@dataclass
class WholeReleaseResult:
    total: int = 0
    imported: int = 0
    kept: int = 0
    left_out: List[Tuple[str, str]] = field(default_factory=list)   # by design, not failures
    failed: List[Tuple[str, str]] = field(default_factory=list)     # (file, why)

    @property
    def ok(self) -> bool:
        return (self.imported + self.kept) > 0

    @property
    def complete(self) -> bool:
        return not self.failed

    @property
    def partial(self) -> bool:
        return self.ok and bool(self.failed)

    def summary(self) -> str:
        parts = []
        if self.imported:
            parts.append(f"imported {self.imported} of {self.total}")
        if self.kept:
            parts.append(f"{self.kept} already in your library")
        if self.left_out:
            first = self.left_out[0]
            more = f" (+{len(self.left_out) - 1} more)" if len(self.left_out) > 1 else ""
            parts.append(f"{len(self.left_out)} left out: {first[0]}: {first[1]}{more}")
        if self.failed:
            first = self.failed[0]
            more = f" (+{len(self.failed) - 1} more)" if len(self.failed) > 1 else ""
            parts.append(f"{len(self.failed)} not imported: {first[0]}: {first[1]}{more}")
        return '; '.join(parts) or 'no audio files'


def _release_root(paths: List[str]) -> Optional[Path]:
    try:
        return Path(os.path.commonpath([str(Path(p).parent) for p in paths])) if paths else None
    except ValueError:
        return None


def plan_files(context: Dict[str, Any], items: List[Any], *, username: str,
               result: WholeReleaseResult) -> List[PlannedFile]:
    """decide each file's place before anything is copied"""
    plan = context.get(RELEASE_PICK_KEY) or {}
    skip_acoustid = 'acoustid' in (plan.get('skip_checks') or [])
    root = _release_root([item.path for item in items])

    def data_for(item, artist, album):
        return {
            'username': username,
            'filename': os.path.basename(item.path),
            'size': _size(item.path),
            'title': clean_title(item),
            'artist': artist or '',
            'album': album or '',
            'track_number': item.track_number or 0,
            'disc_number': item.disc_number or 0,
            'duration': int(item.duration_ms or 0),
            'quality': Path(item.path).suffix.lstrip('.').upper(),
            'skip_acoustid': skip_acoustid,
        }

    album_tracks = plan.get('lib2_album_tracks') or []
    if album_tracks:
        from core.library2.grab_context import match_album_grab_file
        album_name = plan.get('album_name') or album_tracks[0].get('album_name') or ''
        by_track: Dict[Any, List[PlannedFile]] = {}
        for item in items:
            name = os.path.basename(item.path)
            # a discography: another album's file never maps onto this one
            if getattr(item, 'tagged', False) and item.album and album_name \
                    and _text(item.album) != _text(album_name):
                result.left_out.append((name, f"from another album ({item.album})"))
                continue
            parent = Path(item.path).parent
            if not (getattr(item, 'tagged', False) and item.album) and root is not None \
                    and parent != root and album_name and _text(album_name) not in _text(parent.name):
                result.left_out.append((name, f"in another folder ({parent.name})"))
                continue
            data = data_for(item, item.artist or plan.get('release_artist'), album_name)
            candidates = album_tracks
            if item.disc_number and any(t.get('disc_number') for t in album_tracks):
                candidates = [t for t in album_tracks
                              if int(t.get('disc_number') or 1) == int(item.disc_number)] or album_tracks
            track = match_album_grab_file(candidates, data)
            if track is None:
                result.left_out.append((name, 'names none of the album tracks'))
                continue
            key = track.get('track_id') if track.get('track_id') is not None else id(track)
            by_track.setdefault(key, []).append(PlannedFile(item, data, track))
        planned = []
        for files in by_track.values():
            files.sort(key=lambda f: _rank(f.item.path))
            planned.append(files[0])
            for extra in files[1:]:
                result.left_out.append((os.path.basename(extra.item.path),
                                        f"another copy of {files[0].lib2_track.get('track_title')} "
                                        f"(took {os.path.basename(files[0].item.path)})"))
        planned.sort(key=lambda f: Path(f.item.path).name.casefold())
        return planned

    # a plain as-is pick: each album of the release under its own artist
    if len(items) > MAX_AS_IS_FILES:
        for item in items:
            result.failed.append((os.path.basename(item.path),
                                  f"too big for an as-is pick ({len(items)} songs): grab it for an "
                                  "album in your library, or import it from the Import page"))
        return []
    # an untagged file at the release's top is the release's own album, so it
    # joins the tagged files of that album (and takes their artist)
    groups: Dict[str, List[Any]] = {}
    names: Dict[str, str] = {}
    for item in items:
        name = _album_key(item, root) or plan.get('release_album') or ''
        key = _text(name)
        names.setdefault(key, name)
        groups.setdefault(key, []).append(item)
    planned = []
    for key, group in groups.items():
        album = names[key]
        artists = Counter(item.artist for item in group if getattr(item, 'tagged', False) and item.artist)
        artist = artists.most_common(1)[0][0] if artists else (plan.get('release_artist') or '')
        for item in group:
            data = data_for(item, item.artist or artist, album)
            data['artist_folder'] = artist
            planned.append(PlannedFile(item, data))
    planned.sort(key=lambda f: Path(f.item.path).name.casefold())
    return planned


def file_context(parent: Dict[str, Any], planned: PlannedFile, *, username: str) -> Dict[str, Any]:
    """the import context for one planned file of the release"""
    from core.downloads.pinned_batch import simple_track_info

    plan = parent.get(RELEASE_PICK_KEY) or {}
    data = planned.data
    pipeline_fields: Dict[str, Any] = {}
    if planned.lib2_track is not None:
        from core.library2.grab_context import build_lib2_import_pipeline_fields
        pipeline_fields = build_lib2_import_pipeline_fields(
            data, planned.lib2_track, album_name=plan.get('album_name'))
    simple = pipeline_fields.get('is_simple_download', True)
    search_result = {
        'username': username,
        'filename': data['filename'],
        'size': data['size'],
        'title': data['title'] or 'Unknown',
        'artist': data['artist'] or 'Unknown',
        'album': data['album'],
        'quality': data['quality'] or 'Unknown',
        'is_simple_download': simple,
        **pipeline_fields.get('clean_search', {}),
    }
    if simple and data.get('artist_folder'):
        search_result['artist_folder'] = data['artist_folder']
    ctx: Dict[str, Any] = {
        'search_result': search_result,
        'artist': pipeline_fields.get('artist'),
        'album': pipeline_fields.get('album'),
        'track_info': pipeline_fields.get('track_info') or simple_track_info(data, album_name=data['album']),
        '_skip_quarantine_check': plan.get('skip_checks') or None,
        'lib2_entity': planned.lib2_track,
        '_download_username': username,
        '_release_pick_file': True,
    }
    for key in ('profile_id', 'library_owner_id', 'batch_id'):
        if parent.get(key) is not None:
            # batch_id, never task_id: the batch's one scan and its wishlist
            # settling cover every file, and only the release's task reports
            ctx[key] = parent[key]
    return ctx


def _failure_reason(ctx: Dict[str, Any]) -> str:
    if ctx.get('_quarantine_reject_reason'):
        return str(ctx['_quarantine_reject_reason'])
    if ctx.get('_quarantine_entry_id'):
        return 'sent to quarantine'
    return ctx.get('_import_error') or 'the import did not take it'


def _enough_space(planned: List[PlannedFile], transfer_dir: str) -> Optional[str]:
    """None when the copies fit, else why not"""
    need = sum(f.data.get('size') or 0 for f in planned) + FREE_SPACE_MARGIN
    probe = Path(transfer_dir)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free = shutil.disk_usage(str(probe)).free
    except OSError:
        return None   # can't tell: the copy itself reports a full disk
    if free < need:
        return (f"not enough free space in {transfer_dir} "
                f"({free // (1024 * 1024)} MB free, {need // (1024 * 1024)} MB needed)")
    return None


def import_whole_release(context_key: str, context: Dict[str, Any], audio_files: List[str], transfer_dir: str, *,
                         process_file: Callable, copy_file: Callable, read_file: Optional[Callable] = None
                         ) -> WholeReleaseResult:
    """import a grabbed release; each planned file is its own import, from a
    copy in the hidden staging folder (the original stays for seeding)"""
    if read_file is None:
        from core.downloads.release_import import read_release_file as read_file
    username = (context.get('search_result') or {}).get('username') or context.get('_download_username') or ''
    result = WholeReleaseResult()
    seen = set()
    paths = []
    for path in audio_files:
        real = os.path.normcase(os.path.realpath(str(path)))
        if real not in seen:
            seen.add(real)
            paths.append(str(path))
    result.total = len(paths)
    items = []
    for path in sorted(paths, key=lambda p: Path(p).name.casefold()):
        name = os.path.basename(path)
        if not os.path.isfile(path):
            result.failed.append((name, 'the file was gone from the client'))
            continue
        if _is_cue_image(path):
            result.failed.append((name, 'a whole-disc image with a .cue sheet: split it into tracks first'))
            continue
        try:
            items.append(read_file(path))
        except Exception as exc:  # noqa: BLE001 - one unreadable file never stops the rest
            result.failed.append((name, f"couldn't read it: {exc}"))
    planned = plan_files(context, items, username=username, result=result)
    no_room = _enough_space(planned, transfer_dir) if planned else None
    if no_room:
        result.failed.extend((os.path.basename(f.item.path), no_room) for f in planned)
        planned = []
    for index, pf in enumerate(planned):
        path = pf.item.path
        name = os.path.basename(path)
        ctx = file_context(context, pf, username=username)
        copy = copy_file(path, transfer_dir)
        if not copy:
            gone = not os.path.isfile(path)
            result.failed.append((name, 'the file was gone from the client' if gone
                                  else "couldn't copy it out of the client's folder"))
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
            from core.downloads.atomic_album_publish import discard_unused_copy, drop_release_copy_folder
            if os.path.exists(copy):
                # still in staging: the import didn't take it. the staging
                # rules: only a copy soulsync made, and only while the
                # client still has the original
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

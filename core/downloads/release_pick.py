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
    the files are grouped per album (tag, else folder, a CD1/Disc 2 folder
    counting as the album above it, else the release's own album or name)
    and album artist, and each album takes its album artist (else its main
    artist), so a discography, a compilation or a mixed release lands as its
    albums. one file per song (a FLAC+MP3 release keeps the FLAC). a release
    with more songs than MAX_AS_IS_FILES is refused with a note to grab it
    as an album instead.
  - an album grab holds each file to the album track it is (the disc breaks
    ties) and imports it through the full pipeline. files from another album
    of the release (edition notes aside: "Rumours (Super Deluxe)" is still
    Rumours), files that name none of its tracks and second copies of a
    track are left out, never filed under a wrong track.
- a release pick is never retried as a track from the Downloads page: its
  plan lived on the context it used, so it is grabbed again from search.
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
# a track number only where it clearly is one: "03 - x", "3. x", "03_x",
# "3) x", a zero-padded "03 x", a disc-track "1-02 x". never "99 Luftballons"
_LEADING_NUMBER = re.compile(
    r'^\s*(?:\d{1,2}-\d{1,3}\s*(?:[-._)]\s*|\s+)'      # 1-02 x, 1-02 - x
    r'|\d{1,3}\s*(?:\s-\s|\.\s+|[_)]\s*)'               # 03 - x, 3. x, 03_x, 3) x (not "3.5 x")
    r'|0\d{1,2}(?:\s+|-(?=\S)))')                       # 03 x, 03-x (never "10-Year Plan")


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
    """the file's title; an untagged file's name loses its track number, but
    only one that is clearly a track number ("03 - x", "3. x", "03 x",
    "1-02 x"): "99 Luftballons" and "1999" keep theirs"""
    title = item.title or Path(item.path).stem
    if not getattr(item, 'tagged', False):
        stripped = _LEADING_NUMBER.sub('', title, count=1).strip()
        title = stripped or title
    return title


def _without_edition(name: Any) -> str:
    """an album title without its edition note: "Rumours (Super Deluxe)",
    "Rumours [2004 Remaster]" and "Rumours" are one album; "&" is "and".
    real subtitles stay ("Greatest Hits (Live)" is its own album)"""
    from core.edition_grouping import edition_group_key

    text = str(name or '').replace('_', ' ')
    text = re.sub(r'\s*&\s*|\s+\+\s+', ' and ', text)
    key = edition_group_key(text)
    key = re.sub(r'[\(\[\{][\s\d,./-]*[\)\]\}]', ' ', key)       # "[2004 ]" left by a remaster note
    return re.sub(r'\s+', ' ', key).strip(' -')


def _album_core(name: Any) -> str:
    return _text(_without_edition(name))


def same_album(a: Any, b: Any) -> bool:
    """two album titles name the same album, edition notes aside (both ways).
    the variant/sequence check reads the titles without their edition notes,
    so a remaster's year is never taken for a "Vol. 2011\""""
    if not a or not b:
        return False
    from core.library2.native_enrich import titles_are_same_release
    left, right = _without_edition(a), _without_edition(b)
    return _text(left) == _text(right) and titles_are_same_release(left, right)


def _folder_names_album(folder: str, album: str) -> bool:
    core = _album_core(album)
    return bool(core) and core in _text(folder.replace('_', ' '))


# a disc of an album: CD1, Disc 2, Disk-3, Side A, Vol. 2. a number, or one
# letter after a separator, so "Disco", "Volta" and "Sides" are albums
_DISC_FOLDER = re.compile(
    r'^\s*(?:cd|disc|disk|dvd|side|vol(?:ume)?\.?)(?:\s*[-_.#]?\s*\d{1,3}|[\s\-_.#]+[a-z])(?![a-z0-9])',
    re.IGNORECASE)
# a disc named after its album: "Album CD1", "Album (Disc 2)", "Album - Disk 3"
_DISC_SUFFIX = re.compile(r'[\s\-_]+[\(\[]?\s*(?:cd|disc|disk)\s*[-_.#]?\s*(\d{1,2})\s*[\)\]]?\s*$', re.IGNORECASE)
# a folder that only holds one format of the release (FLAC/, MP3 320/)
_FORMAT_FOLDER = re.compile(
    r'^\s*(?:flac|mp3|aac|alac|ogg|opus|wav|lossless|lossy|hi-?res|\d+\s*(?:bit|khz|kbps)|320|v0|v2|cbr|vbr)'
    r'(?:[\s\-_.]+(?:flac|mp3|\d+(?:[\s\-_.]\d+)?|bit|khz|kbps|v0|v2|cbr|vbr|lossless))*\s*$',
    re.IGNORECASE)
# year/format/quality notes at the end of a release name. a word that is
# also a word ("web", "vinyl", "cd") only comes off inside brackets or
# after a " - ", so "Charlotte's Web" keeps its web
_RELEASE_NOISE = re.compile(
    r'\s*(?:[\(\[\{][^\)\]\}]*(?:\b(?:19|20)\d{2}\b|flac|mp3|aac|alac|ogg|\bweb\b|vinyl|\bcd\b|lossless|'
    r'\d+\s*(?:bit|khz|kbps)|\b(?:320|v0|v2)\b)[^\)\]\}]*[\)\]\}]'
    r'|\s-\s*(?:web|vinyl|cd|flac|mp3|aac|320|v0|lossless|24bit|16bit)\b.*'
    r'|\s(?:flac|mp3|aac|320|v0|lossless|24bit|16bit|\d+kbps)\b.*)\s*$',
    re.IGNORECASE)


_SCENE_TAG = re.compile(r'(?:19|20)\d{2}|web|cd|cdda|vinyl|flac|mp3|aac|\d+bit|\d+khz|320|v0|lossless|retail',
                        re.IGNORECASE)


def _clean_release_name(name: str) -> str:
    """an album name out of a release or folder name: no year, format or
    quality tags ("Album (2020) [FLAC]" -> "Album")"""
    text = str(name or '').replace('_', ' ').strip()
    previous = None
    while previous != text:
        previous = text
        text = _RELEASE_NOISE.sub('', text).strip(' -')
    return text or str(name or '').strip()


def _split_scene_name(name: str, artist_hint: str = '') -> Optional[Tuple[str, str]]:
    """Artist-Album-(Edition)-WEB-2013-GRP -> (Artist, Album (Edition)).

    None when the name isn't scene style (it has spaces, or no tag). a
    hyphen inside the artist or album (Jay-Z, AC-DC, Spider-Man) makes the
    split ambiguous: the known artist settles it, else the name is kept
    whole up to its tags, with no artist guessed."""
    text = str(name or '').strip()
    if ' ' in text or '-' not in text:
        return None
    parts = [p.replace('_', ' ').strip() for p in text.split('-') if p.strip()]
    tag_at = next((i for i, part in enumerate(parts) if i >= 2 and _SCENE_TAG.fullmatch(part)), None)
    if tag_at is None:
        return None
    head = parts[:tag_at]
    if artist_hint:
        for cut in range(1, len(head)):
            if _text('-'.join(head[:cut])) == _text(artist_hint):
                return '-'.join(head[:cut]), ' '.join(head[cut:])
    if len(head) == 2 or all(part.startswith('(') for part in head[2:]):
        return head[0], ' '.join(head[1:])
    return '', '-'.join(head)


def _parse_release_name(name: str, artist_hint: str = '') -> Tuple[str, str]:
    """(artist, album) out of a release or folder name, either may be ''"""
    scene = _split_scene_name(name, artist_hint)
    if scene:
        return scene
    try:
        from core.acquisition.prowlarr_adapter import parse_release_title
        artist, album = parse_release_title(name)
    except Exception:  # noqa: BLE001 - a name we can't split is all album
        artist, album = '', name
    return (artist or '').strip(), _clean_release_name(album or name)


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


def _album_folder(item, root: Optional[Path]) -> Optional[Path]:
    """the folder that is this file's album: a disc folder (CD1, Disc 2) or
    a format folder (FLAC/, MP3 320/) belongs to the album above it. None at
    (or above) the release's top"""
    parent = Path(item.path).parent
    while root is not None and parent != root and _transparent_folder(parent.name):
        parent = parent.parent
    if root is None or parent == root or root not in parent.parents:
        return None
    return parent


def _transparent_folder(name: str) -> bool:
    return bool(_DISC_FOLDER.match(name) or _FORMAT_FOLDER.match(name))


def _disc_of(item) -> Any:
    """the disc: its tag, else the nearest CD1/Disc 2 folder above it"""
    if item.disc_number:
        return item.disc_number
    for folder in Path(item.path).parents:
        if _DISC_FOLDER.match(folder.name):
            match = re.search(r'\d+', folder.name)
            return int(match.group()) if match else _text(folder.name)
        if not _FORMAT_FOLDER.match(folder.name):
            suffix = _DISC_SUFFIX.search(folder.name)
            return int(suffix.group(1)) if suffix else 0
    return 0


def _song_key(item) -> tuple:
    """which song of its album a file is, so a second format of it is seen
    as a copy: disc, track number AND title. a flat two-disc album without
    disc tags has two track 1s that are two songs; a FLAC/ and an MP3/
    folder of one song agree on all three"""
    return (_disc_of(item), item.track_number or 0, _text(clean_title(item)))


_FEATURING = re.compile(r'\s*[\(\[]?\s*\b(?:feat\.?|ft\.?|featuring)\s.*$', re.IGNORECASE)


def _primary_artist(artist: Any) -> str:
    """"Artist feat. Guest" -> "Artist": a featured song is still the album
    artist's"""
    text = str(artist or '').strip()
    return _FEATURING.sub('', text).strip() or text


def _album_owner(group: List[Any], fallback: str) -> str:
    """the artist an album is filed under: its album-artist tag, else the
    artist most of its songs are by (featured guests aside), else Various
    Artists when no artist has most of them, else the folder's or release's"""
    album_artists = Counter(i.album_artist for i in group if getattr(i, 'album_artist', ''))
    if album_artists:
        return album_artists.most_common(1)[0][0]
    artists = Counter(_primary_artist(i.artist) for i in group if getattr(i, 'tagged', False) and i.artist)
    if artists:
        top, count = artists.most_common(1)[0]
        if count * 2 > sum(artists.values()) or len(artists) == 1:
            return top
        return 'Various Artists'
    return fallback or ''


def _album_year(group: List[Any], folder: Optional[Path]) -> str:
    years = Counter(i.year for i in group if getattr(i, 'year', ''))
    if years:
        return years.most_common(1)[0][0]
    match = re.search(r'\b(?:19|20)\d{2}\b', folder.name) if folder is not None else None
    return match.group() if match else ''


def _title_fit(title: Any, wanted: Any) -> Tuple[int, float]:
    """how well a file's title names the track: exact first, then closest"""
    from core.acceleration import ratio as sequence_ratio

    have, want = _text(title), _text(wanted)
    return (0 if have and have == want else 1, -sequence_ratio(have, want))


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
        """some of the release didn't come in: a file failed, or was left
        out (another album's, a second copy). a warning, not plain success"""
        return self.ok and bool(self.failed or self.left_out)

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
            # a discography: another album's file never maps onto this one.
            # edition notes aside: "Rumours (Super Deluxe)" is still Rumours
            if getattr(item, 'tagged', False) and item.album and album_name \
                    and not same_album(item.album, album_name):
                result.left_out.append((name, f"from another album ({item.album})"))
                continue
            folder = _album_folder(item, root)
            if not (getattr(item, 'tagged', False) and item.album) and folder is not None \
                    and album_name and not _folder_names_album(folder.name, album_name):
                result.left_out.append((name, f"in another folder ({folder.name})"))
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
            # the file that IS the track first ("Dreams" over "Dreams (Take
            # 2)"), then lossless, then the bigger file
            files.sort(key=lambda f: _title_fit(f.data.get('title'), f.lib2_track.get('track_title'))
                       + _rank(f.item.path))
            planned.append(files[0])
            for extra in files[1:]:
                result.left_out.append((os.path.basename(extra.item.path),
                                        f"another copy of {files[0].lib2_track.get('track_title')} "
                                        f"(took {os.path.basename(files[0].item.path)})"))
        planned.sort(key=lambda f: Path(f.item.path).name.casefold())
        return planned

    return _plan_as_is(context, plan, items, root, result, data_for)


def _plan_as_is(context, plan, items, root, result, data_for) -> List[PlannedFile]:
    """a plain as-is pick: each album of the release under its own artist.

    a file's album is its tag, else its album folder (a disc folder counts as
    the album above it, a release-style folder name is cleaned), else the
    release's own album, else the release's name: never loose at the root.
    albums are told apart by album artist too, so two "Greatest Hits" never
    merge; a compilation tagged Various Artists lands under that."""
    display = release_display_name((context.get('search_result') or {}).get('filename'))
    hint = plan.get('release_artist') or ''
    parsed_artist, parsed_album = _parse_release_name(display, hint) if display else ('', '')
    release_album = _clean_release_name(plan.get('release_album') or '') or parsed_album or display
    release_artist = hint or parsed_artist

    # (album core, album artist, where) -> files. "where" is the album's
    # folder, else its year: four self-titled albums are four albums
    groups: Dict[Tuple[str, str, str], List[Any]] = {}
    names: Dict[Tuple[str, str, str], Tuple[str, str, Optional[Path]]] = {}
    for item in items:
        tagged = getattr(item, 'tagged', False)
        folder = _album_folder(item, root)
        folder_artist = ''
        # "Album CD1" and "Album (Disc 2)" are one album's two folders
        folder_name = (_DISC_SUFFIX.sub('', folder.name).strip() or folder.name) if folder is not None else ''
        if tagged and item.album:
            album = item.album
        elif folder is not None:
            folder_artist, album = _parse_release_name(folder_name, hint)
        else:
            album = release_album
        where = str(folder.parent / folder_name) if folder is not None else ''
        owner = getattr(item, 'album_artist', '') if tagged else ''
        key = (_album_core(album) or _text(album), _text(owner), where)
        names.setdefault(key, (album, folder_artist, folder))
        groups.setdefault(key, []).append(item)
    # loose files of one album name holding the same track twice under two
    # years are two albums (self-titled ones): split them by year. a
    # compilation's tracks carry their own years but never repeat a track
    for key in [k for k in groups if not k[2]]:
        years = {getattr(i, 'year', '') for i in groups[key] if getattr(i, 'year', '')}
        # a slot holding two different songs, not two formats of one song:
        # a FLAC+MP3 compilation repeats every slot with the same title
        titles_at: Dict[Tuple[Any, int], set] = {}
        for i in groups[key]:
            if i.track_number:
                titles_at.setdefault((_disc_of(i), i.track_number), set()).add(_text(clean_title(i)))
        if len(years) > 1 and any(len(titles) > 1 for titles in titles_at.values()):
            for item in groups.pop(key):
                year = getattr(item, 'year', '')
                split = (key[0], key[1], year)
                names.setdefault(split, (names[key][0], names[key][1], None))
                groups.setdefault(split, []).append(item)
    # an untagged file joins the one tagged group of its album, if there is one
    for key in list(groups):
        if key not in groups or any(getattr(i, 'tagged', False) for i in groups[key]):
            continue
        twins = [k for k in groups if k != key and k[0] == key[0] and (k[2] == key[2] or not key[2])
                 and any(getattr(i, 'tagged', False) for i in groups[k])]
        if len(twins) == 1:
            groups[twins[0]].extend(groups.pop(key))

    # one album's formats in two folders ("Album (2001) [FLAC]" and "Album
    # (2001) [MP3 320]") are one album: groups of one name and owner that
    # hold the same songs merge, and the copies drop below
    merged = True
    while merged:
        merged = False
        keys = list(groups)
        for a_index, a in enumerate(keys):
            songs_a = {_song_key(i) for i in groups[a]}
            for b in keys[a_index + 1:]:
                if a[:2] == b[:2] and songs_a & {_song_key(i) for i in groups[b]}:
                    groups[a].extend(groups.pop(b))
                    merged = True
                    break
            if merged:
                break

    # who each album is filed under, and the albums that would share a folder
    owners: Dict[Tuple[str, str, str], str] = {}
    for key, group in groups.items():
        owners[key] = _album_owner(group, names[key][1] or release_artist)
    destinations = Counter((_text(owners[k]), k[0]) for k in groups)

    planned: List[PlannedFile] = []
    for key, group in groups.items():
        album, _folder_artist, folder = names[key]
        artist = owners[key]
        album_folder = album
        if destinations[(_text(artist), key[0])] > 1:
            # self-titled albums (or two pressings): each keeps its own folder
            album_folder = f"{album} ({_album_year(group, folder) or (folder.name if folder else key[2])})"
        # one file per song: a FLAC+MP3 release keeps the FLAC
        by_song: Dict[Any, List[Any]] = {}
        for item in group:
            by_song.setdefault(_song_key(item), []).append(item)
        for copies in by_song.values():
            copies.sort(key=lambda i: _rank(i.path))
            best = copies[0]
            for extra in copies[1:]:
                result.left_out.append((os.path.basename(extra.path),
                                        f"another copy of {clean_title(best)} (took {os.path.basename(best.path)})"))
            data = data_for(best, best.artist or artist, album)
            data['artist_folder'] = artist
            if album_folder != album:
                data['album_folder'] = album_folder
            planned.append(PlannedFile(best, data))
    # counted after the duplicate formats are dropped
    if len(planned) > MAX_AS_IS_FILES:
        for pf in planned:
            result.failed.append((os.path.basename(pf.item.path),
                                  f"too big for an as-is pick ({len(planned)} songs): grab it for an "
                                  "album in your library, or import it from the Import page"))
        return []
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
    if simple and data.get('album_folder'):
        search_result['album_folder'] = data['album_folder']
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


def _existing(folder: str) -> Path:
    probe = Path(folder)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    return probe


def _destination_root(context: Dict[str, Any], planned: List[PlannedFile], username: str) -> Optional[str]:
    """where the imports put the files: the profile's or the selected
    library, which need not be on the staging folder's drive"""
    try:
        from core.imports.paths import transfer_root_for_context
        return transfer_root_for_context(file_context(context, planned[0], username=username))
    except Exception:  # noqa: BLE001 - the staging folder's check still runs
        return None


def _enough_space(planned: List[PlannedFile], *folders: Optional[str]) -> Optional[str]:
    """None when the copies fit on every drive they pass through, else why
    not. the staging copy and the final move share the space when they are
    on one drive (a rename); on two drives each needs it"""
    need = sum(f.data.get('size') or 0 for f in planned) + FREE_SPACE_MARGIN
    drives: Dict[Any, str] = {}
    for folder in folders:
        if not folder:
            continue
        probe = _existing(folder)
        try:
            drives.setdefault(os.stat(probe).st_dev, folder)
        except OSError:
            continue
    for folder in drives.values():
        try:
            free = shutil.disk_usage(str(_existing(folder))).free
        except OSError:
            continue   # can't tell: the copy itself reports a full disk
        if free < need:
            return (f"not enough free space in {folder} "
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
    no_room = (_enough_space(planned, transfer_dir, _destination_root(context, planned, username))
               if planned else None)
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

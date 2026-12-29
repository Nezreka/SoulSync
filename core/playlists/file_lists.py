"""read playlists out of the files other programs write (#3156): csv, tsv, txt,
m3u, m3u8, and a zip full of them.

the Import from file page reads one file in the browser, where its columns can
be turned round (webui -sync.import.ts). many files at once and the watched
folder have nobody to ask, so this reads them here, by the same rules.
tests/fixtures/playlist_files.json holds both to the same answers.

pure: bytes in, playlists out. nothing is saved.
"""

from __future__ import annotations

import csv
import hashlib
import io
import os
import re
import zipfile
import zlib
from typing import Any, Dict, Iterator, List, Optional, Tuple

TYPES = {'.csv': 'csv', '.tsv': 'csv', '.txt': 'text', '.m3u': 'm3u', '.m3u8': 'm3u'}
ZIP = '.zip'

#: a playlist file is text. one bigger than this isn't one
MAX_FILE_BYTES = 32 * 1024 * 1024
#: all files of one zip together, unpacked
MAX_ZIP_BYTES = 256 * 1024 * 1024
MAX_ZIP_FILES = 5000

SEPARATORS = (' - ', ' – ', ' — ', '\t', ' | ')


TOO_BIG = f'it is bigger than {MAX_FILE_BYTES // 1048576} MB, too big for a playlist'


class Unreadable(ValueError):
    """this file has no playlist we can read. the words are for the person."""


# what the exporters call their columns. the first one that's there wins, and
# "(s)" / "(ms)" at the end of a name doesn't count: Exportify writes
# "Artist Name(s)" and "Track Duration (ms)"
COLUMNS = {
    'track_name': ('track_name', 'track name', 'track', 'title', 'song', 'song_name', 'song name', 'name',
                   'track title', 'song title'),
    'artist_name': ('artist_name', 'artist name', 'artist', 'artists', 'performer', 'track artist',
                    'artist names'),
    'album_name': ('album_name', 'album name', 'album', 'album title', 'release'),
    'duration': ('duration', 'duration_ms', 'track duration', 'length', 'time', 'duration ms'),
    'playlist': ('playlist name', 'playlist_name', 'playlist', 'playlist title'),
    'isrc': ('isrc', 'track isrc', 'isrc code'),
    'spotify': ('track uri', 'spotify uri', 'spotify - id', 'spotify id', 'spotify_id', 'spotify_track_id',
                'spotify track id', 'uri'),
}
_ISRC = re.compile(r'[A-Z]{2}[A-Z0-9]{3}\d{7}')
_SPOTIFY = re.compile(r'(?:spotify:track:|open\.spotify\.com/(?:intl-[a-z]+/)?track/)?([A-Za-z0-9]{22})(?:\?.*)?$')


def decode(data: bytes) -> str:
    """the text of a file: what its first bytes say (iTunes writes utf-16),
    else utf-8, else the old windows alphabet."""
    for mark, name in ((b'\xef\xbb\xbf', 'utf-8-sig'), (b'\xff\xfe', 'utf-16'), (b'\xfe\xff', 'utf-16')):
        if data.startswith(mark):
            return data.decode(name, errors='replace')
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return data.decode('cp1252', errors='replace')


def _lines(text: str) -> List[str]:
    return [line for line in re.split(r'\r\n|\r|\n', text) if line.strip()]


def delimiter(first_line: str) -> str:
    tab, semi, comma = (first_line.count(c) for c in '\t;,')
    if tab and tab >= comma and tab >= semi:
        return '\t'
    return ';' if semi and semi >= comma else ','


def _heading(value: str) -> str:
    return re.sub(r'\s*\((?:s|ms)\)$', '', ' '.join(value.lower().split()))


def columns(headers: List[str]) -> Dict[str, int]:
    """{role: column}, each column used once."""
    names = [_heading(h) for h in headers]
    out: Dict[str, int] = {}
    for role, words in COLUMNS.items():
        for word in words:
            at = next((i for i, n in enumerate(names) if n == word and i not in out.values()), None)
            if at is not None:
                out[role] = at
                break
    return out


def duration_ms(value: str, heading: str = '') -> int:
    value = value.strip()
    try:
        if ':' in value:
            seconds = 0
            for part in value.split(':'):
                seconds = seconds * 60 + int(part or 0)
            return max(0, seconds * 1000)
        number = float(value)
    except ValueError:
        return 0
    if number != number or number <= 0 or number > 1e9:
        return 0
    if heading.lower().replace('_', ' ').rstrip(')').endswith('ms') or number > 10000:
        return round(number)
    return round(number * 1000)


def song_ref(spotify: str = '', isrc: str = '') -> str:
    """the song's own id as we keep it: the exact track instead of a search
    (core/playlists/track_origin reads it back). '' when the file has none."""
    found = _SPOTIFY.search(spotify.strip())
    if found:
        return f'spotify:track:{found.group(1)}'
    code = re.sub(r'[\s-]', '', isrc).upper()
    return f'isrc:{code}' if _ISRC.fullmatch(code) else ''


def _song(title: str, artist: str, album: str = '', ms: int = 0, ref: str = '') -> Dict[str, Any]:
    song = {'track_name': title.strip(), 'artist_name': artist.strip(), 'album_name': album.strip(),
            'duration_ms': ms}
    if ref:
        song['source_track_id'] = ref
    return song


def _table(text: str) -> Tuple[List[str], List[List[str]]]:
    first = next(iter(_lines(text)), '')
    rows = csv.reader(io.StringIO(re.sub(r'\r\n|\r', '\n', text)), delimiter=delimiter(first))
    try:
        whole = [[cell.strip() for cell in row] for row in rows]
    except csv.Error as e:
        raise Unreadable(f"it isn't a table SoulSync can read ({e})") from e
    whole = [row for row in whole if any(row)]
    return (whole[0], whole[1:]) if whole else ([], [])


def _from_table(text: str) -> Dict[str, List[Dict[str, Any]]]:
    """{playlist name: songs}. '' is the file's own name: only TuneMyMusic and
    the like put every playlist into one file, with a column that says which."""
    headers, rows = _table(text)
    if not rows:
        raise Unreadable('it has no songs in it')
    at = columns(headers)
    if 'track_name' not in at or 'artist_name' not in at:
        missing = ' and '.join(what for role, what in (('track_name', "the song's title"),
                                                       ('artist_name', 'the artist')) if role not in at)
        said = ', '.join(h for h in headers if h)[:200]
        raise Unreadable(f"its first row has no column for {missing}. It says: {said}")

    def cell(row: List[str], role: str) -> str:
        i = at.get(role)
        return row[i] if i is not None and i < len(row) else ''

    out: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        # Exportify puts a ; between the artists
        title, artist = cell(row, 'track_name'), re.sub(r'\s*;\s*', ', ', cell(row, 'artist_name'))
        if not title and not artist:
            continue
        heading = headers[at['duration']] if 'duration' in at else ''
        out.setdefault(cell(row, 'playlist'), []).append(_song(
            title, artist, cell(row, 'album_name'), duration_ms(cell(row, 'duration'), heading),
            song_ref(cell(row, 'spotify'), cell(row, 'isrc'))))
    return out


def _is_table(text: str) -> bool:
    # iTunes exports a playlist as .txt: a table with tabs
    first = next(iter(_lines(text)), '')
    return '\t' in first and {'track_name', 'artist_name'} <= set(columns(first.split('\t')))


def _from_text(text: str) -> List[Dict[str, Any]]:
    """one song a line, "Artist - Title"."""
    lines = _lines(text)
    sep = max(SEPARATORS, key=lambda s: sum(s in line for line in lines))
    songs = []
    for line in lines:
        artist, found, title = line.partition(sep)
        songs.append(_song(title, artist) if found else _song(line, ''))
    if not any(s['artist_name'] for s in songs):
        raise Unreadable('no line reads "Artist - Title"')
    return songs


# ── m3u ─────────────────────────────────────────────────────────────────────

def _fold(value: str) -> str:
    return ''.join(c for c in value.lower() if c.isalnum())


def _names(folded: str, label: str) -> bool:
    """a file name is often cut short, so a long shared start counts"""
    want = _fold(label)
    if len(want) < 3 or len(folded) < 3:
        return False
    return folded == want or (len(folded) >= 12 and want.startswith(folded)) or want in folded


def _title_first(entries: List[Tuple[int, str, str]]) -> bool:
    """most write "Artist - Title", iTunes the other way round. the path under
    the line usually tells: its file is named after the title, its folder after
    the artist. every line that can tell has a vote."""
    votes = [0, 0]
    for _, meta, path in entries:
        head, found, _ = meta.partition(' - ')
        tail = meta.rpartition(' - ')[2].strip()
        head = head.strip()
        if not found or not path or not head or not tail or _fold(head) == _fold(tail):
            continue
        parts = [p for p in re.split(r'[\\/]', path) if p]
        stem = parts.pop() if parts else ''
        stem = _fold(re.sub(r'^\d+[-.]?\d*[\s._-]+', '', re.sub(r'\.[^.]+$', '', stem)))
        folder = _fold(parts[-2]) if len(parts) >= 2 else ''
        title_first = ((_names(stem, head) and not _names(stem, tail))
                       + (_names(folder, tail) and not _names(folder, head)))
        artist_first = ((_names(stem, tail) and not _names(stem, head))
                        + (_names(folder, head) and not _names(folder, tail)))
        if title_first != artist_first:
            votes[title_first < artist_first] += 1
    return votes[0] > votes[1]


def _from_m3u(text: str) -> Tuple[str, List[Dict[str, Any]]]:
    name, entries, pending = '', [], None
    for line in (raw.strip() for raw in _lines(text)):
        if line.startswith('#'):
            if line[:8].upper() == '#EXTINF:':
                if pending:
                    entries.append(pending)
                length, _, meta = line[8:].partition(',')
                found = re.match(r'\s*(-?\d+(?:\.\d+)?)', length)
                pending = (max(0, round(float(found.group(1)) * 1000)) if found else 0, meta.strip(), '')
            elif line[:10].upper() == '#PLAYLIST:':
                name = line[10:].strip()
            continue
        entries.append((pending[0], pending[1], line) if pending and pending[1] else (0, '', line))
        pending = None
    if pending:
        # our own export writes a comment where a song has no file
        entries.append(pending)
    turned = _title_first(entries)
    songs = []
    for ms, meta, path in entries:
        if meta:
            if ' - ' not in meta:
                artist, title = '', meta
            elif turned:
                title, _, artist = meta.rpartition(' - ')
            else:
                artist, _, title = meta.partition(' - ')
        else:
            base = re.sub(r'\.[^.]+$', '', re.split(r'[\\/]', path)[-1])
            artist, found, title = base.partition(' - ')
            if not found:
                artist, title = '', base
        if title.strip() or artist.strip():
            songs.append(_song(title, artist, '', ms))
    return name, songs


# ── a file, a zip ───────────────────────────────────────────────────────────

def key(file_name: str, playlist: str = '') -> str:
    """what the playlist is kept under. the same file again, a newer export of
    it, is the same playlist and not a second one."""
    said = file_name.replace('\\', '/').strip('/').lower()
    if playlist:
        said += '\n' + playlist.lower()
    return 'file-' + hashlib.sha1(said.encode('utf-8', 'replace'), usedforsecurity=False).hexdigest()[:20]


def _stem(file_name: str) -> str:
    base = file_name.replace('\\', '/').rstrip('/').rsplit('/', 1)[-1]
    # Exportify writes the spaces of a name as underscores
    stem = os.path.splitext(base)[0]
    return ' '.join((stem.replace('_', ' ') if ' ' not in stem else stem).split()) or base


def supported(file_name: str) -> bool:
    return os.path.splitext(file_name)[1].lower() in TYPES


def read(file_name: str, data: bytes) -> List[Dict[str, Any]]:
    """[{key, file, name, tracks}]: mostly one. raises Unreadable."""
    kind = TYPES.get(os.path.splitext(file_name)[1].lower())
    if kind is None:
        raise Unreadable('SoulSync reads CSV, TSV, TXT, M3U and M3U8 files')
    if len(data) > MAX_FILE_BYTES:
        raise Unreadable(TOO_BIG)
    text = decode(data).lstrip('\ufeff')
    if not text.strip():
        raise Unreadable('it is empty')
    if '\x00' in text[:4096]:
        raise Unreadable("it isn't a text file")
    if kind == 'csv' or (kind == 'text' and _is_table(text)):
        found = _from_table(text)
    elif kind == 'text':
        found = {'': _from_text(text)}
    else:
        name, songs = _from_m3u(text)
        found = {name: songs}
    # an m3u's own name may change, the file is the same playlist. a table's
    # tells its playlists apart
    out = [{'key': key(file_name, name if kind == 'csv' else ''), 'file': file_name,
            'name': (name or _stem(file_name))[:200], 'tracks': songs}
           for name, songs in found.items() if songs]
    if not out:
        raise Unreadable('it has no songs in it')
    return out


def is_newpipe(zf: zipfile.ZipFile) -> bool:
    return any(os.path.basename(n) == 'newpipe.db' for n in zf.namelist())


def _members(zf: zipfile.ZipFile) -> Iterator[Tuple[str, Optional[bytes]]]:
    """(name, bytes) of every playlist file in it, None for one too big"""
    total = 0
    for info in zf.infolist()[:MAX_ZIP_FILES]:
        base = os.path.basename(info.filename)
        # mac puts a shadow of every file into __MACOSX
        if info.is_dir() or not supported(base) or base.startswith('.') or info.filename.startswith('__MACOSX/'):
            continue
        with zf.open(info) as fh:
            # what the zip says about its size can be a lie
            data = fh.read(MAX_FILE_BYTES + 1)
        total += len(data)
        if total > MAX_ZIP_BYTES:
            raise Unreadable(f'unpacked it is bigger than {MAX_ZIP_BYTES // 1048576} MB')
        yield info.filename, data if len(data) <= MAX_FILE_BYTES else None


def read_any(file_name: str, source: Any) -> Dict[str, List[Dict[str, Any]]]:
    """one file or a zip of them (``source``: a path or an open file). never
    raises for what's inside: {'playlists': [...], 'unreadable': [{file, error}]}"""
    playlists: List[Dict[str, Any]] = []
    unreadable: List[Dict[str, Any]] = []

    def one(name: str, data: Optional[bytes]) -> None:
        try:
            if data is None:
                raise Unreadable(TOO_BIG)
            playlists.extend(read(name, data))
        except Unreadable as e:
            unreadable.append({'file': name, 'error': str(e)})

    if os.path.splitext(file_name)[1].lower() != ZIP:
        if hasattr(source, 'read'):
            one(file_name, source.read(MAX_FILE_BYTES + 1))
        else:
            with open(source, 'rb') as fh:
                one(file_name, fh.read(MAX_FILE_BYTES + 1))
        return {'playlists': playlists, 'unreadable': unreadable}
    try:
        with zipfile.ZipFile(source) as zf:
            if is_newpipe(zf):
                return {'playlists': [], 'unreadable': [], 'newpipe': True}
            for name, data in _members(zf):
                one(name, data)
        if not playlists and not unreadable:
            unreadable.append({'file': file_name, 'error': 'there is no CSV, TSV, TXT or M3U file in it'})
    except Unreadable as e:
        unreadable.append({'file': file_name, 'error': str(e)})
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError,
            zlib.error) as e:
        # RuntimeError: it has a password
        unreadable.append({'file': file_name, 'error': f"the zip can't be opened ({e})"})
    return {'playlists': playlists, 'unreadable': unreadable}

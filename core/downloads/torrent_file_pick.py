"""Download only the requested song from a torrent that holds a whole album.

A single-track request that lands on an album (or discography) torrent used to
pull the whole thing, often gigabytes for one song. With the .torrent's file
list in hand we can name the one file the request wants and tell the client to
skip the rest.

This only narrows when it's sure. It returns None, and the whole torrent
downloads like before, whenever:
- the torrent holds an archive (the song is somewhere inside it),
- it holds one audio file or none (nothing to skip),
- the request's title matches no file, or matches more than one.

A narrowed grab keeps the song and the torrent's pictures (cover art), and
nothing else.
"""

from __future__ import annotations

import os
import re
import unicodedata
from typing import Iterable, List, Optional, Sequence, Tuple

from core.archive_pipeline import ARCHIVE_EXTENSIONS, AUDIO_EXTENSIONS

IMAGE_EXTENSIONS = frozenset({'.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp'})

# "01 - ", "01. ", "1-01 ", "CD1-03_", "A1 " (vinyl sides)
_LEADING_NUMBER = re.compile(r'^(?:cd\s*\d+\s*[-_. ]\s*)?(?:[a-d]?\d{1,3}(?:[-.]\d{1,3})?)\s*[-_.)\]]*\s*', re.I)
_NON_WORD = re.compile(r'[^\w]+')


def _ext(name: str) -> str:
    lower = name.lower()
    if lower.endswith(('.tar.gz', '.tar.bz2', '.tar.xz')):
        return '.tar.gz'   # one name for all three: an archive we unpack
    return os.path.splitext(lower)[1]


def _plain(text: str) -> str:
    """lowercase, accents off, punctuation to single spaces."""
    text = unicodedata.normalize('NFKD', str(text or ''))
    text = ''.join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace('&', ' and ')
    return _NON_WORD.sub(' ', text).replace('_', ' ').strip()


def _stem_title(name: str, artist: str) -> str:
    """The song title a file name carries: no folder, extension, track number
    or leading "artist - "."""
    stem = os.path.splitext(name.replace('\\', '/').rsplit('/', 1)[-1])[0]
    stem = _LEADING_NUMBER.sub('', stem.strip(), count=1)
    plain = _plain(stem)
    who = _plain(artist)
    if who and plain.startswith(who + ' '):
        plain = plain[len(who) + 1:]
        # "artist - 03 - title"
        plain = _plain(_LEADING_NUMBER.sub('', plain, count=1))
    return plain


def _matches(file_title: str, title: str) -> bool:
    # exact only: "love" must never take "crazy love"
    return bool(title) and file_title == title


def _without_brackets(title: str) -> str:
    return re.sub(r'\s*[(\[][^)\]]*[)\]]', '', title or '').strip()


def pick_requested_files(files: Sequence[Tuple[str, int]] | Iterable[str],
                         title: str, artist: str = '') -> Optional[List[str]]:
    """The file names to keep for one requested song, or None to keep all.

    ``files`` is the .torrent's list (names, or ``(name, size)`` pairs)."""
    names = [f[0] if isinstance(f, (tuple, list)) else f for f in files or []]
    if not names or not str(title or '').strip():
        return None
    if any(_ext(n) in ARCHIVE_EXTENSIONS for n in names):
        return None
    audio = [n for n in names if _ext(n) in AUDIO_EXTENSIONS]
    if len(audio) < 2:
        return None

    stems = {n: _stem_title(n, artist) for n in audio}
    hit = None
    # the full title first ("song (live)" must not take "song"); then without
    # the brackets, for a request titled "luther (with sza)" over a file named
    # "luther". each pass must name exactly one file.
    for wanted in (_plain(title), _plain(_without_brackets(title))):
        found = [n for n in audio if _matches(stems[n], wanted)]
        if len(found) == 1:
            hit = found[0]
            break
        if len(found) > 1:
            return None
    if hit is None:
        return None
    return [hit] + [n for n in names if _ext(n) in IMAGE_EXTENSIONS]


def holds_no_music(names: Iterable[str]) -> bool:
    """True when a torrent's file list has no audio file, and no archive one
    could be in."""
    return not any(_ext(n) in AUDIO_EXTENSIONS or _ext(n) in ARCHIVE_EXTENSIONS for n in names)


def same_file(client_name: str, torrent_name: str) -> bool:
    """A client's file name ("Album/CD1/01.flac") against the .torrent's
    ("CD1/01.flac", relative to the torrent's top folder)."""
    a = str(client_name or '').replace('\\', '/').strip('/')
    b = str(torrent_name or '').replace('\\', '/').strip('/')
    return bool(b) and (a == b or a.endswith('/' + b))

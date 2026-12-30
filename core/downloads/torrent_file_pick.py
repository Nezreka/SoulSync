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

When the list names its songs and the requested one is not near any of them,
``song_is_missing`` says so and the grab is refused: the whole album used to
download first and fail afterwards.

A narrowed grab keeps the song and the torrent's pictures (cover art), and
nothing else.
"""

from __future__ import annotations

import os
import re
import unicodedata
from core.acceleration import ratio as sequence_ratio
from typing import Iterable, List, Optional, Sequence, Set, Tuple

from core.archive_pipeline import ARCHIVE_EXTENSIONS, AUDIO_EXTENSIONS
from core.text.title_match import strip_with_credits

IMAGE_EXTENSIONS = frozenset({'.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp'})

# "01 - ", "01. ", "1-01 ", "CD1-03_", "A1 " (vinyl sides)
_LEADING_NUMBER = re.compile(r'^(?:cd\s*\d+\s*[-_. ]\s*)?(?:[a-d]?\d{1,3}(?:[-.]\d{1,3})?)\s*[-_.)\]]*\s*', re.I)
_NON_WORD = re.compile(r'[^\w]+')
# "don't" is filed as "dont" as often as not
_APOSTROPHE = re.compile(r"(?<=\w)['\u2019\u2018`\u00b4\u02bc](?=\w)")
# what a title or a file name can carry without being another recording: a
# guest, a remaster note, an explicit or clean mark
_REMASTER = r'(?:\d{4}\s+)?(?:digital(?:ly)?\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?'
_NOISE = (
    re.compile(rf'\s*[(\[]\s*(?:(?:feat\.?|ft\.?|featuring)\s[^)\]]*|explicit|clean|{_REMASTER})\s*[)\]]', re.I),
    re.compile(r'\s+(?:feat\.?|ft\.?|featuring)\s.*?(?=\s+-\s+|$)', re.I),
    re.compile(rf'\s*[-\u2013]\s*{_REMASTER}\s*$', re.I),
)
# "Track 01", "Piste 3": a name that says nothing about the song
_UNTITLED = re.compile(r'^(?:(?:audio ?)?track|titel|title|piste|pista|unknown|untitled)?(?: ?[a-d]?\d+)*$')
# "Fleetwood Mac - Rumours - 02 - Dreams"
_NUMBERED_TAIL = re.compile(r'\s-\s[a-d]?\d{1,3}(?:[-.]\d{1,3})?[-_.)\]]*\s+(?:-\s+)?(.+)$', re.I)
_SMALL_WORDS = frozenset({'the', 'a', 'an', 'of', 'and', 'or', 'to', 'in', 'on', 'for', 'with', 'at', 'by', 'from'})


def _ext(name: str) -> str:
    lower = name.lower()
    if lower.endswith(('.tar.gz', '.tar.bz2', '.tar.xz')):
        return '.tar.gz'   # one name for all three: an archive we unpack
    return os.path.splitext(lower)[1]


def _plain(text: str) -> str:
    """lowercase, accents off, punctuation to single spaces."""
    text = _APOSTROPHE.sub('', unicodedata.normalize('NFKD', str(text or '')))
    text = ''.join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace('&', ' and ')
    return _NON_WORD.sub(' ', text).replace('_', ' ').strip()


def _stem(name: str) -> str:
    return os.path.splitext(name.replace('\\', '/').rsplit('/', 1)[-1])[0].strip()


def _stem_title(name: str, artist: str) -> str:
    """The song title a file name carries: no folder, extension, track number
    or leading "artist - "."""
    plain = _plain(_LEADING_NUMBER.sub('', _stem(name), count=1))
    who = _plain(artist)
    if who and plain.startswith(who + ' '):
        plain = plain[len(who) + 1:]
        # "artist - 03 - title"
        plain = _plain(_LEADING_NUMBER.sub('', plain, count=1))
    return plain


def _bare(text: str) -> str:
    """``text`` without what doesn't make it another recording."""
    text = strip_with_credits(str(text or '').replace('_', ' '))
    for noise in _NOISE:
        text = noise.sub('', text)
    return text.strip()


def _stem_titles(name: str, artist: str) -> Set[str]:
    """Every song title a file name can be read as. A number that opens it may
    be the track's or the title's own ("99 Problems"), and an artist may be
    credited with others ("Kendrick Lamar, SZA - Luther")."""
    stem = _bare(_stem(name))
    who = _plain(artist)
    out = set()
    for text in (stem, _LEADING_NUMBER.sub('', stem, count=1)):
        plain = _plain(text)
        out.add(plain)
        numbered = _NUMBERED_TAIL.search(text)
        if numbered:
            out.add(_plain(numbered.group(1)))
        credit, dash, title = text.partition(' - ')
        if who and dash and re.search(rf'(?:^| ){re.escape(who)}(?: |$)', _plain(credit)):
            out.add(_plain(title))
        if who and plain.startswith(who + ' '):
            rest = plain[len(who) + 1:]
            out.update((rest, _plain(_LEADING_NUMBER.sub('', rest, count=1))))
    return out - {''}


def _without_brackets(title: str) -> str:
    return re.sub(r'\s*[(\[][^)\]]*[)\]]', '', title or '').strip()


def _songs(files) -> Tuple[List[str], List[str]]:
    """``(names, audio files)`` of a file list there is something to choose
    from: no audio files when an archive may hold more, or when it's only one."""
    names = [f[0] if isinstance(f, (tuple, list)) else f for f in files or []]
    if any(_ext(n) in ARCHIVE_EXTENSIONS for n in names):
        return names, []
    audio = [n for n in names if _ext(n) in AUDIO_EXTENSIONS]
    return names, audio if len(audio) > 1 else []


def song_is_missing(files: Sequence[Tuple[str, int]] | Iterable[str], title: str, artist: str = '') -> bool:
    """True when a torrent's file list names its songs and none of them is
    anything like the requested one. False whenever it can't be told: an
    archive, one file, files without titles ("Track 01"), or a list written in
    another script than the title."""
    _names, audio = _songs(files)
    wanted = _plain(_bare(title))
    if not audio or not wanted:
        return False
    wanted_words = set(wanted.split()) - _SMALL_WORDS or set(wanted.split())
    for name in audio:
        readings = _stem_titles(name, artist)
        if not readings or any(_UNTITLED.match(text) for text in readings) \
                or any(text.isascii() != wanted.isascii() for text in readings):
            return False
        for text in readings:
            words = set(text.split()) - _SMALL_WORDS or set(text.split())
            shared = wanted_words & words
            if shared and (len(shared) * 2 >= len(wanted_words) or words <= wanted_words):
                return False
            if sequence_ratio(wanted, text) >= 0.6:
                return False
    return True


def pick_requested_files(files: Sequence[Tuple[str, int]] | Iterable[str],
                         title: str, artist: str = '') -> Optional[List[str]]:
    """The file names to keep for one requested song, or None to keep all.

    ``files`` is the .torrent's list (names, or ``(name, size)`` pairs)."""
    names, audio = _songs(files)
    if not audio or not str(title or '').strip():
        return None

    stems = {n: {_stem_title(n, artist)} for n in audio}
    readings = {n: _stem_titles(n, artist) for n in audio}
    hit = None
    # the full title first ("song (live)" must not take "song"); then with the
    # guests, remaster notes and other spellings off both sides; then without
    # the brackets, for a request titled "luther (with sza)" over a file named
    # "luther". whole titles only: "love" must never take "crazy love". each
    # pass must name exactly one file.
    for wanted, read in ((_plain(title), stems), (_plain(_bare(title)), readings),
                         (_plain(_without_brackets(title)), readings)):
        found = [n for n in audio if wanted and wanted in read[n]]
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

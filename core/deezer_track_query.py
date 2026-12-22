"""Turn a free-text Deezer download query into an exact-title query.

The download pipeline hands a source one string, e.g. ``"aulii cravalho how far
ill go"``. Deezer's plain ``/search`` ranks reprises, karaoke and key-shifted
copies above the real song and, for some songs, leaves the real one out of the
result page entirely. Deezer's ``track:"title"`` filter does find it, but the
filter needs the title on its own and the string does not say where the artist
ends.

The first plain search tells us: its results carry artist names, and a name that
appears in the query marks the artist part. What is left is the title.

Pure functions only (no network, no config), so they are unit-testable offline.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable, List, Optional, Tuple

_APOSTROPHES = "'’‘ʼ`´"
_QUOTES = '"“”'

# scripts whose marks are accents or vowel points, which people leave out when
# they type. in any other script a mark is part of the letter: without them
# "ガラス" (glass) reads "カラス" (crow), and hindi or thai is no word at all
_ACCENT_SCRIPTS = ("LATIN ", "GREEK ", "CYRILLIC ", "ARABIC ", "HEBREW ")

# An artist this short matches too many unrelated words ("A", "M", "U2" is fine).
_MIN_ARTIST_CHARS = 2
_MIN_TITLE_CHARS = 2


def fold(text: str) -> str:
    """Lowercase, drop accents (``_ACCENT_SCRIPTS``), delete apostrophes, other
    punctuation -> space.

    Apostrophes are DELETED (not turned into spaces) so ``Auli'i`` and the
    download query's ``aulii`` fold to the same thing.
    """
    text = unicodedata.normalize("NFKD", str(text or ""))
    kept, keep_marks = [], False
    for ch in text:
        if unicodedata.category(ch)[0] != "M":
            keep_marks = ch.isalpha() and not unicodedata.name(ch, "").startswith(_ACCENT_SCRIPTS)
        elif not keep_marks:
            continue
        kept.append(ch)
    text = "".join(kept).lower()
    for ch in _APOSTROPHES:
        text = text.replace(ch, "")
    # (a mark is not \w)
    text = "".join(ch if ch.isalnum() or ch == "_" or unicodedata.category(ch)[0] == "M" else " "
                   for ch in text)
    return unicodedata.normalize("NFC", re.sub(r"\s+", " ", text).strip())


def split_query_by_artist(
    query: str, artist_names: Iterable[str]
) -> Optional[Tuple[str, str]]:
    """Find an artist named at the start or end of ``query``.

    Returns ``(artist, title)`` in folded form, or None when no artist from
    ``artist_names`` borders the query or nothing is left for a title. The
    longest matching artist wins, so "Alan Menken" beats "Alan".
    """
    q = fold(query)
    if not q:
        return None

    best: Optional[Tuple[str, str]] = None
    seen = set()
    for name in artist_names or []:
        a = fold(name)
        if len(a) < _MIN_ARTIST_CHARS or a in seen:
            continue
        seen.add(a)
        title = None
        if q.startswith(a + " "):
            title = q[len(a):].strip()
        elif q.endswith(" " + a):
            title = q[: -len(a)].strip()
        if title is None or len(title) < _MIN_TITLE_CHARS:
            continue
        if best is None or len(a) > len(best[0]):
            best = (a, title)
    return best


def _clean_phrase(text: str) -> str:
    out = str(text or "")
    for ch in _QUOTES:
        out = out.replace(ch, " ")
    return re.sub(r"\s+", " ", out).strip()


def exact_title_queries(query: str, artist_names: Iterable[str]) -> List[str]:
    """Deezer queries that put the title in a ``track:"..."`` filter.

    With an artist found in the query: ``track:"title" artist``. The artist
    stays plain words, not ``artist:"..."``, because Deezer's artist filter
    returns nothing (it is broken on their side). Without one, the whole query
    is treated as the title.
    """
    split = split_query_by_artist(query, artist_names)
    if split:
        artist, title = split
        return [f'track:"{_clean_phrase(title)}" {_clean_phrase(artist)}']
    title = _clean_phrase(fold(query))
    return [f'track:"{title}"'] if len(title) >= _MIN_TITLE_CHARS else []


def artist_scoped_query(query: str, artist_names: Iterable[str]) -> Optional[str]:
    """``track:"title" artist`` only when the query names an artist.

    For a search box where people type an artist, an album or a title: with no
    artist found there is nothing to scope by, and treating the whole query as a
    title would put songs that merely share a name with the artist first, so
    this returns None and the plain results stand.
    """
    names = list(artist_names or [])
    if not split_query_by_artist(query, names):
        return None
    queries = exact_title_queries(query, names)
    return queries[0] if queries else None


def plain_has_exact_title(query: str, results: Iterable[Tuple[str, str]]) -> bool:
    """True when the plain results already hold the song the query asks for.

    ``results`` are ``(title, artist_name)`` pairs from the plain search. The
    song is there when the query names an artist (read from those same pairs)
    and one result has exactly the remaining words as its title and that artist
    as its credit. "How Far I'll Go (Reprise)" is not an exact title for "how
    far ill go", so a page of reprises and karaoke copies is not a hit.

    Used to skip the extra ``track:"title"`` request for the common case where
    the plain search already found the song. A query that names no artist is
    never a hit: with just a title, many unrelated songs share it, and the
    exact-title search is what puts the right one in reach.
    """
    pairs = [(t, a) for t, a in (results or []) if t and a]
    split = split_query_by_artist(query, [a for _, a in pairs])
    if not split:
        return False
    artist, title = split
    return any(fold(t) == title and fold(a) == artist for t, a in pairs)


def query_is_an_artist(query: str, artist_names: Iterable[str]) -> bool:
    """True when the whole query is one of the artists the plain search found,
    i.e. someone searched an artist, not a song."""
    q = fold(query)
    return bool(q) and any(fold(name) == q for name in artist_names or [])


def merge_by_id(*lists, limit: Optional[int] = None) -> list:
    """Concatenate result lists (dicts with ``id`` or objects with ``.id``),
    keeping the first of each id."""
    seen = set()
    out = []
    for items in lists:
        for item in items or []:
            key = item.get("id") if isinstance(item, dict) else getattr(item, "id", None)
            key = str(key) if key not in (None, "") else id(item)
            if key in seen:
                continue
            seen.add(key)
            out.append(item)
    return out[:limit] if limit else out


def credits_artist(result_artist_names: Iterable[str], artist: str) -> bool:
    """True if one of a result's artist names is ``artist`` (folded)."""
    wanted = fold(artist)
    return bool(wanted) and any(fold(n) == wanted for n in result_artist_names or [])

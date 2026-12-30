"""Shared text-normalization helpers.

Extracted from `MusicDatabase._normalize_for_comparison` so callers
outside the database layer (matching engine, sync candidate pool,
import comparisons) don't have to reach across the module boundary
into a leading-underscore "private" method.

Pure functions, no I/O.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from functools import lru_cache

from core import acceleration

logger = logging.getLogger(__name__)

try:
    from unidecode import unidecode as _unidecode
    _HAS_UNIDECODE = True
except ImportError:
    _unidecode = None  # type: ignore[assignment]
    _HAS_UNIDECODE = False
    logger.warning("unidecode not available, accent matching may be limited")


@lru_cache(maxsize=131072)
def normalize_for_comparison(text: str) -> str:
    """Lowercase + strip whitespace + fold accents to ASCII.

    cached: the matcher normalizes the same search title and the same pool
    titles once per candidate, thousands of times per playlist.

    ``é → e``, ``ñ → n``, ``Björk → bjork``. Used as the dictionary key
    for the sync candidate pool and for fuzzy library lookups where
    diacritic differences must NOT split a single artist into two pool
    entries.

    Empty / falsy input returns ``""`` so callers can blindly key dicts
    with the result.
    """
    if not text:
        return ""
    if _HAS_UNIDECODE:
        text = _unidecode(text)
    return text.lower().strip()


_SPELLED_OUT = {'\u00e4': 'ae', '\u00f6': 'oe', '\u00fc': 'ue', '\u00f8': 'oe', '\u00e5': 'aa'}
_SPELLED_OUT.update({char.upper(): pair.capitalize() for char, pair in _SPELLED_OUT.items()})
_SPELLED_OUT_RE = re.compile('[' + ''.join(_SPELLED_OUT) + ']')


def spell_out_umlauts(text: str) -> str:
    """"\u00dcber" as "Ueber", "M\u00f8" as "Moe": the way german and nordic names
    are written without the letter. Folding the accent off gives "Uber", which
    is another word to a search. Text without one comes back as it is."""
    composed = unicodedata.normalize('NFC', text or '')
    if not _SPELLED_OUT_RE.search(composed):
        return text or ''
    return _SPELLED_OUT_RE.sub(lambda m: _SPELLED_OUT[m.group()], composed)


def artist_name_key(name: str) -> str:
    """one artist name, however it was typed: the catalogue's dedup key
    (``lib2_artists.name_key``) and the credit kernel's. marks folded
    (``fold_marks``), case folded, whitespace collapsed, comma spacing
    canonical ("Tyler,The Creator" is "Tyler, The Creator"). letters and
    punctuation still count, so two names that differ by a real character
    stay two names. not for display."""
    native = getattr(acceleration.native, "artist_name_key", None)
    if native is not None and type(name) is str:
        try:
            key = native(name)
        except UnicodeEncodeError:  # surrogate escapes
            key = None
        if key is not None:
            return key
    text = re.sub(r"\s*,\s*", ", ", fold_marks(name or ""))
    return " ".join(text.split()).casefold()


def credit_name_key(text: str) -> str:
    """one artist credit, spelling aside: ``artist_name_key`` with accents
    and a leading "The" dropped too. "Chamber Orchestra of London" and "The
    Chamber Orchestra Of London" are one credit, so are "Tōru" and "Toru";
    punctuation still counts (#2217). only the accent marks go, a letter of
    another script stays itself: 王菲 is not 王非 because both read "Wang Fei".
    for comparing names that both stand for one artist (a tag and the
    catalogue, two spellings of one act), never a dedup key."""
    folded = artist_name_key(text)
    if not folded.isascii():
        decomposed = unicodedata.normalize("NFKD", folded)
        folded = " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())
    return folded[4:] if folded.startswith("the ") and len(folded) > 4 else folded


def dedupe_credit_names(names) -> list:
    """credit names in order, a later spelling of an earlier credit dropped"""
    seen, out = set(), []
    for name in names or ():
        key = credit_name_key(name)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(name)
    return out


_NON_ALNUM_RE = re.compile(r'[^a-z0-9]')


def normalize_key(text: str) -> str:
    """normalize_for_comparison, then every non-alphanumeric character
    dropped: 'AC/DC' and 'ACDC', 'The   Beatles' and 'the beatles' key the
    same. the search library-check's ownership key, and artists.name_key."""
    return _NON_ALNUM_RE.sub('', normalize_for_comparison(text or ''))


# one mark typed as several characters. musicbrainz writes alt\u2010J with a
# real hyphen and 98\u00b0 with a degree sign, a tag or a catalogue writes
# alt-J and 98\u00ba (the ordinal sign), and each spelling became its own
# artist (#1797, #2321). only marks that are the same mark go here: letters
# and other punctuation stay, so two names that differ by a real character
# are still two names. an em dash stays out on purpose, it's usually a
# separator. a change here changes every stored ``lib2_artists.name_key``:
# bump NAME_FOLD_VERSION and the start re-keys them once.
NAME_FOLD_VERSION = 2
_NAME_FOLD = {
    **dict.fromkeys(map(ord, "\u00ba\u02da"), "\u00b0"),
    **dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2212\ufe63\uff0d"), "-"),
    **dict.fromkeys(map(ord, "\u2018\u2019\u201b\u02bc\u2032\uff07"), "'"),
    **dict.fromkeys(map(ord, "\u201c\u201d\u201f\u2033\uff02"), '"'),
}


def fold_marks(text: str) -> str:
    """every spelling of one mark becomes one character, nothing else
    changes. a grouping key, not a display name: callers keep the original."""
    if not text:
        return text or ''
    return text.translate(_NAME_FOLD)

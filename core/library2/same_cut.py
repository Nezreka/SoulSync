"""One recording whose cut only one side names.

A playlist has "Sandstorm", 3:45. The file on disk is called "Sandstorm (Radio
Edit)": on the single the long version stands beside it, so the name has to say
which one it is. The matcher by name keeps the two apart, and it must: the
radio edit of another song is two minutes shorter than the song it was cut
from.

The length tells. The same artist, titles that differ only by words naming the
cut, and the same length within three seconds: one recording. It is asked when
nothing in the library carries the title itself.

Words that name another take are never left out. A live take or a remix is
another recording, and an instrumental has the song's own length.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("library2.same_cut")

#: two copies of one recording are never further apart
TOLERANCE_MS = 3000
#: over the bar of everybody who asks, under a match that has the title too
CONFIDENCE = 0.9
_SAME_ARTIST = 0.9

_WORDS = frozenset(
    "radio single album lp original main video full length short edit edited mix version ver cut"
    " mono stereo digital digitally remaster remastered clean explicit inch 7".split())
_YEAR = re.compile(r"(?:19|20)\d{2}")
_BRACKETS = re.compile(r"\s*[\(\[\{]([^\(\)\[\]\{\}]*)[\)\]\}]")
_DASH_TAIL = re.compile(r"\s+[-\u2013\u2014]\s+([^-\u2013\u2014]+)$")
_BARE_TAIL = re.compile(r"(?<=\w)\s+(?:radio|single|album|original)\s+(?:edit|version|mix|cut)$", re.IGNORECASE)


def _names_a_cut(text: str) -> bool:
    """nothing but words for the cut, the mastering or its year"""
    folded = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    words = re.findall(r"\w+", folded)
    return (any(word in _WORDS and not word.isdigit() for word in words)
            and all(word in _WORDS or _YEAR.fullmatch(word) for word in words))


def without_cut(title: Any) -> str:
    """``title`` without the parts that only name its cut: "Song - Radio Edit"
    and "Song (Original Mix) [2011 Remaster]" are "Song", "Song (Live)" and
    "Song (Tiesto Edit)" stay what they are"""
    text = " ".join(str(title or "").split())
    while text:
        shorter = _BRACKETS.sub(lambda m: "" if _names_a_cut(m.group(1)) else m.group(0), text)
        tail = _DASH_TAIL.search(shorter)
        if tail and _names_a_cut(tail.group(1)):
            shorter = shorter[:tail.start()]
        shorter = _BARE_TAIL.sub("", shorter).strip()
        if not shorter or shorter == text:
            break
        text = shorter
    return text


def _ms(value: Any) -> int:
    try:
        return max(0, int(float(value or 0)))
    except (TypeError, ValueError, OverflowError):
        return 0


def same_cut(title: Any, duration_ms: Any, other: Any, other_ms: Any) -> bool:
    """the two titles are one but for the name of the cut, and equally long.
    False when a length is missing: the names alone say nothing here."""
    one_ms, two_ms = _ms(duration_ms), _ms(other_ms)
    if not one_ms or not two_ms or abs(one_ms - two_ms) > TOLERANCE_MS:
        return False
    one, two = without_cut(title), without_cut(other)
    if one == " ".join(str(title or "").split()) and two == " ".join(str(other or "").split()):
        return False  # neither names a cut: that question is the title's alone
    from core.library2.importer import dedup_title_key
    key = dedup_title_key(one)
    return bool(key) and key == dedup_title_key(two)


def find_same_cut(db: Any, title: Any, artist: Any, duration_ms: Any, *, server_source: Optional[str] = None,
                  album: Any = None, candidates: Optional[Iterable[Any]] = None) -> Tuple[Any, float]:
    """The library's copy of a song under another name of its cut, as
    ``(track, confidence)``; ``(None, 0.0)`` when there is none.

    For after ``check_track_exists`` found nothing. ``candidates`` are the
    artist's tracks when the caller has them already."""
    if not _ms(duration_ms) or not str(title or "").strip() or not str(artist or "").strip():
        return None, 0.0
    try:
        from core.library2.guest_versions import is_other_song

        def of(tracks: Optional[Iterable[Any]], name: str) -> List[Any]:
            return [t for t in tracks or () if same_cut(title, duration_ms, t.title, t.duration)
                    and db._score_artist_similarity(name, t) >= _SAME_ARTIST
                    and not is_other_song(db, title, t)]

        def asked(name: str) -> List[Any]:
            found: List[Any] = []
            for form in db._library_artist_forms(db._get_artist_variations(name)):
                found.extend(of(db.search_tracks(title=without_cut(title), artist=form, limit=100,
                                                 server_source=server_source), name))
            return found

        found = of(candidates, str(artist)) or asked(str(artist))
        if not found:
            # the library may file the artist under another of their names
            for alias in db._cached_artist_alias_names(str(artist)):
                found = asked(alias)
                if found:
                    break
        if not found:
            return None, 0.0
        wanted = db._normalize_for_comparison(str(album)) if album else ""
        best = min(found, key=lambda t: (getattr(t, "server_id_known", None) is False,
                                         bool(wanted) and not db._on_album(t, wanted),
                                         abs(_ms(t.duration) - _ms(duration_ms))))
        logger.info("'%s' by %s is in the library as '%s' (same length)", title, artist, best.title)
        return best, CONFIDENCE
    except Exception as exc:  # noqa: BLE001 - no answer leaves the song missing, as before
        logger.debug("same cut lookup for %r skipped: %s", title, exc)
        return None, 0.0


__all__ = ["CONFIDENCE", "TOLERANCE_MS", "find_same_cut", "same_cut", "without_cut"]

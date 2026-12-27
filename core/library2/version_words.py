"""The version words in a track title: what makes "Song (Live)" a different
recording from "Song".

Two lists, for two questions. ``RECORDING`` is the narrow one: words that
name another recording (a live take, a remix, a radio edit). A remaster or
an explicit/clean tag is the same recording and stays out, so a catalogue
spelling "Song - Remastered 2009" still meets a download called "Song".
``DEDUP_3_6_1`` is the list 3.6.1's Single/Album Dedup refused to pair on
(core/repair_jobs/single_album_dedup.py at 18a85ee31^1), kept as it was so
the duplicate detector that replaced it pairs exactly what it paired.
"""

from __future__ import annotations

import re
from typing import Any, FrozenSet, Pattern

from core.acceleration import ratio
from core.text.title_match import SPED_UP_RE, another_number, another_version, maybe_another_cut, names_apart

RECORDING: Pattern[str] = re.compile(
    r"\b(live|acoustic|unplugged|remix|remixed|rmx|demo|instrumental|karaoke|"
    r"radio edit|radio version|single edit|album edit|extended|"
    r"a\s?cappella|spee?d[\s-]*up|slowed|reverb|club mix|dub mix|vip mix)\b",
    re.IGNORECASE,
)

DEDUP_3_6_1: Pattern[str] = re.compile(
    r"\b(live|acoustic|remix|remixed|demo|instrumental|radio edit|extended|karaoke|"
    r"a\s?cappella|remaster(?:ed)?|deluxe|bonus|stripped|unplugged|orchestral|"
    r"sped up|slowed|reverb|clean|explicit|mono|stereo|alternate|alt\.?\s*(?:version|mix)|"
    r"club mix|dub mix|vip mix|edit)\b",
    re.IGNORECASE,
)


def version_words(title: str, pattern: Pattern[str] = RECORDING) -> FrozenSet[str]:
    """the version words ``title`` carries, lower-cased, spaces folded"""
    return frozenset(" ".join(SPED_UP_RE.sub("sped up", m.group(1).lower()).split())
                     for m in pattern.finditer(title or ""))


def versions_differ(one: str, two: str, pattern: Pattern[str] = RECORDING) -> bool:
    """the two titles name different versions of a song"""
    return version_words(one, pattern) != version_words(two, pattern)


def names_another_version(has: Any, title: Any) -> bool:
    """``title`` is another recording's or edition's than ``has``: "Song" for
    "Song (Instrumental)" (a playlist wanting the instrumental lost it, #2549),
    "Song (X Remix)" or "Song 2" for "Song". a provider may spell a title
    another way, it never makes another thing of the row"""
    has, title = str(has or ""), str(title or "")
    return bool(has and title) and (versions_differ(has, title) or another_version(has, title)
                                    or another_number(has, title))


_GUEST: Pattern[str] = re.compile(r"[\(\[]\s*(?:feat|ft|featuring|with)\b[^\)\]]*[\)\]]|\s(?:feat\.?|ft\.?|featuring)\s.*$",
                                  re.IGNORECASE)
_REMASTER: Pattern[str] = re.compile(r"\b(?:\d{4}\s+(?:digital(?:ly)?\s+)?)?remaster(?:ed)?(?:\s+\d{4})?\b", re.IGNORECASE)

_EDITION: Pattern[str] = re.compile(
    r"[\(\[][^\)\]]*\b(?:deluxe|expanded|edition|bonus|anniversary|explicit|reissue)\b[^\)\]]*[\)\]]", re.IGNORECASE)


def renames(has: Any, title: Any) -> bool:
    """would ``title`` give the row another name instead of spelling the one it
    ``has``? A source corrects how a title is written, it never replaces it,
    adds to it or takes from it: "Night Ferry" for "Harbour", the release with
    both songs, "Harbour (Deep Mix)" or "Harbour Remixes". A guest, a
    remaster and an edition ("(Deluxe)") are no other name, "Track 8" is none yet, and a title in another
    script can't be told"""
    from core.imports.reassign_album import is_placeholder_title
    from core.matching.script_compat import is_cross_script_mismatch
    has, title = str(has or ""), str(title or "")
    if not (has and title) or is_placeholder_title(has) or is_cross_script_mismatch(has, title):
        return False
    one, other = (re.findall(r"\w+", _plain(_REMASTER.sub(" ", _EDITION.sub(" ", _GUEST.sub(" ", text)))))
                  for text in (has, title))
    if sorted(one) == sorted(other):
        return False
    return (names_another_version(has, title) or maybe_another_cut(has, title) or names_apart(has, title)
            or ratio("".join(one), "".join(other)) < 0.85)


def _plain(title: str) -> str:
    """as typed on a keyboard without accents"""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", title.casefold()) if not unicodedata.combining(c))


# a bracketed part, or a " - " tail, of a title
_BRACKETED: Pattern[str] = re.compile(r"\s*[\(\[\{]([^\(\)\[\]\{\}]*)[\)\]\}]")
_DASH_TAIL: Pattern[str] = re.compile(r"\s+[-–—]\s+(.+)$")


def _fold(title: str) -> str:
    import unicodedata
    return " ".join(unicodedata.normalize("NFKC", title or "").casefold().split())


def without_version_qualifier(title: str, pattern: Pattern[str] = RECORDING) -> str:
    """``title`` with every bracketed part or " - " tail that names a version
    taken out: "Song (Toy Shop) (Instrumental)" is "Song (Toy Shop)".
    a version word in the song's own name ("Live Forever") stays."""
    text = _BRACKETED.sub(lambda m: "" if pattern.search(m.group(1)) else m.group(0), title or "")
    tail = _DASH_TAIL.search(text)
    if tail and pattern.search(tail.group(1)):
        text = text[:tail.start()]
    return text.strip()


def drops_version_qualifier(fuller: Any, plain: Any, pattern: Pattern[str] = RECORDING) -> bool:
    """``plain`` is ``fuller`` with its version qualifier dropped and nothing
    else changed: "Song (Instrumental)" and "Song". a different song that only
    shares a version word ("Live Forever" and "Wonderwall") is not (#2549)."""
    if not fuller or not plain:
        return False
    fuller, plain = str(fuller), str(plain)
    stripped = _fold(without_version_qualifier(fuller, pattern))
    return stripped != _fold(fuller) and stripped == _fold(plain)

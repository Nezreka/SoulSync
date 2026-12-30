"""Whose record a MusicBrainz artist is, judged by the names the record lists (#2974).

A search by name answers with the closest thing MusicBrainz has. The loose one
matches single words and calls its best hit 100, so "Lucky White" came back as
Barry White, "Dazmiere Jones" as George Jones and "El" as El-P, and the match
kept them: half of its score was MusicBrainz's own. In one library of 65,000
artists 940 held a plain stranger's id, and 1,850 a near miss nothing spoke for.

It doesn't stay with the id. The record's other names are stored with it, and
they say under whose name a download is filed (``core/imports/library_names``),
which rows are one artist (``dedup_repair``), whose releases are news. And the
real Barry White never gets his id, somebody holds it.

So a record has to answer to the library's name:

  * ``NAME``: it is called that, spelling aside (``names_agree``);
  * ``LISTED``: one of its other names is that. One word of its own name
    ("Davis" for Miles Davis) is a search help, no name, unless MusicBrainz
    says they perform under it ("6ix9ine" for Tekashi 6ix9ine);
  * ``CLOSE``: nearly that ("Infraction Music" and Infraction, "Brenda Mayer"
    and Brendan Mayer). Both kinds of pair exist, so only an owned album in
    the record's catalogue says which this is;
  * ``STRANGER``: somebody else.

The rules are in docs/library-v2-data-flow.md, "Is this really it?".
"""

from __future__ import annotations

import re
from core.acceleration import ratio as sequence_ratio
from typing import Any, Iterable, List

NAME, LISTED, CLOSE, STRANGER = "name", "listed", "close", ""

#: a match an owned album proved, written into its cache row: without the
#: album the names alone would undo it
BY_ALBUM = "_by_album"
#: a refusal only an owned album could turn, asked without one
ASK_WITH_ALBUMS = "_ask_with_albums"
#: a cached list of other names whose record was held to the rule above
CHECKED = "_checked"
#: how alike two names have to be to be near misses of each other
_ALIKE = 0.85


def _spellings(name: Any) -> List[str]:
    """"Yablonsky, Dmitry" is Dmitry Yablonsky, sorted"""
    text = " ".join(str(name or "").split())
    if not text:
        return []
    parts = [part.strip() for part in text.split(",")]
    if len(parts) == 2 and all(parts):
        return [text, f"{parts[1]} {parts[0]}"]
    return [text]


def other_names(record: Any) -> List[str]:
    """every name a record lists beside its own"""
    record = record if isinstance(record, dict) else {}
    out = _spellings(record.get("sort-name"))
    for alias in record.get("aliases") or []:
        if isinstance(alias, dict):
            out += _spellings(alias.get("name")) + _spellings(alias.get("sort-name"))
        else:
            out += _spellings(alias)
    return list(dict.fromkeys(out))


def performing_names(record: Any) -> List[str]:
    """the other names MusicBrainz says the artist performs under, the
    legal ones, the search hints and the ones it says nothing about left out"""
    aliases = record.get("aliases") if isinstance(record, dict) else None
    return [spelling for alias in aliases or []
            if isinstance(alias, dict) and alias.get("type") == "Artist name"
            for spelling in _spellings(alias.get("name"))]


def _one_agrees(name: Any, others: Iterable[str]) -> bool:
    """``names_agree`` with one of them, the romanized forms last"""
    from core.library2.artist_id_names import _keys, names_agree
    others, mine = list(others), _keys(name)
    return (any(mine & _keys(other) for other in others)
            or any(names_agree(other, name) for other in others))


def _words(name: Any) -> List[str]:
    from core.text.normalize import artist_name_key
    return re.sub(r"[^\w\s]", " ", artist_name_key(str(name or ""))).split()


def _is_part_of(name: Any, whole: Any) -> bool:
    """the words of ``name`` stand in a row in the longer ``whole``"""
    short, long_ = _words(name), _words(whole)
    return 0 < len(short) < len(long_) and any(
        long_[i:i + len(short)] == short for i in range(len(long_) - len(short) + 1))


def _is_close(name: Any, other: Any) -> bool:
    from core.library2.artist_id_names import distinct_markers
    if distinct_markers(name) != distinct_markers(other):
        return False            # "Kanye West Tribute Band" is nearly nobody
    if _is_part_of(name, other) or _is_part_of(other, name):
        return True
    a, b = "".join(_words(name)), "".join(_words(other))
    return bool(a and b) and sequence_ratio(a, b) >= _ALIKE


def one_word_of(name: Any, whole: Any) -> bool:
    """"Davis" of Miles Davis, "The Beatles" and "Beatles" are one name"""
    return len(_words(name)) == 1 and _is_part_of(name, whole) and not _one_agrees(name, [str(whole)])


def how_it_answers(artist_name: Any, own_name: Any, others: Iterable[str] = (),
                   performs_as: Iterable[str] = ()) -> str:
    """``NAME``, ``LISTED``, ``CLOSE`` or ``STRANGER`` (see the module).
    ``performs_as``: the ones of ``others`` known to be a stage name"""
    others = [other for other in others if other]
    own = _spellings(own_name)
    if _one_agrees(artist_name, own):
        return NAME
    if _one_agrees(artist_name, performs_as):
        return LISTED
    if _one_agrees(artist_name, others):
        return CLOSE if any(one_word_of(artist_name, name) for name in own) else LISTED
    # "White" brings no "Lucky White" any nearer to Barry White
    whole = own + [other for other in others if not any(one_word_of(other, name) for name in own)]
    return CLOSE if any(_is_close(artist_name, name) for name in whole) else STRANGER


def record_answers(artist_name: Any, record: Any) -> str:
    """``how_it_answers`` for a MusicBrainz search hit or artist record"""
    record = record if isinstance(record, dict) else {}
    return how_it_answers(artist_name, record.get("name"), other_names(record), performing_names(record))


def nothing_to_read(artist_name: Any, own_name: Any, others: Iterable[str] = ()) -> bool:
    """the record is written in another script and lists no name in the
    artist's own, so its names say neither yes nor no (Sawano Hiroyuki
    beside a bare 澤野弘之)"""
    from core.matching.script_compat import has_strong_nonlatin, is_cross_script_mismatch
    if not is_cross_script_mismatch(str(artist_name or ""), str(own_name or "")):
        return False
    script = has_strong_nonlatin(str(artist_name or ""))
    return all(has_strong_nonlatin(other) != script for other in others if other)


def may_be(artist_name: Any, own_name: Any, others: Iterable[str] = (),
           performs_as: Iterable[str] = ()) -> bool:
    """is a stored answer still one by its names: the artist's own, or
    nothing the names could tell"""
    others = list(others)
    return (how_it_answers(artist_name, own_name, others, performs_as) in (NAME, LISTED)
            or nothing_to_read(artist_name, own_name, others))


def proving_titles(titles: Iterable[Any]) -> List[str]:
    """the album titles that can say whose they are: every second artist has
    a "Greatest Hits" """
    from core.discovery.album_pref import on_a_hits_album
    return [str(title) for title in titles or [] if title and not on_a_hits_album({"album": str(title)})]

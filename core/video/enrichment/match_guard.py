"""when a title search may name a library title, and when it may not.

the matcher used to take TMDB's first search hit for the server's title. a
search ranks by popularity, so "The Super" (2018, an imdb id on the row and
the year in the file name) came back as The Super Mario Galaxy Movie, and
every surface showed the wrong film.

the rules, Radarr/Plex style:
- an imdb or tvdb id the row already has wins: the matcher asks TMDB by that
  id before it ever searches by name.
- the year is the row's, else the one in the file or folder name, and a hit
  more than a year off is a different title.
- the name has to be the same name (normalized, or the original title, or an
  alias), never just a name that starts the same.
- unsure means no match. a not_found row waits for a person, a guess shows
  the wrong film forever.

pure helpers, no network, no db: the clients and the repair job call these.
"""

from __future__ import annotations

import os
import re
from typing import Any, Callable, Iterable, Optional

from core.video.release_parse import extract_title, normalize_title, title_region_year

# a title the library writes with its year: "Doctor Who (2005)"
_YEAR_SUFFIX = re.compile(r"^(.*?\S)[\s.]*\(\s*((?:19|20)\d{2})\s*\)\s*$")
# path segments that never name a title
_SEASON_DIR = re.compile(r"^(season|series|staffel|saison|temporada|specials?)\b[\s._-]*\d*$", re.I)


def _int_year(v: Any) -> Optional[int]:
    try:
        y = int(str(v).strip()[:4])
    except (TypeError, ValueError):
        return None
    return y if 1870 <= y <= 2100 else None


def split_title_year(title: Any):
    """("Doctor Who", 2005) for "Doctor Who (2005)", (title, None) otherwise"""
    t = str(title or "").strip()
    m = _YEAR_SUFFIX.match(t)
    if m:
        return m.group(1).strip(), int(m.group(2))
    return t, None


def title_key(title: Any) -> str:
    return normalize_title(split_title_year(title)[0])


def same_title(a: Any, b: Any) -> bool:
    """the same name, not one that starts the same: "The Super" is never
    "The Super Mario Galaxy Movie". folds case, accents, punctuation and a
    leading article, and squeezed spacing ("Spiderman" / "Spider-Man")."""
    ka, kb = title_key(a), title_key(b)
    if not ka or not kb:
        return False
    return ka == kb or ka.replace(" ", "") == kb.replace(" ", "")


def any_same_title(title: Any, names: Iterable[Any]) -> bool:
    return any(same_title(title, n) for n in (names or ()) if n)


def years_agree(ours: Any, theirs: Any) -> bool:
    """one year either way is the same title (a december film dated the next
    year, a festival year vs the release). unknown on either side agrees."""
    a, b = _int_year(ours), _int_year(theirs)
    return a is None or b is None or abs(a - b) <= 1


def path_year(title: Any, paths: Iterable[Any], *, include_file: bool = True) -> Optional[int]:
    """the year a file or folder name gives the title, or None.

    only from a segment whose own name IS the title ("The.Super.2018.WEB-DL"
    for The Super), so a year in some other folder ("Movies 2020") never
    counts. a show passes include_file=False: an episode's file name carries
    its air date ("The.Daily.Show.2024.01.08"), not the show's year."""
    key = title_key(title)
    for p in paths or ():
        segs = [s for s in re.split(r"[\\/]+", str(p or "")) if s.strip()]
        if not segs:
            continue
        if include_file:
            segs[-1] = os.path.splitext(segs[-1])[0]
        else:
            segs = segs[:-1]
        # the file and the few folders above it, nearest first
        for seg in reversed(segs[-4:]):
            if _SEASON_DIR.match(seg.strip()):
                continue
            y = title_region_year(seg)
            # "1923 (2022)": the title's own number is not its year
            if y and str(y) != key and same_title(title, extract_title(seg)):
                return y
    return None


def resolve_year(year: Any, title: Any, paths: Iterable[Any] = (), *,
                 include_file: bool = True) -> Optional[int]:
    """the row's year, else the one its files are named with"""
    return (_int_year(year) or split_title_year(title)[1]
            or path_year(title, paths, include_file=include_file))


def candidate_names(c: dict) -> list:
    out = [c.get("title"), c.get("original_title")]
    out += list(c.get("aliases") or [])
    return [n for n in out if n]


def pick_candidate(title: Any, year: Any, candidates: list,
                   alt_titles: Optional[Callable[[Any], Iterable[str]]] = None,
                   max_alt_lookups: int = 3):
    """the id of the one search result that is this title, or None.

    ``candidates``: [{id, title, original_title, year, aliases?}] in the
    provider's order. a result counts when its name is the same name and its
    year is within one of ours. with no year to check, only a name that one
    result alone carries counts (three films called Halloween is a guess).
    ``alt_titles(id)`` may fetch a result's other names, for a few results
    whose year fits when none carries the name (a film filed under its
    english name, tmdb listing it under the original)."""
    want_year = _int_year(year)
    base = split_title_year(title)[0]
    if not title_key(base):
        return None
    named = [c for c in candidates
             if c.get("id") is not None and any_same_title(base, candidate_names(c))]
    if want_year is not None:
        fits = [c for c in named if _int_year(c.get("year")) is not None
                and years_agree(want_year, c.get("year"))]
        if not fits and alt_titles is not None:
            looked = 0
            for c in candidates:
                if looked >= max_alt_lookups:
                    break
                if c.get("id") is None or c in named or _int_year(c.get("year")) is None \
                        or not years_agree(want_year, c.get("year")):
                    continue
                looked += 1
                try:
                    names = list(alt_titles(c["id"]) or [])
                except Exception:   # noqa: BLE001 - an alias lookup only ever adds a match
                    names = []
                if any_same_title(base, names):
                    fits.append(c)
        if len(fits) == 1:
            return fits[0]["id"]
        exact = [c for c in fits if _int_year(c.get("year")) == want_year]
        return exact[0]["id"] if len(exact) == 1 else None
    return named[0]["id"] if len(named) == 1 else None


def judge_match(title: Any, year: Any, imdb_id: Any, ident: dict) -> str:
    """is the TMDB title ``ident`` (parse_title_identity's shape: name,
    original_name, year, aliases, translations, imdb_id) this library row?

    'ok' when the imdb ids agree, or the name and the year do (a server's
    imdb id is sometimes off by one title while the match is right).
    'wrong' when the years are more than one apart, or the imdb ids
    disagree and the name does too. 'unsure' for the rest, which is left
    alone."""
    if not ident:
        return "unsure"
    ours = str(imdb_id or "").strip()
    theirs = str(ident.get("imdb_id") or "").strip()
    if ours and theirs and ours == theirs:
        return "ok"
    names = [ident.get("name"), ident.get("original_name"),
             *(ident.get("aliases") or []), *(ident.get("translations") or [])]
    name_ok = any_same_title(title, names)
    y, ty = _int_year(year), _int_year(ident.get("year"))
    if y is not None and ty is not None and not years_agree(y, ty):
        return "wrong"
    if name_ok:
        return "ok"
    if ours and theirs:
        return "wrong"
    return "unsure"


def match_args(kind: str, info: dict):
    """(year, {imdb_id, tvdb_id}) for a client's match() call, from a row's
    title/year/ids/paths (enrichment_next and the *_match_info lookups)."""
    info = info or {}
    year = resolve_year(info.get("year"), info.get("title"), info.get("paths") or (),
                        include_file=(kind == "movie"))
    hints = {"imdb_id": info.get("imdb_id")}
    if kind != "movie":
        hints["tvdb_id"] = info.get("tvdb_id")
    return year, {k: v for k, v in hints.items() if v not in (None, "")}


__all__ = ["match_args", "split_title_year", "title_key", "same_title", "any_same_title", "years_agree",
           "path_year", "resolve_year", "pick_candidate", "judge_match"]

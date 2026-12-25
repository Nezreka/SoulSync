"""Map the files inside a downloaded season pack onto the episodes they are.

This is the video twin of the music side's staging shortcut
(:mod:`core.downloads.staging` + ``album_bundle_dispatch``), and it is worth
being explicit about what is borrowed and what is deliberately different,
because copying the music design wholesale would be a bug.

**Borrowed — the shape.** A pack download does not import anything. It fills a
folder, and then the ORDINARY per-episode path claims files out of that folder
one at a time. The music album bundle works exactly this way: it stages the
album, marks the batch ``staged``, and then *deliberately does not early-return*
so the per-track flow runs and each track pulls its own file. That keeps one
import path — tagging, ffprobe verification, template rename, DB insert — rather
than growing a second one that drifts.

**Borrowed — the loud failure.** Music learned this the hard way (#706/#708): a
staged file that silently failed to match produced "download the album, stage the
files, never claim them, re-add to the wishlist", a loop that was impossible to
diagnose from logs. So every unclaimed file here carries a REASON, and the caller
is expected to log it.

**Deliberately different — no fuzzy matching.** Music has to score title/artist
similarity because audio filenames are unreliable. Episode files are not: they
declare ``S01E03``, or a date, or an absolute number, and
:func:`core.video.release_parse.parse_release` already reads all three. So this
matches STRUCTURALLY and exactly. Porting music's 0.75-similarity threshold would
risk filing episode 4 as episode 3 — a silent mis-shelving that a library never
forgives and that nobody notices until they watch it.

Pure: no filesystem, no DB, no network. The caller supplies the file list.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional

# Containers worth importing. Anything else in a pack (nfo, jpg, txt, srt) is
# not an episode; subtitles ride along with their video via the existing
# sidecar handling, not through here.
VIDEO_EXTS = frozenset({".mkv", ".mp4", ".avi", ".m4v", ".mov", ".ts", ".wmv", ".mpg", ".mpeg"})

# Names that mean "not the episode". 'sample' is the classic trap: a 30-second
# sample sits beside the real file, parses to the same SxxExx, and is smaller — so
# without this the pack would import the sample and call it done.
#
# These are matched STRUCTURALLY, never as bare substrings, because several of them
# are also ordinary English that shows are named in: a substring test refuses every
# episode of *Bonus Family* and of Ricky Gervais's *Extras*, and refuses everything
# under a download dir called /mnt/extras. See _dir_is_junk / _name_is_junk.
_JUNK_PARTS = ("sample", "samples", "extra", "extras", "featurette", "featurettes",
               "trailer", "trailers", "behind the scenes", "deleted scenes",
               "bonus", "bonus features", "proof", "screens")

# Below this a "video file" is a sample or a stub, whatever it claims to be.
MIN_EPISODE_BYTES = 32 * 1024 * 1024      # 32 MB

# Where the episode number sits in a name — everything AFTER it is release detail
# ('.1080p.WEB.sample'), everything before is the show's own title.
_EPISODE_TOKEN = re.compile(
    r"(?i)(?:s\d{1,3}[\s._-]?e\d{1,4}|\b\d{1,2}x\d{2,3}\b|"
    r"\b(?:season|saison|staffel|temporada|stagione)[\s._-]?\d{1,2}[\s._-]+(?:episodes?|ep\.?)[\s._-]*\d{1,3}\b|"
    r"\b(?:episodes?|ep\.?)[\s._-]*\d{1,3}\b|\be\d{2,3}\b)"
)
# Standalone episode number inside a known season pack ('Blade Runner 2099 E01.mkv',
# 'E01E02.mkv', 'E01-E02.mkv', 'E01-02.mkv'). Word-bounded so it never fires inside
# words or codecs (HEVC, WEB, REPACK) and only applied when season context is known.
_BARE_EXX = re.compile(
    r"(?<![A-Za-z0-9])E(\d{1,3})((?:[-.\s]?E\d{1,3})+|-\d{1,3}(?![\dp]))?(?![A-Za-z0-9])",
    re.I,
)
_FOLDER_SEASON = re.compile(
    r"(?i)(?:\bS(\d{1,3})\b|\b(?:season|saison|staffel|temporada|stagione)[\s._-]?(\d{1,2})\b)"
)
_SEGMENT_SPLIT = re.compile(r"[.\s_\-\[\]()]+")


def _segments(text: str) -> set:
    return {s for s in _SEGMENT_SPLIT.split(str(text or "").lower()) if s}


def _dir_is_junk(path: str) -> Optional[str]:
    """A junk marker as a WHOLE directory name. Releases label these folders exactly
    — 'Sample', 'Extras', 'Featurettes', 'Behind The Scenes' — so an exact match is
    both sufficient and safe. Matching loosely here would condemn every file under a
    library folder that merely happens to contain the word."""
    parts = str(path or "").replace("\\", "/").split("/")[:-1]
    for d in parts:
        low = d.strip().lower()
        if low in _JUNK_PARTS:
            return low
    return None


def _name_is_junk(path: str) -> Optional[str]:
    """A junk marker in the FILENAME, read only AFTER the episode number.

    Position is the whole discriminator. 'Show.S01E01.sample.mkv' carries the marker
    in the release detail that follows the numbering — that is a sample. 'Bonus.
    Family.S01E01.mkv' carries it in the title that precedes the numbering — that is
    the show's name. A file with no numbering at all ('trailer.mkv') is read whole,
    since there is no title/detail boundary to respect."""
    stem = os.path.splitext(os.path.basename(str(path or "")))[0]
    hit = _EPISODE_TOKEN.search(stem)
    tail = stem[hit.end():] if hit else stem
    segs, low = _segments(tail), tail.lower()
    for marker in _JUNK_PARTS:
        if " " in marker:
            if marker in low:
                return marker
        elif marker in segs:
            return marker
    return None


def _is_junk(path: str) -> Optional[str]:
    return _dir_is_junk(path) or _name_is_junk(path)


def _ext(path: str) -> str:
    return os.path.splitext(str(path or ""))[1].lower()


def classify_file(path: Any, size_bytes: Any = None) -> Optional[str]:
    """Why this file cannot be an episode, or None if it could be.

    Returned as a REASON rather than a bool so the caller can log what it
    skipped — a pack that imports nothing must be able to say why."""
    p = str(path or "")
    if not p:
        return "empty path"
    if _ext(p) not in VIDEO_EXTS:
        return "not a video file (%s)" % (_ext(p) or "no extension")
    junk = _is_junk(p)
    if junk:
        return "looks like a sample or extra ('%s')" % junk
    try:
        if size_bytes is not None and int(size_bytes) < MIN_EPISODE_BYTES:
            return "only %.1f MB — too small to be an episode" % (int(size_bytes) / 1048576.0)
    except (TypeError, ValueError):
        pass
    return None


def _season_from_dirs(filename: str) -> Optional[int]:
    """Infer season number from parent directory names (e.g. 'Season 1/Show E01.mkv')."""
    parts = str(filename or "").replace("\\", "/").split("/")[:-1]
    for folder in reversed(parts):
        m = _FOLDER_SEASON.search(folder)
        if m:
            raw = m.group(1) or m.group(2)
            try:
                return int(raw)
            except (TypeError, ValueError):
                continue
    return None


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _coerce_season(want_season: Any) -> Optional[int]:
    if want_season is None:
        return None
    try:
        return int(want_season)
    except (TypeError, ValueError):
        return None


# a special, an OVA or OAD, named so: never an absolute-numbered episode
_SPECIAL_NAME = re.compile(r"(?i)(?<![a-z])(?:specials?|ova|oad|christmas|xmas)(?![a-z])")

# 'Ergo Proxy S01 - 03 VF-VOSTFR [1080p]': the season, a dash, the episode
# (#2862). never a resolution ('S01 - 1080p') or a range of seasons
_SEASON_DASH_EP = re.compile(r"(?i)(?<![a-z0-9])S(\d{1,2})\s*[-\u2013]\s*(\d{1,3})(?![\dp]|\s*[-\u2013]\s*S\d)")
# '07 - Les fruits du magnolier': a pack file that starts with its number
_LEADING_EP = re.compile(r"^(\d{1,3})(?:\s*[-\u2013.]\s+|\s+-\s*)(?=\D)")
# 'Hellsing Ultimate 10': a pack file that ends with its number, once its
# [tags] are off. a year in brackets ('Show 2 (2003)') ends with ')', so it
# never reads as episode 2 (#2764). 'Show - 12' is an anime's absolute
# number, which only the show's list can place (#2764): not read here
_TRAILING_EP = re.compile(r"(?<=[A-Za-z])\s+(\d{1,3})$")
_TAGS = re.compile(r"\s*\[[^\]]*\]")
# a release group up front or a year in the name: anime naming ('[SubsPlease]
# Frieren (2023) - 01', 'Show (2019) - 12'), numbered by the show's list
_ANIME_NAMING = re.compile(r"^\s*\[|[(\[](?:19|20)\d\d[)\]]")


def episode_keys_for(filename: Any, *, want_season: Any = None,
                     air_dates: Optional[Dict[str, tuple]] = None,
                     absolute_map: Optional[Dict[int, tuple]] = None) -> List[tuple]:
    """Every (season, episode) this filename claims — usually one, sometimes two.

    A multi-episode file (``S01E01E02``) genuinely IS both episodes, so it
    claims both; the existing parser already reports the span. Season-pack files
    that omit the season prefix (``Blade Runner 2099 E01.mkv``, ``Episode 02.mkv``)
    inherit the season from their parent directory (``Season 1/``) or the pack's
    ``want_season``. Daily and anime naming are resolved through the caller's
    maps rather than guessed at here."""
    from core.video.release_parse import has_absolute_episode, parse_release
    raw_path = str(filename or "")
    base = os.path.basename(raw_path)
    parsed = parse_release(base)
    season, ep = parsed.get("season"), parsed.get("episode")

    if season is not None and ep is None:
        m = _SEASON_DASH_EP.search(base)
        if m and int(m.group(1)) == season and int(m.group(2)) > 0:
            ep = int(m.group(2))

    if ep is not None and season is not None:
        end = parsed.get("episode_end") or ep
        if end < ep:
            end = ep
        return [(season, n) for n in range(ep, end + 1)]

    # Episode number present without season (e.g. 'Show Episode 01.mkv'):
    # use parent folder season or the pack's known want_season.
    fallback_season = _season_from_dirs(raw_path)
    if fallback_season is None:
        fallback_season = _coerce_season(want_season)

    if ep is not None and fallback_season is not None:
        end = parsed.get("episode_end") or ep
        if end < ep:
            end = ep
        return [(fallback_season, n) for n in range(ep, end + 1)]

    # Daily series: the air date IS the identity ('Show.2026.07.08...').
    if parsed.get("air_date") and air_dates:
        hit = air_dates.get(parsed["air_date"])
        if hit:
            return [hit]

    # Anime: scene numbering is absolute with no season. never for a dated
    # name (its date's digits aren't an episode: a date the list doesn't know
    # stays unplaced), nor a special or an OVA ('Christmas Special 2' is not
    # the real '- 02', #2764)
    if absolute_map and not parsed.get("air_date") and not _SPECIAL_NAME.search(base):
        # only the numbers the name carries are worth asking about: a
        # thousand-episode show times a thousand-file pack is a million
        # checks otherwise
        for absolute in sorted({int(x) for x in re.findall(r"\d{1,4}", base)}):
            key = absolute_map.get(absolute)
            if key is not None and has_absolute_episode(base, absolute):
                return [key]

    # Season-pack bare E01 / E01E02 / E01-02 (only when season context is known,
    # so unseasoned loose files never guess season 1).
    if fallback_season is not None and not parsed.get("is_season_pack"):
        stem = os.path.splitext(base)[0]
        bm = _BARE_EXX.search(stem)
        if bm:
            first = int(bm.group(1))
            tail = bm.group(2)
            last = int(re.findall(r"\d+", tail)[-1]) if tail else first
            if last < first:
                last = first
            return [(fallback_season, n) for n in range(first, last + 1)]

    # a pack file named by its number alone, at the front ('07 - Title') or
    # the end ('Show 10'), when the season is known from its folder or the
    # pack (#2862). never a special, a dated name or a season's own name
    if (fallback_season is not None and season is None and not absolute_map
            and not parsed.get("is_season_pack") and not parsed.get("air_date")
            and not _SPECIAL_NAME.search(base) and not _ANIME_NAMING.search(base)):
        stem = os.path.splitext(base)[0]
        m = _LEADING_EP.match(stem) or _TRAILING_EP.search(_TAGS.sub("", stem).strip())
        if m and int(m.group(1)) > 0:
            return [(fallback_season, int(m.group(1)))]

    # A bare 'S01' with no episode is the pack itself, not an episode.
    return []


# Where an extra goes inside the show's folder: the local extras folder names
# Plex and Jellyfin both read (#2764). A sample, proof or screens file is not
# an extra; those are still skipped.
_EXTRA_FOLDERS = {
    "featurette": "Featurettes", "featurettes": "Featurettes",
    "behind the scenes": "Behind The Scenes", "deleted scenes": "Deleted Scenes",
    "trailer": "Trailers", "trailers": "Trailers",
    "extra": "Other", "extras": "Other", "bonus": "Other", "bonus features": "Other",
}

# a pack's movie folder: 'Films', 'Movies', 'Film' ... (#2764)
_MOVIE_DIRS = frozenset({"film", "films", "movie", "movies", "filme", "peliculas",
                         "películas", "les films"})


_NOT_EXTRAS = frozenset({"sample", "samples", "proof", "screens"})


def extra_folder(path: Any) -> Optional[str]:
    """The extras folder a pack file belongs in ('Featurettes', 'Other' ...),
    or None when it isn't an extra (a sample, an episode, anything else).
    A sample anywhere in it ('Extras/Sample/x.mkv', 'Extras/x.sample.mkv')
    is still a sample."""
    p = str(path or "")
    dirs = [d.strip().lower() for d in p.replace("\\", "/").split("/")[:-1]]
    if any(d in _NOT_EXTRAS for d in dirs) or _name_is_junk(p) in _NOT_EXTRAS:
        return None
    junk = _is_junk(p)
    return _EXTRA_FOLDERS.get(junk) if junk else None


def _in_movie_dir(path: str) -> bool:
    parts = str(path or "").replace("\\", "/").split("/")[:-1]
    return any(d.strip().lower() in _MOVIE_DIRS for d in parts)


_BRACKETS = re.compile(r"\[[^\]]*\]")
# ' - 01', ' - 1071', ' - 05v2' : an anime / absolute episode number, never a movie
# (' - 2002' is a year: 'Spider-Man - 2002.mkv')
_NUMBERED_TAIL = re.compile(r"\s-\s(?!(?:19|20)\d\d(?!\d))\d{1,4}(?:v\d)?(?=\s|$|\(|\[)")
# a pack with more year-named files than this outside a Films folder is an
# unnumbered episode run, not a few movies: those stay unplaced
MAX_LOOSE_MOVIES = 3


def movie_guess(path: Any) -> Optional[Dict[str, Any]]:
    """{title, year, in_movie_dir} when a pack file with no episode number
    looks like a movie: a title and a year in its name ('South Park Bigger
    Longer and Uncut (1999).mkv'), or any file in a 'Films' folder. A dated
    daily episode ('Show.2024.03.05') is not a movie. None otherwise."""
    from core.video.release_parse import extract_title, parse_release
    base = os.path.basename(str(path or ""))
    # release-group and hash tags ('[SubsPlease] ', ' [ABCD1234]') aren't the title
    stem = _BRACKETS.sub(" ", os.path.splitext(base)[0]).strip()
    if _NUMBERED_TAIL.search(stem):
        return None          # 'One Piece (1999) - 1071': an episode by its number
    parsed = parse_release(stem)
    if parsed.get("air_date") or parsed.get("episode") is not None:
        return None
    in_dir = _in_movie_dir(str(path or ""))
    year = parsed.get("year")
    title = extract_title(stem) if year else ""
    if not title and in_dir:
        title = extract_title(stem) or stem
    if not title or not (year or in_dir):
        return None
    return {"title": title.strip(" -_.([{"), "year": year, "in_movie_dir": in_dir}


def _inside(path: Any, root: Any) -> str:
    """The part of ``path`` that belongs to the PACK — everything above the pack
    folder is the user's own directory layout and must not be read for junk
    markers. Without this a download dir at ``/mnt/extras`` marks every episode an
    extra, and the show *Bonus Family* can never be imported at all."""
    p = str(path or "")
    if not root:
        return p
    r = str(root).replace("\\", "/").rstrip("/")
    norm = p.replace("\\", "/")
    return norm[len(r) + 1:] if norm.startswith(r + "/") else p


def _says_episode(path: Any) -> bool:
    """the name says which episode it is ('S01E03', 'S01 - 03', 'E03'), not
    only a number that may be one ('Show 10', '07 - Title')"""
    from core.video.release_parse import parse_release
    base = os.path.basename(str(path or ""))
    return (parse_release(base).get("episode") is not None or bool(_SEASON_DASH_EP.search(base))
            or bool(_BARE_EXX.search(os.path.splitext(base)[0])))


def _before_number(path: Any, numbers: Iterable[Any]) -> str:
    """what a file's name says before its number, tags off: 'hellsingultimate'
    for 'Hellsing Ultimate 10.mkv', '' for '07 - Title.mkv'. ``numbers``:
    what the number may be, the first one the name carries counts"""
    stem = _TAGS.sub(" ", os.path.splitext(os.path.basename(str(path or "")))[0])
    head = stem
    for n in numbers:
        hits = [] if n is None else list(
            re.finditer(r"(?<![^\W_])0*%d(?:v\d+)?(?![^\W_])" % int(n), stem))
        if hits:
            head = stem[:hits[-1].start()]
            break
    return "".join(c for c in head.lower() if c.isalnum())


def map_pack(files: Iterable[Any], *, want_season: Any = None, root: Any = None,
             air_dates: Optional[Dict[str, tuple]] = None,
             absolute_map: Optional[Dict[int, tuple]] = None,
             numbering: Optional[Dict[tuple, tuple]] = None) -> Dict[str, Any]:
    """Assign a pack's files to episodes.

    ``numbering`` is a show whose packs are numbered another way than TMDB
    (core.video.pack_numbering, #2861): ``{(pack s, pack e): (s, e)}``. A
    file's own SxxEyy is read through it before anything else, so
    ``want_season`` and the result are TMDB's numbers. A file numbered by
    that order but not in it is skipped, never placed by its raw numbers.

    ``files`` = [{"path", "size_bytes"}, ...]. Returns
    ``{"claimed": {(s, e): {...}}, "skipped": [{"path", "why"}], "movies": [...],
    "extras": [...]}``: ``movies`` are files with no episode number that name a
    title and a year (or sit in a 'Films' folder), ``extras`` are featurettes,
    bonus and the like with the extras folder they go in (#2764). ``root`` is the
    pack folder; the sample/extras check is scoped inside it, because the folders
    ABOVE it are the user's own layout and say nothing about the release.

    A skip that could still be a real episode the pack did not place (no episode
    number in its name, or another season) also carries ``"unplaced": True``, so
    a caller deciding whether the pack's folder is finished with can tell it
    from a sample, an extra or a smaller duplicate.

    Two rules earn their place:

    * **Largest wins a contested episode.** Packs routinely carry a sample or a
      duplicate that parses to the same numbers; the real episode is the big
      one. Music's staging picks by similarity score, which has no equivalent
      here — size is the honest signal. Between files that carry only a number,
      the one named like the rest of the pack comes first: 'Show Movie 1' is
      bigger than 'Show 01' and still not episode 1 (#3010).
    * **A wrong-season file is skipped, not re-homed.** A pack of season 2 that
      contains a stray season 1 file must not quietly file it, because the
      caller asked for one season and the wishlist rows it will satisfy are
      that season's."""
    claimed: Dict[tuple, Dict[str, Any]] = {}
    skipped: List[Dict[str, str]] = []
    movies: List[Dict[str, Any]] = []
    extras: List[Dict[str, Any]] = []
    numbered: Dict[str, int] = {}     # how many files share a name before their number
    contested: Dict[tuple, List[Dict[str, Any]]] = {}
    counted = {key: n for n, key in (absolute_map or {}).items()}

    for entry in (files or []):
        if isinstance(entry, dict):
            path, size = entry.get("path"), entry.get("size_bytes")
        else:
            path, size = entry, None
        inside = _inside(path, root)
        why = classify_file(inside, size)
        folder = extra_folder(inside) if why and _ext(str(path or "")) in VIDEO_EXTS else None
        if folder:
            # an extra: unless it is numbered as a special ('Bonus/Show S00E03'),
            # it goes into the show's extras folder, not nowhere (#2764)
            keys = episode_keys_for(path, want_season=None)
            if keys and all(k[0] == 0 for k in keys):
                why = None
            else:
                extras.append({"path": str(path), "size_bytes": size, "folder": folder})
                continue
        if why:
            skipped.append({"path": str(path or ""), "why": why})
            continue

        # the file's own numbering first; the show's date and absolute lists
        # only for a file that has none, and never in a movie folder (#2764).
        # with another numbering the wanted season is TMDB's, so it can't
        # stand in for a season the file's name leaves out (#2861)
        hint = None if numbering else want_season
        keys = episode_keys_for(path, want_season=hint)
        named = bool(keys) and _says_episode(path)
        if keys and numbering:
            # season 0 that the order doesn't list stays a special as named
            missing = [k for k in keys if k not in numbering and k[0] != 0]
            if missing:
                skipped.append({"path": str(path), "unplaced": True,
                                "why": "S%02dE%02d isn't in the order this show's packs "
                                       "are numbered by" % missing[0]})
                continue
            keys = [numbering.get(k, k) for k in keys]
        if not keys and not _in_movie_dir(inside):
            keys = episode_keys_for(path, want_season=hint,
                                    air_dates=air_dates, absolute_map=absolute_map)
        if not keys:
            guess = movie_guess(inside)
            if guess:
                # a movie inside a show pack ('Films/South Park (1999).mkv'):
                # the caller looks it up and files it as a movie (#2764)
                movies.append({"path": str(path), "size_bytes": size, **guess})
                continue
            skipped.append({"path": str(path), "why": "no episode number in the filename",
                            "unplaced": True})
            continue

        if want_season is not None:
            try:
                wanted = int(want_season)
            except (TypeError, ValueError):
                wanted = None
            if wanted is not None:
                # specials (season 0) ride along with any season: they are
                # the show's, and season 0 is where they go (#2764)
                off = [k for k in keys if k[0] != wanted and k[0] != 0]
                if off and len(off) == len(keys):
                    skipped.append({"path": str(path),
                                    "why": "season %s, but this pack is season %s" % (off[0][0], wanted),
                                    "unplaced": True})
                    continue
                keys = [k for k in keys if k[0] in (wanted, 0)]

        if not named:
            like = _before_number(path, (counted.get(keys[0]), keys[0][1]))
            numbered[like] = numbered.get(like, 0) + 1
        for key in keys:
            if not named:
                contested.setdefault(key, []).append(
                    {"path": str(path), "size_bytes": size, "like": like})
            prev = claimed.get(key)
            if prev is None:
                claimed[key] = {"path": str(path), "size_bytes": size, "named": named}
                continue
            # Contested. a file that names its SxxEyy beats one read off the
            # show's list, whatever their sizes; between equals the bigger
            # wins. a loser read off the show's list may be anything (a movie,
            # a special): kept, unplaced. two files that both name the episode
            # are a copy and its duplicate: the smaller one is done with
            if named != bool(prev.get("named")):
                wins = named
                why = "S%02dE%02d is named by another file" % key
            else:
                try:
                    wins = int(size or 0) > int(prev.get("size_bytes") or 0)
                except (TypeError, ValueError):
                    wins = False
                why = "another file for S%02dE%02d was larger" % key
            loser = str(path) if not wins else str(prev["path"])
            if wins:
                claimed[key] = {"path": str(path), "size_bytes": size, "named": named}
            skip = {"path": loser, "why": why}
            if not (named and prev.get("named")):
                skip["unplaced"] = True
            skipped.append(skip)

    # several files with only a number for one episode: the one named like the
    # rest of the pack, then the bigger
    for key, rivals in contested.items():
        held = claimed.get(key)
        if len(rivals) < 2 or not held or held.get("named"):
            continue
        best = max(rivals, key=lambda r: (numbered.get(r["like"], 0), _int(r["size_bytes"])))
        if best["path"] == held["path"]:
            continue
        for s in skipped:
            if s["path"] == best["path"]:
                s.update(path=held["path"], why="S%02dE%02d is another file, named like the rest of the pack" % key)
        claimed[key] = {"path": best["path"], "size_bytes": best["size_bytes"], "named": False}

    loose = [m for m in movies if not m.get("in_movie_dir")]
    if len(loose) > MAX_LOOSE_MOVIES:
        # many year-named files with no number: episodes whose numbering we
        # can't read, not movies. the old unplaced skip, no TMDB lookups
        for m in loose:
            skipped.append({"path": m["path"], "why": "no episode number in the filename",
                            "unplaced": True})
        movies = [m for m in movies if m.get("in_movie_dir")]
    return {"claimed": claimed, "skipped": skipped, "movies": movies, "extras": extras}


def unclaimed_episodes(claimed: Dict[tuple, Any], wanted: Iterable[tuple]) -> List[tuple]:
    """Wanted episodes the pack did NOT supply — these fall through to an
    ordinary per-episode search, exactly as an unmatched track does on the
    music side. Returning them (rather than assuming a pack is complete) is
    what keeps a partial pack from silently leaving gaps."""
    have = set(claimed or {})
    return [k for k in (wanted or []) if k not in have]


def _ctx_of(dl: Any) -> Dict[str, Any]:
    ctx = (dl or {}).get("search_ctx")
    if isinstance(ctx, str):
        try:
            ctx = json.loads(ctx or "{}")
        except (ValueError, TypeError):
            ctx = {}
    return ctx if isinstance(ctx, dict) else {}


def is_pack_download(dl: Any) -> bool:
    """Whether this download row is a PACK — one grab that lands as a folder of
    episodes rather than a single file.

    This matters because the torrent path narrows a finished job to its single
    largest video file before importing. For a pack that means one episode is
    judged and the rest are left on disk, so the row's own importer verdict
    ("Season/complete packs need manual import" / "Missing season/episode info")
    is the only thing standing between a stranded pack and a mis-filed one.

    A row qualifies when it asked for a season or a series, or when it is a show
    grab carrying no episode identity at all — in every one of those cases there
    is no single episode the file could be."""
    dl = dl or {}
    ctx = _ctx_of(dl)
    scope = str(ctx.get("scope") or "").lower()
    kind = str(dl.get("kind") or "").lower()
    if scope in ("season", "series", "pack"):
        return True
    if scope in ("movie", "episode"):
        return False          # an explicit single-item grab is never a pack
    if kind in ("season", "series"):
        return True
    if kind in ("show", "tv"):
        # A show grab with a season but no episode is a season pack; one with
        # neither is a whole-series grab. Either way there is no single episode
        # this file could be, so the folder must be mapped rather than narrowed.
        return ctx.get("episode") is None
    return False


def want_season_of(dl: Any) -> Optional[int]:
    """The season a pack row asked for, or None for a whole-series grab (which
    filters nothing). Kept beside :func:`is_pack_download` so the two always read
    the row the same way."""
    try:
        season = _ctx_of(dl).get("season")
        return None if season is None else int(season)
    except (TypeError, ValueError):
        return None


__all__ = ["map_pack", "episode_keys_for", "classify_file", "unclaimed_episodes",
           "extra_folder", "movie_guess",
           "is_pack_download", "want_season_of", "VIDEO_EXTS", "MIN_EPISODE_BYTES"]

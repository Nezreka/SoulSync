"""The files of a show that gets another season order (#3224): what each is
called then, and moving them all without ever losing one.

Nothing here knows the database. ``renamed`` says where one file goes,
``steps`` puts all the moves in an order in which no file lands on another
(S01E14 becomes S02E01 while S02E01 becomes S02E14), and ``Mover`` walks the
steps, or walks them back.
"""
from __future__ import annotations

import os
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from utils.logging_config import get_logger

logger = get_logger("video.season_order_files")

Number = Tuple[int, int]

_TEMP = ".soulsync-moving"
# "Season 2", "S02", "Staffel 2", "Futurama Season 02": ends in a word and the number
_SEASON_DIR = re.compile(r"^((?:.*[\s._-])?(?:season|series|staffel|saison|temporada|stagione|seizoen|s))"
                         r"([ ._-]*)(0*)(\d+)$", re.IGNORECASE)
_SPECIALS_DIR = re.compile(r"^(specials?|season[ ._-]*0+|s0+)$", re.IGNORECASE)


# ── names ────────────────────────────────────────────────────────────────────

def _like(number: int, text: str) -> str:
    """the number written as wide as the one it takes the place of"""
    return str(int(number)).zfill(len(text))


def swap_number(name: str, old: Sequence[Number], new: Sequence[Number]) -> Optional[str]:
    """a file or folder name with its episode number changed, the rest of it
    as it was: 'Show - S01E14-E15 - Title' to 'Show - S02E01-E02 - Title'.
    ``old`` and ``new`` are all the episodes the file holds, in order. None
    when the name doesn't carry the old number."""
    (s, e), (ns, ne) = old[0], new[0]
    start = None
    for pat in (r"(?<![a-z0-9])(s)(0*%d)([ ._-]*ep?[ ._]?)(0*%d)(?!\d)",
                r"(?<![a-z0-9])()(0*%d)(x)(0*%d)(?!\d)",
                r"(?<![a-z])(season[ ._-]*)(0*%d)([ ._,-]*episode[ ._-]*)(0*%d)(?!\d)"):
        start = re.search(pat % (s, e), name, re.IGNORECASE)
        if start:
            break
    if not start:
        return None
    head, season, mid, episode = start.groups()
    out = name[:start.start()] + head + _like(ns, season) + mid + _like(ne, episode)
    rest = name[start.end():]
    # the other episodes of a double: every one of them ('E14E15', 'E14-E15',
    # '1x14-1x15') or only the last ('E14-E16' for three)
    tail = r"^([ ._]*-?[ ._]*)((?:s0*%d[ ._-]*)?)((?:ep?|(?:0*%d)?x)?)(0*%d)(?![a-z0-9])"
    i = 1
    while i < len(old):
        found = None
        for j in ([i] if i == len(old) - 1 else [i, len(old) - 1]):
            m = re.match(tail % (old[j][0], old[j][0], old[j][1]), rest, re.IGNORECASE)
            # 'S01E01E02': the next number may follow with no gap at all, but
            # then it needs its letter
            if m and (m.group(1) or m.group(2) or m.group(3)):
                found = (j, m)
                break
            m = re.match(r"^()()(ep?)(0*%d)(?!\d)" % old[j][1], rest, re.IGNORECASE)
            if m:
                found = (j, m)
                break
        if not found:
            break
        j, m = found
        again = re.sub(r"\d+", lambda d, j=j: _like(new[j][0], d.group(0)), m.group(2))
        letter = re.sub(r"\d+", lambda d, j=j: _like(new[j][0], d.group(0)), m.group(3))
        out += m.group(1) + again + letter + _like(new[j][1], m.group(4))
        rest = rest[m.end():]
        i = j + 1
    return out + rest


def season_of_dir(name: str) -> Optional[int]:
    """the season a folder is for, None when its name doesn't say"""
    text = str(name or "").strip()
    if _SPECIALS_DIR.match(text):
        return 0
    m = _SEASON_DIR.match(text)
    return int(m.group(4)) if m else None


def season_dir(season: int, have: Iterable[str]) -> str:
    """the folder a season goes in, next to the ones in ``have`` (what the
    show's folder has in it): the one there is, or a new one named alike"""
    have = [str(h) for h in have]
    for h in have:
        if season_of_dir(h) == int(season):
            return h
    if int(season) == 0:
        return "Specials"
    for h in have:
        m = _SEASON_DIR.match(h.strip())
        if m and season_of_dir(h):
            wide = len(m.group(3) + m.group(4))
            return m.group(1) + m.group(2) + str(int(season)).zfill(wide if m.group(3) else 1)
    return "Season %02d" % int(season)


def renamed(path: str, old: Sequence[Number], new: Sequence[Number], *, show_dir: str,
            dirs: Iterable[str], template: Optional[str] = None,
            conforms: bool = False) -> str:
    """where a file goes when its episodes get other numbers. it stays in its
    show's folder.

    ``template`` is the path the naming settings give it with the new
    numbers, ``conforms`` that it is named by them today: then it still is
    afterwards. a file with a name of its own keeps it, only the number
    changes. one whose name doesn't have the old number gets the template's."""
    if conforms and template:
        return template
    folder, name = os.path.split(path)
    swapped = swap_number(name, old, new)
    if swapped is None:
        if not template:
            raise ValueError("no number in the name")
        name = os.path.basename(template)
    else:
        name = swapped
    inside = [p for p in os.path.relpath(folder, show_dir).replace("\\", "/").split("/") if p not in ("", ".")]
    if inside and old[0][0] != new[0][0]:
        inside[0] = season_dir(new[0][0], dirs)
    # 'Season 01/Show.S01E14-GRP/file.mkv': the release's own folder
    inside[1:] = [swap_number(p, old, new) or p for p in inside[1:]]
    return os.path.join(show_dir, *inside, name)


# ── the small files next to a video ──────────────────────────────────────────

def beside(video: str, names: Sequence[str], videos: Iterable[str]) -> List[str]:
    """what belongs to a video in its folder's ``names``: subtitles, its nfo,
    thumbnails, chapter marks. a name that fits a longer video's better
    ('Show S01E01.Extended.srt') is that one's."""
    stem = os.path.splitext(os.path.basename(video))[0]
    stems = [os.path.splitext(v)[0] for v in videos]
    own = set(videos)
    out = []
    for n in names:
        rest = n[len(stem):]
        if n in own or not n.startswith(stem) or not rest or rest[0] not in ".-":
            continue
        if rest[0] == "-" and not rest.startswith(("-thumb", "-mediainfo")):
            continue
        if any(len(s) > len(stem) and n.startswith(s) and n[len(s):][:1] in (".", "-") for s in stems):
            continue
        out.append(n)
    return out


_NFO_ROOT = re.compile(r"<\s*episodedetails\b", re.IGNORECASE)


def renumber_nfo(text: str, old: Sequence[Number], new: Sequence[Number]) -> Optional[str]:
    """an episode's nfo with the new numbers, None when it has other ones
    than the old in it (it's done already, or it was never right). a double
    episode's file holds one block per episode"""
    if not _NFO_ROOT.search(text):
        return None
    parts = re.split(r"(?=<\s*episodedetails\b)", text, flags=re.IGNORECASE)
    changed = other = False

    def block(part: str) -> str:
        nonlocal changed, other
        s = re.search(r"<season>\s*(\d+)\s*</season>", part, re.IGNORECASE)
        e = re.search(r"<episode>\s*(\d+)\s*</episode>", part, re.IGNORECASE)
        at = (int(s.group(1)), int(e.group(1))) if s and e else None
        if at not in list(old):
            other = other or at is not None
            return part
        to = new[list(old).index(at)]
        changed = True
        part = re.sub(r"(<season>\s*)\d+(\s*</season>)", r"\g<1>%d\g<2>" % to[0], part, count=1, flags=re.IGNORECASE)
        return re.sub(r"(<episode>\s*)\d+(\s*</episode>)", r"\g<1>%d\g<2>" % to[1], part, count=1, flags=re.IGNORECASE)

    out = "".join(block(p) if _NFO_ROOT.match(p) else p for p in parts)
    return out if changed and not other else None


# ── the moves, in an order that works ────────────────────────────────────────

def _key(path: str) -> str:
    # two names that differ only in case are one file on many disks
    return os.path.normpath(path).replace("\\", "/").casefold()


def taken(moves: Sequence[Tuple[str, str]], exists: Callable[[str], bool]) -> List[Tuple[str, str]]:
    """the moves that would land on a file that stays, or on another move's
    target: [(from, to)]"""
    leaving = {_key(a) for a, _b in moves}
    seen: Dict[str, int] = {}
    for _a, b in moves:
        seen[_key(b)] = seen.get(_key(b), 0) + 1
    return [(a, b) for a, b in moves
            if seen[_key(b)] > 1 or (_key(b) not in leaving and exists(b))]


def steps(moves: Sequence[Tuple[str, str]]) -> List[List[str]]:
    """the moves as [[from, to], ...] so that nothing is ever in the way: who
    sits where another goes is moved first, and a ring of them starts with one
    stepping aside. every target is free or some other move's source."""
    todo = {_key(a): (a, b) for a, b in moves if a != b}
    out: List[List[str]] = []
    while todo:
        chain, at = [], next(iter(todo))
        on = set()
        while at in todo and at not in on:
            chain.append(at)
            on.add(at)
            at = _key(todo[at][1])
        aside = None
        if at in on and not (at == chain[-1]):
            # a ring: the last one walked wants the place of ``at``
            aside = todo[at]
            out.append([aside[0], aside[0] + _TEMP])
        for k in reversed(chain):
            a, b = todo.pop(k)
            if aside and (a, b) == aside:
                continue
            out.append([a, b])
        if aside:
            out.append([aside[0] + _TEMP, aside[1]])
    return out


class Mover:
    """walks the steps of a change. ``save(i)`` is called before step i, so a
    change that was cut off is known to have done i steps, maybe i + 1.

    a step is [from, to], or [nfo, old numbers, new numbers, "nfo"] for the
    numbers written inside one."""

    def __init__(self, todo: List[list], save: Callable[[int], None] = lambda i: None,
                 move: Optional[Callable[[str, str], None]] = None):
        from core.video.file_ops import safe_move
        self.todo, self.save, self.move = todo, save, move or safe_move

    def forward(self, tick: Callable[[int], None] = lambda i: None) -> None:
        for i, step in enumerate(self.todo):
            self.save(i)
            self._do(step)
            tick(i + 1)

    def back(self, done: int) -> List[str]:
        """undo the first ``done`` steps, last one first. what can't be put
        back is left where it is and named"""
        stuck = []
        for step in reversed(self.todo[:done]):
            try:
                self._do([step[0], step[2], step[1], "nfo"] if len(step) == 4 else [step[1], step[0]])
            except OSError as exc:
                logger.error("couldn't put %s back: %s", step[0], exc)
                stuck.append(step[0])
        return stuck

    def cut_off_at(self, saved: int) -> int:
        """how many steps a run that stopped had done, ``saved`` being the
        last one it wrote down"""
        if saved >= len(self.todo):
            return len(self.todo)
        step = self.todo[saved]
        if len(step) == 4:
            return saved + 1     # putting the old numbers back twice is once
        return saved + (1 if not os.path.lexists(step[0]) and os.path.lexists(step[1]) else 0)

    def _do(self, step: list) -> None:
        if len(step) == 4:
            _edit_nfo(step[0], step[1], step[2])
            return
        src, dst = step
        if not os.path.lexists(src):
            raise FileNotFoundError("%s isn't there any more" % src)
        if os.path.lexists(dst) and not (_key(src) == _key(dst) and os.path.samefile(src, dst)):
            raise FileExistsError("%s is already there" % dst)
        os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
        if os.path.isdir(src):
            os.rename(src, dst)     # preview thumbnails: a folder, always on the same drive
        else:
            self.move(src, dst)
        try:
            # the season folder nothing is in any more
            if not os.listdir(os.path.dirname(src)):
                os.rmdir(os.path.dirname(src))
        except OSError:
            pass


def _edit_nfo(path: str, old: Any, new: Any) -> None:
    """numbers inside an nfo. a file that can't be read is left: the server
    then goes by the file name"""
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return
    out = renumber_nfo(text, [tuple(x) for x in old], [tuple(x) for x in new])
    if out is None:
        return
    part = path + ".soulsync-part"
    with open(part, "w", encoding="utf-8", newline="") as f:
        f.write(out)
    os.replace(part, path)

"""the library by folder, the way the files lie on the disk: a level at a time,
and everything under a folder in file order (Plexamp 5's listeners asked for it).

it reads only the paths, which have an index of their own, and hops from folder
to folder in it: 6,100 folders in a library of 313,000 songs take 0.2 s.

a folder is named by a short key for the place the music starts ("a1b2c3d4") and
the names below it. where that is on the server isn't told to anybody.
"""

from __future__ import annotations

import bisect
import hashlib
import itertools
import json
import random
import re
import threading
import time
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

SEPARATORS = "/\\"
PAGE = 200
MOST_SONGS = 500
#: how many songs of a folder are asked about before all of them are
SAMPLE = 12
OWN_PATHS_SECONDS = 60.0

_NUMBER = re.compile(r"(\d+)")
_own_paths: Dict[Tuple[Any, ...], Tuple[float, List[str]]] = {}
_lock = threading.Lock()

Allow = Callable[[List[int]], set]


class Gone(LookupError):
    """no such folder (any more), or nothing in it for this profile"""


def natural(name: str) -> List[Tuple[int, Any]]:
    """"2 - b" comes before "10 - a", as in a file manager"""
    return [(0, int(p)) if p.isdigit() else (1, p.casefold()) for p in _NUMBER.split(name) if p]


def _past(prefix: str) -> str:
    """the first text after everything that starts with ``prefix``"""
    return prefix[:-1] + chr(ord(prefix[-1]) + 1) if prefix else "\U0010ffff"


class _Indexed:
    """every path there is, read through its index"""

    def __init__(self, conn: Any):
        self._conn = conn

    def first(self, low: str, high: str) -> Optional[str]:
        row = self._conn.execute(
            "SELECT path FROM lib2_track_files WHERE path >= ? AND path < ? ORDER BY path LIMIT 1", (low, high)).fetchone()
        return row[0] if row else None

    def count(self, low: str, high: str) -> int:
        return self._conn.execute(
            "SELECT COUNT(*) FROM lib2_track_files WHERE path >= ? AND path < ?", (low, high)).fetchone()[0]

    def some(self, low: str, high: str, most: int, mixed: bool = False) -> List[str]:
        return [r[0] for r in self._conn.execute(
            f"SELECT path FROM lib2_track_files WHERE path >= ? AND path < ? ORDER BY {'RANDOM()' if mixed else 'path'} LIMIT ?",
            (low, high, most))]


class _Listed:
    """the paths of a library of one's own: few, and spread over the index"""

    def __init__(self, paths: List[str]):
        self._paths = paths

    def _span(self, low: str, high: str) -> Tuple[int, int]:
        return bisect.bisect_left(self._paths, low), bisect.bisect_left(self._paths, high)

    def first(self, low: str, high: str) -> Optional[str]:
        a, b = self._span(low, high)
        return self._paths[a] if a < b else None

    def count(self, low: str, high: str) -> int:
        a, b = self._span(low, high)
        return b - a

    def some(self, low: str, high: str, most: int, mixed: bool = False) -> List[str]:
        a, b = self._span(low, high)
        return random.sample(self._paths[a:b], min(most, b - a)) if mixed else self._paths[a:min(b, a + most)]


def _source(conn: Any, scope: Any) -> Any:
    """``scope`` is a library scope (core/library_scope.py). a profile with songs
    of its own sees the folders those are in and no others"""
    personal = getattr(scope, "profile_id", None)
    if scope is None or (isinstance(scope, str) and personal is None):
        return _Indexed(conn)
    from core.library2.sql_util import owner_clause
    # its own files have an index by owner, which the general clause stays off
    where = owner_clause(scope, column="f.owner_profile_id")
    if not where:
        return _Indexed(conn)
    if not isinstance(scope, str):
        where = where.replace("+f.", "f.", 1)
    main = next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), "")
    key = (main, str(scope), personal)
    with _lock:
        kept = _own_paths.get(key)
    if kept and time.monotonic() - kept[0] < OWN_PATHS_SECONDS:
        return _Listed(kept[1])
    paths = sorted(r[0] for r in conn.execute(f"SELECT f.path FROM lib2_track_files f WHERE f.path <> ''{where}"))
    with _lock:
        _own_paths[key] = (time.monotonic(), paths)
    return _Listed(paths)


def forget() -> None:
    with _lock:
        _own_paths.clear()


def _split(rest: str) -> Tuple[str, str]:
    """(the first name in ``rest``, the separator after it or "")"""
    at = min((i for i in (rest.find(s) for s in SEPARATORS) if i >= 0), default=-1)
    return (rest, "") if at < 0 else (rest[:at], rest[at])


def _entries(source: Any, prefixes: Sequence[str]) -> Iterator[Tuple[str, str]]:
    """(name, prefix of the folder) for each folder, (path, "") for each file.
    a folder can come twice: "H:\\Music" from one media server, "H:/Music" from another"""
    for prefix in prefixes:
        low, high = prefix, _past(prefix)
        while True:
            path = source.first(low, high)
            if path is None:
                break
            name, sep = _split(path[len(prefix):])
            if sep:
                below = prefix + name + sep
                yield name, below
                low = _past(below)
            else:
                yield path, ""
                low = path + "\0"


def _level(source: Any, prefixes: Sequence[str]) -> Tuple[Dict[str, List[str]], List[str]]:
    folders: Dict[str, List[str]] = {}
    files: List[str] = []
    for name, below in _entries(source, prefixes):
        if below:
            folders.setdefault(name, []).append(below)
        elif name:
            files.append(name)
    return folders, files


def _starts(source: Any) -> List[Tuple[str, str, List[str]]]:
    """(key, name, prefixes) of the places music starts: down from the top until
    there's a choice, so nobody has to open "mnt" and "data" first"""
    out = []

    def down(name: str, path: str, prefixes: List[str]) -> None:
        while True:
            only: Dict[str, List[str]] = {}
            for n, below in _entries(source, prefixes):
                only.setdefault(n if below else "", []).append(below)
                if len(only) > 1 or not below:
                    out.append((hashlib.sha256(path.encode("utf-8", "surrogatepass")).hexdigest()[:8], name or "Music", prefixes))
                    return
            if not only:
                return
            n, prefixes = next(iter(only.items()))
            name, path = n or name, f"{path}/{n}"

    for n, prefixes in sorted(_level(source, [""])[0].items()):
        down(n, n, prefixes)
    return out


def _find(source: Any, where: str) -> Tuple[List[Dict[str, str]], List[str]]:
    """([{name, path}] from the start down to it, its prefixes)"""
    key, *names = where.split("/")
    start = next((s for s in _starts(source) if s[0] == key), None)
    if start is None:
        raise Gone(where)
    trail, prefixes = [{"name": start[1], "path": key}], start[2]
    for name in names:
        prefixes = [p + name + s for p in prefixes for s in SEPARATORS if source.first(p + name + s, _past(p + name + s))]
        if not name or not prefixes:
            raise Gone(where)
        trail.append({"name": name, "path": f"{trail[-1]['path']}/{name}"})
    return trail, prefixes


def _songs_of(conn: Any, wanted: List[str]) -> Dict[str, int]:
    """file to song. a file that's gone or belongs to no song isn't in it"""
    found: Dict[str, int] = {}
    for i in range(0, len(wanted), 2000):
        for path, track in conn.execute(
                "SELECT path, track_id FROM lib2_track_files WHERE path IN (SELECT value FROM json_each(?)) "
                "AND track_id IS NOT NULL AND COALESCE(file_state, 'active') <> 'deleted'", (json.dumps(wanted[i:i + 2000]),)):
            found[path] = int(track)
    return found


def _tracks(conn: Any, paths: Iterable[str]) -> List[int]:
    """the songs of these files, in the same order, each once"""
    wanted = list(paths)
    found = _songs_of(conn, wanted)
    return list(dict.fromkeys(found[p] for p in wanted if p in found))


def _count(source: Any, prefixes: Sequence[str]) -> int:
    return sum(source.count(p, _past(p)) for p in prefixes)


def _allowed(conn: Any, source: Any, folders: List[Tuple[str, List[str]]], allow: Optional[Allow]) -> List[Tuple[str, List[str]]]:
    """the folders with at least one song this profile may hear"""
    if allow is None or not folders:
        return folders
    few = {name: _tracks(conn, [x for p in prefixes for x in source.some(p, _past(p), SAMPLE)]) for name, prefixes in folders}
    ok = allow([i for ids in few.values() for i in ids])

    def heard(name: str, prefixes: List[str]) -> bool:
        if any(i in ok for i in few[name]):
            return True
        return _count(source, prefixes) > SAMPLE and bool(
            allow(_tracks(conn, [x for p in prefixes for x in source.some(p, _past(p), 5000)])))

    return [(n, p) for n, p in folders if heard(n, p)]


def level(conn: Any, where: str = "", *, scope: Any = None, allow: Optional[Allow] = None,
          page: int = 1, search: str = "") -> Dict[str, Any]:
    """one folder: ``folders`` (a page of them) and the ids of the songs that
    lie in it. no ``where`` is the top, which is the music folder itself when
    there's only one"""
    source = _source(conn, scope)
    trail: List[Dict[str, str]] = []
    if not where:
        starts = _starts(source)
        if len(starts) != 1:
            shown = _allowed(conn, source, [(key, prefixes) for key, _, prefixes in starts], allow)
            names = {key: name for key, name, _ in starts}
            rows = [{"name": names[key], "path": key, "songs": _count(source, prefixes)} for key, prefixes in shown]
            return {"name": "", "path": "", "up": [], "folders": rows, "folder_count": len(rows), "pages": 1, "page": 1, "songs": []}
        where = starts[0][0]
    trail, prefixes = _find(source, where)
    folders, files = _level(source, prefixes)
    names = sorted(folders, key=natural)
    if search.strip():
        look = search.strip().casefold()
        names = [n for n in names if look in n.casefold()]
        files = [f for f in files if look in _name(f).casefold()]
    pages = max(1, -(-len(names) // PAGE))
    page = min(max(1, page), pages)
    shown = _allowed(conn, source, [(n, folders[n]) for n in names[(page - 1) * PAGE:page * PAGE]], allow)
    ids: List[int] = []
    if page == 1 and files:
        ids = _tracks(conn, sorted(files, key=lambda f: natural(_name(f))))
        if allow is not None:
            ok = allow(ids)
            ids = [i for i in ids if i in ok]
    if allow is not None and not shown and not ids and pages == 1 and not search.strip():
        raise Gone(where)
    here = trail[-1]
    return {
        "name": here["name"], "path": here["path"], "up": trail[:-1],
        "folders": [{"name": n, "path": f"{here['path']}/{n}", "songs": _count(source, p)} for n, p in shown],
        "folder_count": len(names), "pages": pages, "page": page, "songs": ids,
    }


def _name(path: str) -> str:
    return min((path.rsplit(s, 1)[-1] for s in SEPARATORS), key=len)


def _walk(source: Any, prefixes: Sequence[str], skip: int) -> Iterator[str]:
    """every file below, a folder's own first and then folder by folder. whole
    folders are stepped over by their count, so page 400 costs what page 1 does"""
    folders, files = _level(source, prefixes)
    if skip < len(files):
        yield from sorted(files, key=lambda f: natural(_name(f)))[skip:]
    skip = max(0, skip - len(files))
    for name in sorted(folders, key=natural):
        if skip:
            n = _count(source, folders[name])
            if n <= skip:
                skip -= n
                continue
        yield from _walk(source, folders[name], skip)
        skip = 0


def below(conn: Any, where: str, *, scope: Any = None, allow: Optional[Allow] = None,
          after: int = 0, count: int = 200, mixed: bool = False) -> Tuple[List[int], Optional[int]]:
    """(the songs in a folder and in every folder in it, where to go on). in
    file order, or ``mixed``: a random handful of all of them"""
    source = _source(conn, scope)
    _, prefixes = _find(source, where)
    count = max(1, min(count, MOST_SONGS))
    if mixed:
        paths = [x for p in prefixes for x in source.some(p, _past(p), count * (1 if allow is None else 2), mixed=True)]
        random.shuffle(paths)
        ids = _tracks(conn, paths)
        ok = set(ids) if allow is None else allow(ids)
        return [i for i in ids if i in ok][:count], None
    ids: Dict[int, None] = {}
    at = max(0, after)
    walk = _walk(source, prefixes, at)
    # a folder of songs this profile can't hear is passed, not the end
    while batch := list(itertools.islice(walk, count)):
        found = _songs_of(conn, batch)
        ok = set(found.values()) if allow is None else allow(list(dict.fromkeys(found.values())))
        for path in batch:
            at += 1
            if found.get(path) in ok:
                ids[found[path]] = None
                # a page with doubles in it goes on in the next batch, but never
                # past what was asked: a play of 500 queued 992
                if len(ids) == count:
                    return list(ids), at
    return list(ids), None

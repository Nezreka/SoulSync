"""the music map, ready when somebody opens it.

working it out takes some seconds on a big library, so it's done once and kept
in the data folder, one map for each library (the shared one, and everybody's
own). what's kept is served as it is. at most every ten minutes somebody
opening the map has it compared with the library in the background, and made
again when something changed. the very first time there's nothing to show yet:
the answer then says how far along it is.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.library_scope import Scope, library_scope
from utils.logging_config import get_logger

logger = get_logger("graph.kept_map")

LOOK_AGAIN_S = 600          # compared with the library at most this often
SETTLE_S = 1800             # and made again at most this often for a few new artists
NEIGHBOURS_S = 86400        # new neighbours alone: once a day is plenty
TRY_AGAIN_S = 20            # after a build that failed


class _Clock:
    """our own, so a test can move it without moving everybody's"""
    now = staticmethod(time.time)
    tick = staticmethod(time.monotonic)


clock = _Clock()


class _Map:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.packed: Optional[bytes] = None         # what a browser gets, gzipped
        self.found: Optional[Dict[str, Any]] = None
        self.missing: Optional[Dict[str, Any]] = None
        self.read = False
        self.busy = False
        self.part = 0.0
        self.looked = -1e9
        self.failed = -1e9
        self.error = ""


_maps: Dict[Tuple[str, str], _Map] = {}
_maps_lock = threading.Lock()


def folder() -> Path:
    from core.data_dir import data_path
    return Path(data_path("discovery"))


def scope_name(scope: Scope) -> str:
    """a word for whose library this is, good for a file name"""
    if scope is None:
        return "all"
    person = getattr(scope, "profile_id", None)
    if person is not None:
        return f"{scope}-{int(person)}"
    return re.sub(r"[^a-z0-9]", "", str(scope).lower()) or "shared"


def _map_for(scope: Scope) -> _Map:
    key = (str(folder()), scope_name(scope))
    with _maps_lock:
        return _maps.setdefault(key, _Map())


def _file(scope: Scope, what: str) -> Path:
    return folder() / f"music-map-{scope_name(scope)}{what}.json.gz"


def _read(kept: _Map, scope: Scope) -> None:
    """what's on disk, once. a file that can't be read counts as none"""
    from core.graph.music_map import VERSION
    if kept.read:
        return
    try:
        found = json.loads(gzip.decompress(_file(scope, "").read_bytes()))
        missing = json.loads(gzip.decompress(_file(scope, "-missing").read_bytes()))
        if found.get("v") == VERSION and missing.get("v") == VERSION:
            kept.packed, kept.found, kept.missing = _pack(found), found, missing
    except FileNotFoundError:
        pass
    except (OSError, ValueError, EOFError) as exc:
        logger.info("the kept music map couldn't be read, it's made again: %s", exc)
    kept.read = True


def _put(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    half = path.with_name(path.name + ".part")
    half.write_bytes(data)
    os.replace(half, path)


def _pack(found: Dict[str, Any]) -> bytes:
    shown = {k: v for k, v in found.items() if k != "signature"}
    return gzip.compress(json.dumps({"state": "ready", **shown}, separators=(",", ":")).encode(), 6, mtime=0)


# ── making it ───────────────────────────────────────────────────────────────

def _profiles(scope: Scope) -> Tuple[int, ...]:
    """whose rows of similar artists are read. the worker files the shared
    library's under profile 1; somebody with a library of their own has theirs
    besides. what another profile watches never shows: only rows filed under
    an artist of this library are used"""
    return (1, int(scope)) if isinstance(scope, int) and not isinstance(scope, bool) else (1,)


def make(database: Any, scope: Scope, *, kept: Optional[_Map] = None) -> Dict[str, Any]:
    """work the map out now and keep it"""
    from core.discovery import taste_map
    from core.graph import music_map
    kept = kept or _map_for(scope)

    def tell(part: float) -> None:
        kept.part = max(kept.part, round(part, 2))

    chart = taste_map.current()
    with library_scope(scope), closing(database._get_connection()) as conn:
        _read(kept, scope)
        library = music_map.read_library(conn)
        found = music_map.build(conn, library=library, profiles=_profiles(scope), chart=chart, before=kept.found,
                                tell=tell)
        found["signature"] = music_map.signature(conn, library[0], _chart_name())
        # the map can be looked at while the missing ones are still searched for
        kept.missing, kept.packed, kept.found = None, _pack(found), found
        missing = music_map.find_missing(conn, found, library=library, profiles=_profiles(scope), chart=chart)
    kept.missing = missing
    try:
        _put(_file(scope, ""), gzip.compress(json.dumps(found, separators=(",", ":")).encode(), 6, mtime=0))
        _put(_file(scope, "-missing"), gzip.compress(json.dumps(missing, separators=(",", ":")).encode(), 6, mtime=0))
    except OSError as exc:
        logger.warning("the music map couldn't be kept on disk: %s", exc)
    return found


def _chart_name() -> str:
    from core.discovery import taste_map
    return str(taste_map._about(taste_map.folder()).get("file") or "")


def _changed(database: Any, scope: Scope, found: Dict[str, Any]) -> bool:
    from core.graph import music_map
    was = found.get("signature") or {}
    age = clock.now() - float(found.get("built") or 0)
    with library_scope(scope), closing(database._get_connection()) as conn:
        artists, _releases, _pictures = music_map.read_library(conn)
        now = music_map.signature(conn, artists, _chart_name())
    if now["chart"] != was.get("chart"):
        return True
    if now["ids"] != was.get("ids"):
        grown = abs(now["artists"] - was.get("artists", 0)) > .05 * max(1, was.get("artists", 0))
        return grown or age > SETTLE_S
    return now["similar"] != was.get("similar") and age > NEIGHBOURS_S


def _start(database: Any, scope: Scope, kept: _Map, *, look_first: bool) -> None:
    with kept.lock:
        if kept.busy:
            return
        kept.busy, kept.part = True, 0.0
        kept.looked = clock.tick()

    def run() -> None:
        try:
            if not look_first or _changed(database, scope, kept.found or {}):
                make(database, scope, kept=kept)
            kept.error = ""
        except Exception as exc:  # noqa: BLE001 - said to whoever is waiting
            logger.error("the music map couldn't be made: %s", exc, exc_info=True)
            kept.failed, kept.error = clock.tick(), str(exc) or exc.__class__.__name__
        finally:
            kept.busy = False

    threading.Thread(target=run, name=f"music-map-{scope_name(scope)}", daemon=True).start()


# ── asking for it ───────────────────────────────────────────────────────────

def ask(database: Any, scope: Scope) -> Tuple[str, _Map]:
    """'ready' (it's in the second value), 'building' or 'failed'. starts
    whatever has to be done and never waits for it"""
    kept = _map_for(scope)
    with kept.lock:
        _read(kept, scope)
    now = clock.tick()
    if kept.found is not None:
        if now - kept.looked > LOOK_AGAIN_S and now - kept.failed > LOOK_AGAIN_S:
            _start(database, scope, kept, look_first=True)
        return "ready", kept
    if not kept.busy and now - kept.failed < TRY_AGAIN_S:
        return "failed", kept
    _start(database, scope, kept, look_first=False)
    return "building", kept


def at_hand(scope: Scope) -> Optional[Dict[str, Any]]:
    """the map if it's there already, for whoever would only like to have it"""
    kept = _map_for(scope)
    with kept.lock:
        _read(kept, scope)
    return kept.found


def forget() -> None:
    """drop what's in memory (tests)"""
    with _maps_lock:
        _maps.clear()


def genres_of(found: Dict[str, Any]) -> List[Tuple[str, int]]:
    """the genres on a map and how many artists each has, most first"""
    names = found.get("genres") or []
    counts = [0] * len(names)
    for g in found["artists"].get("genre", []):
        if g >= 0:
            counts[g] += 1
    return sorted(zip(names, counts, strict=True), key=lambda x: (-x[1], x[0]))


__all__ = ["ask", "at_hand", "folder", "forget", "genres_of", "make", "scope_name"]

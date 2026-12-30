"""the pictures of other servers' playlists: the ones you follow, and the ones
in the catalog. no browser here ever asks a stranger's server for one. it's
fetched once a day by this server, by follow_origin's rules, made again as a
plain jpeg and kept.

an address says only the link's key. what's behind it is known from the
follows, and from what the catalog said since the server started."""

from __future__ import annotations

import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from core.player import follow_origin as O
from utils.logging_config import get_logger

logger = get_logger("player.shared_covers")

FRESH_FOR = 24 * 3600.0
AGAIN_AFTER = 900.0             # it had none, or its server didn't answer
UNUSED_FOR = 45 * 24 * 3600.0
MOST_KNOWN = 4000
WAIT_FOR_TURN = 5.0

_KEY = re.compile(r"[0-9a-f]{32}")
_STAMP = re.compile(r"[0-9a-f]{6,16}")

_known: "OrderedDict[str, Tuple[str, str, bool]]" = OrderedDict()
_none: Dict[str, float] = {}            # a key or a server: not before then
_turns: Dict[str, threading.Lock] = {}
_lock = threading.Lock()
_asking = threading.Semaphore(4)
_tidied = 0.0


def address(key: str, stamp: Optional[str] = None) -> str:
    return f"/api/playlist-covers/{key}" + (f"?v={stamp}" if stamp and _STAMP.fullmatch(stamp) else "")


def remember(origin: str, token: str, *, home: bool = False) -> str:
    """a link the catalog named, or somebody pasted, so its picture can be
    asked for. its address"""
    key = O.link_key(origin, token)
    with _lock:
        _known[key] = (origin, token, home)
        _known.move_to_end(key)
        while len(_known) > MOST_KNOWN:
            _known.popitem(last=False)
    return address(key)


def _folder() -> Path:
    from core.playlists.user_playlists import cover_dir
    folder = Path(cover_dir()) / "shared"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _file(key: str) -> Path:
    if not _KEY.fullmatch(key):
        raise ValueError("not a link's key")
    return _folder() / f"{key}.jpg"


def kept(key: str) -> Optional[Path]:
    """the picture as it's kept here, asked for or not"""
    try:
        path = _file(key)
        return path if path.is_file() else None
    except (OSError, ValueError):
        return None


def changed(key: str, stamp: Optional[str]) -> None:
    """what the link says about its picture now: another one is fetched the
    next time somebody looks"""
    if not stamp or not _STAMP.fullmatch(stamp):
        return
    try:
        said = _file(key).with_suffix(".stamp")
        if said.is_file() and said.read_text("ascii", "ignore").strip() == stamp:
            return
        said.write_text(stamp, "ascii")
        path = kept(key)
        if path is not None:
            os.utime(path, (0, 0))
        with _lock:
            _none.pop(key, None)
    except (OSError, ValueError):
        logger.debug("a followed playlist's picture couldn't be marked", exc_info=True)


def _whose(db: Any, key: str) -> Optional[Tuple[str, str, bool]]:
    """(server, token, may it be one at home) behind a key"""
    from core.player import playlist_follows as F
    for row in F.by_link(db, key):
        try:
            return str(row["origin"]), F._token(row), F.may_ask_home(db, row["profile_id"])
        except O.NotRead:
            continue
    with _lock:
        return _known.get(key)


def _waiting(what: str) -> bool:
    with _lock:
        until = _none.get(what)
        if until is not None and time.monotonic() >= until:
            del _none[what]
            until = None
    return until is not None


def _not_before(what: str) -> None:
    with _lock:
        if len(_none) > MOST_KNOWN:
            _none.clear()
        _none[what] = time.monotonic() + AGAIN_AFTER


def _fetch(key: str, origin: str, token: str, home: bool) -> Optional[Path]:
    from core.player.share_cover import jpeg
    try:
        raw = O.read_cover(origin, token, home=home)
    except O.NotRead:
        # nobody waits for the rest of a gone server's pictures
        _not_before(origin)
        return None
    made = jpeg([raw]) if raw else None
    if made is None:
        _not_before(key)
        return None
    path = _file(key)
    tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_bytes(made)
    os.replace(tmp, path)
    return path


def picture(db: Any, key: str) -> Optional[Path]:
    """its file, fetched when there's none or it's a day old. a server that
    doesn't answer leaves the one there is"""
    if not _KEY.fullmatch(key):
        return None
    path = kept(key)
    if path is not None and time.time() - path.stat().st_mtime < FRESH_FOR:
        return path
    if _waiting(key):
        return path
    whose = _whose(db, key)
    if whose is None or _waiting(whose[0]):
        return path
    # one at a time from a server, and a few in all
    with _lock:
        turn = _turns.setdefault(whose[0], threading.Lock())
        if len(_turns) > 500:
            _turns.clear()
    if not turn.acquire(timeout=WAIT_FOR_TURN):
        return path
    try:
        again = kept(key)
        if again is not None and time.time() - again.stat().st_mtime < FRESH_FOR:
            return again
        if _waiting(key) or _waiting(whose[0]) or not _asking.acquire(timeout=WAIT_FOR_TURN):
            return path
        try:
            return _fetch(key, *whose) or path
        finally:
            _asking.release()
    except OSError:
        logger.debug("a playlist's picture couldn't be kept", exc_info=True)
        return path
    finally:
        turn.release()
        _tidy(db)


def _tidy(db: Any) -> None:
    """once a day: pictures nobody has fetched again for weeks go, unless a
    playlist here still shows one"""
    global _tidied
    now = time.time()
    with _lock:
        if now - _tidied < FRESH_FOR:
            return
        _tidied = now
    try:
        for path in _folder().glob("*.jpg"):
            if now - path.stat().st_mtime < UNUSED_FOR or not _KEY.fullmatch(path.stem):
                continue
            with db._get_connection() as conn:
                used = conn.execute("SELECT 1 FROM mirrored_playlists WHERE image_url LIKE ? LIMIT 1",
                                    (f"{address(path.stem)}%",)).fetchone()
            if used is None:
                path.unlink(missing_ok=True)
                path.with_suffix(".stamp").unlink(missing_ok=True)
    except Exception:  # noqa: BLE001 - tidying never costs anybody a picture
        logger.debug("old playlist pictures couldn't be tidied", exc_info=True)


def forget() -> None:
    with _lock:
        _known.clear()
        _none.clear()
        _turns.clear()


__all__ = ["address", "changed", "forget", "kept", "picture", "remember"]

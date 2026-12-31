"""a drive that went to sleep starts while the page is still being read.

an external drive or a NAS stops its disks after a while, and the first play
after that waited 13 to 19 seconds for them (Dec 29 2026). every player asks for
a title's extras when its page opens, and only then: that's when a bit of the
file is read, in the background. who lets their disks sleep on purpose and
doesn't want that switches it off in the player's settings (Converting).
"""

from __future__ import annotations

import random
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("player.wake")

# read a moment ago: the disk is up
AWAKE_FOR_S = 120.0
# a share that hangs holds a thread of ours, never more than this many
MOST_AT_ONCE = 3
PIECE = 256 * 1024
#: the test suite turns this off
ON = True

_lock = threading.Lock()
_lately: Dict[str, float] = {}
_reading: set = set()


def _files(conn: Any, kind: str, item_id: int) -> List[Tuple[str, Optional[int]]]:
    """what Play would open. for a show an episode beside the one seen last:
    a season sits on one disk"""
    if kind == "movie":
        sql = ("SELECT relative_path, size_bytes FROM media_files WHERE movie_id = ? "
               "ORDER BY COALESCE(size_bytes, 0) DESC LIMIT 1")
    else:
        sql = ("SELECT f.relative_path, f.size_bytes FROM episodes e JOIN media_files f ON f.episode_id = e.id "
               "WHERE e.show_id = ? ORDER BY COALESCE(e.last_viewed_at, '') DESC, "
               "e.season_number = 0, e.season_number, e.episode_number LIMIT 1")
    return [(str(r[0]), r[1]) for r in conn.execute(sql, (int(item_id),)).fetchall() if r[0]]


def _read_a_bit(path: str, size: Optional[int]) -> None:
    """from somewhere inside: the beginning may still be in memory, and that
    wakes nothing"""
    with open(path, "rb") as f:
        f.seek(random.randrange(max(1, int(size or 0) - PIECE)))  # noqa: S311 - any place will do
        f.read(PIECE)


def _wake(db: Any, kind: str, item_id: int) -> None:
    from core.video.path_resolver import resolve_video_file_path, video_base_dirs
    conn = db._get_connection()
    try:
        files = _files(conn, kind, item_id)
    finally:
        conn.close()
    for name, size in files:
        began = time.monotonic()
        path = resolve_video_file_path(name, video_base_dirs(db), size_bytes=size)
        if not path:
            continue        # the media server's, or not there right now
        _read_a_bit(path, size)
        took = time.monotonic() - began
        if took > 2:
            logger.info("a drive was asleep: %.0f seconds that Play won't wait for", took)


def page_opened(db: Any, kind: str, item_id: int) -> bool:
    """somebody opened this movie's or show's page. True: its drive is being woken"""
    from core.player import hwaccel
    if not ON or kind not in ("movie", "show") or not hwaccel.settings().get("wake_drives", True):
        return False
    key, now = f"{kind}:{item_id}", time.monotonic()
    with _lock:
        if now - _lately.get(key, -AWAKE_FOR_S) < AWAKE_FOR_S or len(_reading) >= MOST_AT_ONCE:
            return False
        if len(_lately) > 500:
            _lately.clear()
        _lately[key] = now
        _reading.add(key)

    def run() -> None:
        try:
            _wake(db, kind, item_id)
        except Exception:  # noqa: BLE001 - Play finds out by itself
            logger.debug("couldn't wake the drive of %s", key, exc_info=True)
        finally:
            with _lock:
                _reading.discard(key)

    threading.Thread(target=run, name="wake-drive", daemon=True).start()
    return True

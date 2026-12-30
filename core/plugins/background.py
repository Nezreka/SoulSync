"""what plugins do without anybody waiting: hear events, run on a schedule, and
the daily look for newer ones.

one thread, started with the first plugin that needs it. events wait in a line
of their own, so an import or a download never waits for a plugin.
"""

from __future__ import annotations

import os
import queue
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple

from core.plugins import host, installer, store
from core.plugins import manifest as M
from utils.logging_config import get_logger

logger = get_logger("plugins.background")

LINE = 200                  # events waiting. more than that and new ones are left out
EVENT_S, TICK_S = 30.0, 300.0
LOOK_S = 60.0               # how often the schedules are looked at

# what a plugin hears of an event: names, counts and our ids. never where a file is
HEARD = ("artist", "title", "album", "album_name", "album_artist", "track_number", "year", "genre", "quality", "source",
         "reason", "track_count", "playlist_name", "playlist_id", "total_tracks", "completed_tracks", "failed_tracks",
         "matched_tracks", "synced_tracks", "added", "removed", "old_count", "new_count", "new_tracks",
         "added_to_wishlist", "server_type", "isrc", "musicbrainz_track_id", "musicbrainz_album_id",
         "musicbrainz_artist_id")
IDS = {"lib2_track_id": "track_id", "lib2_album_id": "album_id", "lib2_artist_id": "artist_id"}

_line: "queue.Queue[Tuple[str, Dict[str, Any], int]]" = queue.Queue(maxsize=LINE)
_lock = threading.Lock()
_keeper: Optional[threading.Thread] = None
_wanted: Optional[frozenset] = None         # events a plugin that is on wants. None: not read yet


def _db() -> Any:
    from database.music_database import get_database
    return get_database()


def changed() -> None:
    """a plugin came, went, or was switched: read again who wants what"""
    global _wanted
    _wanted = None
    start()


def _listeners(db: Any, event: str) -> List[Dict[str, Any]]:
    return [p for p in store.that_can(db, "events") if event in p["manifest"].get("events", [])]


def heard(event: str, data: Mapping[str, Any], owner: Any = None) -> None:
    """called for every event of the server. costs nothing when nobody listens"""
    global _wanted
    if event not in M.EVENTS:
        return
    try:
        wanted = _wanted
        if wanted is None:
            wanted = _wanted = frozenset(e for p in store.that_can(_db(), "events") for e in p["manifest"]["events"])
        if event not in wanted or host.safe_mode():
            return
        about: Dict[str, Any] = {k: str(data[k])[:300] for k in HEARD if data.get(k) not in (None, "")}
        about.update({mine: int(data[k]) for k, mine in IDS.items() if str(data.get(k) or "").isdigit()})
        _line.put_nowait((event, about, owner if isinstance(owner, int) and owner > 0 else 0))
        start()
    except queue.Full:
        logger.debug("a plugin is behind with its events, one left out")
    except Exception:  # noqa: BLE001 - whoever sent it goes on
        logger.debug("event %s not passed on to plugins", event, exc_info=True)


def _tell(db: Any, event: str, data: Dict[str, Any], owner: int) -> None:
    """``owner``: whose event it is. 0: the server's own, and nobody's to keep back"""
    off = store.off_for(db, owner) if owner else set()
    for plugin in _listeners(db, event):
        if plugin["id"] in off:
            continue
        try:
            host.call(db, plugin, "event", [event, data], profile=owner or 1, seconds=EVENT_S, check=lambda _out: None,
                      lane=host.ASIDE)
        except (host.Stopped, host.Broken) as exc:
            host.note(plugin["id"], f"{event}: {exc}")


def due(plugin: Mapping[str, Any], now: float) -> bool:
    every = M.EVERY.get(plugin["manifest"].get("every", ""), 0)
    # a clock that was put back must not hold it for years
    return bool(every) and not 0 <= now - plugin["ran_at"] < every


def tick(db: Any, plugin: Mapping[str, Any]) -> None:
    store.ran(db, plugin["id"], time.time())        # before: one that ends the server doesn't do it in a circle
    try:
        said = host.call(db, plugin, "tick", [], profile=1, seconds=TICK_S, lane=host.ASIDE,
                         check=lambda out: str(out)[:200] if out else "")
        host.note(plugin["id"], f"its schedule ran{': ' + said if said else ''}")
    except (host.Stopped, host.Broken) as exc:
        host.note(plugin["id"], f"its schedule: {exc}")


def _round(db: Any) -> None:
    if host.safe_mode():
        return
    for plugin in store.that_can(db, "schedule"):
        if due(plugin, time.time()):
            tick(db, plugin)
    installer.find_newer(db)


def _keep() -> None:
    try:
        installer.mend()
    except OSError:
        logger.warning("an install that was cut off couldn't be put back", exc_info=True)
    look = 0.0
    while True:
        try:
            try:
                event, data, owner = _line.get(timeout=max(0.1, look - time.monotonic()))
                _tell(_db(), event, data, owner)
            except queue.Empty:
                pass
            if time.monotonic() >= look:
                look = time.monotonic() + LOOK_S
                _round(_db())
        except Exception:  # noqa: BLE001 - the next round tries again
            logger.exception("plugins: round failed")
            time.sleep(1)


def start() -> None:
    """on a server that has plugins, and never in a test or a script"""
    global _keeper
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    with _lock:
        if _keeper is None and store.every(_db()):
            _keeper = threading.Thread(target=_keep, daemon=True, name="Plugins")
            _keeper.start()

"""what plugins do without anybody waiting: hear events, run on a schedule, and
the daily look for newer ones.

one thread, started with the first plugin that needs it. events wait in a line
of their own, so an import or a download never waits for a plugin. what people
play has a second one: lights that follow a movie can't wait for a schedule.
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
LIVE_S, SWEEP_S = 10.0, 15.0

# what a plugin hears of an event: names, counts and our ids. never where a file is
HEARD = ("artist", "title", "album", "album_name", "album_artist", "track_number", "year", "genre", "quality", "source",
         "reason", "track_count", "playlist_name", "playlist_id", "total_tracks", "completed_tracks", "failed_tracks",
         "matched_tracks", "synced_tracks", "added", "removed", "old_count", "new_count", "new_tracks",
         "added_to_wishlist", "server_type", "isrc", "musicbrainz_track_id", "musicbrainz_album_id",
         "musicbrainz_artist_id", "message", "kind")
IDS = {"lib2_track_id": "track_id", "lib2_album_id": "album_id", "lib2_artist_id": "artist_id"}

_line: "queue.Queue[Tuple[str, Dict[str, Any], int]]" = queue.Queue(maxsize=LINE)
_live: "queue.Queue[Tuple[str, Dict[str, Any], int, str]]" = queue.Queue(maxsize=LINE)
_newest: Dict[Tuple[int, str], Dict[str, Any]] = {}     # the last thing each player did
_lock = threading.Lock()
_keeper: Optional[threading.Thread] = None
_listener: Optional[threading.Thread] = None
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
    return [p for p in store.that_can(db, "events") if event in hears(p)]


def hears(plugin: Mapping[str, Any]) -> List[str]:
    """what people play is only for the ones an admin allowed that"""
    return [e for e in plugin["manifest"].get("events", [])
            if e not in M.PLAYBACK or "asks:playing" in plugin["allowed"]]


def wanted(event: str) -> bool:
    """does any plugin that is on want to hear this? costs nothing after the first time"""
    global _wanted
    now = _wanted
    if now is None:
        now = _wanted = frozenset(e for p in store.that_can(_db(), "events") for e in hears(p))
    return event in now and not host.safe_mode()


def live(event: str, about: Dict[str, Any], owner: int, screen: str = "") -> None:
    """something about what ``owner`` plays (core/plugins/players.py)"""
    if screen:
        _newest[(owner, screen)] = about
    try:
        _live.put_nowait((event, about, owner, screen))
    except queue.Full:
        logger.debug("a plugin is behind with what is played, one left out")
    start()


def heard(event: str, data: Mapping[str, Any], owner: Any = None) -> None:
    """called for every event of the server. costs nothing when nobody listens"""
    if event not in M.EVENTS or event in M.PLAYBACK:
        return
    try:
        if not wanted(event):
            return
        about: Dict[str, Any] = {k: str(data[k])[:300] for k in HEARD if data.get(k) not in (None, "")}
        about.update({mine: int(data[k]) for k, mine in IDS.items() if str(data.get(k) or "").isdigit()})
        _line.put_nowait((event, about, owner if isinstance(owner, int) and owner > 0 else 0))
        start()
    except queue.Full:
        logger.debug("a plugin is behind with its events, one left out")
    except Exception:  # noqa: BLE001 - whoever sent it goes on
        logger.debug("event %s not passed on to plugins", event, exc_info=True)


def _tell(db: Any, event: str, data: Dict[str, Any], owner: int, *, lane: str = host.ASIDE,
          seconds: float = EVENT_S) -> None:
    """``owner``: whose event it is. 0: the server's own, and nobody's to keep back"""
    off, less = (store.off_for(db, owner), store.less(db, owner)) if owner else (set(), set())
    kind = "playing" if event in M.PLAYBACK else "events"
    for plugin in _listeners(db, event):
        if plugin["id"] in off or (plugin["id"], kind) in less:
            continue
        try:
            host.call(db, plugin, "event", [event, data], profile=owner or 1, seconds=seconds, check=lambda _out: None,
                      lane=lane)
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
    try:
        installer.as_new_as_us(_db())
    except Exception:  # noqa: BLE001 - they work as they are
        logger.warning("the plugins that come with SoulSync weren't updated", exc_info=True)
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


def _hear_one(db: Any, wait: float) -> None:
    event, about, owner, screen = _live.get(timeout=wait)
    # three songs skipped in a second: only where it ended up matters
    if screen and _newest.get((owner, screen)) is not about:
        return
    if screen and about.get("state") == "stopped":
        _newest.pop((owner, screen), None)
    _tell(db, event, about, owner, lane=host.LIVE, seconds=LIVE_S)


def _listen() -> None:
    from core.plugins import players
    look = 0.0
    while True:
        try:
            try:
                _hear_one(_db(), SWEEP_S if players.known() else 300.0)
            except queue.Empty:
                pass
            if time.monotonic() >= look:
                look = time.monotonic() + SWEEP_S
                players.sweep(_db())
        except Exception:  # noqa: BLE001 - the next one is told again
            logger.exception("plugins: what is played wasn't passed on")
            time.sleep(1)


def start() -> None:
    """on a server that has plugins, and never in a test or a script"""
    global _keeper, _listener
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    with _lock:
        if _listener is None and any(wanted(e) for e in M.PLAYBACK):
            _listener = threading.Thread(target=_listen, daemon=True, name="Plugins, what is played")
            _listener.start()
        if _keeper is None and store.every(_db()):
            _keeper = threading.Thread(target=_keep, daemon=True, name="Plugins")
            _keeper.start()

"""which sides of soulsync this server runs (#2783).

soulsync is one app: music, and beside it movies & tv, audiobooks, podcasts
and games. a side nobody uses must not cost anything: no workers, no
monitors, no watchers, nothing on a timer, and its heavy modules never
imported. hiding a side in the picker (core.ui_features) used to hide it in
the pages only; its workers started anyway and asked "am I paused?" on every
loop, and a video library could come back after an update and burn a core
on preview pictures and skip markers.

a side is OFF for the server when every profile has it hidden AND an admin
paused its background jobs (Settings > Appearance > Customize SoulSync, the
same card). that's ``ui_features.side_off``; web_server hands it in with
``set_check`` (this module can't read the profiles). music videos are part of
music. "Music only" turns the four beside it off at once (#2973), and so does
SOULSYNC_MUSIC_ONLY=1 for whoever runs the server. music itself goes off by
its own switch (#3051), and is always on when nothing else is.

every worker of a side registers here with a start and a stop. at boot a
side that's off starts nothing; ``apply`` (after a switch flips, and on a slow
reconcile for changes made elsewhere: a profile deleted, a template edited)
starts the workers of a side that came on and stops the workers of one that
went off. no restart either way.

with no check set (tests, tools importing a worker on its own) every side is
on, as it always was. a check that fails reads as on: unknown means someone
might use it."""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# the four beside music, and music itself, which can be off too (#3051,
# core.music_side): the switch for it is ui_features.set_side like the rest
EXTRA_SIDES = ("video", "audiobooks", "podcasts", "games")
SIDES = ("music",) + EXTRA_SIDES
LABELS = {"video": "Movies & TV", "audiobooks": "Audiobooks", "podcasts": "Podcasts",
          "games": "Games", "music": "Music"}

# a profile flipping a side back on is seen within this many seconds even
# without a nudge; the switches themselves nudge (changed())
CACHE_S = 15.0
RECONCILE_S = 60.0

MUSIC_ONLY_ENV = "SOULSYNC_MUSIC_ONLY"

_check: Optional[Callable[[str], bool]] = None
_lock = threading.RLock()
_cache: Dict[str, tuple] = {}


def music_only_env() -> bool:
    """SOULSYNC_MUSIC_ONLY=1: every side but music is off, and no switch in
    the app changes that."""
    return os.environ.get(MUSIC_ONLY_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def set_check(fn: Optional[Callable[[str], bool]]) -> None:
    """the predicate that answers "is this side off for the server"."""
    global _check
    with _lock:
        _check = fn
        _cache.clear()


def forget() -> None:
    """drop the cached answers (a switch was just flipped)."""
    with _lock:
        _cache.clear()


def is_off(side: str, clock: Callable[[], float] = time.monotonic) -> bool:
    """True when this side is off for the whole server."""
    if side not in SIDES:
        return False
    with _lock:
        fn = _check
        if fn is None:
            return False
        now = clock()
        hit = _cache.get(side)
        if hit is not None and now - hit[1] < CACHE_S:
            return hit[0]
    try:
        value = bool(fn(side))
    except Exception:  # noqa: BLE001 - a failing check never turns a side off
        logger.debug("sides: check for %s failed", side, exc_info=True)
        value = False
    with _lock:
        _cache[side] = (value, now)
    return value


def is_on(side: str) -> bool:
    return not is_off(side)


def off_sides() -> List[str]:
    return [s for s in SIDES if is_off(s)]


# ── workers ──────────────────────────────────────────────────────────────────

@dataclass
class Worker:
    side: str
    name: str
    start: Callable[[], Any]
    stop: Optional[Callable[[], Any]] = None
    # asks the worker itself whether it runs; without it the last start or
    # stop is taken at its word
    alive: Optional[Callable[[], bool]] = None
    # the module the worker lives in: not imported means not running, and
    # asking must not import it (an off side stays unloaded, #2783)
    module: Optional[str] = None
    running: bool = False
    error: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)


_workers: List[Worker] = []
_applied: Dict[str, bool] = {}     # side -> was off at the last apply


def _is_running(w: Worker) -> bool:
    if w.alive is None:
        return w.running
    if w.module is not None:
        import sys
        if w.module not in sys.modules:
            w.running = False
            return False
    try:
        w.running = bool(w.alive())
    except Exception:  # noqa: BLE001 - can't tell: keep what we knew
        logger.debug("sides: %s didn't say whether it runs", w.name, exc_info=True)
    return w.running


def _start(w: Worker) -> None:
    try:
        w.start()
        w.running, w.error = True, ""
        if w.alive is not None:
            _is_running(w)
        logger.debug("sides: started %s (%s)", w.name, w.side)
    except Exception as e:  # noqa: BLE001 - one worker never stops the rest
        w.running, w.error = False, str(e)
        logger.warning("sides: %s didn't start: %s", w.name, e, exc_info=True)


def _stop(w: Worker) -> None:
    if w.stop is None:
        # nothing to stop (a one-off wiring): it's done
        w.running = False
        return
    try:
        w.stop()
        w.running, w.error = False, ""
        if w.alive is not None and _is_running(w):
            w.error = "still finishing its last pass"
        logger.debug("sides: stopped %s (%s)", w.name, w.side)
    except Exception as e:  # noqa: BLE001
        w.error = str(e)
        logger.warning("sides: %s didn't stop: %s", w.name, e, exc_info=True)


def register(side: str, name: str, start: Callable[[], Any],
             stop: Optional[Callable[[], Any]] = None, *, alive: Optional[Callable[[], bool]] = None,
             module: Optional[str] = None, start_now: bool = True) -> Worker:
    """a worker of ``side``. ``start_now`` starts it at once when the side is
    on (the boot path); off, it waits for the side to come on. ``start`` does
    its own imports, so an off side never loads them."""
    if side not in SIDES:
        raise ValueError(f"{side} isn't a side that can be off")
    w = Worker(side, name, start, stop, alive, module)
    with _lock:
        _workers[:] = [x for x in _workers if x.name != name]
        _workers.append(w)
    if start_now:
        if is_off(side):
            logger.info("sides: %s is off, %s not started", LABELS[side], name)
        else:
            _start(w)
    return w


def workers(side: Optional[str] = None) -> List[Worker]:
    with _lock:
        return [w for w in _workers if side is None or w.side == side]


_apply_lock = threading.Lock()

# free up space and restore hold this while they back up and swap a side's
# files (core.sides_space). apply() takes it too, so nothing of a side can
# start while its database goes: a turn-on waits until they're done
maintenance = threading.Lock()
# set while free up space or a restore holds it (not while apply() does)
maintenance_job = threading.Event()


def maintenance_running() -> bool:
    return maintenance_job.is_set()


def apply() -> Dict[str, Dict[str, Any]]:
    """bring the workers in line with the switches: start what an on side
    is missing, stop everything of an off side. returns what it did."""
    did: Dict[str, Dict[str, Any]] = {}
    with maintenance, _apply_lock:
        for side in SIDES:
            off = is_off(side)
            started, stopped = [], []
            for w in workers(side):
                running = _is_running(w)
                if off and running:
                    _stop(w)
                    stopped.append(w.name)
                elif not off and not running:
                    _start(w)
                    if w.running:
                        started.append(w.name)
            was = _applied.get(side)
            _applied[side] = off
            if was is not None and was != off:
                logger.info("sides: %s is now %s", LABELS[side], "off" if off else "on")
            if started or stopped:
                logger.info("sides: %s: started %s, stopped %s", LABELS[side],
                            ", ".join(started) or "nothing", ", ".join(stopped) or "nothing")
            did[side] = {"off": off, "started": started, "stopped": stopped}
    return did


def changed(*, wait: bool = False) -> None:
    """a switch flipped: drop the cache and apply. in the background unless
    ``wait``: stopping a worker can take a few seconds and a save must not."""
    forget()
    try:
        from core.video import background_gate
        background_gate.forget()
    except Exception:  # noqa: BLE001 - its cache times out on its own
        logger.debug("sides: video gate cache not cleared", exc_info=True)
    if wait:
        apply()
        return
    threading.Thread(target=apply, name="sides-apply", daemon=True).start()


_reconciler: Optional[threading.Thread] = None
_reconciler_stop = threading.Event()


def start_reconciler(interval: float = RECONCILE_S) -> None:
    """a slow look for changes no switch announced (a profile deleted, a
    template's sidebar edited, a profile disabled). one thread for all sides."""
    global _reconciler
    with _lock:
        if _reconciler is not None and _reconciler.is_alive():
            return
        _reconciler_stop.clear()

        def loop():
            while not _reconciler_stop.wait(interval):
                try:
                    apply()
                except Exception:  # noqa: BLE001
                    logger.debug("sides: reconcile failed", exc_info=True)

        _reconciler = threading.Thread(target=loop, name="sides", daemon=True)
        _reconciler.start()


def stop_reconciler() -> None:
    _reconciler_stop.set()


def stop_all() -> None:
    """shutdown: every side worker that's running stops."""
    for w in workers():
        if _is_running(w):
            _stop(w)


def state() -> Dict[str, Dict[str, Any]]:
    """for the picker, health and the apps: each side, on or off, and its
    workers."""
    out: Dict[str, Dict[str, Any]] = {}
    for side in SIDES:
        out[side] = {
            "label": LABELS[side],
            "on": not is_off(side),
            "workers": [{"name": w.name, "running": _is_running(w), **({"error": w.error} if w.error else {})}
                        for w in workers(side)],
        }
    return out


# ── routes ───────────────────────────────────────────────────────────────────

# the api each side owns. its routes stay registered when the side is off; a
# read still answers (empty when nothing's there) so other pages and the apps
# keep working, work gets a clean 409
_ROUTE_PREFIXES = (
    ("/api/video", "video"),
    # the public api's video routes (and the mcp tools on them)
    ("/api/v1/video", "video"),
    # seerr apps' requests land on the video wishlist
    ("/seerr/api", "video"),
    ("/api/games", "games"),
    ("/api/audiobooks", "audiobooks"),
    ("/api/podcasts", "podcasts"),
)
_READ_METHODS = frozenset(("GET", "HEAD", "OPTIONS"))


def side_for_path(path: str) -> Optional[str]:
    p = path or ""
    for prefix, side in _ROUTE_PREFIXES:
        if p == prefix or p.startswith(prefix + "/"):
            return side
    return None


def refuse(method: str, path: str) -> Optional[Dict[str, Any]]:
    """the 409 body for work sent to a side that's off, else None."""
    if (method or "GET").upper() in _READ_METHODS:
        return None
    side = side_for_path(path)
    if side is None or not is_off(side):
        return None
    how = (f"{MUSIC_ONLY_ENV} is set, so it runs music only."
           if music_only_env() else
           "An admin can turn it back on in Settings > Appearance > Customize SoulSync.")
    return {
        "success": False,
        "side_off": side,
        "error": f"{LABELS[side]} is off on this server. {how}",
    }


# routes of a side that live in a shared, always loaded blueprint: no proxy
# answers for them, so while the side is off their reads are turned away here
_SHARED_PREFIXES = (("/api/v1/video", "video"), ("/seerr/api", "video"))


def closed(method: str, path: str) -> Optional[tuple]:
    """(body, status) for any request to a shared blueprint's side routes
    while that side is off, else None: a read 404s, work 409s."""
    p = path or ""
    if (method or "GET").upper() == "OPTIONS":
        return None
    for prefix, side in _SHARED_PREFIXES:
        if (p == prefix or p.startswith(prefix + "/")) and is_off(side):
            if (method or "GET").upper() in _READ_METHODS:
                return {"success": False, "side_off": side,
                        "error": f"{LABELS[side]} is off on this server."}, 404
            return refuse("POST", p), 409
    return None


class lazy_module:
    """a module that is imported on first use, not when this line runs: a
    side's module named at the top of a shared file (an automation handler,
    an api the music side registers) stays unloaded while that side is off
    (#2783)."""

    def __init__(self, name: str):
        self.__dict__["_name"] = name

    def __getattr__(self, attr: str):
        import importlib
        return getattr(importlib.import_module(self.__dict__["_name"]), attr)


def _reset_for_tests() -> None:
    global _reconciler
    stop_reconciler()
    with _lock:
        _workers.clear()
        _applied.clear()
        _cache.clear()
    set_check(None)
    _reconciler = None


__all__ = ["SIDES", "EXTRA_SIDES", "LABELS", "MUSIC_ONLY_ENV", "music_only_env", "set_check", "forget", "is_off", "is_on", "off_sides", "register",
           "workers", "apply", "changed", "start_reconciler", "stop_reconciler", "stop_all", "state",
           "side_for_path", "refuse", "closed", "lazy_module"]

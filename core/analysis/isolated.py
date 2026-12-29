"""Song analysis in its own process.

librosa runs all day here (the background analysis), and inside the server
that has three costs: a segfault in numba's compiled code takes the whole app
down (it happened in sample studio, core/sample/isolated.py), what librosa
takes for a song is never given back, and the governor can't pause work that
runs on the server's own threads.

So one child process answers analysis requests, one song at a time, over a
line protocol on its stdin and stdout:

- a crash or a hang fails only the song in flight; the next song starts a
  fresh child. a crash gets one more try without the compiled code of the
  last one (core/analysis/kernel_cache.py)
- while it works on a song it's registered with the governor, which pauses
  it like any ffmpeg (paused time doesn't count toward the timeout); one
  somebody waits for (an admin's "analyse now", endless, a radio's first song)
  isn't, and doesn't queue behind the background's either: it gets a process of
  its own, ``APART_MAX`` of those at the most
- its memory is watched: past the cap (``background_work.analysis_memory_mb``,
  2048 by default) it's stopped and restarted, and that song fails with why
- between two songs it holds about 135 MB, not 410: numba stays out unless
  something needs it (core/analysis/without_compiler.py), and what a song took
  goes back to the system when it's done (#2936)
- idle for ``IDLE_EXIT_S`` it exits and hands its memory back; the next song
  starts it again (numba's disk cache makes that seconds, not a recompile)
- paused it keeps its memory. when memory is what's missing, or the pause goes
  on for long, it's ended and its song waits for another time. and none is
  started without room for it (``NEEDS_MB``): on a small server the system
  ended the whole app for a song (#2980)

``multiprocessing`` isn't used for the same reason as sample studio: spawn
re-imports the main module in the child, which is the app.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional, Set

from core import child_processes
from core.analysis import kernel_cache
from core.background_work import proc
from core.background_work.governor import LOW_MEMORY, MIN_FREE_MEMORY
from core.diagnostics import memory_guard
from utils.logging_config import get_logger

logger = get_logger("analysis.isolated")

JOB = "song_analysis"
IDLE_EXIT_S = float(os.environ.get("SOULSYNC_SONG_ANALYSIS_IDLE_EXIT", "120") or 0)
TIMEOUT_S = 900.0            # one song, not counting time the governor held it
POLL_S = 0.5
DEFAULT_MEMORY_MB = 2048
NEEDS_MB = 500               # the most a long song takes (402 measured), and a little over
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_LOCK = threading.Lock()
_CHILD: Optional["_Child"] = None
# the ones that work for somebody who waits. each can take as much memory as
# the background's, so a third one waits its turn
APART_MAX = 2
_APART_ROOM = threading.BoundedSemaphore(APART_MAX)
_APART: Set["_Child"] = set()
# one of them stays up a moment for the next: starting one takes longer than a song
SPARE_S = 60.0
SPARE_MB = 800
_SPARE_LOCK = threading.Lock()
_SPARE: Optional["_Child"] = None
_SPARE_TURN = 0
_LAST_USED = 0.0
_REAPER: Optional[threading.Timer] = None


class AnalysisFailed(RuntimeError):
    """the child couldn't analyse this song (it said why, crashed, hung, or ran out of memory)"""


class NoRoom(AnalysisFailed, InterruptedError):
    """there's no memory for it right now. an InterruptedError like a server
    that stops: not the song's fault"""


class _Crashed(AnalysisFailed):
    """it died by itself, and may not when it starts clean"""


def _memory_cap_mb() -> int:
    try:
        from core.settings import config_manager
        value = int(config_manager.get("background_work.analysis_memory_mb", DEFAULT_MEMORY_MB) or 0)
    except Exception:  # noqa: BLE001 - no settings (a script, a test): the default
        value = DEFAULT_MEMORY_MB
    return max(512, value) if value else 0      # 0 turns the watch off


def _child_cmd():
    """what starts the child (tests swap in stand-ins)"""
    return [sys.executable, "-m", "core.analysis.isolated"]


class _Child:
    """the process and a thread reading its replies (a pipe read can't time out on windows)"""

    def __init__(self, waited_for: bool = False):
        self._stopped_here = False
        self._kernels = kernel_cache.claim()
        env = child_processes.env(NUMBA_CACHE_DIR=self._kernels.path)
        extra: Dict[str, Any] = {}
        if os.name == "nt":  # like every background job: idle priority on windows
            extra["creationflags"] = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
        self.proc = subprocess.Popen(  # noqa: S603 - our own interpreter and module
            _child_cmd(), cwd=_ROOT, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=1, **extra,
            text=True, encoding="utf-8", errors="replace")
        child_processes.goes_first(self.pid)
        self.replies: "queue.Queue[Optional[str]]" = queue.Queue()
        threading.Thread(target=self._read, name="song-analysis-reader", daemon=True).start()
        self._hurried = False
        self.hurry(waited_for)

    def _read(self) -> None:
        try:
            for line in self.proc.stdout:
                self.replies.put(line)
        except (OSError, ValueError):
            pass
        self.replies.put(None)          # the child is gone

    def hurry(self, on: bool) -> None:
        """idle priority gets nothing at all on a busy windows server, so a song
        somebody waits for runs a step above it (still below everything else)"""
        if os.name != "nt" or on == self._hurried:
            return
        try:
            import psutil
            psutil.Process(self.pid).nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if on
                                          else psutil.IDLE_PRIORITY_CLASS)
            self._hurried = on
        except Exception:  # noqa: BLE001 - gone, or no psutil: it runs as it is
            logger.debug("couldn't change the analysis process's priority", exc_info=True)

    @property
    def pid(self) -> int:
        return self.proc.pid

    def alive(self) -> bool:
        return self.proc.poll() is None

    def rss_mb(self) -> float:
        try:
            import psutil
            return psutil.Process(self.proc.pid).memory_info().rss / (1024 * 1024)
        except Exception:  # noqa: BLE001 - gone, or no psutil: nothing to measure
            return 0.0

    def stop(self) -> None:
        try:
            self.proc.stdin.close()     # its read loop ends: a clean exit
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.kill()
        self._kernels.release()

    def kill(self) -> None:
        self._stopped_here = True
        try:
            # a stopped (suspended) process dies to a kill too
            self.proc.kill()
            self.proc.wait(timeout=10)
        except Exception as exc:  # noqa: BLE001 - already gone
            logger.debug("song analysis process already gone: %s", exc)
        self._kernels.release()

    def crashed(self) -> AnalysisFailed:
        """it's gone in the middle of a song: what to tell whoever asked"""
        why = "the analysis process crashed on this song"
        if self._stopped_here:      # the server is going down
            return AnalysisFailed(why)
        try:
            code = self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            code = None
        # a system out of memory kills it (-9). starting again would only
        # take the memory again
        if code == -9:
            self.kill()
            return AnalysisFailed(why)
        self._kernels.forget()
        self.kill()
        return _Crashed(why)


def _too_big(waited_for: bool) -> Optional[str]:
    """why another one can't be started now, None when it can. the background's
    also has to leave what the governor wants free: it would only be stopped
    again in the middle of its song"""
    short = memory_guard.short_of(NEEDS_MB * 1024 * 1024, 0.0 if waited_for else MIN_FREE_MEMORY)
    if short is None:
        return None
    needed, free = (n // (1024 * 1024) for n in short)
    return f"not enough free memory: it needs {needed} MB, {free} MB are free"


def no_room() -> Optional[str]:
    """why the background's next song has to wait, None when it can go"""
    child = _CHILD
    if child is not None and child.alive():
        return None             # it has its memory already
    return _too_big(waited_for=False)


def _start(waited_for: bool) -> _Child:
    why = _too_big(waited_for)
    if why:
        raise NoRoom(why)
    return _Child(waited_for)


def _child_locked(waited_for: bool) -> _Child:
    global _CHILD
    if _CHILD is not None and not _CHILD.alive():
        _drop_locked(kill=True)
    if _CHILD is None:
        _CHILD = _start(waited_for)
    return _CHILD


def _drop_locked(kill: bool) -> None:
    global _CHILD
    child, _CHILD = _CHILD, None
    if child is not None:
        (child.kill if kill else child.stop)()


def _arm_reaper_locked(delay: float) -> None:
    global _REAPER
    if IDLE_EXIT_S <= 0 or _REAPER is not None:
        return
    _REAPER = threading.Timer(delay, _reap_if_idle)
    _REAPER.daemon = True
    _REAPER.start()


def _reap_if_idle() -> None:
    global _REAPER
    with _LOCK:
        _REAPER = None
        if _CHILD is None:
            return
        idle = time.monotonic() - _LAST_USED
        if idle >= IDLE_EXIT_S:
            _drop_locked(kill=False)
            logger.info("song analysis idle %.0fs: its process exited, memory released", idle)
        else:
            _arm_reaper_locked(IDLE_EXIT_S - idle)


def _take_spare() -> Optional[_Child]:
    global _SPARE
    with _SPARE_LOCK:
        child, _SPARE = _SPARE, None
    if child is not None and not child.alive():
        child.kill()
        return None
    return child


def _keep_spare(child: _Child) -> None:
    """done with it: it waits for the next one, or goes when there is one
    waiting already, or it grew too big to keep"""
    global _SPARE, _SPARE_TURN
    if child.alive() and child.rss_mb() <= SPARE_MB:
        with _SPARE_LOCK:
            if _SPARE is None:
                _SPARE = child
                _SPARE_TURN += 1
                timer = threading.Timer(SPARE_S, _drop_spare, (_SPARE_TURN,))
                timer.daemon = True
                timer.start()
                return
    child.kill()


def _drop_spare(turn: Optional[int] = None) -> None:
    """``turn``: only if it's still waiting since then"""
    global _SPARE
    with _SPARE_LOCK:
        if turn is not None and turn != _SPARE_TURN:
            return
        child, _SPARE = _SPARE, None
    if child is not None:
        child.kill()


@contextmanager
def _child(waited_for: bool) -> Iterator[_Child]:
    """the shared child, in turn. somebody who waits for their song gets one of
    their own instead of a turn: the governor can hold the background's song
    for as long as anybody plays something"""
    global _LAST_USED
    if _LOCK.acquire(blocking=not waited_for):
        try:
            child = _child_locked(waited_for)
            child.hurry(waited_for)
            yield child
        finally:
            _LAST_USED = time.monotonic()
            _arm_reaper_locked(IDLE_EXIT_S)
            _LOCK.release()
        return
    with _APART_ROOM:
        own = _take_spare() or _start(waited_for=True)
        _APART.add(own)
        try:
            yield own
        finally:
            _APART.discard(own)
            _keep_spare(own)


def analyze(path: str, *, governed: bool = True, timeout: float = TIMEOUT_S,
            governor: Any = None, what: str = "features",
            args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """``features.analyze`` on ``path`` in the child, or with ``what`` "endless"
    ``endless.analyze``, with "blend" ``blend.analyze`` and its ``args``, with
    "hear" the fingerprint of core/hear/extract.py. raises
    AnalysisFailed (with why) when it can't; the server itself never goes down
    with it"""
    gov = None
    if governed:
        from core.background_work.governor import get_governor
        gov = governor or get_governor()
        if getattr(gov, "stopped", False):
            from core.background_work.proc import Stopped
            raise Stopped("the server is stopping")
    try:
        return _ask(path, what, gov, timeout, args)
    except _Crashed as exc:
        logger.info("%s, once more with nothing kept from before: %s", exc, os.path.basename(str(path)))
        return _ask(path, what, gov, timeout, args)


def _ask(path: str, what: str, gov: Any, timeout: float, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cap = _memory_cap_mb()
    with _child(waited_for=gov is None) as child:
        try:
            child.proc.stdin.write(json.dumps({"path": path, "what": what, **({"args": args} if args else {})}) + "\n")
            child.proc.stdin.flush()
        except OSError:
            child.kill()        # a dead one is replaced for the next song
            raise AnalysisFailed("the analysis process couldn't be reached") from None
        if gov is not None:
            gov.register(JOB, child.pid, "heavy")
        active, held, last = 0.0, 0.0, time.monotonic()
        try:
            while True:
                try:
                    line = child.replies.get(timeout=POLL_S)
                except queue.Empty:
                    line = ""
                if line is None:
                    if gov is not None and getattr(gov, "stopped", False):
                        child.kill()
                        from core.background_work.proc import Stopped
                        raise Stopped("the server is stopping")
                    raise child.crashed()
                if line:
                    break
                now = time.monotonic()
                if gov is None or not gov.is_suspended(child.pid):
                    active += now - last
                else:
                    held += now - last
                    why = proc.why_paused(gov, "heavy")
                    if why == LOW_MEMORY or held >= proc.MAX_SUSPENDED:
                        child.kill()
                        raise proc.Parked(why)
                last = now
                if cap and child.rss_mb() > cap:
                    child.kill()
                    raise AnalysisFailed(f"analysing this song took more than {cap} MB of memory")
                if active > timeout:
                    child.kill()
                    raise AnalysisFailed(f"analysing this song took longer than {int(timeout)} s")
        finally:
            if gov is not None:
                gov.unregister(JOB, child.pid)
    reply = json.loads(line)
    if "error" in reply:
        raise AnalysisFailed(reply["error"])
    return reply["result"]


def status() -> Dict[str, Any]:
    """for the tasks view: is the child up, its pid and memory"""
    with _LOCK:
        child = _CHILD if _CHILD is not None and _CHILD.alive() else None
        return {"running": child is not None, "pid": child.pid if child else None,
                "memory_mb": round(child.rss_mb(), 1) if child else None}


def shutdown() -> None:
    """the server is going down: no child left behind"""
    for own in list(_APART):
        own.kill()
    _drop_spare()
    with _LOCK:
        _drop_locked(kill=True)


def _json_default(o: Any) -> Any:
    # numpy scalars and arrays, should any slip into the result
    if hasattr(o, "item") and not hasattr(o, "__len__"):
        return o.item()
    if hasattr(o, "tolist"):
        return o.tolist()
    raise TypeError(f"not json: {type(o).__name__}")


def _serve() -> None:
    # only replies use the real stdout; anything else printed goes to stderr
    out, sys.stdout = sys.stdout, sys.stderr
    from core import memory_return
    from core.analysis import without_compiler
    without_compiler.install()      # before anything here can load librosa
    from core.analysis import blend, endless, features
    from core.hear import extract as hear
    how = {"endless": endless.analyze, "blend": blend.analyze, "hear": hear.analyze}
    for line in sys.stdin:
        try:
            req = json.loads(line)
            # ffmpeg runs plainly in here: the parent registers this whole
            # process with the governor, which pauses it (and its decode) as one
            run = how.get(req.get("what"), features.analyze)
            reply = {"result": run(req["path"], runner=features._plain, **(req.get("args") or {}))}
        except Exception as exc:  # noqa: BLE001 - reported to the caller
            reply = {"error": str(exc) or type(exc).__name__}
        out.write(json.dumps(reply, default=_json_default) + "\n")
        out.flush()
        memory_return.give_back()


if __name__ == "__main__":
    _serve()

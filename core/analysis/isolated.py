"""Song analysis in its own process.

librosa and numba run all day here (the background analysis), and inside the
server that has three costs: a segfault in numba's compiled code takes the
whole app down (it happened in sample studio, core/sample/isolated.py), the
~400 MB librosa keeps after a song is never given back, and the governor
can't pause work that runs on the server's own threads.

So one child process answers analysis requests, one song at a time, over a
line protocol on its stdin and stdout:

- a crash or a hang fails only the song in flight; the next song starts a
  fresh child
- while it works on a song it's registered with the governor, which pauses
  it like any ffmpeg (paused time doesn't count toward the timeout); an
  on-demand analysis (an admin's "analyse now") isn't
- its memory is watched: past the cap (``background_work.analysis_memory_mb``,
  2048 by default) it's stopped and restarted, and that song fails with why
- idle for ``IDLE_EXIT_S`` it exits and hands its memory back; the next song
  starts it again (numba's disk cache makes that seconds, not a recompile)

``multiprocessing`` isn't used for the same reason as sample studio: spawn
re-imports the main module in the child, which is the app.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("analysis.isolated")

JOB = "song_analysis"
IDLE_EXIT_S = float(os.environ.get("SOULSYNC_SONG_ANALYSIS_IDLE_EXIT", "120") or 0)
TIMEOUT_S = 900.0            # one song, not counting time the governor held it
POLL_S = 0.5
DEFAULT_MEMORY_MB = 2048
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_LOCK = threading.Lock()
_CHILD: Optional["_Child"] = None
_LAST_USED = 0.0
_REAPER: Optional[threading.Timer] = None


class AnalysisFailed(RuntimeError):
    """the child couldn't analyse this song (it said why, crashed, hung, or ran out of memory)"""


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

    def __init__(self):
        env = dict(os.environ)
        env.setdefault("NUMBA_CACHE_DIR", os.path.join(tempfile.gettempdir(), "soulsync-numba-cache"))
        extra: Dict[str, Any] = {}
        if os.name == "nt":  # like every background job: idle priority on windows
            extra["creationflags"] = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
        self.proc = subprocess.Popen(  # noqa: S603 - our own interpreter and module
            _child_cmd(), cwd=_ROOT, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=1, **extra,
            text=True, encoding="utf-8", errors="replace")
        self.replies: "queue.Queue[Optional[str]]" = queue.Queue()
        threading.Thread(target=self._read, name="song-analysis-reader", daemon=True).start()

    def _read(self) -> None:
        try:
            for line in self.proc.stdout:
                self.replies.put(line)
        except (OSError, ValueError):
            pass
        self.replies.put(None)          # the child is gone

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
        if not self.alive():
            return
        try:
            self.proc.stdin.close()     # its read loop ends: a clean exit
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.kill()

    def kill(self) -> None:
        try:
            # a stopped (suspended) process dies to a kill too
            self.proc.kill()
            self.proc.wait(timeout=10)
        except Exception as exc:  # noqa: BLE001 - already gone
            logger.debug("song analysis process already gone: %s", exc)


def _child_locked() -> _Child:
    global _CHILD
    if _CHILD is None or not _CHILD.alive():
        _CHILD = _Child()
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


def analyze(path: str, *, governed: bool = True, timeout: float = TIMEOUT_S,
            governor: Any = None) -> Dict[str, Any]:
    """``features.analyze`` on ``path`` in the child. raises AnalysisFailed
    (with why) when it can't; the server itself never goes down with it"""
    global _LAST_USED
    gov = None
    if governed:
        from core.background_work.governor import get_governor
        gov = governor or get_governor()
        if getattr(gov, "stopped", False):
            from core.background_work.proc import Stopped
            raise Stopped("the server is stopping")
    cap = _memory_cap_mb()
    with _LOCK:
        child = _child_locked()
        try:
            child.proc.stdin.write(json.dumps({"path": path}) + "\n")
            child.proc.stdin.flush()
        except OSError:
            _drop_locked(kill=True)
            raise AnalysisFailed("the analysis process couldn't be reached") from None
        if gov is not None:
            gov.register(JOB, child.pid, "heavy")
        active, last = 0.0, time.monotonic()
        try:
            while True:
                try:
                    line = child.replies.get(timeout=POLL_S)
                except queue.Empty:
                    line = ""
                if line is None:
                    _drop_locked(kill=True)
                    if gov is not None and getattr(gov, "stopped", False):
                        from core.background_work.proc import Stopped
                        raise Stopped("the server is stopping")
                    raise AnalysisFailed("the analysis process crashed on this song")
                if line:
                    break
                now = time.monotonic()
                if gov is None or not gov.is_suspended(child.pid):
                    active += now - last
                last = now
                if cap and child.rss_mb() > cap:
                    _drop_locked(kill=True)
                    raise AnalysisFailed(f"analysing this song took more than {cap} MB of memory")
                if active > timeout:
                    _drop_locked(kill=True)
                    raise AnalysisFailed(f"analysing this song took longer than {int(timeout)} s")
        finally:
            if gov is not None:
                gov.unregister(JOB, child.pid)
            _LAST_USED = time.monotonic()
            _arm_reaper_locked(IDLE_EXIT_S)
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
    from core.analysis import features
    for line in sys.stdin:
        try:
            req = json.loads(line)
            # ffmpeg runs plainly in here: the parent registers this whole
            # process with the governor, which pauses it (and its decode) as one
            reply = {"result": features.analyze(req["path"], runner=features._plain)}
        except Exception as exc:  # noqa: BLE001 - reported to the caller
            reply = {"error": str(exc) or type(exc).__name__}
        out.write(json.dumps(reply, default=_json_default) + "\n")
        out.flush()


if __name__ == "__main__":
    _serve()

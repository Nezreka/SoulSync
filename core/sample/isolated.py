"""Audio analysis in a child process.

librosa's numba kernels can segfault (seen with Python 3.13 in the beat
tracker); inside the server that took the whole app down with it. One child
answers analysis requests over a line protocol on its own stdin/stdout, so the
imports and JIT warm-up are paid once per batch, and a crash fails only the
request in flight -- the next one starts a fresh child.

The child exits once it has sat idle for ``IDLE_EXIT_S`` (#1938). librosa,
numba and llvm stay resident after an analysis, ~400 MiB that gc and
malloc_trim can't hand back, and analysis is occasional (a bpm backfill, an
import, sample studio). The next request starts a fresh child; its compiled
kernels come off numba's disk cache, so that costs seconds, not a recompile.
``SOULSYNC_ANALYSIS_IDLE_EXIT`` sets the seconds, 0 keeps the child for good.

``multiprocessing`` is deliberately not used: its spawn start method re-imports
the main module in the child, which for ``python web_server.py`` is the app.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from typing import Any, Dict, Optional

from core import child_processes
from core.analysis import kernel_cache
from utils.logging_config import get_logger

logger = get_logger("sample.isolated")


def _idle_exit_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get("SOULSYNC_ANALYSIS_IDLE_EXIT", "300")))
    except ValueError:
        return 300.0


# a batch (a backfill, an import) keeps one child; the gaps between batches don't
IDLE_EXIT_S = _idle_exit_seconds()

_LOCK = threading.Lock()
_CHILD: Optional[subprocess.Popen] = None
_KERNELS: Optional[kernel_cache.Folder] = None      # the child's own
_LAST_USED = 0.0
_REAPER: Optional[threading.Timer] = None
# the file the child is on and since when (wall clock), for the tasks view
_BUSY: Optional[tuple] = None
_DONE_AT = 0.0
_LAST_TOOK: Optional[float] = None
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _child() -> subprocess.Popen:
    global _CHILD, _KERNELS
    if _CHILD is None or _CHILD.poll() is not None:
        if _KERNELS is not None:
            _KERNELS.release()
        # a fresh child finds what the last one compiled
        _KERNELS = kernel_cache.claim()
        env = child_processes.env(NUMBA_CACHE_DIR=_KERNELS.path)
        _CHILD = subprocess.Popen(
            [sys.executable, "-m", "core.sample.isolated"], cwd=_ROOT, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        child_processes.goes_first(_CHILD.pid)
    return _CHILD


def _stop_child_locked() -> None:
    """end the child: closing its stdin ends its read loop, so it exits
    cleanly; one that doesn't is killed. caller holds _LOCK."""
    global _CHILD, _KERNELS
    child, _CHILD = _CHILD, None
    if child is not None and child.poll() is None:
        try:
            child.stdin.close()
        except OSError:
            pass
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
    kernels, _KERNELS = _KERNELS, None
    if kernels is not None:
        kernels.release()


def _clear_after_crash_locked() -> bool:
    """the child died on a file. its compiled code goes too, whatever was wrong
    in there would take the next one down as well (core/analysis/kernel_cache.py).
    False when the system killed it, out of memory: again would be the same.
    caller holds _LOCK."""
    child = _CHILD
    if child is not None:
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
    again = child is None or child.returncode != -9
    if again and _KERNELS is not None:
        _KERNELS.forget()
    _stop_child_locked()
    return again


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
            _stop_child_locked()
            logger.info("audio analysis idle %.0fs: its process exited, memory released", idle)
        else:
            # used again since this timer was set: wait out the rest
            _arm_reaper_locked(IDLE_EXIT_S - idle)


def status() -> Dict[str, Any]:
    """the child as the tasks view shows it. reads without the lock: an
    analysis holds it for the whole file and this must not wait on that."""
    child, busy = _CHILD, _BUSY
    alive = child is not None and child.poll() is None
    out: Dict[str, Any] = {
        'alive': alive,
        'pid': child.pid if alive else None,
        'rss_bytes': None,
        'current': busy[0] if busy else None,
        'started_at': busy[1] if busy else None,
        'last_done_at': _DONE_AT or None,
        'last_took': _LAST_TOOK,
        'idle_exit_seconds': IDLE_EXIT_S,
    }
    if alive:
        try:
            import psutil
            out['rss_bytes'] = psutil.Process(child.pid).memory_info().rss
        except Exception as exc:   # noqa: BLE001 - gone between the two reads, or no psutil
            logger.debug("analysis process memory unreadable: %s", exc)
    return out


def analyze_track_isolated(file_path: str, *, bpm_only: bool = False) -> Dict[str, Any]:
    """``analyze_track`` in the child; raises RuntimeError on its failure, or
    when it crashed on the file twice."""
    global _LAST_USED, _BUSY, _DONE_AT, _LAST_TOOK
    with _LOCK:
        line = ""
        for _attempt in range(2):
            child = _child()
            started = time.time()
            _BUSY = (os.path.basename(str(file_path)), started)
            try:
                child.stdin.write(json.dumps({"file_path": file_path, "bpm_only": bpm_only}) + "\n")
                child.stdin.flush()
                line = child.stdout.readline()
            except OSError:
                line = ""
            finally:
                _BUSY = None
                _DONE_AT = time.time()
                _LAST_TOOK = _DONE_AT - started
            if line or not _clear_after_crash_locked():
                break
        if not line:
            raise RuntimeError("audio analysis crashed")
        _LAST_USED = time.monotonic()
        _arm_reaper_locked(IDLE_EXIT_S)
    reply = json.loads(line)
    if "error" in reply:
        raise RuntimeError(reply["error"])
    return reply["result"]


def _serve() -> None:
    # Only replies use the real stdout; anything else printed goes to stderr.
    out, sys.stdout = sys.stdout, sys.stderr
    from core.sample.analyze import analyze_track
    for line in sys.stdin:
        try:
            reply = {"result": analyze_track(**json.loads(line))}
        except Exception as exc:  # noqa: BLE001 - reported to the caller
            reply = {"error": str(exc) or type(exc).__name__}
        out.write(json.dumps(reply) + "\n")
        out.flush()


if __name__ == "__main__":
    _serve()

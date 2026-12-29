"""Supervisor for the process-isolated folder watcher (Phase 6.2).

Runs ``core/library/watch_child.py`` in a dedicated subprocess so hung SMB/NFS
mounts can never block SoulSync's web server. Automatically restarts crashed
or stalled child processes with exponential backoff.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from utils.logging_config import get_logger

logger = get_logger("library.watch_process")

DEFAULT_BASE_BACKOFF_SECONDS = 1.0
DEFAULT_MAX_BACKOFF_SECONDS = 60.0
DEFAULT_HEARTBEAT_TIMEOUT_SECONDS = 30.0


def compute_restart_backoff(
    consecutive_failures: int,
    *,
    base_seconds: float = DEFAULT_BASE_BACKOFF_SECONDS,
    max_seconds: float = DEFAULT_MAX_BACKOFF_SECONDS,
) -> float:
    """Exponential backoff capped at ``max_seconds``."""
    exp = max(0, int(consecutive_failures) - 1)
    return min(float(max_seconds), float(base_seconds) * (2 ** min(exp, 16)))


class IsolatedFolderWatcher:
    """Supervises a dedicated folder-watcher child process with exponential-backoff restarts."""

    def __init__(
        self,
        roots: Sequence[str | Path],
        on_change: Callable[[Dict[str, Any]], None],
        *,
        poll_interval: float = 1.0,
        heartbeat_interval: float = 5.0,
        heartbeat_timeout: float = DEFAULT_HEARTBEAT_TIMEOUT_SECONDS,
        base_backoff: float = DEFAULT_BASE_BACKOFF_SECONDS,
        max_backoff: float = DEFAULT_MAX_BACKOFF_SECONDS,
        child_script: Optional[Path] = None,
    ) -> None:
        self.roots = [str(Path(r)) for r in roots]
        self.on_change = on_change
        self.poll_interval = float(poll_interval)
        self.heartbeat_interval = float(heartbeat_interval)
        self.heartbeat_timeout = float(heartbeat_timeout)
        self.base_backoff = float(base_backoff)
        self.max_backoff = float(max_backoff)
        self.child_script = child_script or (Path(__file__).resolve().parent / "watch_child.py")

        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._thread: Optional[threading.Thread] = None
        self._watchdog_thread: Optional[threading.Thread] = None
        self._last_contact = 0.0
        self.restart_count = 0
        self.consecutive_failures = 0

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._supervise_loop, daemon=True, name="isolated-folder-watch")
            self._watchdog_thread = threading.Thread(target=self._stall_watchdog, daemon=True, name="isolated-watch-watchdog")
            self._thread.start()
            self._watchdog_thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._kill_child()
        for t in (self._thread, self._watchdog_thread):
            if t is not None and t.is_alive():
                t.join(timeout=3.0)

    def _kill_child(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None:
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except Exception as exc:  # noqa: BLE001
                logger.debug("watch_child kill error: %s", exc)

    def _stall_watchdog(self) -> None:
        while not self._stop.wait(timeout=min(1.0, max(0.1, self.heartbeat_timeout / 4.0))):
            with self._lock:
                proc = self._proc
                last = self._last_contact
            if proc is not None and last > 0 and (time.monotonic() - last) > self.heartbeat_timeout:
                logger.warning("Isolated folder watcher stalled (>%.1fs without heartbeat); killing child", self.heartbeat_timeout)
                self._kill_child()

    def _supervise_loop(self) -> None:
        cfg_json = json.dumps({
            "roots": self.roots,
            "poll_interval": self.poll_interval,
            "heartbeat_interval": self.heartbeat_interval,
        })
        while not self._stop.is_set():
            proc = subprocess.Popen(
                [sys.executable, str(self.child_script), cfg_json],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
            with self._lock:
                self._proc = proc
                self._last_contact = time.monotonic()

            saw_ready = False
            try:
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    if self._stop.is_set():
                        break
                    line = raw_line.strip()
                    if not line:
                        continue
                    with self._lock:
                        self._last_contact = time.monotonic()
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    mtype = msg.get("type")
                    if mtype == "ready":
                        saw_ready = True
                        self.consecutive_failures = 0
                    elif mtype == "changed":
                        try:
                            self.on_change(msg)
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("watch on_change callback error: %s", exc)
            finally:
                self._kill_child()

            if self._stop.is_set():
                break

            self.restart_count += 1
            if not saw_ready:
                self.consecutive_failures += 1
            else:
                self.consecutive_failures = max(1, self.consecutive_failures + 1)
            delay = compute_restart_backoff(
                self.consecutive_failures,
                base_seconds=self.base_backoff,
                max_seconds=self.max_backoff,
            )
            self._stop.wait(timeout=delay)

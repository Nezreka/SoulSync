"""the processes plugins run in.

each plugin gets one for what somebody waits for and, when it needs them, others
for downloads and for what it does by itself (events, its schedule), so a
download doesn't hold its rows on a page. started when it's first asked something, ended after a
minute without work.

a plugin that crashes, hangs, takes too much memory or answers something it
can't mean is broken: three times in a row and it's switched off. one that says
why it can't do something (``ctx.Stop``) isn't.

nothing here is a cage (core/plugins/runner.py says why). the limits keep a bad
plugin from taking the server along.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Mapping, Optional, Tuple

from core.plugins_i18n import _t
from core import child_processes
from core.plugins import store
from utils.logging_config import get_logger

logger = get_logger("plugins")

IDLE_S = 60.0
START_S = 20.0
MEMORY_MB = 256
MOST = 4 * 1024 * 1024 + 4096       # bytes in one line from a plugin
LOG_LINES = 200
# what somebody waits for, a download, what it does by itself, and what is played
# right now (lights that follow a movie): one doesn't hold the other
QUICK, LONG, ASIDE, LIVE = "quick", "long", "aside", "live"

# what it gets to know of the server's surroundings. no key and no path of ours
_ENVIRONMENT = ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "LANG", "LC_ALL", "TZ",
                "LD_LIBRARY_PATH", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "HTTP_PROXY", "HTTPS_PROXY",
                "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")

_RUNNER = Path(__file__).with_name("runner.py")


class Stopped(Exception):  # noqa: N818
    """the plugin says it can't, and why. meant for the person"""


class Broken(Exception):  # noqa: N818
    """it crashed, hung, or answered nonsense"""


class Off(Stopped):
    """plugins are off, or this one is"""


class Busy(Stopped):
    """it's still working on something else"""


def safe_mode() -> bool:
    """no plugin runs at all: the switch in settings, or SOULSYNC_SAFE_MODE when
    the settings can't be reached"""
    if os.environ.get("SOULSYNC_SAFE_MODE", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    try:
        from core.settings import config_manager
        return bool(config_manager.get("plugins.safe_mode", False))
    except Exception:  # noqa: BLE001 - no settings: a script, a test
        return False


# ── what they said ───────────────────────────────────────────────────────

_LOGS: Dict[str, Deque[Dict[str, Any]]] = {}


def note(ident: str, text: str, level: str = "info") -> None:
    line = str(text).rstrip()[:500]
    if not line:
        return
    _LOGS.setdefault(ident, deque(maxlen=LOG_LINES)).append({"at": time.time(), "level": level, "text": line})
    # its own words are for its own log: a chatty one would fill the server's
    if level == "error":
        logger.warning("plugin %s: %s", ident, line)


def log(ident: str) -> List[Dict[str, Any]]:
    return list(_LOGS.get(ident, ()))


def forget_log(ident: str) -> None:
    _LOGS.pop(ident, None)


# ── one process ──────────────────────────────────────────────────────────

def _environment(data: Path) -> Dict[str, str]:
    env = {k: os.environ[k] for k in _ENVIRONMENT if k in os.environ}
    home = str(data)
    env.update({name: home for name in ("HOME", "USERPROFILE", "TMP", "TEMP", "TMPDIR")})
    env[child_processes.SERVER] = str(os.getpid())
    return env


class _Process:
    def __init__(self, plugin: Mapping[str, Any]) -> None:
        self.ident = plugin["id"]
        self.changed_at = plugin["changed_at"]
        self.lock = threading.Lock()
        self.used_at = time.monotonic()
        self.over = False
        self._proc: Optional[subprocess.Popen] = None
        self._lines: "queue.Queue[Optional[bytes]]" = queue.Queue()
        self._folder, self._data = store.folder(self.ident), store.data_folder(self.ident)

    def _start(self) -> None:
        if not (self._folder / "main.py").is_file():
            raise Broken(_t("state.filesGone", "its files are gone. Install it again"))
        self._data.mkdir(parents=True, exist_ok=True)
        extra: Dict[str, Any] = {}
        if os.name == "nt":
            extra["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(  # noqa: S603 - our own interpreter and runner
                [sys.executable, "-I", "-B", "-X", "utf8", str(_RUNNER), str(self._folder), str(self._data)],
                cwd=str(self._data), env=_environment(self._data), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, **extra)
        except OSError as exc:      # no memory, no processes left: not its fault
            raise Stopped(_t("state.cantStart", f"It can't be started right now: {exc}", error=exc)) from None
        child_processes.goes_first(proc.pid)
        self._proc, self._lines = proc, queue.Queue()
        threading.Thread(target=self._read, args=(proc, self._lines), daemon=True, name="plugin-answers").start()
        threading.Thread(target=self._listen, args=(proc,), daemon=True, name="plugin-log").start()
        ready = self._next(time.monotonic() + START_S)
        if not ready.get("ready"):
            raise Broken(_t("state.doesntStart", f"it doesn't start: {str(ready.get('error') or '')[:300]}",
                            error=str(ready.get("error") or "")[:300]))

    @staticmethod
    def _read(proc: subprocess.Popen, lines: "queue.Queue[Optional[bytes]]") -> None:
        assert proc.stdout is not None      # both are pipes, see _start
        try:
            while True:
                line = proc.stdout.readline(MOST + 1)
                if not line:
                    break
                lines.put(line)
                if len(line) > MOST:
                    break
        except (OSError, ValueError):
            pass
        lines.put(None)

    def _listen(self, proc: subprocess.Popen) -> None:
        assert proc.stderr is not None
        try:
            while line := proc.stderr.readline(2000):
                note(self.ident, line.decode("utf-8", "replace"))
        except (OSError, ValueError):
            pass

    def _memory_mb(self) -> float:
        proc = self._proc
        if proc is None:
            return 0.0
        try:
            import psutil
            me = psutil.Process(proc.pid)
            return sum(p.memory_info().rss for p in [me, *me.children(recursive=True)]) / (1024 * 1024)
        except Exception:  # noqa: BLE001 - gone, or no psutil: nothing to measure
            return 0.0

    def _next(self, until: float) -> Dict[str, Any]:
        while True:
            left = until - time.monotonic()
            if left <= 0:
                raise Broken(_t("state.tookTooLong", "it took too long"))
            try:
                line = self._lines.get(timeout=min(0.5, left))
            except queue.Empty:
                if self._memory_mb() > MEMORY_MB:
                    raise Broken(_t("state.tooMuchMemory",
                                    f"it took more than {MEMORY_MB} MB of memory", mb=MEMORY_MB)) from None
                continue
            if self.over:
                raise Off(_t("state.pluginsOff", "Plugins were switched off"))
            if line is None:
                raise Broken(_t("state.crashed", "it crashed"))
            if len(line) > MOST:
                raise Broken(_t("state.answeredTooMuch", "it answered too much"))
            try:
                out = json.loads(line)
            except ValueError:
                raise Broken(_t("state.unreadableAnswer", "it answered something that can't be read")) from None
            if not isinstance(out, dict):
                raise Broken(_t("state.unreadableAnswer", "it answered something that can't be read"))
            return out

    def _say(self, what: Mapping[str, Any]) -> None:
        # ended from another thread: it's None, or its pipe is closed
        pipe = self._proc.stdin if self._proc else None
        try:
            if pipe is None:
                raise OSError("no process")
            pipe.write(json.dumps(what).encode("ascii") + b"\n")
            pipe.flush()
        except (OSError, ValueError):
            raise (Off(_t("state.pluginsOff", "Plugins were switched off"))
                   if self.over else Broken(_t("state.crashed", "it crashed"))) from None

    def ask(self, do: str, args: List[Any], context: Mapping[str, Any], seconds: float,
            answer: Callable[[str, Dict[str, Any]], Any]) -> Any:
        """with ``lock`` held"""
        # a pipe that is full and never read would hold us for good
        guard = threading.Timer(seconds + START_S + 5, self.end)
        guard.daemon = True
        guard.start()
        try:
            if self._proc is None or self._proc.poll() is not None:
                self._start()
            until, call = time.monotonic() + seconds, uuid.uuid4().hex
            self._say({"id": call, "do": do, "args": args, **context})
            while True:
                got = self._next(until)
                if got.get("id") != call:
                    raise Broken(_t("state.answeredUnasked", "it answered something nobody asked"))
                if "ask" in got:
                    asked = got.get("args")
                    self._say(answer(str(got["ask"]), asked if isinstance(asked, dict) else {}))
                    continue
                if got.get("ok"):
                    return got.get("result")
                if "stop" in got:
                    raise Stopped(str(got["stop"])[:500] or _t("state.cantDoThat", "It can't do that"))
                raise Broken(str(got.get("error") or _t("state.broke", "it broke"))[:500])
        except Broken:
            self.end()
            raise
        finally:
            guard.cancel()
            self.used_at = time.monotonic()

    def end(self) -> None:
        """this process and what it started, nothing else"""
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            import psutil
            for child in psutil.Process(proc.pid).children(recursive=True):
                child.kill()
        except Exception:  # noqa: BLE001 - it's gone already, or there's no psutil
            logger.debug("plugin %s: nothing else to end", self.ident)
        try:
            proc.kill()
            proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            logger.debug("plugin %s: its process didn't end", self.ident)
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if pipe is not None:
                    pipe.close()
            except OSError:
                pass


# ── all of them ──────────────────────────────────────────────────────────

_LOCK = threading.Lock()            # guards the table alone, never held while a plugin works
_PROCESSES: Dict[Tuple[str, str], _Process] = {}
_REAPER: Optional[threading.Timer] = None


def _process(plugin: Mapping[str, Any], lane: str) -> _Process:
    old = None
    with _LOCK:
        now = _PROCESSES.get((plugin["id"], lane))
        if now is None or now.changed_at != plugin["changed_at"]:
            old, now = now, _Process(plugin)
            _PROCESSES[(plugin["id"], lane)] = now
        _arm()
    if old is not None:
        _let_go([old])
    return now


def _let_go(them: List[_Process]) -> None:
    for one in them:
        one.over = True
        one.end()


def _arm() -> None:
    global _REAPER
    if _REAPER is None and _PROCESSES:
        _REAPER = threading.Timer(max(1.0, IDLE_S / 4), _reap)
        _REAPER.daemon = True
        _REAPER.start()


def _reap() -> None:
    global _REAPER
    idle = []
    with _LOCK:
        _REAPER = None
        for key, one in list(_PROCESSES.items()):
            # a held lock is a plugin at work
            if time.monotonic() - one.used_at >= IDLE_S and one.lock.acquire(blocking=False):
                one.lock.release()
                idle.append(_PROCESSES.pop(key))
        _arm()
    _let_go(idle)


def stop(ident: str, lane: Optional[str] = None) -> None:
    """switched off, updated or deleted: what it's doing ends now. ``lane``: only
    that, for a download somebody cancelled"""
    with _LOCK:
        them = [_PROCESSES.pop(k) for k in list(_PROCESSES) if k[0] == ident and lane in (None, k[1])]
    _let_go(them)


def stop_all() -> None:
    with _LOCK:
        them = list(_PROCESSES.values())
        _PROCESSES.clear()
    _let_go(them)


def running() -> List[str]:
    with _LOCK:
        return sorted({k[0] for k in _PROCESSES})


def call(db: Any, plugin: Mapping[str, Any], do: str, args: List[Any], *, profile: int, seconds: float,
         check: Callable[[Any], Any] = lambda out: out, lane: str = QUICK, trial: bool = False) -> Any:
    """ask a plugin something and wait for it. ``check`` reads its answer and
    raises ``Broken`` when that isn't what this is about. ``trial``: from its
    author, who may run one that is off, and whose mistakes don't count"""
    if safe_mode():
        raise Off(_t("state.pluginsOffServer", "Plugins are switched off on this server"))
    ident, name = plugin["id"], plugin["manifest"]["name"]
    until = time.monotonic() + seconds
    while True:
        process = _process(plugin, "trial" if trial else lane)
        if not process.lock.acquire(timeout=max(0.0, until - time.monotonic())):
            raise Busy(_t("state.busy", f"{name} is busy", name=name))
        # as it is now: it may have been switched off while this waited
        now = store.get(db, ident)
        if now is None or not (trial or now["is_on"]):
            process.lock.release()
            raise Off(_t("state.switchedOff", f"{name} is switched off", name=name))
        if process.over or process.changed_at != now["changed_at"]:
            process.lock.release()          # it was idle, or updated: a new one
            plugin = now
            continue
        break
    try:
        out = check(process.ask(do, args, _context(db, now, profile), seconds,
                                lambda what, more: _answer(db, now, profile, what, more)))
    except Broken as exc:
        note(ident, f"{do}: {exc}", "error")
        if not trial and store.strike(db, ident, str(exc)):
            note(ident, f"switched off: it broke {store.STRIKES} times in a row", "error")
            stop(ident)
        raise
    finally:
        process.lock.release()
    if not trial:
        store.fine(db, now)
    return out


def _context(db: Any, plugin: Mapping[str, Any], profile: int) -> Dict[str, Any]:
    return {"settings": store.settings(db, plugin), "mine": store.settings(db, plugin, profile) if profile else {},
            "profile": int(profile)}


def _answer(db: Any, plugin: Mapping[str, Any], profile: int, what: str, more: Dict[str, Any]) -> Dict[str, Any]:
    from core.plugins import asks
    return asks.answer(db, plugin, profile, what, more)

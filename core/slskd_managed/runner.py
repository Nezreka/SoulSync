"""the slskd SoulSync runs for the person ("Let SoulSync run it").

off unless they choose it in Settings > Downloads > Soulseek. then one thread
here keeps one slskd child going:

  - installs it the first time (core/slskd_managed/release.py), into
    <data folder>/slskd, never a temp folder or a music folder;
  - writes its slskd.yml and starts it, with the secrets in its environment
    only (conf.py), the page and the api on 127.0.0.1 unless the person opened
    the page up;
  - points soulseek.slskd_url and soulseek.api_key at it;
  - starts it again when it dies, waiting longer each time (2 s up to 5 min),
    and back to short waits once it has stayed up 10 minutes;
  - reads its console into a log file and the last few hundred lines, with
    the password and keys blanked, and picks out why it isn't on the network
    (a bad login, a ban, a port in use);
  - checks github once a day and updates only when nothing is downloading or
    uploading. the new one has to answer within 90 s or the old one goes back
    and that version is skipped;
  - stops it cleanly when the server stops (its own shutdown call first, then
    a terminate, then a kill).

the person's own slskd ("I run slskd myself") is never touched: nothing here
runs unless soulseek.run_mode is "managed".
"""

from __future__ import annotations

import collections
import json
import os
import platform
import re
import shutil
import subprocess
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional

from core.slskd_managed import conf, release
from utils.logging_config import get_logger

logger = get_logger("slskd_managed")

MODE_KEY = "soulseek.run_mode"
MANAGED = "managed"
SELF = "self"

BACKOFF = (2, 5, 15, 30, 60, 120, 300)
STABLE_AFTER = 600.0          # up this long: the next crash starts the waits again
HEALTH_EVERY = 5.0
UPDATE_EVERY = 24 * 3600.0
UPDATE_BUSY_RETRY = 600.0
FIRST_UPDATE_CHECK = 300.0     # downloads running: look again in 10 minutes
NEW_VERSION_GRACE = 90.0      # a new version answers within this, or it goes back
FIRST_START_GRACE = 120.0     # the first start migrates its database
STOP_GRACE = 10.0
LOG_LINES = 400
LOG_FILE_MAX = 2 * 1024 * 1024

# why slskd isn't on the network, from its console. slskd words these a few
# ways over its versions, so the patterns are loose
_WHY = (
    ("another_slskd", re.compile(r"an instance of slskd is already running", re.I),
     "another slskd is already running on this machine"),
    ("bad_login", re.compile(r"INVALIDPASS|INVALIDUSERNAME|EMPTYPASSWORD|login (was )?rejected|rejected (the )?login|invalid (user ?name|password)", re.I),
     "Soulseek turned down the username or password"),
    ("banned", re.compile(r"\bbanned\b", re.I),
     "Soulseek's server has banned this login or address for now"),
    ("kicked", re.compile(r"kicked from (the )?server|logged in (from|somewhere) else|another (client|session)", re.I),
     "the same Soulseek login signed in somewhere else"),
    ("port", re.compile(r"address already in use|only one usage of each socket address|failed to (start|bind) (the )?listener", re.I),
     "the Soulseek port is taken by another program"),
    ("unreachable", re.compile(r"(failed to connect|unable to connect|connection refused|timed out).{0,80}(server|vps\.slsknet|2271)", re.I),
     "can't reach the Soulseek server"),
)


# slskd allows one copy of itself per login session (a named mutex on
# "slskd"). on windows that's the whole desktop, so a slskd the person already
# runs keeps this one from starting. that is said plainly and not retried.
ANOTHER_SLSKD = ("another slskd is already running on this machine, and slskd runs only one "
                 "at a time. stop it, or keep \"I run slskd myself\"")
_ALREADY = re.compile(r"an instance of slskd is already running", re.I)


def default_root() -> str:
    env = os.environ.get("SOULSYNC_SLSKD_HOME")
    if env:
        return os.path.abspath(env)
    from core.backup_bundle_boot import data_dir
    return os.path.join(data_dir(), "slskd")


def _requests_session():
    import requests
    return requests.Session()


class _Http:
    """the few calls made to the child's own api"""

    def __init__(self, session_factory: Callable[[], Any]):
        self._factory = session_factory
        self._session = None

    def _s(self):
        if self._session is None:
            self._session = self._factory()
        return self._session

    def call(self, method: str, url: str, api_key: str, timeout: float = 4.0,
             json_body: Any = None, bearer: Optional[str] = None):
        headers = {"Authorization": f"Bearer {bearer}"} if bearer else {"X-API-Key": api_key}
        kwargs: Dict[str, Any] = {"headers": headers, "timeout": timeout}
        if json_body is not None:
            kwargs["json"] = json_body
        resp = self._s().request(method, url, **kwargs)
        body = None
        try:
            body = resp.json()
        except Exception:  # noqa: BLE001
            body = None
        return resp.status_code, body


class ManagedSlskd:
    def __init__(self, config, *, root: Optional[str] = None,
                 session_factory: Callable[[], Any] = _requests_session,
                 popen: Callable[..., Any] = subprocess.Popen,
                 now: Callable[[], float] = time.time,
                 system: Optional[str] = None,
                 on_connection_change: Optional[Callable[[], None]] = None,
                 download_path: Optional[Callable[[], str]] = None):
        self.config = config
        self.root = os.path.abspath(root or default_root())
        self._session_factory = session_factory
        self._popen = popen
        self._now = now
        self.system = (system or platform.system()).lower()
        self._on_connection_change = on_connection_change
        self._download_path = download_path
        self._http = _Http(session_factory)

        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._want = False
        self._closing = False
        self._restart_req = False
        self._update_req = False
        self._cancel_install = False

        self.child = None
        self._reader: Optional[threading.Thread] = None
        self._lines: Deque[str] = collections.deque(maxlen=LOG_LINES)
        self._secrets: List[str] = []

        self.state = "off"
        self.detail = ""
        self.error = ""
        self.version: Optional[str] = None
        self.started_at: Optional[float] = None
        self.healthy_since: Optional[float] = None
        self.failures = 0
        self.restarts = 0
        self.retry_at: Optional[float] = None
        self.last_exit: Optional[int] = None
        self.install_progress: Optional[Dict[str, int]] = None
        self.network: Dict[str, Any] = {"connected": False, "logged_in": False, "state": "", "why": "", "why_code": ""}
        self.update_info: Dict[str, Any] = {"latest": None, "checked_at": None, "result": "", "waiting": False}
        self._next_check: float = 0.0
        self._last_health = 0.0

    # ── paths and records ──

    @property
    def versions_dir(self) -> str:
        return os.path.join(self.root, "versions")

    @property
    def app_dir(self) -> str:
        return os.path.join(self.root, "app")

    @property
    def incomplete_dir(self) -> str:
        return os.path.join(self.root, "incomplete")

    @property
    def log_path(self) -> str:
        return os.path.join(self.root, "logs", "console.log")

    @property
    def _state_path(self) -> str:
        return os.path.join(self.root, "state.json")

    @property
    def _pid_path(self) -> str:
        return os.path.join(self.root, "slskd.pid")

    def _read_state(self) -> Dict[str, Any]:
        try:
            with open(self._state_path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_state(self, **changes) -> Dict[str, Any]:
        data = self._read_state()
        data.update(changes)
        os.makedirs(self.root, exist_ok=True)
        tmp = self._state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, self._state_path)
        return data

    def installed(self) -> Optional[Dict[str, Any]]:
        ver = self._read_state().get("current")
        if not ver:
            return None
        rec = release.read_install_record(os.path.join(self.versions_dir, ver))
        return rec if rec and rec.get("version") == ver else None

    # ── settings ──

    def _cfg(self, key: str, default=None):
        return self.config.get(f"soulseek.managed.{key}", default)

    def enabled(self) -> bool:
        return self.config.get(MODE_KEY, SELF) == MANAGED

    def base_url(self) -> str:
        return f"http://{conf.LOOPBACK}:{int(self._cfg('http_port') or 0)}"

    def _point_soulsync_here(self) -> None:
        """soulseek.slskd_url and api_key are the managed one's. 127.0.0.1,
        not localhost: in docker 'localhost' is rewritten to the host."""
        url = self.base_url()
        key = self._cfg("api_key") or ""
        changed = False
        if self.config.get("soulseek.slskd_url", "") != url:
            self.config.set("soulseek.slskd_url", url)
            changed = True
        if key and self.config.get("soulseek.api_key", "") != key:
            self.config.set("soulseek.api_key", key)
            changed = True
        if changed and self._on_connection_change:
            try:
                self._on_connection_change()
            except Exception as exc:  # noqa: BLE001
                logger.debug("reloading the soulseek client failed: %s", exc)

    def downloads_dir(self) -> str:
        path = self._download_path() if self._download_path else self.config.get("soulseek.download_path", "./downloads")
        return os.path.abspath(path or "./downloads")

    # ── commands (any thread) ──

    def start(self) -> None:
        with self._lock:
            if self._closing:
                return
            self._want = True
            self._cancel_install = False
            self.failures = 0
            self.retry_at = None
            if self.state in ("off", "stopped", "error"):
                self._set("starting", "starting")
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="slskd-managed", daemon=True)
                self._thread.start()
        self._wake.set()

    def stop(self, *, final_state: str = "stopped") -> None:
        with self._lock:
            self._want = False
            self._cancel_install = True
        self._wake.set()
        self._stop_child()
        with self._lock:
            self._set(final_state, "stopped" if final_state == "stopped" else "")

    def restart(self) -> None:
        with self._lock:
            self._restart_req = self.child is not None
        self.start()

    def check_update(self) -> None:
        with self._lock:
            self._update_req = True
            self._next_check = 0.0
        self._wake.set()

    def shutdown(self, timeout: float = 15.0) -> None:
        """the server is stopping: stop the child, end the thread"""
        with self._lock:
            self._closing = True
            self._want = False
            self._cancel_install = True
        self._wake.set()
        self._stop_child()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    # ── status ──

    def _set(self, state: str, detail: str = "", error: Optional[str] = None) -> None:
        self.state = state
        self.detail = detail
        if error is not None:
            self.error = error

    def status(self) -> Dict[str, Any]:
        rec = self.installed()
        child = self.child
        pid = getattr(child, "pid", None) if child is not None and child.poll() is None else None
        return {
            "enabled": self.enabled(),
            "state": self.state,
            "detail": self.detail,
            "error": self.error,
            "version": self.version or (rec or {}).get("version"),
            "installed": bool(rec),
            "verified": (rec or {}).get("verified") or "",
            "sha256": (rec or {}).get("zip_sha256") or "",
            "pid": pid,
            "started_at": self.started_at,
            "uptime": int(self._now() - self.healthy_since) if self.healthy_since and pid else None,
            "restarts": self.restarts,
            "failures": self.failures,
            "retry_in": max(0, int(self.retry_at - self._now())) if self.retry_at else None,
            "last_exit": self.last_exit,
            "install_progress": dict(self.install_progress) if self.install_progress else None,
            "network": dict(self.network),
            "update": dict(self.update_info),
            "auto_update": bool(self._cfg("auto_update", True)),
            "http_port": self._cfg("http_port"),
            "listen_port": self._cfg("listen_port"),
            "expose_web": bool(self._cfg("expose_web", False)),
            "username": self._cfg("username") or "",
            "has_password": bool(self._cfg("password")),
            "url": self.base_url() if self._cfg("http_port") else "",
            "folder": self.root,
            "downloads": self.downloads_dir(),
            "shares": list(self._cfg("shares") or []),
        }

    def log_tail(self, lines: int = 200) -> List[str]:
        lines = max(1, min(int(lines or 200), LOG_LINES))
        return list(self._lines)[-lines:]

    def memory_bytes(self) -> Optional[int]:
        child = self.child
        if child is None or child.poll() is not None:
            return None
        try:
            import psutil
            return int(psutil.Process(child.pid).memory_info().rss)
        except Exception:  # noqa: BLE001
            return None

    # ── the loop ──

    def _loop(self) -> None:
        while True:
            with self._lock:
                if self._closing:
                    break
                want = self._want
                restart = self._restart_req
                self._restart_req = False
            try:
                if not want:
                    if self.child is not None:
                        self._stop_child()
                    self._wake.wait(30)
                    self._wake.clear()
                    continue
                if restart and self.child is not None:
                    self._set("starting", "restarting")
                    self._stop_child()
                if self.child is None:
                    if self.retry_at and self._now() < self.retry_at:
                        self._wait(min(self.retry_at - self._now(), 5.0))
                        continue
                    self._launch_current()
                    continue
                rc = self.child.poll()
                if rc is not None:
                    self._child_died(rc)
                    continue
                self._health()
                self._maybe_update()
            except _Fatal as exc:
                logger.warning("managed slskd stopped: %s", exc)
                with self._lock:
                    self._want = False
                self._stop_child()
                self._set("error", str(exc), error=str(exc))
                continue
            except Exception as exc:  # noqa: BLE001
                if not self._want or self._closing:
                    continue   # stopped while it was starting or downloading
                logger.error("managed slskd: %s", exc)
                self._schedule_retry(str(exc))
                continue
            self._wait(1.0)
        self._stop_child()

    def _wait(self, seconds: float) -> None:
        self._wake.wait(max(0.05, seconds))
        self._wake.clear()

    def _schedule_retry(self, why: str) -> None:
        self.failures += 1
        delay = BACKOFF[min(self.failures - 1, len(BACKOFF) - 1)]
        self.retry_at = self._now() + delay
        self._set("error", f"{why}. trying again in {delay} s", error=why)

    def _child_died(self, rc: int) -> None:
        up = (self._now() - self.healthy_since) if self.healthy_since else 0.0
        self.last_exit = rc
        self._close_child()
        if self._another_running():
            raise _Fatal(ANOTHER_SLSKD)
        if up >= STABLE_AFTER:
            self.failures = 0
        self.restarts += 1
        logger.warning("managed slskd exited with code %s after %d s", rc, int(up))
        self._schedule_retry(f"slskd stopped on its own (exit code {rc})")

    # ── install ──

    def _progress(self, got: int, total: int) -> None:
        if self._cancel_install:
            raise release.ReleaseError("stopped")
        self.install_progress = {"bytes": got, "total": total}

    def _install_latest(self) -> Dict[str, Any]:
        self._set("installing", "asking github for the newest slskd")
        try:
            suffix = release.asset_suffix(self.system)
        except release.Unsupported as exc:
            raise _Fatal(str(exc)) from exc
        session = self._session_factory()
        try:
            rel = release.latest_release(session, suffix)
            self._set("installing", f"downloading slskd {rel['version']}")
            self.install_progress = {"bytes": 0, "total": rel["size"]}
            self._cancel_install = False
            rec = release.install(session, rel, self.versions_dir, system=self.system,
                                  progress=self._progress)
        except release.VerifyError as exc:
            raise _Fatal(str(exc)) from exc
        finally:
            self.install_progress = None
        self._write_state(current=rec["version"])
        self.update_info.update(latest=rec["version"], checked_at=self._now())
        self._next_check = self._now() + UPDATE_EVERY
        return rec

    # ── start ──

    def _launch_current(self) -> None:
        if not self.enabled():
            with self._lock:
                self._want = False
            self._set("off")
            return
        if not self._cfg("username") or not self._cfg("password"):
            raise _Fatal("no Soulseek username and password saved yet")
        rec = self.installed()
        first = rec is None
        if first:
            rec = self._install_latest()
            # the first run sets up its database, give it longer
        grace = FIRST_START_GRACE if first else NEW_VERSION_GRACE
        if not self._start_version(rec["version"], grace):
            raise RuntimeError(f"slskd {rec['version']} didn't answer")

    def _ports(self) -> None:
        port = int(self._cfg("http_port") or 0)
        if not port or not conf.port_free(port):
            port = conf.free_port()
            self.config.set("soulseek.managed.http_port", port)
        listen = int(self._cfg("listen_port") or 0) or conf.DEFAULT_LISTEN_PORT
        if not conf.port_free(listen, "0.0.0.0"):
            new = conf.free_listen_port(listen)
            logger.info("Soulseek port %s is taken, using %s", listen, new)
            listen = new
        if listen != self._cfg("listen_port"):
            self.config.set("soulseek.managed.listen_port", listen)

    def _start_version(self, version: str, grace: float) -> bool:
        """start one installed version and wait for its api. False (and the
        child stopped) when it never answered."""
        folder = os.path.join(self.versions_dir, version)
        rec = release.read_install_record(folder)
        if not rec:
            raise RuntimeError(f"slskd {version} isn't installed")
        try:
            exe = release.check_installed(folder, rec)
        except release.VerifyError as exc:
            raise _Fatal(str(exc)) from exc
        self._kill_orphan()
        self._ports()
        os.makedirs(self.app_dir, exist_ok=True)
        os.makedirs(self.incomplete_dir, exist_ok=True)
        downloads = self.downloads_dir()
        os.makedirs(downloads, exist_ok=True)
        shares = [p for p in (self._cfg("shares") or []) if os.path.isdir(p)]
        expose = bool(self._cfg("expose_web", False))
        yml = conf.render_yml(downloads=downloads, incomplete=self.incomplete_dir,
                              http_port=int(self._cfg("http_port")),
                              listen_port=int(self._cfg("listen_port")),
                              shares=shares, expose_web=expose)
        with open(os.path.join(self.app_dir, "slskd.yml"), "w", encoding="utf-8") as fh:
            fh.write(yml)
        api_key = self._cfg("api_key") or ""
        if not api_key:
            api_key = conf.new_api_key()
            self.config.set("soulseek.managed.api_key", api_key)
        web_password = self._cfg("web_password") or ""
        if not web_password:
            web_password = conf.new_web_password()
            self.config.set("soulseek.managed.web_password", web_password)
        password = self._cfg("password") or ""
        env = conf.child_env(app_dir=self.app_dir, username=self._cfg("username") or "",
                             password=password, api_key=api_key, web_password=web_password,
                             http_port=int(self._cfg("http_port")), expose_web=expose)
        self._secrets = conf.secret_values(password, api_key, web_password)
        self._point_soulsync_here()

        self._set("starting", f"starting slskd {version}")
        self.network.update(connected=False, logged_in=False, state="", why="", why_code="")
        kwargs: Dict[str, Any] = dict(cwd=self.app_dir, env=env, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if self.system == "windows":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        child = self._popen([exe], **kwargs)
        with self._lock:
            self.child = child
        self.started_at = self._now()
        self.healthy_since = None
        self.version = version
        self._write_pid(child, exe)
        self._start_reader(child)
        logger.info("managed slskd %s started (pid %s, api on %s)", version,
                    getattr(child, "pid", "?"), self.base_url())

        deadline = self._now() + grace
        while self._now() < deadline:
            if self._closing or not self._want:
                return True   # stopping anyway; the loop tidies up
            if child.poll() is not None:
                if self._another_running():
                    self._close_child()
                    raise _Fatal(ANOTHER_SLSKD)
                break
            if self._health(force=True):
                return True
            self._wait(1.0)
        self._stop_child()
        return False

    def _write_pid(self, child, exe: str) -> None:
        try:
            with open(self._pid_path, "w", encoding="utf-8") as fh:
                json.dump({"pid": getattr(child, "pid", None), "exe": exe}, fh)
        except OSError:
            pass

    def _kill_orphan(self) -> None:
        """a slskd left running by a SoulSync that was killed outright still
        holds the ports. kill it only when it is ours: its program is inside
        this folder."""
        try:
            with open(self._pid_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return
        pid = data.get("pid") if isinstance(data, dict) else None
        if not pid or (self.child is not None and getattr(self.child, "pid", None) == pid):
            return
        try:
            import psutil
            proc = psutil.Process(int(pid))
            exe = os.path.abspath(proc.exe())
        except Exception:  # noqa: BLE001
            self._rm_pid()
            return
        if not exe.startswith(os.path.abspath(self.versions_dir) + os.sep):
            self._rm_pid()
            return
        logger.warning("stopping a slskd left over from before (pid %s)", pid)
        try:
            proc.terminate()
            proc.wait(STOP_GRACE)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                logger.debug("ignored", exc_info=True)
        self._rm_pid()

    def _rm_pid(self) -> None:
        try:
            os.remove(self._pid_path)
        except OSError:
            pass

    # ── console ──

    def _start_reader(self, child) -> None:
        stream = getattr(child, "stdout", None)
        if stream is None:
            return
        self._reader = threading.Thread(target=self._read, args=(child, stream),
                                        name="slskd-managed-log", daemon=True)
        self._reader.start()

    def _read(self, child, stream) -> None:
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        try:
            while True:
                raw = stream.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
                self.take_line(line.rstrip("\r\n"))
        except Exception as exc:  # noqa: BLE001
            logger.debug("slskd console closed: %s", exc)

    _ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

    def take_line(self, line: str) -> None:
        line = conf.redact(self._ANSI.sub("", line), self._secrets)
        if not line.strip():
            return
        self._lines.append(line)
        self._note_why(line)
        try:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            if os.path.exists(self.log_path) and os.path.getsize(self.log_path) > LOG_FILE_MAX:
                os.replace(self.log_path, self.log_path + ".1")
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    def _note_why(self, line: str) -> None:
        for code, pattern, words in _WHY:
            if pattern.search(line):
                self.network.update(why=words, why_code=code)
                return

    # ── health ──

    def _health(self, force: bool = False) -> bool:
        now = self._now()
        if not force and now - self._last_health < HEALTH_EVERY:
            return self.healthy_since is not None
        self._last_health = now
        key = self._cfg("api_key") or ""
        try:
            code, body = self._http.call("GET", f"{self.base_url()}/api/v0/server", key)
        except Exception:  # noqa: BLE001
            code, body = 0, None
        if code != 200:
            if self.healthy_since is not None and code in (401, 403):
                self._set("error", "slskd turned down SoulSync's key", error="slskd turned down SoulSync's key")
            return False
        body = body if isinstance(body, dict) else {}
        logged_in = bool(body.get("isLoggedIn"))
        connected = bool(body.get("isConnected"))
        self.network.update(connected=connected, logged_in=logged_in, state=str(body.get("state") or ""))
        if logged_in:
            self.network.update(why="", why_code="")
        if self.healthy_since is None:
            self.healthy_since = now
            self.retry_at = None
            if not self._next_check:
                # the first look for an update waits for the server to settle
                self._next_check = now + FIRST_UPDATE_CHECK
        if self.healthy_since and now - self.healthy_since >= STABLE_AFTER:
            self.failures = 0
        if self.state not in ("updating",):
            self._set("running", f"slskd {self.version}", error="")
        return True

    # ── updates ──

    def _busy(self) -> bool:
        """anything downloading or uploading right now. unknown counts as busy."""
        key = self._cfg("api_key") or ""
        try:
            code, downloads = self._http.call("GET", f"{self.base_url()}/api/v0/transfers/downloads", key, 8.0)
            if code != 200:
                return True
            if any(not str(f.get("state") or "").startswith("Completed") for f in _files(downloads)):
                return True
            code, uploads = self._http.call("GET", f"{self.base_url()}/api/v0/transfers/uploads", key, 8.0)
            if code != 200:
                return True
            return any("InProgress" in str(f.get("state") or "") for f in _files(uploads))
        except Exception:  # noqa: BLE001
            return True

    def _maybe_update(self) -> None:
        now = self._now()
        asked = self._update_req
        if not asked and (not self._cfg("auto_update", True) or now < self._next_check):
            return
        if self.healthy_since is None:
            return
        self._update_req = False
        self._next_check = now + UPDATE_EVERY
        try:
            rel = release.latest_release(self._session_factory(), release.asset_suffix(self.system))
        except release.ReleaseError as exc:
            self.update_info.update(checked_at=now, result=f"couldn't check: {exc}")
            return
        current = self.version or (self.installed() or {}).get("version") or "0.0.0"
        self.update_info.update(latest=rel["version"], checked_at=now)
        bad = set(self._read_state().get("bad") or [])
        if release.version_key(rel["version"]) <= release.version_key(current):
            self.update_info.update(result="up to date", waiting=False)
            return
        if rel["version"] in bad:
            self.update_info.update(result=f"slskd {rel['version']} didn't start here before, staying on {current}",
                                    waiting=False)
            return
        if self._busy():
            self.update_info.update(result=f"slskd {rel['version']} is out, waiting for downloads to finish",
                                    waiting=True)
            self._next_check = now + UPDATE_BUSY_RETRY
            return
        self._update_to(rel, current)

    def _update_to(self, rel: Dict[str, Any], current: str) -> None:
        self.update_info["waiting"] = False
        self._set("updating", f"downloading slskd {rel['version']}")
        self._cancel_install = False
        try:
            # the old one keeps running while the new one downloads
            release.install(self._session_factory(), rel, self.versions_dir, system=self.system,
                            progress=self._progress)
        except release.ReleaseError as exc:
            self.install_progress = None
            self.update_info["result"] = f"update to {rel['version']} failed: {exc}"
            self._set("running", f"slskd {current}")
            return
        self.install_progress = None
        self._set("updating", f"switching to slskd {rel['version']}")
        self._stop_child()
        ok = False
        try:
            ok = self._start_version(rel["version"], NEW_VERSION_GRACE)
        except Exception as exc:  # noqa: BLE001
            logger.warning("slskd %s failed to start: %s", rel["version"], exc)
            ok = False
        if ok:
            self._write_state(current=rel["version"], previous=current)
            self._prune(keep={rel["version"], current})
            self.update_info["result"] = f"updated from {current} to {rel['version']}"
            logger.info("managed slskd updated %s -> %s", current, rel["version"])
            self._set("running", f"slskd {rel['version']}")
            return
        state = self._read_state()
        self._write_state(bad=sorted(set(state.get("bad") or []) | {rel["version"]}), current=current)
        self.update_info["result"] = f"slskd {rel['version']} didn't start, went back to {current}"
        logger.warning("managed slskd %s didn't start, rolling back to %s", rel["version"], current)
        if not self._start_version(current, FIRST_START_GRACE):
            raise RuntimeError(f"slskd {current} didn't come back after the update was rolled back")

    def _prune(self, keep) -> None:
        try:
            names = os.listdir(self.versions_dir)
        except OSError:
            return
        for name in names:
            path = os.path.join(self.versions_dir, name)
            if name in keep or not os.path.isdir(path):
                continue
            if not re.fullmatch(r"\d+\.\d+\.\d+(\.partial)?", name):
                continue
            shutil.rmtree(path, ignore_errors=True)

    # ── stop ──

    def _close_child(self) -> None:
        with self._lock:
            child, self.child = self.child, None
        self.healthy_since = None
        self.network.update(connected=False, logged_in=False, state="")
        if child is not None:
            for stream in (getattr(child, "stdout", None),):
                try:
                    if stream is not None:
                        stream.close()
                except Exception:  # noqa: BLE001
                    logger.debug("ignored", exc_info=True)
        self._rm_pid()

    def _ask_to_stop(self) -> bool:
        base = self.base_url()
        try:
            code, body = self._http.call("POST", f"{base}/api/v0/session", "", 3.0,
                                         json_body={"username": conf.WEB_USERNAME,
                                                    "password": self._cfg("web_password") or ""})
            token = (body or {}).get("token") if code == 200 and isinstance(body, dict) else None
            if not token:
                return False
            code, _ = self._http.call("DELETE", f"{base}/api/v0/application", "", 3.0, bearer=token)
            return code in (200, 202, 204)
        except Exception:  # noqa: BLE001
            return False

    def _another_running(self) -> bool:
        if self._reader is not None:
            self._reader.join(2.0)   # its last words
        return any(_ALREADY.search(line) for line in list(self._lines)[-5:])

    def _stop_child(self) -> None:
        child = self.child
        if child is None:
            return
        if child.poll() is None:
            # its own shutdown first: it closes its database and transfers.
            # slskd takes that call from a signed-in session only, not a key
            # (on linux and mac a terminate is a clean stop too; on windows
            # it is not)
            self._ask_to_stop()
            if not _wait_exit(child, STOP_GRACE):
                try:
                    child.terminate()
                except Exception:  # noqa: BLE001
                    logger.debug("ignored", exc_info=True)
                if not _wait_exit(child, 5.0):
                    try:
                        child.kill()
                    except Exception:  # noqa: BLE001
                        logger.debug("ignored", exc_info=True)
                    _wait_exit(child, 5.0)
        self.last_exit = child.poll()
        self._close_child()
        logger.info("managed slskd stopped")


class _Fatal(Exception):
    """stop trying until the person does something"""


def _wait_exit(child, seconds: float) -> bool:
    try:
        child.wait(timeout=seconds)
        return True
    except Exception:  # noqa: BLE001
        return child.poll() is not None


def _files(payload) -> List[Dict[str, Any]]:
    """the files in slskd's transfers listing: users > directories > files"""
    out: List[Dict[str, Any]] = []
    for user in payload or []:
        if not isinstance(user, dict):
            continue
        for d in user.get("directories") or []:
            for f in (d or {}).get("files") or []:
                if isinstance(f, dict):
                    out.append(f)
    return out


# ── the one per process ──

_instance: Optional[ManagedSlskd] = None
_instance_lock = threading.Lock()


def install_instance(instance: ManagedSlskd) -> ManagedSlskd:
    global _instance
    with _instance_lock:
        _instance = instance
    return instance


def get() -> Optional[ManagedSlskd]:
    return _instance


def boot(config, **kwargs) -> Optional[ManagedSlskd]:
    """at server start: make the one instance, and start it when the person
    chose this. the person's own slskd is never touched."""
    inst = _instance or install_instance(ManagedSlskd(config, **kwargs))
    if inst.enabled():
        if config.get("soulseek.managed.paused", False):
            inst._set("stopped", "stopped")   # stopped by hand, until Start
        else:
            inst.start()
    return inst


def shutdown() -> None:
    inst = _instance
    if inst is not None:
        inst.shutdown()

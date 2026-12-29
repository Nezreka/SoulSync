"""Process-isolated plugin host: subprocess lifecycle, filtered env, 60s idle
auto-kill, timeout watchdog, strict return schema validation, Safe Mode,
single-call ephemeral user_token mint/revoke, and 3-strikes auto-disable."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from core.plugins import store
from utils.logging_config import get_logger

logger = get_logger("plugins.host")

IDLE_TIMEOUT_SECONDS = 60.0
DEFAULT_CALL_TIMEOUT_SECONDS = 15.0

# Whitelisted environment variables passed to plugin child processes (NO host secrets!)
_SAFE_ENV_KEYS = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "PYTHONIOENCODING",
    "PYTHONUTF8",
)


class PluginError(Exception):
    """Expected user/domain error returned by a plugin (no strike)."""


class BrokenPluginError(Exception):
    """Unexpected crash, timeout, or schema violation (counts toward 3-strikes)."""


class SafeModeError(PluginError):
    """Raised when SOULSYNC_SAFE_MODE=true disables all plugin execution."""


def is_safe_mode() -> bool:
    return os.environ.get("SOULSYNC_SAFE_MODE", "").strip().lower() in ("1", "true", "yes", "on")


def build_filtered_env(repo_root: Optional[Path] = None) -> Dict[str, str]:
    """Return a minimal, secret-free environment dictionary for a plugin worker."""
    env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONUTF8"] = "1"
    root = repo_root or Path(__file__).resolve().parents[2]
    env["PYTHONPATH"] = str(root)
    return env


def validate_return_schema(action: str, result: Any) -> Any:
    """Strict host-side return schema check so plugins cannot inject arbitrary payloads."""
    if action.startswith("ui."):
        if not isinstance(result, Mapping):
            raise BrokenPluginError(f"{action} must return an object")
        sections = result.get("sections")
        if sections is not None:
            if not isinstance(sections, list):
                raise BrokenPluginError(f"{action}.sections must be a list")
            for idx, sec in enumerate(sections):
                if not isinstance(sec, Mapping) or not isinstance(sec.get("title"), str):
                    raise BrokenPluginError(f"{action}.sections[{idx}] must be an object with string 'title'")
                items = sec.get("items")
                if items is not None and not isinstance(items, list):
                    raise BrokenPluginError(f"{action}.sections[{idx}].items must be a list")
        return dict(result)
    if action == "search":
        if not isinstance(result, Mapping) or not isinstance(result.get("items"), list):
            raise BrokenPluginError("search must return {'items': [...]}")
        return dict(result)
    if action == "download_source.search":
        if not isinstance(result, Mapping) or not isinstance(result.get("candidates"), list):
            raise BrokenPluginError("download_source.search must return {'candidates': [...]}")
        return dict(result)
    if action == "playlist_importer.import":
        if not isinstance(result, Mapping) or not isinstance(result.get("tracks"), list):
            raise BrokenPluginError("playlist_importer.import must return {'tracks': [...]}")
        return dict(result)
    if not isinstance(result, (dict, list, str, int, float, bool, type(None))):
        raise BrokenPluginError(f"Unsupported return type from plugin: {type(result).__name__}")
    return result


class _PluginWorker:
    def __init__(self, plugin_id: str, plugin_dir: Path, entry: str, repo_root: Path):
        self.plugin_id = plugin_id
        self.plugin_dir = plugin_dir
        self.entry = entry
        self.repo_root = repo_root
        self.lock = threading.Lock()
        self.proc: Optional[subprocess.Popen[str]] = None
        self.last_used = time.monotonic()

    def _start_locked(self, timeout: float) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        runner_path = self.repo_root / "core" / "plugins" / "runner.py"
        self.proc = subprocess.Popen(
            [sys.executable, str(runner_path), str(self.plugin_dir), self.entry],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=build_filtered_env(self.repo_root),
            bufsize=1,
        )
        line = self._readline_with_timeout(timeout)
        if not line:
            self.kill_locked()
            raise BrokenPluginError(f"Plugin {self.plugin_id} exited during startup")
        try:
            ready_msg = json.loads(line)
        except ValueError as exc:
            self.kill_locked()
            raise BrokenPluginError(f"Plugin {self.plugin_id} emitted non-JSON startup line") from exc
        if not ready_msg.get("ready"):
            self.kill_locked()
            raise BrokenPluginError(f"Plugin {self.plugin_id} failed startup: {ready_msg.get('error')}")

    def _readline_with_timeout(self, timeout: float) -> Optional[str]:
        assert self.proc is not None and self.proc.stdout is not None
        box: Dict[str, Any] = {"line": None}

        def _reader() -> None:
            try:
                box["line"] = self.proc.stdout.readline()  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001
                box["line"] = None

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        t.join(timeout=timeout)
        if t.is_alive():
            self.kill_locked()
            raise BrokenPluginError(f"Plugin {self.plugin_id} timed out after {timeout:.1f}s")
        return box["line"]

    def call(self, action: str, payload: Mapping[str, Any], ctx: Mapping[str, Any], timeout: float) -> Any:
        with self.lock:
            self._start_locked(timeout)
            assert self.proc is not None and self.proc.stdin is not None
            req_id = uuid.uuid4().hex
            wire = json.dumps({"id": req_id, "action": action, "payload": dict(payload), "ctx": dict(ctx)})
            try:
                self.proc.stdin.write(wire + "\n")
                self.proc.stdin.flush()
            except OSError as exc:
                self.kill_locked()
                raise BrokenPluginError(f"Plugin {self.plugin_id} pipe broken: {exc}") from exc

            raw = self._readline_with_timeout(timeout)
            self.last_used = time.monotonic()
            if not raw:
                self.kill_locked()
                raise BrokenPluginError(f"Plugin {self.plugin_id} crashed while handling {action}")
            try:
                resp = json.loads(raw)
            except ValueError as exc:
                self.kill_locked()
                raise BrokenPluginError(f"Plugin {self.plugin_id} returned invalid JSON") from exc

            if not resp.get("ok"):
                err = str(resp.get("error") or "Unknown plugin error")
                if resp.get("error_kind") == "plugin_error":
                    raise PluginError(err)
                raise BrokenPluginError(err)
            return validate_return_schema(action, resp.get("result"))

    def kill_locked(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is None:
            return
        try:
            proc.kill()
            proc.wait(timeout=2)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Plugin worker %s kill cleanup error: %s", self.plugin_id, exc)

    def kill(self) -> None:
        with self.lock:
            self.kill_locked()


class PluginHost:
    """Manages isolated plugin worker subprocesses, idle eviction, and strike tracking."""

    def __init__(
        self,
        *,
        idle_timeout_seconds: float = IDLE_TIMEOUT_SECONDS,
        call_timeout_seconds: float = DEFAULT_CALL_TIMEOUT_SECONDS,
        repo_root: Optional[Path] = None,
    ) -> None:
        self.idle_timeout_seconds = float(idle_timeout_seconds)
        self.call_timeout_seconds = float(call_timeout_seconds)
        self.repo_root = repo_root or Path(__file__).resolve().parents[2]
        self._lock = threading.Lock()
        self._workers: Dict[str, _PluginWorker] = {}
        self._reaper_started = False

    def _ensure_reaper_locked(self) -> None:
        if self._reaper_started:
            return
        self._reaper_started = True

        def _reaper_loop() -> None:
            interval = max(1.0, min(15.0, self.idle_timeout_seconds / 4.0))
            while True:
                time.sleep(interval)
                try:
                    self.sweep_idle()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Plugin idle reaper error: %s", exc)

        threading.Thread(target=_reaper_loop, daemon=True, name="plugin-idle-reaper").start()

    def _get_worker(self, worker_key: str, plugin_id: str, plugin_dir: Path, entry: str) -> _PluginWorker:
        with self._lock:
            self._ensure_reaper_locked()
            worker = self._workers.get(worker_key)
            if worker is None or worker.plugin_dir != plugin_dir or worker.entry != entry:
                if worker is not None:
                    worker.kill()
                worker = _PluginWorker(plugin_id, plugin_dir, entry, self.repo_root)
                self._workers[worker_key] = worker
            return worker

    def sweep_idle(self, *, now_monotonic: Optional[float] = None) -> int:
        """Auto-kill workers that have been idle longer than ``idle_timeout_seconds``."""
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        killed = 0
        with self._lock:
            stale_keys = [
                k for k, w in self._workers.items()
                if (now - w.last_used) >= self.idle_timeout_seconds
            ]
            for k in stale_keys:
                worker = self._workers.pop(k)
                worker.kill()
                killed += 1
        return killed

    def stop_plugin(self, plugin_id: str) -> None:
        with self._lock:
            for key in [k for k in self._workers if k == plugin_id or k.startswith(f"{plugin_id}:")]:
                self._workers.pop(key).kill()

    def stop_all(self) -> None:
        with self._lock:
            for worker in self._workers.values():
                worker.kill()
            self._workers.clear()

    def invoke(
        self,
        db: Any,
        plugin_id: str,
        action: str,
        payload: Optional[Mapping[str, Any]] = None,
        *,
        profile_id: str = "default",
        timeout: Optional[float] = None,
        staging: bool = False,
        plugin_dir_override: Optional[Path] = None,
        entry_override: Optional[str] = None,
        permissions_override: Optional[list[str]] = None,
    ) -> Any:
        """Invoke a plugin action inside its isolated subprocess.

        * Enforces Safe Mode (``SOULSYNC_SAFE_MODE=true``).
        * Mints a single-call least-privilege ``user_token`` and revokes it in ``finally``.
        * When ``staging=False``, counts ``BrokenPluginError`` toward 3-strikes auto-disable.
        * When ``staging=True`` (used by ``test_plugin``), never modifies production strikes.
        """
        if is_safe_mode():
            raise SafeModeError("Plugins are disabled while SOULSYNC_SAFE_MODE=true")

        if staging and plugin_dir_override is not None:
            plugin_dir = Path(plugin_dir_override)
            entry = entry_override or "main.py"
            scopes = list(permissions_override or ())
            admin_settings: Dict[str, Any] = {}
            user_settings: Dict[str, Any] = {}
        else:
            rec = store.get_plugin(db, plugin_id)
            if not rec:
                raise PluginError(f"Plugin {plugin_id!r} is not installed")
            if not staging and (not rec["enabled"] or rec["broken"]):
                raise PluginError(f"Plugin {plugin_id!r} is disabled")
            plugin_dir = Path(rec["install_dir"])
            entry = str(rec["manifest"].get("entry") or "main.py")
            scopes = list(rec["manifest"].get("permissions") or ())
            admin_settings = store.load_admin_settings(db, plugin_id)
            user_settings = store.load_user_settings(db, plugin_id, profile_id)

        token_raw, token_hash = store.mint_ephemeral_user_token(db, plugin_id, profile_id, scopes)
        worker_key = f"{plugin_id}:staging" if staging else plugin_id
        worker = self._get_worker(worker_key, plugin_id, plugin_dir, entry)
        ctx = {
            "plugin_id": plugin_id,
            "profile_id": str(profile_id),
            "user_token": token_raw,
            "scopes": scopes,
            "settings": admin_settings,
            "user_settings": user_settings,
            "staging": staging,
        }
        try:
            result = worker.call(action, payload or {}, ctx, timeout or self.call_timeout_seconds)
            if not staging:
                store.reset_strikes(db, plugin_id)
            return result
        except BrokenPluginError as exc:
            if not staging:
                store.record_broken_strike(db, plugin_id, str(exc))
            raise
        finally:
            store.revoke_ephemeral_user_token(db, token_hash)
            if staging:
                self.stop_plugin(worker_key)


_default_host = PluginHost()


def get_plugin_host() -> PluginHost:
    return _default_host

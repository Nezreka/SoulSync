"""what the Soulseek sheet asks for: switching to and from the slskd
SoulSync runs, the Soulseek login, the options, and what to share.

switching on keeps the person's own slskd address and key aside and gives
them back when they switch off, so "I run slskd myself" comes back exactly as
it was.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, Iterable, List, Optional

from core.slskd_managed import conf
from utils.logging_config import get_logger
from core.slskd_managed.runner import MANAGED, MODE_KEY, SELF, ManagedSlskd

logger = get_logger("slskd_managed.setup")

_USERNAME = re.compile(r"^[^\s].{0,28}[^\s]$|^[^\s]$")


class SetupError(Exception):
    """said to the person as it is (400)."""


def resolve_path(path: Any, default: str = "") -> str:
    """a configured folder as this process sees it: a windows drive path in
    docker is the /host/mnt one, the rest made absolute."""
    raw = str(path if path not in (None, "") else default).strip()
    if not raw:
        return ""
    if os.path.exists("/.dockerenv") and len(raw) >= 3 and raw[1] == ":" and raw[0].isalpha():
        return f"/host/mnt/{raw[0].lower()}{raw[2:].replace(chr(92), '/')}"
    return os.path.abspath(os.path.expanduser(raw))


def _check_login(username: str, password: str, have_password: bool) -> None:
    if not username:
        raise SetupError("type your Soulseek username")
    if len(username) > 30 or not _USERNAME.match(username):
        raise SetupError("a Soulseek username is 1 to 30 characters, with no space at either end")
    if not password and not have_password:
        raise SetupError("type your Soulseek password")
    if password and len(password) > 128:
        raise SetupError("that password is too long for Soulseek")


def _secret(config, posted: Any) -> str:
    value = str(posted or "")
    return "" if value == getattr(config, "REDACTED_SENTINEL", "__redacted_unchanged__") else value


def enable(config, inst: ManagedSlskd, username: Any, password: Any) -> Dict[str, Any]:
    username = str(username or "").strip()
    password = _secret(config, password)
    _check_login(username, password, bool(config.get("soulseek.managed.password")))
    with config.batch():
        if config.get(MODE_KEY, SELF) != MANAGED:
            # the person's own slskd, for when they switch back
            config.set("soulseek.managed.prev_slskd_url", config.get("soulseek.slskd_url", "") or "")
            prev_key = config.get("soulseek.api_key", "") or ""
            if prev_key:
                config.set("soulseek.managed.prev_api_key", prev_key)
            else:
                config.clear_secret("soulseek.managed.prev_api_key")
            config.set("soulseek.managed.had_own", True)
        config.set("soulseek.managed.username", username)
        if password:
            config.set("soulseek.managed.password", password)
        if not config.get("soulseek.managed.api_key"):
            config.set("soulseek.managed.api_key", conf.new_api_key())
        if not config.get("soulseek.managed.web_password"):
            config.set("soulseek.managed.web_password", conf.new_web_password())
        if not config.get("soulseek.managed.http_port"):
            config.set("soulseek.managed.http_port", conf.free_port())
        if not config.get("soulseek.managed.listen_port"):
            config.set("soulseek.managed.listen_port", conf.DEFAULT_LISTEN_PORT)
        if config.get("soulseek.managed.shares") is None:
            config.set("soulseek.managed.shares", [])
        config.set(MODE_KEY, MANAGED)
        config.set("soulseek.managed.paused", False)
        config.set("soulseek.managed.enabled_at", int(time.time()))
    if inst.child is not None:
        inst.restart()   # a new login
    else:
        inst.start()
    return inst.status()


def disable(config, inst: ManagedSlskd, on_change=None) -> Dict[str, Any]:
    """stop it and give the person's own slskd settings back"""
    inst.stop(final_state="off")
    if config.get(MODE_KEY, SELF) == MANAGED:
        with config.batch():
            config.set(MODE_KEY, SELF)
            config.set("soulseek.slskd_url", config.get("soulseek.managed.prev_slskd_url", "") or "")
            prev_key = config.get("soulseek.managed.prev_api_key", "") or ""
            if prev_key:
                config.set("soulseek.api_key", prev_key)
            else:
                config.clear_secret("soulseek.api_key")
            config.set("soulseek.managed.prev_slskd_url", "")
            config.clear_secret("soulseek.managed.prev_api_key")
        if on_change:
            on_change()
    return inst.status()


def set_account(config, inst: ManagedSlskd, username: Any, password: Any) -> Dict[str, Any]:
    if config.get(MODE_KEY, SELF) != MANAGED:
        raise SetupError("SoulSync isn't running slskd for you")
    username = str(username or "").strip()
    password = _secret(config, password)
    _check_login(username, password, bool(config.get("soulseek.managed.password")))
    with config.batch():
        config.set("soulseek.managed.username", username)
        if password:
            config.set("soulseek.managed.password", password)
    inst.restart()
    return inst.status()


def set_options(config, inst: ManagedSlskd, body: Dict[str, Any]) -> Dict[str, Any]:
    if config.get(MODE_KEY, SELF) != MANAGED:
        raise SetupError("SoulSync isn't running slskd for you")
    restart = False
    with config.batch():
        if "listen_port" in body:
            try:
                port = int(body["listen_port"])
            except (TypeError, ValueError):
                raise SetupError("the Soulseek port is a number") from None
            if not 1024 <= port <= 65535:
                raise SetupError("the Soulseek port is between 1024 and 65535")
            if port != config.get("soulseek.managed.listen_port"):
                config.set("soulseek.managed.listen_port", port)
                restart = True
        if "http_port" in body:
            try:
                port = int(body["http_port"])
            except (TypeError, ValueError):
                raise SetupError("the slskd page port is a number") from None
            if not 1024 <= port <= 65535:
                raise SetupError("the slskd page port is between 1024 and 65535")
            if port != config.get("soulseek.managed.http_port"):
                if not conf.port_free(port):
                    raise SetupError(f"port {port} is taken by another program")
                config.set("soulseek.managed.http_port", port)
                restart = True
        if "expose_web" in body:
            expose = bool(body["expose_web"])
            if expose != bool(config.get("soulseek.managed.expose_web", False)):
                config.set("soulseek.managed.expose_web", expose)
                restart = True
        if "web_password" in body:
            pw = _secret(config, body.get("web_password"))
            if pw:
                if len(pw) < 8:
                    raise SetupError("the slskd page password is at least 8 characters")
                config.set("soulseek.managed.web_password", pw)
                restart = True
        if "auto_update" in body:
            config.set("soulseek.managed.auto_update", bool(body["auto_update"]))
    if restart and inst.child is not None:
        inst.restart()
    return inst.status()


# ── sharing ──

def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path)).rstrip("\\/") or os.sep


def _inside(path: str, folder: str) -> bool:
    p, f = _norm(path), _norm(folder)
    return p == f or p.startswith(f.rstrip("\\/") + os.sep)


def private_folders(inst: ManagedSlskd) -> List[str]:
    """folders that must never be shared: SoulSync's data (the databases and
    the encryption key), its config, and the slskd folder itself."""
    out = [inst.root]
    try:
        from core.backup_bundle_boot import data_dir
        out.append(data_dir())
    except Exception:  # noqa: BLE001
        logger.debug("ignored", exc_info=True)
    cfg = os.environ.get("SOULSYNC_CONFIG_PATH")
    if cfg:
        out.append(os.path.dirname(os.path.abspath(cfg)))
    out.append(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "config"))
    return out


def check_share(inst: ManagedSlskd, raw: Any) -> str:
    path = resolve_path(raw)
    if not path:
        raise SetupError("pick a folder to share")
    if not os.path.isdir(path):
        raise SetupError(f"{path} isn't a folder SoulSync can see")
    norm = _norm(path)
    if norm == _norm(os.path.splitdrive(norm)[0] + os.sep) or norm in ("/", os.sep):
        raise SetupError("sharing a whole drive isn't allowed. pick the music folder in it")
    for private in private_folders(inst):
        if _inside(path, private) or _inside(private, path):
            raise SetupError(f"{path} holds SoulSync's own data, it can't be shared")
    return path


def set_shares(config, inst: ManagedSlskd, paths: Iterable[Any]) -> Dict[str, Any]:
    if config.get(MODE_KEY, SELF) != MANAGED:
        raise SetupError("SoulSync isn't running slskd for you")
    clean: List[str] = []
    for raw in paths or []:
        path = check_share(inst, raw)
        if path not in clean:
            clean.append(path)
    if len(clean) > 50:
        raise SetupError("share at most 50 folders")
    config.set("soulseek.managed.shares", clean)
    if inst.child is not None:
        inst.restart()
    return inst.status()


def folder_size(path: str, budget_seconds: float = 6.0, max_entries: int = 400_000,
                now=time.monotonic) -> Dict[str, Any]:
    """how big a folder is, counted within a time budget. complete=False means
    "at least this much"."""
    total = files = seen = 0
    deadline = now() + budget_seconds
    stack = [path]
    complete = True
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as it:
                for entry in it:
                    seen += 1
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            files += 1
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
                    if seen >= max_entries or now() > deadline:
                        complete = False
                        break
        except OSError:
            continue
        if not complete:
            break
    return {"path": path, "bytes": total, "files": files, "complete": complete}


def shares_with_sizes(config, inst: ManagedSlskd, budget_seconds: float = 6.0) -> List[Dict[str, Any]]:
    out = []
    paths = list(config.get("soulseek.managed.shares") or [])
    each = budget_seconds / max(1, len(paths))
    for p in paths:
        if os.path.isdir(p):
            row = folder_size(p, each)
            row["exists"] = True
        else:
            row = {"path": p, "bytes": 0, "files": 0, "complete": True, "exists": False}
        out.append(row)
    return out

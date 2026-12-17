"""where soulsync keeps its data, and getting it out of the app folder.

one data folder: the folder DATABASE_PATH's file is in (database/ in the app
folder when it is unset, which is how a plain checkout runs). every file the
app keeps (the video, audiobook, games and player databases, the encryption
key, the connect key, the api call history, the player cache, every backup of
them) defaults to that folder. the per-file variables (VIDEO_DATABASE_PATH,
AUDIOBOOK_DATABASE_PATH, GAMES_DATABASE_PATH, PLAYER_DATABASE_PATH,
CANDIDATE_STORE_PATH) still win, so docker, which sets all of them on
/app/data, sees no change.

before this, the video and audiobook databases (and a few files) defaulted to
``database/`` under the working folder even when DATABASE_PATH pointed
elsewhere. on a native install that is the app folder, and an update that
replaces the app folder took them with it: a proxmox community script user
on 3.7.2 -> 3.7.3 came back to an empty video_library.db, no libraries, no
wishlist and no backups (the backups sat beside it).

so, at start, before any database is opened:

* ``migrate_legacy_data`` moves what is still in an old place (the app
  folder's database/, the working folder's database/) to where it now lives.
  a database is copied, flushed, checked (size, then sqlite's integrity
  check) and only then put in place; the old file is renamed
  ``<name>.migrated``, never deleted. when both places have one and they
  differ, nothing is overwritten: the data-folder copy is used, the old one is
  left alone, and System Health names both.
* ``refuse_fresh_db`` stops a database from being made empty while a
  non-empty one of the same kind sits in an old place: the side fails loudly
  and System Health says which file to restore from.

SOULSYNC_LEGACY_DATA_DIRS (os.pathsep separated, empty for none) replaces the
list of old places. the test suite sets it empty: its data folder is a temp
dir, and the checkout's database/ may be a developer's live data.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import tempfile
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("data_dir")

APP_ROOT = Path(__file__).resolve().parent.parent
LEGACY_ENV = "SOULSYNC_LEGACY_DATA_DIRS"
MIGRATED = ".migrated"
_DEFAULT_MUSIC = os.path.join("database", "music_library.db")


# ── where things live ───────────────────────────────────────────────────────

def music_db_path() -> str:
    return os.environ.get("DATABASE_PATH") or _DEFAULT_MUSIC


def data_dir() -> str:
    """the folder the music database is in. an absolute DATABASE_PATH's
    folder is taken as written (no drive letter added on windows)"""
    d = os.path.dirname(music_db_path()) or "."
    if os.path.isabs(d) or d.startswith(("/", "\\")):
        return d
    return os.path.abspath(d)


def data_path(*parts: str) -> str:
    return os.path.join(data_dir(), *parts)


def video_db_path() -> str:
    return os.environ.get("VIDEO_DATABASE_PATH") or data_path("video_library.db")


def audiobook_db_path() -> str:
    return os.environ.get("AUDIOBOOK_DATABASE_PATH") or data_path("audiobooks.db")


def games_db_path() -> str:
    return os.environ.get("GAMES_DATABASE_PATH") or data_path("games_library.db")


def player_db_path() -> str:
    return os.environ.get("PLAYER_DATABASE_PATH") or data_path("player.db")


def candidate_store_path() -> str:
    return os.environ.get("CANDIDATE_STORE_PATH") or data_path("candidate_store.db")


def _norm(p) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(str(p))))


def legacy_dirs() -> List[str]:
    """the old places, minus the data folder itself (a plain checkout's data
    folder IS database/, and nothing moves there)"""
    raw = os.environ.get(LEGACY_ENV)
    if raw is not None:
        found = [p.strip() for p in raw.split(os.pathsep) if p.strip()]
    else:
        found = [str(APP_ROOT / "database"), os.path.join(os.getcwd(), "database")]
    here = _norm(data_dir())
    out, seen = [], {here}
    for d in found:
        n = _norm(d)
        if n not in seen:
            seen.add(n)
            out.append(os.path.abspath(d))
    return out


# kind -> (the old file name, where it lives now, folders kept beside it)
_DB_KINDS: Dict[str, Tuple[str, Callable[[], str], Tuple[str, ...], bool]] = {
    "video": ("video_library.db", video_db_path,
              ("video_poster_assets", "subtitle_cache", "whisper_models"), True),
    "audiobooks": ("audiobooks.db", audiobook_db_path, (), True),
    "games": ("games_library.db", games_db_path, ("games_media",), True),
    "player": ("player.db", player_db_path, (), True),
    "candidates": ("candidate_store.db", candidate_store_path, (), False),
}
# files and folders that live in the data folder itself
_DATA_FILES = {".encryption_key": True, "server_key": True, "api_call_history.json": False,
               "connect_cert_key.pem": False, "connect_cert_chain.pem": False,
               "connect_acme_account_key.pem": False, "connect_local_cert.pem": False,
               "connect_acme_wait.json": False}
_DATA_DIRS = ("player-cache", "player_cache", "lib2_artwork", "backups", "screensaver-roku")
# file-name prefixes whose copies (backups, pre-restore copies) follow a file
# that is not moved itself: the music database's (DATABASE_PATH is where it
# is, by definition), the game saves zip's, the encryption key's
_AUX_PREFIXES = (("music_library.db", music_db_path), ("games_saves.zip", lambda: data_path("games_saves.zip")),
                 (".encryption_key", lambda: data_path(".encryption_key")))

_KIND_LABEL = {"video": "video library", "audiobooks": "audiobook", "games": "games library",
               "player": "player", "candidates": "download candidates"}


# ── what happened, for System Health ────────────────────────────────────────

_lock = threading.Lock()
_issues: Dict[str, dict] = {}
_ran = False


def _issue(iid: str, severity: str, title: str, detail: str) -> None:
    with _lock:
        _issues[iid] = {"id": iid, "severity": severity, "title": title, "detail": detail}


def issues() -> List[dict]:
    with _lock:
        return [dict(v) for v in _issues.values()]


def reset() -> None:
    """tests"""
    global _ran
    with _lock:
        _issues.clear()
        _ran = False


# ── the guard ───────────────────────────────────────────────────────────────

class LegacyDataNotMoved(RuntimeError):
    """a database would be made empty while one with data sits in an old place"""


def legacy_copy(kind: str, path) -> Optional[str]:
    """a non-empty <kind> database in an old place that ``path`` is not"""
    name = _DB_KINDS[kind][0]
    target = _norm(path)
    for d in legacy_dirs():
        cand = os.path.join(d, name)
        try:
            if _norm(cand) != target and os.path.isfile(cand) and os.path.getsize(cand) > 0:
                return cand
        except OSError:
            continue
    return None


def refuse_fresh_db(kind: str, path) -> None:
    """raise rather than make ``path`` empty when the real one is elsewhere"""
    if os.path.exists(str(path)):
        return
    old = legacy_copy(kind, path)
    if not old:
        return
    label = _KIND_LABEL.get(kind, kind)
    detail = (f"The {label} database should be at {os.path.abspath(str(path))} but isn't, and one with data is "
              f"still at {old}. SoulSync did not make a new empty one. Stop SoulSync, copy {old} (and any "
              f"-wal file beside it) to {os.path.abspath(str(path))}, then start it again.")
    _issue(f"data_dir.refused.{kind}", "error", f"The {label} database wasn't moved", detail)
    logger.error("refusing to create an empty %s database at %s: %s still holds data", label, path, old)
    raise LegacyDataNotMoved(detail)


# ── moving ──────────────────────────────────────────────────────────────────

def _fsync(path: str) -> None:
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_dir(path: str) -> None:
    if os.name == "nt":
        return
    try:
        _fsync(path)
    except OSError:
        pass


def _copy_verified(src: str, dst: str) -> None:
    shutil.copy2(src, dst)
    _fsync(dst)
    if os.path.getsize(src) != os.path.getsize(dst):
        raise OSError(f"copy of {src} is {os.path.getsize(dst)} bytes, not {os.path.getsize(src)}")


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _same_file_content(a: str, b: str) -> bool:
    try:
        return os.path.getsize(a) == os.path.getsize(b) and _sha256(a) == _sha256(b)
    except OSError:
        return False


def _has_wal(path: str) -> bool:
    try:
        return os.path.getsize(path + "-wal") > 0
    except OSError:
        return False


def _rename_old(src: str, sides=("", "-wal", "-shm")) -> None:
    """``x.db`` -> ``x.db.migrated`` (with its -wal and -shm, so the pair
    still opens). an older .migrated is never overwritten."""
    base = src + MIGRATED
    n = 1
    while any(os.path.exists(base + s) for s in sides):
        n += 1
        base = f"{src}{MIGRATED}{n}"
    for s in sides:
        if os.path.exists(src + s):
            os.replace(src + s, base + s)


def _integrity_ok(path: str) -> Tuple[bool, str]:
    conn = sqlite3.connect(path, timeout=30.0)
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        result = str(row[0]) if row else "no answer"
        return result == "ok", result
    finally:
        conn.close()


def _move_db(src: str, dst: str, kind: str, important: bool, report: dict) -> None:
    """copy, flush, check, put in place; the old one becomes .migrated"""
    if os.path.exists(dst):
        if not _has_wal(src) and not _has_wal(dst) and _same_file_content(src, dst):
            _rename_old(src)
            report["moved"].append({"from": src, "to": dst, "note": "already there"})
            return
        _conflict(src, dst, kind, important, report)
        return
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    tmp = dst + ".migrating"
    for s in ("", "-wal", "-shm", "-journal"):
        if os.path.exists(tmp + s):
            os.remove(tmp + s)
    try:
        _copy_verified(src, tmp)
        if os.path.exists(src + "-wal"):
            _copy_verified(src + "-wal", tmp + "-wal")
        ok, why = _integrity_ok(tmp)
        if not ok:
            raise OSError(f"integrity check of the copy failed: {why}")
        _fsync(tmp)
        # the check folded the -wal into the copy; whatever is left goes with it
        for s in ("-wal", "-shm"):
            if os.path.exists(tmp + s):
                os.replace(tmp + s, dst + s)
        os.replace(tmp, dst)
        _fsync_dir(os.path.dirname(dst) or ".")
    except Exception:
        for s in ("", "-wal", "-shm", "-journal"):
            try:
                if os.path.exists(tmp + s):
                    os.remove(tmp + s)
            except OSError:
                pass
        raise
    _rename_old(src)
    report["moved"].append({"from": src, "to": dst})
    logger.warning("moved %s to %s (the old file is now %s%s)", src, dst, src, MIGRATED)


def _move_file(src: str, dst: str, kind: str, important: bool, report: dict) -> None:
    if os.path.exists(dst):
        if _same_file_content(src, dst):
            _rename_old(src, ("",))
            report["moved"].append({"from": src, "to": dst, "note": "already there"})
            return
        _conflict(src, dst, kind, important, report)
        return
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    tmp = dst + ".migrating"
    try:
        _copy_verified(src, tmp)
        os.replace(tmp, dst)
        _fsync_dir(os.path.dirname(dst) or ".")
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    _rename_old(src, ("",))
    report["moved"].append({"from": src, "to": dst})
    logger.warning("moved %s to %s", src, dst)


def _tree_size(root: str) -> Tuple[int, int]:
    files = size = 0
    for d, _dirs, names in os.walk(root):
        for n in names:
            try:
                size += os.path.getsize(os.path.join(d, n))
                files += 1
            except OSError:
                pass
    return files, size


def _move_dir(src: str, dst: str, report: dict) -> None:
    if os.path.exists(dst):
        # never merged: the data folder's is the one in use
        if os.listdir(src):
            logger.info("%s and %s both exist; using %s and leaving %s alone", src, dst, dst, src)
            report["left"].append({"from": src, "to": dst})
        return
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    try:
        same_device = os.stat(src).st_dev == os.stat(os.path.dirname(dst) or ".").st_dev
    except OSError:
        same_device = False
    if same_device:
        os.rename(src, dst)
    else:
        tmp = dst + ".migrating"
        if os.path.exists(tmp):
            shutil.rmtree(tmp)
        shutil.copytree(src, tmp)
        if _tree_size(src) != _tree_size(tmp):
            shutil.rmtree(tmp, ignore_errors=True)
            raise OSError(f"copy of {src} does not match it")
        os.replace(tmp, dst)
        _rename_old(src, ("",))
    report["moved"].append({"from": src, "to": dst})
    logger.warning("moved %s to %s", src, dst)


def _conflict(src: str, dst: str, kind: str, important: bool, report: dict) -> None:
    report["conflicts"].append({"old": src, "new": dst})
    label = _KIND_LABEL.get(kind, kind)
    logger.error("%s exists in two places and they differ: using %s, NOT touching %s. if the one in use is "
                 "the wrong one, stop SoulSync and copy the other over it.", label, dst, src)
    if important:
        _issue(f"data_dir.conflict.{os.path.basename(dst)}", "warning",
               f"Two copies of {os.path.basename(dst)}",
               f"SoulSync is using {dst}. A different, older copy is still at {src}. If the one in use "
               f"is empty or wrong (after an update, say), stop SoulSync, copy {src} (and any -wal file "
               f"beside it) over {dst}, then start it again. Otherwise the old copy can be deleted.")


def _aux_moves(legacy: str, prefix: str, target_main: str, skip: set) -> List[Tuple[str, str]]:
    """``<prefix>.<anything>`` in ``legacy`` -> beside ``target_main``, with
    the prefix swapped for its file name (``video_library.db.backup_x`` ->
    ``video.db.backup_x`` when VIDEO_DATABASE_PATH names it video.db)"""
    out = []
    try:
        names = os.listdir(legacy)
    except OSError:
        return out
    tdir, tname = os.path.dirname(os.path.abspath(target_main)), os.path.basename(target_main)
    for n in sorted(names):
        if not n.startswith(prefix + ".") or n in skip or MIGRATED in n or n.endswith(".migrating"):
            continue
        src = os.path.join(legacy, n)
        if os.path.isfile(src):
            out.append((src, os.path.join(tdir, tname + n[len(prefix):])))
    return out


def migrate_legacy_data(legacy: Optional[List[str]] = None) -> dict:
    """move everything still in an old place. never raises; returns
    {"moved": [...], "conflicts": [...], "left": [...], "errors": [...]}"""
    report: dict = {"moved": [], "conflicts": [], "left": [], "errors": []}
    dirs = legacy if legacy is not None else legacy_dirs()
    here = data_dir()
    for old in dirs:
        if not os.path.isdir(old) or _norm(old) == _norm(here):
            continue

        def step(fn, *args, what=""):
            try:
                fn(*args)
            except Exception as exc:  # noqa: BLE001 - one file never stops the rest
                report["errors"].append({"what": what, "error": str(exc)})
                logger.error("could not move %s: %s", what, exc, exc_info=True)
                _issue(f"data_dir.error.{os.path.basename(what)}", "error",
                       f"Couldn't move {os.path.basename(what)} to the data folder",
                       f"{what} is still in the app folder, where an update can delete it ({exc}). "
                       f"Copy it into {here} by hand, with SoulSync stopped.")

        for kind, (name, where, siblings, important) in _DB_KINDS.items():
            target = where()
            src = os.path.join(old, name)
            if os.path.isfile(src) and _norm(src) != _norm(target):
                step(_move_db, src, target, kind, important, report, what=src)
            for src_aux, dst_aux in _aux_moves(old, name, target, {name + "-wal", name + "-shm"}):
                step(_move_file, src_aux, dst_aux, kind, False, report, what=src_aux)
            for sib in siblings:
                s = os.path.join(old, sib)
                if os.path.isdir(s):
                    step(_move_dir, s, os.path.join(os.path.dirname(os.path.abspath(target)), sib), report,
                         what=s)
        for name, important in _DATA_FILES.items():
            s = os.path.join(old, name)
            if os.path.isfile(s):
                step(_move_file, s, os.path.join(here, name), name, important, report, what=s)
        for prefix, where in _AUX_PREFIXES:
            for src_aux, dst_aux in _aux_moves(old, prefix, where(), {prefix + "-wal", prefix + "-shm"}):
                step(_move_file, src_aux, dst_aux, prefix, False, report, what=src_aux)
        for name in _DATA_DIRS:
            s = os.path.join(old, name)
            if os.path.isdir(s):
                step(_move_dir, s, os.path.join(here, name), report, what=s)
    if report["moved"]:
        logger.warning("moved %d file(s) from the app folder into the data folder %s", len(report["moved"]), here)
    return report


def run_startup_migration() -> Optional[dict]:
    """once per process, before any database opens. a data folder in the
    system temp folder (a test's, a scratch server's) never pulls from the
    app folder unless SOULSYNC_LEGACY_DATA_DIRS names the old places."""
    global _ran
    with _lock:
        if _ran:
            return None
        _ran = True
    try:
        if os.environ.get(LEGACY_ENV) is None and (_norm(data_dir()) + os.sep).startswith(_norm(tempfile.gettempdir()) + os.sep):
            return None
        return migrate_legacy_data()
    except Exception as exc:  # noqa: BLE001 - startup goes on; the guard still protects the databases
        logger.error("moving old data into the data folder failed: %s", exc, exc_info=True)
        _issue("data_dir.migration", "error", "Moving data out of the app folder failed", str(exc))
        return None

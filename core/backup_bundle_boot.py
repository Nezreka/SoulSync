"""swap a staged full-backup restore in, at the start, before anything opens.

the upload side (core/backup_bundle.py) checks every file in a backup zip
and leaves them in ``<data>/.restore-bundle/`` with a ``restore.json`` that
says where each one goes. this runs first thing at startup, before the
settings open the music database, and puts them in place:

  each database, its -wal and -shm  ->  <db>.pre-restore_<stamp>  (kept)
  each artwork folder               ->  <folder>.pre-restore_<stamp>  (kept)
  the in-game saves                 ->  <saves folder>/saves.pre-restore_<stamp>  (kept)
  the key file, when the backup had one  ->  .encryption_key.pre-restore_<stamp>

then the staged files move in. all or nothing: if one move fails, every
file goes back where it was and the staged restore is set aside so it isn't
tried again at every start. what happened is written to
``.restore-bundle-result.json`` for the Backups page to say.

stdlib only on purpose: it runs before the settings are loaded.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger("backup.bundle")

STAGED = ".restore-bundle"
PLAN = "restore.json"
RESULT = ".restore-bundle-result.json"
PRE_RESTORE_KEEP = 3
_SQLITE_MAGIC = b"SQLite format 3\x00"


def music_db_path() -> str:
    return os.environ.get("DATABASE_PATH", "database/music_library.db")


def data_dir() -> str:
    """the folder the music database is in: everything staged lives here"""
    return os.path.dirname(os.path.abspath(music_db_path()))


def staged_dir(folder: Optional[str] = None) -> str:
    return os.path.join(folder or data_dir(), STAGED)


def result_path(folder: Optional[str] = None) -> str:
    return os.path.join(folder or data_dir(), RESULT)


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def read_plan(folder: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """the staged restore's plan, None when nothing (whole) is staged"""
    path = os.path.join(staged_dir(folder), PLAN)
    try:
        with open(path, encoding="utf-8") as f:
            plan = json.load(f)
        return plan if isinstance(plan, dict) else None
    except (OSError, ValueError):
        return None


def read_result(folder: Optional[str] = None) -> Optional[Dict[str, Any]]:
    try:
        with open(result_path(folder), encoding="utf-8") as f:
            out = json.load(f)
        return out if isinstance(out, dict) else None
    except (OSError, ValueError):
        return None


def _write_result(folder: str, result: Dict[str, Any]) -> None:
    tmp = result_path(folder) + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)
        os.replace(tmp, result_path(folder))
    except OSError as e:
        logger.error("could not write the restore result: %s", e)


def _looks_whole(path: str, size: Optional[int]) -> Optional[str]:
    """why a staged database can't go in, else None. it was fully checked
    (quick_check, sha256) when it was staged: this is the cheap part again,
    the size it had then and a header sqlite reads, so a start doesn't spend
    minutes re-reading an 11 GB file"""
    try:
        if size is not None and os.path.getsize(path) != int(size):
            return "its size changed since it was checked"
        with open(path, "rb") as f:
            if f.read(16) != _SQLITE_MAGIC:
                return "it isn't a database"
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        try:
            conn.execute("PRAGMA user_version").fetchone()
        finally:
            conn.close()
    except (OSError, sqlite3.Error) as e:
        return str(e)
    return None


def _items(plan: Dict[str, Any], staged: str) -> List[Dict[str, Any]]:
    out = []
    for it in plan.get("items") or []:
        kind, rel, target = it.get("kind"), it.get("staged"), it.get("target")
        if kind not in ("database", "artwork", "saves", "key") or not rel or not target:
            raise ValueError("a staged item is missing its kind, file or target")
        src = os.path.normpath(os.path.join(staged, rel))
        # the plan names files inside the staged folder, nothing else
        if os.path.commonpath([src, os.path.normpath(staged)]) != os.path.normpath(staged):
            raise ValueError("a staged item points outside the staged folder")
        out.append({**it, "src": src, "target": os.path.abspath(target)})
    return out


def _set_aside(folder: str, why: str) -> str:
    """a staged restore that can't go in: kept, renamed, never tried again"""
    bad = f"{staged_dir(folder)}.failed_{stamp()}"
    try:
        os.replace(staged_dir(folder), bad)
    except OSError as e:
        logger.error("could not set the failed restore aside: %s", e)
    logger.error("full restore NOT applied: %s. nothing was changed; the staged files are kept in %s",
                 why, os.path.basename(bad))
    return os.path.basename(bad)


def _steps(it: Dict[str, Any], ts: str) -> List[tuple]:
    """[(what goes in, where to, where what is there now is kept)]"""
    if it["kind"] != "saves":
        return [(it["src"], it["target"], f"{it['target']}.pre-restore_{ts}")]
    # the saves folder has more in it than saves (states, what a console
    # installed), so they go in one by one. sram/ goes in whole, empty too:
    # its files are named by the games' numbers in the database that goes in
    # with them, and one left from now would be another game's
    root, near = it["target"], _near(it, ts)
    os.makedirs(root, exist_ok=True)
    try:
        # onto the drive they go to first: from there each step is a rename,
        # which can't run out of room halfway
        os.replace(it["src"], near)
    except OSError:
        shutil.copytree(it["src"], near)
    os.makedirs(os.path.join(near, "sram"), exist_ok=True)
    names = ["sram"]
    for folder, dirs, files in os.walk(near):
        if folder == near:
            dirs.remove("sram")
        names += [os.path.relpath(os.path.join(folder, f), near) for f in files]
    return [(os.path.join(near, n), os.path.join(root, n), os.path.join(_kept(it, ts), n)) for n in names]


def _near(it: Dict[str, Any], ts: str) -> str:
    return os.path.join(it["target"], f"saves.restore_{ts}")


def _kept(it: Dict[str, Any], ts: str) -> str:
    return os.path.join(it["target"], f"saves.pre-restore_{ts}")


def _move(src: str, dst: str) -> None:
    # a rename inside the data folder; artwork can live on another drive
    for wait in (0.2, 0.5, 1.0, 2.0, None):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            # A file open on Windows can be readable but impossible to
            # rename or delete. Copy-and-delete would duplicate a whole
            # database before failing, outside the rollback record.
            locked = isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (32, 33)
            if not ((locked or os.path.isdir(src)) and _same_drive(src, dst)):
                break
            if wait is None:
                raise
            time.sleep(wait)
    shutil.move(src, dst)


def _same_drive(src: str, dst: str) -> bool:
    try:
        return os.stat(src).st_dev == os.stat(os.path.dirname(dst) or ".").st_dev
    except OSError:
        return False


def apply_staged_bundle(folder: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """put a staged full restore in place. None when nothing is staged, else
    what happened (also written beside the database). never raises."""
    folder = folder or data_dir()
    staged = staged_dir(folder)
    if not os.path.isdir(staged):
        return None
    try:
        return _apply(folder, staged)
    except Exception as e:  # noqa: BLE001 - a restore must never stop the start
        logger.exception("full restore failed")
        kept = _set_aside(folder, str(e))
        result = {"ok": False, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "error": f"The restore could not run ({e}). Nothing was changed.", "set_aside": kept}
        _write_result(folder, result)
        return result


def _apply(folder: str, staged: str) -> Dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    plan = read_plan(folder)
    if plan is None:
        # restore.json is written last: without it the staging never finished
        kept = _set_aside(folder, "the staged restore is incomplete")
        result = {"ok": False, "at": now, "set_aside": kept,
                  "error": "A staged restore was incomplete, so it was not applied. Nothing was changed."}
        _write_result(folder, result)
        return result
    try:
        items = _items(plan, staged)
    except ValueError as e:
        kept = _set_aside(folder, str(e))
        result = {"ok": False, "at": now, "set_aside": kept,
                  "error": f"The staged restore is not right ({e}). Nothing was changed."}
        _write_result(folder, result)
        return result

    # every staged file is checked before anything is touched
    for it in items:
        if not os.path.exists(it["src"]):
            problem = "a staged file is missing"
        elif it.get("must_exist") and not os.path.isdir(it["target"]):
            problem = f"the folder it goes in isn't there ({it['target']})"
        elif it["kind"] == "database":
            problem = _looks_whole(it["src"], it.get("size"))
        else:
            problem = None
        if problem:
            why = f"{it.get('name') or it['kind']}: {problem}"
            kept = _set_aside(folder, why)
            result = {"ok": False, "at": now, "set_aside": kept,
                      "error": f"The restore was not applied ({why}). Nothing was changed."}
            _write_result(folder, result)
            return result

    ts = stamp()
    moved: List[tuple] = []     # (original, kept): put back if a later move fails
    placed: List[tuple] = []    # (target, staged): taken back out the same way
    kept_names: List[str] = []
    try:
        # saves bound for another drive are copied there now, before anything
        # is moved: what follows is only renames, over in a moment
        todo = [(it, _steps(it, ts)) for it in items]
        for it, steps in todo:
            # a database leaves with its -wal and -shm: sqlite would replay an
            # old log against the restored file and wreck it
            sides = ("", "-wal", "-shm") if it["kind"] == "database" else ("",)
            for src, target, kept in steps:
                os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
                for side in sides:
                    current = target + side
                    if os.path.lexists(current):
                        os.makedirs(os.path.dirname(kept) or ".", exist_ok=True)
                        _move(current, kept + side)
                        moved.append((current, kept + side))
                        if not side and it["kind"] != "saves":
                            kept_names.append(os.path.basename(kept))
                _move(src, target)
                placed.append((target, src))
            if it["kind"] == "saves" and os.path.isdir(_kept(it, ts)):
                kept_names.append(os.path.basename(_kept(it, ts)))
    except OSError as e:
        for target, src in reversed(placed):
            with contextlib.suppress(OSError):
                _move(target, src)
        for original, aside in reversed(moved):
            try:
                if not os.path.lexists(original):
                    _move(aside, original)
            except OSError:
                logger.exception("full restore: could not put %s back", original)
        for it in items:
            if it["kind"] == "saves":
                _take_back(it, ts)
        kept = _set_aside(folder, f"a file could not be moved ({e})")
        result = {"ok": False, "at": now, "set_aside": kept,
                  "error": f"The restore could not move a file ({e}), so everything was put back as it was."}
        _write_result(folder, result)
        return result

    shutil.rmtree(staged, ignore_errors=True)
    for it in items:
        if it["kind"] == "saves":
            shutil.rmtree(_near(it, ts), ignore_errors=True)
            _prune_pre_restore(os.path.join(it["target"], "saves"))
        else:
            _prune_pre_restore(it["target"])
    result = {"ok": True, "at": now, "created": plan.get("created"), "app_version": plan.get("app_version"),
              "restored": [it.get("name") or it["kind"] for it in items], "kept": kept_names}
    _write_result(folder, result)
    logger.warning("full restore APPLIED from the backup made %s (what was there is kept: %s)",
                   plan.get("created"), ", ".join(kept_names) or "nothing was there")
    return result


def _take_back(it: Dict[str, Any], ts: str) -> None:
    """the in-game saves of a restore that didn't go in: with the rest of its
    staged files again, and nothing of it left in the saves folder"""
    near = _near(it, ts)
    if os.path.isdir(near) and not os.path.exists(it["src"]):
        with contextlib.suppress(OSError):
            _move(near, it["src"])
    shutil.rmtree(near, ignore_errors=True)
    if not any(files for _folder, _dirs, files in os.walk(_kept(it, ts))):  # all of it is back in place
        shutil.rmtree(_kept(it, ts), ignore_errors=True)


def _prune_pre_restore(target: str) -> None:
    """keep the newest few "what was there before a restore" copies"""
    folder, base = os.path.dirname(target) or ".", os.path.basename(target)
    pattern = re.compile(re.escape(base) + r"\.pre-restore_\d{8}_\d{6}$")
    try:
        names = sorted(n for n in os.listdir(folder) if pattern.match(n))
    except OSError:
        return
    for old in names[:-PRE_RESTORE_KEEP]:
        path = os.path.join(folder, old)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
            continue
        for side in ("", "-wal", "-shm"):
            with contextlib.suppress(OSError):
                os.remove(path + side)


__all__ = ["apply_staged_bundle", "data_dir", "staged_dir", "read_plan", "read_result", "STAGED", "PLAN"]

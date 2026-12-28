"""the databases that ride along with a music backup.

a backup was the music database, and separately the video one. two more
hold things nobody can get back from a rescan, and nothing backed them up:

  player.db      what each profile watched and where it stopped, its
                 watchlist, notes, guide channels and lineups, its page
                 layouts and settings, which libraries are hidden from whom
  audiobooks.db  the audiobook library, its wishlist, listening positions
  games_library.db  the games library: what's owned and verified, the
                 wishlist and watchlist, play time, favourites, save
                 state records

they are small, so they are backed up whenever the music database is (by
hand or on the schedule), each beside itself as ``<db>.backup_<stamp>`` with
the same verified copy and the same rotation. a companion that can't be
backed up is said in the result and never fails the music backup.

restoring one is a file swap with SoulSync stopped: there is no restore
button for these yet.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import sqlite3
import time
import zipfile
from typing import Any, Dict, List, Tuple

from utils.logging_config import get_logger

logger = get_logger("backup.companions")


def companion_databases() -> List[Tuple[str, str]]:
    """(name, path) of each companion database that exists"""
    out: List[Tuple[str, str]] = []
    try:
        from database.player_database import default_path
        out.append(("player", str(default_path())))
    except Exception:  # noqa: BLE001
        logger.debug("no player database path", exc_info=True)
    try:
        from core.audiobook_database import resolve_db_path
        books = str(resolve_db_path())
        # its default is a path under the working folder. that is only THIS
        # install's audiobook database when the music database is there too:
        # a music database somewhere else (a test's, a second instance's) must
        # not reach back and back up the one in the working folder.
        music = os.environ.get("DATABASE_PATH", "database/music_library.db")
        beside = os.path.dirname(os.path.abspath(books)) == os.path.dirname(os.path.abspath(music))
        if os.environ.get("AUDIOBOOK_DATABASE_PATH") or beside:
            out.append(("audiobooks", books))
    except Exception:  # noqa: BLE001
        logger.debug("no audiobook database path", exc_info=True)
    try:
        from database.games_database import default_path as games_default
        games = str(games_default())
        # the audiobooks' rule: only this install's, set by its variable or
        # beside the music database (never reach back to a working folder's)
        music = os.environ.get("DATABASE_PATH", "database/music_library.db")
        beside = os.path.dirname(os.path.abspath(games)) == os.path.dirname(os.path.abspath(music))
        if os.environ.get("GAMES_DATABASE_PATH") or beside:
            out.append(("games", games))
    except Exception:  # noqa: BLE001
        logger.debug("no games database path", exc_info=True)
    return [(name, path) for name, path in out if path and os.path.exists(path)]


def backup_companions(stamp: str, max_keep: int) -> List[Dict[str, Any]]:
    """back each companion up as ``<db>.backup_<stamp>`` and rotate its old
    ones. returns [{name, ok, file | error, size_bytes}]. never raises."""
    from core.db_integrity import DBIntegrityError, new_backup_path, room_for, rotate_backups, safe_backup
    results: List[Dict[str, Any]] = []
    for name, path in companion_databases():
        try:
            # the backup folder the admin picked, else beside it (#2588)
            dest = new_backup_path(path, stamp)
            short = room_for(dest, os.path.getsize(path))
            if short:
                raise OSError(short)
            safe_backup(path, dest, atomic=True)
            rotate_backups(path, max_keep, verified=dest)
            results.append({"name": name, "ok": True, "file": os.path.basename(dest),
                            "size_bytes": os.path.getsize(dest)})
        except (DBIntegrityError, OSError, Exception) as e:  # noqa: BLE001 - said, never raised
            logger.error("companion backup of %s failed: %s", name, e)
            results.append({"name": name, "ok": False, "error": str(e)})
    saves = backup_game_saves(stamp, max_keep)
    if saves is not None:
        results.append(saves)
    key = backup_key_file(stamp)
    if key.get("ok") or key.get("error") != "no key file":
        results.append(key)
    return results


# ── game saves ────────────────────────────────────────────────────────────

def picked_saves_folder(games_db: str) -> str:
    """the saves folder picked in the games settings, "" for the default one"""
    try:
        with contextlib.closing(sqlite3.connect(f"file:{games_db}?mode=ro", uri=True)) as conn:
            row = conn.execute("SELECT value FROM game_settings WHERE key = 'saves_folder'").fetchone()
        return str(row[0] or "").strip() if row else ""
    except sqlite3.Error:
        logger.debug("games saves folder not read", exc_info=True)
        return ""


def _game_saves_folder(games_db: str) -> str:
    """the saves folder the games side was given, else its default"""
    from core.data_dir import games_saves_dir
    return picked_saves_folder(games_db) or games_saves_dir()


# where the consoles keep what a player saved, under the games saves folder.
# only sram/ used to be backed up: a PS2's card, a PS3's and an Xbox 360's
# saves were outside it
_SAVE_PLACES = (
    "sram/**/*",
    # the cards all games and profiles shared; a game brings its copy along
    # when it's next played (core/games/saves.py ready_save)
    "bios_staging/ps2/pcsx2/memcards/*.ps2",
    "bios_staging/dc/**/vmu_save_*.bin",
    "systems/*/ps3/rpcs3/dev_hdd0/home/*/savedata/**/*",
    "systems/*/ps3/rpcs3/dev_hdd0/home/*/trophy/**/*",
    "systems/*/xbox360/Xenia-Edge/content/*/*/00000001/**/*",
    # the player a 360 save belongs to: without it no game takes the save
    "systems/*/xbox360/Xenia-Edge/content/*/*/00010000/**/*",
    "systems/*/xbox360/Xenia-Edge/content/*/*/Headers/**/*",
)
# the GameCube core's own, beside its saves in sram/profile_<n>/User
_MADE_AGAIN = {"Cache", "Logs", "Dump"}
_ON_WINDOWS = os.name == "nt"


def _save_files(root: str) -> List[Tuple[str, str]]:
    """(file, its name in the zip) of every in-game save under the folder"""
    from pathlib import Path
    out: Dict[str, str] = {}
    for place in _SAVE_PLACES:
        for file in Path(root).glob(place):
            name = file.relative_to(root)
            if name.parts[0] == "sram" and name.parts[2:3] == ("User",) and set(name.parts[3:4]) & _MADE_AGAIN:
                continue
            if name.suffix == ".part":  # a save being written this moment
                continue
            if file.is_file():
                out[str(file)] = name.as_posix()
    return sorted(out.items(), key=lambda pair: pair[1])


def zip_game_saves(games_db: str, dest: str) -> Dict[str, Any] | None:
    """the in-game saves (a cartridge's battery save, a memory card, a
    console's own disk) in one checked zip. save states are left out: they're
    large, and a game's own save is what people lose. so is an Xbox: its saves
    are inside a whole hard disk. a file a running game holds is left out and
    said: {"files": how many, "skipped": [names]}. None when there are none;
    raises OSError when there's no zip but should be"""
    from core.db_integrity import room_for
    picked = picked_saves_folder(games_db)
    if picked and not os.path.isdir(picked):
        raise OSError(f"the games saves folder ({picked}) can't be reached")
    files = _save_files(_game_saves_folder(games_db))
    if not files:
        return None

    def size_of(path: str) -> int:
        with contextlib.suppress(OSError):
            return os.path.getsize(path)
        return 0

    short = room_for(dest, sum(size_of(f) for f, _ in files))
    if short:
        raise OSError(short)
    part = dest + ".part"
    skipped: List[str] = []
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            for f, name in files:
                try:
                    with open(f, "rb") as save:
                        data = save.read()
                    entry = zipfile.ZipInfo.from_file(f, name, strict_timestamps=False)
                except OSError as e:
                    logger.warning("game save %s isn't in this backup: %s", name, e)
                    skipped.append(name)
                    continue
                entry.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(entry, data)
        if len(skipped) == len(files):
            raise OSError("none of the saves could be read")
        with zipfile.ZipFile(part) as z:
            bad = z.testzip()
        if bad:
            raise OSError(f"the saves backup didn't read back ({bad})")
        os.replace(part, dest)
    finally:
        with contextlib.suppress(OSError):
            os.remove(part)
    return {"files": len(files) - len(skipped), "skipped": skipped}


def unzip_game_saves(path: str, folder: str) -> Dict[str, Any]:
    """a saves zip (zip_game_saves) unpacked into an empty folder, each file
    with the time it had: of several files of one game the newest is the one
    it plays on. {"files": how many, "skipped": [names this system can't
    hold]}. raises ValueError for a zip that isn't one, OSError without room"""
    from core.db_integrity import room_for
    tops = {place.split("/")[0] for place in _SAVE_PLACES}
    os.makedirs(folder, exist_ok=True)
    skipped: List[str] = []
    with zipfile.ZipFile(path) as z:
        entries = [e for e in z.infolist() if not e.is_dir()]
        for e in entries:
            parts = e.filename.split("/")
            if parts[0] not in tops or len(parts) < 2 or not all(p.strip(" .") for p in parts):
                raise ValueError(f"it names a file it shouldn't: {e.filename!r}")
        short = room_for(os.path.join(folder, "x"), sum(e.file_size for e in entries))
        if short:
            raise OSError(short)
        for e in entries:
            # a game's name from linux can have these. windows has no such
            # files, and takes a colon for a drive
            if _ON_WINDOWS and re.search(r'[<>:"|?*\x00-\x1f]', e.filename):
                logger.warning("game save %s can't be put on windows", e.filename)
                skipped.append(e.filename)
                continue
            target = os.path.join(folder, *e.filename.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(e) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            with contextlib.suppress(OSError, OverflowError, ValueError):
                written = time.mktime((*e.date_time, 0, 0, -1))
                os.utime(target, (written, written))
    return {"files": len(entries) - len(skipped), "skipped": skipped}


def known_game_saves(games_db: str) -> int:
    """how many in-game saves the games database has seen"""
    try:
        with contextlib.closing(sqlite3.connect(f"file:{games_db}?mode=ro", uri=True)) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM game_saves").fetchone()[0])
    except sqlite3.Error:
        logger.debug("games saves not counted", exc_info=True)
        return 0


def forget_saves_folder(games_db: str) -> None:
    """the default saves folder again, in a games database nothing has open"""
    with contextlib.closing(sqlite3.connect(games_db, timeout=30)) as conn:
        conn.execute("DELETE FROM game_settings WHERE key = 'saves_folder'")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def count_game_saves(folder: str) -> int:
    return len(_save_files(folder)) if os.path.isdir(folder) else 0


def backup_game_saves(stamp: str, max_keep: int) -> Dict[str, Any] | None:
    """the in-game saves zipped as ``games_saves.zip.backup_<stamp>`` in the
    backup folder, the newest ``max_keep`` kept. the scheduled Backup Game
    Saves copies them inside the saves folder, so a lost drive took both.
    None when the games side has no saves; never raises."""
    from core.db_integrity import new_backup_path
    games = dict(companion_databases()).get("games")
    if not games:
        return None
    base = "games_saves.zip"
    try:
        # the picked backup folder (a gone one is said), else beside the games db
        dest = new_backup_path(os.path.join(os.path.dirname(games), base), stamp)
        made = zip_game_saves(games, dest)
        if made is None:
            return None
        folder = os.path.dirname(dest) or "."
        copies = sorted(n for n in os.listdir(folder) if re.match(re.escape(base) + r"\.backup_\d{8}_\d{6}$", n))
        for old in copies[:-max(1, max_keep)]:
            os.remove(os.path.join(folder, old))
        return {"name": "game_saves", "ok": True, "file": os.path.basename(dest),
                "size_bytes": os.path.getsize(dest), **({"skipped": made["skipped"]} if made["skipped"] else {})}
    except (OSError, zipfile.BadZipFile) as e:
        logger.error("game saves backup failed: %s", e)
        return {"name": "game_saves", "ok": False, "error": str(e)}


# ── the key file ──────────────────────────────────────────────────────────

KEY_KEEP = 5


def key_file_path() -> str:
    """where the encryption key lives: beside the music database. every saved
    credential (service logins, api keys) is encrypted with it, so a database
    restored on a machine without it has none of them."""
    music = os.environ.get("DATABASE_PATH", "database/music_library.db")
    return os.path.join(os.path.dirname(music) or ".", ".encryption_key")


def backup_key_file(stamp: str, max_keep: int = KEY_KEEP) -> Dict[str, Any]:
    """a copy of the key beside itself (``.encryption_key.backup_<stamp>``),
    the newest ``max_keep`` kept. it guards against the key being deleted or
    damaged; a restore on ANOTHER machine needs the key downloaded with the
    backup (the Backups page offers it). never raises."""
    path = key_file_path()
    if not os.path.isfile(path):
        return {"name": "key", "ok": False, "error": "no key file"}
    dest = f"{path}.backup_{stamp}"
    try:
        shutil.copy2(path, dest)
        folder, base = os.path.dirname(path) or ".", os.path.basename(path)
        copies = sorted(n for n in os.listdir(folder)
                        if re.match(re.escape(base) + r"\.backup_\d{8}_\d{6}$", n))
        for old in copies[:-max_keep]:
            os.remove(os.path.join(folder, old))
        return {"name": "key", "ok": True, "file": os.path.basename(dest), "size_bytes": os.path.getsize(dest)}
    except OSError as e:
        logger.error("key file backup failed: %s", e)
        return {"name": "key", "ok": False, "error": str(e)}


# ── listing and restoring a companion ─────────────────────────────────────

LABELS = {"player": "Player", "audiobooks": "Audiobooks", "games": "Games"}
ABOUT = {
    "player": "What each profile watched and where it stopped, watchlists, notes, guide lineups, "
              "page layouts and player settings.",
    "audiobooks": "The audiobook library, its wishlist and listening positions.",
    "games": "The games library, its wishlist and watchlist, play time, favourites and save state records.",
}
PRE_RESTORE_KEEP = 3


def companions_overview() -> List[Dict[str, Any]]:
    """each companion with its backups, newest first"""
    from core.db_integrity import list_backups
    out = []
    for name, path in companion_databases():
        backups = []
        for b in sorted(list_backups(path), reverse=True):
            try:
                st = os.stat(b)
            except OSError:
                continue
            backups.append({"filename": os.path.basename(b), "size_bytes": st.st_size, "modified": st.st_mtime})
        out.append({"name": name, "label": LABELS.get(name, name), "about": ABOUT.get(name, ""),
                    "size_bytes": os.path.getsize(path), "backups": backups})
    return out


class CompanionRestoreError(Exception):
    """why a companion restore did not happen (nothing was changed)"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def restore_companion(name: str, filename: str) -> Dict[str, Any]:
    """put one companion database back from one of its backups.

    the same order as the music restore: the backup is checked first, a
    backup from a newer SoulSync is refused, a verified copy of what is there
    now is kept outside the rotation (``<db>.pre-restore_<stamp>``), and only
    then is the backup written over the live file, through sqlite's backup
    api so a reader in the middle of a query is not handed a torn file.
    raises CompanionRestoreError, with nothing changed, when it can't."""
    from datetime import datetime

    from core import db_integrity as dbi
    paths = dict(companion_databases())
    path = paths.get(str(name or ""))
    if not path:
        raise CompanionRestoreError("No such database.", 404)
    base = os.path.basename(str(filename or ""))
    wanted = {os.path.basename(b): b for b in dbi.list_backups(path)}
    source = wanted.get(base)
    if not source:
        raise CompanionRestoreError("No such backup.", 404)
    if not dbi.is_healthy(source):
        raise CompanionRestoreError(
            "That backup failed its integrity check, so it was not restored. Nothing was changed.", 409)
    theirs, ours = dbi.schema_version(source), dbi.schema_version(path)
    if theirs is not None and ours is not None and theirs > ours:
        raise CompanionRestoreError(
            "That backup is from a newer SoulSync. Update SoulSync first, then restore it. "
            "Nothing was changed.", 409)
    short = dbi.room_for(path, os.path.getsize(path))
    if short:
        raise CompanionRestoreError(short + " Nothing was changed.", 507)
    if not dbi.backup_lock.acquire(blocking=False):
        raise CompanionRestoreError("Another backup or restore is running. Try again when it finishes.", 409)
    try:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safety = f"{path}.pre-restore_{stamp}"
        try:
            dbi.safe_backup(path, safety, verify_source=False)
        except Exception as e:  # noqa: BLE001 - no way back, no restore
            raise CompanionRestoreError(
                f"Could not keep a copy of the current database first, so nothing was restored. ({e})", 500) from e
        _prune_pre_restore(path)
        src, dst = sqlite3.connect(source), sqlite3.connect(path, timeout=30)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
    finally:
        dbi.backup_lock.release()
    logger.warning("%s database restored from %s (previous kept as %s)", name, base, os.path.basename(safety))
    return {"name": name, "restored_from": base, "safety_copy": os.path.basename(safety)}


def _prune_pre_restore(path: str) -> None:
    from core.db_integrity import remove_backup
    folder, base = os.path.dirname(path) or ".", os.path.basename(path)
    try:
        names = sorted(n for n in os.listdir(folder)
                       if re.match(re.escape(base) + r"\.pre-restore_\d{8}_\d{6}$", n))
    except OSError:
        return
    for old in names[:-PRE_RESTORE_KEEP]:
        remove_backup(os.path.join(folder, old))


__all__ = ["companion_databases", "backup_companions", "backup_key_file", "key_file_path",
           "companions_overview", "restore_companion", "CompanionRestoreError"]

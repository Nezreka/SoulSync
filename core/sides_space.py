"""free up the space a side that's off still takes (#2783).

turning a side off stops everything of it (core.sides), but what it built
stays on disk: a video library's database, its chapter pictures and preview
thumbnails. an admin can remove that here, for a side that's off, after a
confirm. never the media itself: movies, episodes, books, roms and game
saves are the user's files and nothing here goes near them.

what each side can free:
  video       chapter pictures and preview thumbnails in soulsync's own
              folders (the ones saved beside the video files stay: jellyfin
              reads those too), and the video database: the library, skip
              markers, settings, wishlist
  games       the games database (library, wishlist, play time, save
              records; the save files themselves stay) and its artwork
  audiobooks  the audiobook database (library, wishlist, positions)
  podcasts    nothing: subscriptions live in the music database and the
              episodes are files you downloaded

a database is never removed without a verified backup first (the same
backup the Backups page makes, core.db_integrity); a backup that fails
stops the removal. turning the side back on starts it fresh: rescan to get
the library back, or restore the backup (video: Movies & TV settings >
Backups) to get everything back as it was.
"""

from __future__ import annotations

import os
import shutil
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, ContextManager, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("sides.space")


def _size(path: Path) -> int:
    """bytes under a file or folder. links aren't followed."""
    try:
        if path.is_symlink():
            return 0
        if path.is_file():
            return path.stat().st_size
        total = 0
        for root, _dirs, files in os.walk(path, followlinks=False):
            for f in files:
                try:
                    total += os.lstat(os.path.join(root, f)).st_size
                except OSError:
                    continue
        return total
    except OSError:
        return 0


def _db_files(db_path: str) -> List[Path]:
    return [Path(db_path + suffix) for suffix in ("", "-wal", "-shm") if os.path.exists(db_path + suffix)]


# ── where each side's things are ─────────────────────────────────────────────

def _video_db_path() -> str:
    from core.data_dir import video_db_path
    return video_db_path()


def _games_db_path() -> str:
    from database.games_database import default_path
    return str(default_path())


def _audiobook_db_path() -> str:
    from core.audiobook_database import resolve_db_path
    return str(resolve_db_path())


def _chapter_root() -> Path:
    from core.player.chapter_thumbs import root
    return Path(root())


def _thumb_root() -> Path:
    from core.video.preview_thumbs import fallback_root
    return Path(fallback_root())


def _thumb_sets(root: Path) -> List[Path]:
    """only the sets soulsync made in its own folder: <root>/<xx>/<key>.trickplay.
    a folder an admin picked may hold other things; those are never touched."""
    out: List[Path] = []
    try:
        for shard in root.iterdir():
            if not shard.is_dir() or shard.is_symlink() or len(shard.name) != 2:
                continue
            out.extend(p for p in shard.iterdir()
                       if p.is_dir() and not p.is_symlink() and p.name.endswith(".trickplay"))
    except OSError:
        pass
    return out


def _games_art_root() -> Path:
    from core.games.artcache import default_art_cache_dir
    return Path(default_art_cache_dir())


# ── the plan ─────────────────────────────────────────────────────────────────

def _item(item_id: str, label: str, detail: str, size: int, kind: str, *,
          default: bool, exists: bool = True) -> Dict[str, Any]:
    return {"id": item_id, "label": label, "detail": detail, "bytes": int(size),
            "kind": kind, "default": bool(default), "exists": bool(exists)}


def plan(side: str) -> Dict[str, Any]:
    """what this side could free, with sizes, for the confirm."""
    items: List[Dict[str, Any]] = []
    note = ""
    if side == "video":
        chapters = _chapter_root()
        items.append(_item("chapter_pictures", "Chapter pictures",
                           "The pictures for each chapter, made from your files.",
                           _size(chapters) if chapters.exists() else 0, "cache",
                           default=True, exists=chapters.exists()))
        thumb_sets = _thumb_sets(_thumb_root())
        items.append(_item("preview_thumbnails", "Preview thumbnails",
                           "The pictures above the seek bar, the ones in SoulSync's own folder. "
                           "Ones saved beside your video files stay: Jellyfin reads those too.",
                           sum(_size(p) for p in thumb_sets), "cache",
                           default=True, exists=bool(thumb_sets)))
        files = _db_files(_video_db_path())
        items.append(_item("database", "Video library database",
                           "Your video library, skip markers, video settings, wishlist and requests. "
                           "A backup is made first and kept for good; restore it from Backups on the video Tools page.",
                           sum(_size(p) for p in files), "database", default=False, exists=bool(files)))
    elif side == "games":
        files = _db_files(_games_db_path())
        art = _games_art_root()
        size = sum(_size(p) for p in files) + (_size(art) if art.exists() else 0)
        items.append(_item("database", "Games library database and artwork",
                           "Your games library, wishlist, play time and the records of save states, "
                           "plus downloaded box art. Your ROMs and save files stay. A backup of the "
                           "database is made first.",
                           size, "database", default=False, exists=bool(files) or art.exists()))
    elif side == "audiobooks":
        files = _db_files(_audiobook_db_path())
        items.append(_item("database", "Audiobook database",
                           "Your audiobook library, wishlist and listening positions. Your book files "
                           "stay. A backup is made first.",
                           sum(_size(p) for p in files), "database", default=False, exists=bool(files)))
    elif side == "podcasts":
        note = ("Nothing to free: your subscriptions live in the music database and the "
                "episodes are files you downloaded.")
    else:
        raise ValueError(f"{side} isn't a side")
    items = [i for i in items if i["exists"]]
    return {"side": side, "items": items, "note": note,
            "total_bytes": sum(i["bytes"] for i in items)}


# ── doing it ─────────────────────────────────────────────────────────────────

def _remove_tree(path: Path) -> int:
    size = _size(path)
    shutil.rmtree(path)
    return size


FREE_UP_REASON = "before Free up space"


def _backup(db_path: str) -> str:
    """a verified backup in the backups folder, kept for good, or raise. never
    deletes anything else: no rotation here, and the backup is pinned so no
    scheduled rotation removes it later (core.db_integrity.pin_backup)."""
    from core.db_integrity import backup_lock, new_backup_path, pin_backup, room_for, safe_backup
    dest = new_backup_path(db_path, datetime.now().strftime("%Y%m%d_%H%M%S"))
    short = room_for(dest, os.path.getsize(db_path))
    if short:
        raise OSError(short)
    if not backup_lock.acquire(timeout=60):
        raise RuntimeError("Another backup or restore is running. Try again when it finishes.")
    try:
        safe_backup(db_path, dest)
    finally:
        backup_lock.release()
    if not os.path.exists(dest) or os.path.getsize(dest) <= 0:
        raise RuntimeError("the backup wasn't written")
    pin_backup(dest, FREE_UP_REASON, database=os.path.basename(db_path))
    return dest


def _let_go(db_path: str) -> None:
    """no connection of ours has the file open: neither one kept to be used
    again nor one that only waits for the cycle collector"""
    import gc

    from database import connection_pool
    gc.collect()
    connection_pool.discard(Path(db_path))   # the spelling the databases keep theirs under


def _remove_db(db_path: str, *, away: Callable[[], ContextManager[None]] = nullcontext,
               after: Optional[Callable[[], None]] = None,
               still_off: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
    files = _db_files(db_path)
    if not files:
        return {"bytes": 0, "backup": None}
    size = sum(_size(p) for p in files)
    backup = _backup(db_path)
    # the backup can take minutes: the side is asked again right before the
    # delete, and a side turned back on keeps its database
    if still_off is not None and not still_off():
        raise RuntimeError("It was turned back on, so the database stays (the backup was "
                           f"made: {os.path.basename(backup)}).")
    # a connection nobody uses any more can still be waiting for the cycle
    # collector, and on windows an open handle refuses the delete: collect
    # first, and give a virus scanner's quick look a moment
    import time
    try:
        with away():
            _let_go(db_path)
            for p in _db_files(db_path):
                for attempt in range(5):
                    try:
                        p.unlink()
                        break
                    except FileNotFoundError:
                        break
                    except PermissionError:
                        if attempt == 4:
                            raise
                        _let_go(db_path)
                        time.sleep(0.2)
    except OSError as e:
        raise RuntimeError(
            "Something still has the database open, so it stays (the backup was made: "
            f"{os.path.basename(backup)}). Restart SoulSync and try again. ({e})") from e
    finally:
        if after is not None:
            after()
    logger.warning("free up space: removed %s (%d bytes); backup at %s", db_path, size, backup)
    return {"bytes": size, "backup": os.path.basename(backup), "backup_path": backup}


def _video_db_reset() -> None:
    """an empty video database in place of the removed one, so anything that
    reads it (counts on the dashboard, the apps' catalog) gets nothing, not
    an error. a handle kept from the old file is never used on the new one
    (connection_pool); the schema is made again."""
    from database import video_database
    path = _video_db_path()
    with video_database._init_lock:
        video_database._initialized_paths.discard(str(Path(path).resolve()))
    video_database.VideoDatabase(path)


def _games_db_reset() -> None:
    from database import games_database
    path = _games_db_path()
    with games_database._init_lock:
        games_database._initialized_paths.discard(str(Path(path).resolve()))
    games_database.GamesDatabase(path)


def _audiobook_db_away() -> ContextManager[None]:
    """its connections are per thread: every thread's is closed (review L2),
    not only this one's, and none is opened until the file is dealt with"""
    from core.audiobook_database import file_away
    return file_away()


_BUSY = "Free up space or a restore is already running. Try again when it finishes."


def _fresh(side_is_off: Callable[[str], bool], side: str) -> bool:
    """the switch read now, not from the few seconds' cache"""
    from core import sides
    sides.forget()
    return bool(side_is_off(side))


class _Held:
    def __init__(self, sides):
        self.sides = sides

    def release(self) -> None:
        self.sides.maintenance_job.clear()
        self.sides.maintenance.release()


def _held() -> _Held:
    """the sides' maintenance lock (core.sides.maintenance), or refuse"""
    from core import sides
    if not sides.maintenance.acquire(timeout=5):
        raise PermissionError(_BUSY)
    sides.maintenance_job.set()
    return _Held(sides)


def free_up(side: str, items: List[str], *, side_is_off: Callable[[str], bool]) -> Dict[str, Any]:
    """remove what the admin ticked. the side must be off (nothing of it
    running, nothing writing). returns {freed_bytes, removed, backups, errors}.
    holds the sides' maintenance lock the whole time, so no worker of the side
    starts while its files go."""
    lock = _held()
    try:
        return _free_up(side, items, side_is_off=side_is_off)
    finally:
        lock.release()


def _free_up(side: str, items: List[str], *, side_is_off: Callable[[str], bool]) -> Dict[str, Any]:
    if not _fresh(side_is_off, side):
        raise PermissionError("Turn the side off first: hide it for everyone and pause its background jobs.")
    wanted = set(items or [])
    known = {i["id"] for i in plan(side)["items"]}
    unknown = wanted - known
    if unknown:
        raise ValueError(f"nothing called {', '.join(sorted(unknown))} to free")
    out: Dict[str, Any] = {"side": side, "freed_bytes": 0, "removed": [], "backups": [], "errors": []}

    def done(item_id: str, freed: int, backup: Optional[str] = None) -> None:
        out["freed_bytes"] += int(freed)
        out["removed"].append(item_id)
        if backup:
            out["backups"].append(backup)

    def still_off() -> bool:
        return _fresh(side_is_off, side)

    for item_id in [i for i in ("chapter_pictures", "preview_thumbnails", "database") if i in wanted]:
        try:
            if not still_off():
                raise RuntimeError("It was turned back on, so it stays.")
            if side == "video" and item_id == "chapter_pictures":
                root = _chapter_root()
                done(item_id, _remove_tree(root) if root.exists() else 0)
            elif side == "video" and item_id == "preview_thumbnails":
                done(item_id, sum(_remove_tree(p) for p in _thumb_sets(_thumb_root())))
            elif side == "video" and item_id == "database":
                r = _remove_db(_video_db_path(), after=_video_db_reset, still_off=still_off)
                done(item_id, r["bytes"], r["backup"])
            elif side == "games" and item_id == "database":
                freed = 0
                r = _remove_db(_games_db_path(), after=_games_db_reset, still_off=still_off)
                freed += r["bytes"]
                art = _games_art_root()
                if art.exists():
                    freed += _remove_tree(art)
                done(item_id, freed, r["backup"])
            elif side == "audiobooks" and item_id == "database":
                r = _remove_db(_audiobook_db_path(), away=_audiobook_db_away, still_off=still_off)
                done(item_id, r["bytes"], r["backup"])
        except Exception as e:  # noqa: BLE001 - said in the result, the rest still runs
            logger.error("free up space: %s %s failed: %s", side, item_id, e)
            out["errors"].append({"id": item_id, "error": str(e)})
    return out


# ── getting a removed database back ──────────────────────────────────────────

# the sides whose database a restore here swaps in. video has its own staged
# restore on its Backups page (core/video/backup_restore.py)
_RESTORE_DB = {"games": _games_db_path, "audiobooks": _audiobook_db_path}


def kept_backups(side: str) -> List[Dict[str, Any]]:
    """the backups Free up space made of this side's database, newest first"""
    if side not in _RESTORE_DB:
        return []
    from core.db_integrity import backup_pin, list_backups
    out = []
    for path in list_backups(_RESTORE_DB[side]()):
        pin = backup_pin(path)
        if not pin or pin.get("reason") != FREE_UP_REASON:
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue
        made = datetime.fromtimestamp(st.st_mtime)
        out.append({"name": os.path.basename(path), "size_bytes": st.st_size,
                    "created_at": made.isoformat(timespec="seconds"),
                    "label": f"{FREE_UP_REASON}, {made:%b} {made.day} {made.year}"})
    out.sort(key=lambda b: b["name"], reverse=True)
    return out


def restore(side: str, name: str, *, side_is_off: Callable[[str], bool]) -> Dict[str, Any]:
    """put a kept backup back as the side's database, now, no restart. only
    while the side is off: nothing of it runs, so nothing holds the file.
    what's there now is set aside (``<db>.pre-restore_<stamp>``), never
    deleted, and comes back if the swap fails. the backup stays kept. holds
    the sides' maintenance lock, so the side can't start mid swap."""
    if side not in _RESTORE_DB:
        raise ValueError(f"{side} has no database to restore here")
    lock = _held()
    try:
        return _restore(side, name, side_is_off=side_is_off)
    finally:
        lock.release()


def _exchange(new: str, db_path: str, aside: str) -> bool:
    """``new`` becomes the database. what is there goes to ``aside`` with its
    journal, and comes back if that fails. answers whether there was one"""
    moved: List[str] = []
    try:
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(db_path + suffix):
                os.replace(db_path + suffix, aside + suffix)
                moved.append(suffix)
        os.replace(new, db_path)
    except Exception as e:
        for suffix in moved:
            try:
                os.replace(aside + suffix, db_path + suffix)
            except OSError:
                logger.error("restore: couldn't put %s%s back from %s", db_path, suffix, aside)
        raise RuntimeError(f"The restore didn't finish, the database is as it was. ({e})") from e
    return bool(moved)


def _restore(side: str, name: str, *, side_is_off: Callable[[str], bool]) -> Dict[str, Any]:
    if not _fresh(side_is_off, side):
        raise PermissionError("Turn the side off first, then restore, then turn it back on.")
    wanted = os.path.basename(str(name or ""))
    if wanted not in {b["name"] for b in kept_backups(side)}:
        raise ValueError("No such backup from Free up space.")
    from core.db_integrity import backup_is_healthy, find_backup
    db_path = _RESTORE_DB[side]()
    src = find_backup(db_path, wanted)
    if not src or not backup_is_healthy(src):
        raise RuntimeError("That backup failed its integrity check, so nothing was changed.")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    aside = f"{db_path}.pre-restore_{stamp}"
    tmp = db_path + ".restoring"
    try:
        try:
            # it takes a while: before the exchange, not in the middle of it
            shutil.copy2(src, tmp)
        except Exception as e:
            raise RuntimeError(f"The restore didn't finish, the database is as it was. ({e})") from e
        if not _fresh(side_is_off, side):
            raise PermissionError("It was turned back on, so nothing was changed.")
        with _audiobook_db_away() if side == "audiobooks" else nullcontext():
            _let_go(db_path)
            moved = _exchange(tmp, db_path, aside)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    if side == "games":
        _games_db_reset()   # opens it and runs any newer schema steps
    try:
        from core.backup_companions import _prune_pre_restore
        _prune_pre_restore(db_path)
    except Exception:  # noqa: BLE001 - an extra set-aside copy is harmless
        logger.debug("pre-restore prune failed", exc_info=True)
    logger.warning("restored %s from %s (the one before is %s)", db_path, wanted,
                   os.path.basename(aside) if moved else "none")
    return {"restored": wanted, "set_aside": os.path.basename(aside) if moved else None}


__all__ = ["plan", "free_up", "kept_backups", "restore", "FREE_UP_REASON"]

"""SQLite integrity + safe-backup helpers.

Born out of a real incident: a WAL-mode DB got corrupted (most likely an
interrupted write during a hard restart), and because the backup routine
(a) never checked integrity and (b) rotated the oldest backup out by mtime,
every rolling backup ended up being a faithful copy of the already-corrupt
file — so when recovery was needed, all snapshots were poisoned.

This module makes that impossible:

* ``quick_check(path)`` / ``is_healthy(path)`` — fast read-only integrity probe.
* ``safe_backup(...)`` — verifies the SOURCE is healthy before copying, uses the
  SQLite Online Backup API, then verifies the RESULT. A corrupt source never
  produces (or keeps) a backup.
* ``prune_backups(...)`` — rotation that NEVER deletes the most recent
  *verified-healthy* backup, even to honor the max-count, so a run of bad
  backups can't evict your last good one.

Pure-ish: only touches sqlite3 + the filesystem paths it's given; no Flask, no
app globals. Unit-testable with real (and deliberately-corrupted) temp DBs.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import sqlite3
import threading
import time
from typing import Optional

logger = logging.getLogger("db_integrity")

# Pages per backup step when someone watches the copy: 4096 x 4 KiB = 16 MiB,
# a fresh number on the startup page every fraction of a second.
_BACKUP_STEP_PAGES = 4096
# a gentle copy: 8 MiB a step, each on disk before the next is read, then a
# pause as long as the step took (at most this), so the disk is free half of
# the time for everyone else
_GENTLE_STEP_PAGES = 2048
_GENTLE_MAX_PAUSE_SECONDS = 2.0


def _close_quietly(conn) -> None:
    """Best-effort close; a failure to close during cleanup must not mask the
    real error we're handling, but we log it rather than swallow silently."""
    if conn is None:
        return
    try:
        conn.close()
    except Exception as e:  # noqa: BLE001 — cleanup path, real error already in flight
        logger.debug("db_integrity: connection close failed: %s", e)


class DBIntegrityError(Exception):
    """Raised when a database fails its integrity check."""


def quick_check(db_path: str, *, timeout: float = 30.0) -> str:
    """Run ``PRAGMA quick_check`` read-only and return its first result row.

    Returns ``'ok'`` for a healthy DB, otherwise the first error line. Raises
    ``DBIntegrityError`` if the file can't even be opened/read (malformed
    header, I/O error) — i.e. unambiguously bad.
    """
    if not os.path.exists(db_path):
        raise DBIntegrityError(f"Database file not found: {db_path}")
    # SQLite reads an empty file as a valid empty database and answers 'ok'.
    # A backup interrupted before its first page left exactly that, and the
    # rotation then protected the empty file as the newest healthy backup.
    if os.path.getsize(db_path) == 0:
        raise DBIntegrityError(f"{db_path}: empty file")
    conn = None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=timeout)
        row = conn.execute("PRAGMA quick_check(1)").fetchone()
        return (row[0] if row else "no result")
    except sqlite3.DatabaseError as e:
        # malformed header / disk image malformed / disk I/O error
        raise DBIntegrityError(f"{db_path}: {e}") from e
    finally:
        _close_quietly(conn)


def is_healthy(db_path: str, *, timeout: float = 30.0) -> bool:
    """True iff the DB opens and ``quick_check`` reports 'ok'. Never raises."""
    try:
        return quick_check(db_path, timeout=timeout) == "ok"
    except DBIntegrityError:
        return False


# a rolling backup's name: <db>.backup_YYYYMMDD_HHMMSS and nothing after it
# a backup file: ``<db>.backup_<stamp>``, or ``<db>.backup_<stamp>.gz`` when
# it was compressed (database.backups_compress)
_BACKUP_NAME = re.compile(r"\.backup_\d{8}_\d{6}(\.gz)?$")
COMPRESSED_SUFFIX = ".gz"
# ``.verified``: what the backup's check found when it was made (size and
# sha-256), so the rotation trusts it instead of reading the whole file again
# over a network share (#2599). ``.partial``: a copy to the backup folder
# that didn't finish, swept with the rest when its backup never appeared
_SIDECARS = ("-wal", "-shm", ".meta.json", ".verified", ".partial", ".keep.json")
_VERIFIED = ".verified"
_PARTIAL = ".partial"
_STAGING = ".staging"
_TRANSFER_CHUNK = 8 * 1024 * 1024

# one backup or restore at a time, on either side: two in the same second
# share a destination name, and a scheduled backup must not run into a restore
backup_lock = threading.Lock()


# where backups go (#2588): a folder the admin picked (another drive, a NAS,
# a mounted folder in docker), or beside each database as always when unset
BACKUP_FOLDER_KEY = "database.backup_folder"


def backup_folder(config=None) -> Optional[str]:
    """the folder the admin picked for backups, or None: beside the database"""
    try:
        if config is None:
            from core.settings import config_manager as config
        value = str(config.get(BACKUP_FOLDER_KEY, "") or "").strip()
    except Exception:  # noqa: BLE001 - unreadable: beside the database
        return None
    return value or None


def check_backup_folder(folder: str) -> Optional[str]:
    """None when SoulSync can write backups into ``folder``, else why not"""
    folder = str(folder or "").strip()
    if not folder:
        return None
    if not os.path.isabs(folder):
        return "Give the folder's full path."
    if not os.path.isdir(folder):
        return "That folder doesn't exist (in Docker, mount it into the container first)."
    if not os.access(folder, os.W_OK | os.X_OK):
        return "SoulSync can't write to that folder."
    return None


def backup_dirs(db_path: str, config=None) -> list:
    """every folder a backup of ``db_path`` can be in: the picked folder
    first, then beside the database (backups made before a folder was
    picked stay listed, restorable and deletable)"""
    here = os.path.dirname(db_path) or "."
    picked = backup_folder(config)
    dirs = [picked] if picked else []
    if not any(os.path.normcase(os.path.abspath(d)) == os.path.normcase(os.path.abspath(here)) for d in dirs):
        dirs.append(here)
    return dirs


def new_backup_path(db_path: str, stamp: str, config=None) -> str:
    """where a new backup of ``db_path`` goes. a picked folder that is gone
    raises: never a silent fallback to the database's own drive"""
    picked = backup_folder(config)
    if picked:
        problem = check_backup_folder(picked)
        if problem:
            raise OSError(f"The backup folder {picked} can't be used: {problem}")
        folder = picked
    else:
        folder = os.path.dirname(db_path) or "."
    return os.path.join(folder, f"{os.path.basename(db_path)}.backup_{stamp}")


def find_backup(db_path: str, filename: str, config=None) -> Optional[str]:
    """a backup of ``db_path`` by its file name, in whichever folder it is"""
    name = os.path.basename(str(filename or ""))
    if name != filename or not name.startswith(os.path.basename(db_path) + ".backup_") \
            or not _BACKUP_NAME.search(name):
        return None
    for folder in backup_dirs(db_path, config):
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return path
    return None


def list_backups(db_path: str, config=None) -> list:
    """the rolling backups of ``db_path``: the backup files themselves, and
    nothing else that shares their prefix. in the picked backup folder and
    beside the database (#2588), sorted by name, oldest first.

    every caller used to glob ``<db>.backup_*``, which also matches a
    backup's ``-wal`` / ``-shm`` sidecars and its ``.meta.json``. the rotation
    counted those as backups: with "keep 5" one backup and its sidecars were
    already three or four of the five, so each new backup evicted the real
    ones and only the newest ever survived."""
    prefix = os.path.basename(db_path) + ".backup_"
    found = {}
    for folder in backup_dirs(db_path, config):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for n in names:
            if n.startswith(prefix) and _BACKUP_NAME.search(n):
                found.setdefault(n, os.path.join(folder, n))
    return [found[n] for n in sorted(found)]


_KEEP = ".keep.json"


def pin_backup(path: str, reason: str, **extra) -> dict:
    """mark a backup kept: rotation never removes it (#2783: the one made
    before Free up space removes a database is the only way back to it). a
    ``<backup>.keep.json`` beside it says why and when; deleting the backup
    by hand still deletes it."""
    import json
    from datetime import datetime
    info = {"reason": reason, "pinned_at": datetime.now().isoformat(timespec="seconds"), **extra}
    with open(path + _KEEP, "w", encoding="utf-8") as fh:
        json.dump(info, fh)
    return info


def backup_pin(path: str) -> Optional[dict]:
    """why this backup is kept, or None when rotation may remove it"""
    import json
    try:
        with open(path + _KEEP, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {"reason": "kept"}
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"reason": "kept"}   # a marker we can't read still keeps it


def remove_backup(path: str) -> None:
    """delete a backup and everything that belongs to it"""
    for target in (path, *(path + s for s in _SIDECARS)):
        with contextlib.suppress(OSError):
            os.remove(target)


def _young(path: str, seconds: float = 3600) -> bool:
    try:
        return time.time() - os.path.getmtime(path) < seconds
    except OSError:
        return False


def sweep_backup_leftovers(db_path: str) -> list:
    """delete the sidecars of backups that are gone (a ``-wal``, ``-shm`` or
    ``.meta.json`` whose backup file no longer exists). returns what went."""
    prefix = os.path.basename(db_path) + ".backup_"
    gone = []
    for folder in backup_dirs(db_path):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        have = set(names)
        for n in names:
            if not n.startswith(prefix):
                continue
            for side in _SIDECARS:
                if side == _PARTIAL and _young(os.path.join(folder, n)):
                    continue    # a copy or a compression still being written
                if n.endswith(side) and _BACKUP_NAME.search(n[:-len(side)]) and n[:-len(side)] not in have:
                    with contextlib.suppress(OSError):
                        os.remove(os.path.join(folder, n))
                        gone.append(n)
    return gone


# how many backups of each database are kept (#2587): one number for every
# backup, manual or scheduled, music, video and the companions. the manual
# video backup kept 8 and the scheduled one 5, of the same files
BACKUPS_KEEP_KEY = "database.backups_keep"
BACKUPS_KEEP_DEFAULT = 5
BACKUPS_KEEP_RANGE = (1, 50)


# compress the older backups (#large libraries): every rolling backup of the
# music database but the newest, once it has passed its check. a 29 GB
# database packs to about 4 GB. the newest stays a plain file, restorable
# at once; an older one is unpacked beside the database when restored
BACKUPS_COMPRESS_KEY = "database.backups_compress"


def backups_compressed(config=None) -> bool:
    """whether the admin asked for older backups to be compressed (off when unset)"""
    try:
        if config is None:
            from core.settings import config_manager as config
        value = config.get(BACKUPS_COMPRESS_KEY, False)
    except Exception:  # noqa: BLE001 - unreadable: off
        return False
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def is_compressed(path: str) -> bool:
    return str(path).endswith(COMPRESSED_SUFFIX)


def _verified_record(path: str) -> dict:
    import json
    try:
        with open(path + _VERIFIED) as f:
            record = json.load(f)
        return record if isinstance(record, dict) else {}
    except (OSError, ValueError):
        return {}


def _most_unpacked(path: str, folder: str) -> int:
    """where unpacking stops: at the recorded size. without a record nobody
    knows it (an empty-ish database packs far better than one in ten), so then
    where the drive would run full"""
    import shutil
    known = unpacked_size(path)
    if _verified_record(path).get("unpacked_size"):
        return known
    try:
        return max(known, shutil.disk_usage(folder).free - 512 * 1024 * 1024)
    except OSError:
        return known


def unpacked_size(path: str) -> int:
    """the size a compressed backup unpacks to: from its check record, else
    a guess on the safe side (ten times the packed size)"""
    try:
        size = int(_verified_record(path).get("unpacked_size") or 0)
    except (TypeError, ValueError):
        size = 0
    if size > 0:
        return size
    try:
        return os.path.getsize(path) * 10
    except OSError:
        return 0


# packing is gentle like the backup copy: 8 MiB a step, then a pause as long
# as the step took (at most this), so the disk and a core stay free for the
# running server about half of the time
_PACK_CHUNK = 8 * 1024 * 1024
_PACK_MAX_PAUSE_SECONDS = 2.0
_PACK_REST_SECONDS = 5.0    # between two backups, for whoever waits for the lock
_PACK_LEVEL = 1     # the fastest level: 29 GB packed to ~13% in tests; higher
                    # levels cost several times the CPU for a few points more


def _pace(started: float, gentle: bool) -> None:
    if gentle:
        time.sleep(min(_PACK_MAX_PAUSE_SECONDS, max(0.0, time.monotonic() - started)))


def decompress_backup(src: str, dst: str, *, gentle: bool = False,
                      max_bytes: Optional[int] = None) -> tuple:
    """unpack a compressed backup to ``dst``; returns (sha-256, size) of what
    was written. raises on a damaged file (gzip checks its own CRC and
    length) and, past ``max_bytes`` (the room that was checked for), before
    it can fill the drive"""
    import gzip
    import hashlib
    h = hashlib.sha256()
    written = 0
    with gzip.open(src, "rb") as fin, open(dst, "wb") as fout:
        while True:
            started = time.monotonic()
            chunk = fin.read(_PACK_CHUNK)
            if not chunk:
                break
            written += len(chunk)
            if max_bytes is not None and written > max_bytes:
                raise OSError("the compressed backup unpacks to more than expected")
            h.update(chunk)
            fout.write(chunk)
            _pace(started, gentle)
        fout.flush()
        os.fsync(fout.fileno())
    return h.hexdigest(), written


def compress_backup(path: str, *, gentle: bool = True) -> str:
    """pack one plain backup into ``<backup>.gz``, prove the packed file
    unpacks to the same bytes, then swap it in for the plain one. returns
    the packed path. on any failure the plain backup is left as it was and
    nothing half-written stays behind."""
    import gzip
    import hashlib
    import json
    packed = path + COMPRESSED_SUFFIX
    partial = packed + _PARTIAL
    raw_hash = hashlib.sha256()
    raw_size = 0
    try:
        with open(path, "rb") as fin, open(partial, "wb") as raw_out:
            # mtime=0 and no name: the same backup always packs to the same bytes
            with gzip.GzipFile(filename="", mode="wb", compresslevel=_PACK_LEVEL,
                               fileobj=raw_out, mtime=0) as fout:
                while True:
                    started = time.monotonic()
                    chunk = fin.read(_PACK_CHUNK)
                    if not chunk:
                        break
                    raw_hash.update(chunk)
                    raw_size += len(chunk)
                    fout.write(chunk)
                    _pace(started, gentle)
            raw_out.flush()
            os.fsync(raw_out.fileno())
        if raw_size != os.path.getsize(path):
            raise OSError("the backup changed while it was being compressed")
        # read back: the packed file must give the very bytes it was made from
        check = hashlib.sha256()
        unpacked = 0
        with gzip.open(partial, "rb") as fin:
            while True:
                started = time.monotonic()
                chunk = fin.read(_PACK_CHUNK)
                if not chunk:
                    break
                check.update(chunk)
                unpacked += len(chunk)
                _pace(started, gentle)
        if unpacked != raw_size or check.hexdigest() != raw_hash.hexdigest():
            raise OSError("the compressed backup did not unpack to the same bytes")
        stat = os.stat(path)
        # the rotation and the list go by date: the packed file keeps the backup's.
        # set before the swap, or one cut short right after it was the newest
        os.utime(partial, (stat.st_atime, stat.st_mtime))
        os.replace(partial, packed)
        with open(packed + _VERIFIED, "w") as f:
            json.dump({"size": os.path.getsize(packed), "unpacked_size": raw_size,
                       "unpacked_sha256": raw_hash.hexdigest(), "checked": int(time.time())}, f)
        if os.path.exists(path + ".meta.json"):
            os.replace(path + ".meta.json", packed + ".meta.json")
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(partial)
        raise
    remove_backup(path)
    return packed


def compress_older_backups(db_path: str, *, gentle: bool = True, most: Optional[int] = None) -> list:
    """with database.backups_compress on: pack every rolling backup of
    ``db_path`` but the newest, each only once it has passed its check (a
    kept one, pin_backup, is left as it is). returns the packed paths. one
    that can't be packed (no room, a read error) stays plain and is tried
    again after the next backup. ``most``: stop after so many."""
    if not backups_compressed():
        return []
    rolling = sorted((p for p in list_backups(db_path) if backup_pin(p) is None), key=_safe_mtime)
    packed = []
    for path in rolling[:-1]:
        if most is not None and len(packed) >= most:
            break
        if is_compressed(path):
            continue
        if os.path.exists(path + COMPRESSED_SUFFIX):
            # packed before a restart cut the swap short: the plain one is spare
            if backup_is_healthy(path + COMPRESSED_SUFFIX):
                remove_backup(path)
                continue
            # cut short before its record was written: nobody can say it's
            # whole, and the plain one is still here. packed again
            remove_backup(path + COMPRESSED_SUFFIX)
        if os.path.exists(path + "-wal") and os.path.getsize(path + "-wal") > 0:
            continue    # part of it still lives in its -wal: left as it is
        if not backup_is_healthy(path):
            logger.warning("backup %s failed its check, left uncompressed", os.path.basename(path))
            continue
        # the packed file is about a sixth of the plain one; ask for half
        short = room_for(path + COMPRESSED_SUFFIX, os.path.getsize(path) // 2)
        if short:
            logger.warning("backup %s not compressed: %s", os.path.basename(path), short)
            break
        started = time.monotonic()
        try:
            before = os.path.getsize(path)
            done = compress_backup(path, gentle=gentle)
        except Exception as e:  # noqa: BLE001 - the plain backup is untouched
            logger.warning("backup %s not compressed: %s", os.path.basename(path), e)
            continue
        logger.info("compressed backup %s: %.1f GB to %.1f GB in %d s", os.path.basename(path),
                    before / 1024 ** 3, os.path.getsize(done) / 1024 ** 3,
                    int(time.monotonic() - started))
        packed.append(done)
    return packed


def compress_older_backups_soon(db_path: str) -> Optional[threading.Thread]:
    """compress_older_backups on a thread of its own, after any backup or
    restore that is running (it holds backup_lock while it works: a restore
    never reads a backup that is being swapped). None when it is off."""
    if not backups_compressed():
        return None

    def work():
        # one at a time: a restore or a backup somebody asks for gets its turn
        # after this one, not after all of them (tens of minutes each)
        try:
            while True:
                with backup_lock:
                    if not compress_older_backups(db_path, most=1):
                        return
                time.sleep(_PACK_REST_SECONDS)
        except Exception as e:  # noqa: BLE001
            logger.warning("compressing older backups failed: %s", e)

    thread = threading.Thread(target=work, name="backup-compress", daemon=True)
    thread.start()
    return thread


def backups_to_keep(config=None) -> int:
    """the admin's number (Settings > System > Backups), 5 when unset"""
    try:
        if config is None:
            from core.settings import config_manager as config
        value = int(config.get(BACKUPS_KEEP_KEY, BACKUPS_KEEP_DEFAULT))
    except Exception:  # noqa: BLE001 - unreadable: the default
        return BACKUPS_KEEP_DEFAULT
    low, high = BACKUPS_KEEP_RANGE
    return max(low, min(high, value))


def rotate_backups(db_path: str, max_keep: int, *, verified: Optional[str] = None) -> list:
    """keep the newest ``max_keep`` backups of ``db_path`` (never dropping the
    newest healthy one), delete the rest with their sidecars, and sweep up
    sidecars left by backups deleted before. returns the backups removed.

    ``verified``: a backup the caller has just checked (``safe_backup`` with
    ``verify_result``), taken as healthy without a second ``quick_check``."""
    removed = []
    # a kept backup (pin_backup) is never rotated out, nor counted
    rolling = [p for p in list_backups(db_path) if backup_pin(p) is None]
    for path in prune_backups(rolling, max_keep, health_check=backup_is_healthy,
                              verified=verified):
        remove_backup(path)
        removed.append(path)
    sweep_backup_leftovers(db_path)
    return removed


def schema_version(db_path: str) -> Optional[int]:
    """a database file's ``PRAGMA user_version``, None when it can't be read"""
    conn = None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
        row = conn.execute("PRAGMA user_version").fetchone()
        return int(row[0]) if row else None
    except (sqlite3.Error, TypeError, ValueError):
        return None
    finally:
        _close_quietly(conn)


def room_for(path: str, need_bytes: int, *, margin: float = 1.05) -> Optional[str]:
    """None when the folder ``path`` is in has room for ``need_bytes``, else
    a sentence saying how short it is. can't tell is room: a backup is not
    refused because the free space couldn't be read."""
    import shutil
    folder = os.path.dirname(os.path.abspath(path)) or "."
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return None
    need = int(need_bytes * margin)
    if free >= need:
        return None
    gb = 1024 ** 3
    return (f"Not enough free space: this needs about {need / gb:.1f} GB "
            f"and the drive has {free / gb:.1f} GB free.")


def _make_self_contained(db_path: str) -> None:
    """leave a finished backup as ONE plain file. the backup api copies the
    source's header, so a backup of a WAL database is itself a WAL database:
    every later read of it (its health check, the rotation's) created
    ``-wal`` and ``-shm`` files beside it. a backup nobody writes to has no
    use for a write-ahead log. best-effort: a backup that stays in WAL mode
    is still a good backup."""
    conn = None
    try:
        conn = sqlite3.connect(db_path, timeout=30)
        conn.execute("PRAGMA journal_mode=DELETE").fetchone()
    except sqlite3.Error as e:
        logger.debug("backup left in its source's journal mode (%s): %s", db_path, e)
    finally:
        _close_quietly(conn)
    for side in ("-wal", "-shm"):
        with contextlib.suppress(OSError):
            os.remove(db_path + side)


def _same_drive(a_dir: str, b_dir: str) -> bool:
    """both folders on one filesystem. can't tell is yes: the backup is then
    written in place, as it always was"""
    try:
        return os.stat(a_dir).st_dev == os.stat(b_dir).st_dev
    except OSError:
        return True


def _step_delay(elapsed, monitor):
    """Only shorten rests on a responsive disk with a fresh idle sample."""
    delay = min(elapsed, _GENTLE_MAX_PAUSE_SECONDS)
    if elapsed >= 0.1 or monitor is None:
        return delay
    from core.background_work import governor
    p = getattr(monitor, "pressure", None)
    if (p and 0 <= time.time() - p.at <= 2 * governor.SAMPLE_SECONDS
            and not (p.playing or p.games or p.transcodes or p.holders)
            and p.cpu < 40 and p.free_memory >= governor.MIN_FREE_MEMORY
            and not (p.stalled_at and p.at - p.stalled_at < governor.STALL_HOLD)
            and not monitor.pressed(governor.HEAVY)):
        return delay / 2
    return delay


def _copy_gently(src, dst, dst_path: str, report) -> None:
    """copy in small steps that reach the disk one by one, resting between
    them. one unbroken copy of a 27 GB database filled the page cache with
    writes the SSD could not keep up with: reads waited 10 s and every writer
    gave up with "database is locked" for minutes.

    the read transaction pins one snapshot: without it a write from another
    connection between two steps starts the copy over."""
    from core.background_work.governor import current_governor
    monitor = current_governor()
    page = src.execute("PRAGMA page_size").fetchone()[0]
    src.execute("BEGIN")
    src.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    # opened once and closed after sqlite is done with the file: closing any
    # descriptor of it would drop the locks sqlite holds on it
    fd = os.open(dst_path, os.O_RDWR)
    started = time.perf_counter()

    def step(_status, remaining, total):
        nonlocal started
        os.fsync(fd)
        elapsed = time.perf_counter() - started
        report("copy", (total - remaining) * page, total * page)
        if remaining:
            # The caller can already have yielded to a busy player in report.
            time.sleep(_step_delay(elapsed, monitor))
        started = time.perf_counter()

    try:
        src.backup(dst, pages=_GENTLE_STEP_PAGES, progress=step)
    finally:
        src.rollback()
        _close_quietly(dst)
        os.close(fd)


def _is_wal(conn) -> bool:
    row = conn.execute("PRAGMA journal_mode").fetchone()
    return bool(row) and str(row[0]).lower() == "wal"


def _db_bytes(path: str) -> int:
    """a live database's size with its write-ahead log"""
    total = 0
    for p in (path, path + "-wal"):
        with contextlib.suppress(OSError):
            total += os.path.getsize(p)
    return total


def _staging_path(src_path: str, dst_path: str) -> str:
    """where a backup bound for another drive is made and checked first:
    beside the live database, hidden, never named like a backup"""
    here = os.path.dirname(os.path.abspath(src_path))
    return os.path.join(here, "." + os.path.basename(dst_path) + _STAGING)


def _sweep_stale_staging(src_path: str) -> None:
    """staging copies left by a backup that was stopped halfway (a restart).
    only this database's own, by their exact shape"""
    here = os.path.dirname(os.path.abspath(src_path))
    prefix = "." + os.path.basename(src_path) + ".backup_"
    try:
        names = os.listdir(here)
    except OSError:
        return
    for n in names:
        if n.startswith(prefix) and n.endswith(_STAGING) and _BACKUP_NAME.search(n[1:-len(_STAGING)]):
            with contextlib.suppress(OSError):
                os.remove(os.path.join(here, n))


def _snapshot(src_path: str, dst_path: str, progress, report, gentle: bool = False) -> None:
    """the online backup api's copy of ``src_path`` into ``dst_path``. a
    copy that fails removes its half-made file"""
    src = dst = None
    try:
        src = sqlite3.connect(src_path)
        if gentle:
            # A header read. Free pages are reusable inside SQLite and are
            # included in every ordinary rolling copy. Never vacuum a live DB.
            page_size = src.execute("PRAGMA page_size").fetchone()[0]
            free_pages = src.execute("PRAGMA freelist_count").fetchone()[0]
            logger.info("Rolling backup source has %d reusable bytes", free_pages * page_size)
        dst = sqlite3.connect(dst_path)
        if gentle and _is_wal(src):
            _copy_gently(src, dst, dst_path, report)
        elif progress is None or gentle:
            # A non-WAL database must not pause between steps holding a read lock.
            report("copy", 0, 0)
            src.backup(dst)
        else:
            page = src.execute("PRAGMA page_size").fetchone()[0]
            report("copy", 0, 0)
            # one snapshot for the whole copy: copied in steps, a write by any
            # other connection between two steps starts the backup over, and on
            # a big library that is written to all day it never finished (#2585,
            # an 8 GB export stuck at 6.1 GB). a read transaction held across
            # the steps pins the snapshot; in WAL the writers carry on meanwhile
            src.isolation_level = None
            src.execute("BEGIN")
            src.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            src.backup(dst, pages=_BACKUP_STEP_PAGES, progress=lambda _status, remaining, total:
                       report("copy", (total - remaining) * page, total * page))
            src.execute("COMMIT")
    except BaseException:
        # connect() already created dst_path; don't leave it behind empty
        _close_quietly(dst)
        dst = None
        with contextlib.suppress(OSError):
            os.remove(dst_path)
        raise
    finally:
        _close_quietly(dst)
        _close_quietly(src)


def _sha256(path: str) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        buffer = bytearray(min(_TRANSFER_CHUNK, os.fstat(f.fileno()).st_size))
        while n := f.readinto(buffer):
            h.update(memoryview(buffer)[:n])
    return h.hexdigest()


_ZERO_BLOCK = bytes(256 * 1024)


def _write_transfer_chunk(out, chunk: bytes | bytearray) -> int:
    """Skip aligned zero runs on a newly truncated file. Always write the
    last byte so a trailing hole has the right length even on a share.
    The full logical file is still hashed and read back before publication."""
    block = len(_ZERO_BLOCK)
    if len(chunk) < block or not out.seekable():
        out.write(chunk)
        return 0
    start = skipped = 0
    pos = 0
    while pos + block <= len(chunk):
        if not chunk.startswith(_ZERO_BLOCK, pos):
            pos += block
            continue
        if start < pos:
            out.write(memoryview(chunk)[start:pos])
        end = pos + block
        while chunk.startswith(_ZERO_BLOCK, end):
            end += block
        start = min(end, len(chunk) - 1)
        out.seek(start - pos, os.SEEK_CUR)
        skipped += start - pos
        pos = end
    out.write(memoryview(chunk)[start:])
    return skipped


def _transfer(local: str, dst_path: str, report) -> str:
    """move a checked backup to its folder on another drive: written in one
    pass to ``<dst>.partial``, flushed to the drive, its size and sha-256
    read back and compared, then renamed into place in that folder. a copy
    that falls short, or doesn't read back the same, is removed and raises
    OSError: the backups already there are untouched. returns the sha-256"""
    import hashlib
    partial = dst_path + _PARTIAL
    total = os.path.getsize(local)
    h = hashlib.sha256()
    done = skipped = 0
    try:
        report("transfer", 0, total)
        with open(local, "rb") as fi, open(partial, "wb") as fo:
            # Reuse one buffer. Release it before allocating the readback
            # buffer, including on a large multi-gigabyte transfer.
            chunk = bytearray(min(total, _TRANSFER_CHUNK))
            while n := fi.readinto(chunk):
                if n < len(chunk):
                    del chunk[n:]
                skipped += _write_transfer_chunk(fo, chunk)
                h.update(chunk)
                done += n
                report("transfer", done, total)
            del chunk
            fo.flush()
            os.fsync(fo.fileno())
        digest = h.hexdigest()
        if os.path.getsize(partial) != total:
            raise OSError(f"The copy in the backup folder came out short ({dst_path})")
        report("confirm", 0, 0)
        if _sha256(partial) != digest:
            raise OSError(f"The copy in the backup folder doesn't match the checked backup ({dst_path})")
        os.replace(partial, dst_path)
        if skipped:
            logger.info("Backup transfer skipped writing %d zero bytes", skipped)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(partial)
        raise
    # the rename itself, flushed (best effort: not every share allows it)
    with contextlib.suppress(OSError, AttributeError):
        fd = os.open(os.path.dirname(os.path.abspath(dst_path)), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return digest


def _write_verified(dst_path: str, sha256: Optional[str]) -> None:
    """what the check found, beside the backup: the rotation trusts a backup
    whose size still matches instead of reading it all again (#2599)"""
    import json
    import time
    try:
        with open(dst_path + _VERIFIED, "w") as f:
            json.dump({"size": os.path.getsize(dst_path), "sha256": sha256,
                       "checked": int(time.time())}, f)
    except OSError as e:
        logger.debug("backup check record not written for %s: %s", dst_path, e)


def backup_is_healthy(path: str) -> bool:
    """a backup the rotation may protect as the newest good one: its own
    check record when the file still has the size it was checked at (a
    backup on a network share is not read through again, #2599), else the
    full check, as before (backups made before the record existed)"""
    import json
    try:
        with open(path + _VERIFIED) as f:
            record = json.load(f)
        if int(record.get("size") or -1) == os.path.getsize(path):
            return True
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    if is_compressed(path):
        # sqlite can't read a packed file; without its record it is unproven
        return False
    return is_healthy(path)


@contextlib.contextmanager
def readable_copy(backup_path: str, beside: str):
    """the file to check and restore ``backup_path`` from: the backup itself
    when it is on the same drive as ``beside`` (the live database), else a
    copy read over in one pass beside it, removed afterwards (#2599: the
    integrity check reads pages all over the file, and over NFS that took
    an hour). no room for the copy: the backup itself, as before"""
    import shutil
    here = os.path.dirname(os.path.abspath(beside))
    if is_compressed(backup_path):
        # a compressed backup is never read in place: unpacked beside the
        # live database, checked and restored from there, removed afterwards
        import tempfile
        expected = unpacked_size(backup_path)
        short = room_for(os.path.join(here, "x"), expected)
        if short:
            raise OSError(short + " (to unpack the compressed backup)")
        # a name of its own: two restores never write into one file
        fd, local = tempfile.mkstemp(
            prefix="." + os.path.basename(backup_path)[:-len(COMPRESSED_SUFFIX)] + ".",
            suffix=".restore-check", dir=here)
        os.close(fd)
        try:
            record = _verified_record(backup_path)
            digest, written = decompress_backup(backup_path, local,
                                                max_bytes=_most_unpacked(backup_path, here))
            # what it was packed from, when the pack left its record
            if record.get("unpacked_sha256") and (
                    digest != record["unpacked_sha256"]
                    or written != int(record.get("unpacked_size") or -1)):
                raise OSError("the compressed backup does not unpack to what was packed")
            yield local
        finally:
            for leftover in (local, local + "-wal", local + "-shm"):
                with contextlib.suppress(OSError):
                    os.remove(leftover)
        return
    if _same_drive(os.path.dirname(os.path.abspath(backup_path)), here):
        yield backup_path
        return
    local = os.path.join(here, "." + os.path.basename(backup_path) + ".restore-check")
    try:
        size = os.path.getsize(backup_path)
        # an old backup still in wal mode keeps part of itself in its -wal:
        # a copy of the main file alone would lose it
        has_wal = os.path.getsize(backup_path + "-wal") > 0 if os.path.exists(backup_path + "-wal") else False
    except OSError:
        yield backup_path
        return
    if has_wal or room_for(local, size) is not None:
        yield backup_path
        return
    try:
        shutil.copyfile(backup_path, local)
        yield local
    finally:
        for leftover in (local, local + "-wal", local + "-shm"):
            with contextlib.suppress(OSError):
                os.remove(leftover)


def safe_backup(src_path: str, dst_path: str, *, verify_source: bool = True,
                verify_result: bool = True, progress=None, gentle: bool = False,
                atomic: bool = False) -> None:
    """Back up ``src_path`` to ``dst_path`` via the SQLite Online Backup API,
    refusing to produce a backup from (or keep a backup of) a corrupt DB.

    Raises ``DBIntegrityError`` and removes any partial ``dst_path`` when the
    source is unhealthy (``verify_source``) or the produced backup fails its
    own check (``verify_result``). On success ``dst_path`` is a verified-good
    copy.

    A backup bound for another drive (a NAS, #2599) is made and checked
    beside the live database first, then moved over in one pass and read
    back: SQLite's check reads pages all over the file, and over NFS it sat
    for an hour on an 8 GB backup. Without the local room it is made in
    place, as before.

    ``progress(stage, done, total)`` hears ``check``, ``copy`` with the bytes
    copied so far, and ``verify``; a backup moved to another drive also
    ``transfer`` with its bytes and ``confirm``. given one, the copy runs in
    steps so there is something to report.

    ``gentle`` leaves the disk room for the running server, at about twice the
    copy time; for backups nobody waits for. only in WAL mode, where a long
    read holds no writer up.
    """
    # Rolling snapshots never expose a half-written file to list/restore.
    # The caller holds backup_lock across name selection, copy and rotation.
    if atomic and os.path.lexists(dst_path):
        raise FileExistsError("A backup with this timestamp already exists. Try again.")
    report = progress or (lambda *_: None)
    if verify_source:
        report("check", 0, 0)
    if verify_source and not is_healthy(src_path):
        # Don't immortalize corruption — surface it so the caller can alert
        # and, crucially, NOT rotate out the existing good backups.
        raise DBIntegrityError(
            f"Refusing to back up: source database failed integrity check ({src_path})"
        )

    staged = None
    dst_dir = os.path.dirname(os.path.abspath(dst_path))
    if not _same_drive(os.path.dirname(os.path.abspath(src_path)), dst_dir):
        _sweep_stale_staging(src_path)
        candidate = _staging_path(src_path, dst_path)
        short = room_for(candidate, _db_bytes(src_path))
        if short is None:
            staged = candidate
        else:
            logger.warning("Backup of %s made straight in the backup folder (no room beside the "
                           "database to check it first): %s", src_path, short)
    partial = atomic and not staged
    work = staged or (dst_path + _PARTIAL if partial else dst_path)
    if partial:
        # Reserve the name without reusing a previous SQLite file.
        with open(work, "xb"):
            pass
    try:
        _snapshot(src_path, work, progress, report, gentle)
        _make_self_contained(work)

        if verify_result:
            report("verify", 0, 0)
        if verify_result and not is_healthy(work):
            # The copy itself came out bad — discard it rather than keep a dud.
            with contextlib.suppress(OSError):
                os.remove(work)
            raise DBIntegrityError(
                f"Backup produced a corrupt file and was discarded ({dst_path})"
            )
        digest = _transfer(staged, dst_path, report) if staged else None
        if partial:
            os.replace(work, dst_path)
    finally:
        if staged or partial:
            for suffix in ("", "-wal", "-shm", "-journal"):
                with contextlib.suppress(OSError):
                    os.remove(work + suffix)
    if verify_result:
        _write_verified(dst_path, digest)


def prune_backups(backup_paths, max_keep: int,
                  health_check=is_healthy, verified: Optional[str] = None) -> list:
    """Decide which backups to delete to honor ``max_keep`` WITHOUT ever
    deleting the most-recent verified-healthy backup.

    ``backup_paths`` is an iterable of paths; order does not matter (we sort by
    mtime). Returns the list of paths that SHOULD be deleted (does not delete
    them — the caller does the IO, so this stays pure/testable).

    Rule: oldest-first deletion until <= max_keep, but the single newest
    *healthy* backup is protected and never selected for deletion. So even if
    the newest few backups are corrupt, the last good snapshot survives.
    """
    paths = [p for p in backup_paths]
    # nothing to delete: no backup needs checking (each check reads the
    # whole file, tens of minutes on a large library)
    if len(paths) <= max_keep:
        return []
    # Newest first.
    paths.sort(key=lambda p: _safe_mtime(p), reverse=True)

    # Find the newest healthy backup — the one we must never drop. The one
    # the caller has just verified counts as healthy without reading it again.
    protected: Optional[str] = None
    for p in paths:
        if (verified is not None and os.path.abspath(p) == os.path.abspath(verified)) or health_check(p):
            protected = p
            break

    # Delete oldest-first beyond max_keep, but skip the protected one.
    deletable = [p for p in paths if p != protected]
    # oldest first among deletable
    deletable.sort(key=lambda p: _safe_mtime(p))
    num_to_delete = len(paths) - max_keep
    return deletable[:num_to_delete]


def _safe_mtime(path: str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0

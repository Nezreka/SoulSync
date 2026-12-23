"""everything in one file: the download, and putting it back from an upload.

a backup was one database at a time, kept on the server. moving to a new
machine meant copying four databases, the artwork and the key by hand, and
nothing could be put back from a file on your own computer. this makes one
zip of all of it, and takes one back.

the zip:
  README.txt             what this is, and whether the key is in it
  databases/<name>.db    music, video, player, audiobooks, games: each a checked snapshot
  artwork/<set>/<file>   uploaded profile pictures and playlist covers
  saves/games_saves.zip  every profile's in-game saves (core/backup_companions.py)
  encryption_key         only when the admin ticked it
  manifest.json          written last: versions, schema per database, size and
                         sha256 of every file

the download streams: the databases are snapshotted first (sqlite's backup
api, checked before and after, in the data folder after a room check), then
zipped straight into the response, never held whole in memory.

the upload comes in pieces to the data folder (room checked first), then
every file is checked against the manifest, every database gets quick_check
and the newer-schema refusal, the key is tried on the saved logins, and the
admin sees what would change. only then is it staged, to be swapped in at
the next start with what is there now kept beside it
(core/backup_bundle_boot.py). a single database file uploaded on its own
takes the restore that already exists for it: hot for music, staged for video.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
import zipfile
import zlib
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from core import backup_bundle_boot as boot
from core import backup_companions as companions
from core import db_integrity as dbi
from core.data_dir import audiobook_db_path, games_db_path, games_saves_dir, video_db_path
from utils.logging_config import get_logger

logger = get_logger("backup.bundle")

FORMAT = "soulsync-backup"
FORMAT_VERSION = 2
MANIFEST = "manifest.json"
README = "README.txt"
KEY_MEMBER = "encryption_key"
SAVES_MEMBER = "saves/games_saves.zip"
#: what the first format didn't have. a SoulSync from before it is told to
#: update first; a backup without them is still the first format
_SINCE_2 = {"databases/games.db", SAVES_MEMBER}
#: the in-game saves, unpacked, in the staged folder
SAVES_STAGED = "game_saves"
DB_ROLES = ("music", "video", "player", "audiobooks", "games")
ARTWORK_SETS = ("avatars", "playlist_covers")
LABELS = {"music": "Music", "video": "Video", "player": "Player", "audiobooks": "Audiobooks", "games": "Games",
          "avatars": "Profile pictures", "playlist_covers": "Playlist covers", "game_saves": "In-game saves"}

READ_CHUNK = 1024 * 1024
#: what the browser sends per request. small enough for a reverse proxy's
#: body limit, big enough that 11 GB is not a million requests
UPLOAD_CHUNK = 8 * 1024 * 1024
EXPORT_PREFIX = ".bundle-export-"
UPLOAD_PREFIX = ".bundle-upload-"

_SQLITE_MAGIC = b"SQLite format 3\x00"
_MEMBER = re.compile(r"^(databases/(music|video|player|audiobooks|games)\.db"
                     r"|saves/games_saves\.zip"
                     r"|artwork/(avatars|playlist_covers)/[A-Za-z0-9][A-Za-z0-9._-]{0,199}"
                     r"|encryption_key)$")
_ART_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
_FERNET_PREFIX = "gAAAAA"


class BundleError(Exception):
    """why something did not happen, said to the admin. nothing was changed."""

    def __init__(self, message: str, status: int = 400, **extra: Any):
        super().__init__(message)
        self.status = status
        self.extra = extra


# ── where everything lives ────────────────────────────────────────────────

def music_db_path() -> str:
    return boot.music_db_path()


def data_dir() -> str:
    return boot.data_dir()


def _base_dir() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def database_paths() -> Dict[str, str]:
    """where each database lives on this install, made yet or not"""
    out = {"music": music_db_path(),
           "video": video_db_path()}
    try:
        from database.player_database import default_path
        out["player"] = str(default_path())
    except Exception:  # noqa: BLE001
        logger.debug("no player database path", exc_info=True)
    # beside the music database unless its variable says otherwise (it used
    # to default to the working folder's database/, core/data_dir.py)
    out["audiobooks"] = audiobook_db_path()
    out["games"] = games_db_path()
    return out


def artwork_dirs() -> Dict[str, str]:
    """the artwork people made or uploaded. caches (lib2_artwork, image_cache)
    stay out: they fill themselves again."""
    from core.data_dir import avatar_dir, playlist_cover_dir
    return {"avatars": avatar_dir(), "playlist_covers": playlist_cover_dir()}


def key_path() -> str:
    """beside the music database, where the settings make it
    (core/backup_companions.key_file_path, the same rule)"""
    return os.path.join(os.path.dirname(music_db_path()) or ".", ".encryption_key")


def _read_key(path: str) -> Optional[bytes]:
    try:
        with open(path, "rb") as f:
            return f.read().strip() or None
    except OSError:
        return None


def key_fingerprint(key: Optional[bytes]) -> Optional[str]:
    """tells two keys apart without saying anything about either"""
    return hashlib.sha256(key).hexdigest()[:16] if key else None


def encrypted_values(db_path: str, limit: int = 20) -> List[str]:
    """some of the encrypted values saved in a music database's settings
    (fernet tokens), to try a key on"""
    found: List[str] = []

    def walk(v: Any) -> None:
        if len(found) >= limit:
            return
        if isinstance(v, str):
            if v.startswith(_FERNET_PREFIX):
                found.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    conn = None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
        rows = conn.execute("SELECT key, value FROM metadata WHERE key = 'app_config' "
                            "OR value LIKE 'gAAAAA%'").fetchall()
    except sqlite3.Error:
        return found
    finally:
        if conn is not None:
            conn.close()
    for key, value in rows:
        if key == "app_config":
            try:
                walk(json.loads(value))
            except (TypeError, ValueError):
                continue
        else:
            walk(value)
    return found


def key_opens(key: Optional[bytes], tokens: List[str]) -> bool:
    """does this key read the saved logins"""
    if not key or not tokens:
        return False
    try:
        from cryptography.fernet import Fernet, InvalidToken
        f = Fernet(key)
        for t in tokens[:5]:
            f.decrypt(t.encode("ascii"))
        return True
    except (InvalidToken, ValueError, TypeError):
        return False
    except Exception:  # noqa: BLE001
        logger.debug("key check failed", exc_info=True)
        return False


def _db_bytes(path: str) -> int:
    total = 0
    for side in ("", "-wal"):
        with contextlib.suppress(OSError):
            total += os.path.getsize(path + side)
    return total


def _live_schema(role: str, path: str) -> Optional[int]:
    """the schema this install runs for a database. video and games know
    their own number; the others are what their file says (same as the
    restore that exists). can't tell is None, and None refuses nothing."""
    if role in ("video", "games"):
        try:
            if role == "video":
                from database.video_database import SCHEMA_VERSION
            else:
                from database.games_database import SCHEMA_VERSION
            return int(SCHEMA_VERSION)
        except Exception:  # noqa: BLE001
            logger.debug("%s schema version not known", role, exc_info=True)
    return dbi.schema_version(path) if os.path.isfile(path) else None


def _newer_schema(role: str, incoming: Optional[int], ours: Optional[int]) -> Optional[str]:
    if incoming is None or ours is None or incoming <= ours:
        return None
    return (f"The {LABELS.get(role, role).lower()} database in it is from a newer SoulSync "
            f"(database version {incoming}; this one runs {ours}). Update SoulSync first, then "
            "restore it. Nothing was changed.")


def _remove_tree(path: str) -> None:
    """a folder of our own copies, gone. windows can hold a file that was
    just written (a virus scanner reading it) for a moment: try again"""
    for attempt in range(6):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.lexists(path):
            return
        time.sleep(0.1 * (attempt + 1))
    logger.warning("could not remove %s; it goes at the next upload or download", path)


def _sweep(prefix: str, keep_seconds: float, but: Optional[str] = None) -> None:
    folder = data_dir()
    try:
        names = os.listdir(folder)
    except OSError:
        return
    now = time.time()
    for n in names:
        path = os.path.join(folder, n)
        if not n.startswith(prefix) or path == but or not os.path.isdir(path):
            continue
        with contextlib.suppress(OSError):
            if keep_seconds and now - os.path.getmtime(path) < keep_seconds:
                continue
            _remove_tree(path)


# ── the download ──────────────────────────────────────────────────────────

_lock = threading.Lock()
_export: Dict[str, Any] = {}

#: told once a download is done being prepared (ready, failed or cancelled),
#: with its status: the Activity view keeps it in its history (#2769). set at
#: startup; it must return at once (the activity recorder queues the write)
on_export_finished: Optional[Callable[[Dict[str, Any]], None]] = None


def _tell_finished(st: Optional[Dict[str, Any]]) -> None:
    hook = on_export_finished
    if hook is None or not st:
        return
    try:
        hook({**st, "finished": time.time()})
    except Exception:  # noqa: BLE001 - history is a nicety, the download is not
        logger.debug("backup download finish hook failed", exc_info=True)


def _public_export() -> Optional[Dict[str, Any]]:
    if not _export:
        return None
    keys = ("id", "state", "stage", "done", "total", "error", "include_key", "size", "created", "note")
    return {k: _export.get(k) for k in keys}


def export_status() -> Optional[Dict[str, Any]]:
    with _lock:
        return _public_export()


def _drop_export() -> None:
    """the snapshots of the last download go (never a real database: they
    are copies in their own .bundle-export- folder)"""
    folder = _export.get("dir")
    _export.clear()
    if folder:
        _remove_tree(folder)


class _Cancelled(Exception):
    """the admin cancelled the download while it was being prepared"""


def discard_export() -> bool:
    """throw the download away. one still being prepared is asked to stop
    (#2589): it stops at its next step, removes its own copies and frees the
    backup lock. the live databases and the backups are never touched"""
    with _lock:
        if _export.get("state") in ("preparing", "cancelling"):
            _export.update(state="cancelling", cancel=True,
                           stage="Stopping once the database check that is running is done")
            return True
        had = bool(_export)
        _drop_export()
        return had


def start_export(include_key: bool, app_version: str) -> Dict[str, Any]:
    """snapshot every database into the data folder, in the background, for
    the zip to stream from"""
    with _lock:
        if _export.get("state") in ("preparing", "cancelling"):
            raise BundleError("A download is being prepared already.", 409, busy=True)
        _drop_export()
    _sweep(EXPORT_PREFIX, 0)
    dbs = [(role, path) for role, path in database_paths().items() if os.path.isfile(path)]
    if not any(role == "music" for role, _ in dbs):
        raise BundleError("There is no music database to back up.", 404)
    need = sum(_db_bytes(p) for _, p in dbs)
    short = dbi.room_for(os.path.join(data_dir(), "x"), need)
    if short:
        raise BundleError(short + " Nothing was made.", 507, no_space=True)
    if not dbi.backup_lock.acquire(blocking=False):
        raise BundleError("Another backup or restore is running. Try again when it finishes.", 409, busy=True)
    try:
        job_id = uuid.uuid4().hex[:12]
        folder = os.path.join(data_dir(), EXPORT_PREFIX + job_id)
        os.makedirs(folder)
        with _lock:
            _export.update(id=job_id, dir=folder, state="preparing", stage="Starting", done=0, total=need,
                           error=None, include_key=bool(include_key), size=need, files=[],
                           app_version=app_version, created=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        threading.Thread(target=_prepare, args=(job_id, folder, dbs, bool(include_key)),
                         name="backup-bundle-export", daemon=True).start()
    except BaseException:
        dbi.backup_lock.release()
        raise
    return export_status()


def _prepare(job_id: str, folder: str, dbs: List[Tuple[str, str]], include_key: bool) -> None:
    files: List[Dict[str, Any]] = []
    try:
        offset = 0
        for role, path in dbs:
            label = LABELS[role]
            snap = os.path.join(folder, f"{role}.db")
            size = _db_bytes(path)

            def report(stage, done, _total, label=label, base=offset):
                with _lock:
                    if _export.get("id") != job_id:
                        return
                    if _export.get("cancel"):
                        # raised in the copy's progress: safe_backup stops
                        # and removes its half-made file (#2589)
                        raise _Cancelled()
                    _export["stage"] = {"check": f"Checking the {label.lower()} database",
                                        "copy": f"Copying the {label.lower()} database",
                                        "verify": f"Checking the {label.lower()} copy",
                                        "transfer": f"Moving the {label.lower()} copy to the backup folder",
                                        "confirm": f"Reading the {label.lower()} copy back"}.get(stage, stage)
                    if stage == "copy" and done:
                        _export["done"] = base + done

            _stop_if_cancelled(job_id)
            try:
                dbi.safe_backup(path, snap, progress=report)
            except dbi.DBIntegrityError as e:
                raise BundleError(f"The {label.lower()} database failed its integrity check, so no "
                                  f"backup was made. Repair it first. ({e})", 409) from e
            offset += size
            files.append({"path": f"databases/{role}.db", "src": snap, "kind": "database", "name": role,
                          "file": os.path.basename(path), "schema_version": dbi.schema_version(snap)})
        for name, art in artwork_dirs().items():
            try:
                entries = sorted(os.listdir(art))
            except OSError:
                continue
            for n in entries:
                p = os.path.join(art, n)
                if _ART_NAME.match(n) and os.path.isfile(p) and not os.path.islink(p):
                    files.append({"path": f"artwork/{name}/{n}", "src": p, "kind": "artwork", "name": name})
        _stop_if_cancelled(job_id)
        saves, note = _pack_saves(job_id, folder, dict(dbs).get("games"))
        files += saves
        _stop_if_cancelled(job_id)
        music_snap = os.path.join(folder, "music.db")
        tokens = encrypted_values(music_snap) if os.path.isfile(music_snap) else []
        key = _read_key(key_path())
        with _lock:
            if _export.get("id") != job_id:
                return
            _export.update(state="ready", stage="Ready", done=_export.get("total"), files=files, note=note,
                           key=key if include_key else None, key_fingerprint=key_fingerprint(key),
                           encrypted_settings=len(tokens), key_needed=bool(tokens) and not (include_key and key),
                           size=sum(os.path.getsize(f["src"]) for f in files))
            ready = _public_export()
        _tell_finished(ready)
    except _Cancelled:
        # its own copies go, then it is gone: a new backup or download can start
        with _lock:
            mine = _export.get("id") == job_id
            before = _public_export() if mine else None
        _remove_tree(folder)
        if mine:
            with _lock:
                if _export.get("id") == job_id:
                    _export.clear()
            _tell_finished({**before, "state": "cancelled"} if before else None)
        logger.info("backup download cancelled while it was being prepared")
    except BundleError as e:
        _fail_export(job_id, str(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("backup download could not be prepared")
        _fail_export(job_id, f"The download could not be prepared: {e}")
    finally:
        dbi.backup_lock.release()


def _pack_saves(job_id: str, folder: str, games_db: Optional[str]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """the in-game saves in a zip of their own, and what to say when they
    aren't all in it: the databases are worth having without them. none at
    all is an empty zip, so a restore knows there were none"""
    if not games_db:
        return [], None
    with _lock:
        if _export.get("id") == job_id:
            _export["stage"] = "Packing the in-game saves"
    packed = os.path.join(folder, "games_saves.zip")
    try:
        made = companions.zip_game_saves(games_db, packed)
        if made is None:
            known = companions.known_game_saves(games_db)
            if known:
                raise OSError(f"none of the {known} the games side knows are in its saves folder")
            zipfile.ZipFile(packed, "w").close()
            made = {"files": 0, "skipped": []}
    except (OSError, zipfile.BadZipFile) as e:
        logger.warning("the in-game saves aren't in the backup download: %s", e)
        return [], f"The in-game saves aren't in it: {e}."
    left = made["skipped"]
    return ([{"path": SAVES_MEMBER, "src": packed, "kind": "saves", "name": "game_saves"}],
            f"Without {len(left)} in-game save{'s' if len(left) != 1 else ''} that couldn't be read: "
            f"{', '.join(left[:3])}{' and more' if len(left) > 3 else ''}." if left else None)


def _stop_if_cancelled(job_id: str) -> None:
    with _lock:
        if _export.get("id") == job_id and _export.get("cancel"):
            raise _Cancelled()


def _fail_export(job_id: str, message: str) -> None:
    # the snapshots go first, then the failure is said: whoever reads
    # "failed" finds nothing left behind
    with _lock:
        if _export.get("id") != job_id:
            return
        folder = _export.get("dir")
    if folder:
        _remove_tree(folder)
    failed = None
    with _lock:
        if _export.get("id") == job_id:
            _export.update(state="failed", error=message, files=[], dir=None)
            failed = _public_export()
    _tell_finished(failed)


class _Pipe:
    """a write-only file for zipfile: every write waits here for the response
    to take it. no seek, so zipfile writes a streaming zip"""

    def __init__(self) -> None:
        self.parts: List[bytes] = []
        self.pos = 0

    def write(self, b) -> int:
        self.parts.append(bytes(b))
        self.pos += len(b)
        return len(b)

    def tell(self) -> int:
        return self.pos

    def flush(self) -> None:
        return None

    def take(self) -> bytes:
        out = b"".join(self.parts)
        self.parts.clear()
        return out


def _zipinfo(path: str, when: datetime, compress: bool) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(path, date_time=when.timetuple()[:6])
    info.compress_type = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    # fast deflate: databases shrink a lot at level 1 and an 11 GB one isn't
    # held up by the cpu. the attribute was renamed in 3.13
    for attr in ("compress_level", "_compresslevel"):
        with contextlib.suppress(AttributeError):
            setattr(info, attr, 1 if compress else None)
    info.external_attr = 0o600 << 16
    return info


def readme_text(include_key: bool, key_needed: bool, created: str, app_version: str, note: str = "") -> str:
    lines = [
        "SoulSync backup",
        "",
        f"made {created} by SoulSync {app_version}",
        "",
        "everything SoulSync keeps that a rescan can't bring back: the music, video, player,",
        "audiobook and games databases, the in-game saves, profile pictures and playlist covers.",
        "put it back from Settings > System > Backups > Restore from a file.",
        "",
        *([note, ""] if note else []),
    ]
    if include_key:
        lines += ["the encryption key IS in this file. anyone who has it can read the logins and api",
                  "keys saved in Settings. keep it somewhere safe."]
    elif key_needed:
        lines += ["the encryption key is NOT in this file. the logins and api keys saved in Settings are",
                  "locked with it. restored on this same server they read fine. on another server, put",
                  "the key file there too (Settings > System > Backups > Download the key), or enter",
                  "them again."]
    else:
        lines += ["no logins or api keys are saved in Settings, so no key is needed."]
    return "\n".join(lines) + "\n"


def stream_export(job_id: str) -> Iterator[bytes]:
    """the zip, a piece at a time. the manifest goes last: its checksums are
    worked out while the files stream"""
    with _lock:
        if _export.get("id") != job_id or _export.get("state") != "ready":
            raise BundleError("That download isn't ready. Prepare it again.", 404)
        job = dict(_export)
    return _stream(job)


def _stream(job: Dict[str, Any]) -> Iterator[bytes]:
    # "sending" from the first byte: a browser that left before that never
    # started this, and the download stays ready for another try
    with _lock:
        if _export.get("id") == job["id"]:
            _export["state"] = "sending"
    finished = False
    try:
        created = job["created"]
        when = datetime.now()
        pipe = _Pipe()
        members: List[Dict[str, Any]] = []
        with zipfile.ZipFile(pipe, "w", allowZip64=True) as zf:
            zf.writestr(_zipinfo(README, when, True), readme_text(
                bool(job.get("key")), bool(job.get("key_needed")), created, job.get("app_version") or "",
                job.get("note") or ""))
            yield pipe.take()
            for f in job["files"]:
                digest, size = hashlib.sha256(), 0
                info = _zipinfo(f["path"], when, f["kind"] == "database")
                with open(f["src"], "rb") as src, zf.open(info, "w", force_zip64=True) as out:
                    while True:
                        chunk = src.read(READ_CHUNK)
                        if not chunk:
                            break
                        out.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                        data = pipe.take()
                        if data:
                            yield data
                entry = {"path": f["path"], "kind": f["kind"], "name": f["name"], "size": size,
                         "sha256": digest.hexdigest()}
                if f["kind"] == "database":
                    entry.update(file=f.get("file"), schema_version=f.get("schema_version"))
                members.append(entry)
                yield pipe.take()
            key = job.get("key")
            if key:
                zf.writestr(_zipinfo(KEY_MEMBER, when, False), key)
                members.append({"path": KEY_MEMBER, "kind": "key", "name": "key", "size": len(key),
                                "sha256": hashlib.sha256(key).hexdigest()})
            manifest = {
                "format": FORMAT,
                "format_version": FORMAT_VERSION if any(m["path"] in _SINCE_2 for m in members) else 1,
                "app_version": job.get("app_version"),
                "created": created,
                "artwork_sets": list(artwork_dirs().keys()),
                "key": {"included": bool(key), "fingerprint": job.get("key_fingerprint"),
                        "encrypted_settings": job.get("encrypted_settings", 0)},
                "members": members,
            }
            zf.writestr(_zipinfo(MANIFEST, when, True), json.dumps(manifest, indent=2))
        yield pipe.take()
        finished = True
    finally:
        with _lock:
            if _export.get("id") == job["id"]:
                if finished:
                    _drop_export()
                else:
                    # the browser went away: the snapshots stay for another try
                    _export["state"] = "ready"


def export_filename() -> str:
    return "soulsync-backup-%s.zip" % datetime.now().strftime("%Y%m%d-%H%M%S")


# ── the upload ────────────────────────────────────────────────────────────

_upload: Dict[str, Any] = {}


def _public_upload() -> Optional[Dict[str, Any]]:
    if not _upload:
        return None
    keys = ("id", "state", "size", "received", "filename", "stage", "done", "total", "error", "plan", "result")
    return {k: _upload.get(k) for k in keys}


def upload_status() -> Optional[Dict[str, Any]]:
    with _lock:
        return _public_upload()


def _drop_upload() -> None:
    folder = _upload.get("dir")
    _upload.clear()
    if folder:
        _remove_tree(folder)


def start_upload(size: Any, filename: Any) -> Dict[str, Any]:
    try:
        size = int(size)
    except (TypeError, ValueError):
        raise BundleError("The file's size is missing.") from None
    if size <= 0:
        raise BundleError("That file is empty.")
    with _lock:
        if _upload.get("state") in ("checking", "applying"):
            raise BundleError("A backup is being checked or put back. Try again when it finishes.", 409, busy=True)
        _drop_upload()
    # one upload at a time: any other upload folder is left from a restart
    _sweep(UPLOAD_PREFIX, 0)
    short = dbi.room_for(os.path.join(data_dir(), "x"), size)
    if short:
        raise BundleError(short + " Nothing was uploaded.", 507, no_space=True)
    upload_id = uuid.uuid4().hex[:12]
    folder = os.path.join(data_dir(), UPLOAD_PREFIX + upload_id)
    os.makedirs(folder)
    part = os.path.join(folder, "upload.part")
    open(part, "wb").close()
    with _lock:
        _upload.update(id=upload_id, dir=folder, part=part, size=size, received=0, state="uploading",
                       filename=os.path.basename(str(filename or ""))[:200], stage=None, done=0, total=0,
                       error=None, plan=None, result=None, writing=threading.Lock())
        out = _public_upload()
    out["chunk_size"] = UPLOAD_CHUNK
    return out


def _upload_for(upload_id: str) -> Dict[str, Any]:
    if not _upload or _upload.get("id") != upload_id:
        raise BundleError("That upload is gone. Start it again.", 404)
    return _upload


def write_chunk(upload_id: str, offset: Any, length: Any, read: Callable[[int], bytes]) -> Dict[str, Any]:
    """one piece of the upload, at the offset the server has. a piece sent
    twice, or out of order, is refused with where to carry on from"""
    with _lock:
        job = _upload_for(upload_id)
        if job["state"] != "uploading":
            raise BundleError("That upload is finished already.", 409)
        writing = job["writing"]
        received, size, part = job["received"], job["size"], job["part"]
    try:
        offset, length = int(offset), int(length)
    except (TypeError, ValueError):
        raise BundleError("A piece came without its offset or length.") from None
    if offset != received:
        raise BundleError("That piece is out of order.", 409, received=received)
    if length <= 0 or length > UPLOAD_CHUNK:
        raise BundleError("That piece is the wrong size.", 413)
    if received + length > size:
        raise BundleError("That is more than the file's size.", 400, received=received)
    if not writing.acquire(blocking=False):
        raise BundleError("A piece is being written already.", 409, received=received)
    try:
        got = 0
        with open(part, "r+b") as f:
            f.seek(offset)
            while got < length:
                data = read(min(READ_CHUNK, length - got))
                if not data:
                    break
                f.write(data)
                got += len(data)
            if got != length:
                # cut off on the way: what came of this piece is dropped
                f.truncate(offset)
                raise BundleError("That piece was cut off. Send it again.", 400, received=offset)
            f.truncate(offset + length)
        with _lock:
            if _upload.get("id") != upload_id:
                raise BundleError("That upload is gone. Start it again.", 404)
            _upload["received"] = offset + length
            if _upload["received"] == size:
                _upload["state"] = "uploaded"
            return _public_upload()
    finally:
        writing.release()


def discard_upload(upload_id: str) -> bool:
    with _lock:
        if not _upload or _upload.get("id") != upload_id:
            return False
        if _upload.get("state") in ("checking", "applying"):
            raise BundleError("It is being checked. Try again when that finishes.", 409, busy=True)
        _drop_upload()
        return True


def start_check(upload_id: str, app_version: str) -> Dict[str, Any]:
    with _lock:
        job = _upload_for(upload_id)
        if job["state"] != "uploaded":
            raise BundleError("The upload hasn't finished.", 409, received=job["received"])
        job.update(state="checking", stage="Reading the file", done=0, total=job["size"], error=None, plan=None)
        args = (upload_id, job["part"], job["dir"], app_version)
    threading.Thread(target=_check, args=args, name="backup-bundle-check", daemon=True).start()
    return upload_status()


def _progress(upload_id: str, stage: Optional[str] = None, done: Optional[int] = None,
              total: Optional[int] = None) -> None:
    with _lock:
        if _upload.get("id") != upload_id:
            return
        if stage is not None:
            _upload["stage"] = stage
        if done is not None:
            _upload["done"] = done
        if total is not None:
            _upload["total"] = total


def _check(upload_id: str, part: str, folder: str, app_version: str) -> None:
    try:
        plan = verify(part, folder, app_version, lambda **k: _progress(upload_id, **k))
        with _lock:
            if _upload.get("id") == upload_id:
                _upload.update(state="ready", stage="Checked", plan=plan)
    except BundleError as e:
        _refuse(upload_id, str(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("backup upload check failed")
        _refuse(upload_id, f"The file could not be checked: {e}. Nothing was changed.")


def _refuse(upload_id: str, message: str) -> None:
    """a refused upload is deleted (it is a copy the admin still has), and
    only then is it said to be refused"""
    with _lock:
        if _upload.get("id") != upload_id:
            return
        folder = _upload.get("dir")
    if folder:
        _remove_tree(folder)
    with _lock:
        if _upload.get("id") == upload_id:
            _upload.update(state="refused", error=message, plan=None, dir=None)


def _read_manifest(zf: zipfile.ZipFile) -> Dict[str, Any]:
    try:
        raw = zf.read(MANIFEST)
    except KeyError:
        raise BundleError("That zip isn't a SoulSync backup: it has no manifest. Nothing was changed.") from None
    try:
        manifest = json.loads(raw)
    except ValueError:
        raise BundleError("The backup's manifest can't be read. Nothing was changed.") from None
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise BundleError("That zip isn't a SoulSync backup. Nothing was changed.")
    try:
        version = int(manifest.get("format_version"))
    except (TypeError, ValueError):
        raise BundleError("The backup's manifest can't be read. Nothing was changed.") from None
    if version > FORMAT_VERSION:
        raise BundleError("That backup was made by a newer SoulSync. Update SoulSync first, then "
                          "restore it. Nothing was changed.", 409, newer=True)
    if not isinstance(manifest.get("members"), list):
        raise BundleError("The backup's manifest lists no files. Nothing was changed.")
    return manifest


def _members(zf: zipfile.ZipFile, manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """every file the manifest lists is in the zip, safe to unpack, the size
    it says; and the zip holds nothing the manifest doesn't list"""
    infos = {}
    for info in zf.infolist():
        if info.filename in infos:
            raise BundleError("The backup lists a file twice. Nothing was changed.")
        infos[info.filename] = info
    listed: Dict[str, Dict[str, Any]] = {}
    for m in manifest["members"]:
        path = m.get("path") if isinstance(m, dict) else None
        if not isinstance(path, str) or not _MEMBER.match(path) or path in listed:
            raise BundleError(f"The backup's manifest names a file it shouldn't ({path!r}). Nothing was changed.")
        if not isinstance(m.get("sha256"), str) or not isinstance(m.get("size"), int) or m["size"] < 0:
            raise BundleError(f"The manifest has no checksum for {path}. Nothing was changed.")
        info = infos.get(path)
        if info is None:
            raise BundleError(f"{path} is missing from the backup. Nothing was changed.")
        if info.file_size != m["size"]:
            raise BundleError(f"{path} isn't the size the manifest says. Nothing was changed.")
        listed[path] = m
    extra = sorted(set(infos) - set(listed) - {MANIFEST, README})
    if extra:
        raise BundleError(f"The backup holds files its manifest doesn't list ({extra[0]}). Nothing was changed.")
    return list(listed.values())


def verify(part: str, folder: str, app_version: str,
           progress: Callable[..., None] = lambda **_k: None) -> Dict[str, Any]:
    """check an uploaded file and unpack it beside itself. returns what a
    restore would change; raises BundleError (nothing changed) when it
    can't be restored"""
    with open(part, "rb") as f:
        head = f.read(16)
    if head == _SQLITE_MAGIC:
        return _verify_single(part, folder)
    if not zipfile.is_zipfile(part):
        raise BundleError("That file isn't a SoulSync backup: it is neither a backup zip nor a database. "
                          "Nothing was changed.")
    files = os.path.join(folder, "files")
    with zipfile.ZipFile(part) as zf:
        manifest = _read_manifest(zf)
        members = _members(zf, manifest)
        total = sum(m["size"] for m in members)
        # the zip stays until the restore is staged: the unpacked files need
        # room of their own
        short = dbi.room_for(os.path.join(folder, "x"), total)
        if short:
            raise BundleError(short + " Nothing was changed.", 507, no_space=True)
        progress(stage="Checking every file", done=0, total=total)
        done = 0
        for m in members:
            dest = os.path.join(files, *m["path"].split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            digest, size = hashlib.sha256(), 0
            with zf.open(m["path"]) as src, open(dest, "wb") as out:
                while True:
                    chunk = src.read(READ_CHUNK)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > m["size"]:
                        break
                    digest.update(chunk)
                    out.write(chunk)
                    done += len(chunk)
                    progress(done=done)
            if size != m["size"] or digest.hexdigest() != m["sha256"].lower():
                raise BundleError(f"{m['path']} doesn't match its checksum: the file was damaged on the way. "
                                  "Nothing was changed.", 409, checksum=True)

    targets = database_paths()
    databases = []
    for m in members:
        if not m["path"].startswith("databases/"):
            continue
        role = m["path"][len("databases/"):-len(".db")]
        staged = os.path.join(files, "databases", f"{role}.db")
        label = LABELS[role].lower()
        progress(stage=f"Checking the {label} database")
        try:
            answer = dbi.quick_check(staged)
        except dbi.DBIntegrityError as e:
            answer = str(e)
        if answer != "ok":
            raise BundleError(f"The {label} database in the backup failed its integrity check ({answer}). "
                              "Nothing was changed.", 409, corrupt=True)
        incoming = dbi.schema_version(staged)
        target = targets.get(role)
        if not target:
            raise BundleError(f"This install has no place for the {label} database. Nothing was changed.")
        ours = _live_schema(role, target)
        problem = _newer_schema(role, incoming, ours)
        if problem:
            raise BundleError(problem, 409, newer_schema=True)
        databases.append({"name": role, "label": LABELS[role], "target": os.path.abspath(target),
                          "incoming": {"size": m["size"], "schema_version": incoming},
                          "current": _current(target, ours)})

    key_member = next((m for m in members if m["path"] == KEY_MEMBER), None)
    bundled_key = _read_key(os.path.join(files, KEY_MEMBER)) if key_member else None
    has_music = any(d["name"] == "music" for d in databases)
    key = _key_answer(os.path.join(files, "databases", "music.db") if has_music else None, bundled_key)

    artwork = []
    sets = [s for s in (manifest.get("artwork_sets") or []) if s in ARTWORK_SETS]
    have = artwork_dirs()
    for name in sets:
        incoming = sum(1 for m in members if m["path"].startswith(f"artwork/{name}/"))
        current = _count_files(have[name])
        os.makedirs(os.path.join(files, "artwork", name), exist_ok=True)
        artwork.append({"name": name, "label": LABELS[name], "target": os.path.abspath(have[name]),
                        "incoming": incoming, "current": current})

    saves = None
    if any(m["path"] == SAVES_MEMBER for m in members):
        progress(stage="Checking the in-game saves")
        saves = _check_saves(files, databases)

    try:
        from core.video.backup_restore import pending_restore
        video_pending = any(d["name"] == "video" for d in databases) and pending_restore()
    except Exception:  # noqa: BLE001
        video_pending = False
    return {"kind": "bundle", "created": manifest.get("created"), "app_version": manifest.get("app_version"),
            "this_version": app_version, "databases": databases, "artwork": artwork, "saves": saves, "key": key,
            "video_restore_pending": video_pending, "size": total}


def _check_saves(files: str, databases: List[Dict[str, Any]]) -> Dict[str, Any]:
    """the in-game saves unpacked, and where they go: the saves folder picked
    in the backup's games settings when this server has it. else our own, and
    the pick goes, or the games would look for them where they aren't"""
    packed = os.path.join(files, *SAVES_MEMBER.split("/"))
    try:
        got = companions.unzip_game_saves(packed, os.path.join(files, SAVES_STAGED))
        os.remove(packed)
    except (ValueError, zipfile.BadZipFile, zlib.error) as e:
        raise BundleError(f"The in-game saves in the backup can't be read ({e}). Nothing was changed.", 409) from e
    except OSError as e:
        raise BundleError(f"The in-game saves couldn't be unpacked ({e}). Nothing was changed.", 507) from e
    notes = []
    games = next((d for d in databases if d["name"] == "games"), None)
    staged_db = os.path.join(files, "databases", "games.db")
    picked = companions.picked_saves_folder(staged_db if games else games_db_path())
    target = picked if picked and os.path.isdir(picked) else games_saves_dir()
    if games and picked and target != picked:
        companions.forget_saves_folder(staged_db)
        games["incoming"]["size"] = os.path.getsize(staged_db)
        notes.append(f"They go in {target}: the folder picked in the backup ({picked}) isn't on this server.")
    if got["skipped"]:
        notes.append(f"{len(got['skipped'])} can't be put on this system: {', '.join(got['skipped'][:3])}.")
    return {"name": "game_saves", "label": LABELS["game_saves"], "target": os.path.abspath(target),
            "picked": target == picked, "incoming": got["files"], "current": companions.count_game_saves(target),
            "note": " ".join(notes) or None}


def _current(target: str, schema: Optional[int]) -> Optional[Dict[str, Any]]:
    try:
        st = os.stat(target)
    except OSError:
        return None
    return {"size": _db_bytes(target), "schema_version": schema,
            "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds")}


def _count_files(folder: str) -> int:
    try:
        return sum(1 for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n)))
    except OSError:
        return 0


def _key_answer(music_db: Optional[str], bundled_key: Optional[bytes]) -> Dict[str, Any]:
    """what happens to the saved logins. a key in the backup that doesn't
    open its own logins means the file isn't whole: refused."""
    if music_db is None:
        return {"status": "no_music",
                "message": "The backup has no music database, so the saved logins and the key stay as they are."}
    tokens = encrypted_values(music_db)
    if bundled_key is not None:
        if tokens and not key_opens(bundled_key, tokens):
            raise BundleError("The key in this backup doesn't open the logins saved in it, so the file "
                              "isn't whole. Nothing was changed.", 409, key_mismatch=True)
        return {"status": "included", "replaces": True,
                "message": "The backup has its key. It replaces this server's key, and the saved logins "
                           "come back with it."}
    if not tokens:
        return {"status": "none", "message": "The backup has no saved logins, so no key is needed."}
    if key_opens(_read_key(key_path()), tokens):
        return {"status": "matches",
                "message": "This server's key opens the logins saved in the backup. They come back with it."}
    return {"status": "missing", "warn": True,
            "message": "The logins and API keys saved in this backup were locked with a key this server "
                       "doesn't have. They will need entering again in Settings, or restore a backup "
                       "made with the key included."}


def _verify_single(part: str, folder: str) -> Dict[str, Any]:
    """one database file on its own (a backup downloaded from the list)"""
    try:
        answer = dbi.quick_check(part)
    except dbi.DBIntegrityError as e:
        answer = str(e)
    if answer != "ok":
        raise BundleError(f"That database failed its integrity check ({answer}). Nothing was changed.",
                          409, corrupt=True)
    conn = sqlite3.connect(f"file:{part}?mode=ro", uri=True, timeout=10)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        conn.close()
    if "lib2_artists" in tables or {"tracks", "metadata"} <= tables:
        role = "music"
    elif {"movies", "video_settings"} <= tables:
        role = "video"
    else:
        raise BundleError("That database isn't a music or video database. The player, audiobook and games "
                          "databases come back with a full backup. Nothing was changed.")
    target = database_paths()[role]
    incoming = dbi.schema_version(part)
    ours = _live_schema(role, target)
    problem = _newer_schema(role, incoming, ours)
    if problem:
        raise BundleError(problem, 409, newer_schema=True)
    plan = {"kind": "single", "name": role, "label": LABELS[role],
            "databases": [{"name": role, "label": LABELS[role], "target": os.path.abspath(target),
                           "incoming": {"size": os.path.getsize(part), "schema_version": incoming},
                           "current": _current(target, ours)}],
            "artwork": [], "size": os.path.getsize(part),
            "hot": role == "music"}
    if role == "music":
        plan["key"] = _key_answer(part, None)
    return plan


def apply(upload_id: str) -> Dict[str, Any]:
    """stage a checked upload. a full backup is swapped in at the next start;
    a single database goes in as a backup of its own, for the caller to
    restore the way that database already is (``single``)"""
    with _lock:
        job = _upload_for(upload_id)
        if job["state"] != "ready" or not job.get("plan"):
            raise BundleError("Check the file first.", 409)
        job["state"] = "applying"
        plan, folder, part = job["plan"], job["dir"], job["part"]
    try:
        result = _apply_single(plan, part) if plan["kind"] == "single" else _stage(plan, folder)
    except BundleError as e:
        with _lock:
            if _upload.get("id") == upload_id:
                _upload["state"] = "ready"
        raise e
    except Exception as e:
        with _lock:
            if _upload.get("id") == upload_id:
                _upload["state"] = "ready"
        logger.exception("restore could not be staged")
        raise BundleError(f"The restore could not be staged ({e}). Nothing was changed.", 500) from e
    with _lock:
        if _upload.get("id") == upload_id:
            _drop_upload()
    return result


def _apply_single(plan: Dict[str, Any], part: str) -> Dict[str, Any]:
    role = plan["name"]
    target = database_paths()[role]
    name = f"{os.path.basename(target)}.backup_{boot.stamp()}"
    dest = os.path.join(os.path.dirname(os.path.abspath(target)), name)
    if os.path.exists(dest):
        raise BundleError("A backup was made this very second. Try again.", 409, busy=True)
    try:
        os.replace(part, dest)
    except OSError:
        shutil.move(part, dest)
    logger.warning("uploaded %s database added to its backups as %s", role, name)
    return {"single": role, "backup": name}


def _stage(plan: Dict[str, Any], folder: str) -> Dict[str, Any]:
    files = os.path.join(folder, "files")
    items: List[Dict[str, Any]] = []
    for d in plan["databases"]:
        items.append({"kind": "database", "name": d["name"], "staged": f"databases/{d['name']}.db",
                      "target": d["target"], "size": d["incoming"]["size"]})
    for a in plan["artwork"]:
        items.append({"kind": "artwork", "name": a["name"], "staged": f"artwork/{a['name']}",
                      "target": a["target"]})
    if plan.get("saves"):
        items.append({"kind": "saves", "name": "game_saves", "staged": SAVES_STAGED,
                      "target": plan["saves"]["target"], "must_exist": plan["saves"]["picked"]})
    # the key only travels with the music database whose logins it opens:
    # swapping it alone would lock this server out of its own
    if plan["key"].get("status") == "included":
        items.append({"kind": "key", "name": "key", "staged": KEY_MEMBER, "target": os.path.abspath(key_path())})
    staged = boot.staged_dir()
    if os.path.lexists(staged):
        # an earlier staged restore is replaced by this one (it is a copy)
        _remove_tree(staged)
    restore = {"format_version": FORMAT_VERSION, "created": plan.get("created"),
               "app_version": plan.get("app_version"),
               "staged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "items": items,
               "summary": {"databases": [d["label"] for d in plan["databases"]],
                           "artwork": [a["label"] for a in plan["artwork"]],
                           "saves": bool(plan.get("saves")),
                           "key": plan["key"].get("status")}}
    tmp = os.path.join(files, boot.PLAN + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(restore, f, indent=2)
    # restore.json is the last thing to appear: the start only acts on a
    # staged folder that has it
    os.replace(tmp, os.path.join(files, boot.PLAN))
    os.replace(files, staged)
    cancelled_video = False
    if any(d["name"] == "video" for d in plan["databases"]):
        try:
            from core.video.backup_restore import cancel_restore
            cancelled_video = cancel_restore()
        except Exception:  # noqa: BLE001
            logger.debug("no video restore to cancel", exc_info=True)
    logger.warning("full restore STAGED from the backup made %s; applies at the next start", plan.get("created"))
    return {"staged": True, "restart_needed": True, "cancelled_video_restore": cancelled_video}


# ── what is staged, and what the last start did ───────────────────────────

def staged_status() -> Optional[Dict[str, Any]]:
    plan = boot.read_plan()
    if plan is None:
        return None
    return {"created": plan.get("created"), "app_version": plan.get("app_version"),
            "staged_at": plan.get("staged_at"), "summary": plan.get("summary") or {}}


def cancel_staged() -> bool:
    staged = boot.staged_dir()
    if not os.path.lexists(staged):
        return False
    _remove_tree(staged)
    return not os.path.lexists(staged)


def last_restore() -> Optional[Dict[str, Any]]:
    return boot.read_result()


def status() -> Dict[str, Any]:
    return {"export": export_status(), "upload": upload_status(), "staged": staged_status(),
            "last_restore": last_restore(), "key_file": os.path.isfile(key_path()),
            "chunk_size": UPLOAD_CHUNK}


def _reset_for_tests() -> None:
    with _lock:
        _drop_export()
        _drop_upload()


__all__ = ["BundleError", "start_export", "stream_export", "export_status", "discard_export",
           "start_upload", "write_chunk", "start_check", "apply", "discard_upload", "verify",
           "staged_status", "cancel_staged", "last_restore", "status", "export_filename"]

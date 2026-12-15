"""Video recycle bin — deletes move to trash instead of unlinking (Radarr-style).

Every path that destroys a user's media file (upgrade-replace, YouTube
retention, dismissed imports — and future watched-cleanup / duplicate deletes)
routes through :func:`discard`. With ``recycle_deletes`` on (the default) the
file moves into an ``ss_recycle`` folder — the video sibling of the music
side's ``ss_quarantine`` convention — named ``<YYYYMMDD_HHMMSS>_<original>``.

Entries older than ``recycle_keep_days`` are purged by the daily "Empty Recycle
Bin" automation, plus opportunistically on each discard. the automation is the
one that matters: the opportunistic pass only fires when something ELSE gets
deleted, so on a quiet library nothing ever expired. age is read off the name
stamp, never mtime, because moving a file keeps its original mtime.

Trash location: ``recycle_path`` when set; otherwise ``<library root>/ss_recycle``
for whichever configured library root (movies/tv/youtube) contains the file.
A file under NO known root falls back to a permanent delete (logged) — refusing
to delete would silently wedge retention/cleanup semantics and fill the disk.

A deleted TITLE goes in as one folder entry (:func:`discard_folder`), so the
bin's purge, listing, restore and delete all take folder entries too.

Failure discipline: if the trash move itself fails, the file is LEFT IN PLACE
and ``{"ok": False}`` comes back — callers keep their existing "couldn't
delete → retry later / non-fatal" behaviour. discard never half-deletes.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("video.recycle")

# hidden, so plex / jellyfin / navidrome skip it on their own, with an ignore
# file each inside for the ones that don't skip dot folders (#2526). the old
# visible "ss_recycle" was scanned as a show called "Ss Recycle".
TRASH_DIRNAME = ".ss_recycle"
LEGACY_TRASH_DIRNAME = "ss_recycle"
# what each media server reads to leave a folder alone
_IGNORE_FILES = {
    ".plexignore": "*\n",
    ".ignore": "",
    ".ndignore": "",
}
# soulsync's own folders inside a library: never a title, an episode or a file
# to count (the video bins, the music quarantine and staging)
SOULSYNC_FOLDER_NAMES = frozenset({
    ".ss_recycle", "ss_recycle", "ss_quarantine", ".ss_quarantine",
    ".soulsync_atomic_staging", ".deleted",
})
_SEP = re.compile(r"[\\/]+")


def in_soulsync_folder(path: Optional[str]) -> bool:
    """True when ``path`` lies inside one of soulsync's own folders (a bin,
    quarantine, staging), whatever the separator."""
    if not path:
        return False
    parts = _SEP.split(str(path))
    return any(p.lower() in SOULSYNC_FOLDER_NAMES for p in parts[:-1])


def _paths_of(d: Dict[str, Any], out: list) -> None:
    for f in d.get("files") or []:
        p = (f.get("relative_path") or f.get("path")) if isinstance(f, dict) else f
        if p:
            out.append(str(p))
    one = d.get("file")
    if isinstance(one, dict):
        p = one.get("relative_path") or one.get("path")
        if p:
            out.append(str(p))
    elif isinstance(one, str) and one:
        out.append(one)


# what a media server calls one of those folders when it makes a title of it:
# plex reads "ss_recycle" as "ss recycle" (#2643)
_FOLDER_TITLES = frozenset({"ssrecycle", "ssquarantine", "soulsyncatomicstaging"})
_TITLE_NOISE = re.compile(r"[\s._\-]+")


def is_soulsync_folder_title(title: Any) -> bool:
    """a title that is only the name of one of soulsync's own folders, however
    the server spelled it. no film or show is called that"""
    return _TITLE_NOISE.sub("", str(title or "").lower()) in _FOLDER_TITLES


def item_in_soulsync_folder(item: Dict[str, Any]) -> bool:
    """A scanned movie, or a show with its episodes, whose every file sits in
    one of soulsync's own folders: a recycled title a media server indexed.
    An item with no files is judged by its folder, if it has one, and a title
    that is the bin's own name is one whatever its files say (#2643)."""
    if is_soulsync_folder_title(item.get("title")):
        return True
    paths: list = []
    _paths_of(item, paths)
    for season in item.get("seasons") or []:
        for ep in season.get("episodes") or []:
            _paths_of(ep, paths)
    if paths:
        return all(in_soulsync_folder(p) for p in paths)
    folder = item.get("folder") or item.get("path") or item.get("location")
    return bool(folder) and in_soulsync_folder(str(folder).rstrip("/\\") + "/x")


def _file_path(f) -> str:
    if isinstance(f, dict):
        return str(f.get("relative_path") or f.get("path") or "")
    return str(f or "")


def _without_bin_files(d: Dict[str, Any]) -> tuple:
    """(copy of ``d`` without its files in soulsync folders, had files, has files left)"""
    out = dict(d)
    had = False
    if isinstance(d.get("files"), list) and d["files"]:
        had = True
        out["files"] = [f for f in d["files"] if not in_soulsync_folder(_file_path(f))]
    one = d.get("file")
    if one:
        had = True
        if in_soulsync_folder(_file_path(one)):
            out["file"] = None
    left = bool(out.get("files")) or bool(out.get("file"))
    return out, had, left


def strip_soulsync_files(item: Dict[str, Any]) -> Dict[str, Any]:
    """A scanned movie or show without the copies that sit in soulsync's own
    folders (#2526): a kept title the server also found in the recycle bin
    keeps its real file only, and an episode whose only file is in the bin is
    left out, so the bin copy never becomes the library's file. An item with
    nothing in our folders comes back as it was."""
    out, _had, _left = _without_bin_files(item)
    seasons = item.get("seasons")
    if isinstance(seasons, list):
        new_seasons = []
        for season in seasons:
            eps = season.get("episodes") if isinstance(season, dict) else None
            if not isinstance(eps, list):
                new_seasons.append(season)
                continue
            kept = []
            for ep in eps:
                if not isinstance(ep, dict):
                    kept.append(ep)
                    continue
                clean, had, left = _without_bin_files(ep)
                if had and not left:
                    continue          # its only copy is in the bin: not an episode we have
                kept.append(clean)
            new_seasons.append(dict(season, episodes=kept))
        out["seasons"] = new_seasons
    return out


def write_ignore_files(trash: str) -> None:
    """the ignore files that keep media servers out of the bin. best effort:
    a read-only bin still works as a bin."""
    for name, body in _IGNORE_FILES.items():
        target = os.path.join(trash, name)
        if os.path.exists(target):
            continue
        try:
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(body)
        except OSError:
            logger.debug("recycle: could not write %s", target, exc_info=True)

def _library_roots(db) -> list:
    """the folders a recycled file can have a trash folder in: the library
    folders, and every mapped server drive. without the drives, a file on one
    (found through the drive map) sat under no root and was deleted for good."""
    from core.video import drive_map
    from core.video.library_roots import library_roots
    roots = list(library_roots(db))
    for entry in drive_map.load(db):
        if entry["local"] not in roots:
            roots.append(entry["local"])
    return roots


def _root_for(path: str, roots) -> Optional[str]:
    """The configured library root that contains ``path`` (deepest wins)."""
    ap = os.path.abspath(path)
    best = None
    for r in roots:
        ar = os.path.abspath(r)
        try:
            if os.path.commonpath([ap, ar]) == ar:
                if best is None or len(ar) > len(best):
                    best = ar
        except ValueError:   # different drives (Windows) → not an ancestor
            continue
    return best


def trash_dir_for(path: str, settings: Dict[str, Any], db) -> Optional[str]:
    """Where ``path`` would be recycled to, or None (→ permanent delete)."""
    override = str((settings or {}).get("recycle_path") or "").strip()
    if override:
        return override
    root = _root_for(path, _library_roots(db))
    return os.path.join(root, TRASH_DIRNAME) if root else None


def discard(path: str, settings: Dict[str, Any], db, *, reason: str = "") -> Dict[str, Any]:
    """Delete-or-recycle one file per the organization settings.

    Returns ``{"ok": bool, "recycled": bool, "trash_path": str|None}``.
    ``ok`` False = the file is still where it was (caller retries later)."""
    if not path or not os.path.exists(path):
        return {"ok": True, "recycled": False, "trash_path": None}   # already gone = done
    if not (settings or {}).get("recycle_deletes", True):
        return _unlink(path)
    trash = trash_dir_for(path, settings, db)
    if not trash:
        logger.warning("recycle: %s is under no configured library root — deleting permanently", path)
        return _unlink(path)
    return _move_to_trash(path, trash, settings, db, reason)


def _move_to_trash(path: str, trash: str, settings: Dict[str, Any], db, reason: str) -> Dict[str, Any]:
    """move a file or folder into ``trash`` as a stamped entry and record
    where it came from. a failed move leaves it where it was."""
    try:
        os.makedirs(trash, exist_ok=True)
        if os.path.basename(os.path.normpath(trash)) in (TRASH_DIRNAME, LEGACY_TRASH_DIRNAME):
            write_ignore_files(trash)
        stamp = datetime.fromtimestamp(time.time()).strftime("%Y%m%d_%H%M%S")
        dest = os.path.join(trash, f"{stamp}_{os.path.basename(path)}")
        n = 2
        while os.path.exists(dest):   # same second, same name → suffix like quarantine
            dest = os.path.join(trash, f"{stamp}_({n})_{os.path.basename(path)}")
            n += 1
        shutil.move(path, dest)
        _manifest_record(trash, os.path.basename(dest), path, reason)
        logger.info("recycled %s -> %s%s", path, dest, f" ({reason})" if reason else "")
    except OSError:
        logger.exception("recycle: could not move %s to trash — leaving it in place", path)
        return {"ok": False, "recycled": False, "trash_path": None}
    try:
        purge_old(settings, db, roots_hint=[trash])
    except Exception:   # noqa: BLE001 - the purge is housekeeping, never a failure
        logger.exception("recycle: purge pass failed")
    return {"ok": True, "recycled": True, "trash_path": dest}


def discard_folder(path: str, settings: Dict[str, Any], db, *, reason: str = "") -> Dict[str, Any]:
    """Delete-or-recycle a whole folder (a deleted title's own folder) as ONE
    bin entry, so restoring the title is one step, not one per file.

    Stricter than :func:`discard`: a folder under no library root, a library
    root itself, or a folder the trash lives inside is refused and left in
    place -- a folder is never deleted for good just because there was
    nowhere to recycle it. With recycling turned off it IS deleted for good,
    the same as every other delete under that setting.

    Returns ``{"ok", "recycled", "trash_path"}`` plus ``error`` when refused."""
    if not path or not os.path.lexists(path):
        return {"ok": True, "recycled": False, "trash_path": None}   # already gone = done
    if os.path.islink(path) or not os.path.isdir(path):
        return {"ok": False, "recycled": False, "trash_path": None, "error": "not a folder"}
    ap = os.path.abspath(path)
    roots = [os.path.abspath(r) for r in _library_roots(db)]
    if ap in roots or not _root_for(ap, roots):
        return {"ok": False, "recycled": False, "trash_path": None,
                "error": "not a title folder inside a library folder"}
    if not (settings or {}).get("recycle_deletes", True):
        try:
            shutil.rmtree(ap)
            return {"ok": True, "recycled": False, "trash_path": None}
        except OSError:
            logger.exception("recycle: permanent delete failed for folder %s", ap)
            return {"ok": False, "recycled": False, "trash_path": None,
                    "error": "couldn't delete the folder"}
    trash = trash_dir_for(ap, settings, db)
    if not trash:
        return {"ok": False, "recycled": False, "trash_path": None,
                "error": "no recycle bin for this folder"}
    at = os.path.abspath(trash)
    try:
        inside = os.path.commonpath([at, ap]) == ap
    except ValueError:   # different drives (Windows) → not inside
        inside = False
    if inside:
        return {"ok": False, "recycled": False, "trash_path": None,
                "error": "the recycle bin sits inside this folder"}
    return _move_to_trash(ap, at, settings, db, reason)


def _entry_size(fp: str) -> int:
    """bytes held by one bin entry: a file, or everything under a folder."""
    if os.path.islink(fp) or os.path.isfile(fp):
        return os.path.getsize(fp) if os.path.isfile(fp) else 0
    total = 0
    for base, _dirs, files in os.walk(fp):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(base, name))
            except OSError:
                continue
    return total


def _remove_entry(fp: str) -> None:
    """permanently remove one bin entry. a folder (a recycled title) goes
    whole; a link is removed, never followed."""
    if os.path.isdir(fp) and not os.path.islink(fp):
        shutil.rmtree(fp)
    else:
        os.remove(fp)


def _is_entry(fp: str) -> bool:
    """a bin entry: any file, or a folder discard_folder put there (it carries
    the stamp). an unstamped folder is someone else's -- recycle_path can
    point at a folder that holds other things -- and is never listed, purged
    or deleted as an entry."""
    if os.path.basename(fp) in _IGNORE_FILES:
        return False
    if os.path.isfile(fp) or os.path.islink(fp):
        return True
    return os.path.isdir(fp) and _stamp_epoch(os.path.basename(fp)) is not None


def _unlink(path: str) -> Dict[str, Any]:
    try:
        os.remove(path)
        return {"ok": True, "recycled": False, "trash_path": None}
    except OSError:
        logger.exception("recycle: permanent delete failed for %s", path)
        return {"ok": False, "recycled": False, "trash_path": None}


# entries are named "<YYYYMMDD_HHMMSS>_<original>" (plus "(n)_" on a same-second
# collision). that stamp is the only honest record of when a file was recycled.
_STAMP_RE = re.compile(r"^(\d{8})_(\d{6})_")


def _stamp_epoch(name: str):
    m = _STAMP_RE.match(str(name or ""))
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").timestamp()
    except ValueError:
        return None


def entry_age_seconds(name: str, now=None):
    """How long ago this entry was recycled, or None if it isn't ours.

    Age comes from the name stamp, NOT mtime. shutil.move keeps the original
    file's mtime, so a movie from 2019 lands in the bin already older than any
    keep window and the next purge deletes it on the spot. that gave the
    recycle bin a zero second undo window for exactly the files people most
    want back. no stamp means something else put the file there, so leave it
    alone.
    """
    t = _stamp_epoch(name)
    if t is None:
        return None
    return max(0.0, (time.time() if now is None else now) - t)


def purge_old(settings: Dict[str, Any], db, roots_hint=None) -> int:
    """Unlink trash entries older than ``recycle_keep_days``. Returns the count."""
    return purge_old_detailed(settings, db, roots_hint)[0]


def purge_old_detailed(settings: Dict[str, Any], db, roots_hint=None):
    """Same sweep, as ``(count, bytes_freed)``. The bytes are what anyone
    emptying a bin actually wants to see."""
    keep_days = int((settings or {}).get("recycle_keep_days") or 7)
    now = time.time()
    dirs = list(roots_hint or [])
    if not dirs:
        override = str((settings or {}).get("recycle_path") or "").strip()
        dirs = [override] if override else trash_dirs(settings, db)
    removed = 0
    freed = 0
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        dropped = []
        for name in os.listdir(d):
            fp = os.path.join(d, name)
            # only ever touch entries discard() wrote (they carry the stamp
            # prefix). someone can point recycle_path at a folder that holds
            # other stuff, and this used to delete by mtime alone.
            age = entry_age_seconds(name, now=now)
            if age is None or age < keep_days * 86400:
                continue
            try:
                # a folder entry is a whole deleted title (discard_folder)
                if _is_entry(fp):
                    size = _entry_size(fp)
                    _remove_entry(fp)
                    removed += 1
                    freed += size
                    dropped.append(name)
            except OSError:   # noqa: PERF203 - per-file resilience
                logger.exception("recycle purge: could not remove %s", fp)
        # the manifest row outlives the file it describes unless we say
        # otherwise, so an install that purges for years grows a sidecar full
        # of entries for files that are long gone
        if dropped:
            data = _manifest_read(d)
            if any(name in data for name in dropped):
                for name in dropped:
                    data.pop(name, None)
                _manifest_write(d, data)
    if removed:
        logger.info("recycle purge: removed %d expired file(s), freed %.1f GB",
                    removed, freed / 1024 ** 3)
    return removed, freed


# ── the browsable bin (Aug 27) ───────────────────────────────────────────────
# music's deleted-files manager taught this: without a manifest the bin knows
# WHEN but not WHERE FROM, and restore is impossible. discard() records the
# original path in a per-trash-dir sidecar; entries older than the manifest
# list with original_path None and restore into _restored/ for a rescan.

_MANIFEST = ".soulsync_recycle.json"
_COLLISION_RE = re.compile(r"^(\d{8})_(\d{6})_(\(\d+\)_)?")


def _manifest_read(trash: str) -> Dict[str, Any]:
    try:
        with open(os.path.join(trash, _MANIFEST), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _manifest_write(trash: str, data: Dict[str, Any]) -> None:
    tmp = os.path.join(trash, _MANIFEST + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
        os.replace(tmp, os.path.join(trash, _MANIFEST))
    except OSError:
        logger.exception("recycle: could not write manifest in %s", trash)


def _manifest_record(trash: str, name: str, original: str, reason: str) -> None:
    data = _manifest_read(trash)
    data[name] = {
        "original_path": original,
        "reason": reason or "",
        "deleted_at": datetime.now().isoformat(timespec="seconds"),
    }
    _manifest_write(trash, data)


def _manifest_drop(trash: str, name: str) -> None:
    data = _manifest_read(trash)
    if name in data:
        del data[name]
        _manifest_write(trash, data)


def trash_dirs(settings: Dict[str, Any], db) -> list:
    """Every trash dir the current config can produce (override or per-root),
    plus any old visible ``ss_recycle`` still holding entries."""
    override = str((settings or {}).get("recycle_path") or "").strip()
    if override:
        return [override]
    roots = _library_roots(db)
    migrate_legacy_bins(roots)
    out = [os.path.join(r, TRASH_DIRNAME) for r in roots]
    out += [os.path.join(r, LEGACY_TRASH_DIRNAME) for r in roots
            if os.path.isdir(os.path.join(r, LEGACY_TRASH_DIRNAME))]
    return out


_MIGRATED: set = set()
_MIGRATE_LOCK = threading.Lock()


def _clash_name(name: str, n: int) -> str:
    """an entry's name when the hidden bin already holds one by it: the stamp
    stays first, so its age and the purge window still read off the name
    (the same shape _move_to_trash gives a same-second clash)"""
    m = _STAMP_RE.match(name)
    if m:
        return f"{m.group(1)}_{m.group(2)}_({n})_{name[m.end():]}"
    stamp = datetime.fromtimestamp(time.time()).strftime("%Y%m%d_%H%M%S")
    return f"{stamp}_({n})_{name}"


def migrate_legacy_bins(roots) -> int:
    """Move each library root's old visible ``ss_recycle`` into the hidden
    ``.ss_recycle`` (#2526). One rename when the new bin doesn't exist yet
    (same drive, nothing copied); otherwise entry by entry with the manifest
    carried over. Nothing is ever deleted: an entry that can't move stays
    where it is and is still listed. Returns how many entries moved.

    One at a time: two requests listing the bin at once would otherwise both
    try to move the same folder."""
    with _MIGRATE_LOCK:
        return _migrate_legacy_bins(roots)


def _migrate_legacy_bins(roots) -> int:
    moved = 0
    for root in roots or []:
        old = os.path.join(root, LEGACY_TRASH_DIRNAME)
        key = os.path.abspath(old)
        # checked again under the lock: another caller may have just moved it
        if key in _MIGRATED or not os.path.isdir(old) or os.path.islink(old):
            continue
        new = os.path.join(root, TRASH_DIRNAME)
        try:
            if not os.path.lexists(new):
                os.rename(old, new)
                write_ignore_files(new)
                logger.info("recycle: moved %s to %s (#2526)", old, new)
                _MIGRATED.add(key)
                continue
            os.makedirs(new, exist_ok=True)
            write_ignore_files(new)
            old_manifest = _manifest_read(old)
            new_manifest = _manifest_read(new)
            for name in os.listdir(old):
                if name == _MANIFEST or name.endswith(".tmp") or name in _IGNORE_FILES:
                    continue
                src = os.path.join(old, name)
                dest_name = name
                n = 2
                while os.path.lexists(os.path.join(new, dest_name)):
                    dest_name = _clash_name(name, n)
                    n += 1
                try:
                    shutil.move(src, os.path.join(new, dest_name))
                except OSError:
                    logger.warning("recycle: could not move %s into %s", src, new, exc_info=True)
                    continue
                if name in old_manifest:
                    new_manifest[dest_name] = old_manifest.pop(name)
                moved += 1
            _manifest_write(new, new_manifest)
            if old_manifest:
                _manifest_write(old, old_manifest)
            leftovers = [n for n in os.listdir(old) if n not in (_MANIFEST,) and n not in _IGNORE_FILES]
            if not leftovers:
                shutil.rmtree(old, ignore_errors=True)
                _MIGRATED.add(key)
        except OSError:
            logger.warning("recycle: could not move the old bin %s", old, exc_info=True)
    return moved


def list_entries(settings: Dict[str, Any], db) -> list:
    """Browsable bin contents across every configured trash dir, newest first."""
    items = []
    for trash in trash_dirs(settings, db):
        if not trash or not os.path.isdir(trash):
            continue
        manifest = _manifest_read(trash)
        for name in os.listdir(trash):
            if name == _MANIFEST or name.endswith(".tmp"):
                continue
            fp = os.path.join(trash, name)
            if not _is_entry(fp):
                continue
            meta = manifest.get(name) or {}
            try:
                size = _entry_size(fp)
            except OSError:
                size = 0
            items.append({
                "name": name,
                "trash_dir": trash,
                "is_folder": os.path.isdir(fp) and not os.path.islink(fp),
                "original_path": meta.get("original_path"),
                "reason": meta.get("reason") or "",
                "deleted_at": meta.get("deleted_at"),
                "age_seconds": entry_age_seconds(name),
                "size": size,
            })
    items.sort(key=lambda e: ((e.get("deleted_at") or ""), -(e.get("age_seconds") or 0)),
               reverse=True)
    return items


def _checked_entry(trash_dir: str, name: str, settings: Dict[str, Any], db) -> Optional[str]:
    """Validate a client-supplied (trash_dir, name) pair against the LIVE
    config. A dir that isn't currently a trash dir, or a name that isn't a
    bare basename, is a traversal attempt and returns None."""
    if not name or os.path.basename(name) != name or name == _MANIFEST:
        return None
    known = {os.path.abspath(d) for d in trash_dirs(settings, db) if d}
    trash_abs = os.path.abspath(str(trash_dir or ""))
    if trash_abs not in known:
        return None
    fp = os.path.join(trash_abs, name)
    return fp if _is_entry(fp) else None


def restore_entry(trash_dir: str, name: str, settings: Dict[str, Any], db) -> Dict[str, Any]:
    """Put one bin entry back. Manifested entries return to their exact
    original path; legacy ones (origin unrecorded) land in _restored/ next to
    the trash dir so a scan can pick them up."""
    fp = _checked_entry(trash_dir, name, settings, db)
    if not fp:
        return {"success": False, "error": "No such bin entry."}
    trash_abs = os.path.dirname(fp)
    meta = _manifest_read(trash_abs).get(name) or {}
    dest = meta.get("original_path")
    if not dest:
        base = _COLLISION_RE.sub("", name) or name
        parent = os.path.dirname(trash_abs) \
            if os.path.basename(trash_abs) in (TRASH_DIRNAME, LEGACY_TRASH_DIRNAME) else trash_abs
        dest = os.path.join(parent, "_restored", base)
    if os.path.exists(dest):
        return {"success": False, "error": f"A file already exists at {dest}"}
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.move(fp, dest)
    except OSError as exc:
        logger.exception("recycle restore failed for %s", fp)
        return {"success": False, "error": str(exc)}
    _manifest_drop(trash_abs, name)
    logger.info("recycle: restored %s -> %s", fp, dest)
    return {"success": True, "restored_to": dest}


def purge_entry(trash_dir: str, name: str, settings: Dict[str, Any], db) -> Dict[str, Any]:
    """Permanently delete one bin entry."""
    fp = _checked_entry(trash_dir, name, settings, db)
    if not fp:
        return {"success": False, "error": "No such bin entry."}
    try:
        _remove_entry(fp)
    except OSError as exc:
        logger.exception("recycle purge failed for %s", fp)
        return {"success": False, "error": str(exc)}
    _manifest_drop(os.path.dirname(fp), name)
    return {"success": True}


def discarder(db, settings: Dict[str, Any]) -> Callable[[str], Dict[str, Any]]:
    """A bound ``discard(path)`` for injection into pure pipelines (the importer's
    upgrade-replace, retention's delete seam)."""
    def _discard(path: str, *, reason: str = "") -> Dict[str, Any]:
        return discard(path, settings, db, reason=reason)
    return _discard

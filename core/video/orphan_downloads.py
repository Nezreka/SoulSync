"""Orphaned downloads (#2502, Cleanuparr parity): what sits in a torrent
client's download folders that no torrent in that client claims any more.

A torrent removed from the client without its data, a grab cancelled half
way, a client wiped and set up again: the files stay in its download
folder for good, and nobody else ever cleans them up.

- **where:** every download folder a configured torrent client reports for
  its torrents (each one's save path, as SoulSync reaches it), only the
  entries right inside it
- **orphaned:** no torrent in that client is that file or folder, it hasn't
  changed in ``older_than_days``, it isn't SoulSync's own recycle folder, a
  download SoulSync is still working on, or on the ignore list
- **the action:** recycled, never deleted: moved into ``.soulsync_recycle``
  inside that download folder, where the recycle bin's retention clears it.
  ``put_back`` returns one to where it was.

A client that can't be asked, or doesn't report where its torrents live,
is skipped whole: a folder is never judged on a partial picture. Nothing
happens on its own: ``find`` is the preview, ``recycle`` takes only what a
fresh look still finds, and the scheduled job is off until switched on.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Callable, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("video.orphan_downloads")

TRASH_DIRNAME = ".soulsync_recycle"
RECORD_KEY = "orphan_downloads_recycled"
# every recycle folder this ever made, for the daily recycle bin purge: the
# bin only knows the library roots, so without this these never emptied
DIRS_KEY = "orphan_downloads_trash_dirs"
MAX_RECORD = 300
DEFAULT_DAYS = 14


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def _client_views(list_clients: Optional[Callable] = None) -> List[Dict[str, Any]]:
    """[{client_id, torrents: [TorrentStatus]}] for every client that answered"""
    from core.torrent_clients import get_adapter_for_client, list_configured_clients
    from core.video.client_grab import _run
    out = []
    for c in (list_clients or list_configured_clients)():
        cid = c.get("id")
        try:
            adapter = get_adapter_for_client(cid)
            if adapter is None or not adapter.is_configured():
                continue
            torrents = _run(adapter.get_all())
        except Exception:   # noqa: BLE001 - a client that can't be asked is skipped whole
            logger.info("orphaned downloads: client %s can't be asked, its folders are skipped", cid)
            continue
        if torrents is None:
            continue
        out.append({"client_id": cid, "torrents": list(torrents)})
    return out


def find(db, *, older_than_days: int = DEFAULT_DAYS, now: Optional[float] = None,
         views: Optional[List[Dict[str, Any]]] = None,
         resolve: Optional[Callable[[str, Any], Optional[str]]] = None) -> Dict[str, Any]:
    """the preview: {items: [{path, name, size_bytes, age_days, folder}],
    folders, skipped}. touches nothing"""
    from core.video import download_ignore
    now = time.time() if now is None else float(now)
    views = _client_views() if views is None else views
    if resolve is None:
        from core.video.client_download import _resolve_path

        def resolve(path, client_id):
            return _resolve_path(path, source="torrent", client_id=client_id)
    ignore = download_ignore.load(db)
    busy, busy_names = _active(db)
    items, folders, skipped = [], {}, []
    for view in views:
        # every torrent's name and content, per local download folder
        claimed: Dict[str, set] = {}
        for t in view["torrents"]:
            save = getattr(t, "save_path", None)
            if not save:
                continue
            local = resolve(save, view["client_id"])
            if not local or not os.path.isdir(local):
                continue
            key = _norm(local)
            names = claimed.setdefault(key, set())
            names.add(str(getattr(t, "name", "") or "").casefold())
            content = getattr(t, "content_path", None)
            if content:
                names.add(os.path.basename(str(content).rstrip("/\\")).casefold())
            for f in getattr(t, "files", None) or []:
                names.add(str(f).replace("\\", "/").split("/")[0].casefold())
            folders[key] = local
        for key, names in claimed.items():
            folder = folders[key]
            try:
                entries = os.listdir(folder)
            except OSError:
                skipped.append(folder)
                continue
            for name in entries:
                if name == TRASH_DIRNAME or name.startswith(".") or name.casefold() in names \
                        or name.casefold() in busy_names:
                    continue
                path = os.path.join(folder, name)
                if _norm(path) in busy or any(b.startswith(_norm(path) + os.sep) for b in busy):
                    continue
                if download_ignore.matches(ignore, names=(name,)):
                    continue
                age = (now - _mtime(path)) / 86400
                if age < older_than_days:
                    continue
                items.append({"path": path, "name": name, "folder": folder,
                              "size_bytes": _size(path), "age_days": int(age)})
    items.sort(key=lambda x: -x["size_bytes"])
    return {"items": items, "folders": sorted(folders.values()), "skipped": skipped,
            "older_than_days": older_than_days}


def _mtime(path: str) -> float:
    """the newest change anywhere in it: a folder still being written to is young"""
    newest = 0.0
    try:
        newest = os.path.getmtime(path)
        if os.path.isdir(path):
            for root, _dirs, files in os.walk(path):
                for f in files:
                    try:
                        newest = max(newest, os.path.getmtime(os.path.join(root, f)))
                    except OSError:
                        continue
    except OSError:
        return time.time()
    return newest


def _size(path: str) -> int:
    if os.path.isfile(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                continue
    return total


def _active(db) -> tuple:
    """(paths, names) of the downloads SoulSync is still working on: never
    taken, even when their torrent isn't in the client's list right now"""
    paths, names = set(), set()
    try:
        for d in db.get_active_video_downloads():
            for k in ("dest_path", "src_path", "target_dir"):
                if d.get(k):
                    paths.add(_norm(d[k]))
            for k in ("release_title", "filename"):
                if d.get(k):
                    names.add(os.path.basename(str(d[k]).replace("\\", "/")).casefold())
    except Exception:   # noqa: BLE001
        pass
    return paths, names


def recycle(db, paths: List[str], *, older_than_days: int = DEFAULT_DAYS,
            now: Optional[float] = None, views: Optional[List[Dict[str, Any]]] = None,
            resolve: Optional[Callable] = None) -> Dict[str, Any]:
    """move the given entries into their folder's recycle folder, only those
    a fresh look still finds orphaned. {moved, size_bytes, skipped, errors}"""
    from core.video import organization
    from core.video import recycle as bin_
    fresh = {_norm(i["path"]): i for i in find(db, older_than_days=older_than_days, now=now,
                                                views=views, resolve=resolve)["items"]}
    settings = organization.load(db)
    moved, size, skipped, errors, record = 0, 0, [], [], _record(db)
    for p in paths or []:
        item = fresh.get(_norm(p))
        if not item:
            skipped.append(p)
            continue
        trash = os.path.join(item["folder"], TRASH_DIRNAME)
        _remember_dir(db, trash)
        got = bin_._move_to_trash(item["path"], trash, settings, db, "orphaned download")
        if got.get("ok"):
            moved += 1
            size += item["size_bytes"]
            record.insert(0, {"trash_path": got["trash_path"], "original": item["path"],
                              "at": time.time(), "size_bytes": item["size_bytes"]})
            logger.info("orphaned downloads: recycled %s", item["path"])
        else:
            errors.append(item["name"])
    db.set_setting(RECORD_KEY, json.dumps(record[:MAX_RECORD]))
    return {"moved": moved, "size_bytes": size, "skipped": skipped, "errors": errors}


def trash_dirs(db) -> List[str]:
    """the recycle folders this made, for the recycle bin's daily purge"""
    try:
        got = json.loads(db.get_setting(DIRS_KEY) or "[]")
        return [str(d) for d in got if d]
    except (TypeError, ValueError):
        return []


def _remember_dir(db, trash: str) -> None:
    known = trash_dirs(db)
    if trash not in known:
        db.set_setting(DIRS_KEY, json.dumps((known + [trash])[-100:]))


def _record(db) -> List[Dict[str, Any]]:
    try:
        got = json.loads(db.get_setting(RECORD_KEY) or "[]")
        return [r for r in got if isinstance(r, dict) and r.get("trash_path")]
    except (TypeError, ValueError):
        return []


def recycled(db) -> List[Dict[str, Any]]:
    """what was recycled and is still in its recycle folder"""
    return [r for r in _record(db) if os.path.exists(r["trash_path"])]


def put_back(db, trash_path: str) -> Dict[str, Any]:
    """return one recycled entry to where it was"""
    import shutil
    rec = next((r for r in _record(db) if r["trash_path"] == trash_path), None)
    if not rec or not os.path.exists(trash_path):
        return {"success": False, "error": "It isn't in the recycle folder any more."}
    if os.path.exists(rec["original"]):
        return {"success": False, "error": "Something is already at %s." % rec["original"]}
    try:
        shutil.move(trash_path, rec["original"])
    except OSError as e:
        return {"success": False, "error": str(e)}
    db.set_setting(RECORD_KEY, json.dumps([r for r in _record(db) if r["trash_path"] != trash_path]))
    return {"success": True, "restored_to": rec["original"]}


__all__ = ["find", "recycle", "recycled", "put_back", "trash_dirs", "TRASH_DIRNAME", "DEFAULT_DAYS"]

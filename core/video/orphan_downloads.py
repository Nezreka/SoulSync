"""Orphaned downloads (#2502, Cleanuparr parity): what sits in your torrent
clients' download folders that none of your clients claims any more.

A torrent removed from the client without its data, a grab cancelled half
way, a client wiped and set up again: the files stay in its download
folder for good, and nobody else ever cleans them up.

- **where:** every folder a torrent of any configured client is saved in (as
  SoulSync reaches it), only the entries right inside it
- **claimed:** every client's torrents are pooled per folder, so two clients
  sharing a folder never take each other's files. A torrent claims its name,
  the top-level names of its files, and the same names with an incomplete
  suffix (``.!qB``, ``.part``...)
- **never taken:** an entry that is or holds a folder some client uses (its
  default, temp or incomplete folder, a category or label folder, any
  torrent's own folder), another app's folder (the Soulseek, usenet and
  music download folders, the libraries), SoulSync's own recycle folder, a
  download SoulSync is still working on, or anything on the ignore list
- **orphaned:** none of that, and unchanged for ``older_than_days``
- **the action:** recycled, never deleted: moved into ``.soulsync_recycle``
  inside that download folder, which the daily recycle bin pass empties.
  ``put_back`` returns one to where it was.

Nothing is judged on half a picture: when any client can't say what it has
(or doesn't support saying), or any torrent's folder can't be reached, the
whole pass finds nothing and says why. ``find`` is the preview, ``recycle``
takes only what a fresh look still finds, and the scheduled job is off until
switched on.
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
# what clients add to a file while it downloads
INCOMPLETE_SUFFIXES = (".!qb", ".part", ".!ut", ".aria2", ".incomplete", ".partial")
# other apps' folders that may share a download folder (config keys). the
# YouTube staging folder sits inside the Soulseek download folder
OTHER_APP_KEYS = ("soulseek.download_path", "soulseek.transfer_path", "lidarr_download.download_path",
                  "usenet_client.completed_path", "download_source.usenet_download_path",
                  "import.staging_path", "playlists.materialize_path", "audiobooks.download_path",
                  "podcasts.download_path")
# what the card calls each one ("Not checked: X is shared with Soulseek")
APP_LABELS = {"soulseek.download_path": "Soulseek", "soulseek.transfer_path": "your music library",
              "lidarr_download.download_path": "Lidarr downloads", "usenet_client.completed_path": "usenet",
              "download_source.usenet_download_path": "usenet", "import.staging_path": "music import staging",
              "playlists.materialize_path": "playlist files", "audiobooks.download_path": "audiobooks",
              "podcasts.download_path": "podcasts"}


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def _client_views(list_clients: Optional[Callable] = None) -> List[Dict[str, Any]]:
    """[{client_id, name, inventory}] for every configured client. inventory
    is None when the client can't be asked or can't say what it has"""
    from core.torrent_clients import get_adapter_for_client, list_configured_clients
    out = []
    for c in (list_clients or list_configured_clients)():
        cid = c.get("id")
        # a client never set up (the default entry with no address) has no
        # torrents to hide; one with an address but missing the rest does
        if not str(c.get("url") or "").strip():
            continue
        inv = None
        try:
            adapter = get_adapter_for_client(cid)
            # a client set up but missing its address or login can't be
            # asked either: its torrents could be anywhere, so it stops the pass
            take = getattr(adapter, "inventory", None) if adapter is not None and adapter.is_configured() else None
            inv = take() if callable(take) else None
        except Exception:   # noqa: BLE001 - a client that can't be asked stops the pass
            logger.info("orphaned downloads: client %s can't be asked", cid)
        out.append({"client_id": cid, "name": c.get("name") or cid, "inventory": inv})
    return out


def _other_app_paths(db) -> List[str]:
    """folders other apps and the libraries use, as absolute paths: never
    taken, and never scanned (a torrent saved straight into one shares it with
    files that aren't any torrent's)"""
    out: List[Any] = []
    try:
        from core.settings import config_manager
        out += [(config_manager.get(k), APP_LABELS.get(k, "another app")) for k in OTHER_APP_KEYS]
    except Exception:   # noqa: BLE001
        pass
    try:
        from core.video import recycle
        out += [(p, "a video library") for p in recycle._library_roots(db)]
    except Exception:   # noqa: BLE001
        pass
    try:
        from core.video.library_roots import home_paths
        out += [(p, "home videos") for p in home_paths(db)]
        out.append((db.get_setting("import_folder_path"), "the video import folder"))
    except Exception:   # noqa: BLE001
        pass
    # a relative path (soulseek.download_path defaults to ./downloads) is
    # where the app runs, as everything else reads it
    return [(os.path.abspath(str(p)), label) for p, label in out if p and str(p).strip()]


def _app_paths(db) -> Dict[str, str]:
    """normalized path -> what it is. tolerates plain paths"""
    got = {}
    for item in _other_app_paths(db):
        path, label = item if isinstance(item, tuple) else (item, "another app")
        got.setdefault(_norm(path), label)
    return got


def _strict_resolve(path, client_id):
    from core.downloads.routing import resolve_completed_path_strict
    return resolve_completed_path_strict(path, source="torrent", client_id=client_id)


def _base_name(name: str) -> str:
    """the name without what a client adds while downloading"""
    low = name.casefold()
    changed = True
    while changed:
        changed = False
        for suf in INCOMPLETE_SUFFIXES:
            if low.endswith(suf) and len(low) > len(suf):
                low, changed = low[: -len(suf)], True
    return low


def find(db, *, older_than_days: int = DEFAULT_DAYS, now: Optional[float] = None,
         views: Optional[List[Dict[str, Any]]] = None,
         resolve: Optional[Callable[[str, Any], Optional[str]]] = None) -> Dict[str, Any]:
    """the preview: {items: [{path, name, size_bytes, age_days, folder}],
    folders, skipped, blocked}. touches nothing"""
    from core.video import download_ignore
    now = time.time() if now is None else float(now)
    views = _client_views() if views is None else views
    resolve = resolve or _strict_resolve
    out: Dict[str, Any] = {"items": [], "folders": [], "skipped": [], "blocked": None,
                           "older_than_days": older_than_days}

    # every client has to say what it has, or nothing is judged
    down = [str(v.get("name") or v.get("client_id")) for v in views if v.get("inventory") is None]
    if down:
        out["blocked"] = "%s can't be asked what it has, so nothing was judged." % ", ".join(down)
        return out

    apps = _app_paths(db)
    protected = set(apps)
    claimed: Dict[str, set] = {}
    folders: Dict[str, str] = {}
    finished: Dict[str, List[Dict[str, Any]]] = {}
    for view in views:
        cid, inv = view.get("client_id"), view["inventory"]
        for p in inv.get("paths") or []:
            protected.add(_norm(p))
            local = resolve(p, cid)
            if local:
                protected.add(_norm(local))
        for t in inv.get("torrents") or []:
            save = t.get("save_path")
            if not save:
                out["blocked"] = ("%s has a torrent (%s) that doesn't say where it's saved, so nothing was "
                                  "judged." % (view.get("name") or cid,
                                               t.get("name") or next(iter(t.get("names") or []), "?")))
                return out
            local = resolve(save, cid)
            if not local or not os.path.isdir(local):
                out["blocked"] = ("A torrent's folder (%s) can't be reached, so nothing was judged: its "
                                  "files could be in any of them. If SoulSync sees it under another path, "
                                  "set that client's completed path, or add a remote path mapping in "
                                  "Settings > Downloads." % save)
                return out
            key = _norm(local)
            folders[key] = local
            protected.add(key)
            if t.get("complete"):
                finished.setdefault(key, []).append(t)
            claimed.setdefault(key, set()).update(str(n).casefold() for n in t.get("names") or [] if n)
            for extra in t.get("paths") or []:
                protected.add(_norm(extra))
                got = resolve(extra, cid)
                if got:
                    protected.add(_norm(got))

    ignore = download_ignore.load(db)
    busy, busy_names = _active(db)
    guarded = protected | busy
    listings: Dict[str, List[str]] = {}
    for key in claimed:
        try:
            listings[key] = os.listdir(folders[key])
        except OSError:
            out["skipped"].append(folders[key])
    # a finished torrent's files must be in the folder its path was read as:
    # if one isn't, that reading is wrong and nothing in it can be judged
    for key, done in finished.items():
        if key not in listings:
            continue
        # an entry still carrying a download suffix counts under its own name
        present = {n.casefold() for n in listings[key]} | {_base_name(n) for n in listings[key]}
        for t in done:
            if t.get("missing"):
                out.setdefault("missing", []).append(t.get("name") or next(iter(t.get("names") or []), "?"))
                continue
            if not ({str(n).casefold() for n in t.get("names") or []} & present):
                label = t.get("name") or next(iter(t.get("names") or []), "A torrent")
                out["blocked"] = ("%s is finished but isn't in %s, so that folder can't be what its client "
                                  "sees. nothing was judged. If its files are gone, remove it from the client."
                                  % (label, folders[key]))
                out["items"] = []
                return out
    for key, names in claimed.items():
        folder = folders[key]
        if key not in listings:
            continue
        # a download folder that is, or sits in, another app's folder or a
        # library is shared with files no torrent will ever claim: not scanned
        owner = next((label for a, label in apps.items() if key == a or key.startswith(a + os.sep)), None)
        if owner:
            out["shared"] = sorted(set(out.get("shared", [])) | {folder})
            out.setdefault("shared_with", {})[folder] = owner
            continue
        entries = listings[key]
        for name in entries:
            low = name.casefold()
            if name == TRASH_DIRNAME or name.startswith(".") or low in names or _base_name(name) in names \
                    or low in busy_names:
                continue
            path = os.path.join(folder, name)
            here = _norm(path)
            # is, or holds, a folder some client or app uses, or a live download
            if any(p == here or p.startswith(here + os.sep) for p in guarded):
                continue
            if download_ignore.matches(ignore, names=(name,)):
                continue
            age = (now - _mtime(path)) / 86400
            if age < older_than_days:
                continue
            out["items"].append({"path": path, "name": name, "folder": folder,
                                 "size_bytes": _size(path), "age_days": int(age)})
    out["items"].sort(key=lambda x: -x["size_bytes"])
    out["folders"] = sorted(folders.values())
    return out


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
        conn = db._get_connection()
        try:
            # a download waiting for a manual import is still SoulSync's
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM video_downloads WHERE status IN "
                "('queued', 'downloading', 'importing', 'searching', 'import_failed')").fetchall()]
        finally:
            conn.close()
        for d in rows:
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

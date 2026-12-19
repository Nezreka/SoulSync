""""I have this" for a file SoulSync hasn't indexed (#2793).

Two ways from a title's page to a file you already have:

* **locate** registers a file that already sits in one of your video library
  folders as this title (or this episode), where it is. Nothing on disk is
  renamed, moved or copied: the library row is written by the same writer a
  finished download uses (``library_ingest.ingest_landed``), so a later media
  server scan takes the row over instead of listing it twice.
* **import** takes a finished file from the import folder or a download
  folder and runs it through the download importer as this title: naming
  template, upgrade rules (a copy that isn't better than the one you have is
  refused, never written over), subtitles and history, exactly as a download.
  The original is kept by default (hardlinked where the disk allows, else
  copied); moving it is an explicit choice.

Browsing is limited to those folders: a path outside them, or one that
escapes them through ``..`` or a link, is refused. ``preview`` reads only;
``register`` and ``start_import`` are the writes.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("video.locate_file")

KINDS = ("movie", "show")
TRANSFERS = ("keep", "move")
#: entries one folder listing shows
MAX_ENTRIES = 500

#: shared download folders (app config) a manual import may take a file from
_DOWNLOAD_KEYS = ("soulseek.download_path", "usenet_client.completed_path",
                  "download_source.usenet_download_path")


class LocateError(ValueError):
    """a request that can't be done, in words for the person"""


def _real(path: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(str(path))))


def _inside(path: str, root: str) -> bool:
    real, base = _real(path), _real(root)
    try:
        return os.path.commonpath([real, base]) == base
    except ValueError:
        return False


def _dedupe(paths) -> List[str]:
    out, seen = [], set()
    for p in paths:
        p = str(p or "").strip()
        if not p:
            continue
        key = _real(p)
        if key not in seen:
            seen.add(key)
            out.append(os.path.abspath(p))
    return out


def library_folders(db, kind: str) -> List[str]:
    """the video library folders a title of this kind can sit in"""
    from core.video.library_roots import library_roots
    return _dedupe(library_roots(db, "movie" if kind == "movie" else "episode"))


def import_sources(db, config=None) -> List[str]:
    """where a manual import may take a file from: the video import folder
    and the shared download folders"""
    out = [db.get_setting("import_folder_path")]
    try:
        if config is None:
            from core.settings import config_manager as config
        out += [config.get(k) for k in _DOWNLOAD_KEYS]
    except Exception:   # noqa: BLE001 - no app config: the import folder alone
        logger.debug("download folders unavailable for manual import", exc_info=True)
    return _dedupe(out)


def roots_for(db, kind: str, purpose: str, config=None) -> List[str]:
    if kind not in KINDS:
        raise LocateError("kind must be movie or show")
    if purpose == "locate":
        return library_folders(db, kind)
    if purpose == "import":
        return import_sources(db, config)
    raise LocateError("purpose must be locate or import")


def _root_of(path: str, roots: List[str]) -> Optional[str]:
    hits = [r for r in roots if _inside(path, r)]
    return max(hits, key=lambda r: len(_real(r))) if hits else None


def _is_video(name: str) -> bool:
    from core.video.importer import VIDEO_EXTS
    return os.path.splitext(str(name))[1].lower() in VIDEO_EXTS


def browse(db, kind: str, purpose: str, path: str = "", config=None) -> Dict[str, Any]:
    """the folders and video files in ``path``; with no path, the roots"""
    roots = roots_for(db, kind, purpose, config)
    if not path:
        return {"path": "", "parent": None, "roots": roots,
                "dirs": [{"name": r, "path": r, "reachable": os.path.isdir(r)} for r in roots],
                "files": [], "truncated": False}
    root = _root_of(path, roots)
    if root is None:
        raise LocateError("That folder isn't one SoulSync may look in.")
    if not os.path.isdir(path):
        raise LocateError("SoulSync can't reach that folder. On Docker, check the folder is mounted "
                          "into the container under the same path.")
    dirs, files = [], []
    try:
        with os.scandir(path) as it:
            for entry in it:
                if entry.name.startswith("."):
                    continue
                try:
                    if entry.is_dir():
                        dirs.append({"name": entry.name, "path": entry.path})
                    elif entry.is_file() and _is_video(entry.name):
                        files.append({"name": entry.name, "path": entry.path,
                                      "size": entry.stat().st_size})
                except OSError:
                    continue
    except OSError as e:
        raise LocateError("SoulSync can't read that folder (%s)." % (e.strerror or e)) from e
    dirs.sort(key=lambda d: d["name"].lower())
    files.sort(key=lambda f: f["name"].lower())
    total = len(dirs) + len(files)
    parent = os.path.dirname(os.path.abspath(path))
    at_root = _real(path) == _real(root)
    return {"path": os.path.abspath(path), "parent": None if at_root else parent,
            "roots": roots, "dirs": dirs[:MAX_ENTRIES],
            "files": files[:max(0, MAX_ENTRIES - len(dirs))], "truncated": total > MAX_ENTRIES}


def _checked_file(db, kind: str, purpose: str, path: str, config=None) -> str:
    if not isinstance(path, str) or not path.strip() or "\x00" in path:
        raise LocateError("Pick a file first.")
    roots = roots_for(db, kind, purpose, config)
    if not roots:
        raise LocateError("Set up a video library folder first (Settings > Folders > Video)."
                          if purpose == "locate" else
                          "Set up the video import folder first (Import page > Import folder).")
    if _root_of(path, roots) is None:
        raise LocateError("That file isn't in one of your video library folders."
                          if purpose == "locate" else
                          "That file isn't in the import folder or a download folder.")
    if not _is_video(path):
        raise LocateError("That isn't a video file.")
    if not os.path.isfile(path):
        raise LocateError("SoulSync can't see that file. On Docker, check its folder is mounted "
                          "into the container.")
    return os.path.abspath(path)


def _int(v) -> Optional[int]:
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _identity(kind: str, body: Dict[str, Any]) -> Dict[str, Any]:
    tmdb_id = _int(body.get("tmdb_id"))
    if not tmdb_id:
        raise LocateError("This title has no TMDB id to file the copy under.")
    ident = {"kind": kind, "tmdb_id": tmdb_id, "title": str(body.get("title") or "").strip() or None,
             "year": _int(body.get("year")), "poster_url": body.get("poster_url") or None,
             "season": None, "episode": None}
    if kind == "show":
        ident["season"], ident["episode"] = _int(body.get("season")), _int(body.get("episode"))
        if ident["season"] is None or ident["episode"] is None:
            raise LocateError("Pick the season and episode.")
    return ident


def _same_file_owner(conn, path: str) -> Optional[Dict[str, Any]]:
    """the title a stored file at this path already belongs to (the same name
    and size counts: a media server spells the folder its own way)"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    name = os.path.basename(path).lower()
    key = _real(path)
    for r in conn.execute(
            "SELECT f.relative_path, f.movie_id, f.episode_id, m.title AS movie_title, m.tmdb_id AS movie_tmdb, "
            "s.title AS show_title, s.tmdb_id AS show_tmdb, e.season_number, e.episode_number "
            "FROM media_files f LEFT JOIN movies m ON m.id = f.movie_id "
            "LEFT JOIN episodes e ON e.id = f.episode_id LEFT JOIN shows s ON s.id = e.show_id "
            "WHERE f.size_bytes = ?", (size,)):
        stored = str(r["relative_path"] or "")
        if _real(stored) != key and os.path.basename(stored.replace("\\", "/")).lower() != name:
            continue
        if r["movie_id"] is not None:
            return {"kind": "movie", "title": r["movie_title"], "tmdb_id": r["movie_tmdb"],
                    "path": stored}
        if r["episode_id"] is not None:
            return {"kind": "show", "title": r["show_title"], "tmdb_id": r["show_tmdb"],
                    "season": r["season_number"], "episode": r["episode_number"], "path": stored}
    return None


def _copies(conn, ident: Dict[str, Any]) -> List[Dict[str, Any]]:
    """the copies of this title (or episode) the library already has"""
    if ident["kind"] == "movie":
        rows = conn.execute(
            "SELECT f.relative_path, f.size_bytes, f.resolution, f.quality FROM media_files f "
            "JOIN movies m ON m.id = f.movie_id WHERE m.tmdb_id = ?", (ident["tmdb_id"],))
    else:
        rows = conn.execute(
            "SELECT f.relative_path, f.size_bytes, f.resolution, f.quality FROM media_files f "
            "JOIN episodes e ON e.id = f.episode_id JOIN shows s ON s.id = e.show_id "
            "WHERE s.tmdb_id = ? AND e.season_number = ? AND e.episode_number = ?",
            (ident["tmdb_id"], ident["season"], ident["episode"]))
    return [{"path": r["relative_path"], "size": r["size_bytes"],
             "quality": r["quality"] or r["resolution"]} for r in rows]


def _same(owner: Optional[Dict[str, Any]], ident: Dict[str, Any]) -> bool:
    if not owner or str(owner.get("tmdb_id") or "") != str(ident["tmdb_id"]):
        return False
    if ident["kind"] == "movie":
        return owner["kind"] == "movie"
    return owner["kind"] == "show" and owner.get("season") == ident["season"] \
        and owner.get("episode") == ident["episode"]


def _owner_label(owner: Dict[str, Any]) -> str:
    label = owner.get("title") or "another title"
    if owner.get("kind") == "show" and owner.get("season") is not None:
        label += " S%02dE%02d" % (int(owner["season"]), int(owner.get("episode") or 0))
    return label


def _guess(path: str) -> Dict[str, Any]:
    from core.video.import_folder import guess
    g = guess({"name": os.path.basename(path), "path": path, "is_dir": False,
               "files": [{"path": path, "size_bytes": 0}]})
    return {"season": g.get("season"), "episode": g.get("episode"), "title": g.get("title"),
            "year": g.get("year")}


def _facts(path: str) -> Dict[str, Any]:
    from core.video.library_ingest import file_facts
    f = file_facts(path, {})
    return {"size": f.get("size_bytes"), "quality": f.get("quality") or f.get("resolution"),
            "resolution": f.get("resolution"), "source": f.get("release_source"),
            "codec": f.get("video_codec")}


def _dl(ident: Dict[str, Any], path: str, *, transfer: Optional[str] = None,
        target_dir: Optional[str] = None) -> Dict[str, Any]:
    """the download-shaped row the importer and the library writer read"""
    ctx = {"scope": "movie" if ident["kind"] == "movie" else "episode",
           "title": ident.get("title"), "year": ident.get("year"), "picked_by_user": True,
           "via": "manual_import"}
    if ident["kind"] == "show":
        ctx.update({"season": ident["season"], "episode": ident["episode"]})
    if transfer:
        ctx["transfer"] = transfer
    return {"kind": ident["kind"], "title": ident.get("title"), "year": ident.get("year"),
            "media_id": str(ident["tmdb_id"]), "media_source": "tmdb", "source": "import",
            "poster_url": ident.get("poster_url"), "release_title": os.path.basename(path),
            "filename": os.path.basename(path), "target_dir": target_dir,
            "search_ctx": json.dumps(ctx)}


def _target_dir(db, ident: Dict[str, Any], library: Optional[str]) -> str:
    if library:
        if _root_of(library, library_folders(db, ident["kind"])) is None:
            raise LocateError("That isn't one of your video library folders.")
        return os.path.abspath(library)
    from core.video.import_folder import _default_target_for
    return _default_target_for(db, ident["kind"], {"media_id": ident["tmdb_id"],
                                                   "media_source": "tmdb",
                                                   "title": ident.get("title")})


def _import_plan(db, ident: Dict[str, Any], path: str, target_dir: str) -> Dict[str, Any]:
    """where the importer would put the file, read only"""
    from core.video import download_monitor as mon
    from core.video import organization
    from core.video.importer import real_fs
    try:
        settings = organization.load(db)
    except Exception:   # noqa: BLE001
        settings = organization.default_settings()
    _dl_row, plan, _probe = mon.plan_for(db, {**_dl(ident, path, target_dir=target_dir), "id": None},
                                         path, settings=settings, prober=None, fs=real_fs())
    out = {"action": plan.get("action"), "reason": plan.get("reason"),
           "dest": (plan.get("dest") or {}).get("path"), "replaces": plan.get("replace_path"),
           "transfer_default": settings.get("transfer_mode") or "copy"}
    return out


def preview(db, body: Dict[str, Any], config=None) -> Dict[str, Any]:
    """what locate or import would do with this file, read only"""
    kind = str(body.get("kind") or "")
    purpose = str(body.get("purpose") or "locate")
    path = _checked_file(db, kind, purpose, body.get("path"), config)
    guess = _guess(path)
    out: Dict[str, Any] = {"path": path, "file": _facts(path), "guess": guess,
                           "copies": [], "owner": None, "warnings": [], "blocked": None}
    try:
        ident = _identity(kind, {**body, "season": body.get("season", guess.get("season")),
                                 "episode": body.get("episode", guess.get("episode"))})
    except LocateError as e:
        out["blocked"] = str(e)
        return out
    out["season"], out["episode"] = ident["season"], ident["episode"]
    conn = db._get_connection()
    try:
        owner = _same_file_owner(conn, path)
        out["copies"] = _copies(conn, ident)
    finally:
        conn.close()
    from core.video.import_folder import busy
    if busy(path):
        out["blocked"] = "That file is being imported right now."
    elif owner and _same(owner, ident):
        out["blocked"] = "That file is already in your library as this title."
    elif owner:
        out["owner"] = owner
        out["blocked"] = ("That file is already in your library as %s. Open that title and use "
                          "Files and match to change it." % _owner_label(owner))
    if purpose == "import" and not out["blocked"]:
        try:
            out["plan"] = _import_plan(db, ident, path, _target_dir(db, ident, body.get("library")))
        except LocateError as e:
            out["blocked"] = str(e)
        except Exception:   # noqa: BLE001 - a preview that can't plan still shows the file
            logger.exception("manual import preview failed for %s", path)
            out["warnings"].append("SoulSync couldn't work out the final name ahead of time.")
        else:
            if out["plan"]["action"] == "reject":
                out["blocked"] = out["plan"].get("reason") or "The importer wouldn't take this file."
            elif out["plan"]["action"] == "upgrade" and out["plan"].get("replaces"):
                out["warnings"].append("This replaces the copy you have (it goes to the recycle "
                                       "folder): %s" % out["plan"]["replaces"])
    if purpose == "locate" and out["copies"] and not out["blocked"]:
        out["warnings"].append("You already have %d cop%s of this. The file is added beside %s, "
                               "nothing is replaced." % (len(out["copies"]),
                                                         "y" if len(out["copies"]) == 1 else "ies",
                                                         "it" if len(out["copies"]) == 1 else "them"))
    if purpose == "import":
        out["libraries"] = library_folders(db, kind)
    return out


def register(db, body: Dict[str, Any], config=None, *, ingest=None) -> Dict[str, Any]:
    """register a file in a library folder as this title, where it is"""
    kind = str(body.get("kind") or "")
    path = _checked_file(db, kind, "locate", body.get("path"), config)
    ident = _identity(kind, body)
    from core.video.import_folder import busy
    if busy(path):
        raise LocateError("That file is being imported right now.")
    conn = db._get_connection()
    try:
        owner = _same_file_owner(conn, path)
    finally:
        conn.close()
    if owner and _same(owner, ident):
        return {"success": True, "already": True, "message": "That file is already in your library as this title."}
    if owner:
        raise LocateError("That file is already in your library as %s." % _owner_label(owner))
    if ingest is None:
        from core.video.library_ingest import ingest_landed as ingest
    dl = _dl(ident, path)
    landed = ingest(db, dl, path)
    if not landed:
        raise LocateError("SoulSync couldn't add that file to the library.")
    _settle_wanted(db, dl, _facts(path).get("quality"))
    logger.info("video: registered %s in place as %s %s", path, kind, ident["tmdb_id"])
    return {"success": True, "kind": landed.get("kind"), "id": landed.get("id"),
            "show_id": landed.get("show_id"), "path": path,
            "message": "Added to your library where it is. Nothing on disk changed."}


def _settle_wanted(db, dl: Dict[str, Any], quality: Optional[str]) -> None:
    """a wishlist entry for what is now owned is settled the way a landed
    download settles it (removed once the file meets the cutoff)"""
    try:
        from core.video.download_monitor import _wishlist_obtained
        _wishlist_obtained(db, dl, {"quality_label": quality or ""})
    except Exception:   # noqa: BLE001 - the file is in; the wishlist drain catches up
        logger.debug("wishlist not settled after a manual register", exc_info=True)


def start_import(db, body: Dict[str, Any], config=None, *, spawn=None, run=None) -> Dict[str, Any]:
    """import a file as this title through the download importer, on a
    background thread (a big file takes a while to copy)"""
    kind = str(body.get("kind") or "")
    path = _checked_file(db, kind, "import", body.get("path"), config)
    ident = _identity(kind, body)
    transfer = str(body.get("transfer") or "keep")
    if transfer not in TRANSFERS:
        raise LocateError("transfer must be keep or move")
    from core.video import import_folder
    if import_folder.busy(path):
        raise LocateError("That file is being imported right now.")
    conn = db._get_connection()
    try:
        owner = _same_file_owner(conn, path)
    finally:
        conn.close()
    if owner:
        raise LocateError("That file is already in your library as %s." % _owner_label(owner))
    target_dir = _target_dir(db, ident, body.get("library"))
    size = os.path.getsize(path)
    entry = {"key": os.path.basename(path), "name": os.path.basename(path), "path": path,
             "is_dir": False, "files": [{"path": path, "size_bytes": size}], "size": size,
             "main": path}
    full = {**ident, "scope": "movie" if kind == "movie" else "episode", "picked": True,
            "transfer": transfer, "target_dir": target_dir}

    def go():
        try:
            result = (run or import_folder.import_entry)(db, entry, full)
            logger.info("video manual import %s -> %s%s", path, result.get("status"),
                        (" (%s)" % result["error"]) if result.get("error") else "")
        except Exception:   # noqa: BLE001
            logger.exception("video manual import of %s failed", path)

    (spawn or import_folder._spawn)(go)
    return {"success": True, "status": "importing",
            "message": "Importing. It shows on the Downloads page while it copies."}


__all__ = ["browse", "preview", "register", "start_import", "library_folders", "import_sources",
           "LocateError"]

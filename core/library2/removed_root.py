"""A music library folder someone took out on purpose (#2827).

Take a folder out of Settings, out of plex and out of the docker mount, and
its records stay live: the folder is gone, so missing_path_root_is_healthy()
says "storage is away" for every file under it and the scan never confirms a
thing. That guard is right for a mount that dropped. It can't tell a folder
you removed from one that fell off, only you can.

So this asks you, one folder at a time:

- ``preview``: how many files and songs sit under the folder, how many are
  still there, how many have a live copy in the libraries you kept, and how
  many wanted songs would be looked for again.
- ``reconcile``: every file under the folder goes back through the normal
  rescan with ``confirmed_gone=True``. a file that's there stays, a renamed
  one is repointed, one with a single clear twin elsewhere folds onto it, and
  only what's really gone is confirmed missing. the wanted mirror then runs
  for the songs that changed, same as Refresh & Scan.

Never a folder that's still configured, and never a file under one. Nothing
on disk is touched, and playlists, history and monitor flags stay where they
are (the "download again when deleted outside SoulSync" setting still applies,
as it does for every confirmed miss).

``removed_folders`` is the Tools side: folders the records still point into
that aren't in Settings any more, for folders removed before this existed.
"""

from __future__ import annotations

import os
from contextlib import closing
from typing import Any, Callable, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.removed_root")

#: states a reconcile looks at. missing_confirmed is already done, deleted is gone
OPEN_STATES = ("active", "missing_suspected")
BATCH = 500
#: files per folder the Tools list resolves before calling a folder removed
SAMPLE = 5
#: folders the Tools list shows at most
MAX_FOLDERS = 20


class StillConfigured(ValueError):
    """the folder (or one holding it) is still a library folder"""


def _config(config_manager: Any = None) -> Any:
    if config_manager is not None:
        return config_manager
    try:
        from core.settings import config_manager as cm
        return cm
    except Exception:  # noqa: BLE001
        return None


def _norm(path: Any) -> str:
    """forward slashes, no trailing one, the case a stored path has"""
    text = str(path or "").strip().replace("\\", "/")
    while len(text) > 1 and text.endswith("/") and not text.endswith(":/"):
        text = text[:-1]
    return text


def _under(path: str, root: str) -> bool:
    if not path or not root:
        return False
    return path == root or path.startswith(root.rstrip("/") + "/")


def _spellings(value: str) -> List[str]:
    """a folder as configured, absolute and as docker maps it, normalized"""
    out = {value, os.path.abspath(os.path.expanduser(value))}
    try:
        from core.library.path_resolver import _docker_resolve_path
        out.add(_docker_resolve_path(value) or value)
    except Exception as exc:  # noqa: BLE001
        logger.debug("docker path for %s unreadable: %s", value, exc)
    return [norm for norm in (_norm(v) for v in out) if norm]


def configured_roots(config_manager: Any = None) -> List[str]:
    """every folder SoulSync still treats as a library: the music library
    folder, the download folder, Settings > Library music paths, the
    secondary and extra libraries and the own-library folders. written the
    way they're configured and absolute, so a stored path matches either"""
    cm = _config(config_manager)
    raw: List[str] = []
    if cm is not None:
        for key in ("soulseek.transfer_path", "soulseek.download_path"):
            try:
                value = cm.get(key, "") or ""
            except Exception:  # noqa: BLE001
                value = ""
            if isinstance(value, str) and value.strip():
                raw.append(value.strip())
        try:
            music = cm.get("library.music_paths", []) or []
        except Exception:  # noqa: BLE001
            music = []
        if isinstance(music, str):
            music = [music]
        raw.extend(p.strip() for p in music if isinstance(p, str) and p.strip())
    try:
        from core.library_rules import _own_library_roots, secondary_roots
        raw.extend(secondary_roots())
        raw.extend(_own_library_roots())
    except Exception as exc:  # noqa: BLE001
        logger.debug("secondary/own library folders unreadable: %s", exc)
    roots: List[str] = []
    for value in raw:
        for spelling in _spellings(value):
            if spelling not in roots:
                roots.append(spelling)
    return roots


def check_root(root: Any, config_manager: Any = None) -> str:
    """the folder, normalized. raises StillConfigured when it, or a folder
    holding it, is still in Settings, and ValueError when it's no folder"""
    norm = _norm(root)
    if not norm or norm in ("/", ".") or not (norm.startswith("/") or norm[1:3] == ":/"):
        raise ValueError("Give the full path of the folder you removed.")
    for kept in configured_roots(config_manager):
        if _under(norm, kept):
            raise StillConfigured(
                f"{root} is still a library folder ({kept} is in Settings). "
                "Take it out of Settings first, and save.")
    return norm


def _scope_rows(database, root: str, kept: List[str]) -> List[Dict[str, Any]]:
    """every live record under ``root`` and under no folder still in
    Settings. streamed by id, one short read per batch"""
    rows: List[Dict[str, Any]] = []
    after = 0
    while True:
        with closing(database._get_connection()) as conn:
            batch = conn.execute(
                "SELECT id, track_id, path, file_state, owner_profile_id FROM lib2_track_files"
                " WHERE id > ? AND path IS NOT NULL AND path <> ''"
                " AND COALESCE(file_state,'active') <> 'deleted' ORDER BY id LIMIT ?",
                (after, BATCH)).fetchall()
        if not batch:
            return rows
        after = int(batch[-1]["id"])
        for row in batch:
            path = _norm(row["path"])
            if _under(path, root) and not any(_under(path, k) for k in kept):
                rows.append({"id": int(row["id"]), "track_id": row["track_id"],
                             "path": row["path"], "file_state": row["file_state"] or "active",
                             "owner_profile_id": row["owner_profile_id"]})


def _resolver(resolve: Optional[Callable[[str], Optional[str]]]):
    if resolve is not None:
        return resolve
    from core.library2.paths import resolve_lib2_path
    return lambda path: resolve_lib2_path(path)


def _redownload_on() -> bool:
    from core.library2.scan import _redownload_externally_deleted
    return _redownload_externally_deleted()


def preview(database, root: Any, *, resolve=None, config_manager: Any = None,
            progress: Optional[Callable[[int, int], None]] = None) -> Dict[str, Any]:
    """What a reconcile of ``root`` would do. Reads only."""
    from core.library2 import ADMIN_PROFILE_ID
    from core.library2.dead_file_twins import SAME_TRACK, find_live_twin
    from core.library2.wanted import track_wanted_states

    norm = check_root(root, config_manager)
    resolve = _resolver(resolve)
    rows = _scope_rows(database, norm, configured_roots(config_manager))
    open_rows = [r for r in rows if r["file_state"] in OPEN_STATES]
    # the disk, with no connection open
    gone: List[Dict[str, Any]] = []
    there = 0
    for i, row in enumerate(open_rows):
        if progress and i % 25 == 0:
            progress(i, len(open_rows))
        if resolve(str(row["path"])):
            there += 1
        else:
            gone.append(row)
    gone_tracks = sorted({int(r["track_id"]) for r in gone if r["track_id"] is not None})
    copy_tracks: set = set()
    fold = spare = 0
    with closing(database._get_connection()) as conn:
        for row in gone:
            if row["track_id"] is None:
                continue
            twin = find_live_twin(conn, row["id"], resolve=resolve, known_absent=True)
            if not twin:
                continue
            copy_tracks.add(int(row["track_id"]))
            if twin["kind"] == SAME_TRACK:
                spare += 1
            elif find_live_twin(conn, row["id"], resolve=resolve, strict=True,
                                known_absent=True):
                fold += 1
        lost = [t for t in gone_tracks if t not in copy_tracks]
        wanted = track_wanted_states(conn, lost, profile_id=ADMIN_PROFILE_ID)
    wanted_lost = sum(1 for t in lost if wanted.get(t))
    redownload = _redownload_on()
    if progress:
        progress(len(open_rows), len(open_rows))
    return {
        "root": norm,
        "files": len(rows),
        "tracks": len({r["track_id"] for r in rows if r["track_id"] is not None}),
        "open_files": len(open_rows),
        "already_missing": sum(1 for r in rows if r["file_state"] == "missing_confirmed"),
        "still_there": there,
        "unavailable_files": len(gone),
        "unavailable_tracks": len(gone_tracks),
        "copy_elsewhere_tracks": len(copy_tracks),
        "spare_records": spare,
        "twins_to_fold": fold,
        "lost_tracks": len(lost),
        "reacquire_tracks": wanted_lost if redownload else 0,
        "released_tracks": 0 if redownload else wanted_lost,
        "redownload_deleted": redownload,
        "examples": [r["path"] for r in gone[:3]],
    }


def reconcile(database, root: Any, *, config_manager: Any = None,
              progress: Optional[Callable[[int, int], None]] = None,
              should_stop: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
    """Confirm the files under ``root`` that are really gone.

    Each one is looked at again here (the preview is never the list that
    gets written): a file that's there is refreshed and stays, a rename is
    repointed, a clear twin elsewhere is folded onto, and only the rest is
    confirmed missing, through rescan_files(confirmed_gone=True)."""
    from core.library2 import ADMIN_PROFILE_ID
    from core.library2.scan import rescan_files

    norm = check_root(root, config_manager)
    rows = [r for r in _scope_rows(database, norm, configured_roots(config_manager))
            if r["file_state"] in OPEN_STATES]
    ids = [r["id"] for r in rows]
    profiles = {ADMIN_PROFILE_ID} | {int(r["owner_profile_id"]) for r in rows
                                     if r["owner_profile_id"] is not None}
    totals: Dict[str, int] = {}
    presence: List[int] = []
    stopped = False
    for start in range(0, len(ids), BATCH):
        if should_stop and should_stop():
            stopped = True
            break
        # the folder may have been put back in Settings meanwhile
        check_root(norm, config_manager)
        stats = rescan_files(database, file_ids=ids[start:start + BATCH],
                             confirmed_gone=True, source="removed_library_folder",
                             on_presence_change=presence.extend)
        for key, value in stats.items():
            if isinstance(value, int):
                totals[key] = totals.get(key, 0) + value
        if progress:
            progress(min(start + BATCH, len(ids)), len(ids))
    mirrored = 0
    if presence:
        from core.library2.monitor_sync import sync_scanned_tracks_wishlist
        for profile_id in sorted(profiles):
            try:
                mirrored += sync_scanned_tracks_wishlist(
                    database, presence, profile_id=profile_id)["mirrored"]
            except Exception as exc:  # noqa: BLE001 - the hourly reconcile catches up
                logger.error("removed folder %s: wishlist sync for profile %s failed: %s",
                             norm, profile_id, exc, exc_info=True)
    result = {
        "root": norm,
        "checked": len(ids),
        "confirmed": totals.get("missing_confirmed", 0),
        "still_there": totals.get("scanned", 0),
        "repointed": totals.get("path_repointed", 0) + totals.get("paths_relocated", 0),
        "folded": totals.get("dead_twins_settled", 0) + totals.get("moved_records", 0),
        "released": totals.get("released", 0),
        "tracks_changed": len(set(presence)),
        "wishlist_updates": mirrored,
        "stopped": stopped,
    }
    logger.info("Removed library folder %s: %d records checked, %d confirmed missing, "
                "%d still there, %d repointed, %d folded onto a live copy",
                norm, result["checked"], result["confirmed"], result["still_there"],
                result["repointed"], result["folded"])
    return result


def _has_files(folder: str) -> bool:
    from core.library2.paths import _populated
    return _populated(folder)


def _folder_of(path: str) -> str:
    """the library folder a stored path most likely sat in: above the
    Artist/Album/file it ends with, never the drive or / itself"""
    parts = [p for p in path.split("/") if p]
    lead = "/" if path.startswith("/") else ""
    keep = max(len(parts) - 3, 1)
    if lead == "" and parts and parts[0].endswith(":"):
        keep = max(keep, 2)
    return lead + "/".join(parts[:keep])


def removed_folders(database, *, resolve=None, config_manager: Any = None) -> List[Dict[str, Any]]:
    """Folders the live records point into that aren't in Settings any more
    and aren't on disk. one whose sampled files are all found elsewhere is a
    folder that moved (Update File Locations), not one you removed, and a
    path a media server spells its own way never lists either."""
    resolve = _resolver(resolve)
    kept = configured_roots(config_manager)
    groups: Dict[str, List[Dict[str, Any]]] = {}
    after = 0
    while True:
        with closing(database._get_connection()) as conn:
            batch = conn.execute(
                "SELECT id, track_id, path FROM lib2_track_files"
                " WHERE id > ? AND path IS NOT NULL AND path <> ''"
                " AND COALESCE(file_state,'active') IN ('active','missing_suspected')"
                " ORDER BY id LIMIT ?", (after, BATCH)).fetchall()
        if not batch:
            break
        after = int(batch[-1]["id"])
        for row in batch:
            path = _norm(row["path"])
            absolute = path.startswith("/") or path[1:3] == ":/"
            if not absolute or any(_under(path, k) for k in kept):
                continue
            groups.setdefault(_folder_of(path), []).append(dict(row))
    # a deeper folder (a compilations tree) belongs to the shallower one
    merged: Dict[str, List[Dict[str, Any]]] = {}
    for folder in sorted(groups, key=len):
        home = next((m for m in merged if _under(folder, m)), None)
        merged.setdefault(home or folder, []).extend(groups[folder])
    out: List[Dict[str, Any]] = []
    for folder, rows in sorted(merged.items(), key=lambda kv: -len(kv[1])):
        if any(_under(k, folder) for k in kept):
            # a folder holding one still in Settings isn't one you removed
            continue
        if os.path.isdir(folder) and _has_files(folder):
            continue    # still reachable where the records say: not removed
        step = max(len(rows) // SAMPLE, 1)
        if all(resolve(str(r["path"])) for r in rows[::step][:SAMPLE]):
            continue    # every file is found elsewhere: a move (Update File Locations)
        out.append({"root": folder, "files": len(rows),
                    "tracks": len({r["track_id"] for r in rows if r["track_id"] is not None}),
                    "example": rows[0]["path"]})
        if len(out) >= MAX_FOLDERS:
            break
    return out


def count_under(database, root: Any, config_manager: Any = None) -> Dict[str, Any]:
    """live records under a folder Settings is taking out, no disk read:
    whether there's anything to ask about. counted as if the folder were
    already gone from Settings (the page asks before it saves), so a folder
    inside another library folder still counts nothing"""
    norm = _norm(root)
    if not norm:
        return {"root": norm, "files": 0}
    own = set(_spellings(str(root).strip()))
    kept = [k for k in configured_roots(config_manager) if k not in own]
    if any(_under(norm, k) for k in kept):
        return {"root": norm, "files": 0}
    rows = _scope_rows(database, norm, kept)
    return {"root": norm, "files": sum(1 for r in rows if r["file_state"] in OPEN_STATES)}


__all__ = ["StillConfigured", "check_root", "configured_roots", "count_under", "preview",
           "reconcile", "removed_folders"]

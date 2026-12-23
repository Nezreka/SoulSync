"""Saved game collections (#2768 #2770 #2771 #2774).

A collection is the container-visible folder of a library SoulSync indexes
where it sits, with the user's per-folder console choices ("" skips a
folder) and what the last detection found in each folder. Coming back to
Import shows it as it was, without detecting again; "Detect changes" looks
again and flags folders that are new or gone. A mount that's away keeps
every saved choice (the collection is only marked unavailable). Each
collection has its own choices: changing one never touches another.

A new collection starts from the older global folder map (the choices a
user made before collections existed), copied, so nothing is lost.
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from core.games.platform_folders import detect_platforms


_WINDOWS_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")


def _resolved(root: str) -> str:
    """the key a collection is saved under: resolved, and on Windows (or a
    Windows path) case-folded, so C:\\Roms and c:\\roms are one collection"""
    if os.name == "nt" or _WINDOWS_PATH.match(root):
        import ntpath

        return ntpath.normcase(ntpath.normpath(ntpath.abspath(root) if os.name == "nt" else root))
    try:
        return str(Path(root).resolve())
    except OSError:
        return str(root)


def access(root: str) -> dict:
    """can SoulSync read the folder, and could it write there. read-only is
    fine for a collection used in place (#2743)"""
    from core.onboarding.paths import _is_read_only_mount

    path = Path(root)
    exists = path.is_dir()
    readable = exists and os.access(path, os.R_OK | os.X_OK)
    read_only = exists and _is_read_only_mount(str(path))
    writable = exists and not read_only and os.access(path, os.W_OK)
    return {"exists": exists, "readable": bool(readable), "writable": bool(writable),
            "read_only": bool(read_only)}


def get_or_create(library, root: str, name: str | None = None) -> dict:
    store = library.db.jobs
    key = _resolved(root.strip())
    found = store.collection_by_root(key)
    if found is not None:
        return found
    seed = dict(library.settings.platform_folder_map)  # a copy: never shared
    label = (name or "").strip() or Path(key).name or key
    return store.create_collection(key, label, seed)


def merge_folder_map(current: dict[str, str], changes: dict) -> dict[str, str]:
    """apply a page's edits: a console code (or "" to skip) sets a folder's
    choice, None drops it back to the preset. only real consoles are kept"""
    from core.games.systems import SYSTEM_SPECS

    codes = {spec.code for spec in SYSTEM_SPECS}
    out = dict(current)
    for folder, code in changes.items():
        folder = str(folder)
        if code is None:
            out.pop(folder, None)
        else:
            code = str(code).strip().lower()
            out[folder] = code if code in codes else ""
    return out


def detect(library, collection: dict) -> dict:
    """look at the collection's folders again (#2771 #2774): each folder's
    console, game candidates and size, metadata-only and empty folders,
    unreadable ones, and what changed since the last look. a root that
    can't be reached keeps the saved folders and choices as they are"""
    store = library.db.jobs
    root = collection["root"]
    info = access(root)
    if not info["exists"] or not info["readable"]:
        store.update_collection(collection["id"], available=False)
        return {
            "collection": store.get_collection(collection["id"]),
            "available": False,
            "access": info,
            "error": f"can't reach {root}: is the drive or share mounted?",
            "folders": [{**f, "change": None} for f in collection.get("folders") or []],
        }
    try:
        detected = detect_platforms(
            root, collection.get("folder_map") or {}, inventory=True,
            exclusions=library.settings.scan_exclusions,
        )
    except ValueError as err:
        store.update_collection(collection["id"], available=False)
        return {
            "collection": store.get_collection(collection["id"]),
            "available": False,
            "access": info,
            "error": str(err),
            "folders": [{**f, "change": None} for f in collection.get("folders") or []],
        }
    before = {f["folder"] for f in collection.get("folders") or []}
    first_look = not before
    folders = []
    for f in detected["folders"]:
        f["change"] = None if first_look or f["folder"] in before else "new"
        folders.append(f)
    now_names = {f["folder"] for f in folders}
    missing = [
        {**f, "change": "missing", "files": 0, "bytes": 0, "meta_files": 0, "content": "missing",
         "errors": []}
        for f in collection.get("folders") or []
        if f["folder"] not in now_names
    ]
    saved = [{k: v for k, v in f.items() if k != "change"} for f in folders]
    store.update_collection(collection["id"], folders=saved, detected_at=time.time(), available=True)
    return {
        "collection": store.get_collection(collection["id"]),
        "available": True,
        "access": info,
        "root": detected["root"],
        "error": None,
        "folders": folders + missing,
    }


def with_state(library, collection: dict) -> dict:
    """a collection for the page: its saved folders re-labelled with its
    current choices, and its active and last jobs"""
    from core.games import jobs
    from core.games.platform_folders import guess_system

    overrides = collection.get("folder_map") or {}
    folders = []
    for f in collection.get("folders") or []:
        code, _ = guess_system(f["folder"], overrides)
        # the consoles the name could mean, whatever the user chose: a skipped
        # folder can be selected again without picking from the whole list
        _, options = guess_system(f["folder"])
        chosen = f["folder"].lower() in {k.lower() for k in overrides}
        state = f.get("state")
        if chosen and not code:
            state = "skipped"
        elif code:
            state = "mapped"
        elif state in ("mapped", "skipped"):
            state = "ambiguous" if len(options) > 1 else "unknown"
        folders.append({**f, "system": code, "options": options or f.get("options") or [],
                        "chosen": chosen, "state": state})
    active = jobs.list_jobs(library, kind=jobs.KIND_INDEX, collection_id=collection["id"], active=True, limit=1)
    last = jobs.list_jobs(library, kind=jobs.KIND_INDEX, collection_id=collection["id"], active=False, limit=1)
    return {
        **collection,
        "folders": folders,
        "systems": sorted({f["system"] for f in folders if f["system"]}),
        "active_job": active[0] if active else None,
        "last_job": last[0] if last else None,
    }


OUTDATED_AFTER_S = 180 * 86400  # a catalog older than this is offered a refresh


def catalog_readiness(library, systems: list[str]) -> list[dict]:
    """per console (each once, however many folders map to it): is its
    DAT catalog here, missing, or old enough to offer a refresh (#2772).
    an old catalog still verifies: it's only offered a refresh"""
    from core.games.systems import get_system_spec

    db = library.db
    by_code = {s["code"]: s for s in db.list_systems()}
    out, seen = [], set()
    now = time.time()
    stats = db.all_system_stats()
    for raw in systems:
        spec = get_system_spec(str(raw))
        code = spec.code if spec else str(raw)
        if code in seen:
            continue
        seen.add(code)
        if spec is None:
            out.append({"system": code, "name": code.upper(), "state": "unsupported", "titles": 0,
                        "synced_at": None})
            continue
        row = by_code.get(code)
        roms = db.catalog_counts(row["id"])["roms"] if row else 0
        if not row or roms == 0:
            out.append({"system": code, "name": spec.name, "state": "missing", "titles": 0, "synced_at": None})
            continue
        synced = row.get("dat_synced_at")
        old = synced is not None and now - float(synced) > OUTDATED_AFTER_S
        out.append({
            "system": code,
            "name": spec.name,
            "state": "outdated" if old else "ready",
            "titles": stats.get(row["id"], {}).get("games", 0),
            "synced_at": synced,
        })
    return out


# ── looking at a collection in the background (#2770 #2771 review) ──────
# listing a big share on a slow NAS can outlast a browser request, and a
# timed-out page clicking again must not stack a second walk of the same
# folder: one look per collection at a time, answered when done or polled
_DETECT_WAIT_S = 20.0
_detect_lock = threading.Lock()
_detects: dict[int, dict] = {}


def detect_view(library, collection: dict) -> dict:
    """detect, then each folder with its current choice, plus gone folders"""
    out = detect(library, collection)
    state = with_state(library, out["collection"])
    if out["available"]:
        by_name = {f["folder"]: f for f in state["folders"]}
        folders = [
            {**f, **{k: by_name[f["folder"]][k] for k in ("system", "state", "chosen", "options")}}
            if f["folder"] in by_name and f.get("change") != "missing" else f
            for f in out["folders"]
        ]
    else:
        folders = state["folders"]
    return {**out, "collection": state, "folders": folders}


def start_detect(library, collection: dict) -> tuple[dict, bool]:
    """(this collection's look, whether this call started it). a look
    already running is returned as it is, never started twice"""
    cid = int(collection["id"])
    with _detect_lock:
        run = _detects.get(cid)
        if run is not None and run["state"] == "running":
            return run, False
        run = {"state": "running", "result": None, "error": None, "started_at": time.time(),
               "done": threading.Event()}
        _detects[cid] = run

    def work() -> None:
        try:
            run["result"] = detect_view(library, collection)
            run["state"] = "done"
        except Exception as err:  # noqa: BLE001
            run["error"] = str(err) or "looking at the folder failed"
            run["state"] = "failed"
        finally:
            run["done"].set()

    threading.Thread(target=work, name=f"games-detect-{cid}", daemon=True).start()
    return run, True


def detect_status(collection_id: int) -> dict | None:
    with _detect_lock:
        return _detects.get(int(collection_id))

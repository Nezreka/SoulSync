"""Index a ROM collection where it sits, read-only (#2738 #2739 #2740 #2773 #2775).

A Batocera / RomM collection kept by other frontends is scanned console by
console (each platform folder mapped to its SoulSync console: the presets,
or the user's own choice), and every verified rom is recorded at the path
it already has, inside its zip or 7z if that's how it's kept. Nothing is
copied, extracted into the collection, renamed or moved: the rows are
marked external, so delete only forgets them, and redownload, upgrades and
CHD conversion leave them alone. Saves, artwork, playlists and unpacked
roms live in SoulSync's own folders.

The run is driven by a plain progress dict a job persists: per console the
files and bytes to do and done, what was found (new, already in the
library, unverified with reasons, failed reads, playlists) and the last
file finished. Records and file hashes are written in batches, and the
progress is checkpointed after each batch, so a pause, a cancel or a
restart loses at most the batch in flight. Resuming skips what was
finished: a finished console is reused while its files and its catalog are
unchanged, a part-done console carries on after its last checkpointed file
(earlier files that changed since are checked again).

Indexing again is safe: a file already recorded is kept, a new one is
added, and a record whose file is gone is dropped (the record, never a
file). A copy SoulSync filed itself is never replaced by an external one.
"""

from __future__ import annotations

import os
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

from core.games.hashing import KEPT_CONTAINERS
from core.games.platform_folders import detect_platforms
from core.games.scan_filter import iter_rom_files
from core.games.scanner import STATUS_VERIFIED, ScanCancelled, identify_path
from utils.logging_config import get_logger

logger = get_logger("games_index_in_place")

_BATCH_FILES = 250  # records + hashes written, progress checkpointed
_BATCH_SECONDS = 3.0
_SAMPLES = 60  # files kept per console in the report with their reason
PLAYLIST_EXTS = frozenset({".m3u"})


class IndexPaused(Exception):
    """the run stopped at a file boundary because it was paused (#2775)"""


def _member_of(res) -> str | None:
    """the rom inside the archive at res.path, or None for a loose file or a
    kept container (chd / rvz load as they are)"""
    if res.container_format in KEPT_CONTAINERS:
        return None
    if res.container_format == "7z" and res.archive_member:
        return str(res.archive_member)
    if res.entry_name and res.entry_name != Path(res.path).name and zipfile.is_zipfile(res.path):
        return str(res.entry_name)
    return None


def _skip_reason(folder: dict) -> str:
    if folder.get("chosen"):
        return "skipped by you"
    state = folder.get("state")
    if state == "unsupported":
        return "console not supported"
    if state == "ambiguous":
        return "pick which console it is"
    return "console not recognised: pick one to index it"


def _new_row(folder: dict) -> dict:
    return {
        "folder": folder["folder"],
        "path": folder["path"],
        "system": folder["system"],
        "state": "waiting",  # waiting | running | done | failed
        "error": None,
        "files_total": 0,
        "bytes_total": 0,
        "files_done": 0,
        "bytes_done": 0,
        "verified": 0,
        "new": 0,
        "already": 0,
        "updated": 0,
        "unverified": 0,
        "failed": 0,
        "playlists": 0,
        "rechecked": 0,
        "games": None,
        "disc_sets": None,
        "reasons": {},
        "samples": [],
        "done_through": None,
        "listing": None,
        "catalog": None,
        "reused": False,
        "finished_at": None,
        # sub-folders that couldn't be listed: what was read is indexed, but
        # nothing under this console is forgotten (#2766 review)
        "partial": False,
        "walk_errors": [],
        # records whose file looked gone but were kept: a mount that's down
        "missing": 0,
        "missing_note": None,
    }


def plan_index(library, root: str | Path, folder_map: dict[str, str] | None = None,
               only_folders: list[str] | None = None) -> dict:
    """the progress dict for a fresh run: a row per mapped folder, and the
    folders left out with why. ``only_folders`` limits it (a retry)"""
    overrides = library.settings.platform_folder_map if folder_map is None else folder_map
    detected = detect_platforms(root, overrides)
    wanted = {f.lower() for f in only_folders} if only_folders else None
    rows, skipped = [], []
    for folder in detected["folders"]:
        if wanted is not None and folder["folder"].lower() not in wanted:
            continue
        if folder["system"]:
            rows.append(_new_row(folder))
        else:
            skipped.append({"folder": folder["folder"], "reason": _skip_reason(folder)})
    return {
        "root": detected["root"],
        "systems": rows,
        "skipped_folders": skipped,
        "files_total": 0,
        "bytes_total": 0,
        "files_done": 0,
        "bytes_done": 0,
        "current": None,
        "forgotten": 0,
        "counted": False,
    }


def _listing(paths: list[Path]) -> tuple[list[tuple[Path, int, int]], dict]:
    """(path, size, mtime_ns) per file, and a fingerprint of the listing"""
    out = []
    size_sum = newest = 0
    for p in paths:
        try:
            st = p.stat()
        except OSError:
            out.append((p, 0, 0))
            continue
        out.append((p, st.st_size, st.st_mtime_ns))
        size_sum += st.st_size
        newest = max(newest, st.st_mtime_ns)
    return out, {"files": len(out), "bytes": size_sum, "newest": newest}


_KEEP_ON_RESET = ("folder", "path", "system", "files_total", "bytes_total", "listing")


def _reset_counts(row: dict) -> None:
    fresh = _new_row({"folder": row["folder"], "path": row["path"], "system": row["system"]})
    for key, value in fresh.items():
        if key not in _KEEP_ON_RESET:
            row[key] = value


def _totals(state: dict) -> None:
    rows = state["systems"]
    state["files_total"] = sum(r["files_total"] for r in rows)
    state["bytes_total"] = sum(r["bytes_total"] for r in rows)
    state["files_done"] = sum(r["files_done"] for r in rows)
    state["bytes_done"] = sum(r["bytes_done"] for r in rows)


def run_index(
    library,
    state: dict,
    *,
    phase: Callable[[str], None] | None = None,
    should_stop: Callable[[], str | None] | None = None,
    checkpoint: Callable[[dict], None] | None = None,
    exclusions=None,
) -> dict:
    """run (or carry on) the index described by ``state``. returns state
    when every console is finished. ``should_stop()`` answers None, "pause"
    or "cancel"; on either the batch in flight is written and checkpointed,
    then IndexPaused or ScanCancelled is raised, at a file boundary"""
    db = library.db
    exclusions = library.settings.scan_exclusions if exclusions is None else exclusions
    say = phase or (lambda _t: None)
    stop = should_stop or (lambda: None)
    save = checkpoint or (lambda _s, conn=None: None)
    rows: list[dict] = state["systems"]

    # count first (no hashing): totals for the progress bar, and whether a
    # console finished before a pause can be reused as it is
    say("Counting files")
    listings: dict[int, list[tuple[Path, int, int]]] = {}
    for i, row in enumerate(rows):
        signal = stop()
        if signal == "pause":
            save(state)
            raise IndexPaused("paused while counting")
        if signal:
            raise ScanCancelled("cancelled while counting")
        if not Path(row["path"]).is_dir():
            row.update(state="failed", error="the folder is missing or can't be read")
            continue
        errs: list[str] = []
        try:
            paths = list(iter_rom_files(row["path"], exclusions, errors=errs))
        except OSError as err:
            row.update(state="failed", error=f"can't read the folder: {err.strerror or err}")
            continue
        listed, fingerprint = _listing(paths)
        listings[i] = listed
        row["files_total"] = fingerprint["files"]
        row["bytes_total"] = fingerprint["bytes"]
        if row["state"] == "done" and not errs:
            sid = db.system_id_for_code(row["system"])
            catalog = db.catalog_fingerprint(sid) if sid is not None else None
            if row.get("listing") == fingerprint and row.get("catalog") == catalog:
                row["reused"] = True
                continue
            _reset_counts(row)  # changed since: this console is indexed again
        elif row["state"] in ("failed", "done"):
            _reset_counts(row)
        row["listing"] = fingerprint
        row["walk_errors"] = errs[:20]
        row["partial"] = bool(errs)
        if errs:
            row["error"] = (
                f"{len(errs)} folder(s) couldn't be read, so this console is only partly indexed "
                f"and nothing under it is forgotten: {errs[0]}"
            )
    state["counted"] = True
    _totals(state)
    save(state)

    for n, row in enumerate(rows, start=1):
        if row["state"] in ("done", "failed") or (n - 1) not in listings:
            continue
        code = row["system"]
        if not listings[n - 1]:
            # nothing to verify: no catalog is fetched for an empty folder
            row.update(state="done", catalog=None, finished_at=time.time())
            save(state)
            continue
        say(f"Preparing the {code.upper()} catalog ({n} of {len(rows)})")
        row["state"] = "running"
        try:
            library.ensure_system_dat(code)
        except Exception as err:  # noqa: BLE001
            row.update(state="failed", error=f"catalog: {err}")
            save(state)
            continue
        system_id = db.system_id_for_code(code)
        if system_id is None:
            row.update(state="failed", error=f"no {code.upper()} catalog yet: sync it, then retry")
            save(state)
            continue
        row["catalog"] = db.catalog_fingerprint(system_id)
        say(f"Indexing {row['folder']} as {code.upper()} ({n} of {len(rows)})")
        _index_system(db, state, row, n, len(rows), listings[n - 1], system_id, stop, save)
        row["state"] = "done"
        row["finished_at"] = time.time()
        state["current"] = None
        save(state)

    say("Tidying up")
    _finish(db, state)
    save(state)
    return state


def _index_system(db, state, row, n, of, listed, system_id, stop, save) -> None:
    code = row["system"]
    base = Path(row["path"])
    through = Path(row["done_through"]) if row.get("done_through") else None
    cached = db.scan_cache_get([str(p) for p, _s, _m in listed], code)
    pending: list[tuple[list[dict], bool]] = []  # per verified result: its record rows
    fresh: list[tuple] = []
    seen_kept: set[tuple] = set()
    clock = {"last": time.monotonic(), "files": 0}
    last_path: list[Path] = []

    def flush() -> None:
        # the batch's records, its hashes and the checkpoint saying how far
        # it got are one transaction: a crash keeps all or none of them, so
        # nothing is counted twice on resume
        flat = [rec for recs, _ in pending for rec in recs]
        conn = db.connect()
        try:
            with conn:
                statuses = db.record_external_files(flat, conn=conn) if flat else []
                pos = 0
                for recs, recheck in pending:
                    mine = statuses[pos:pos + len(recs)]
                    pos += len(recs)
                    if recheck:
                        continue
                    if "new" in mine:
                        row["new"] += 1
                    elif "moved" in mine:
                        row["updated"] += 1
                    else:
                        row["already"] += 1
                db.scan_cache_put(fresh, conn=conn)
                if last_path:
                    row["done_through"] = str(last_path[-1])
                _totals(state)
                save(state, conn=conn)
        finally:
            conn.close()
        pending.clear()
        fresh.clear()
        clock["last"] = time.monotonic()
        clock["files"] = 0

    def sample(path: Path, entry: str, status: str, reason: str) -> None:
        row["reasons"][status] = row["reasons"].get(status, 0) + 1
        if len(row["samples"]) < _SAMPLES:
            rel = os.path.relpath(path, base).replace(os.sep, "/")
            if entry and entry != path.name:
                rel = f"{rel} › {entry}"
            row["samples"].append({"file": rel, "status": status, "reason": reason})

    for path, size, mtime in listed:
        signal = stop()
        if signal:
            flush()
            if signal == "pause":
                raise IndexPaused(f"paused after {row['files_done']} of {row['files_total']} files")
            raise ScanCancelled(f"cancelled after {row['files_done']} of {row['files_total']} files")
        hit = cached.get(str(path))
        recheck = False
        if through is not None and path <= through:
            # done before the pause: only a file that changed since is read
            # again (a playlist is only counted, never read). a file with no
            # stored hashes at all is new since (or couldn't be read before)
            if path.suffix.lower() in PLAYLIST_EXTS or (hit is not None and hit[0] == size and hit[1] == mtime):
                continue
            rel = os.path.relpath(path, base).replace(os.sep, "/")
            seen_unreadable = any(
                x["status"] == "failed" and x["file"].split(" › ")[0] == rel for x in row["samples"]
            )
            if hit is not None or seen_unreadable:
                recheck = True
        state["current"] = {
            "folder": row["folder"], "system": code,
            "file": os.path.relpath(path, base).replace(os.sep, "/"),
            "index": n, "of": of,
        }
        if path.suffix.lower() in PLAYLIST_EXTS:
            if not recheck:
                row["playlists"] += 1
        else:
            try:
                results, fresh_row, _reused = identify_path(db, system_id, code, path, hit)
                if code in ("ps3", "xbox360", "xbox"):
                    from core.games.addons import base_scanned, register

                    for result in results:
                        if result.status == "addon":
                            register(db, path, code)
                            row["addons"] = row.get("addons", 0) + 1
                        elif result.status == STATUS_VERIFIED:
                            base_scanned(db, code, result.game_id, path)
                    results = [r for r in results if r.status != "addon"]
            except Exception as err:  # noqa: BLE001
                logger.warning("indexing %s failed: %s", path, err)
                results, fresh_row = [], None
                if not recheck:
                    row["failed"] += 1
                    sample(path, "", "failed", f"couldn't be read: {err}")
            if fresh_row is not None:
                fresh.append(fresh_row)
            for res in results:
                if res.status != STATUS_VERIFIED or res.rom_id is None:
                    if recheck:
                        continue
                    if res.reason.startswith("file could not be read"):
                        row["failed"] += 1
                        sample(path, res.entry_name, "failed", res.reason)
                    else:
                        row["unverified"] += 1
                        sample(path, res.entry_name, res.status, res.reason)
                    continue
                member = _member_of(res)
                hashes = res.container_hashes if res.container_format in KEPT_CONTAINERS else res.hashes
                rom_ids = [res.rom_id]
                if res.container_format in KEPT_CONTAINERS and res.game_id is not None:
                    key = (res.game_id, str(res.path))
                    if key in seen_kept:
                        continue
                    seen_kept.add(key)
                    # one chd / rvz is the whole disc: every rom of the game
                    rom_ids = [r["id"] for r in db.roms_for_game(res.game_id)] or [res.rom_id]
                recs = [{
                    "rom_id": int(rom_id), "path": str(res.path), "archive_member": member,
                    "size": hashes.size if hashes else None, "sha1": hashes.sha1 if hashes else None,
                } for rom_id in rom_ids]
                pending.append((recs, recheck))
                if not recheck:
                    row["verified"] += 1
        if recheck:
            row["rechecked"] += 1
        else:
            row["files_done"] += 1
            row["bytes_done"] += size
        last_path.append(path)
        del last_path[:-1]
        clock["files"] += 1
        if clock["files"] >= _BATCH_FILES or time.monotonic() - clock["last"] >= _BATCH_SECONDS:
            flush()
    row["files_done"] = row["files_total"]
    row["bytes_done"] = row["bytes_total"]
    flush()


def _finish(db, state: dict) -> None:
    """forget records whose file is gone (the record only, and only under a
    console folder that's there now: a mount that's away forgets nothing),
    then count the distinct games and disc sets each console has"""
    forgotten = 0
    for row in state["systems"]:
        if row["state"] != "done" or not Path(row["path"]).is_dir():
            continue
        prefix = str(Path(row["path"])).rstrip("/\\") + os.sep
        if not row.get("partial"):
            forgotten += _forget_gone(db, row, prefix)
        games = db.external_games_under(prefix)
        row["games"] = games["games"]
        row["disc_sets"] = games["disc_sets"]
    state["forgotten"] = int(state.get("forgotten") or 0) + forgotten
    state["current"] = None
    _totals(state)


MASS_MISSING_SHARE = 0.5  # more than this gone at once: a mount, not a cleanup


def _gone(path: str) -> bool | None:
    """True when the file is gone, None when that can't be told (a stale
    handle, permission or I/O error): such a record is always kept"""
    try:
        os.stat(path)
        return False
    except (FileNotFoundError, NotADirectoryError):
        return True
    except (OSError, ValueError):
        return None


def _forget_gone(db, row: dict, prefix: str) -> int:
    """forget records under a console folder whose file is gone, unless it
    looks like the storage, not the games, went away: a folder listing no
    files while records point into it (a per-console mount that's down, an
    offline mergerfs branch, an rclone mount listing empty), or more than
    half of its records gone at once. then nothing is forgotten and the
    report says so"""
    records = db.external_files_under(prefix)
    if not records:
        return 0
    gone = [rec for rec in records if _gone(rec["path"]) is True]
    if not gone:
        return 0
    if row.get("files_total", 0) == 0 or len(gone) > len(records) * MASS_MISSING_SHARE:
        row["missing"] = len(gone)
        row["missing_note"] = (
            f"{len(gone)} of {len(records)} indexed files are missing: is it mounted? "
            "Nothing was forgotten; index again once it's back"
        )
        return 0
    for rec in gone:
        db.forget_owned_file(rec["id"])
    return len(gone)


def summarize(state: dict) -> dict:
    """the totals a report and a job list show"""
    rows = state.get("systems") or []

    def total(key: str) -> int:
        return sum(int(r.get(key) or 0) for r in rows)

    skipped = state.get("skipped_folders") or []
    return {
        "systems": len(rows),
        "systems_done": sum(1 for r in rows if r.get("state") == "done"),
        "systems_failed": sum(1 for r in rows if r.get("state") == "failed"),
        "files": total("files_done"),
        "verified": total("verified"),
        "new": total("new"),
        "already": total("already"),
        "updated": total("updated"),
        "unverified": total("unverified"),
        "failed": total("failed"),
        "playlists": total("playlists"),
        "games": total("games"),
        "disc_sets": total("disc_sets"),
        "skipped_folders": sum(1 for f in skipped if f.get("reason") != "console not supported"),
        "unsupported_folders": sum(1 for f in skipped if f.get("reason") == "console not supported"),
        "forgotten": int(state.get("forgotten") or 0),
        "missing": total("missing"),
        "systems_partial": sum(1 for r in rows if r.get("partial")),
    }


def index_collection(
    library,
    root: str | Path,
    *,
    folder_map: dict[str, str] | None = None,
    phase: Callable[[str], None] | None = None,
    progress: Callable[[int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict:
    """index a whole collection in one go (no job): the summary, with
    ``indexed`` the verified files recorded or confirmed"""
    state = plan_index(library, root, folder_map)

    def stop() -> str | None:
        return "cancel" if should_stop is not None and should_stop() else None

    def save(s: dict, conn=None) -> None:
        if progress is not None:
            progress(s["files_done"], s["files_total"])

    run_index(library, state, phase=phase, should_stop=stop, checkpoint=save)
    out = summarize(state)
    return {
        "root": state["root"],
        "systems": [
            {"folder": r["folder"], "system": r["system"], "indexed": r["verified"], "new": r["new"],
             "kept": r["already"], "unverified": r["unverified"], "error": r["error"]}
            for r in state["systems"]
        ],
        "skipped_folders": [f["folder"] for f in state["skipped_folders"]],
        "indexed": out["verified"],
        "new": out["new"],
        "forgotten": out["forgotten"],
    }

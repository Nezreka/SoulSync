"""What a Path Mismatch fix may move, and the record of what it did (#2829).

a path mismatch finding keeps the destination the scan worked out. applied
later, after the music library folder changed, that saved destination sent
~6,900 files from an extra library into the wrong folder. so a fix now:

- works the destination out again from the settings as they are now, and
  moves nothing when it changed (``replan``): the finding is stale and the
  next scan raises it again with the right destination
- never moves a file into a folder that isn't a library folder
  (``destination_root``)
- never moves a file from one library folder into another unless you said
  so for that run (``CROSS_LIBRARY_ACTION``). the group fix shows how many
  files go from which folder to which first (``scope_summary``)
- writes every move into ``repair_file_moves``, so a run can be looked at
  and put back (``list_batches``, ``undo_batch``)

``past_moves`` / ``restore_past_moves`` are for runs from before this
journal: a fixed finding still holds where its file came from and where it
went, so the files a run took out of a library can be found and moved back.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("library.path_moves")

#: the fix action a Path Mismatch run takes to move files between libraries
CROSS_LIBRARY_ACTION = "cross_library"
#: same-name files that travel with a song
SIDECAR_EXTS = (".lrc", ".jpg", ".jpeg", ".png", ".nfo", ".txt", ".cue")

JOURNAL_DDL = """
CREATE TABLE IF NOT EXISTS repair_file_moves (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'path_mismatch',
    finding_id INTEGER,
    track_id INTEGER,
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    src_root TEXT,
    dst_root TEXT,
    sidecars_json TEXT NOT NULL DEFAULT '[]',
    moved_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    undone_at TIMESTAMP,
    undo_error TEXT
)
"""


def ensure_schema(conn) -> None:
    conn.execute(JOURNAL_DDL)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_repair_file_moves_batch "
                 "ON repair_file_moves(batch_id, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_repair_file_moves_finding "
                 "ON repair_file_moves(finding_id)")


# ── library folders ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class Root:
    path: str          # absolute, as configured
    key: str           # compared form (real path, case folded where the os does)
    label: str
    destination: bool  # SoulSync files music into it (a fix may move into it)


def _config(config_manager: Any = None) -> Any:
    if config_manager is not None:
        return config_manager
    try:
        from core.settings import config_manager as cm
        return cm
    except Exception:  # noqa: BLE001
        return None


def _key(path: Any) -> str:
    text = str(path or "").strip()
    if not text:
        return ""
    try:
        from core.imports.paths import docker_resolve_path
        text = docker_resolve_path(text)
    except Exception as exc:  # noqa: BLE001 - compared as written
        logger.debug("path %s not mapped: %s", text, exc)
    return os.path.normcase(os.path.realpath(text))


def library_roots(config_manager: Any = None) -> List[Root]:
    """every library folder, the ones SoulSync files into first: the music
    library folder, the own libraries, the extra libraries (#2332), the
    audiobook and Lidarr folders, then Settings > Library music paths, which
    SoulSync reads but never files into"""
    cm = _config(config_manager)

    def get(key: str, default: Any = None) -> Any:
        try:
            return cm.get(key, default) if cm is not None else default
        except Exception:  # noqa: BLE001
            return default

    from core.imports.paths import config_root_path
    raw: List[Tuple[str, str, bool]] = [
        (config_root_path(get("soulseek.transfer_path", "./Transfer"), "./Transfer"),
         "Music library", True)]
    try:
        from core.library_rules import _own_library_roots
        raw.extend((root, "Own library", True) for root in _own_library_roots())
    except Exception as exc:  # noqa: BLE001
        logger.debug("own library folders unreadable: %s", exc)
    try:
        from core.library_rules import all_rules
        raw.extend((lib.path, lib.name, True) for lib in all_rules(cm)
                   if lib.path and not lib.clash)
    except Exception as exc:  # noqa: BLE001
        logger.debug("extra library folders unreadable: %s", exc)
    for key, label in (("library.audiobooks_path", "Audiobooks"),
                       ("lidarr_download.transfer_path", "Lidarr imports folder")):
        value = str(get(key, "") or "").strip()
        if value:
            raw.append((config_root_path(value), label, True))
    music = get("library.music_paths", []) or []
    if isinstance(music, str):
        music = [music]
    raw.extend((config_root_path(p), "Music path", False) for p in music
               if isinstance(p, str) and p.strip())
    out: List[Root] = []
    seen = set()
    for path, label, destination in raw:
        key = _key(path)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(Root(path=path, key=key, label=label, destination=destination))
    return out


def root_of(path: Any, roots: Iterable[Root], *, destination_only: bool = False) -> Optional[Root]:
    """the deepest library folder holding ``path``, or None"""
    key = _key(path)
    if not key:
        return None
    best: Optional[Root] = None
    for root in roots:
        if destination_only and not root.destination:
            continue
        try:
            inside = os.path.commonpath((root.key, key)) == root.key and key != root.key
        except ValueError:
            inside = False
        if inside and (best is None or len(root.key) > len(best.key)):
            best = root
    return best


def describe(root: Optional[Root]) -> str:
    return f"{root.label} ({root.path})" if root else "outside your library folders"


# ── the destination as it is now ────────────────────────────────────────

_plan_lock = threading.Lock()
_plans: Dict[Tuple[int, str], Tuple[float, Dict[str, Any]]] = {}
_PLAN_SECONDS = 120.0


def _fingerprint(config_manager: Any) -> str:
    try:
        from core.library_reorganize import naming_fingerprint
        naming = naming_fingerprint()
    except Exception:  # noqa: BLE001
        naming = ""
    roots = "|".join(f"{r.key}:{int(r.destination)}" for r in library_roots(config_manager))
    return f"{naming}|{roots}"


def forget_plans() -> None:
    with _plan_lock:
        _plans.clear()


def album_plan(db, config_manager: Any, album_id: int) -> Dict[str, Any]:
    """the album's reorganize plan from today's settings, the same planner the
    scan uses. kept two minutes, so a run over an album's tracks plans it once"""
    key = (int(album_id), _fingerprint(config_manager))
    now = time.monotonic()
    with _plan_lock:
        hit = _plans.get(key)
        if hit and now - hit[0] < _PLAN_SECONDS:
            return hit[1]
    from types import SimpleNamespace
    from core.repair_jobs.library_reorganize import _preview_every_library
    plan = _preview_every_library(SimpleNamespace(db=db, config_manager=_config(config_manager)),
                                  int(album_id))
    with _plan_lock:
        if len(_plans) > 256:
            _plans.clear()
        _plans[key] = (now, plan)
    return plan


def replan(db, config_manager: Any, album_id: Any, track_id: Any, src: str) -> Optional[Dict[str, Any]]:
    """this track's entry in today's plan, matched by its file, or None when
    the plan no longer has it (album gone, file moved, track re-identified)"""
    try:
        album = int(album_id)
        track = int(track_id)
    except (TypeError, ValueError):
        return None
    try:
        plan = album_plan(db, config_manager, album)
    except Exception as exc:  # noqa: BLE001 - no plan, no move
        logger.info("Path mismatch: album %s could not be planned again: %s", album, exc)
        return None
    want = _key(src)
    for item in plan.get("tracks") or []:
        try:
            same_track = int(item.get("track_id")) == track
        except (TypeError, ValueError):
            continue
        if same_track and _key(item.get("current_path_abs")) == want:
            return item
    return None


def same_path(left: Any, right: Any) -> bool:
    return bool(left) and bool(right) and _key(left) == _key(right)


# ── the journal ──────────────────────────────────────────────────────────

_batch = threading.local()


def begin_batch(kind: str = "path_mismatch") -> str:
    """a bulk run's moves share one batch, so one undo puts them all back"""
    _batch.id = f"{kind}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    return _batch.id


def end_batch() -> None:
    _batch.id = None


def current_batch() -> str:
    return getattr(_batch, "id", None) or f"single-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"


def record_move(db, *, src: str, dst: str, track_id: Any = None, finding_id: Any = None,
                src_root: Optional[Root] = None, dst_root: Optional[Root] = None,
                sidecars: Iterable[Tuple[str, str]] = (), kind: str = "path_mismatch",
                batch_id: Optional[str] = None) -> Optional[str]:
    """write one move into the journal. a failure is logged, never raised:
    the file has moved either way"""
    batch = batch_id or current_batch()
    try:
        with closing(db._get_connection()) as conn:
            ensure_schema(conn)
            conn.execute(
                "INSERT INTO repair_file_moves(batch_id, kind, finding_id, track_id, src, dst,"
                " src_root, dst_root, sidecars_json) VALUES (?,?,?,?,?,?,?,?,?)",
                (batch, kind, _int(finding_id), _int(track_id), src, dst,
                 src_root.path if src_root else None, dst_root.path if dst_root else None,
                 json.dumps([list(pair) for pair in sidecars])))
            conn.commit()
        return batch
    except Exception as exc:  # noqa: BLE001
        logger.warning("Path mismatch: move %s -> %s not journaled: %s", src, dst, exc)
        return None


def _int(value: Any) -> Optional[int]:
    if value is None:
        return None
    text = str(value)
    if text.startswith("lib2:"):
        text = text[5:]
    try:
        return int(text)
    except ValueError:
        return None


def list_batches(db, limit: int = 30) -> List[Dict[str, Any]]:
    with closing(db._get_connection()) as conn:
        ensure_schema(conn)
        rows = conn.execute(
            """SELECT batch_id, kind, COUNT(*) AS moves,
                      SUM(CASE WHEN undone_at IS NULL THEN 0 ELSE 1 END) AS undone,
                      SUM(CASE WHEN undo_error IS NULL THEN 0 ELSE 1 END) AS undo_failed,
                      MIN(moved_at) AS started, MAX(moved_at) AS finished, MAX(id) AS last_id
                 FROM repair_file_moves GROUP BY batch_id
                ORDER BY last_id DESC LIMIT ?""", (int(limit),)).fetchall()
        out = []
        for row in rows:
            pairs = conn.execute(
                "SELECT src_root, dst_root, COUNT(*) FROM repair_file_moves WHERE batch_id=?"
                " GROUP BY src_root, dst_root ORDER BY COUNT(*) DESC", (row[0],)).fetchall()
            out.append({
                "batch_id": row[0], "kind": row[1], "moves": int(row[2]),
                "undone": int(row[3] or 0), "undo_failed": int(row[4] or 0),
                "started": row[5], "finished": row[6],
                "roots": [{"from_root": p[0], "to_root": p[1], "count": int(p[2])} for p in pairs],
            })
        return out


def moves_of_finding(db, finding_id: int) -> List[Dict[str, Any]]:
    """the files the fix of one finding moved, from where to where"""
    with closing(db._get_connection()) as conn:
        ensure_schema(conn)
        return [dict(zip(("track_id", "from", "to", "moved_at", "undone_at"), tuple(row), strict=True))
                for row in conn.execute("SELECT track_id, src, dst, moved_at, undone_at FROM repair_file_moves"
                                        " WHERE finding_id=? ORDER BY id", (int(finding_id),))]


def _repoint(conn, old: str, new: str, track_id: Optional[int]) -> int:
    """the catalogue follows a file put back. the exact row first"""
    changed = 0
    if track_id is not None:
        changed = conn.execute(
            "UPDATE lib2_track_files SET path=?, updated_at=CURRENT_TIMESTAMP"
            " WHERE track_id=? AND path=?", (new, track_id, old)).rowcount
    if not changed:
        changed = conn.execute(
            "UPDATE lib2_track_files SET path=?, updated_at=CURRENT_TIMESTAMP"
            " WHERE path=? AND COALESCE(file_state,'active') <> 'deleted'", (new, old)).rowcount
    if changed:
        from core.library2.track_files import notify_file_moved
        notify_file_moved(conn, old, new, track_id=track_id)
    return changed


def _move_file(src: str, dst: str) -> None:
    from core.library import own_writes, server_look
    own_writes.note(src, dst)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.move(src, dst)
    own_writes.note(src, dst)
    server_look.moved(dst, src)


def put_back(db, src: str, dst: str, *, track_id: Optional[int], roots: List[Root],
             sidecars: Iterable[Tuple[str, str]] = ()) -> Tuple[bool, str]:
    """move the file at ``dst`` back to ``src``. ``(done, why)``.

    only into a library folder, never over a file, only when the moved file
    is still where the move left it"""
    if root_of(src, roots) is None:
        return False, "its old folder is not a library folder any more"
    if not os.path.isfile(dst):
        return False, "it is not where the move left it any more"
    if os.path.lexists(src):
        return False, "a file is at its old place again"
    _move_file(dst, src)
    for old_side, new_side in sidecars:
        if os.path.isfile(new_side) and not os.path.lexists(old_side):
            try:
                _move_file(new_side, old_side)
            except OSError as exc:
                logger.debug("sidecar %s stayed: %s", new_side, exc)
    with closing(db._get_connection()) as conn:
        _repoint(conn, dst, src, track_id)
        conn.commit()
    return True, ""


def _tidy_after(moved_dirs: Dict[str, set]) -> None:
    """the folder art that followed the last song goes back with it, and
    the emptied folders go (core.library_reorganize.tidy_moved_from)"""
    if not moved_dirs:
        return
    try:
        from core.library_reorganize import tidy_moved_from
        tidy_moved_from(set(moved_dirs), moved_dirs)
    except Exception as exc:  # noqa: BLE001 - the songs are back; the extras stay
        logger.warning("Path mismatch undo: folder tidy failed: %s", exc)


def undo_batch(db, batch_id: str, *, config_manager: Any = None,
               progress: Optional[Callable[[int, int], None]] = None,
               say: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """put a run's moves back, newest first. a move whose file went
    somewhere else since, or whose old place is taken, stays and says why.
    ``say`` is told what it waits for before the first one"""
    roots = library_roots(config_manager)
    with closing(db._get_connection()) as conn:
        ensure_schema(conn)
        rows = conn.execute(
            "SELECT id, track_id, src, dst, sidecars_json FROM repair_file_moves"
            " WHERE batch_id=? AND undone_at IS NULL ORDER BY id DESC", (batch_id,)).fetchall()
    # #2978: tags written since the move reach Navidrome before the files go back
    from core.library import server_look
    server_look.before_move([row[3] for row in rows], say=say)
    done = 0
    kept: List[Dict[str, str]] = []
    dirs: Dict[str, set] = {}
    for index, row in enumerate(rows, 1):
        move_id, track_id, src, dst = row[0], row[1], row[2], row[3]
        try:
            sidecars = [tuple(p) for p in json.loads(row[4] or "[]")]
            ok, why = put_back(db, src, dst, track_id=track_id, roots=roots, sidecars=sidecars)
        except Exception as exc:  # noqa: BLE001 - one file never ends the undo
            ok, why = False, str(exc)
        with closing(db._get_connection()) as conn:
            if ok:
                conn.execute("UPDATE repair_file_moves SET undone_at=CURRENT_TIMESTAMP,"
                             " undo_error=NULL WHERE id=?", (move_id,))
                done += 1
                dirs.setdefault(os.path.dirname(dst), set()).add(os.path.dirname(src))
            else:
                conn.execute("UPDATE repair_file_moves SET undo_error=? WHERE id=?", (why, move_id))
                if len(kept) < 20:
                    kept.append({"file": dst, "why": why})
            conn.commit()
        if progress:
            progress(index, len(rows))
    _tidy_after(dirs)
    logger.info("Path mismatch undo %s: %d of %d put back", batch_id, done, len(rows))
    return {"batch_id": batch_id, "total": len(rows), "undone": done,
            "kept": len(rows) - done, "examples": kept}


# ── what a group fix would do ────────────────────────────────────────────


def classify(src: Any, dst: Any, roots: List[Root]) -> Tuple[Optional[Root], Optional[Root], str]:
    """``(source root, destination root, kind)``; kind is ``same``,
    ``cross`` (another library) or ``outside`` (no library folder)"""
    src_root = root_of(src, roots)
    dst_root = root_of(dst, roots, destination_only=True)
    if dst_root is None:
        return src_root, None, "outside"
    if src_root is None or src_root.key != dst_root.key:
        return src_root, dst_root, "cross"
    return src_root, dst_root, "same"


def scope_summary(rows: Iterable[Tuple[Any, Any]], config_manager: Any = None) -> Dict[str, Any]:
    """``rows`` are (from_abs, to_abs) of open findings. counts by source
    folder and destination folder, from the saved destinations (each fix
    checks its own again before it moves)"""
    roots = library_roots(config_manager)
    pairs: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    totals = {"same": 0, "cross": 0, "outside": 0, "unknown": 0}
    for src, dst in rows:
        if not src or not dst:
            totals["unknown"] += 1
            continue
        src_root, dst_root, kind = classify(src, dst, roots)
        totals[kind] += 1
        key = (src_root.path if src_root else "", dst_root.path if dst_root else "", kind)
        entry = pairs.get(key)
        if entry is None:
            entry = pairs[key] = {"from": describe(src_root), "to": describe(dst_root),
                                  "from_root": key[0], "to_root": key[1], "kind": kind,
                                  "count": 0}
        entry["count"] += 1
    return {"total": sum(totals.values()), **totals,
            "groups": sorted(pairs.values(), key=lambda e: (-e["count"], e["from"]))}


# ── runs from before the journal ─────────────────────────────────────────


def past_moves(db, config_manager: Any = None, *, limit_examples: int = 5) -> Dict[str, Any]:
    """files an earlier Path Mismatch fix moved out of one library folder
    into another one, or out of every library folder, read from the fixed
    findings (they keep from_abs / to_abs). ``restorable`` ones are where
    the move left them with their old place free"""
    roots = library_roots(config_manager)
    with closing(db._get_connection()) as conn:
        ensure_schema(conn)
        journaled = {int(r[0]) for r in conn.execute(
            "SELECT DISTINCT finding_id FROM repair_file_moves WHERE finding_id IS NOT NULL")}
        rows = conn.execute(
            """SELECT id, details_json, resolved_at FROM repair_findings
                WHERE finding_type='path_mismatch' AND status='resolved'
                  AND user_action IN ('moved_file','auto_fix')""").fetchall()
    groups: Dict[Tuple[str, str], Dict[str, Any]] = {}
    total = {"moves": 0, "restorable": 0, "gone": 0, "occupied": 0, "no_root": 0}
    for finding_id, details_json, resolved_at in rows:
        if int(finding_id) in journaled:
            continue
        try:
            details = json.loads(details_json or "{}")
        except ValueError:
            continue
        src, dst = details.get("from_abs"), details.get("to_abs")
        if not src or not dst:
            continue
        src_root, dst_root, kind = classify(src, dst, roots)
        if kind == "same":
            continue
        state = _past_state(src, dst, src_root)
        total["moves"] += 1
        total[state] += 1
        key = (src_root.path if src_root else "", dst_root.path if dst_root else "")
        entry = groups.get(key)
        if entry is None:
            entry = groups[key] = {"from": describe(src_root), "to": describe(dst_root),
                                   "from_root": key[0], "to_root": key[1], "moves": 0,
                                   "restorable": 0, "gone": 0, "occupied": 0, "no_root": 0,
                                   "first": resolved_at, "last": resolved_at, "examples": []}
        entry["moves"] += 1
        entry[state] += 1
        entry["first"] = min(filter(None, (entry["first"], resolved_at)), default=None)
        entry["last"] = max(filter(None, (entry["last"], resolved_at)), default=None)
        if state == "restorable" and len(entry["examples"]) < limit_examples:
            entry["examples"].append({"from": dst, "to": src})
    return {**total, "groups": sorted(groups.values(), key=lambda e: -e["moves"])}


def _past_state(src: str, dst: str, src_root: Optional[Root]) -> str:
    if src_root is None:
        return "no_root"
    if os.path.lexists(src):
        return "occupied"
    if not os.path.isfile(dst):
        return "gone"
    return "restorable"


def restore_past_moves(db, config_manager: Any = None, *, from_roots: Optional[Iterable[str]] = None,
                       progress: Optional[Callable[[int, int], None]] = None,
                       should_stop: Optional[Callable[[], bool]] = None,
                       say: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """move the restorable ones back, each checked again here. journaled as
    one ``restore`` batch, so this can be undone too"""
    roots = library_roots(config_manager)
    wanted = None if from_roots is None else {_key(r) for r in from_roots}
    with closing(db._get_connection()) as conn:
        ensure_schema(conn)
        journaled = {int(r[0]) for r in conn.execute(
            "SELECT DISTINCT finding_id FROM repair_file_moves WHERE finding_id IS NOT NULL")}
        rows = conn.execute(
            """SELECT id, details_json FROM repair_findings
                WHERE finding_type='path_mismatch' AND status='resolved'
                  AND user_action IN ('moved_file','auto_fix') ORDER BY id DESC""").fetchall()
    todo = []
    for finding_id, details_json in rows:
        if int(finding_id) in journaled:
            continue
        try:
            details = json.loads(details_json or "{}")
        except ValueError:
            continue
        src, dst = details.get("from_abs"), details.get("to_abs")
        if not src or not dst:
            continue
        src_root, dst_root, kind = classify(src, dst, roots)
        if kind == "same" or src_root is None:
            continue
        if wanted is not None and src_root.key not in wanted:
            continue
        todo.append((finding_id, details, src, dst, src_root, dst_root))
    from core.library import server_look
    server_look.before_move([item[3] for item in todo], say=say, stop=should_stop)
    batch = f"restore-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    restored, skipped = 0, 0
    dirs: Dict[str, set] = {}
    for index, (finding_id, details, src, dst, src_root, dst_root) in enumerate(todo, 1):
        if should_stop and should_stop():
            break
        track_id = _int(details.get("lib2_track_id"))
        sidecars = _sidecar_pairs(src, dst)
        try:
            ok, _why = put_back(db, src, dst, track_id=track_id, roots=roots, sidecars=sidecars)
        except Exception as exc:  # noqa: BLE001 - one file never ends the run
            logger.warning("Path mismatch restore: %s stayed: %s", dst, exc)
            ok = False
        if ok:
            restored += 1
            dirs.setdefault(os.path.dirname(dst), set()).add(os.path.dirname(src))
            # journaled the way the fix would have written it, so Undo on
            # this batch moves them back to where the old run put them
            record_move(db, src=dst, dst=src, track_id=track_id, finding_id=finding_id,
                        src_root=dst_root, dst_root=src_root,
                        sidecars=[(new, old) for old, new in sidecars],
                        kind="restore", batch_id=batch)
        else:
            skipped += 1
        if progress:
            progress(index, len(todo))
    _tidy_after(dirs)
    logger.info("Path mismatch restore %s: %d moved back, %d stayed", batch, restored, skipped)
    return {"batch_id": batch if restored else None, "total": len(todo),
            "restored": restored, "skipped": skipped}


def _sidecar_pairs(src: str, dst: str) -> List[Tuple[str, str]]:
    """(old place, where the move put it) for the same-name files a fix moves"""
    src_stem = os.path.splitext(src)[0]
    dst_stem = os.path.splitext(dst)[0]
    return [(src_stem + ext, dst_stem + ext) for ext in SIDECAR_EXTS]

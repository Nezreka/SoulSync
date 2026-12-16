"""artwork, videos and manuals used where they already sit (#2779).

a collection that was scraped by Batocera, ES-DE or RomM already has its
media on disk, often on a read-only mount. instead of copying it, a game's
art row can point at the file: ``game_art.local_path = 'ref:<key>'`` and
``game_media_refs`` holds the configured root the file lives in and its
path inside that root.

safety rules:

- a reference only ever resolves inside a configured media root (or the
  '@managed' folder soulsync copies into). an absolute path, a '..' step or
  a symlink that leads out of the root is refused, at import and again on
  every read.
- the file itself is never written, moved or deleted: removing a game only
  drops soulsync's rows.
- a root that can't be reached (a NAS offline, a mount not up yet) reads
  'offline', not 'missing', and the reference is kept for when it's back.

paths in a gamelist or from RomM are as that system saw them
(/userdata/roms/snes/...): ``remap`` turns them into this container's
paths with the user's from -> to prefixes before they're located.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from utils.logging_config import get_logger

logger = get_logger("games_media_refs")
# the path flavour containment checks use (a test seam for Windows rules)
_path = os.path

KEY_MEDIA_ROOTS = "media_roots"
KEY_PATH_REMAPS = "media_path_remaps"
MANAGED = "@managed"
REF_PREFIX = "ref:"

STATUS_OK = "ok"
STATUS_MISSING = "missing"
STATUS_OFFLINE = "offline"

IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"})
VIDEO_EXTS = frozenset({".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v"})
MANUAL_EXTS = frozenset({".pdf", ".cbz"})
_KIND_EXTS = {"video": VIDEO_EXTS, "manual": MANUAL_EXTS}


def exts_for(kind: str) -> frozenset[str]:
    return _KIND_EXTS.get(kind, IMAGE_EXTS)


def default_managed_dir(db=None) -> Path:
    """where copied media lives: GAMES_MEDIA_DIR, else beside the games db
    (in Docker that's the /app/data volume, so copies survive a recreate)"""
    override = os.environ.get("GAMES_MEDIA_DIR")
    if override:
        return Path(override)
    if db is not None and getattr(db, "database_path", None):
        return Path(db.database_path).resolve().parent / "games_media"
    from database.games_database import default_path

    return Path(default_path()).resolve().parent / "games_media"


# ── settings ─────────────────────────────────────────────────────────────
def _slug(text: str) -> str:
    out = "".join(c if c.isalnum() else "-" for c in text.strip().lower()).strip("-")
    while "--" in out:
        out = out.replace("--", "-")
    return out[:40] or "root"


def load_roots(db) -> dict[str, str]:
    """root id -> folder"""
    raw = db.get_setting(KEY_MEDIA_ROOTS)
    try:
        items = json.loads(raw) if raw else []
    except ValueError:
        items = []
    out = {}
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and item.get("id") and item.get("path"):
            out[str(item["id"])] = str(item["path"])
    return out


def save_roots(db, roots: dict[str, str]) -> None:
    db.set_setting(KEY_MEDIA_ROOTS, json.dumps([{"id": k, "path": v} for k, v in roots.items()]))


def register_root(db, path: str, label: str | None = None) -> str:
    """the id of a configured root for ``path``, adding it when new"""
    roots = load_roots(db)
    norm = os.path.normpath(str(path))
    for rid, rpath in roots.items():
        if os.path.normpath(rpath) == norm:
            return rid
    base = _slug(label or Path(norm).name or "root")
    rid, n = base, 2
    while rid in roots or rid == MANAGED:
        rid, n = f"{base}-{n}", n + 1
    roots[rid] = norm
    save_roots(db, roots)
    return rid


def load_remaps(db) -> list[tuple[str, str]]:
    raw = db.get_setting(KEY_PATH_REMAPS)
    try:
        items = json.loads(raw) if raw else []
    except ValueError:
        items = []
    return parse_remaps(items)


def parse_remaps(items) -> list[tuple[str, str]]:
    out = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            src, dst = str(item.get("from") or "").strip(), str(item.get("to") or "").strip()
            if src and dst:
                out.append((src, dst))
    # the longest prefix wins
    return sorted(out, key=lambda p: -len(p[0]))


def save_remaps(db, remaps: Iterable[tuple[str, str]]) -> None:
    db.set_setting(KEY_PATH_REMAPS, json.dumps([{"from": a, "to": b} for a, b in remaps]))


def remap(path: str, remaps: list[tuple[str, str]]) -> str:
    """a path as another system saw it, in this container's terms"""
    text = str(path).replace("\\", "/")
    for src, dst in remaps:
        s = src.replace("\\", "/").rstrip("/")
        if text == s or text.startswith(s + "/"):
            return dst.rstrip("/\\") + text[len(s):]
    return str(path)


# ── locating and resolving ───────────────────────────────────────────────
def _clean_rel(rel: str) -> str | None:
    """a safe relative path (forward slashes), or None for anything that
    could step out: absolute, a drive, '..', empty"""
    text = str(rel).replace("\\", "/")
    if not text or text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        return None
    parts = [p for p in PurePosixPath(text).parts if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def _within(path: str, root: str) -> bool:
    # case-insensitive where the filesystem is (Windows)
    path, root = _path.normcase(path), _path.normcase(root)
    try:
        return _path.commonpath([path, root]) == root
    except ValueError:
        return False


def locate(path: str, roots: dict[str, str]) -> tuple[str, str] | None:
    """(root id, path inside it) for an absolute path that sits in one of the
    roots (the deepest root wins), else None. checked lexically, so it works
    while a mount is offline; ``resolve`` re-checks the real path on read"""
    norm = os.path.normpath(str(path))
    best = None
    for rid, rpath in roots.items():
        root = os.path.normpath(rpath)
        if _within(norm, root) and norm != root:
            if best is None or len(root) > len(best[2]):
                best = (rid, os.path.relpath(norm, root), root)
    if best is None:
        return None
    rel = _clean_rel(best[1])
    return (best[0], rel) if rel else None


def resolve(root_path: str, rel: str) -> Path | None:
    """the file for a reference, or None when it would leave its root (a
    symlink out included)"""
    clean = _clean_rel(rel)
    if clean is None:
        return None
    root = os.path.realpath(root_path)
    target = os.path.realpath(os.path.join(root, *clean.split("/")))
    if not _within(target, root):
        return None
    return Path(target)


def root_reachable(root_path: str) -> bool:
    try:
        return os.path.isdir(root_path) and os.access(root_path, os.R_OK | os.X_OK)
    except OSError:
        return False


def ref_key(root: str, rel: str) -> str:
    return hashlib.sha256(f"{root}\0{rel}".encode()).hexdigest()


def root_path_for(db, root: str, roots: dict[str, str] | None = None) -> str | None:
    if root == MANAGED:
        return str(default_managed_dir(db))
    return (roots if roots is not None else load_roots(db)).get(root)


def status_of(root_path: str | None, rel: str, listing: DirCache | None = None) -> tuple[str, int | None]:
    if not root_path or not root_reachable(root_path):
        return STATUS_OFFLINE, None
    target = resolve(root_path, rel)
    if target is None:
        return STATUS_MISSING, None
    if listing is not None:
        return (STATUS_OK, None) if listing.exists(target) else (STATUS_MISSING, None)
    try:
        st = target.stat()
    except OSError:
        return STATUS_MISSING, None
    return (STATUS_OK, int(st.st_size)) if target.is_file() else (STATUS_MISSING, None)


class DirCache:
    """one directory listing per folder instead of one stat per file: a
    gamelist names tens of thousands of media files in a few folders, and on
    a slow NAS that's the difference between seconds and minutes"""

    def __init__(self):
        # folder -> (names, lowercased name -> real name, subfolder names), or None
        self._dirs: dict[str, tuple[frozenset[str], dict[str, str], frozenset[str]] | None] = {}

    def _load(self, folder: str):
        key = os.path.normpath(folder)
        if key not in self._dirs:
            try:
                names, lower, dirs = set(), {}, set()
                with os.scandir(key) as it:
                    for e in it:
                        names.add(e.name)
                        lower.setdefault(e.name.lower(), e.name)
                        try:
                            if e.is_dir():
                                dirs.add(e.name)
                        except OSError:
                            pass
                self._dirs[key] = (frozenset(names), lower, frozenset(dirs))
            except OSError:
                self._dirs[key] = None
        return self._dirs[key]

    def listing(self, folder: str) -> dict[str, str] | None:
        """lowercased name -> real name, or None when the folder can't be read"""
        got = self._load(folder)
        return got[1] if got is not None else None

    def readable(self, folder: str) -> bool:
        return self._load(folder) is not None

    def exists(self, path) -> bool:
        folder, name = os.path.split(os.path.normpath(str(path)))
        got = self._load(folder)
        return got is not None and name in got[0]

    def is_dir(self, path) -> bool:
        folder, name = os.path.split(os.path.normpath(str(path)))
        got = self._load(folder)
        return got is not None and name in got[2]

    def find_stem(self, folder: str, stem: str, exts: frozenset[str]) -> str | None:
        """a file in ``folder`` named ``stem`` with one of ``exts`` (ES-DE
        names media after the rom), or None"""
        names = self.listing(folder)
        if not names:
            return None
        for ext in sorted(exts):
            real = names.get((stem + ext).lower())
            if real is not None:
                return os.path.join(folder, real)
        return None


# ── recording ────────────────────────────────────────────────────────────
def record_ref(conn, root: str, rel: str, kind: str, status: str, size: int | None = None) -> str:
    """the game_art local_path for a reference (stored or refreshed)"""
    key = ref_key(root, rel)
    conn.execute(
        "INSERT INTO game_media_refs (key, root, rel_path, kind, status, size, checked_at) "
        "VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP) "
        "ON CONFLICT(key) DO UPDATE SET status = excluded.status, "
        "size = COALESCE(excluded.size, game_media_refs.size), checked_at = CURRENT_TIMESTAMP",
        (key, root, rel, kind, status, size),
    )
    return REF_PREFIX + key


def is_ref(local_path) -> bool:
    return isinstance(local_path, str) and local_path.startswith(REF_PREFIX)


def ref_key_of(local_path) -> str | None:
    return local_path[len(REF_PREFIX):] if is_ref(local_path) else None


def lookup(db, key: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT key, root, rel_path, kind, status, size FROM game_media_refs WHERE key = ?",
            (key,),
        ).fetchone()
    return dict(row) if row else None


def file_for_key(db, key: str) -> tuple[Path | None, str]:
    """(the file, status) a reference serves. never anything outside its root"""
    ref = lookup(db, key)
    if ref is None or not in_use(db, key):
        return None, STATUS_MISSING
    root_path = root_path_for(db, ref["root"])
    status, _size = status_of(root_path, ref["rel_path"])
    if status != STATUS_OK:
        return None, status
    target = resolve(root_path, ref["rel_path"])
    if target is None or target.suffix.lower() not in exts_for(ref["kind"]):
        return None, STATUS_MISSING
    return target, STATUS_OK


def in_use(db, key: str) -> bool:
    """a reference some game's art row still points at (a game that's been
    removed from the catalog takes its art rows with it)"""
    with db.connect() as conn:
        return conn.execute(
            "SELECT 1 FROM game_art WHERE local_path = ? LIMIT 1", (REF_PREFIX + key,)
        ).fetchone() is not None


def prune_unused(db) -> int:
    """drop references no art row points at any more (the files are never
    touched)"""
    with db.connect() as conn:
        cur = conn.execute(
            "DELETE FROM game_media_refs WHERE NOT EXISTS (SELECT 1 FROM game_art a "
            "WHERE a.local_path = 'ref:' || game_media_refs.key)"
        )
        conn.commit()
        return int(cur.rowcount or 0)


def copy_into_managed(src: Path, kind: str, db=None) -> str:
    """copy a picture, video or manual into soulsync's own media folder
    (content addressed, so a rerun copies nothing twice). returns the path
    inside it"""
    managed = default_managed_dir(db)
    digest = hashlib.sha256()
    with open(src, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    name = digest.hexdigest() + src.suffix.lower()
    rel = f"{kind}/{name[:2]}/{name}"
    dest = managed / kind / name[:2] / name
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f"{dest.name}.{uuid.uuid4().hex}.tmp")
        try:
            shutil.copyfile(src, tmp)
            os.replace(tmp, dest)
        finally:
            if tmp.exists():
                tmp.unlink()
    return rel


def verify_refs(db, *, limit: int | None = None) -> dict:
    """check every reference again: ok / missing / offline, by root. a ref
    that's offline is kept as it is. references no game uses any more are
    dropped first. each root is checked once, each folder listed once"""
    prune_unused(db)
    roots = load_roots(db)
    cache = DirCache()
    counts = {STATUS_OK: 0, STATUS_MISSING: 0, STATUS_OFFLINE: 0}
    by_root: dict[str, dict[str, int]] = {}
    reach: dict[str, bool] = {}
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT key, root, rel_path FROM game_media_refs ORDER BY root, rel_path"
            + (f" LIMIT {int(limit)}" if limit else "")
        ).fetchall()
        updates = []
        for row in rows:
            root_path = root_path_for(db, row["root"], roots)
            if root_path not in reach:
                reach[root_path] = bool(root_path) and root_reachable(root_path)
            rel = _clean_rel(row["rel_path"])
            if not reach[root_path]:
                status = STATUS_OFFLINE
            elif rel is None:
                status = STATUS_MISSING
            else:
                target = os.path.join(root_path, *rel.split("/"))
                status = STATUS_OK if cache.exists(target) else STATUS_MISSING
            counts[status] += 1
            per = by_root.setdefault(row["root"], {STATUS_OK: 0, STATUS_MISSING: 0, STATUS_OFFLINE: 0})
            per[status] += 1
            updates.append((status, row["key"]))
        conn.executemany(
            "UPDATE game_media_refs SET status = ?, checked_at = CURRENT_TIMESTAMP WHERE key = ?",
            updates,
        )
        conn.commit()
    _reach_cache.update({p: (r, _now()) for p, r in reach.items() if p})
    return {"counts": counts, "roots": by_root}


# a root's reachability, checked off the request thread: a dead hard-mounted
# NFS share can block a stat for minutes, and the overview must not
_reach_cache: dict[str, tuple[bool | None, float]] = {}
_reach_pending: set[str] = set()
_REACH_TTL = 60.0


def _now() -> float:
    import time

    return time.monotonic()


def reachable_cached(path: str, *, wait: float = 1.0) -> bool | None:
    """True / False, or None while the check is still running (a mount that
    doesn't answer)"""
    import threading

    hit = _reach_cache.get(path)
    if hit is not None and _now() - hit[1] < _REACH_TTL:
        return hit[0]
    if path not in _reach_pending:
        _reach_pending.add(path)

        def check():
            try:
                _reach_cache[path] = (root_reachable(path), _now())
            finally:
                _reach_pending.discard(path)

        t = threading.Thread(target=check, daemon=True, name="games-media-root-check")
        t.start()
        t.join(wait)
    hit = _reach_cache.get(path)
    return hit[0] if hit is not None and _now() - hit[1] < _REACH_TTL else None


def summary(db) -> dict:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT root, kind, status, COUNT(*) AS n FROM game_media_refs GROUP BY root, kind, status"
        ).fetchall()
    out: dict = {"total": 0, "by_status": {}, "by_kind": {}, "roots": []}
    for r in rows:
        out["total"] += r["n"]
        out["by_status"][r["status"]] = out["by_status"].get(r["status"], 0) + r["n"]
        out["by_kind"][r["kind"]] = out["by_kind"].get(r["kind"], 0) + r["n"]
    roots = load_roots(db)
    out["roots"] = [
        {"id": rid, "path": path, "reachable": reachable_cached(path)} for rid, path in roots.items()
    ]
    return out
